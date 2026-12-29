// Copyright (c) 2026, Immanuel Raj and contributors
// For license information, please see license.txt

frappe.ui.form.on("Presence Settings", {
	refresh(frm) {
		const [message, color] = frm.doc.__onload?.status || [];
		frm.set_intro(message, color);

		// Portal users can be hidden too. Without ignore_user_type, Frappe leaves them out.
		frm.set_query("user", "users", () => ({ filters: { enabled: 1, ignore_user_type: 1 } }));
		frm.set_query("doctypes", () => ({
			filters: { istable: 0, issingle: 0 },
		}));
	},
});

// Desk checks which fields to show when a field of the form changes, but not when one of a row does.
const show_days_when_used = (frm) => frm.layout.refresh_dependency();

frappe.ui.form.on("Presence User", {
	own_window: show_days_when_used,
	users_remove: show_days_when_used,
});
