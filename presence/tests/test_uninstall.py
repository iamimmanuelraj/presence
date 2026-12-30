# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""What the after_uninstall hook removes, and what it leaves alone.

These tests call the hook's steps on a site that keeps Presence. A real uninstall and a new
install, on two sites of one bench, are in presence/tests/uninstall_e2e.py."""

import json
from unittest.mock import patch

import frappe
from frappe.realtime import get_site_room
from frappe.tests import IntegrationTestCase
from frappe.utils.background_jobs import get_redis_connection_without_auth

from presence import uninstall
from presence.api.realtime import SECRET_KEY, get_shared_secret

SETTINGS = "Presence Settings"
OTHER = "Note"


def add_copy(doctype: str, name: str, **data) -> str:
	copy = frappe.get_doc(
		doctype="Deleted Document", deleted_doctype=doctype, deleted_name=name, data=json.dumps(data)
	)
	copy.db_insert()
	return copy.name


def add_customizations(doctype: str) -> list[tuple[str, str]]:
	records = [
		{"doctype": "Custom Field", "dt": doctype, "fieldname": "custom_presence_test"},
		{"doctype": "Property Setter", "doc_type": doctype, "property": "presence_test"},
		{"doctype": "Custom DocPerm", "parent": doctype, "role": "Guest"},
	]
	added = []
	for record in records:
		doc = frappe.get_doc(record)
		doc.name = f"presence-test-{frappe.generate_hash(length=10)}"
		doc.db_insert()
		added.append((doc.doctype, doc.name))
	return added


def left(records: list[tuple[str, str]]) -> list[tuple[str, str]]:
	return [(doctype, name) for doctype, name in records if frappe.db.exists(doctype, name)]


class TestUninstall(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def add_our_copies(self) -> list[tuple[str, str]]:
		names = [add_copy(SETTINGS, SETTINGS, users=[{"user": "Guest"}])]
		names += [add_copy("DocType", d, module="Presence", custom=0) for d in uninstall.DOCTYPES]
		names.append(add_copy("Module Def", "Presence", app_name="presence"))
		return [("Deleted Document", name) for name in names]

	def test_frappe_calls_the_hook(self):
		(hook,) = frappe.get_hooks("after_uninstall", app_name="presence")
		self.assertIs(frappe.get_attr(hook), uninstall.after_uninstall)

	def test_every_doctype_of_presence_is_covered(self):
		ours = frappe.get_all("DocType", {"module": "Presence", "custom": 0}, pluck="name")
		self.assertCountEqual(uninstall.DOCTYPES, ours)

	def test_nothing_is_removed_while_presence_is_installed(self):
		"""Frappe calls the hook on a dry run as well."""
		records = self.add_our_copies() + add_customizations(SETTINGS)
		secret = get_shared_secret()
		with patch("frappe.publish_realtime") as publish:
			uninstall.after_uninstall()
		self.assertEqual(left(records), records)
		self.assertEqual(get_shared_secret(), secret)
		publish.assert_not_called()

	def test_all_of_it_is_removed_after_an_uninstall(self):
		records = self.add_our_copies() + add_customizations(SETTINGS) + add_customizations("Presence User")
		get_shared_secret()
		# As if the DocTypes were gone. The commit is left out, so the test leaves nothing behind.
		with (
			patch.object(frappe.db, "exists", return_value=None),
			patch.object(frappe.db, "commit") as commit,
			patch("frappe.publish_realtime") as publish,
		):
			uninstall.after_uninstall()
		self.assertEqual(left(records), [])
		self.assertIsNone(get_redis_connection_without_auth().get(SECRET_KEY))
		commit.assert_called_once()
		publish.assert_called_once_with("version-update", room=get_site_room())

	def test_copies_of_anything_else_stay(self):
		names = [
			add_copy("DocType", "Presence User", module="Custom", custom=1),
			add_copy("DocType", "Presence User", module="HR", custom=0),
			add_copy("DocType", "My DocType In Presence", module="Presence", custom=1),
			add_copy("Module Def", "Presence", app_name="another_app"),
			add_copy("Note", "Presence", title="Presence"),
			add_copy("Note", SETTINGS, title=SETTINGS),
			add_copy("Ghost Settings", "Ghost Settings"),
		]
		records = [("Deleted Document", name) for name in names]
		uninstall.delete_copies()
		self.assertEqual(left(records), records)

	def test_customizations_of_other_doctypes_stay(self):
		records = add_customizations(OTHER)
		uninstall.delete_customizations()
		self.assertEqual(left(records), records)

	def test_a_new_secret_is_made_when_another_site_needs_one(self):
		old = get_shared_secret()
		uninstall.forget_shared_secret()
		new = get_shared_secret()
		self.assertNotEqual(new, old)
		self.assertEqual(get_shared_secret(), new)
