# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""Unit tests for presence/realtime/handlers.py, the handlers for Frappe's Python realtime server.

They run on stand-ins for the server's sockets. realtime_handlers.test.js checks the
same things on the Node twin, and realtime_e2e.js runs the real servers."""

import asyncio
import json
import threading
import time
from functools import partial
from unittest.mock import Mock, patch

from frappe.realtime.registry import Registry
from frappe.tests import UnitTestCase

from presence.realtime import handlers

HIDDEN = "hidden@example.com"
ALICE = "alice@example.com"
BOB = "bob@example.com"
HIDDEN_ON = "Slip"


def live_viewers(site, doctype, users, now_hidden=(HIDDEN,), change_in=None):
	"""What Presence's rules answer while ``now_hidden`` are hidden on HIDDEN_ON."""
	hidden = set(now_hidden) if doctype == HIDDEN_ON else set()
	lists = {viewer: [u for u in users if u == viewer or u not in hidden] for viewer in users}
	return {"lists": lists, "change_in": change_in}


class Socket:
	"""The part of frappe.realtime.Socket that the handlers use."""

	site = "test_site"
	namespace = "/test_site"
	installed_apps = ("frappe", "presence")

	def __init__(self, user: str):
		self.user = user
		self.sid = f"socket-{id(self)}"
		self.sent = []
		self.data = {}

	@property
	def viewers(self):
		return [data["users"] for data in self.sent]

	async def emit(self, event, data):
		self.sent.append(data)

	async def has_permission(self, doctype, name=None):
		return True

	def get(self, key, default=None):
		return self.data.get(key, default)

	async def set(self, key, value):
		self.data[key] = value


