# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""Presence stands in for Frappe's doc_open and doc_close handlers, so a change that Frappe makes
to them does not reach a site with Presence by itself. These tests fail when that happens.

What to do then: read what changed in Frappe, carry over to presence/realtime/handlers.py and
realtime/handlers.js what applies there, and put the new value from the message in FRAPPE_CODE."""

import hashlib
import inspect
import re
from pathlib import Path

import frappe
from frappe.realtime import handlers as frappe_handlers
from frappe.tests import UnitTestCase

FRAPPE_CODE = {
	"python": {
		"doc_open": "12157801a3cab400",
		"doc_close": "7f1295f237899b46",
		"on_disconnect": "a10add82b0fefbf6",
		"notify_doc_viewers": "96f874c6406e268e",
	},
	"node": {
		"doc_open": "efaa12e420fc8bd8",
		"doc_close": "b584f0a7ba87bef6",
		"notify_disconnected_documents": "a6a605dd1875c72e",
		"notify_subscribed_doc_users": "ed5f7076d8725725",
	},
}


def fingerprint(code: str) -> str:
	"""The same for code that only differs in white space."""
	return hashlib.sha256(" ".join(code.split()).encode()).hexdigest()[:16]


class TestFrappeHandlers(UnitTestCase):
	def test_the_python_handlers_are_the_ones_presence_was_written_for(self):
		for name, expected in FRAPPE_CODE["python"].items():
			code = inspect.getsource(getattr(frappe_handlers, name))
			self.assertEqual(fingerprint(code), expected, f"Frappe changed {name}:\n{code}")

	def test_the_node_handlers_are_the_ones_presence_was_written_for(self):
		source = (Path(frappe.get_app_path("frappe")).parent / "realtime" / "handlers.js").read_text()
		for name, expected in FRAPPE_CODE["node"].items():
			start = rf'\tsocket\.on\("{name}"' if name.startswith("doc_") else f"function {name}"
			end = r"\n\t\}\);" if name.startswith("doc_") else r"\n\}"
			found = re.search(rf"^{start}.*?{end}", source, re.DOTALL | re.MULTILINE)
			self.assertTrue(found, f"Frappe no longer has {name}")
			self.assertEqual(fingerprint(found[0]), expected, f"Frappe changed {name}:\n{found[0]}")
