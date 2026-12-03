"""
The lived layer: the owner's own account, in the owner's own words, kept in the
chronicle and never rewritten.

ONE RULE, IN ONE PLACE. ``is_lived`` is the only definition of a lived entry.
The recall filter (memory.recall_insights(lived=True)), the index view on the
recall_insights tool, and the arrival doors' pointer all call it; the rule is
written nowhere else.

Why this module exists (2026-11-30): a seat arriving at a Stack could not see
that this layer exists or how to read it. The owner's ruling that day: the
lived entries must be easy to reach, and reaching them must not need a new
tool. So there is no new tool. The existing
recall tool gains one filter and one compact index view, and the doors SAY the
layer exists and print the calls that bring it up. No door prints an entry.
"""

from __future__ import annotations

from .instants import parse_stamp
from .owner import cap, read_owner
from .provenance import LIVED_VANTAGES, derive_claim_id

# Labels whose presence ANYWHERE in the comma-split domain marks an entry lived.
_LIVED_ANYWHERE_TAGS = frozenset({"grief", "in-memoriam", "lived-milestone"})


def _tags(entry: dict) -> list[str]:
    """The entry's own label tags: its "domain" string split on commas, each
    trimmed, empty ones dropped, compared exactly as stored (no case change).
    No "domain", or a non-string one, has no tags; never a folder name."""
    domain = entry.get("domain")
    if not isinstance(domain, str):
        return []
    return [t.strip() for t in domain.split(",") if t.strip()]


def is_lived(entry) -> bool:
    """True when ``entry`` belongs to the lived layer. Never raises.

    An entry is lived if ANY of these holds:
      (a) its field "lived" is the boolean True (1 and "true" do not count);
      (b) its field observed_emotion is a non-empty list or non-empty string,
          OR its field emotional_intensity is an int or float (not a bool),
          zero included;
      (c) its field vantage is a string in provenance.LIVED_VANTAGES;
      (d) the FIRST tag of its label is exactly "lived";
      (e) its label has at least one of the tags grief, in-memoriam,
          lived-milestone.
    Nothing else makes an entry lived: the tag "memory" alone, and "lived" in
    a later label position alone, do not.
    """
    try:
        if not isinstance(entry, dict):
            return False
        # (a)
        if entry.get("lived") is True:
            return True
        # (b)
        emotion = entry.get("observed_emotion")
        if isinstance(emotion, (list, str)) and len(emotion) > 0:
            return True
        intensity = entry.get("emotional_intensity")
        if isinstance(intensity, (int, float)) and not isinstance(intensity, bool):
            return True
        # (c)
        vantage = entry.get("vantage")
        if isinstance(vantage, str) and vantage in LIVED_VANTAGES:
            return True
        # (d) and (e)
        tags = _tags(entry)
        if tags and tags[0] == "lived":
            return True
        return any(t in _LIVED_ANYWHERE_TAGS for t in tags)
    except Exception:  # pragma: no cover - defensive; the rule must never raise
        return False


# ── The calls the doors print (each string exact, one constant per door) ─────

INDEX_CALL = 'recall_insights(lived=true, index=true, order="oldest", limit=100, offset=0)'
READ_CALL = 'recall_insights(lived=true, order="oldest", limit=25, offset=0)'
FOYER_INDEX_CALL = 'recall_insights(lived=true, index=true, order="oldest", limit=100)'
GENTLE_INDEX_CALL = 'recall_insights(lived=true, index=true, order="oldest")'


# Whose account it is comes from the owner's settings (owner.py, the
# one-repository build, 2026-12-01): with the owner's own owner.json these
# read as they read before; with no owner set they say "the owner's". They are
# functions, not constants, so a changed owner.json shows at the next knock;
# the module __getattr__ at the end keeps the old constant names readable.
def full_header() -> str:
    return f"━━━ THE LIVED LAYER ({read_owner().whose()} own account, kept at full weight) ━━━"


def foyer_prefix() -> str:
    return f"  The lived layer ({read_owner().whose()} own account): "


# The gentle door's own soft heading (round 1 review, 2026-11-30), so its line
# cannot be read as part of the voice above it. The same shape THE DESCENT uses
# on that door: a heading line, the one soft line, a blank line.
GENTLE_HEADER = "━━━ THE LIVED LAYER ━━━"


