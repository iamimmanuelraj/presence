# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from presence import visibility


def is_empty(value) -> bool:
	"""Whether a field holds nothing. Midnight, which the database returns as 0:00, is a value."""
	return value in (None, "")


def has_own_windows(*rows) -> bool:
	"""Whether each of a user's rows has its own time window. The user is hidden in all of them."""
	return all(cint(row.own_window) for row in rows)


class PresenceSettings(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		from presence.presence.doctype.presence_doctype.presence_doctype import PresenceDocType
		from presence.presence.doctype.presence_role.presence_role import PresenceRole
		from presence.presence.doctype.presence_user.presence_user import PresenceUser

		doctype_scope: DF.Literal["All DocTypes", "Selected DocTypes", "All DocTypes Except Selected"]
		doctypes: DF.TableMultiSelect[PresenceDocType]
		enabled: DF.Check
		exempt_roles: DF.TableMultiSelect[PresenceRole]
		friday: DF.Check
		from_datetime: DF.Datetime | None
		from_time: DF.Time | None
		hide_live_viewers: DF.Check
		hide_view_history: DF.Check
		monday: DF.Check
		saturday: DF.Check
		schedule: DF.Literal["Always", "Daily Time Window", "Date and Time Range"]
		sunday: DF.Check
		thursday: DF.Check
		to_datetime: DF.Datetime | None
		to_time: DF.Time | None
		tuesday: DF.Check
		user_scope: DF.Literal["Everyone", "Selected Users", "Everyone Except Selected Users"]
		users: DF.Table[PresenceUser]
		wednesday: DF.Check
	# end: auto-generated types

	def load_from_db(self):
		super().load_from_db()
		self.drop_deleted_doctypes()
		self.drop_merged_rows()
		return self

	def drop_deleted_doctypes(self):
		"""Leave out DocTypes that are gone. Frappe keeps the row of a deleted DocType, and
		then refuses every save that has it."""
		listed = [row.document_type for row in self.doctypes]
		if listed:
			existing = set(frappe.get_all("DocType", filters={"name": ("in", listed)}, pluck="name"))
			self.keep_rows("doctypes", [row for row in self.doctypes if row.document_type in existing])

	def keep_rows(self, table, rows):
		if len(rows) < len(self.get(table)):
			self.set(table, rows)
			for idx, row in enumerate(rows, 1):
				row.idx = idx

	def drop_merged_rows(self):
		"""Merging two users or roles that are both listed leaves two rows with one name.

		For a user, a row that follows the main schedule wins over one with its own window."""
		roles = {row.role: row for row in reversed(self.exempt_roles)}
		self.keep_rows("exempt_roles", [row for row in self.exempt_roles if roles[row.role] is row])

		always = {row.user: row for row in reversed(self.users) if not row.own_window}
		self.keep_rows("users", [row for row in self.users if always.get(row.user, row) is row])

	def validate(self):
		self.user_scope = self.user_scope or visibility.USERS_EVERYONE
		self.doctype_scope = self.doctype_scope or visibility.DOCTYPES_ALL
		self.schedule = self.schedule or visibility.SCHEDULE_ALWAYS
		self.from_datetime = visibility.to_system_time(self.from_datetime)
		self.to_datetime = visibility.to_system_time(self.to_datetime)
		if not cint(self.enabled):
			# The form hides every section now, so an unfinished one must not refuse the save.
			return
		self.validate_users()
		self.validate_doctypes()
		self.validate_schedule()
		self.validate_unique("exempt_roles", "role", _("Role"))

	def on_update(self):
		if cint(self.enabled) and not (cint(self.hide_live_viewers) or cint(self.hide_view_history)):
			frappe.msgprint(
				_("Presence is enabled but no feature is switched on, so nobody is hidden yet."),
				indicator="orange",
				alert=True,
			)

	def onload(self):
		"""Tell the form whether anyone is hidden now."""
		if not self.enabled:
			return
		if not (self.hide_live_viewers or self.hide_view_history):
			status = (_("Nobody is hidden, because no feature is switched on under What to Hide."), "orange")
		elif self.doctype_scope == visibility.DOCTYPES_SELECTED and not self.doctypes:
			# Every DocType in the list has been deleted.
			status = (_("Nobody is hidden, because no DocType is listed under Where to Hide."), "orange")
		else:
			status = {
				"active": (_("Presence is hiding users right now."), "green"),
				"waiting": (
					_("Nobody is hidden right now, because the schedule under When to Hide is not active."),
					"blue",
				),
				"ended": (_("Nobody is hidden any more, because the date range has ended."), "orange"),
			}[visibility.schedule_state(self)]
		self.set_onload("status", status)

	def validate_users(self):
		if self.user_scope == visibility.USERS_EVERYONE:
			return
		if not self.users:
			frappe.throw(_("Add at least one user to the Users table."), title=_("Who to Hide"))
		self.validate_unique("users", "user", _("User"), allow=has_own_windows)
		for row in self.users:
			if not row.user:
				frappe.throw(_("Row {0}: choose a user.").format(row.idx), title=_("Who to Hide"))
			if not cint(row.own_window):
				continue
			if self.user_scope != visibility.USERS_SELECTED:
				frappe.throw(
					_("Row {0}: Own Time Window only applies when hiding Selected Users.").format(row.idx),
					title=_("Who to Hide"),
				)
			if is_empty(row.from_time) or is_empty(row.to_time):
				frappe.throw(
					_("Row {0}: set both From Time and To Time for its own time window.").format(row.idx),
					title=_("Who to Hide"),
				)
		if any(cint(row.own_window) for row in self.users):
			self.validate_weekdays()

	def validate_doctypes(self):
		if self.doctype_scope == visibility.DOCTYPES_ALL:
			return
		if not self.doctypes:
			frappe.throw(_("Add at least one DocType."), title=_("Where to Hide"))
		self.validate_unique("doctypes", "document_type", _("DocType"))

	def validate_schedule(self):
		if self.schedule == visibility.SCHEDULE_DAILY:
			if is_empty(self.from_time) or is_empty(self.to_time):
				frappe.throw(_("Set both From Time and To Time."), title=_("When to Hide"))
			self.validate_weekdays()
		elif self.schedule == visibility.SCHEDULE_RANGE:
			if not (self.from_datetime or self.to_datetime):
				frappe.throw(_("Set a From or a To date and time."), title=_("When to Hide"))
			if self.from_datetime and self.to_datetime and self.to_datetime <= self.from_datetime:
				frappe.throw(_("To must be after From."), title=_("When to Hide"))

	def validate_weekdays(self):
		if not any(cint(self.get(day)) for day in visibility.WEEKDAY_FIELDS):
			frappe.throw(_("Tick at least one day."), title=_("When to Hide"))

	def validate_unique(self, table, field, label, allow=None):
		seen = {}
		for row in self.get(table):
			value = row.get(field)
			if value in seen and not (allow and allow(row, seen[value])):
				frappe.throw(
					_("Row {0}: {1} {2} is already in row {3}.").format(
						row.idx, label, frappe.bold(value), seen[value].idx
					),
					title=self.meta.get_label(table),
				)
			seen[value] = row
