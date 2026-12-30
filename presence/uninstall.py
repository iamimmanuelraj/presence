# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""Clean up after Presence was uninstalled from a site.

Frappe deletes Presence's DocTypes, tables, settings and module itself. This removes what
Frappe leaves behind: the copies in Deleted Document, which name the users that were hidden,
the customizations of Presence's own DocTypes, which would come back with a new install, and
the secret in Redis.

Only records of Presence are removed. Copies of anything else that was in its module, such as
a DocType somebody made there, stay in Deleted Document."""

import json

import frappe

from presence.api.realtime import forget_shared_secret
from presence.visibility import SETTINGS

APP = "presence"
MODULE = "Presence"
DOCTYPES = (SETTINGS, "Presence User", "Presence DocType", "Presence Role")

# DocTypes that customize another one, with the field that names it
CUSTOMIZATIONS = {
	"Custom Field": "dt",
	"Property Setter": "doc_type",
	"Custom DocPerm": "parent",
}


def after_uninstall():
	# Frappe calls this hook on "uninstall-app --dry-run" too, where everything has to stay.
	if frappe.db.exists("DocType", SETTINGS):
		return

	delete_copies()
	delete_customizations()
	# Frappe has already committed the uninstall, and commits nothing after this hook.
	frappe.db.commit()  # nosemgrep

	forget_shared_secret()
	# Pages that are open keep Presence's viewer list, which no longer works, until they are
	# reloaded. This is the event "bench migrate" sends: Desk asks the user to refresh the page.
	frappe.publish_realtime("version-update")


def delete_copies() -> None:
	"""Remove the copies of Presence's settings, DocTypes and module from Deleted Document."""
	copies = frappe.get_all(
		"Deleted Document",
		filters={"deleted_name": ("in", (*DOCTYPES, MODULE))},
		fields=["name", "deleted_doctype", "deleted_name", "data"],
	)
	names = [copy.name for copy in copies if is_ours(copy)]
	if names:
		frappe.db.delete("Deleted Document", {"name": ("in", names)})


def is_ours(copy: dict) -> bool:
	"""Whether a Deleted Document is of Presence, and not of something else with the same name."""
	if copy.deleted_doctype == SETTINGS:
		return copy.deleted_name == SETTINGS

	data = json.loads(copy.data or "{}")
	if copy.deleted_doctype == "DocType":
		return copy.deleted_name in DOCTYPES and data.get("module") == MODULE and not data.get("custom")
	if copy.deleted_doctype == "Module Def":
		return copy.deleted_name == MODULE and data.get("app_name") == APP
	return False


def delete_customizations() -> None:
	"""Remove custom fields, changed properties and changed permissions of Presence's DocTypes."""
	for doctype, field in CUSTOMIZATIONS.items():
		frappe.db.delete(doctype, {field: ("in", DOCTYPES)})
