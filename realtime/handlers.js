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
// is sent only themselves: Presence fails closed.

const web_server = require("./web_server");

const TAKEN_OVER = ["doc_open", "doc_close"];

// Presence keeps the viewers of each document in a room of its own. The key holds the DocType
// and the name as two separate values.
const viewers_room = (doctype, docname) =>
	"presence_viewers:" + JSON.stringify([String(doctype), String(docname)]);

// Whether these can name a document. The length is only a guard against huge values.
const MAX_LENGTH = 1000;
const is_text = (value) => typeof value === "string" && value && value.length <= MAX_LENGTH;
const is_document = (doctype, docname) =>
	is_text(doctype) && (is_text(docname) || Number.isSafeInteger(docname));

function presence_handlers(socket) {
	for (const event of TAKEN_OVER) socket.removeAllListeners(event);

	// Kept apart from Frappe's socket.subscribed_documents, so Frappe's own
	// disconnect listener has nothing to announce.
	socket.presence_open_documents = [];

	socket.on("doc_open", async (doctype, docname) => {
		if (!is_document(doctype, docname)) return;

		const room = viewers_room(doctype, docname);
		if (!socket.rooms.has(room)) {
			if (!(await may_view(socket, doctype, docname))) return;
			socket.join(room);
			socket.presence_open_documents.push([doctype, docname]);
		}
		await notify_doc_viewers(socket, doctype, docname);
	});

	socket.on("doc_close", (doctype, docname) => {
		if (!is_document(doctype, docname)) return;

		const room = viewers_room(doctype, docname);
		// Nothing changes for anyone when this client did not have the document open.
		if (!socket.rooms.has(room)) return;
		socket.leave(room);
		socket.presence_open_documents = socket.presence_open_documents.filter(
			([dt, dn]) => !(dt === doctype && dn === docname)
		);
		notify_doc_viewers(socket, doctype, docname);
	});

	socket.on("disconnect", () => {
		for (const [doctype, docname] of socket.presence_open_documents) {
			notify_doc_viewers(socket, doctype, docname);
		}
	});
}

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

async function notify_doc_viewers(socket, doctype, docname) {
	const room = viewers_room(doctype, docname);
	const user_by_sid = new Map();
	for (const sid of socket.nsp.adapter.rooms.get(room) || []) {
		const peer = socket.nsp.sockets.get(sid);
		if (peer?.presence_user) user_by_sid.set(sid, peer.presence_user);
	}

	const users = [...new Set(user_by_sid.values())];
	// Same as Frappe: a lone viewer gets no update about themselves.
	if (users.length === 1 && users[0] === socket.presence_user) return;

	let lists = {};
	try {
		lists = await web_server.viewer_lists(socket, doctype, users);
	} catch (err) {
		warn("could not work out the viewers of", doctype, docname, err);
	}

	for (const [sid, user] of user_by_sid) {
		socket.nsp.to(sid).emit("doc_viewers", {
			doctype,
			docname,
			users: Array.isArray(lists[user]) ? lists[user] : [user],
		});
	}
}

module.exports = presence_handlers;
module.exports.viewers_room = viewers_room;