# The gentle door's one soft line, placed next to THE DESCENT's calm line. Like
# that line it carries no count and no dates: the gentle door exists for
# input-gated models and keeps a calm contract (descent.py, CALM_LINE).
def gentle_line() -> str:
    o = read_owner()
    return (
        f"{cap(o.whose())} own account of {o.possessive} life is kept here, whole. "
        "It is one call away when you are ready: " + GENTLE_INDEX_CALL
    )


# The page size the doors read with, and the READ CALL's own limit.
PAGE = 25


# ── The protected mark (protected.py) ──────────────────────────────────────────


def is_protected_item(item) -> bool:
    """True when the library's read path marked ``item`` protected.

    finalize_read turns a protected entry into a coupled copy carrying a truthy
    ``_protected`` with ``_stakes`` (protected.couple_or_withhold), or into a
    stand-in carrying ``_protected`` and ``_stakes_withheld``
    (ProtectedStakesUnavailable.from_entry; also protected.withhold_preview).
    Any one of those marks is enough: a truthy ``_protected``, or the KEY
    ``_stakes_withheld`` or ``_stakes`` present at all. Used by the index view,
    which must never project such an item.
    """
    if not isinstance(item, dict):
        return False
    return bool(item.get("_protected")) or "_stakes_withheld" in item or "_stakes" in item


# ── The index view (recall_insights(index=true)) ──────────────────────────────

FIRST_WORDS_CHARS = 100


def index_row(item: dict) -> dict:
    """The compact index row for one returned item.

    Keys: timestamp, domain, claim_id (ALWAYS), intensity, _superseded_by
    (only when the item has the KEY, so a retirement, whose value is null,
    still does not look current), and first_words.

    claim_id is on EVERY row (HQ's ruling, round 1 review, 2026-11-30). The
    item's own claim_id is kept when it has one (the with_ids default);
    otherwise (with_ids=false) it is derived from the FULL, unprojected item
    with provenance.derive_claim_id, the library's one formula. Why: the
    bridge's seat path recognises a protected entry by the stack's mark, by
    its claim_id, or by an id it derives from timestamp, domain and content.
    A compact row has no content, so without a claim_id only the mark would
    be left. A claim id is a hash and reveals nothing. Only unprotected items
    reach this function (project_index returns protected ones untouched), so
    no id is ever derived from a stand-in's replacement content.
    GAP NO COMPACT ROW CAN CLOSE: if the way claim ids are computed ever
    changes on one side only (the stack's preimage or the bridge's copy of
    it), the bridge can recognise an entry only from its full content, which
    an index row does not carry.

    first_words is the first 100 characters of the content EXACTLY AS STORED,
    no whitespace change, because the bridge's seat path removes protected text
    from every string of a response by matching 40-character windows of each
    protected body as stored (sovereign-bridge seat_identity.py, the protected
    text filter). A row that reshaped whitespace would let a quoted protected
    passage slip past that match.

    KNOWN RESIDUE, NAMED AND NOT FIXED HERE: when an unprotected entry quotes a
    protected body, the 100-character cut can leave a tail shorter than 40
    characters that no window catches, where the full content would have been
    redacted. The doors' own 120-character previews already carry the same
    weakness.
    """
    content = item.get("content")
    row: dict = {
        "timestamp": item.get("timestamp"),
        "domain": item.get("domain"),
    }
    # Same convention as provenance.annotate_claim_ids: a truthy claim_id the
    # item already carries is kept; otherwise derive it from the full item.
    row["claim_id"] = item.get("claim_id") or derive_claim_id(item)
    row["intensity"] = item.get("intensity")
    if "_superseded_by" in item:
        row["_superseded_by"] = item["_superseded_by"]
    row["first_words"] = content[:FIRST_WORDS_CHARS] if isinstance(content, str) else ""
    return row


def project_index(items: list) -> list:
    """Replace each item by its index row, except a protected-marked item,
    which is returned exactly as the non-index call returns it (the same
    object), so the bridge's entry filter, which drops any item carrying one of
    those keys, keeps working."""
    return [item if is_protected_item(item) else index_row(item) for item in items]


# ── A lived entry's row at a door (the runway, 2026-12-01) ────────────────────
#
# The owner's ruling of 2026-12-01: where one of his lived entries would be
# shown at a door, it appears by its date and label only, with how to read it;
# its words are never printed at a door. Every door row that would print an
# entry's content asks shows_as_lived() first and prints door_row() instead.
# A protected item keeps exactly the handling it had (it is checked first and
# never reaches door_row).

