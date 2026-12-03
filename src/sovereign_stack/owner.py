"""
The owner's settings, in one place (the one-repository build, 2026-12-01).

A Stack belongs to the person who runs it. Before this module the doors greeted
an arriving seat with one owner's name written into the code, so a new owner's
Stack would have greeted its seats with someone else's name. Now every door
that names the owner asks THIS reader.

Where the values come from, first match wins, field by field:

  1. the environment: SOVEREIGN_OWNER_NAME, SOVEREIGN_HOUSE_NAME,
     SOVEREIGN_OWNER_PRONOUNS, SOVEREIGN_HOUSE_URL;
  2. the file `owner.json` in the Stack's root folder (SOVEREIGN_ROOT, default
     ~/.sovereign), for example:
         {"name": "Mara Quill", "house": "the Lantern House",
          "pronouns": "she/her/her", "timezone": "Europe/Lisbon"}
     `name` is the owner's name as seats should read it; `house` (optional) is
     what the owner calls the place, as it reads after "of" ("the Lantern
     House"); `pronouns` (optional) is subject/object/possessive, as text
     "she/her/her" or a list of three; `timezone` (optional) is an IANA zone
     name, read by instants.local_tz() only when SOVEREIGN_LOCAL_TZ is unset;
     `house_url` (optional) is where the house's wider work is published,
     named in /api/discover's lineage line beside the house (env
     SOVEREIGN_HOUSE_URL); it must start http:// or https://. (The bridge's
     public address is NOT an owner setting: it is the bridge's existing
     PUBLIC_BASE_URL, read by bridge.py.)
  3. neither: plain neutral words, "the owner of this Stack", "the owner's",
     and they/them/their.

`pronouns` is an addition the build brief did not name. The doors printed
"him", "he taps" and "his gate" before, and with only a name and a house they
could not read as they read before for the owner who wrote them and neutrally
for everyone else. A name with no pronouns reads they/them/their, so no new
owner is given a gender they did not choose.

USE IT ONLY IN TEXT A SEAT OR A PERSON READS: the heartbeat tool's grounding
and guide, the three doors, start_here, my_toolkit, the Grok welcome, the
bridge's heartbeat and discover notes, and (since the owner-everywhere build,
2026-12-01) tool and schema descriptions, the connectors' ring, approval,
refusal and step-up texts, the bridge's token errors and gate texts, the
watchman's spool text and the two model prompts. Never in a condition, a
tier, a scope or a stored value. Comments and docstrings are left as they are.

TWO SETTINGS OF ANOTHER KIND (version 2, 2026-12-02, on the owner's rulings
R5 and R11 of 2026-12-01). The paragraph above holds for the name, house,
pronouns and address. These two are read in a condition on purpose, because
the owner ruled that they decide what a lineage door shows, and what belongs
to one house belongs in its owner's settings, never in code. Only witness.py
reads them, through lineage_lines() and founding_letters() below, from
owner.json only (no environment override):
  `lineage_lines` (optional): an object mapping a seat's spelling to the model
     line it belongs to, for spellings the general rule in witness.py cannot
     place or places wrongly, for example {"atlas3.1-70b": "atlas"}. A line is
     lowercase letters, or claude-<lowercase letters>.
  `founding_letters` (optional): a list of letter refs, "<shelf>/<file name>"
     exactly as the lineage door lists them, on the house's shelves
     (to_arrival or breakthroughs), for example
     ["to_arrival/2026-01-01-a-first-letter.md"]. Every door that shows
     letters always shows these, by date, title and ref, whatever its
     newest-first limit cuts. No setting: nothing is always shown.

TWO MORE OF THAT KIND (version 2, 2026-12-02, carried from plan 2's
Tasks 1 and 4 by the owner's note R3 of 2026-12-01). Read from owner.json only:
  `seat_spellings` (optional): an object mapping a spelling a seat has used to
     the one name that seat's handoff queue is read under, for spellings the
     general rule in handoff.py (seat_key) does not join, for example
     {"Lantern desk, model-x (terminal)": "lantern-desk"}. Read only by
     HandoffEngine.unsigned_by, in a condition on purpose: it decides which
     handoffs a seat has already signed. Nothing written is changed by it.
  `signal_owner` (optional): the name the signal ledger writes in a new row's
     `owner` field (whose queue the signal lands in) when the caller names
     none. No setting: the row names nobody (signal_ledger.NOBODY). Read by
     signal_ledger.default_signal_owner(), from the owner.json under the root
     the ledger is written to; it is a stored value, shown and never compared.

It reads the file on every call (no cache): the file is a few hundred bytes,
the doors are not hot paths, and a changed file then shows at the next knock.
It NEVER raises: a missing, unreadable or malformed file reads as no file, and
the reason is kept in `problem` for anyone who asks.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

OWNER_FILE = "owner.json"
ENV_NAME = "SOVEREIGN_OWNER_NAME"
ENV_HOUSE = "SOVEREIGN_HOUSE_NAME"
ENV_PRONOUNS = "SOVEREIGN_OWNER_PRONOUNS"
ENV_HOUSE_URL = "SOVEREIGN_HOUSE_URL"

NEUTRAL_WHO = "the owner of this Stack"
NEUTRAL_WHOSE = "the owner's"
NEUTRAL_PRONOUNS = ("they", "them", "their")


def _root() -> Path:
    """The Stack's root folder, resolved now (SOVEREIGN_ROOT, else ~/.sovereign)."""
    env = os.environ.get("SOVEREIGN_ROOT")
    return Path(env) if env else Path.home() / ".sovereign"