class TestRealtimeHandlers(UnitTestCase):
	def setUp(self):
		handlers.open_documents.clear()
		handlers.opening.clear()
		self.enterContext(patch.object(handlers, "_live_viewers", live_viewers))

	def test_viewers_see_each_other_without_hidden_users(self):
		alice, bob, hidden = (Socket(user) for user in (ALICE, BOB, HIDDEN))

		async def run():
			for socket in (alice, bob, hidden):
				await handlers.doc_open(socket, HIDDEN_ON, "S-1")

		asyncio.run(run())
		self.assertEqual(alice.viewers[-1], [ALICE, BOB])
		self.assertEqual(hidden.viewers[-1], [ALICE, BOB, HIDDEN])

	def test_viewers_are_told_when_someone_leaves(self):
		alice, bob, carol = (Socket(user) for user in (ALICE, BOB, "carol@example.com"))

		async def run():
			for socket in (alice, bob, carol):
				await handlers.doc_open(socket, "ToDo", "T-1")
			await handlers.on_disconnect(carol)
			self.assertEqual(alice.viewers[-1], [ALICE, BOB])
			await handlers.doc_close(bob, "ToDo", "T-1")
			self.assertEqual(alice.viewers[-1], [ALICE])
			await handlers.on_disconnect(alice)

		asyncio.run(run())
		self.assertEqual(handlers.open_documents, {})

	def test_a_client_that_is_gone_does_not_become_a_viewer(self):
		alice, bob = (Socket(user) for user in (ALICE, BOB))

		async def run():
			await handlers.doc_open(alice, "ToDo", "T-1")
			await handlers.on_disconnect(bob)
			await handlers.doc_open(bob, "ToDo", "T-1")

		asyncio.run(run())
		self.assertEqual(alice.viewers, [[ALICE]])

	def test_a_client_that_goes_leaves_all_its_documents_at_once(self):
		alice, bob = (Socket(user) for user in (ALICE, BOB))
		documents = [("ToDo", f"T-{i}") for i in range(3)]
		waiting = threading.Barrier(len(documents), timeout=5)

		def together(*args):
			waiting.wait()
			return live_viewers(*args)

		async def run():
			for socket in (alice, bob):
				for document in documents:
					await handlers.doc_open(socket, *document)
			with patch.object(handlers, "_live_viewers", together):
				await handlers.on_disconnect(bob)

		asyncio.run(run())
		self.assertEqual(alice.viewers[-3:], [[ALICE]] * 3)
		# One after another, the three would have waited for each other in vain.
		self.assertFalse(any(document.failures for document in handlers.open_documents.values()))

	def test_a_client_that_opens_a_document_always_gets_one_answer(self):
		alice, bob = (Socket(user) for user in (ALICE, BOB))

		async def run():
			await handlers.doc_open(alice, "ToDo", "T-1")
			self.assertEqual(alice.viewers, [[ALICE]])
			# Desk opens the document again on every refresh.
			for socket in (bob, bob):
				await handlers.doc_open(socket, "ToDo", "T-1")

		asyncio.run(run())
		self.assertEqual(bob.viewers, [[ALICE, BOB], [ALICE, BOB]])
		self.assertEqual(alice.viewers, [[ALICE], [ALICE, BOB]])

	def test_a_hidden_user_makes_no_difference_to_what_others_are_sent(self):
		async def visit(hidden_too):
			handlers.open_documents.clear()
			alice, bob, hidden = (Socket(user) for user in (ALICE, BOB, HIDDEN))

			async def hidden_does(handler, *args):
				if hidden_too:
					await handler(hidden, *args)

			slip = (HIDDEN_ON, "S-1")
			await handlers.doc_open(alice, *slip)
			await hidden_does(handlers.doc_open, *slip)
			await handlers.doc_open(alice, *slip)
			await hidden_does(handlers.doc_close, *slip)
			await handlers.doc_open(bob, *slip)
			await hidden_does(handlers.doc_open, *slip)
			await handlers.doc_close(bob, *slip)
			await hidden_does(handlers.on_disconnect)
			return alice.sent, bob.sent

		self.assertEqual(asyncio.run(visit(True)), asyncio.run(visit(False)))

	def test_the_last_list_matches_who_is_there(self):
		"""However long the answers take."""
		alice, bob, carol = (Socket(user) for user in (ALICE, BOB, "carol@example.com"))
		delays = iter((0.15, 0.05, 0.01, 0.01))

		def slow(*args):
			time.sleep(next(delays))
			return live_viewers(*args)

		async def run():
			for socket in (alice, bob):
				await handlers.doc_open(socket, "ToDo", "T-1")
			with patch.object(handlers, "_live_viewers", slow):
				opened = asyncio.create_task(handlers.doc_open(carol, "ToDo", "T-1"))
				await asyncio.sleep(0.01)
				await asyncio.gather(
					handlers.doc_close(bob, "ToDo", "T-1"), handlers.on_disconnect(carol), opened
				)

		asyncio.run(run())
		self.assertEqual(alice.viewers[-1], [ALICE])

	def test_a_document_that_is_closed_before_it_is_open_stays_closed(self):
		alice, bob, carol = (Socket(user) for user in (ALICE, BOB, "carol@example.com"))

		async def run():
			await handlers.doc_open(alice, "ToDo", "T-1")
			checked = asyncio.Event()

			async def slow_check(*args):
				await checked.wait()
				return True

			bob.has_permission = carol.has_permission = slow_check
			opened = [asyncio.create_task(handlers.doc_open(s, "ToDo", "T-1")) for s in (bob, carol)]
			await asyncio.sleep(0)
			await handlers.doc_close(bob, "ToDo", "T-1")
			await handlers.on_disconnect(carol)
			checked.set()
			await asyncio.gather(*opened)

		asyncio.run(run())
		self.assertEqual(alice.viewers, [[ALICE]])
		self.assertEqual((bob.sent, carol.sent), ([], []))
		self.assertEqual(handlers.opening, {})

	def test_viewers_see_each_other_again_once_the_rules_can_be_read(self):
		alice, bob = (Socket(user) for user in (ALICE, BOB))
		self.enterContext(patch.object(handlers, "RETRY_SECONDS", (0.1, 0.15)))
		failing = Mock(side_effect=RuntimeError("no database"))

		async def run():
			for socket in (alice, bob):
				await handlers.doc_open(socket, "ToDo", "T-1")
			with (
				patch.object(handlers, "_live_viewers", failing),
				self.assertLogs(handlers.logger, "ERROR"),
			):
				for _ in range(4):
					await handlers.doc_open(bob, "ToDo", "T-1")
				self.assertEqual(alice.viewers[-1], [ALICE])
				# What happens on the document in the meantime does not put the next try off.
				await asyncio.sleep(0.12)
				self.assertEqual(failing.call_count, 5)
			await asyncio.sleep(0.2)
			self.assertEqual(alice.viewers[-1], [ALICE, BOB])
			self.assertEqual(bob.viewers[-1], [ALICE, BOB])
			(document,) = handlers.open_documents.values()
			self.assertEqual((document.timer, document.failures), (None, 0))

		asyncio.run(run())

	def test_lists_on_screen_follow_a_time_window(self):
		alice, bob = (Socket(user) for user in (ALICE, BOB))
		before_window = partial(live_viewers, now_hidden=(), change_in=0.1)
		in_window = partial(live_viewers, now_hidden=(BOB,))

		async def run():
			with patch.object(handlers, "_live_viewers", before_window):
				for socket in (alice, bob):
					await handlers.doc_open(socket, HIDDEN_ON, "S-1")
			self.assertEqual(alice.viewers[-1], [ALICE, BOB])
			with patch.object(handlers, "_live_viewers", in_window):
				await asyncio.sleep(0.2)
			self.assertEqual(alice.viewers[-1], [ALICE])
			(document,) = handlers.open_documents.values()
			self.assertIsNone(document.timer)

		asyncio.run(run())

	def test_nothing_is_tried_again_for_a_document_that_everyone_has_left(self):
		alice, bob = (Socket(user) for user in (ALICE, BOB))

		async def run():
			with (
				patch.object(handlers, "_live_viewers", side_effect=RuntimeError("no database")),
				self.assertLogs(handlers.logger, "ERROR"),
			):
				for socket in (alice, bob):
					await handlers.doc_open(socket, "ToDo", "T-1")
				(document,) = handlers.open_documents.values()
				self.assertIsNotNone(document.timer)
			# They leave while the last answer is still on its way.
			with patch.object(handlers, "_live_viewers", partial(live_viewers, change_in=60)):
				await asyncio.gather(
					handlers.doc_open(bob, "ToDo", "T-1"),
					handlers.on_disconnect(alice),
					handlers.on_disconnect(bob),
				)
			self.assertIsNone(document.timer)
			self.assertEqual(handlers.open_documents, {})

		asyncio.run(run())

	def test_presence_stands_where_frappe_stood(self):
		"""Handlers run in the order they were registered, on every site of the bench."""
		asked = []

		async def frappe_handler(socket, *args):
			asked.append(args)

		def before(): ...
		def after(): ...

		registry = Registry()
		with registry.importing_app("first"):
			registry.on("doc_open")(before)
		registry.on("doc_open", allow_guest=True)(frappe_handler)
		with registry.importing_app("last"):
			registry.on("doc_open")(after)
		self.enterContext(patch.object(handlers, "realtime", registry))
		self.enterContext(patch.dict(handlers.replaced))
		handlers.take_over("doc_open", handlers.doc_open)

		registered = registry.handlers_for("doc_open")
		self.assertEqual([handler.fn for handler in registered], [before, handlers.doc_open, after])
		self.assertEqual((registered[1].app, registered[1].allow_guest), ("frappe", True))

		# A site without Presence keeps the handler that stood there.
		alice = Socket(ALICE)
		alice.installed_apps = ("frappe",)
		asyncio.run(handlers.doc_open(alice, "ToDo", "T-1"))
		self.assertEqual((asked, alice.sent), ([("ToDo", "T-1")], []))

	def test_presence_filters_also_when_there_is_nothing_to_replace(self):
		registry = Registry()
		with (
			patch.object(handlers, "realtime", registry),
			self.assertLogs(handlers.logger, "WARNING"),
		):
			handlers.take_over("doc_open", handlers.doc_open)
		self.assertEqual([handler.fn for handler in registry.handlers_for("doc_open")], [handlers.doc_open])

	def test_the_events_are_taken_over(self):
		for event, frappe_handler in handlers.replaced.items():
			registered = [handler.fn for handler in handlers.realtime.handlers_for(event)]
			self.assertEqual(registered.count(getattr(handlers, event)), 1)
			self.assertNotIn(frappe_handler, registered)

	def test_every_document_has_a_key_of_its_own(self):
		key = handlers.document_key
		self.assertEqual(key("ToDo", "T-1"), key("ToDo", "T-1"))
		self.assertEqual(key("ToDo", 7), key("ToDo", "7"))
		self.assertNotEqual(key("ToDo", "T-1"), key("ToDo", "T-2"))
		self.assertEqual(json.loads(key("ToDo", "2026/1")), ["ToDo", "2026/1"])

	def test_closing_a_document_that_was_not_open_does_nothing(self):
		alice, bob, carol = (Socket(user) for user in (ALICE, BOB, "carol@example.com"))

		async def run():
			for socket in (alice, bob):
				await handlers.doc_open(socket, "ToDo", "T-1")
			sent = len(alice.viewers)
			await handlers.doc_close(carol, "ToDo", "T-1")
			self.assertEqual(len(alice.viewers), sent)

		asyncio.run(run())

	def test_events_that_do_not_name_a_document_are_ignored(self):
		alice = Socket(ALICE)

		async def run():
			for args in (
				(),
				("ToDo",),
				("ToDo", ""),
				("ToDo", None),
				("ToDo", {}),
				("ToDo", ["a"]),
				(["ToDo"], "a"),
				("ToDo", "a" * 1001),
				("T" * 1001, "a"),
			):
				await handlers.doc_open(alice, *args)
				await handlers.doc_close(alice, *args)
			self.assertEqual(alice.sent, [])
			for docname in (7, "\U0001f600" * 140):
				await handlers.doc_open(alice, "ToDo", docname)
			self.assertEqual(len(alice.sent), 2)

		asyncio.run(run())

	def test_the_log_quotes_the_document(self):
		alice, bob = (Socket(user) for user in (ALICE, BOB))

		async def run():
			await handlers.doc_open(alice, "ToDo", "100%\nnew")
			with (
				patch.object(handlers, "_live_viewers", side_effect=RuntimeError("no database")),
				self.assertLogs(handlers.logger, "ERROR") as logs,
			):
				await handlers.doc_open(bob, "ToDo", "100%\nnew")
			self.assertEqual(
				logs.records[0].getMessage(),
				r"presence: could not work out the viewers of 'ToDo' '100%\nnew'",
			)

		asyncio.run(run())
