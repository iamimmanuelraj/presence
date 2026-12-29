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
rules can't be read, each viewer is sent only themselves: Presence fails closed.
"""

import asyncio
import json
import logging

from frappe.realtime import Socket, realtime
from frappe.realtime import handlers as frappe_handlers
from frappe.realtime.context import frappe_context
from frappe.realtime.registry import CORE_APP

logger = logging.getLogger("presence.realtime")

APP = "presence"
TRACKED_KEY = "presence_open_documents"
TAKEN_OVER = {
	"doc_open": frappe_handlers.doc_open,
	"doc_close": frappe_handlers.doc_close,
}


def viewers_room(doctype: str, docname: str) -> str:
	"""The room that Presence keeps the viewers of a document in.

	The key holds the DocType and the name as two separate values."""
	return f"presence_viewers:{json.dumps([str(doctype), str(docname)])}"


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
		room = viewers_room(doctype, docname)
		if socket.sid not in socket.participants(room):
			if not await socket.has_permission(doctype, str(docname)):
				return
			await socket.join(room)

		tracked = list(socket.get(TRACKED_KEY, []))
		if [doctype, docname] not in tracked:
			tracked.append([doctype, docname])
			await socket.set(TRACKED_KEY, tracked)
		await notify_doc_viewers(socket, doctype, docname)

	@realtime.on("doc_close", allow_guest=True)
	async def doc_close(socket: Socket, *args) -> None:
		if APP not in socket.installed_apps:
			return await frappe_handlers.doc_close(socket, *args)
		if not is_document(args):
			return

		doctype, docname = args
		room = viewers_room(doctype, docname)
		# Nothing changes for anyone when this client did not have the document open.
		if socket.sid not in socket.participants(room):
			return
		await socket.leave(room)
		tracked = [pair for pair in socket.get(TRACKED_KEY, []) if pair != [doctype, docname]]
		await socket.set(TRACKED_KEY, tracked)
		await notify_doc_viewers(socket, doctype, docname)


@realtime.on("disconnect", allow_guest=True)
async def on_disconnect(socket: Socket) -> None:
	for doctype, docname in socket.get(TRACKED_KEY, []):
		await notify_doc_viewers(socket, doctype, docname)


async def notify_doc_viewers(socket: Socket, doctype: str, docname: str) -> None:
	"""Send each socket in the open-doc room the viewers it may see."""
	room = viewers_room(doctype, docname)
	user_by_sid = {}
	for sid in socket.participants(room):
		user = await socket.user_of(sid)
		if user:
			user_by_sid[sid] = user

	users = list(dict.fromkeys(user_by_sid.values()))
	# Same as Frappe: a lone viewer gets no update about themselves.
	if len(users) == 1 and users[0] == socket.user:
		return

	try:
		lists = await asyncio.to_thread(_visible_viewers, socket.site, socket.user, doctype, users)
	except Exception:
		logger.exception("presence: could not work out the viewers of %r %r", doctype, docname)
		lists = {}

	for sid, user in user_by_sid.items():
		await socket.emit(
			"doc_viewers",
			{"doctype": doctype, "docname": docname, "users": lists.get(user, [user])},
			room=sid,
		)


def _visible_viewers(site: str, user: str, doctype: str, users: list[str]) -> dict[str, list[str]]:
	with frappe_context(site, user):
		from presence import visibility

		return visibility.visible_viewers(doctype, users, users)