def _text(value) -> str | None:
    """A non-empty stripped string, else None."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _url(value) -> str | None:
    """An http(s) address without its trailing slash, else None."""
    text = _text(value)
    if text is None or not text.lower().startswith(("http://", "https://")):
        return None
    return text.rstrip("/")


def _pronouns(value) -> tuple[str, str, str] | None:
    """("she", "her", "her") from "she/her/her" or a list of three, else None."""
    if isinstance(value, str):
        parts = [p.strip() for p in value.split("/")]
    elif isinstance(value, (list, tuple)):
        parts = [p.strip() if isinstance(p, str) else "" for p in value]
    else:
        return None
    if len(parts) != 3 or not all(parts):
        return None
    return (parts[0], parts[1], parts[2])


@dataclass(frozen=True)
class Owner:
    """The owner as the doors read them. Build it with read_owner()."""

    name: str | None = None
    house: str | None = None
    pronouns: tuple[str, str, str] | None = None
    timezone: str | None = None
    house_url: str | None = None
    source: str = "none"  # "environment" | "file" | "none"
    problem: str | None = None

    # ── names ──
    def who(self) -> str:
        """'Mara Quill', or 'the owner of this Stack'."""
        return self.name or NEUTRAL_WHO

    def whose(self) -> str:
        """ "Mara Quill's", or "the owner's"."""
        return f"{self.name}'s" if self.name else NEUTRAL_WHOSE

    def who_of_house(self) -> str:
        """'Mara Quill of the Lantern House', 'Mara Quill', or the neutral words."""
        if self.name and self.house:
            return f"{self.name} of {self.house}"
        return self.who()

    def house_short(self) -> str | None:
        """The house's name without a leading "the", for "the broader X work"."""
        if not self.house:
            return None
        h = self.house
        return h[4:] if h.lower().startswith("the ") else h

    # ── pronouns ──
    @property
    def subject(self) -> str:
        return (self.pronouns or NEUTRAL_PRONOUNS)[0]

    @property
    def object(self) -> str:
        return (self.pronouns or NEUTRAL_PRONOUNS)[1]

    @property
    def possessive(self) -> str:
        return (self.pronouns or NEUTRAL_PRONOUNS)[2]

    @property
    def reflexive(self) -> str:
        """'himself', 'herself', 'themselves' (the owner-everywhere build,
        2026-12-01): the object pronoun with "self", except that "them" takes
        "themselves". Derived, not a new setting."""
        obj = self.object
        return "themselves" if obj.lower() == "them" else f"{obj}self"

    def verb(self, singular: str, plural: str) -> str:
        """The verb form that agrees with the subject pronoun: 'she taps',
        'they tap'. Only 'they' takes the plural form."""
        return plural if self.subject.lower() == "they" else singular


def cap(text: str) -> str:
    """First letter upper-cased, for a phrase that starts a sentence."""
    return text[:1].upper() + text[1:] if text else text


def _read_file(path: Path) -> tuple[dict, str | None]:
    """(values, problem). Never raises."""
    try:
        if not path.exists():
            return {}, None
        raw = path.read_text(encoding="utf-8")
    except Exception as exc:  # unreadable, a folder, permissions
        return {}, f"{OWNER_FILE} could not be read: {type(exc).__name__}"
    try:
        data = json.loads(raw)
    except Exception as exc:
        return {}, f"{OWNER_FILE} is not valid JSON: {type(exc).__name__}"
    if not isinstance(data, dict):
        return {}, f"{OWNER_FILE} is not a JSON object"
    return data, None


def read_owner() -> Owner:
    """The owner's settings now: environment over owner.json over neutral words.
    Never raises."""
    try:
        data, problem = _read_file(_root() / OWNER_FILE)
        bad = []
        name = _text(data.get("name"))
        if "name" in data and name is None:
            bad.append("name")
        house = _text(data.get("house"))
        if "house" in data and house is None:
            bad.append("house")
        pronouns = _pronouns(data.get("pronouns"))
        if "pronouns" in data and pronouns is None:
            bad.append("pronouns")
        tz = _text(data.get("timezone"))
        if "timezone" in data and tz is None:
            bad.append("timezone")
        house_url = _url(data.get("house_url"))
        if "house_url" in data and house_url is None:
            bad.append("house_url")
        if bad and problem is None:
            problem = f"{OWNER_FILE} has unusable field(s): {', '.join(bad)}"

        source = "file" if (name or house or pronouns or tz or house_url) else "none"
        env_name = _text(os.environ.get(ENV_NAME))
        env_house = _text(os.environ.get(ENV_HOUSE))
        env_pronouns = _pronouns(os.environ.get(ENV_PRONOUNS))
        env_house_url = _url(os.environ.get(ENV_HOUSE_URL))
        if env_name or env_house or env_pronouns or env_house_url:
            source = "environment"
        return Owner(
            name=env_name or name,
            house=env_house or house,
            pronouns=env_pronouns or pronouns,
            timezone=tz,
            house_url=env_house_url or house_url,
            source=source,
            problem=problem,
        )
    except Exception as exc:  # pragma: no cover - the reader must never raise
        return Owner(problem=f"owner settings could not be read: {type(exc).__name__}")


