// Copyright (c) 2026, Immanuel Raj and contributors
// For license information, please see license.txt

// Presence's handlers for Frappe's Node realtime server (socketio_backend "node", the default).
//
// Frappe loads apps/<app>/realtime/handlers.js for every socket on a site where the
// app is installed, after its own handlers. The Python server loads the twin of this
// file, presence/realtime/handlers.py.
//
// Frappe's own doc_open and doc_close listeners send every viewer's name to everyone
// in the room. To keep hidden users off the wire, Presence takes those two events over
// on each socket: Frappe's listeners are removed and replaced with the ones below.
// Each viewer is then sent their own list, worked out on the web server by
// presence.api.realtime.viewer_lists, the same rules the Python server and the REST API
// use (see web_server.js for how it is called). If those rules can't be fetched, each viewer
// is sent only themselves until they can: Presence fails closed.

const web_server = require("./web_server");

const TAKEN_OVER = ["doc_open", "doc_close"];

// The key of a document. It holds the DocType and the name as two separate values.
const document_key = (doctype, docname) => JSON.stringify([String(doctype), String(docname)]);

// The documents that are open now: namespace -> key -> { site, viewers, ... }.
// "viewers" maps each socket to { doctype, docname, seen }: the document as that client named
// it, and the viewer list it was last sent.
const open_documents = new WeakMap();

// Whether these can name a document. The length is only a guard against huge values.
const MAX_LENGTH = 1000;
const is_text = (value) => typeof value === "string" && value && value.length <= MAX_LENGTH;
const is_document = (doctype, docname) =>
	is_text(doctype) && (is_text(docname) || Number.isSafeInteger(docname));

function presence_handlers(socket) {
	// Frappe adds its own listeners before those of any app, so its listener is the first one.
	// The others belong to other apps and stay as they are, in the same order.
	for (const event of TAKEN_OVER) {
		const [frappe_listener] = socket.listeners(event);
		if (frappe_listener) socket.removeListener(event, frappe_listener);
	}

	// The keys of the documents this client has open.
	socket.presence_open_documents = new Set();
	// Those it wants to open, while the web server checks that it may: key -> latest request.
	const opening = new Map();

	socket.on("doc_open", async (doctype, docname) => {
		if (!is_document(doctype, docname)) return;

		const key = document_key(doctype, docname);
		const viewer = { doctype, docname, seen: null };
		if (!socket.presence_open_documents.has(key)) {
			opening.set(key, viewer);
			const allowed = await may_view(socket, doctype, docname);
			if (opening.get(key) !== viewer) return; // closed or opened again in the meantime
			opening.delete(key);
			if (!allowed) return;
			socket.presence_open_documents.add(key);
		}
		await open(socket, key, viewer);
	});

	socket.on("doc_close", async (doctype, docname) => {
		if (!is_document(doctype, docname)) return;

		const key = document_key(doctype, docname);
		opening.delete(key);
		// Nothing changes for anyone when this client did not have the document open.
		if (socket.presence_open_documents.delete(key)) await close(socket, key);
	});

	socket.on("disconnect", () => {
		opening.clear();
		for (const key of socket.presence_open_documents) close(socket, key);
	});
}

function open(socket, key, viewer) {
	if (!open_documents.has(socket.nsp)) open_documents.set(socket.nsp, new Map());
	const documents = open_documents.get(socket.nsp);
	if (!documents.has(key)) {
		const site = web_server.site_of(socket);
		const state = { timer: null, failures: 0, updating: false, changed: false };
		documents.set(key, { site, viewers: new Map(), ...state });
	}
	const document = documents.get(key);
	document.viewers.set(socket, viewer);
	return update_viewers(document);
}

async function close(socket, key) {
	const documents = open_documents.get(socket.nsp);
	const document = documents.get(key);
	document.viewers.delete(socket);
	if (document.viewers.size) return update_viewers(document);
	clearTimeout(document.timer);
	documents.delete(key);
}

// Looks at a document again without anyone opening or leaving it: when a time window starts or
// ends, or to try again after a failure. The wait grows with every try that fails.
const RETRY_SECONDS = [2, 5, 15, 60];
const LONGEST_WAIT = 24 * 60 * 60; // a timer can't wait longer than about 24 days

function look_again(document, seconds) {
	clearTimeout(document.timer);
	document.timer = null;
	if (typeof seconds !== "number" || !document.viewers.size) return;
	const wait = Math.min(Math.max(seconds, 0.1), LONGEST_WAIT) * 1000;
	document.timer = setTimeout(() => {
		document.timer = null;
		update_viewers(document);
	}, wait);
}

const retry_planned = (document) => document.failures > 0 && document.timer !== null;

// Whether this client may read the document. Also notes who the client is signed in as.
async function may_view(socket, doctype, docname) {
	try {
		const [user, allowed] = await Promise.all([
			socket.presence_user || web_server.user_of(socket),
			web_server.can_read(socket, doctype, String(docname)),
		]);
		socket.presence_user = user;
		return allowed;
	} catch (err) {
		warn("could not check who may view", doctype, docname, err);
		return false;
	}
}

function warn(what, doctype, docname, err) {
	console.warn(`presence: ${what}`, JSON.stringify([doctype, docname]), err.message);
}

const same_users = (a, b) => a.length === b.length && a.every((user) => b.includes(user));

// One update of a document runs at a time. What changes meanwhile is picked up by one more, so
// the last thing everyone is sent always matches who is there.
async function update_viewers(document) {
	document.changed = true;
	if (document.updating) return;
	document.updating = true;
	while (document.changed && document.viewers.size) {
		document.changed = false;
		await send_viewers(document);
	}
	document.updating = false;
}

// Tells the viewers of a document who else is viewing it.
//
// A client that opens a document always gets one answer. After that it is only told when its
// own list changes, whoever comes or goes.
async function send_viewers(document) {
	const { site, viewers } = document;
	const asked = [...viewers];
	const [[, { doctype, docname }]] = asked;
	const users = [...new Set(asked.map(([socket]) => socket.presence_user))];
	let lists = {};
	try {
		const answer = await web_server.viewer_lists(site, doctype, users);
		lists = answer.lists;
		document.failures = 0;
		look_again(document, answer.change_in);
	} catch (err) {
		warn("could not work out the viewers of", doctype, docname, err);
		if (!retry_planned(document)) {
			look_again(document, RETRY_SECONDS[document.failures] ?? RETRY_SECONDS.at(-1));
			document.failures++;
		}
	}

	for (const [socket, viewer] of asked) {
		if (viewers.get(socket) !== viewer) continue; // closed or opened again in the meantime

		const user = socket.presence_user;
		const list = Array.isArray(lists[user]) ? lists[user] : [user];
		if (viewer.seen && same_users(list, viewer.seen)) continue;
		viewer.seen = list;
		const { doctype, docname } = viewer;
		socket.emit("doc_viewers", { doctype, docname, users: list });
	}
}

module.exports = presence_handlers;
module.exports.document_key = document_key;
