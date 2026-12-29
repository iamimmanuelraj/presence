# Copyright (c) 2026, Immanuel Raj and contributors
# For license information, please see license.txt

"""The rules that decide whether a user is hidden.

Everything that hides a user (the live viewer list on both realtime servers and
the View Log hook) asks this module, so a setting behaves the same whichever
route a client uses: Desk, the REST/RPC API, the JS or React SDKs, or a raw
socket.

A user is hidden for a feature when all of these hold:

1. Presence is enabled and that feature is switched on.
2. The user is in scope ("Everyone", "Selected Users" or "Everyone Except
   Selected Users").
3. The DocType is in scope ("All DocTypes", "Selected DocTypes" or "All
   DocTypes Except Selected").
4. The moment falls inside the schedule: the user's own time window, or one of
   them, when the user's rows have Own Time Window ticked, otherwise the global
   schedule ("Always", "Daily Time Window" or "Date and Time Range").

A viewer always sees themselves, and a viewer holding one of the "Roles That
Can See Hidden Users" sees everyone.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import frappe
from frappe.utils import get_datetime, get_system_timezone, get_time, now_datetime

SETTINGS = "Presence Settings"

FEATURE_LIVE_VIEWERS = "live_viewers"
FEATURE_VIEW_HISTORY = "view_history"
FEATURES = {
	FEATURE_LIVE_VIEWERS: "hide_live_viewers",
	FEATURE_VIEW_HISTORY: "hide_view_history",
}

USERS_EVERYONE = "Everyone"
USERS_SELECTED = "Selected Users"
USERS_EXCEPT = "Everyone Except Selected Users"

DOCTYPES_ALL = "All DocTypes"
DOCTYPES_SELECTED = "Selected DocTypes"
DOCTYPES_EXCEPT = "All DocTypes Except Selected"

SCHEDULE_ALWAYS = "Always"
SCHEDULE_DAILY = "Daily Time Window"
SCHEDULE_RANGE = "Date and Time Range"

WEEKDAY_FIELDS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

# How often to look at the schedule, in seconds, within a day before the clocks change.
CLOCK_CHANGE_INTERVAL = 300

# Never hidden: these are not people.
ALWAYS_VISIBLE = frozenset(("Guest",))


def get_settings():
	"""Presence Settings as they were last saved.

	A request that reads them while an admin saves can put the older ones back in Frappe's
	document cache, where they would stay for up to an hour. So the cached copy only counts
	when it is as new as the database."""
	settings = frappe.get_cached_doc(SETTINGS)
	saved = frappe.db.get_single_value(SETTINGS, "modified", cache=False)
	if saved and saved != get_datetime(settings.modified):
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		settings = frappe.get_doc(SETTINGS)
	return settings


def is_hidden(
	user: str,
	feature: str,
	doctype: str | None = None,
	at: datetime | str | None = None,
	settings=None,
) -> bool:
	"""Whether ``user`` is hidden for ``feature`` on ``doctype`` at the moment ``at``.

	``at`` defaults to now, in the system time zone."""
	if feature not in FEATURES:
		raise ValueError(f"Unknown Presence feature: {feature}")
	if not user or user in ALWAYS_VISIBLE:
		return False

	settings = settings or get_settings()
	if not settings.enabled or not settings.get(FEATURES[feature]):
		return False
	if not _doctype_in_scope(settings, doctype):
		return False

	in_scope, rows = _user_in_scope(settings, user)
	if not in_scope:
		return False

	moment = get_datetime(at) if at else now_datetime()
	if rows and all(row.own_window for row in rows):
		days = _weekdays(settings)
		return any(_in_daily_window(moment, row.from_time, row.to_time, days) for row in rows)
	return _in_schedule(settings, moment)


def can_see_hidden(viewer: str, settings=None) -> bool:
	"""Whether ``viewer`` holds a role that sees hidden users anyway."""
	settings = settings or get_settings()
	exempt = {row.role for row in settings.exempt_roles if row.role}
	if not exempt or not viewer or viewer in ALWAYS_VISIBLE:
		return False
	return bool(exempt.intersection(frappe.get_roles(viewer)))


def visible_viewers(
	doctype: str | None,
	viewers: Iterable[str],
	recipients: Iterable[str],
	at: datetime | str | None = None,
	settings=None,
) -> dict[str, list[str]]:
	"""For each recipient, the viewers of a document that recipient may see.

	Order is kept and duplicates are dropped. Each recipient always sees
	themselves when they are a viewer.

	A viewer who is no longer a user on this site is left out."""
	settings = settings or get_settings()
	moment = get_datetime(at) if at else now_datetime()
	recipients = list(dict.fromkeys(r for r in recipients if r))
	viewers = list(dict.fromkeys(v for v in viewers if v))
	users = set(frappe.get_all("User", filters={"name": ("in", viewers)}, pluck="name"))
	viewers = [v for v in viewers if v in users]
	hidden = {v for v in viewers if is_hidden(v, FEATURE_LIVE_VIEWERS, doctype, moment, settings)}

	result = {}
	for recipient in recipients:
		if not hidden or can_see_hidden(recipient, settings):
			result[recipient] = list(viewers)
		else:
			result[recipient] = [v for v in viewers if v == recipient or v not in hidden]
	return result


def live_viewers(doctype: str | None, viewers: list[str]) -> dict:
	"""What the realtime servers need about the viewers of a document.

	``lists``: for each viewer, the viewers they may see.
	``change_in``: seconds until the schedule can change those lists, or None."""
	settings = get_settings()
	moment = now_datetime()
	return {
		"lists": visible_viewers(doctype, viewers, viewers, moment, settings),
		"change_in": _seconds_to_next_change(settings, doctype, moment),
	}


def _seconds_to_next_change(settings, doctype: str | None, moment: datetime) -> float | None:
	"""Seconds until a time window that can hide a live viewer starts or ends, or None."""
	if not settings.enabled or not settings.hide_live_viewers or not _doctype_in_scope(settings, doctype):
		return None

	windows = []
	if settings.schedule == SCHEDULE_DAILY:
		windows.append((settings.from_time, settings.to_time))
	if settings.user_scope == USERS_SELECTED:
		windows.extend((row.from_time, row.to_time) for row in settings.users if row.own_window)

	changes = []
	if windows:
		# Midnight counts too, because a window can cover whole days.
		times = {time(0, 0), *(_to_time(value) or time(0, 0) for window in windows for value in window)}
		days = (moment.date(), moment.date() + timedelta(days=1))
		changes.extend(datetime.combine(day, at) for day in days for at in times)
	if settings.schedule == SCHEDULE_RANGE:
		changes.extend(to_system_time(at) for at in (settings.from_datetime, settings.to_datetime) if at)

	if not changes:
		return None
	# Counted in real time, which differs from clock time when the clocks change.
	zone = ZoneInfo(get_system_timezone())
	now = moment.replace(tzinfo=zone)
	waits = []
	if now.utcoffset() != (now + timedelta(days=1)).utcoffset():
		# An hour is about to be skipped or to happen twice, so look again often.
		waits.append(CLOCK_CHANGE_INTERVAL)
	upcoming = [change for change in changes if change > moment]
	if upcoming:
		# The fold says which one it is when an hour happens twice.
		change = min(upcoming).replace(tzinfo=zone, fold=moment.fold)
		waits.append(change.timestamp() - now.timestamp())
	return min(waits, default=None)


def schedule_state(settings, at: datetime | str | None = None) -> str:
	"""Whether the schedule hides anyone at the moment ``at``: "active", "waiting" or "ended"."""
	moment = get_datetime(at) if at else now_datetime()
	rows = settings.users if settings.user_scope == USERS_SELECTED else []
	own_windows = [row for row in rows if row.own_window]
	follows_schedule = not rows or len(own_windows) < len(rows)

	if follows_schedule and _in_schedule(settings, moment):
		return "active"
	days = _weekdays(settings)
	if any(_in_daily_window(moment, row.from_time, row.to_time, days) for row in own_windows):
		return "active"
	end = to_system_time(settings.to_datetime) if settings.schedule == SCHEDULE_RANGE else None
	return "ended" if end and moment >= end and not own_windows else "waiting"


def _doctype_in_scope(settings, doctype: str | None) -> bool:
	scope = settings.doctype_scope or DOCTYPES_ALL
	if scope == DOCTYPES_ALL:
		return True
	listed = {row.document_type for row in settings.doctypes if row.document_type}
	if scope == DOCTYPES_SELECTED:
		return doctype in listed
	if scope == DOCTYPES_EXCEPT:
		return doctype not in listed
	return False


def _user_in_scope(settings, user: str):
	"""(in scope, the user's own rows)."""
	scope = settings.user_scope or USERS_EVERYONE
	if scope == USERS_EVERYONE:
		return True, []
	rows = [row for row in settings.users if row.user == user]
	if scope == USERS_SELECTED:
		return bool(rows), rows
	if scope == USERS_EXCEPT:
		return not rows, []
	return False, []


def _weekdays(settings) -> set[int]:
	return {i for i, field in enumerate(WEEKDAY_FIELDS) if settings.get(field)}


def _in_schedule(settings, moment: datetime) -> bool:
	schedule = settings.schedule or SCHEDULE_ALWAYS
	if schedule == SCHEDULE_ALWAYS:
		return True
	if schedule == SCHEDULE_DAILY:
		return _in_daily_window(moment, settings.from_time, settings.to_time, _weekdays(settings))
	if schedule == SCHEDULE_RANGE:
		start = to_system_time(settings.from_datetime)
		end = to_system_time(settings.to_datetime)
		if start and moment < start:
			return False
		if end and moment >= end:
			return False
		return True
	return False


def _in_daily_window(moment: datetime, start, end, weekdays: set[int]) -> bool:
	"""Inside [start, end) on an active weekday.

	A window whose end is before its start runs past midnight and belongs to the
	day it starts on (22:00 to 06:00 on Monday covers Monday night to Tuesday
	morning). A missing start means midnight, a missing end means the end of the
	day, and equal times mean the whole day."""
	start = _to_time(start) or time(0, 0)
	end = _to_time(end)
	clock = moment.time()
	today = moment.weekday()
	yesterday = (moment.date() - timedelta(days=1)).weekday()

	if end is None:
		return today in weekdays and clock >= start
	if start == end:
		return today in weekdays
	if start < end:
		return today in weekdays and start <= clock < end
	# Past midnight.
	return (today in weekdays and clock >= start) or (yesterday in weekdays and clock < end)


def to_system_time(value) -> datetime | None:
	"""A date and time in the system time zone, without its zone, as Frappe keeps them.

	Clients of the API can send one with a zone, such as "2026-01-01T09:00:00Z"."""
	moment = get_datetime(value) if value else None
	if moment and moment.tzinfo:
		moment = moment.astimezone(ZoneInfo(get_system_timezone())).replace(tzinfo=None)
	return moment


def _to_time(value) -> time | None:
	if value in (None, ""):
		return None
	if isinstance(value, time):
		return value
	if isinstance(value, timedelta):
		return (datetime.combine(date.min, time(0)) + value).time()
	return get_time(value)