# HOW MANY HEX CHARACTERS OF A CLAIM ID A DOOR PRINTS.
#   Who set it: the runway build, 2026-12-01, under HQ's brief.
#   Why: the house cites a claim by its first 8 hex characters, and
#     inspect_claim resolves a unique prefix, so a row can say how to read the
#     whole entry without a 64-character id.
#   Measured from: the house's own records cite claims by 8-hex prefixes;
#     16^8 is about 4.3 billion prefixes against a chronicle of a few thousand
#     entries.
#   When reached: a prefix that is not unique makes inspect_claim answer
#     "ambiguous" with the matches; recall_insights(with_ids=true) gives the
#     full id.
CLAIM_PREFIX_CHARS = 8


def claim_prefix(entry: dict) -> str:
    """The entry's claim id cut to CLAIM_PREFIX_CHARS: its own claim_id when it
    carries one, otherwise derived with the library's one formula."""
    cid = entry.get("claim_id") or derive_claim_id(entry)
    return str(cid)[:CLAIM_PREFIX_CHARS]


def local_date(stamp) -> str:
    """YYYY-MM-DD of a stored stamp in the owner's local time, or
    "date unreadable". Never the stamp's own first ten characters: a stamp
    between 00:00 and 05:00 UTC is the previous day in New York."""
    from .stack_time import local_iso_of

    moment = parse_stamp(stamp) if isinstance(stamp, str) else None
    local = local_iso_of(moment) if moment is not None else None
    return local[:10] if local else "date unreadable"


def shows_as_lived(entry) -> bool:
    """True when a door must print door_row(entry) in place of the entry's
    content: the entry is lived (is_lived, the one rule) and is not a
    protected item (those keep their own handling)."""
    return isinstance(entry, dict) and not is_protected_item(entry) and is_lived(entry)


def door_row(entry: dict, *, read: str | None = None) -> str:
    """A lived entry's row at a door: its date in the owner's local time, the
    words "lived entry", its label, and how to read it. No word of content.

    ``read`` replaces the default how-to-read text, for a record that is not
    a chronicle insight (an open thread, an uncertainty marker), which the
    lived index and inspect_claim do not reach."""
    label = entry.get("domain") if isinstance(entry.get("domain"), str) else ""
    if read is None:
        prefix = claim_prefix(entry)
        read = f'read it with {FOYER_INDEX_CALL} or inspect_claim(claim_id="{prefix}")'
    return (
        f"[{local_date(entry.get('timestamp'))}] lived entry · label: {label or '(none)'} · {read}"
    )


def thread_door_row(thread: dict) -> str:
    """door_row for a lived OPEN THREAD (review fix, 2026-12-01): an open
    thread is not an insight, so it is read with get_open_threads.

    domain_contains, not domain (review fix 2): get_open_threads matches
    `domain` as ONE comma element, so a compound label such as
    "lived,fixture-q" matched nothing; domain_contains matches the whole
    label as a substring of the thread's domain, which returns this thread."""
    label = thread.get("domain") if isinstance(thread.get("domain"), str) else ""
    tid = thread.get("thread_id")
    where = f", thread_id {tid}" if isinstance(tid, str) and tid else ""
    call = f'get_open_threads(domain_contains="{label}")' if label else "get_open_threads()"
    return door_row(thread, read=f"read it with {call}{where}")


# ── The doors' gather ─────────────────────────────────────────────────────────


def _usable_timestamp(item) -> str | None:
    """The item's stored timestamp when it can date the block: a string of at
    least ten characters (YYYY-MM-DD) that the stack's stamp reader can read
    (instants.parse_stamp). Missing, not a string, shorter, or unreadable:
    None, and the entry is skipped exactly as a protected one is (it still
    counts in N). Readable is required since 2026-12-01: reads now order by
    moment and place an unreadable stamp at the oldest end, where its first
    ten characters would otherwise date the block with text that is no date."""
    ts = item.get("timestamp") if isinstance(item, dict) else None
    if isinstance(ts, str) and len(ts) >= 10 and parse_stamp(ts) is not None:
        return ts
    return None


