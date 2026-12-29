// Copyright (c) 2026, Immanuel Raj and contributors
// For license information, please see license.txt

// Unit tests for realtime/handlers.js, the handlers for Frappe's Node realtime server,
// on stand-ins for the realtime server's sockets. No bench is needed:
//
//   node --test presence/tests/realtime_handlers.test.js
//
// presence/tests/test_realtime_handlers.py checks the same things on the Python twin.
// presence/tests/realtime_e2e.js runs the real servers.

const { test, beforeEach, mock } = require("node:test");
const assert = require("node:assert/strict");
const { EventEmitter } = require("node:events");
const { format } = require("node:util");

const presence_handlers = require("../../realtime/handlers.js");
const web_server = require("../../realtime/web_server.js");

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

// The site's web server, as realtime/web_server.js answers for it.
mock.method(web_server, "user_of", async (socket) => socket.signed_in_as);
mock.method(web_server, "can_read", async () => true);
mock.method(web_server, "viewer_lists", async ({ nsp }, doctype, users) => {
	nsp.requests++;
	if (nsp.web_server_down) throw new Error("no answer");
	return viewer_lists(doctype, users);
});

class Namespace {
	constructor() {
		this.name = "/test_site";
		this.sockets = new Map();
		this.adapter = { rooms: new Map() };
		this.requests = 0;
		this.web_server_down = false;
	}
	to(sid) {
		return { emit: (event, data) => this.sockets.get(sid)?.sent.push([event, data]) };
	}
}

let next_id = 0;

// A socket as Frappe hands it to an app.
class Socket {
	constructor(nsp, user) {
		this.id = `socket-${++next_id}`;
		this.nsp = nsp;
		this.signed_in_as = user;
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

test("closing a document that was not open does nothing", async () => {
	const [alice, bob, carol] = [ALICE, BOB, "carol@example.com"].map((u) => new Socket(nsp, u));
	for (const socket of [alice, bob]) await socket.send("doc_open", "ToDo", "T-1");
	const [requests, sent] = [nsp.requests, alice.sent.length];
	await carol.send("doc_close", "ToDo", "T-1");
	assert.equal(nsp.requests, requests);
	assert.equal(alice.sent.length, sent);
});

test("events that don't name a document are ignored", async () => {
	const socket = new Socket(nsp, ALICE);
	for (const args of [
		[],
		["ToDo"],
		["ToDo", ""],
		["ToDo", null],
		["ToDo", {}],
		["ToDo", ["a"]],
		[["ToDo"], "a"],
		["ToDo", "a".repeat(1001)],
		["T".repeat(1001), "a"],
	]) {
		await socket.send("doc_open", ...args);
		await socket.send("doc_close", ...args);
	}
	assert.equal(nsp.adapter.rooms.size, 0);
	for (const docname of [7, "\u{1F600}".repeat(140)])
		await socket.send("doc_open", "ToDo", docname);
	assert.equal(nsp.adapter.rooms.size, 2);
});

test("the log quotes the document and says why", async (t) => {
	const warn = t.mock.method(console, "warn", () => {});
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	await alice.send("doc_open", "ToDo", "100%\nnew");
	nsp.web_server_down = true;
	await bob.send("doc_open", "ToDo", "100%\nnew");
	assert.equal(warn.mock.callCount(), 1);
	assert.equal(
		format(...warn.mock.calls[0].arguments),
		'presence: could not work out the viewers of ["ToDo","100%\\nnew"] no answer'
	);
});

test("a client that may not read the document is not a viewer", async (t) => {
	t.mock.method(web_server, "can_read", async (socket) => socket.signed_in_as !== BOB);
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	for (const socket of [alice, bob]) await socket.send("doc_open", "ToDo", "T-1");
	assert.deepEqual([alice.viewers, bob.viewers], [[], []]);
});

test("nobody is a viewer until the web server says who they are", async (t) => {
	const warn = t.mock.method(console, "warn", () => {});
	t.mock.method(web_server, "user_of", async () => {
		throw new Error("no answer");
	});
	const alice = new Socket(nsp, ALICE);
	await alice.send("doc_open", "ToDo", "T-1");
	assert.equal(nsp.adapter.rooms.size, 0);
	assert.equal(warn.mock.callCount(), 1);
});
