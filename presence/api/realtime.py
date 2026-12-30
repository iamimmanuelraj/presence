# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""Called by Frappe's Node realtime server, through Presence's realtime/handlers.js.

The Python realtime server works out the same lists in-process (see
presence/realtime/handlers.py), so both servers share one set of rules."""

import hmac

import frappe

from presence import visibility

SECRET_KEY = "presence_realtime_secret"  # the same as in realtime/web_server.js
SECRET_HEADER = "X-Presence-Secret"


def get_shared_secret() -> str:
	"""The secret that Presence's Node realtime handlers prove themselves with.

	It is kept in the Redis that both servers use."""
	from frappe.utils.background_jobs import get_redis_connection_without_auth

	redis = get_redis_connection_without_auth()
	secret = redis.get(SECRET_KEY)
	if secret is None:
		# nx: the first writer wins, so the two servers can't end up with two secrets.
		redis.set(SECRET_KEY, frappe.generate_hash(length=32), nx=True)
		secret = redis.get(SECRET_KEY)
	return secret.decode()


def forget_shared_secret() -> None:
	"""Remove the secret from Redis, when Presence is uninstalled from a site.

	Every site of the bench shares it. That is fine for another site that still uses Presence:
	both servers read it on every call, and whichever comes first makes a new one."""
	from frappe.utils.background_jobs import get_redis_connection_without_auth

	get_redis_connection_without_auth().delete(SECRET_KEY)


# Open to a request without a session, because the lists are for everyone on the document and
# must not depend on the session of whoever left it. The shared secret is the guard.
@frappe.whitelist(allow_guest=True, methods=["POST"])  # nosemgrep
def viewer_lists(doctype: str, users: list[str]) -> dict:
	"""The viewers of a ``doctype`` document that each viewer may see, and how long that holds.

	Only the realtime server may call this. It proves itself with the shared
	secret."""
	provided = frappe.get_request_header(SECRET_HEADER) or ""
	if not provided or not hmac.compare_digest(get_shared_secret().encode(), provided.encode()):
		raise frappe.PermissionError

	return visibility.live_viewers(doctype, users)
