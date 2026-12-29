// Copyright (c) 2026, Immanuel Raj and contributors
// For license information, please see license.txt

// Unit tests for realtime/handlers.js, the handlers for Frappe's Node realtime server,
// on stand-ins for the realtime server's sockets. No bench is needed:
//
//   node --test presence/tests/realtime_handlers.test.js
//
// presence/tests/test_realtime_handlers.py checks the same things on the Python twin.
// presence/tests/realtime_e2e.js runs the real servers.

const { test, beforeEach } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");

const presence_handlers = require("../../realtime/handlers.js");

const HIDDEN = "hidden@example.com";
const ALICE = "alice@example.com";
const BOB = "bob@example.com";
const HIDDEN_ON = "Slip";

// What presence.api.realtime.viewer_lists answers when HIDDEN is hidden on HIDDEN_ON.
function viewer_lists(doctype, users) {
	const hidden = (user) => doctype === HIDDEN_ON && user === HIDDEN;
	return Object.fromEntries(
		users.map((viewer) => [viewer, users.filter((u) => u === viewer || !hidden(u))])
	);
}

class Namespace {
	constructor() {
		this.name = "/test_site";
		this.sockets = new Map();
		this.adapter = { rooms: new Map() };
	}
	to(sid) {
		return { emit: (event, data) => this.sockets.get(sid)?.sent.push([event, data]) };
	}
}

let next_id = 0;

// A socket as Frappe hands it to an app: signed in, with Frappe's own helpers on it.
class Socket {
	constructor(nsp, user) {
		this.id = `socket-${++next_id}`;
		this.nsp = nsp;
		this.user = user;
		this.sent = [];
		this.events = new EventEmitter();
		this.rooms = new Set([this.id]);
		nsp.sockets.set(this.id, this);
		presence_handlers(this);
	}
	on(event, listener) {
		this.events.on(event, listener);
	}
	removeAllListeners(event) {
		this.events.removeAllListeners(event);
	}
	join(room) {
		this.rooms.add(room);
		const { rooms } = this.nsp.adapter;
		rooms.set(room, (rooms.get(room) || new Set()).add(this.id));
	}
	leave(room) {
		this.rooms.delete(room);
		this.nsp.adapter.rooms.get(room)?.delete(this.id);
	}
	async has_permission() {}
	async frappe_request(path, args) {
		const message = viewer_lists(args.doctype, JSON.parse(args.users));
		return { ok: true, json: async () => ({ message }) };
	}

	// What the client does.
	async send(event, ...args) {
		this.events.emit(event, ...args);
		await settle();
	}
	get viewers() {
		return this.sent
			.filter(([event]) => event === "doc_viewers")
			.map(([, data]) => data.users);
	}
}

const settle = () => new Promise((resolve) => setTimeout(resolve, 5));

let nsp;
beforeEach(() => {
	nsp = new Namespace();
});

test("viewers of a document see each other, without hidden users", async () => {
	const [alice, bob, hidden] = [ALICE, BOB, HIDDEN].map((user) => new Socket(nsp, user));
	for (const socket of [alice, bob, hidden]) await socket.send("doc_open", HIDDEN_ON, "S-1");
	assert.deepEqual(alice.viewers.at(-1), [ALICE, BOB]);
	assert.deepEqual(hidden.viewers.at(-1), [ALICE, BOB, HIDDEN]);
});

test("every document has a room of its own", () => {
	const { viewers_room } = presence_handlers;
	assert.equal(viewers_room("ToDo", "T-1"), viewers_room("ToDo", "T-1"));
	assert.equal(viewers_room("ToDo", 7), viewers_room("ToDo", "7"));
	assert.notEqual(viewers_room("ToDo", "T-1"), viewers_room("ToDo", "T-2"));
	assert.match(viewers_room("ToDo", "2026/1"), /\["ToDo","2026\/1"\]$/);
});
