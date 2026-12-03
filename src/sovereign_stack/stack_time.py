"""
Sovereign Stack time: the present moment, in the owner's local time, given at
the door.

WHY THIS EXISTS (2026-12-01). The owner made the Local Time Law that day. Its
part (6) reads: "THE DOOR GIVES THE TIME. When a seat arrives at any door of
the Stack, the door tells it the present date and time in his local time. That
is Sovereign Stack time. Every seat takes its time from the door, and from the
Stack after it, and from no other clock or zone. A seat that cannot read the
time says so and does not guess." Seats are models on several platforms; many
have no clock of their own and had been guessing the date. No door gave the
time before this module.

THE PUBLIC FUNCTIONS
  read_clock()            -> the machine's clock, once, as an aware UTC moment
  stack_time(moment=None) -> the present time in the owner's zone, as a dict:
                               local_iso  "2026-12-01T11:35:02-05:00"
                               plain      "Tuesday, December 1, 2026, 11:35:02 AM EST"
                               zone       "America/New_York"
                               utc_iso    "2026-12-01T16:35:02Z"
                             (all four name the same moment, to the second)
  stack_time_line(t, stored_stamps=False) -> the one line every door prints first
  local_iso_of(moment)    -> one moment in the owner's local ISO form, or None
  shown_stamp(raw, length=None) -> a STORED stamp shown in the owner's local
                             time (display only; added 2026-12-02)
  record_stamp(moment=None) -> the stamp a record writer stores: the moment in
                             the owner's zone with its offset, to the
                             microsecond (added 2026-12-02, Local Time Law
                             part 3)

The zone is the owner's setting, instants.local_tz() (SOVEREIGN_LOCAL_TZ,
default America/New_York); this module adds no zone constant of its own. It
reads nothing from the store and writes nothing anywhere. It never raises: if
no zone can be loaded at all, the result says the local time is unavailable
and the line tells the seat not to guess.

The plain form is built from fixed English names, not strftime("%A"/"%B"),
whose words follow the process locale.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from .instants import local_tz

logger = logging.getLogger(__name__)

LINE_PREFIX = "SOVEREIGN STACK TIME: "

# The instruction that follows the time on every door. HQ's wording, 2026-12-01.
_LINE_INSTRUCTION = (
    "This is the present time in the owner's local time. Take your time from this "
    "line and from the Stack after it, from no other clock or zone; if you cannot "
    "read it, say so and do not guess."
)

# The clause for pages that also list stored entries. Since the Local Time
# Law's part 3 (2026-12-02) the record stamps the owner's local time, and the
# doors show every stored entry's time in it (stack_time.shown_stamp), older
# UTC stamps converted for display only. A date written into a letter is a
# date, not a moment, and is shown as written. {zone} is the zone of the line.
_STORED_STAMPS_CLAUSE = (
    " Times of stored entries on this page are shown in the same zone ({zone}); "
    "each entry keeps the stamp it was written with."
)

_DESCENT_EXCEPTION_CLAUSE = " Times in THE DESCENT are {zone} time."


def _descent_zone_name() -> str | None:
    """The zone THE DESCENT shows its times in (descent.HOUSE_TZ), read from
    that module so the clause cannot drift from it; None if it cannot be
    read (then no exception is claimed)."""
    try:
        from .descent import HOUSE_TZ

        return getattr(HOUSE_TZ, "key", None) or str(HOUSE_TZ)
    except Exception:  # noqa: BLE001 - a door line never fails for this
        return None


_WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def read_clock() -> datetime:
    """The machine's clock, read once, as an aware UTC moment. The one place
    this module touches the real clock; tests replace it or pass a moment."""
    return datetime.now(timezone.utc)


def _utc_iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _as_utc_second(moment) -> datetime:
    """An injected or read moment as aware UTC, cut to the whole second. A
    naive datetime is taken as UTC (read_clock never returns one)."""
    if not isinstance(moment, datetime):
        raise TypeError(f"moment must be a datetime, not {type(moment).__name__}")
    if moment.tzinfo is None or moment.utcoffset() is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc).replace(microsecond=0)


def _plain(local: datetime) -> str:
    hour12 = local.hour % 12 or 12
    meridiem = "AM" if local.hour < 12 else "PM"
    return (
        f"{_WEEKDAYS[local.weekday()]}, {_MONTHS[local.month - 1]} {local.day}, "
        f"{local.year}, {hour12}:{local.minute:02d}:{local.second:02d} {meridiem} "
        f"{local.tzname()}"
    )


def _owner_zone():
    """(tzinfo, name) of the owner's zone: the ONE resolution that both the
    door's time (stack_time) and the record's stamps (record_stamp) use, so
    the time a door gives and the stamp a write gets cannot disagree. May
    raise if no zone at all can be loaded; each caller says what it does
    then."""
    tz = local_tz()
    return tz, getattr(tz, "key", None) or str(tz)


def stack_time(moment: datetime | None = None) -> dict:
    """The present time in the owner's zone. ``moment`` (aware, or naive read
    as UTC) replaces the clock, for tests; None reads the clock once.

    Returns {"local_iso", "plain", "zone", "utc_iso"}. Never raises. When the
    local time cannot be formed (no zone loadable, a moment out of range, a
    clock that failed) local_iso and plain are None, the value that could be
    read stays, and one more key, "unavailable", says why. That key appears
    only then."""
    try:
        when = _as_utc_second(read_clock() if moment is None else moment)
    except Exception as exc:  # noqa: BLE001 - never raise from the door's clock
        return {
            "local_iso": None,
            "plain": None,
            "zone": None,
            "utc_iso": None,
            "unavailable": f"the clock could not be read: {type(exc).__name__}: {exc}",
        }
    utc_iso = _utc_iso(when)
    try:
        tz, zone = _owner_zone()
        local = when.astimezone(tz)
        return {
            "local_iso": local.isoformat(),
            "plain": _plain(local),
            "zone": zone,
            "utc_iso": utc_iso,
        }
    except Exception as exc:  # noqa: BLE001 - never raise from the door's clock
        logger.warning("stack_time: the owner's local time could not be formed: %s", exc)
        return {
            "local_iso": None,
            "plain": None,
            "zone": None,
            "utc_iso": utc_iso,
            "unavailable": (
                "the owner's time zone could not be loaded on this server: "
                f"{type(exc).__name__}: {exc}"
            ),
        }


def stack_time_line(t: dict | None = None, *, stored_stamps: bool = False) -> str:
    """The one line every door prints first, built from stack_time()'s result
    (``t``; None reads the clock now). ``stored_stamps`` adds the clause for
    pages that also list stored entries."""
    if t is None:
        t = stack_time()
    if t.get("local_iso") and t.get("plain"):
        line = f"{LINE_PREFIX}{t['plain']} ({t['local_iso']}, {t['zone']}). {_LINE_INSTRUCTION}"
        if stored_stamps:
            line += _STORED_STAMPS_CLAUSE.format(zone=t["zone"])
            # THE DESCENT shows its times on New York's clock (descent.HOUSE_TZ,
            # fixed) for every owner; for an owner in another zone the clause
            # names that exception, so it never claims the owner's zone for a
            # block shown in another (review note 3, 2026-12-02).
            descent_zone = _descent_zone_name()
            if descent_zone and descent_zone != t["zone"]:
                line += _DESCENT_EXCEPTION_CLAUSE.format(zone=descent_zone)
        return line
    reason = t.get("unavailable") or "the present time could not be read"
    return (
        f"{LINE_PREFIX}unavailable on this call ({reason}). Do not guess the date "
        "or the time; say that you cannot read it."
    )


def record_stamp(moment: datetime | None = None) -> str:
    """THE ONE STAMP MAKER FOR THE RECORD (Local Time Law, part 3; 2026-12-02).

    The moment as ISO-8601 in the owner's zone WITH ITS OFFSET, to the
    microsecond, e.g. "2026-12-02T19:30:55.469905-05:00". ``moment`` is the
    instant the writer read (aware; a naive one is taken as UTC, the same rule
    as stack_time); None reads the clock once through read_clock().

    THE ZONE is resolved by _owner_zone(), the code stack_time() uses for the
    door: SOVEREIGN_LOCAL_TZ, else owner.json's timezone, else America/New_York
    (instants.local_tz). The offset is whatever that zone has at that moment
    (zoneinfo), never a fixed offset and never the zone's letters.

    THE SHAPE is datetime.isoformat(), as every writer used before this build:
    so, exactly as before, the fraction is left out when the microsecond is 0.

    THE WRITE NEVER FAILS FOR WANT OF A ZONE. If no zone can be loaded at all,
    the stamp is the same moment in UTC ("+00:00"), the form every writer used
    before this build, and the failure is logged."""
    if moment is None:
        moment = read_clock()
    if moment.tzinfo is None or moment.utcoffset() is None:
        moment = moment.replace(tzinfo=timezone.utc)
    try:
        tz, _zone = _owner_zone()
        return moment.astimezone(tz).isoformat()
    except Exception as exc:  # noqa: BLE001 - a write never fails for want of a zone
        logger.warning("record_stamp: the owner's zone could not be loaded; stamping UTC: %s", exc)
        return moment.astimezone(timezone.utc).isoformat()


def owner_zone_name() -> str | None:
    """The name of the owner's zone, as the door's line names it (e.g.
    "Asia/Kolkata"), for an answer that shows a converted time and must say
    which zone it is in (review LT6, 2026-12-02). None when no zone can be
    loaded, which is exactly when shown_stamp and local_iso_of convert
    nothing."""
    try:
        return _owner_zone()[1]
    except Exception:  # noqa: BLE001 - the caller then shows no zone, as it converted nothing
        return None


def shown_stamp(raw, length: int | None = None) -> str:
    """A STORED stamp as a reader is shown it (Local Time Law, part 3;
    2026-12-02): the same moment in the owner's local time with its offset, to
    the second, e.g. "2026-12-02T19:30:55-05:00"; ``length`` cuts it (10 = the
    local date, 16 = to the minute, 19 = to the second without the offset).

    DISPLAY ONLY. Nothing here is stored or written back: the entry keeps the
    exact text it was written with (the stamp is part of its claim id).

    Shown AS STORED (cut to ``length``) when it cannot be read, when it names
    no time of day (a bare date or month: there is no moment to move, and
    moving midnight would change the date), or when the owner's zone cannot
    be loaded. A stamp with no zone is read by instants' stored-stamp rule."""
    from .instants import _parts, parse_stamp

    text = raw if isinstance(raw, str) else ("" if raw is None else str(raw))
    as_stored = text[:length] if length else text
    parts = _parts(text)
    if parts is None or parts[1] in ("year", "month", "day"):
        return as_stored
    local = local_iso_of(parse_stamp(text))
    if not local:
        return as_stored
    return local[:length] if length else local


def local_iso_of(moment: datetime | None) -> str | None:
    """One moment in the owner's local ISO form (to the second), or None when
    it cannot be formed. For a door's own "generated" line, so that a door
    states the present time in one zone only."""
    if moment is None:
        return None
    return stack_time(moment).get("local_iso")
