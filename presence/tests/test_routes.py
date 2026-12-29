# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""Hiding holds on every route a client can use.

- View history: the form load that Desk and the SDKs call (getdoc), Frappe's
  deferred insert, the REST resource API, the RPC list method and get_count.
- Live viewers: the endpoint the Node realtime server asks, per recipient,
  with exempt roles, and its shared-secret guard.

The realtime servers themselves are exercised end to end by
presence/tests/realtime_e2e.js against a running bench (see the README)."""

import json

import frappe
from frappe.deferred_insert import insert_record
from frappe.desk.form.load import getdoc
from frappe.tests import IntegrationTestCase
from frappe.tests.test_api import FrappeAPITestCase
from frappe.utils.background_jobs import get_redis_connection_without_auth

from presence import visibility as v
from presence.api.realtime import SECRET_HEADER, get_shared_secret
from presence.tests.utils import (
	AUDITOR_ROLE,
	ROLE,
	TRACKED_DOCTYPE,
	keep_settings,
	make_doctype,
	make_role,
	make_user,
	set_settings,
)

HIDDEN = "presence-hidden@example.com"
VISIBLE = "presence-visible@example.com"
AUDITOR = "presence-auditor@example.com"


def setup_fixtures():
	make_role(ROLE)
	make_role(AUDITOR_ROLE)
	make_user(HIDDEN)
	make_user(VISIBLE)
	make_user(AUDITOR, roles=(ROLE, AUDITOR_ROLE))
	make_doctype(TRACKED_DOCTYPE)


def view_logs(doc) -> list[str]:
	return frappe.get_all(
		"View Log",
		filters={"reference_doctype": doc.doctype, "reference_name": doc.name},
		pluck="viewed_by",
	)


class TestViewHistory(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		keep_settings(cls)
		setup_fixtures()

	def setUp(self):
		frappe.set_user("Administrator")
		self.doc = frappe.get_doc({"doctype": TRACKED_DOCTYPE, "title": "Pricing"}).insert()

	def tearDown(self):
		frappe.set_user("Administrator")

	def open_as(self, user):
		frappe.set_user(user)
		getdoc(self.doc.doctype, self.doc.name)
		docinfo = frappe.response.get("docinfo") or {}
		frappe.set_user("Administrator")
		return [row.owner for row in docinfo.get("views", [])]

	def test_feature_off_keeps_views(self):
		set_settings(enabled=1, hide_live_viewers=1)
		self.open_as(HIDDEN)
		self.assertIn(HIDDEN, view_logs(self.doc))

	def test_master_switch_off_keeps_views(self):
		set_settings(enabled=0, hide_view_history=1)
		self.open_as(HIDDEN)
		self.assertIn(HIDDEN, view_logs(self.doc))

	def deleted_views(self):
		return frappe.db.count("Deleted Document", {"deleted_doctype": "View Log"})

	def test_selected_user_view_is_not_kept(self):
		before = self.deleted_views()
		set_settings(enabled=1, hide_view_history=1, user_scope=v.USERS_SELECTED, users=[{"user": HIDDEN}])
		self.open_as(HIDDEN)
		self.open_as(VISIBLE)
		self.assertEqual(view_logs(self.doc), [VISIBLE])
		# Desk's form sidebar reads the same docinfo the SDKs get.
		self.assertNotIn(HIDDEN, self.open_as(VISIBLE))
		self.assertEqual(self.deleted_views(), before)

	def test_except_mode_keeps_only_listed_users(self):
		set_settings(enabled=1, hide_view_history=1, user_scope=v.USERS_EXCEPT, users=[{"user": VISIBLE}])
		self.open_as(HIDDEN)
		self.open_as(VISIBLE)
		self.assertEqual(view_logs(self.doc), [VISIBLE])

	def test_doctype_scope(self):
		set_settings(
			enabled=1,
			hide_view_history=1,
			doctype_scope=v.DOCTYPES_EXCEPT,
			doctypes=[{"document_type": TRACKED_DOCTYPE}],
		)
		self.open_as(HIDDEN)
		self.assertIn(HIDDEN, view_logs(self.doc))

		set_settings(
			enabled=1,
			hide_view_history=1,
			doctype_scope=v.DOCTYPES_SELECTED,
			doctypes=[{"document_type": TRACKED_DOCTYPE}],
		)
		frappe.db.delete("View Log", {"reference_name": self.doc.name})
		self.open_as(HIDDEN)
		self.assertNotIn(HIDDEN, view_logs(self.doc))

	def test_schedule_is_judged_at_the_moment_of_the_view(self):
		set_settings(
			enabled=1,
			hide_view_history=1,
			schedule=v.SCHEDULE_RANGE,
			from_datetime="2026-01-14 10:00:00",
			to_datetime="2026-01-14 11:00:00",
		)
		# Logged today, long after the views: Frappe can defer these inserts.
		for at, kept in (("09:59:00", True), ("10:30:00", False), ("11:00:00", True)):
			with self.subTest(at):
				self.insert_later(HIDDEN, creation=f"2026-01-14 {at}")
				self.assertEqual(HIDDEN in view_logs(self.doc), kept)
				frappe.db.delete("View Log", {"reference_name": self.doc.name})

	def insert_later(self, user, **values):
		"""Log a view the way Frappe's scheduler does for a view that it deferred."""
		view = {"viewed_by": user, "reference_doctype": self.doc.doctype, "reference_name": self.doc.name}
		insert_record({"doctype": "View Log", **view, **values}, "View Log")

	def test_deferred_insert_route(self):
		"""Frappe defers View Log inserts on read replicas and flushes them later."""
		set_settings(enabled=1, hide_view_history=1, user_scope=v.USERS_SELECTED, users=[{"user": HIDDEN}])
		for user in (HIDDEN, VISIBLE):
			self.insert_later(user)
		self.assertEqual(view_logs(self.doc), [VISIBLE])


