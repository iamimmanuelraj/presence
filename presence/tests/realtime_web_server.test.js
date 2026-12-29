// Copyright (c) 2026, Immanuel Raj and contributors
// For license information, please see license.txt

// How Presence's Node realtime handlers call the site's web server:
//
//   node --test presence/tests/realtime_web_server.test.js

const { test, before, after } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const http = require("node:http");
const os = require("node:os");
const path = require("node:path");

const web_server = require("../../realtime/web_server.js");
const { web_server_url } = web_server;

test("the address comes from the bench's configuration", () => {
	for (const [conf, url] of [
		[{}, "http://127.0.0.1:8000"],
		[{ webserver_port: 8001 }, "http://127.0.0.1:8001"],
		[{ webserver_host: "web", webserver_port: 8001 }, "http://web:8001"],
		[{ webserver_host: "web" }, "http://web:8000"],
		[{ webserver_host: "http://web:9001/", webserver_port: 8001 }, "http://web:9001"],
		[{ webserver_host: "https://web" }, "https://web"],
		[{ webserver_host: "https://web", webserver_port: 8001 }, "https://web:8001"],
		[{ webserver_host: "https://web:443", webserver_port: 8001 }, "https://web"],
		[{ webserver_host: "web:80", webserver_port: 8001 }, "http://web"],
		[{ webserver_host: "[::1]", webserver_port: 8001 }, "http://[::1]:8001"],
		[{ webserver_host: "web", webserver_port: 80, socketio_port: 80 }, "http://web"],
	]) {
		assert.equal(web_server_url(conf), url);
	}
	assert.throws(
		() => web_server_url({ webserver_port: 80, socketio_port: 80 }),
		/set webserver_host/
	);
});

// The rest runs against a stand-in web server, with the bench's files in a folder of their own.
let folder, server, main, answer;
const calls = [];

before(async () => {
	server = http.createServer(async (req, res) => {
		const body = Buffer.concat(await req.toArray()).toString();
		calls.push({ url: req.url, headers: req.headers, body });
		const [status, message] = answer(req);
		res.writeHead(status, { "Content-Type": "application/json" });
		res.end(JSON.stringify({ message }));
	});
	await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
	folder = fs.mkdtempSync(path.join(os.tmpdir(), "presence-"));
	fs.writeFileSync(
		path.join(folder, "node_utils.js"),
		`const store = {};
		exports.get_conf = () => ({ webserver_port: ${server.address().port} });
		exports.get_redis_subscriber = () => ({
			on() {},
			isOpen: true,
			get: async (key) => store[key],
			set: async (key, value) => (store[key] ??= value),
		});`
	);
	main = require.main.filename;
	require.main.filename = path.join(folder, "socketio.js");
});

after(() => {
	require.main.filename = main;
	server.close();
	fs.rmSync(folder, { recursive: true });
});

const socket = { nsp: { name: "/erp.example.com" }, sid: "abc" };

test("every call goes there, for the right site", async () => {
	const lists = { lists: { a: ["a"] }, change_in: null };
	answer = (req) => [200, req.url.includes("viewer_lists") ? lists : "a"];
	calls.length = 0;
	assert.equal(await web_server.user_of(socket), "a");
	assert.equal(await web_server.can_read(socket, "ToDo", "T/1"), true);
	assert.deepEqual(await web_server.viewer_lists("erp.example.com", "ToDo", ["a"]), lists);
	assert.deepEqual(
		calls.map(({ headers }) => headers["x-frappe-site-name"]),
		Array(3).fill("erp.example.com")
	);
	// The first two are the client's own. The last is Presence's, signed with the secret.
	assert.deepEqual(
		calls.map(({ headers }) => [headers.cookie, headers["x-presence-secret"]?.length]),
		[
			["sid=abc", undefined],
			["sid=abc", undefined],
			[undefined, 32],
		]
	);
});

test("a refusal is an answer, and a failure is not", async () => {
	answer = () => [403];
	assert.equal(await web_server.user_of(socket), "Guest");
	assert.equal(await web_server.can_read(socket, "ToDo", "T-1"), false);
	await assert.rejects(web_server.viewer_lists("erp.example.com", "ToDo", ["a"]), /HTTP 403/);
	answer = () => [404];
	assert.equal(await web_server.can_read(socket, "ToDo", "T-1"), false);
	await assert.rejects(web_server.user_of(socket), /HTTP 404/);
	answer = () => [502];
	await assert.rejects(web_server.user_of(socket), /HTTP 502/);
	await assert.rejects(web_server.can_read(socket, "ToDo", "T-1"), /HTTP 502/);
});

test("any number of viewers fits", async () => {
	answer = () => [200, { lists: {}, change_in: null }];
	const users = Array.from(
		{ length: 1000 },
		(_, i) => `someone.with.a.long.name.${i}@example.com`
	);
	calls.length = 0;
	await web_server.viewer_lists("erp.example.com", "ToDo", users);
	assert.equal(calls[0].url, "/api/method/presence.api.realtime.viewer_lists");
	assert.deepEqual(JSON.parse(calls[0].body), { doctype: "ToDo", users });
});