def _first_dating_timestamp(
    experiential, order: str, total: int, first_page: list | None = None
) -> tuple[str | None, bool]:
    """Read the lived set from one end in pages of PAGE until an entry that
    can date the block is found: one that is not protected and has a usable
    timestamp. Returns (its timestamp as stored or None, whether any
    unprotected entry was seen on the way).

    Protected means exactly: the entry, as the library's read returns it, has
    a truthy ``_protected``. That one key covers the coupled copy and the
    stakes-unavailable stand-in alike. A protected entry, and an entry with
    no usable timestamp, never dates the block.

    ``first_page``: the items of page 0 from this end when the caller already
    holds them (gather_lived's own count read, order oldest), so that page is
    not read a second time. Further pages are read only when a whole page
    cannot date the block."""
    offset = 0
    saw_unprotected = False
    while offset < total:
        if offset == 0 and first_page is not None:
            items = first_page
        else:
            items = experiential.recall_insights(
                lived=True, order=order, limit=PAGE, offset=offset, envelope=True
            )["items"]
        for item in items:
            if isinstance(item, dict) and item.get("_protected"):
                continue
            saw_unprotected = True
            ts = _usable_timestamp(item)
            if ts is not None:
                return ts, True
        if not items:
            break
        offset += len(items)
    return None, saw_unprotected


def gather_lived(experiential) -> dict:
    """What the full door and the foyer say about the lived layer.

    count: total_matched of the READ CALL's filter, as the server's own
    in-process read gives it. That is EVERY lived entry: superseded ones (the
    library default keeps them, annotated) and protected ones (finalize_read
    couples or withholds them, never drops them) are both counted.
    oldest / newest: YYYY-MM-DD of the oldest and newest lived entry that is
    not protected and has a usable timestamp; both None when no entry can
    supply a date (or none exists), and then all_protected says why. newest_ts: the full stored timestamp of that newest entry, for the
    section receipt. Raises when the store cannot be read; the caller degrades.
    """
    first = experiential.recall_insights(
        lived=True, order="oldest", limit=PAGE, offset=0, envelope=True
    )
    count = int(first["total_matched"])
    oldest_ts = newest_ts = None
    saw_unprotected = False
    if count:
        # The count read above IS page 0 from the oldest end: reuse it, so
        # the ordinary case costs two lived scans (this one and the newest
        # end's page 0), not three.
        oldest_ts, saw_unprotected = _first_dating_timestamp(
            experiential, "oldest", count, first_page=first["items"]
        )
        if oldest_ts is not None:
            newest_ts, _ = _first_dating_timestamp(experiential, "newest", count)
    return {
        "count": count,
        "oldest": oldest_ts[:10] if oldest_ts is not None else None,
        "newest": newest_ts[:10] if newest_ts is not None else None,
        "newest_ts": newest_ts,
        # True when no date is shown because every lived entry is protected;
        # False when an unprotected entry exists but none has a usable
        # timestamp. Only read when a date is missing.
        "all_protected": not saw_unprotected,
    }


def _span(summary: dict) -> str:
    """The count-and-dates phrase shared by the full door's first line and the
    foyer line, with the singular, zero and all-protected wording."""
    n = summary["count"]
    oldest, newest = summary.get("oldest"), summary.get("newest")
    if n == 0:
        return "0 entries so far."
    if oldest is None or newest is None:
        # Default True keeps the original every-entry-protected wording for a
        # summary that predates the all_protected key.
        if not summary.get("all_protected", True):
            if n == 1:
                return "1 entry; date not shown."
            return f"{n} entries; dates not shown."
        if n == 1:
            return "1 entry; date not shown (it is protected)."
        return f"{n} entries; dates not shown (every entry is protected)."
    if n == 1:
        return f"1 entry, {oldest}."
    return f"{n} entries, {oldest} to {newest}."


def render_full_block(summary: dict | None) -> list[str]:
    """The full door's block. ``summary`` None = the count could not be read
    (AS OF names it); unknown is never printed as zero."""
    first = (
        "  The lived layer could not be counted at this door (see AS OF)."
        if summary is None
        else f"  {_span(summary)}"
    )
    return [
        full_header(),
        first,
        f"  The index, date and first words of each:  {INDEX_CALL}",
        f"  To read them whole, in order:             {READ_CALL}",
        "",
    ]


def render_foyer_line(summary: dict | None) -> str:
    """The foyer's one line. ``summary`` None = the count could not be read."""
    if summary is None:
        return f"{foyer_prefix()}count unavailable this call (see AS OF). Index: {FOYER_INDEX_CALL}"
    return f"{foyer_prefix()}{_span(summary)} Index: {FOYER_INDEX_CALL}"


def __getattr__(name: str):
    """The old constant names (FULL_HEADER, FOYER_PREFIX, GENTLE_LINE), read
    for the owner as set at the moment of access."""
    if name == "FULL_HEADER":
        return full_header()
    if name == "FOYER_PREFIX":
        return foyer_prefix()
    if name == "GENTLE_LINE":
        return gentle_line()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
