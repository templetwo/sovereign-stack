"""
Stored timestamps as exact moments: the one reader every ordering and every
date window in the stack goes through.

WHY THIS EXISTS (2026-12-01). The chronicle holds stamps in several spellings:
most in UTC ("...+00:00" or "...Z"), some with another offset ("...-05:00",
"...-04:00"), some with no zone at all, a few bare dates. Readers compared those
strings AS TEXT, and text order equals time order only when every stamp has the
same spelling. So a read asked for "oldest first" returned entries out of time
order, and a date window left out entries that were inside it. Nothing was
lost; the order and the windows were wrong. The owner ruled that day that all
date and time in the house is to be on his local time; comparing the real
moment, never the text, is the first step of that. How entries are WRITTEN and
STAMPED is untouched here: this module only reads, and nothing it returns is
ever written back (``timestamp`` is in derive_claim_id's preimage, so rewriting
a stored string would move an entry's id).

THE PUBLIC FUNCTIONS
  parse_stamp(raw)     -> aware UTC datetime, or None when unreadable
  stamp_instant(raw)   -> aware UTC datetime, never None, never raises
                          (unreadable -> UNREADABLE_INSTANT, the oldest end)
  stamp_key(raw)       -> (instant, raw text): a total, deterministic sort key
  bound_instant(raw, end=...) -> a caller's date bound as a moment
  local_tz()           -> the owner's zone (SOVEREIGN_LOCAL_TZ), read once

Written by hand, not on ``datetime.fromisoformat``, on purpose: the package
supports Python 3.10, whose ``fromisoformat`` refuses "Z", fractions that are
not 3 or 6 digits, and partial forms. One hand parser gives the same answer on
every interpreter the CI matrix runs.

WHY memory._parse_iso IS NOT REPLACED BY THIS. _parse_iso feeds the WRITE path
(duplicate detection and derived thread ids). Changing how it reads a zone-less
stamp would change which writes are folded as duplicates and which id a legacy
thread derives, and this change must not touch writes or ids. The two parsers
agree on every stamp that carries a zone.
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

logger = logging.getLogger(__name__)

# ── THE ZONE-LESS RULE (stored stamps) ─────────────────────────────────────
#
# A stored stamp that carries NO zone is read as America/New_York wall-clock
# time, with the offset that zone had on that date (-05:00 in winter, -04:00 in
# summer).
#
# WHERE IT COMES FROM. A store audit dated 2026-10-23, checked independently by
# a second seat, found that the zone-less stamps the live server wrote (185
# rows) are New York local time: the early server stamped with a naive
# datetime.now() on a machine in that zone (UTC stamping arrived in commit
# ffb472b, 2026-04-25). An independent conversion to the zone matched all 185;
# the shard files' modification clocks agreed for 117 of the 124 files holding
# such rows (the other 7 were rewritten later). Writers in this package that still use a
# naive datetime.now() (handoff.py, spiral.py) run on that same machine, so the
# rule holds for them too. Rows imported from an older vault also carry no zone
# and the audit found no zone evidence for them; this rule reads them the same
# way, the reading the evidence best supports, and it is ONE constant so it is
# easy to change. NOT COVERED BY THE EVIDENCE: a zone-less value a caller
# passes as original_timestamp is stored verbatim (memory.py) and that
# validator reads it as UTC for its bounds check only; such a row, if one
# exists, is read here as New York.
#
# CLOCK CHANGES. A zone-less time that happens twice (the fall-back hour, e.g.
# 01:30 on 2026-11-01) is read as the FIRST occurrence (fold=0, daylight time).
# A zone-less time that never happened (the spring-forward gap, e.g. 02:30 on
# 2026-03-08) is read with the offset in force before the change (-05:00), as
# Python's zoneinfo does for fold=0.
#
# This is NOT the owner's display zone below; the two are kept apart so that
# changing where dates are shown can never reinterpret what was stored.
NAIVE_STAMP_TZ_NAME = "America/New_York"
NAIVE_STAMP_TZ = ZoneInfo(NAIVE_STAMP_TZ_NAME)

# ── THE OWNER'S LOCAL ZONE (caller bounds without a zone) ──────────────────
#
# The owner ruled on 2026-12-01 that every date and time from then on is in his
# local time zone. In this build the setting is used ONLY to read a date
# bound a caller gives without a zone (a bare "2026-11-30" means that day on
# his clock). Read once per process from the environment; an unknown zone name
# never breaks a read: it falls back to the default and says so once in the log.
LOCAL_TZ_ENV = "SOVEREIGN_LOCAL_TZ"
DEFAULT_LOCAL_TZ_NAME = "America/New_York"

# Where an unreadable stamp (missing, empty, not a string, not a date) is
# placed: the OLDEST end, before every real moment. Chosen because the old text
# sort already put empty and missing stamps first, so those rows keep their
# place; a start bound excludes them and an end bound includes them, as before.
UNREADABLE_INSTANT = datetime.min.replace(tzinfo=timezone.utc)

_STAMP_RE = re.compile(
    r"(?P<year>\d{4})"
    r"(?:-(?P<month>\d{2})"
    r"(?:-(?P<day>\d{2})"
    r"(?:[T ](?P<hour>\d{2})"
    r"(?::(?P<minute>\d{2})"
    r"(?::(?P<second>\d{2})"
    r"(?:[.,](?P<fraction>\d+))?"
    r")?)?"
    r"\s*(?P<zone>[Zz]|[+-]\d{2}(?::?\d{2})?)?"
    r")?)?)?"
)

# Precision names, coarsest first; the index is how bound_instant finds "the
# next unit" for an end bound.
_PRECISIONS = ("year", "month", "day", "hour", "minute", "second", "fraction")


def _zone_of(text: str) -> tzinfo:
    if text in ("Z", "z"):
        return timezone.utc
    sign = -1 if text[0] == "-" else 1
    digits = text[1:].replace(":", "")
    hours = int(digits[:2])
    minutes = int(digits[2:4]) if len(digits) >= 4 else 0
    if hours > 23 or minutes > 59:
        raise ValueError("offset out of range")
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _parts(raw: str):
    """(naive wall-clock datetime, precision name, explicit tzinfo or None), or
    None when ``raw`` is not a stamp. Never raises."""
    if not isinstance(raw, str):
        return None
    m = _STAMP_RE.fullmatch(raw.strip())
    if not m:
        return None
    g = m.groupdict()
    try:
        fraction = g["fraction"]
        micro = int((fraction + "000000")[:6]) if fraction else 0
        wall = datetime(
            int(g["year"]),
            int(g["month"] or 1),
            int(g["day"] or 1),
            int(g["hour"] or 0),
            int(g["minute"] or 0),
            int(g["second"] or 0),
            micro,
        )
        zone = _zone_of(g["zone"]) if g["zone"] else None
    except (ValueError, OverflowError):
        return None
    precision = "year"
    # The regex group names are the precision names below "year".
    for name in _PRECISIONS[1:]:
        if g[name] is None:
            break
        precision = name
    return wall, precision, zone


def _to_utc(wall: datetime, zone: tzinfo) -> datetime | None:
    try:
        return wall.replace(tzinfo=zone, fold=0).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def parse_stamp(raw) -> datetime | None:
    """A stored stamp as an aware UTC datetime, or None when it cannot be read.

    Reads "...Z", "...+00:00", any other offset (also "+0000" and "+00"),
    fractional seconds of any length or none (digits past the sixth are
    dropped, not rounded: datetime holds microseconds, so two stamps that
    differ only there tie on the moment and fall back to text order), a space
    instead of "T", and
    partial forms down to a bare date or year (the start of that unit). A stamp
    with no zone is read by the zone-less rule above (NAIVE_STAMP_TZ). Never
    raises."""
    parts = _parts(raw)
    if parts is None:
        return None
    wall, _precision, zone = parts
    return _to_utc(wall, zone or NAIVE_STAMP_TZ)


def stamp_instant(raw) -> datetime:
    """The moment a stored stamp names, always aware UTC, never None, never
    raises. An unreadable stamp is UNREADABLE_INSTANT (the oldest end)."""
    dt = parse_stamp(raw)
    return UNREADABLE_INSTANT if dt is None else dt


def stamp_key(raw) -> tuple[datetime, str]:
    """Sort key for a stored stamp: (moment, the stamp's own text).

    The text is the tie-break, so equal moments keep a deterministic order
    (directory listing order is not deterministic across filesystems), and
    unreadable stamps, all placed at the same oldest moment, keep among
    themselves the text order they had before. Callers that need a total order
    over whole entries add their own further fields after this tuple."""
    return (stamp_instant(raw), raw if isinstance(raw, str) else "")


# maxsize=1: set here 2026-12-01 because the function takes no arguments, so
# one cached value IS the whole cache (the one zone this process reads bounds
# in). Reaching it is the normal case; cache_clear() re-reads the environment.
@lru_cache(maxsize=1)
def local_tz() -> tzinfo:
    """The owner's zone: SOVEREIGN_LOCAL_TZ, else the `timezone` in the
    Stack's owner.json (owner.py, added 2026-12-01 for the one-repository
    build), else America/New_York. Read once per process (cache_clear()
    re-reads it, for tests). An unknown name falls back to the default and is
    logged once."""
    name = (os.environ.get(LOCAL_TZ_ENV) or "").strip()
    where = LOCAL_TZ_ENV
    if not name:
        from .owner import owner_timezone  # stdlib-only module; never raises

        name = owner_timezone() or DEFAULT_LOCAL_TZ_NAME
        where = "owner.json timezone"
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        logger.warning(
            "%s=%r is not a known time zone; using %s",
            where,
            name,
            DEFAULT_LOCAL_TZ_NAME,
        )
        return ZoneInfo(DEFAULT_LOCAL_TZ_NAME)


def _next_unit(wall: datetime, precision: str) -> datetime:
    """The wall-clock start of the unit after ``wall`` at ``precision``. Built
    on the calendar (next day, next month), never by adding hours to an aware
    time, so a day that is 23 or 25 hours long still ends at local midnight."""
    if precision == "year":
        return wall.replace(year=wall.year + 1)
    if precision == "month":
        if wall.month == 12:
            return wall.replace(year=wall.year + 1, month=1)
        return wall.replace(month=wall.month + 1)
    if precision == "day":
        return wall + timedelta(days=1)
    if precision == "hour":
        return wall + timedelta(hours=1)
    if precision == "minute":
        return wall + timedelta(minutes=1)
    if precision == "second":
        return wall + timedelta(seconds=1)
    return wall + timedelta(microseconds=1)


def bound_instant(raw: str, *, end: bool) -> datetime:
    """A caller's date bound as a moment, for ``start <= moment`` (end=False)
    or ``moment < upper`` (end=True: the returned value is EXCLUSIVE).

    A bound WITH a zone ("Z" or an offset) is that moment. A bound WITHOUT one
    is read on the owner's local clock (local_tz()). A start bound means the
    start of the unit it names: "2026-11-30" is that local day's midnight. An
    end bound includes the WHOLE unit it names, as the text compare always did
    for a partial end date: "2026-11-30" ends at the next local midnight,
    "2026-11-30T19" at 20:00, "...T19:41:17" one second later. An end bound
    with fractional seconds is inclusive of exactly that moment.

    Raises ValueError naming the bound when it cannot be read; callers raise it
    before anything is read, so a typo is refused, never silently widened."""
    parts = _parts(raw)
    if parts is not None:
        wall, precision, zone = parts
        if end:
            try:
                wall = _next_unit(wall, precision)
            except (ValueError, OverflowError):
                parts = None
        if parts is not None:
            dt = _to_utc(wall, zone or local_tz())
            if dt is not None:
                return dt
    raise ValueError(
        f"date bound {raw!r} is not a date or time this stack can read "
        "(use ISO 8601, e.g. 2026-11-30 or 2026-11-30T19:41:17-05:00). Nothing was read."
    )
