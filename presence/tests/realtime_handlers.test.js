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

let web;

// Who may see whom while web.hidden are hidden on HIDDEN_ON.
function viewer_lists(doctype, users) {
	const hidden = (user) => doctype === HIDDEN_ON && web.hidden.includes(user);
	return Object.fromEntries(
		users.map((viewer) => [viewer, users.filter((u) => u === viewer || !hidden(u))])
	);
}

// The site's web server, as realtime/web_server.js answers for it.
mock.method(web_server, "user_of", async (socket) => socket.signed_in_as);
mock.method(web_server, "can_read", async () => true);
mock.method(web_server, "viewer_lists", async (site, doctype, users) => {
	assert.equal(site, "test_site");
	web.requests++;
	if (web.down) throw new Error("no answer");
	return { lists: viewer_lists(doctype, users), change_in: web.change_in };
});

const new_namespace = () => ({ name: "/test_site" });

// A socket as Frappe hands it to an app.
class Socket {
	constructor(nsp, user, set_up_others = () => {}) {
		this.nsp = nsp;
		this.signed_in_as = user;
		this.sent = [];
		this.events = new EventEmitter();
		// Frappe adds its listeners first, then every app in the order it was installed.
		const frappe_listener = () => this.sent.push(["doc_viewers", { users: ["from Frappe"] }]);
		for (const event of ["doc_open", "doc_close"]) this.on(event, frappe_listener);
		set_up_others(this);
		presence_handlers(this);
	}
	on(event, listener) {
		this.events.on(event, listener);
	}
	listeners(event) {
		return this.events.listeners(event);
	}
	removeListener(event, listener) {
		this.events.removeListener(event, listener);
	}
	emit(event, data) {
		this.sent.push([event, data]);
	}

	// What the client does.
	async send(event, ...args) {
		this.events.emit(event, ...args);
		await settle();
	}
	get viewers() {
		return this.sent.map(([, data]) => data.users);
	}
}

async function settle() {
	for (let i = 0; i < 5; i++) await new Promise((resolve) => setImmediate(resolve));
}

let nsp;
beforeEach(() => {
	web = { requests: 0, down: false, hidden: [HIDDEN], change_in: null };
	nsp = new_namespace();
});

test("viewers of a document see each other, without hidden users", async () => {
	const [alice, bob, hidden] = [ALICE, BOB, HIDDEN].map((user) => new Socket(nsp, user));
	for (const socket of [alice, bob, hidden]) await socket.send("doc_open", HIDDEN_ON, "S-1");
	assert.deepEqual(alice.viewers.at(-1), [ALICE, BOB]);
	assert.deepEqual(hidden.viewers.at(-1), [ALICE, BOB, HIDDEN]);
});

test("viewers are told when someone leaves", async () => {
	const [alice, bob, carol] = [ALICE, BOB, "carol@example.com"].map((u) => new Socket(nsp, u));
	for (const socket of [alice, bob, carol]) await socket.send("doc_open", "ToDo", "T-1");
	await carol.send("disconnect");
	assert.deepEqual(alice.viewers.at(-1), [ALICE, BOB]);
	await bob.send("doc_close", "ToDo", "T-1");
	assert.deepEqual(alice.viewers.at(-1), [ALICE]);
});

test("a client that opens a document always gets one answer", async () => {
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	await alice.send("doc_open", "ToDo", "T-1");
	assert.deepEqual(alice.viewers, [[ALICE]]);
	// Desk opens the document again on every refresh.
	for (const socket of [bob, bob]) await socket.send("doc_open", "ToDo", "T-1");
	assert.deepEqual(bob.viewers, [
		[ALICE, BOB],
		[ALICE, BOB],
	]);
	assert.deepEqual(alice.viewers, [[ALICE], [ALICE, BOB]]);
});

