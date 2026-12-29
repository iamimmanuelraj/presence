# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

import frappe

from presence import visibility


def has_app_permission() -> bool:
	"""Show Presence on the apps screen to users who can manage its settings."""
	return frappe.has_permission(visibility.SETTINGS, ptype="write")


@frappe.whitelist(methods=["GET"])
def get_my_status(doctype: str | None = None) -> dict:
	"""Whether the current user is hidden right now, per feature.

	For apps built on the JS or React SDK that want to show a "you are hidden"
	badge. A user can only ask about themselves.

	With a ``doctype`` the answer is about documents of that DocType, otherwise
	about any DocType: True when there is one where the user is hidden."""
	settings = visibility.get_settings()
	if not doctype and settings.doctype_scope == visibility.DOCTYPES_SELECTED:
		# The rules are the same for each of them, so one of them answers for all.
		doctype = next((row.document_type for row in settings.doctypes), None)
	return {
		feature: visibility.is_hidden(frappe.session.user, feature, doctype=doctype, settings=settings)
		for feature in visibility.FEATURES
	}
