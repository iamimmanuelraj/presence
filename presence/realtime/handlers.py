# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""Presence's handlers for Frappe's Python realtime server (socketio_backend "python").

Frappe loads this module through its documented per-app realtime extension
point (``<app>/realtime/handlers.py``). The Node server loads the twin of this
file, ``realtime/handlers.js`` at the root of the repository.

Frappe's own ``doc_open`` and ``doc_close`` handlers send every viewer's name to
everyone in the room. To keep hidden users off the wire, Presence takes those two
events over: Frappe's handlers are unregistered and replaced with the ones
below. The replacements run on every site served by the realtime process; on a
site without Presence installed they call Frappe's own handler unchanged, so other
sites keep Frappe's exact behaviour.

On a site with Presence, each viewer is sent their own list, worked out by
presence.visibility, the same rules the REST API and the Node server use. If the
rules can't be read, each viewer is sent only themselves until they can: Presence
fails closed.
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field

from frappe.realtime import Socket, realtime
from frappe.realtime import handlers as frappe_handlers
from frappe.realtime.context import frappe_context
from frappe.realtime.registry import CORE_APP

logger = logging.getLogger("presence.realtime")

APP = "presence"
LEFT = "presence_left"  # set on a socket that has disconnected
TAKEN_OVER = {
	"doc_open": frappe_handlers.doc_open,
	"doc_close": frappe_handlers.doc_close,
}


@dataclass
class Viewer:
	"""A client that has a document open."""

	socket: Socket
	doctype: str
	docname: str  # as this client named it
	seen: list[str] | None = None  # the viewer list it was last sent


@dataclass
class OpenDocument:
	viewers: dict[str, Viewer] = field(default_factory=dict)  # client -> viewer
	timer: asyncio.TimerHandle | None = None
	failures: int = 0
	looking: asyncio.Task | None = None  # kept, so it isn't collected while it runs
	updating: bool = False
	changed: bool = False


# The documents that are open now: (namespace, document key) -> document
open_documents: dict[tuple[str, str], OpenDocument] = {}

# What clients want to open while the web server checks that they may:
# (client, namespace, document key) -> their latest request
opening: dict[tuple[str, str, str], Viewer] = {}


def document_key(doctype: str, docname: str) -> str:
	"""The key of a document. It holds the DocType and the name as two separate values."""
	return json.dumps([str(doctype), str(docname)])


# The length is only a guard against huge values.
MAX_LENGTH = 1000


def is_document(sent: tuple) -> bool:
	"""Whether what a client sent can name a document: a DocType and a name."""

	def is_text(value: object) -> bool:
		return isinstance(value, str) and 0 < len(value) <= MAX_LENGTH

	return len(sent) == 2 and is_text(sent[0]) and (is_text(sent[1]) or type(sent[1]) is int)


def take_over_frappe_viewer_events() -> None:
	"""Unregister Frappe's doc_open and doc_close handlers. Safe to call twice."""
	for event, frappe_fn in TAKEN_OVER.items():
		registered = realtime.handlers_for(event)
		registered[:] = [handler for handler in registered if handler.fn is not frappe_fn]


take_over_frappe_viewer_events()


# Registered as core handlers so they also run on sites without Presence, where
# they hand straight back to Frappe.
with realtime.importing_app(CORE_APP):

	@realtime.on("doc_open", allow_guest=True)
	async def doc_open(socket: Socket, *args) -> None:
		if APP not in socket.installed_apps:
			return await frappe_handlers.doc_open(socket, *args)
		if not is_document(args):
			return

		doctype, docname = args
		key = (socket.namespace, document_key(doctype, docname))
		viewer = Viewer(socket, doctype, docname)
		if key not in open_documents or socket.sid not in open_documents[key].viewers:
			request = (socket.sid, *key)
			opening[request] = viewer
			try:
				allowed = await socket.has_permission(doctype, str(docname))
			finally:
				wanted = opening.get(request) is viewer
				if wanted:
					del opening[request]
			# Not wanted: closed or opened again in the meantime. The client can also be gone by
			# now, and its events can run after its disconnect.
			if not wanted or not allowed or socket.get(LEFT):
				return
		document = open_documents.setdefault(key, OpenDocument())
		document.viewers[socket.sid] = viewer
		await update_viewers(document)

	@realtime.on("doc_close", allow_guest=True)
	async def doc_close(socket: Socket, *args) -> None:
		if APP not in socket.installed_apps:
			return await frappe_handlers.doc_close(socket, *args)
		if not is_document(args):
			return

		await close(socket, (socket.namespace, document_key(*args)))


