# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""Unit tests for presence/realtime/handlers.py, the handlers for Frappe's Python realtime server.

They run on stand-ins for the server's sockets. realtime_handlers.test.js checks the
same things on the Node twin, and realtime_e2e.js runs the real servers."""

import asyncio
from unittest.mock import patch

from frappe.tests import UnitTestCase

from presence.realtime import handlers

HIDDEN = "hidden@example.com"
ALICE = "alice@example.com"
BOB = "bob@example.com"
HIDDEN_ON = "Slip"


def visible_viewers(site, user, doctype, users):
	"""What Presence's rules answer when HIDDEN is hidden on HIDDEN_ON."""
	hidden = {HIDDEN} if doctype == HIDDEN_ON else set()
	return {viewer: [u for u in users if u == viewer or u not in hidden] for viewer in users}


class Server:
	"""The rooms and clients of one site."""

	def __init__(self):
		self.rooms: dict[str, list[str]] = {}
		self.sockets: dict[str, Socket] = {}

	def connect(self, user: str) -> Socket:
		socket = Socket(self, f"socket-{len(self.sockets)}", user)
		self.sockets[socket.sid] = socket
		return socket


class Socket:
	"""The part of frappe.realtime.Socket that the handlers use."""

	site = "test_site"
	namespace = "/test_site"
	installed_apps = ("frappe", "presence")

	def __init__(self, server: Server, sid: str, user: str):
		self.server, self.sid, self.user = server, sid, user
		self.data = {}
		self.viewers = []

	async def join(self, room):
		self.server.rooms.setdefault(room, []).append(self.sid)

	async def leave(self, room):
		if self.sid in self.participants(room):
			self.server.rooms[room].remove(self.sid)

	async def emit(self, event, data=None, room=None):
		self.server.sockets[room or self.sid].viewers.append(data["users"])

	def get(self, key, default=None):
		return self.data.get(key, default)

	async def set(self, key, value):
		self.data[key] = value

	def participants(self, room):
		return list(self.server.rooms.get(room, []))

	async def user_of(self, sid):
		return self.server.sockets[sid].user

	async def has_permission(self, doctype, name=None):
		return True


class TestRealtimeHandlers(UnitTestCase):
	def setUp(self):
		self.server = Server()
		self.enterContext(patch.object(handlers, "_visible_viewers", visible_viewers))

	def test_viewers_see_each_other_without_hidden_users(self):
		alice, bob, hidden = (self.server.connect(user) for user in (ALICE, BOB, HIDDEN))

		async def run():
			for socket in (alice, bob, hidden):
				await handlers.doc_open(socket, HIDDEN_ON, "S-1")

		asyncio.run(run())
		self.assertEqual(alice.viewers[-1], [ALICE, BOB])
		self.assertEqual(hidden.viewers[-1], [ALICE, BOB, HIDDEN])

	def test_every_document_has_a_room_of_its_own(self):
		room = handlers.viewers_room
		self.assertEqual(room("ToDo", "T-1"), room("ToDo", "T-1"))
		self.assertEqual(room("ToDo", 7), room("ToDo", "7"))
		self.assertNotEqual(room("ToDo", "T-1"), room("ToDo", "T-2"))
		self.assertTrue(room("ToDo", "2026/1").endswith('["ToDo", "2026/1"]'))