class TestViewHistoryOverHTTP(FrappeAPITestCase):
	"""The REST and RPC routes the JS and React SDKs use.

	The test client answers on its own database connection, so these tests
	commit their data and remove it afterwards."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		keep_settings(cls)
		setup_fixtures()
		frappe.db.commit()  # nosemgrep: the test client reads through its own connection

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("View Log", {"reference_doctype": TRACKED_DOCTYPE})
		frappe.db.delete(TRACKED_DOCTYPE)
		set_settings()
		frappe.db.commit()  # nosemgrep
		super().tearDown()

	def test_no_list_update_names_the_hidden_viewer(self):
		"""What the realtime server hears, and would pass on to every open View Log list."""
		doc = frappe.get_doc({"doctype": TRACKED_DOCTYPE, "title": "Budget"}).insert()
		set_settings(enabled=1, hide_view_history=1, user_scope=v.USERS_SELECTED, users=[{"user": HIDDEN}])
		frappe.db.commit()  # nosemgrep

		with get_redis_connection_without_auth().pubsub(ignore_subscribe_messages=True) as events:
			events.subscribe("events")
			events.get_message(timeout=1)  # the subscription itself
			for user in (HIDDEN, VISIBLE):
				with self.set_user(user):
					getdoc(doc.doctype, doc.name)
					frappe.db.commit()  # nosemgrep: Frappe sends the updates after a commit
			heard = []
			while event := events.get_message(timeout=0.5):
				heard.append(json.loads(event["data"]))

		heard = [event for event in heard if event["namespace"] == frappe.local.site]
		updates = [event["message"] for event in heard if event["event"] == "list_update"]
		viewers = [update["user"] for update in updates if update["doctype"] == "View Log"]
		self.assertEqual(viewers, [VISIBLE])

	def test_rest_and_rpc_never_return_hidden_views(self):
		frappe.set_user("Administrator")
		doc = frappe.get_doc({"doctype": TRACKED_DOCTYPE, "title": "Roadmap"}).insert()
		set_settings(enabled=1, hide_view_history=1, user_scope=v.USERS_SELECTED, users=[{"user": HIDDEN}])
		for user in (HIDDEN, VISIBLE):
			frappe.set_user(user)
			getdoc(doc.doctype, doc.name)
		frappe.set_user("Administrator")
		sid = self.sid  # signs in on this connection, so commit before the client asks
		frappe.db.commit()  # nosemgrep

		filters = frappe.as_json([["reference_name", "=", doc.name]])

		res = self.get(self.resource("View Log"), {"sid": sid, "filters": filters, "fields": '["viewed_by"]'})
		self.assertEqual(res.status_code, 200)
		self.assertEqual([r["viewed_by"] for r in res.json["data"]], [VISIBLE])

		res = self.get(
			self.method("frappe.client.get_list"),
			{"sid": sid, "doctype": "View Log", "filters": filters, "fields": '["viewed_by"]'},
		)
		self.assertEqual([r["viewed_by"] for r in res.json["message"]], [VISIBLE])

		res = self.get(
			self.method("frappe.client.get_count"),
			{"sid": sid, "doctype": "View Log", "filters": filters},
		)
		self.assertEqual(res.json.get("message"), 1, res.json)

		res = self.get(
			self.method("frappe.desk.form.load.getdoc"),
			{"sid": sid, "doctype": doc.doctype, "name": doc.name},
		)
		self.assertEqual(res.status_code, 200)
		self.assertNotIn(HIDDEN, [row["owner"] for row in res.json["docinfo"]["views"]])


class TestLiveViewerLists(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		keep_settings(cls)
		setup_fixtures()

	def lists(self, doctype=TRACKED_DOCTYPE):
		return v.live_viewers(doctype, [HIDDEN, VISIBLE, AUDITOR])["lists"]

	def test_off_everyone_sees_everyone(self):
		set_settings(enabled=1, hide_view_history=1)
		for seen in self.lists().values():
			self.assertEqual(seen, [HIDDEN, VISIBLE, AUDITOR])

	def test_hidden_user_is_seen_only_by_themselves_and_exempt_roles(self):
		set_settings(
			enabled=1,
			hide_live_viewers=1,
			user_scope=v.USERS_SELECTED,
			users=[{"user": HIDDEN}],
			exempt_roles=[{"role": AUDITOR_ROLE}],
		)
		lists = self.lists()
		self.assertEqual(lists[VISIBLE], [VISIBLE, AUDITOR])
		self.assertEqual(lists[HIDDEN], [HIDDEN, VISIBLE, AUDITOR])
		self.assertEqual(lists[AUDITOR], [HIDDEN, VISIBLE, AUDITOR])

	def test_only_users_of_the_site_are_shown(self):
		old = make_user("presence-before-rename@example.com")
		set_settings(enabled=1, hide_live_viewers=1, user_scope=v.USERS_SELECTED, users=[{"user": old}])
		new = frappe.rename_doc("User", old, "presence-after-rename@example.com")
		viewers = [old, new, VISIBLE, "Administrator"]
		lists = v.live_viewers(TRACKED_DOCTYPE, viewers)["lists"]
		self.assertEqual(lists[VISIBLE], [VISIBLE, "Administrator"])
		self.assertEqual(lists[new], [new, VISIBLE, "Administrator"])

	def test_everyone_hidden(self):
		set_settings(enabled=1, hide_live_viewers=1)
		lists = self.lists()
		self.assertEqual(lists[VISIBLE], [VISIBLE])
		self.assertEqual(lists[HIDDEN], [HIDDEN])
		self.assertEqual(lists[AUDITOR], [AUDITOR])

	def test_doctype_outside_scope(self):
		set_settings(
			enabled=1,
			hide_live_viewers=1,
			doctype_scope=v.DOCTYPES_SELECTED,
			doctypes=[{"document_type": "ToDo"}],
		)
		self.assertEqual(self.lists()[VISIBLE], [HIDDEN, VISIBLE, AUDITOR])
		self.assertEqual(self.lists("ToDo")[VISIBLE], [VISIBLE])

	def test_daily_window_from_saved_settings(self):
		"""Saved Time fields round-trip through the database and the cache."""
		set_settings(
			enabled=1,
			hide_live_viewers=1,
			schedule=v.SCHEDULE_DAILY,
			from_time="09:00:00",
			to_time="17:00:00",
		)
		for at, seen in (("08:59:59", [HIDDEN, VISIBLE, AUDITOR]), ("09:00:00", [VISIBLE])):
			with self.freeze_time(f"2026-01-14 {at}"):
				self.assertEqual(self.lists()[VISIBLE], seen, at)


class TestRealtimeEndpoint(FrappeAPITestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		keep_settings(cls)
		setup_fixtures()

	def call(self, secret):
		headers = {SECRET_HEADER: secret} if secret else {}
		body = {"doctype": TRACKED_DOCTYPE, "users": [HIDDEN, VISIBLE]}
		return self.post(self.method("presence.api.realtime.viewer_lists"), body, headers=headers)

	def test_needs_the_shared_secret(self):
		self.assertEqual(self.call(None).status_code, 403)
		self.assertEqual(self.call("wrong-secret").status_code, 403)

	def test_the_secret_is_enough(self):
		"""No session is needed: the viewer who left may have signed out."""
		set_settings(enabled=1, hide_live_viewers=1, user_scope=v.USERS_SELECTED, users=[{"user": HIDDEN}])
		frappe.db.commit()  # nosemgrep: the test client reads through its own connection
		try:
			res = self.call(get_shared_secret())
			self.assertEqual(res.status_code, 200)
			lists = {HIDDEN: [HIDDEN, VISIBLE], VISIBLE: [VISIBLE]}
			self.assertEqual(res.json["message"], {"lists": lists, "change_in": None})
		finally:
			set_settings()
			frappe.db.commit()  # nosemgrep


class TestMyStatus(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		keep_settings(cls)
		setup_fixtures()

	def live_viewers(self, user, **arguments):
		"""What an app gets when ``user`` asks through the API."""
		with self.set_user(user):
			status = frappe.call("presence.api.get_my_status", **arguments)
		self.assertFalse(status[v.FEATURE_VIEW_HISTORY])
		return status[v.FEATURE_LIVE_VIEWERS]

	def test_status_for_current_user(self):
		set_settings(enabled=1, hide_live_viewers=1, user_scope=v.USERS_SELECTED, users=[{"user": HIDDEN}])
		self.assertTrue(self.live_viewers(HIDDEN))
		self.assertFalse(self.live_viewers(VISIBLE))

	def test_status_for_a_doctype(self):
		for scope, anywhere, listed, other in (
			(v.DOCTYPES_ALL, True, True, True),
			(v.DOCTYPES_SELECTED, True, True, False),
			(v.DOCTYPES_EXCEPT, True, False, True),
		):
			with self.subTest(scope):
				doctypes = [] if scope == v.DOCTYPES_ALL else [{"document_type": "Note"}]
				set_settings(enabled=1, hide_live_viewers=1, doctype_scope=scope, doctypes=doctypes)
				self.assertEqual(self.live_viewers(HIDDEN), anywhere)
				self.assertEqual(self.live_viewers(HIDDEN, doctype="Note"), listed)
				self.assertEqual(self.live_viewers(HIDDEN, doctype="ToDo"), other)
