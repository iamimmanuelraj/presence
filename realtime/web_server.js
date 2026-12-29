// Copyright (c) 2026, Immanuel Raj and contributors
// For license information, please see license.txt

// How Presence's Node realtime handlers call the site's web server.
//
// The address is webserver_host and webserver_port from the bench's configuration, or this
// machine when webserver_host is not set. The call for viewer lists is signed with a secret
// that Presence shares with the web server through Redis.

const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");

const SECRET_KEY = "presence_realtime_secret"; // the same as in presence/api/realtime.py
const TIMEOUT = 10_000;

// Frappe's own helpers. The realtime server is started from apps/frappe/socketio.js, which
// also works for a soft-linked checkout of Presence that has no Frappe next to it.
function node_utils() {
	const main = path.join(path.dirname(require.main?.filename || ""), "node_utils.js");
	const beside = path.resolve(__dirname, "..", "..", "frappe", "node_utils.js");
	return require(fs.existsSync(main) ? main : beside);
}

function web_server_url({ webserver_host, webserver_port, socketio_port }) {
	if (!webserver_host && webserver_port && webserver_port == socketio_port) {
		// The realtime server itself has this port here, so the web server is somewhere else.
		throw new Error("set webserver_host in common_site_config.json to reach the web server");
	}
	const host = webserver_host || "127.0.0.1";
	const has_scheme = host.includes("://");
	const url = new URL(has_scheme ? host : `http://${host}`);
	// Not url.port, which is empty for a scheme's own port.
	const has_port = /^(.*:\/\/)?[^/]*:\d+(\/|$)/.test(host);
	if (!has_port) url.port = webserver_port || (has_scheme ? "" : 8000);
	return url.origin;
}

async function within(milliseconds, promise, message) {
	let timer;
	const timeout = new Promise((resolve, reject) => {
		timer = setTimeout(() => reject(new Error(message)), milliseconds);
	});
	try {
		return await Promise.race([promise, timeout]);
	} finally {
		clearTimeout(timer);
	}
}

let redis;
async function read_secret() {
	if (!redis) {
		redis = node_utils().get_redis_subscriber("redis_queue");
		redis.on("error", (err) => console.warn("presence: redis error", err.message));
	}
	if (!redis.isOpen) await redis.connect();
	const secret = await redis.get(SECRET_KEY);
	if (secret) return secret;
	// NX: the first writer wins, so the web server and this one can't end up with two secrets.
	await redis.set(SECRET_KEY, crypto.randomBytes(16).toString("hex"), { NX: true });
	return redis.get(SECRET_KEY);
}

const shared_secret = () => within(TIMEOUT, read_secret(), "Redis did not answer");

async function call(socket, method, args, headers = {}) {
	const base = web_server_url(node_utils().get_conf());
	// The client's own session, as Frappe sends it.
	const session = socket.authorization_header
		? { Authorization: socket.authorization_header }
		: { Cookie: `sid=${socket.sid}` };
	const site = socket.nsp.name.slice(1); // the namespace is the site's name
	try {
		return await fetch(`${base}/api/method/${method}?${new URLSearchParams(args)}`, {
			headers: { ...session, ...headers, "X-Frappe-Site-Name": site },
			signal: AbortSignal.timeout(TIMEOUT),
		});
	} catch (err) {
		throw new Error(`no answer from ${base}: ${err.cause?.message || err.message}`);
	}
}

async function message_of(res) {
	if (!res.ok) throw new Error(`the web server answered HTTP ${res.status}`);
	return (await res.json()).message;
}

// The user this client is signed in as.
async function user_of(socket) {
	const res = await call(socket, "frappe.auth.get_logged_user");
	return [401, 403].includes(res.status) ? "Guest" : message_of(res);
}

async function can_read(socket, doctype, name) {
	const res = await call(socket, "frappe.realtime.has_permission", { doctype, name });
	// 404: there is no such document.
	return ![401, 403, 404].includes(res.status) && Boolean(await message_of(res));
}

// Which of these users each of them may see.
async function viewer_lists(socket, doctype, users) {
	const res = await call(
		socket,
		"presence.api.realtime.viewer_lists",
		{ doctype, users: JSON.stringify(users) },
		{ "X-Presence-Secret": await shared_secret() }
	);
	const lists = await message_of(res);
	if (!lists) throw new Error("the web server gave no viewer lists");
	return lists;
}

module.exports = { can_read, user_of, viewer_lists, web_server_url };