@realtime.on("disconnect", allow_guest=True)
async def on_disconnect(socket: Socket) -> None:
	await socket.set(LEFT, True)
	keys = [key for key, document in open_documents.items() if socket.sid in document.viewers]
	await asyncio.gather(*(close(socket, key) for key in keys))


async def close(socket: Socket, key: tuple[str, str]) -> None:
	opening.pop((socket.sid, *key), None)
	document = open_documents.get(key)
	# Nothing changes for anyone when this client did not have the document open.
	if not document or not document.viewers.pop(socket.sid, None):
		return
	if document.viewers:
		await update_viewers(document)
	else:
		look_again(document, None)
		del open_documents[key]


# The same as on the Node server.
RETRY_SECONDS = (2, 5, 15, 60)
TIMEOUT = 10
LONGEST_WAIT = 24 * 60 * 60


def look_again(document: OpenDocument, seconds: float | None) -> None:
	"""Look at a document again without anyone opening or leaving it.

	That is when a time window starts or ends, or to try again after a failure. The
	wait grows with every try that fails. None stops the timer."""
	if document.timer:
		document.timer.cancel()
		document.timer = None
	if seconds is None or not document.viewers:
		return

	def look():
		document.timer = None
		document.looking = loop.create_task(update_viewers(document))

	loop = asyncio.get_running_loop()
	document.timer = loop.call_later(min(max(seconds, 0.1), LONGEST_WAIT), look)


async def update_viewers(document: OpenDocument) -> None:
	"""Run one update of a document at a time.

	What changes meanwhile is picked up by one more, so the last thing everyone is
	sent always matches who is there."""
	document.changed = True
	if document.updating:
		return
	document.updating = True
	try:
		while document.changed and document.viewers:
			document.changed = False
			await send_viewers(document)
	finally:
		document.updating = False


async def send_viewers(document: OpenDocument) -> None:
	"""Tell the viewers of a document who else is viewing it.

	A client that opens a document always gets one answer. After that it is only told
	when its own list changes, whoever comes or goes."""
	asked = list(document.viewers.values())
	first = asked[0]
	users = list(dict.fromkeys(viewer.socket.user for viewer in asked))
	try:
		rules = asyncio.to_thread(_live_viewers, first.socket.site, first.doctype, users)
		answer = await asyncio.wait_for(rules, TIMEOUT)
		lists = answer["lists"]
		document.failures = 0
		look_again(document, answer["change_in"])
	except Exception:
		logger.exception("presence: could not work out the viewers of %r %r", first.doctype, first.docname)
		lists = {}
		retry_planned = document.failures and document.timer
		if not retry_planned:
			look_again(document, RETRY_SECONDS[min(document.failures, len(RETRY_SECONDS) - 1)])
			document.failures += 1

	for viewer in asked:
		if document.viewers.get(viewer.socket.sid) is not viewer:
			continue  # closed or opened again in the meantime
		seen = lists.get(viewer.socket.user, [viewer.socket.user])
		if viewer.seen is not None and set(seen) == set(viewer.seen):
			continue
		viewer.seen = seen
		await viewer.socket.emit(
			"doc_viewers", {"doctype": viewer.doctype, "docname": viewer.docname, "users": seen}
		)


def _live_viewers(site: str, doctype: str, users: list[str]) -> dict:
	# The rules look at the users they are asked about, not at who is asking.
	with frappe_context(site, "Guest"):
		from presence import visibility

		return visibility.live_viewers(doctype, users)
