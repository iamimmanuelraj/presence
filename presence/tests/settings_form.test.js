// Copyright (c) 2026, Immanuel Raj and contributors
// For license information, please see license.txt

// What the Presence Settings form shows and asks for, worked out from the conditions in the
// DocType files the way Desk does it. Runs without a site:
//
//     node --test presence/tests/*.test.js

const assert = require("node:assert/strict");
const { test } = require("node:test");

const doctypes = {};
for (const name of ["presence_settings", "presence_user"]) {
	doctypes[name] = require(`../presence/doctype/${name}/${name}.json`);
}

function holds(doctype, fieldname, condition, doc, parent = doc) {
	const field = doctypes[doctype].fields.find((field) => field.fieldname === fieldname);
	const expression = field[condition];
	if (!expression.startsWith("eval:")) return Boolean(doc[expression]);
	return Boolean(new Function("doc", "parent", `return ${expression.slice(5)}`)(doc, parent));
}

test("nothing in a section is required while Presence is off", () => {
	const settings = {
		user_scope: "Selected Users",
		doctype_scope: "Selected DocTypes",
		schedule: "Daily Time Window",
	};
	const row = { own_window: 1 };
	const field = doctypes.presence_user.fields.find((field) => field.fieldname === "user");
	assert.ok(!field.reqd); // that would count while Presence is off, too
	for (const enabled of [0, 1]) {
		const doc = { ...settings, enabled };
		for (const fieldname of ["users", "doctypes", "from_time", "to_time"]) {
			const required = holds("presence_settings", fieldname, "mandatory_depends_on", doc);
			assert.equal(required, Boolean(enabled), fieldname);
		}
		for (const fieldname of ["user", "from_time", "to_time"]) {
			const required = holds("presence_user", fieldname, "mandatory_depends_on", row, doc);
			assert.equal(required, Boolean(enabled), `the row's ${fieldname}`);
		}
	}
});

test("the days are shown when a schedule or a user's own window uses them", () => {
	const row = (own_window) => ({ own_window });
	for (const [shown, schedule, user_scope, users] of [
		[false, "Always", "Everyone", []],
		[true, "Daily Time Window", "Everyone", []],
		[false, "Always", "Selected Users", undefined],
		[false, "Date and Time Range", "Selected Users", [row(0)]],
		[true, "Date and Time Range", "Selected Users", [row(0), row(1)]],
		[false, "Always", "Everyone Except Selected Users", [row(1)]],
	]) {
		const doc = { schedule, user_scope, users };
		for (const fieldname of ["days_column_break", "days_label", "monday", "sunday"]) {
			assert.equal(
				holds("presence_settings", fieldname, "depends_on", doc),
				shown,
				fieldname
			);
		}
	}
});

test("the Users table offers portal users", () => {
	const queries = {};
	const frm = {
		doc: {},
		set_query: (...args) => (queries[args[0]] = args.at(-1)),
		set_intro: () => {},
	};
	const handlers = {};
	global.frappe = { ui: { form: { on: (doctype, events) => (handlers[doctype] = events) } } };
	require("../presence/doctype/presence_settings/presence_settings.js");
	handlers["Presence Settings"].refresh(frm);
	assert.equal(queries.user().filters.ignore_user_type, 1);
});
