# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""End-to-end check of uninstalling Presence, with the same commands an admin runs.

It needs a bench whose Redis is running, and two sites with Presence:

    env/bin/python apps/presence/presence/tests/uninstall_e2e.py --site test_site --other-site other_site

Presence is uninstalled from the first site, installed again there, and stays on the second.
Every table of the first site is searched for what is left. It replaces the rules in Presence
Settings on both sites, so run it on test sites only."""

import argparse
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import frappe
from frappe.utils.background_jobs import get_redis_connection_without_auth

BENCH = Path.cwd()
SETTINGS = "Presence Settings"
OWN_DOCTYPE = "Presence E2E Own DocType"  # made by an admin in Presence's module
SECRET_KEY = "presence_realtime_secret"
NAMES = (SETTINGS, "Presence User", "Presence DocType", "Presence Role")

# Frappe's log of permission changes stays, like any audit trail. Deleted Document is checked apart.
STAYS = {"Permission Log", "Deleted Document"}

failed = 0


def check(what: str, ok: bool, detail: object = "") -> None:
	global failed
	failed += not ok
	print("PASS" if ok else "FAIL", what, "" if ok else detail)


def bench(*args: str) -> None:
	subprocess.run(["bench", *args], cwd=BENCH, check=True, stdout=subprocess.DEVNULL)


@contextmanager
def connected(site: str):
	os.chdir(BENCH / "sites")
	frappe.init(site)
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		yield
		frappe.db.commit()  # nosemgrep: a script of its own, outside a request
	finally:
		frappe.destroy()


def set_rules() -> None:
	doc = frappe.get_doc(SETTINGS)
	doc.update({"enabled": 1, "hide_live_viewers": 1, "user_scope": "Selected Users"})
	doc.set("users", [{"user": "Guest"}])
	doc.save()


def customize() -> None:
	frappe.get_doc(
		{"doctype": "Custom Field", "dt": SETTINGS, "fieldname": "custom_e2e", "label": "Presence E2E"}
	).insert()
	frappe.make_property_setter(
		{"doctype": SETTINGS, "fieldname": "enabled", "property": "label", "value": "On"}
	)
	frappe.permissions.add_permission(SETTINGS, "Desk User")
	frappe.get_doc(
		{
			"doctype": "DocType",
			"name": OWN_DOCTYPE,
			"module": "Presence",
			"custom": 1,
			"fields": [{"fieldname": "title", "fieldtype": "Data", "label": "Title"}],
			"permissions": [{"role": "System Manager", "read": 1}],
		}
	).insert()


def rules() -> tuple:
	doc = frappe.get_doc(SETTINGS)
	return doc.enabled, doc.hide_live_viewers, doc.user_scope, [row.user for row in doc.users]


def traces() -> dict[str, int]:
	"""How many rows of each table mention one of Presence's DocTypes, its module or the app."""
	words = (*NAMES, "presence.", '"presence"')
	found = {}
	for table in frappe.db.get_tables(cached=False):
		rows = frappe.db.sql(f"select * from `{table}`", as_list=True)  # nosemgrep: names from the database
		count = sum(any(word in str(value) for value in row for word in words) for row in rows)
		if count:
			found[table.removeprefix("tab")] = count
	return found


def main(site: str, other_site: str) -> None:
	with connected(site):
		set_rules()
		customize()
	with connected(other_site):
		set_rules()
		kept = rules()
		redis = get_redis_connection_without_auth()
		redis.set(SECRET_KEY, "made-before-the-uninstall")

	with connected(site):
		installed = traces(), rules()
	bench("--site", site, "uninstall-app", "presence", "--dry-run")
	with connected(site):
		check("a dry run changes nothing", (traces(), rules()) == installed, (traces(), rules()))
	check("a dry run keeps the secret", redis.get(SECRET_KEY) == b"made-before-the-uninstall")

	bench("--site", site, "uninstall-app", "presence", "--yes", "--no-backup")
	# Frappe leaves comments, versions and the like of the settings to a background job.
	bench("worker", "--burst", "--queue", "default,short")
	with connected(site):
		left = {table: n for table, n in traces().items() if table not in STAYS}
		check("nothing of Presence is left on the site", not left, left)
		copies = frappe.get_all("Deleted Document", pluck="deleted_name")
		ours = [name for name in copies if name in (*NAMES, "Presence")]
		check("no copy of Presence is left in Deleted Document", not ours, ours)
		check("the copy of the admin's own DocType stays", OWN_DOCTYPE in copies)
	check("the secret is gone", redis.get(SECRET_KEY) is None)
	with connected(other_site):
		check("the other site keeps Presence", "presence" in frappe.get_installed_apps())
		check("the other site keeps its rules", rules() == kept, rules())

	bench("--site", site, "install-app", "presence")
	with connected(site):
		check("a new install starts with nothing hidden", rules() == (0, 0, "Everyone", []), rules())
		check("no customization came back", not frappe.get_meta(SETTINGS).has_field("custom_e2e"))
		label = frappe.get_meta(SETTINGS).get_label("enabled")
		check("no changed label came back", label == "Enable Presence", label)
		roles = [row.role for row in frappe.get_meta(SETTINGS).permissions]
		check("no changed permission came back", roles == ["System Manager"], roles)


if __name__ == "__main__":
	parser = argparse.ArgumentParser()
	parser.add_argument("--site", required=True)
	parser.add_argument("--other-site", required=True)
	args = parser.parse_args()
	main(args.site, args.other_site)
	raise SystemExit(failed > 0)
