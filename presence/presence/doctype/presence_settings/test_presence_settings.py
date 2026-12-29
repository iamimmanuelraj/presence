# Copyright (c) 2026, Immanuel Raj and Contributors
# See license.txt

from datetime import datetime
from unittest.mock import patch

import frappe
from frappe.desk.form.load import run_onload
from frappe.desk.search import search_link
from frappe.model.document import get_document_cache_key
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime

from presence import visibility as v
from presence.tests.utils import make_doctype, make_role, make_user, set_settings

USER = "presence-settings@example.com"


class TestPresenceSettings(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		make_role("Presence Test Role")
		make_user(USER)

	def assertRejected(self, **values):
		with self.assertRaises(frappe.ValidationError):
			set_settings(**{"enabled": 1, **values})

	def test_defaults_hide_nothing(self):
		set_settings()
		settings = frappe.get_cached_doc("Presence Settings")
		self.assertFalse(v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, "Note", settings=settings))

	def test_selected_users_needs_a_user(self):
		self.assertRejected(user_scope=v.USERS_SELECTED)
		self.assertRejected(user_scope=v.USERS_EXCEPT)

	def test_presence_can_always_be_switched_off(self):
		"""The form hides the sections then, so what is missing in them can't be filled in."""
		unfinished = (
			{"user_scope": v.USERS_SELECTED},
			{"user_scope": v.USERS_SELECTED, "users": [{"user": None}]},
			{"user_scope": v.USERS_SELECTED, "users": [{"user": USER, "own_window": 1}]},
			{"doctype_scope": v.DOCTYPES_EXCEPT},
			{"schedule": v.SCHEDULE_DAILY},
			{"schedule": v.SCHEDULE_RANGE},
		)
		for values in unfinished:
			with self.subTest(values):
				self.assertRejected(**values)
				set_settings(enabled=0, **values)
				self.assertRejected(**values)

	def test_duplicate_rows_are_rejected(self):
		self.assertRejected(user_scope=v.USERS_SELECTED, users=[{"user": USER}, {"user": USER}])
		self.assertRejected(
			doctype_scope=v.DOCTYPES_SELECTED,
			doctypes=[{"document_type": "Note"}, {"document_type": "Note"}],
		)
		self.assertRejected(exempt_roles=[{"role": "System Manager"}, {"role": "System Manager"}])

		message = frappe.get_message_log()[-1]
		self.assertEqual(message.title, "Roles That Can See Hidden Users")
		self.assertIn("Row 2: Role <strong>System Manager</strong> is already in row 1.", message.message)

	def test_selected_doctypes_needs_a_doctype(self):
		self.assertRejected(doctype_scope=v.DOCTYPES_SELECTED)
		self.assertRejected(doctype_scope=v.DOCTYPES_EXCEPT)

	def test_a_deleted_doctype_does_not_block_a_save(self):
		gone = make_doctype("Presence Test Deleted")
		doctypes = [{"document_type": gone}, {"document_type": "Note"}]
		set_settings(enabled=1, doctype_scope=v.DOCTYPES_SELECTED, doctypes=doctypes)
		frappe.db.delete("DocType", {"name": gone})  # what is left of it when its app is uninstalled
		doc = frappe.get_doc("Presence Settings")
		doc.hide_live_viewers = 1
		doc.save()
		self.assertEqual([(row.idx, row.document_type) for row in doc.doctypes], [(1, "Note")])
		self.assertEqual(frappe.db.count("Presence DocType"), 1)

	def test_a_user_can_have_several_windows(self):
		windows = (("08:00:00", "09:00:00"), ("13:00:00", "14:00:00"))
		rows = [{"user": USER, "own_window": 1, "from_time": a, "to_time": b} for a, b in windows]
		set_settings(enabled=1, hide_live_viewers=1, user_scope=v.USERS_SELECTED, users=rows)
		self.assertEqual(self.hidden_at("08:30", "10:30", "13:30"), [True, False, True])
		self.assertRejected(user_scope=v.USERS_SELECTED, users=[*rows, {"user": USER}])

	def test_merged_users_and_roles_are_listed_once(self):
		"""Frappe renames the rows in the database, so one name can end up in two of them."""
		window = {"own_window": 1, "from_time": "13:00:00", "to_time": "14:00:00"}
		other = {"own_window": 1, "from_time": "08:00:00", "to_time": "09:00:00"}
		always = {"own_window": 0}
		for first, second, hidden, rows in (
			(window, always, [True, True, True], 1),
			(always, window, [True, True, True], 1),
			(window, other, [True, False, True], 2),
		):
			with self.subTest(first=first, second=second):
				self.merge_listed(first, second)
				self.assertEqual(self.hidden_at("08:30", "10:30", "13:30"), hidden)
				doc = frappe.get_doc("Presence Settings")
				doc.hide_view_history = 1
				doc.save()
				self.assertEqual([row.user for row in doc.users], [USER] * rows)
				self.assertEqual([row.role for row in doc.exempt_roles], ["Presence Test Role"])

	def merge_listed(self, first, second):
		"""List two users and two roles, then merge the first of each into the second."""
		old = make_user("presence-merged@example.com")
		role = make_role("Presence Merged Role")
		set_settings(
			enabled=1,
			hide_live_viewers=1,
			user_scope=v.USERS_SELECTED,
			users=[{"user": old, **first}, {"user": USER, **second}],
			exempt_roles=[{"role": role}, {"role": "Presence Test Role"}],
		)
		frappe.rename_doc("Role", role, "Presence Test Role", merge=True)
		frappe.rename_doc("User", old, USER, merge=True)

	def hidden_at(self, *times):
		"""Whether USER is hidden at these times on a Wednesday."""
		return [v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, at=f"2026-01-14 {at}:00") for at in times]

	def test_row_windows_only_with_selected_users(self):
		row = {"user": USER, "own_window": 1, "from_time": "09:00:00", "to_time": "10:00:00"}
		self.assertRejected(user_scope=v.USERS_EXCEPT, users=[row])
		set_settings(enabled=1, user_scope=v.USERS_SELECTED, users=[row])

	def test_row_window_needs_both_times(self):
		# Checked on the controller directly: on save Frappe v15 fills an empty Time field
		# in a new row with the current time, so the gap can only come from an import.
		doc = frappe.get_doc("Presence Settings")
		doc.enabled = 1
		doc.user_scope = v.USERS_SELECTED
		doc.set("users", [])
		doc.append("users", {"user": USER, "own_window": 1, "from_time": "09:00:00"})
		doc.users[0].to_time = None
		with self.assertRaises(frappe.ValidationError):
			doc.run_method("validate")

	def test_a_window_can_start_or_end_at_midnight(self):
		"""MariaDB returns midnight as a zero duration, so load and save it again."""
		for start, end in (("22:00:00", "00:00:00"), ("00:00:00", "06:00:00")):
			times = {"from_time": start, "to_time": end}
			row = {"user": USER, "own_window": 1, **times}
			set_settings(
				enabled=1, schedule=v.SCHEDULE_DAILY, **times, user_scope=v.USERS_SELECTED, users=[row]
			)
			doc = frappe.get_doc("Presence Settings")
			doc.hide_live_viewers = 1
			doc.save()
			self.assertEqual(frappe.db.get_single_value("Presence Settings", "hide_live_viewers"), 1)

	def test_row_times_are_ignored_without_own_window(self):
		"""New rows get the current time filled in; that must not hide anyone by itself."""
		set_settings(
			enabled=1,
			hide_live_viewers=1,
			user_scope=v.USERS_SELECTED,
			users=[{"user": USER, "own_window": 0, "from_time": "00:00:00", "to_time": "00:00:01"}],
		)
		self.assertTrue(v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, "Note", at="2026-01-14 12:00:00"))

	def test_daily_window_needs_times_and_a_day(self):
		self.assertRejected(schedule=v.SCHEDULE_DAILY, from_time="09:00:00")
		self.assertRejected(
			schedule=v.SCHEDULE_DAILY,
			from_time="09:00:00",
			to_time="17:00:00",
			**dict.fromkeys(v.WEEKDAY_FIELDS, 0),
		)
		set_settings(enabled=1, schedule=v.SCHEDULE_DAILY, from_time="09:00:00", to_time="17:00:00")

	def test_switches_sent_as_text_are_understood(self):
		"""A form-encoded request, such as Desk's frappe.db.set_value, sends every value as text."""
		self.assertRejected(
			schedule=v.SCHEDULE_DAILY,
			from_time="09:00:00",
			to_time="17:00:00",
			**dict.fromkeys(v.WEEKDAY_FIELDS, "0"),
		)
		set_settings(enabled="0", user_scope=v.USERS_SELECTED)
		set_settings(enabled="1", user_scope=v.USERS_EXCEPT, users=[{"user": USER, "own_window": "0"}])

	def test_range_needs_an_end_after_its_start(self):
		self.assertRejected(schedule=v.SCHEDULE_RANGE)
		self.assertRejected(
			schedule=v.SCHEDULE_RANGE, from_datetime="2026-02-01 00:00:00", to_datetime="2026-01-01 00:00:00"
		)
		set_settings(enabled=1, schedule=v.SCHEDULE_RANGE, from_datetime="2026-01-01 00:00:00")

	def test_dates_with_a_time_zone_are_kept_in_system_time(self):
		"""An API client can send them, for example with JavaScript's toISOString()."""
		self.enterContext(patch.object(v, "get_system_timezone", return_value="Asia/Kolkata"))
		set_settings(
			enabled=1,
			hide_live_viewers=1,
			schedule=v.SCHEDULE_RANGE,
			from_datetime="2026-01-01T09:00:00.000Z",
			to_datetime="2026-01-01T18:00:00+02:00",
		)
		settings = frappe.get_doc("Presence Settings")
		self.assertEqual(get_datetime(settings.from_datetime), datetime(2026, 1, 1, 14, 30))
		self.assertEqual(get_datetime(settings.to_datetime), datetime(2026, 1, 1, 21, 30))
		self.assertTrue(v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, at="2026-01-01 14:30:00"))
		self.assertFalse(v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, at="2026-01-01 21:30:00"))
		self.assertRejected(
			schedule=v.SCHEDULE_RANGE, from_datetime="2026-01-01T09:00:00Z", to_datetime="2026-01-01 09:00:00"
		)

	def test_a_stored_date_with_a_time_zone_is_understood(self):
		"""Presence 16.0 stored such a date as it was sent."""
		self.enterContext(patch.object(v, "get_system_timezone", return_value="Asia/Kolkata"))
		settings = frappe._dict(
			enabled=1, hide_live_viewers=1, schedule=v.SCHEDULE_RANGE, to_datetime="2026-01-01T09:00:00Z"
		)
		for at, want in (("2026-01-01 14:29:59", True), ("2026-01-01 14:30:00", False)):
			got = v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, at=at, settings=settings)
			self.assertEqual(got, want, at)

	def test_the_form_says_whether_anyone_is_hidden_now(self):
		"""On Wednesday 14 January 2026 at 10:30."""
		on = {"enabled": 1, "hide_live_viewers": 1}
		daily = {**on, "schedule": v.SCHEDULE_DAILY, "from_time": "09:00:00", "to_time": "17:00:00"}
		span = {**on, "schedule": v.SCHEDULE_RANGE}
		window = {"user": USER, "own_window": 1, "from_time": "13:00:00", "to_time": "14:00:00"}
		selected = {"user_scope": v.USERS_SELECTED, "users": [window]}
		for want, values in (
			(None, {}),
			("no feature", {"enabled": 1}),
			("right now.", on),
			("hiding users", daily),
			("When to Hide", {**daily, "wednesday": 0}),
			("When to Hide", {**span, "from_datetime": "2026-01-15 00:00:00"}),
			("has ended", {**span, "to_datetime": "2026-01-14 10:00:00"}),
			("When to Hide", {**span, "to_datetime": "2026-01-14 10:00:00", **selected}),
			("When to Hide", {**on, **selected}),
			("hiding users", {**on, **selected, "users": [window, {"user": "Administrator"}]}),
		):
			with self.subTest(values), self.freeze_time("2026-01-14 10:30:00"):
				set_settings(**values)
				doc = frappe.get_doc("Presence Settings")
				run_onload(doc)
				status = doc.get_onload().get("status")
				self.assertIn(want, status[0]) if want else self.assertIsNone(status)

	def test_the_form_says_when_every_listed_doctype_is_gone(self):
		gone = make_doctype("Presence Test Deleted")
		doctypes = [{"document_type": gone}]
		set_settings(enabled=1, hide_live_viewers=1, doctype_scope=v.DOCTYPES_SELECTED, doctypes=doctypes)
		frappe.db.delete("DocType", {"name": gone})
		doc = frappe.get_doc("Presence Settings")
		run_onload(doc)
		self.assertIn("no DocType is listed", doc.get_onload("status")[0])

	def test_portal_users_are_offered(self):
		"""The filters are the ones that presence_settings.js sets."""
		portal_user = make_user("presence-portal@example.com", roles=())
		self.assertEqual(frappe.db.get_value("User", portal_user, "user_type"), "Website User")
		# Frappe reads the type of whoever is asking from the session, which a test has none of.
		self.enterContext(patch.dict(frappe.session.data, user_type="System User"))
		found = search_link("User", "presence-portal", filters={"enabled": 1, "ignore_user_type": 1})
		self.assertIn(portal_user, [option["value"] for option in found])

	def test_only_system_manager_can_change_settings(self):
		frappe.set_user(USER)
		try:
			self.assertFalse(frappe.has_permission("Presence Settings", "write"))
			self.assertFalse(frappe.has_permission("Presence Settings", "read"))
		finally:
			frappe.set_user("Administrator")

	def test_saved_settings_reach_the_rules_at_once(self):
		set_settings(enabled=1, hide_live_viewers=1, user_scope=v.USERS_SELECTED, users=[{"user": USER}])
		self.assertTrue(v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, "Note"))
		older = frappe.get_doc("Presence Settings")
		set_settings(enabled=0, hide_live_viewers=1, user_scope=v.USERS_SELECTED, users=[{"user": USER}])
		self.assertFalse(v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, "Note"))

		# A request that read the older settings before the save caches them after it.
		frappe.cache.set_value(get_document_cache_key("Presence Settings", "Presence Settings"), older)
		self.assertFalse(v.is_hidden(USER, v.FEATURE_LIVE_VIEWERS, "Note"))