test("a hidden user makes no difference to what others are sent", async () => {
	const visit = async (hidden_too) => {
		const nsp = new_namespace();
		const [alice, bob, hidden] = [ALICE, BOB, HIDDEN].map((user) => new Socket(nsp, user));
		const hidden_does = async (event) => hidden_too && hidden.send(event, HIDDEN_ON, "S-1");
		await alice.send("doc_open", HIDDEN_ON, "S-1");
		await hidden_does("doc_open");
		await alice.send("doc_open", HIDDEN_ON, "S-1");
		await hidden_does("doc_close");
		await bob.send("doc_open", HIDDEN_ON, "S-1");
		await hidden_does("doc_open");
		await bob.send("doc_close", HIDDEN_ON, "S-1");
		await hidden_does("disconnect");
		return [alice.sent, bob.sent];
	};
	assert.deepEqual(await visit(true), await visit(false));
});

// Holds back calls to the web server until the test lets them through.
function hold(t, method) {
	const original = web_server[method];
	const held = [];
	t.mock.method(web_server, method, async (...args) => {
		await new Promise((resolve) => held.push(resolve));
		return original(...args);
	});
	return held;
}

test("the last list matches who is there, however long the answers take", async (t) => {
	const [alice, bob, carol] = [ALICE, BOB, "carol@example.com"].map((u) => new Socket(nsp, u));
	for (const socket of [alice, bob]) await socket.send("doc_open", "ToDo", "T-1");
	const held = hold(t, "viewer_lists");
	await carol.send("doc_open", "ToDo", "T-1");
	await bob.send("doc_close", "ToDo", "T-1");
	await carol.send("disconnect");
	// Latest first, as far as there is a choice.
	while (held.length) {
		held.pop()();
		await settle();
	}
	assert.deepEqual(alice.viewers.at(-1), [ALICE]);
	assert.ok(web.requests <= 4, "events that come together share an update");
});

test("a document that is closed before it is open stays closed", async (t) => {
	const [alice, bob, carol] = [ALICE, BOB, "carol@example.com"].map((u) => new Socket(nsp, u));
	await alice.send("doc_open", "ToDo", "T-1");
	const held = hold(t, "can_read");
	for (const socket of [bob, carol]) await socket.send("doc_open", "ToDo", "T-1");
	await bob.send("doc_close", "ToDo", "T-1");
	await carol.send("disconnect");
	for (const resolve of held) resolve();
	await settle();
	assert.deepEqual(alice.viewers, [[ALICE]]);
	assert.deepEqual([bob.sent, carol.sent], [[], []]);
});

test("viewers see each other again once the web server answers", async (t) => {
	t.mock.timers.enable({ apis: ["setTimeout"] });
	const warn = t.mock.method(console, "warn", () => {});
	const wait = async (seconds) => {
		t.mock.timers.tick(seconds * 1000);
		await settle();
	};
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	for (const socket of [alice, bob]) await socket.send("doc_open", "ToDo", "T-1");

	web.down = true;
	for (let i = 0; i < 4; i++) await bob.send("doc_open", "ToDo", "T-1");
	assert.deepEqual(alice.viewers.at(-1), [ALICE]);
	assert.equal(warn.mock.callCount(), 4);

	// What happens on the document in the meantime does not put the next try off.
	await wait(2);
	assert.equal(warn.mock.callCount(), 5);
	web.down = false;
	await wait(4);
	assert.deepEqual(alice.viewers.at(-1), [ALICE]);
	await wait(1);
	assert.deepEqual(alice.viewers.at(-1), [ALICE, BOB]);
	assert.deepEqual(bob.viewers.at(-1), [ALICE, BOB]);

	const { requests } = web;
	await wait(600);
	assert.equal(web.requests, requests);
});

test("lists on screen follow a time window as it starts and ends", async (t) => {
	t.mock.timers.enable({ apis: ["setTimeout"] });
	const day = 24 * 60 * 60;
	const wait = async (seconds) => {
		t.mock.timers.tick(seconds * 1000);
		await settle();
	};
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	Object.assign(web, { hidden: [], change_in: 60 });
	for (const socket of [alice, bob]) await socket.send("doc_open", HIDDEN_ON, "S-1");
	assert.deepEqual(alice.viewers.at(-1), [ALICE, BOB]);

	Object.assign(web, { hidden: [BOB], change_in: 40 * day });
	await wait(60);
	assert.deepEqual(alice.viewers.at(-1), [ALICE]);

	// Longer than one timer can wait, so it is taken a day at a time.
	Object.assign(web, { hidden: [], change_in: null });
	const { requests } = web;
	await wait(day);
	assert.deepEqual(alice.viewers.at(-1), [ALICE, BOB]);
	await wait(3 * day);
	assert.equal(web.requests, requests + 1);
});