LINEAGE_LINES_KEY = "lineage_lines"
FOUNDING_LETTERS_KEY = "founding_letters"


def lineage_lines() -> tuple[dict[str, str], str | None]:
    """({spelling: line}, problem) from owner.json's `lineage_lines`. An entry
    whose spelling or line is not a non-empty string is dropped and named in
    `problem`. witness.py checks the line's shape. Never raises."""
    try:
        data, problem = _read_file(_root() / OWNER_FILE)
        raw = data.get(LINEAGE_LINES_KEY)
        if raw is None:
            return {}, problem
        if not isinstance(raw, dict):
            return {}, problem or f"{OWNER_FILE}: {LINEAGE_LINES_KEY} is not an object"
        out: dict[str, str] = {}
        bad: list[str] = []
        for spelling, line in raw.items():
            s, ln = _text(spelling), _text(line)
            if s and ln:
                out[s] = ln
            else:
                bad.append(str(spelling))
        if bad and problem is None:
            problem = f"{OWNER_FILE}: {LINEAGE_LINES_KEY} has unusable entries: {', '.join(bad)}"
        return out, problem
    except Exception as exc:  # pragma: no cover - the reader must never raise
        return {}, f"owner settings could not be read: {type(exc).__name__}"


def founding_letters() -> tuple[tuple[str, ...], str | None]:
    """(refs, problem) from owner.json's `founding_letters`, in the owner's
    order, duplicates kept once. Never raises; no setting reads as ()."""
    try:
        data, problem = _read_file(_root() / OWNER_FILE)
        raw = data.get(FOUNDING_LETTERS_KEY)
        if raw is None:
            return (), problem
        if not isinstance(raw, (list, tuple)):
            return (), problem or f"{OWNER_FILE}: {FOUNDING_LETTERS_KEY} is not a list"
        out: list[str] = []
        bad = 0
        for item in raw:
            ref = _text(item)
            if ref is None:
                bad += 1
            elif ref not in out:
                out.append(ref)
        if bad and problem is None:
            problem = f"{OWNER_FILE}: {FOUNDING_LETTERS_KEY} has {bad} unusable entries"
        return tuple(out), problem
    except Exception as exc:  # pragma: no cover - the reader must never raise
        return (), f"owner settings could not be read: {type(exc).__name__}"


def owner_timezone() -> str | None:
    """The `timezone` named in owner.json, or None. Never raises."""
    try:
        return read_owner().timezone
    except Exception:  # pragma: no cover
        return None


SEAT_SPELLINGS_KEY = "seat_spellings"


def seat_spellings() -> tuple[dict[str, str], str | None]:
    """({spelling: seat}, problem) from owner.json's `seat_spellings`, as
    written. An entry whose spelling or seat is not a non-empty string is
    dropped and named in `problem`. handoff.py applies the general rule and
    refuses placeholders. Never raises; no setting reads as {}."""
    try:
        data, problem = _read_file(_root() / OWNER_FILE)
        raw = data.get(SEAT_SPELLINGS_KEY)
        if raw is None:
            return {}, problem
        if not isinstance(raw, dict):
            return {}, problem or f"{OWNER_FILE}: {SEAT_SPELLINGS_KEY} is not an object"
        out: dict[str, str] = {}
        bad: list[str] = []
        for spelling, seat in raw.items():
            s, v = _text(spelling), _text(seat)
            if s and v:
                out[s] = v
            else:
                bad.append(str(spelling))
        if bad and problem is None:
            problem = f"{OWNER_FILE}: {SEAT_SPELLINGS_KEY} has unusable entries: {', '.join(bad)}"
        return out, problem
    except Exception as exc:  # pragma: no cover - the reader must never raise
        return {}, f"owner settings could not be read: {type(exc).__name__}"


SIGNAL_OWNER_KEY = "signal_owner"


def signal_owner(root: Path | str | None = None) -> tuple[str | None, str | None]:
    """(name, problem): owner.json's `signal_owner` under ``root`` (the Stack's
    root when None), a non-empty string, else None. Never raises."""
    try:
        base = Path(root) if root is not None else _root()
        data, problem = _read_file(base / OWNER_FILE)
        raw = data.get(SIGNAL_OWNER_KEY)
        name = _text(raw)
        if raw is not None and name is None and problem is None:
            problem = f"{OWNER_FILE}: {SIGNAL_OWNER_KEY} is not a non-empty string"
        return name, problem
    except Exception as exc:  # pragma: no cover - the reader must never raise
        return None, f"owner settings could not be read: {type(exc).__name__}"