test("nothing is tried again for a document that everyone has left", async (t) => {
	t.mock.timers.enable({ apis: ["setTimeout"] });
	t.mock.method(console, "warn", () => {});
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	web.down = true;
	for (const socket of [alice, bob]) await socket.send("doc_open", "ToDo", "T-1");
	Object.assign(web, { down: false, change_in: 60 });
	// Alice leaves while the last answer is still on its way.
	bob.send("doc_open", "ToDo", "T-1");
	alice.send("disconnect");
	await bob.send("disconnect");
	const { requests } = web;
	t.mock.timers.tick(600_000);
	await settle();
	assert.equal(web.requests, requests);
});

test("each client gets the name in the form it sent", async () => {
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	await alice.send("doc_open", "Log", 7);
	await bob.send("doc_open", "Log", "7");
	assert.deepEqual(alice.viewers.at(-1), [ALICE, BOB]);
	assert.equal(alice.sent.at(-1)[1].docname, 7);
	assert.equal(bob.sent.at(-1)[1].docname, "7");
});

test("every document has a key of its own", () => {
	const { document_key } = presence_handlers;
	assert.equal(document_key("ToDo", "T-1"), document_key("ToDo", "T-1"));
	assert.equal(document_key("ToDo", 7), document_key("ToDo", "7"));
	assert.notEqual(document_key("ToDo", "T-1"), document_key("ToDo", "T-2"));
	assert.deepEqual(JSON.parse(document_key("ToDo", "2026/1")), ["ToDo", "2026/1"]);
});

test("closing a document that was not open does nothing", async () => {
	const [alice, bob, carol] = [ALICE, BOB, "carol@example.com"].map((u) => new Socket(nsp, u));
	for (const socket of [alice, bob]) await socket.send("doc_open", "ToDo", "T-1");
	const [requests, sent] = [web.requests, alice.sent.length];
	await carol.send("doc_close", "ToDo", "T-1");
	assert.equal(web.requests, requests);
	assert.equal(alice.sent.length, sent);
});

test("only Frappe's listeners are replaced, not those of other apps", async () => {
	const heard = [];
	const alice = new Socket(nsp, ALICE, (socket) => {
		for (const app of ["first", "second"]) {
			socket.on("doc_open", (...document) => heard.push([app, ...document]));
			socket.on("doc_close", () => heard.push([app]));
		}
	});
	await alice.send("doc_open", "ToDo", "T-1");
	await alice.send("doc_close", "ToDo", "T-1");
	assert.deepEqual(alice.viewers, [[ALICE]]);
	assert.deepEqual(heard, [
		["first", "ToDo", "T-1"],
		["second", "ToDo", "T-1"],
		["first"],
		["second"],
	]);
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
	assert.equal(socket.sent.length, 0);
	for (const docname of [7, "\u{1F600}".repeat(140)])
		await socket.send("doc_open", "ToDo", docname);
	assert.equal(socket.sent.length, 2);
});

test("the log quotes the document and says why", async (t) => {
	t.mock.timers.enable({ apis: ["setTimeout"] });
	const warn = t.mock.method(console, "warn", () => {});
	const [alice, bob] = [ALICE, BOB].map((user) => new Socket(nsp, user));
	await alice.send("doc_open", "ToDo", "100%\nnew");
	web.down = true;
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
	assert.deepEqual([alice.viewers, bob.viewers], [[[ALICE]], []]);
});

test("nobody is a viewer until the web server says who they are", async (t) => {
	const warn = t.mock.method(console, "warn", () => {});
	t.mock.method(web_server, "user_of", async () => {
		throw new Error("no answer");
	});
	const alice = new Socket(nsp, ALICE);
	await alice.send("doc_open", "ToDo", "T-1");
	assert.equal(alice.sent.length, 0);
	assert.equal(warn.mock.callCount(), 1);
});
