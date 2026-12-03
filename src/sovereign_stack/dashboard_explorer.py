"""
The chronicle explorer of the console (version 2 plan, step 9; ruling R13 B).

A read-only page of the console where the owner browses and searches his
chronicle on his own machine. It is the piece of the console most able to put
private words into a browser, so the rules come first:

1. ONE WAY IN. Every entry reaches a response through
   ``memory.ExperientialMemory.recall_insights``: the Stack's own read path,
   which folds the supersession ledger and the protected list in
   ``memory.finalize_read``. No route here opens a record file, and no rule
   for what is protected or lived is written here: protected is the mark the
   read path sets (``lived.is_protected_item``), lived is ``lived.is_lived``,
   the lived locator is ``dashboard.withhold_lived``.
2. LIVED ENTRIES SEND NO WORDS. A lived entry is shown by its time, its layer,
   the words "lived entry" and its label, in a list, in search results and
   when opened. No other field of it is put in any response (the owner's
   ruling of 2026-12-01).
3. PROTECTED RECORDS are handled as the console's existing readers handle
   them: the notice ``protected.PROTECTED_PREVIEW_NOTICE`` with the time and
   label, never the content or the stakes. When the protected list cannot be
   read whole the read path raises ``protected.ProtectedLedgerUnreadable``
   and the explorer refuses, naming protected.jsonl (since commit c4bc633
   every reader refuses the same way).
4. GET ONLY. Nothing here writes; the chronicle is read through a subclass of
   ExperientialMemory whose constructor creates no folder.
5. LOCAL TO THE MACHINE. A Host that is not a local name on the bound port is
   refused; the server must be bound to loopback and the peer must be
   loopback (the rule /hq/* follows); the cross-site header goes only to the
   console's own origin; every response says no-store. Nothing of the
   explorer goes into /snapshot.json or /events.
6. BEHIND A SWITCH, OFF BY DEFAULT: the environment variable named by
   ``SWITCH_ENV`` (read on every request, as the console reads HQ_PUSH_DISABLED
   and its other settings). Off: every route here answers "not enabled" and
   the header link stays an HTML comment.

Two filters reach further than a locator shows, so lived and protected entries
are matched only on what they show (time, layer, label): a word search matches
them on their label alone, never their content, and a seat filter never
matches them. Otherwise a search for a word would tell the browser which lived
entries contain it. The search query is never echoed back in a response.
"""

from __future__ import annotations

import os
import re
import sys
import urllib.parse
from pathlib import Path

from . import dashboard, lived, protected
from . import stack_time as stack_clock
from .instants import bound_instant, parse_stamp, stamp_key
from .memory import ExperientialMemory

# ── The switch ───────────────────────────────────────────────────────────────

# Set by the explorer builder, 2026-12-02. "on" or "1" turns the explorer on;
# anything else, or unset, leaves it off. Read on every request so the setting
# in the console's environment (its launchd plist) is the one switch.
SWITCH_ENV = "SOVEREIGN_EXPLORER"
_SWITCH_ON_VALUES = frozenset({"on", "1"})

PREFIX = "/explorer"

# The header link. index.html carries no trace of the explorer, so with the
# switch off the console's page is served byte for byte as it is. With the
# switch on, the index route inserts LINK once, just before ANCHOR (the
# console's aurora toggle in the header, which occurs once). If the anchor is
# not there exactly once, the page is served unchanged and no link is drawn:
# a page change can hide the link, never break the page.
LINK = (
    b'<a class="theme-toggle explorer-link" href="/explorer" title="Chronicle explorer" '
    b'aria-label="Open the chronicle explorer">&#9776;</a>\n        '
)
ANCHOR = b'<button class="theme-toggle" id="aurora-toggle"'


def enabled() -> bool:
    """Exactly "on" or "1": no other spelling, case or spacing turns it on."""
    return os.environ.get(SWITCH_ENV, "") in _SWITCH_ON_VALUES


def owns(path: str) -> bool:
    return path == PREFIX or path.startswith(PREFIX + "/")


def index_with_link(body: bytes | None) -> bytes | None:
    """The index page with the explorer link drawn (LINK inserted once before
    ANCHOR). Called only when the switch is on. Unchanged when the anchor is
    absent or not unique."""
    if body is None or body.count(ANCHOR) != 1:
        return body
    return body.replace(ANCHOR, LINK + ANCHOR, 1)


# ── Sizes ────────────────────────────────────────────────────────────────────

# Rows per page when the page does not ask. Set by the explorer builder,
# 2026-12-02: one screen of rows on a desktop. Not measured on real entries
# (the builder may not read them). Reached: the reply says truncated and gives
# the next page.
DEFAULT_PAGE_SIZE = 50
# The largest page a request may ask for. Set by the explorer builder,
# 2026-12-02, to bound the size of one reply while a whole chronicle is read
# per request anyway. Not measured. Reached: a larger ask is refused with 400
# naming this number.
MAX_PAGE_SIZE = 200
# The longest first line a list row carries. 160 because the console's own
# newest-entry preview is 160 characters (dashboard.py, latest.insight.preview),
# so a row shows no more than the console already does. Reached: the row says
# first_line_cut and the entry opens whole.
FIRST_LINE_CHARS = 160
# The longest part of an entry's text one open sends. Set by the explorer
# builder, 2026-12-02, so one reply stays small enough to draw at once. NOT
# measured on real entries (the builder may not read them); HQ may set it from
# the live chronicle's longest entries. Reached: the reply's `cut` says which
# characters were sent, how many there are, and the `from` to ask for next.
TEXT_PART_CHARS = 20000

# Every match is fetched from recall (this, as its `limit`), then paged here.
# Why: recall has no seat filter, and lived and protected entries must be
# matched only on what they show, so both filters run on the whole matched set
# before a page is cut, and the counts describe what the page could show. Not
# a limit on anything: recall slices with it and a Python slice past the end
# is the whole list.
_ALL = sys.maxsize

_CLAIM_ID = re.compile(r"^[0-9a-f]{64}$")


# ── The read (one way in) ────────────────────────────────────────────────────


class _ReadOnlyChronicle(ExperientialMemory):
    """ExperientialMemory without its constructor's mkdir: the same attributes
    (recall_insights and last_reflection_timestamp read root, insights_dir and
    supersessions_path), and no folder is created by a read route."""

    def __init__(self, root: Path):  # noqa: D107 - deliberately no super().__init__
        self.root = Path(root)
        self.insights_dir = self.root / "insights"
        self.learnings_dir = self.root / "learnings"
        self.transformations_dir = self.root / "transformations"
        self.threads_dir = self.root / "open_threads"
        self.thread_touches_file = self.root / "thread_touches.jsonl"
        self.archives_dir = self.root / "archives"
        self.archives_index = self.archives_dir / "index.jsonl"
        self.supersessions_path = self.root / "supersessions.jsonl"


class BadRequest(ValueError):
    """A request the explorer cannot answer as asked (400)."""


def _chronicle_root() -> Path:
    return dashboard._sovereign_root() / "chronicle"


def _recall(**kwargs) -> dict | None:
    """recall_insights' full envelope over every match, or None when this root
    has no chronicle (nothing is created to make one). Raises
    ProtectedLedgerUnreadable from the read path. Date bounds are checked
    before this (_filters), so any other error here is a read failure, and
    handle() answers it with its type name only: an error's message is never
    sent, because it could carry a field of an entry."""
    root = _chronicle_root()
    if not (root / "insights").is_dir():
        return None
    reader = _ReadOnlyChronicle(root)
    return reader.recall_insights(envelope=True, with_ids=True, limit=_ALL, offset=0, **kwargs)


# ── What a response may carry about one entry ────────────────────────────────


def _kind(item: dict) -> str:
    """protected, lived or entry. Protected first, so a protected record keeps
    exactly its own handling (as dashboard.lived_locator_needed does)."""
    if lived.is_protected_item(item):
        return "protected"
    if lived.is_lived(item):
        return "lived"
    return "entry"


def _time(stamp) -> dict:
    """A stored stamp as Stack time: the owner's local time with its zone
    (stack_time over the moment the stamp names; a zone-less stamp is read by
    instants' rule). An unreadable stamp says so and shows the stored text."""
    moment = parse_stamp(stamp)
    if moment is None:
        return {"unreadable": True, "stored": stamp if isinstance(stamp, str) else None}
    t = stack_clock.stack_time(moment)
    if t.get("local_iso"):
        return {"local": t["local_iso"], "plain": t["plain"], "zone": t["zone"]}
    return {"unavailable": t.get("unavailable"), "utc": t.get("utc_iso")}


def _label(item: dict) -> str | None:
    domain = item.get("domain")
    return domain if isinstance(domain, str) else None


# THE ONE TEXT FILTER. Every string a response carries passes through it, by
# _filtered over the assembled answer, never field by field from a list. It is
# the console's own redaction pass (dashboard.redact_log_line, as its log tail
# uses), so credential-shaped strings in the owner's own entries are replaced
# before they are sent. A module name, so a test can stand in for it.
_redact = dashboard.redact_log_line


# The one key whose value is not passed to the filter: "id", the address the
# explorer itself gives an entry in a row, an opened entry or a chain link
# (its claim id, derived on read, or a breadcrumb naming one). Chosen by KEY,
# never by the shape of a string: a 64-hex string in a seat, a vantage, the
# content or a receipt goes through the filter like any other. Even under
# "id" the value must be a full claim id (64 lowercase hex), which can hold
# nothing else; anything else there is filtered too. Why skip at all: the
# filter's long-hex rule would replace the address and the entry could not be
# opened.
_ID_KEY = "id"


def _filtered(obj, key: str | None = None):
    """``obj`` with every string in it (at any depth of dicts and lists) passed
    through the one text filter, and whether any string changed. Keys are the
    explorer's own and are not filtered; see _ID_KEY for the one value kept."""
    if isinstance(obj, str):
        if key == _ID_KEY and _CLAIM_ID.match(obj):
            return obj, False
        out = _redact(obj)
        return out, out != obj
    if isinstance(obj, dict):
        changed = False
        new = {}
        for k, v in obj.items():
            new[k], c = _filtered(v, k)
            changed = changed or c
        return new, changed
    if isinstance(obj, (list, tuple)):
        changed = False
        new_list = []
        for v in obj:
            nv, c = _filtered(v)
            new_list.append(nv)
            changed = changed or c
        return new_list, changed
    return obj, False


def _str(value) -> str | None:
    return value if isinstance(value, str) else None


def _sent(answer: dict, *, mark: bool, already_changed: bool = False) -> dict:
    """An assembled answer as it is sent: every string through the filter.
    With ``mark`` (ordinary entries), ``redacted`` is True when any string sent
    differs from what is stored: computed from the answer itself, so it cannot
    drift from a list of fields. Lived and protected locators carry no mark
    (the owner's ruling lists their fields), but are filtered all the same."""
    out, changed = _filtered(answer)
    if mark:
        out["redacted"] = bool(changed or already_changed)
    return out


def _lived_row(item: dict) -> dict:
    locator = dashboard.withhold_lived(item)  # time, layer, label: nothing else
    return _sent(
        {
            "kind": "lived",
            "time": _time(locator.get("timestamp")),
            "layer": _str(locator.get("layer")),
            "label": locator.get("domain"),
            "notice": dashboard.LIVED_PREVIEW_NOTICE,
        },
        mark=False,
    )


def _protected_row(item: dict) -> dict:
    return _sent(
        {
            "kind": "protected",
            "time": _time(item.get("timestamp")),
            "label": _label(item),
            "notice": protected.PROTECTED_PREVIEW_NOTICE,
        },
        mark=False,
    )


def _replaced_state(item: dict) -> dict:
    if "_superseded_by" not in item:
        return {"replaced": False, "retired": False}
    return {
        "replaced": item["_superseded_by"] is not None,
        "retired": item["_superseded_by"] is None,
    }


def row(item: dict) -> dict:
    """The list and search row for one item: built field by field, never by
    passing the entry on."""
    kind = _kind(item)
    if kind == "protected":
        return _protected_row(item)
    if kind == "lived":
        return _lived_row(item)
    # The whole text is filtered before the first line is cut from it, so a
    # cut never splits a redaction.
    text, text_changed = _filtered(_str(item.get("content")) or "")
    stripped = text.strip()
    first = stripped.splitlines()[0] if stripped else ""
    cut = len(first) > FIRST_LINE_CHARS or len(stripped.splitlines()) > 1
    sent = _sent(
        {
            "kind": "entry",
            "id": _str(item.get("claim_id")),
            "time": _time(item.get("timestamp")),
            "layer": _str(item.get("layer")),
            "label": _label(item),
            "seat": _str(item.get("source_instance")) or None,
            **_replaced_state(item),
        },
        mark=True,
        already_changed=text_changed,
    )
    sent["first_line"] = first[:FIRST_LINE_CHARS]  # already filtered, whole, above
    sent["first_line_cut"] = cut
    return sent


def _link(cid: str, by_id: dict[str, dict]) -> dict:
    """One end of a chain link: the linked item as a short row (an ordinary
    entry by id, time, layer and label; lived and protected by their
    locators), or "not found" when the read does not hold it."""
    item = by_id.get(cid)
    if item is None:
        return {"kind": "not found", "id": cid}
    kind = _kind(item)
    if kind == "protected":
        return _protected_row(item)
    if kind == "lived":
        return _lived_row(item)
    return {
        "kind": "entry",
        "id": cid,
        "time": _time(item.get("timestamp")),
        "layer": _str(item.get("layer")),
        "label": _label(item),
    }


_WITHHELD_SUMMARY = (
    "withheld: one end of this link is a lived entry, a protected record, or "
    "not in this read, so its summary is not sent"
)


def _chain(item: dict, items: list[dict], by_id: dict[str, dict]) -> dict:
    """What the entry replaced and what replaced it, from the read path only:
    its own `supersedes` breadcrumb, plus every item the folded ledger marks
    as replaced by it (`_superseded_by`, which also covers links made by
    supersede_insight that leave no breadcrumb), and its own `_superseded_by`.
    A summary text is sent only when both ends are ordinary entries."""
    cid = item.get("claim_id")
    replaced_ids: list[str] = []
    crumb = item.get("supersedes")
    if isinstance(crumb, list):
        replaced_ids.extend(x for x in crumb if isinstance(x, str))
    replaced_ids.extend(
        other.get("claim_id")
        for other in items
        if cid and other.get("_superseded_by") == cid and isinstance(other.get("claim_id"), str)
    )
    replaced_ids = list(dict.fromkeys(replaced_ids))
    replaced = [_link(x, by_id) for x in replaced_ids]
    own_summary = item.get("carry_forward_summary")
    chain: dict = {"replaced": replaced}
    if isinstance(own_summary, str) and own_summary:
        if all(r.get("kind") == "entry" for r in replaced):
            chain["replaced_summary"] = own_summary
        else:
            chain["replaced_summary"] = _WITHHELD_SUMMARY
    if "_superseded_by" in item:
        successor = item["_superseded_by"]
        if successor is None:
            chain["replaced_by"] = {"kind": "retired"}
            succ_ok = True
        else:
            chain["replaced_by"] = _link(successor, by_id)
            succ_ok = chain["replaced_by"].get("kind") == "entry"
        summary = item.get("_carry_forward_summary")
        if isinstance(summary, str) and summary:
            chain["carry_forward"] = summary if succ_ok else _WITHHELD_SUMMARY
    else:
        chain["replaced_by"] = None
    return chain


def _receipts(item: dict) -> list[dict]:
    out: list[dict] = []
    receipts = item.get("verified_by")
    if not isinstance(receipts, list):
        return out
    for r in receipts:
        if not isinstance(r, dict):
            continue
        status = r.get("checked_at_write")
        out.append(
            {
                "kind": _str(r.get("kind")),
                "ref": _str(r.get("ref")) or None,
                "status": status if isinstance(status, str) else "not stamped at write",
                "note": _str(r.get("note")) or None,
            }
        )
    return out


def opened(item: dict, items: list[dict], by_id: dict[str, dict], start: int) -> dict:
    """One entry opened. Lived and protected: their locators only, as in a
    list. Ordinary: its whole text (in parts of TEXT_PART_CHARS), layer,
    receipts with their status, and its chain."""
    kind = _kind(item)
    if kind == "protected":
        return _protected_row(item)
    if kind == "lived":
        return _lived_row(item)
    # Filtered whole before it is cut into parts, so a part never splits a
    # redaction and every part's offsets count the text as sent.
    text, text_changed = _filtered(_str(item.get("content")) or "")
    total = len(text)
    if start < 0 or (start > 0 and start >= total):
        raise BadRequest(f"from must be between 0 and {max(total - 1, 0)} for this entry")
    end = min(start + TEXT_PART_CHARS, total)
    cut = None
    if start > 0 or end < total:
        cut = {
            "sent_from": start,
            "sent_to": end,
            "total_chars": total,
            "part_chars": TEXT_PART_CHARS,
            "next_from": end if end < total else None,
            "how": "the text was cut; ask again with from=<next_from> for the rest",
        }
    intensity = item.get("intensity")
    answer = {
        "kind": "entry",
        "id": _str(item.get("claim_id")),
        "time": _time(item.get("timestamp")),
        "layer": _str(item.get("layer")),
        "label": _label(item),
        "seat": _str(item.get("source_instance")) or None,
        "vantage": _str(item.get("vantage")),
        "intensity": intensity
        if isinstance(intensity, (int, float)) and not isinstance(intensity, bool)
        else None,
        "content_chars": total,
        "cut": cut,
        "receipts": _receipts(item),
        "chain": _chain(item, items, by_id),
        **_replaced_state(item),
    }
    sent = _sent(answer, mark=True, already_changed=text_changed)
    sent["content"] = text[start:end]  # already filtered, whole, above
    return sent


def _notes(items: list[dict]) -> list[str]:
    notes: list[str] = []
    if any(i.get("_protected_fold_state") == "ledger-absent" for i in items):
        notes.append(
            "the protected list (protected.jsonl) is absent at this root, so no "
            "record here is treated as protected"
        )
    return notes


# ── The three answers ────────────────────────────────────────────────────────


def _int(params: dict, name: str, default: int) -> int:
    raw = params.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except ValueError:
        raise BadRequest(f"{name} must be a whole number") from None


def _page(params: dict) -> tuple[int, int]:
    page = _int(params, "page", 1)
    size = _int(params, "size", DEFAULT_PAGE_SIZE)
    if page < 1:
        raise BadRequest("page must be 1 or more")
    if size < 1 or size > MAX_PAGE_SIZE:
        raise BadRequest(f"size must be between 1 and {MAX_PAGE_SIZE} (MAX_PAGE_SIZE)")
    return page, size


def _filters(params: dict) -> dict:
    out = {}
    for param, arg in (
        ("domain", "domain"),
        ("layer", "layer_filter"),
        ("from", "start_date"),
        ("to", "end_date"),
    ):
        value = (params.get(param) or "").strip()
        if not value:
            continue
        if param in ("from", "to"):
            # The same reading recall gives a bound (instants.bound_instant),
            # done here so an unreadable bound is refused naming only the
            # parameter, before anything is read.
            try:
                bound_instant(value, end=param == "to")
            except ValueError:
                raise BadRequest(
                    f"{param} is not a date or time the Stack can read "
                    "(for example 2026-12-01, or 2026-12-01T09:30)"
                ) from None
        out[arg] = value
    return out


def _match_count(item: dict, kind: str, terms: list[str]) -> int:
    """How many query terms an item matches, on what it may be matched on:
    an ordinary entry's content and label (recall's own blob), a lived or
    protected item's label only."""
    label = (_label(item) or "").lower()
    if kind == "entry":
        blob = ((item.get("content") or "") + " " + (item.get("domain") or "")).lower()
    else:
        blob = label
    return sum(1 for t in terms if t in blob)


def browse(params: dict, *, query: str | None = None) -> dict:
    """The list (newest first) or, with ``query``, the search (by relevance,
    through recall's own word match), with filters, a page, and coverage."""
    page, size = _page(params)
    seat = (params.get("seat") or "").strip()
    terms = [t.lower() for t in query.split() if t] if query else []
    if query is not None and not terms:
        raise BadRequest("search needs at least one word")
    filters = _filters(params)
    # THE STORE AS THE FILTERS SHOW IT, read without the words. Every count,
    # note, partial reason and scope line of a search answer comes from this
    # read and from the rows the explorer keeps, never from recall's match
    # set: recall matches words against content the explorer does not show
    # (a lived entry's, a protected record's), and its envelope (scope.note,
    # the ledger state of the matched entries, the protected-list note) would
    # tell a browser whether a guessed word is in that hidden content. So a
    # search whose only matches are hidden reads byte for byte like a search
    # with no match. The words read (below) only chooses the rows.
    base = _recall(order="newest", **filters)
    envelope = base
    if terms and base is not None:
        envelope = _recall(query=query, order="relevance", **filters)
    as_of = stack_clock.stack_time()
    if envelope is None:
        return {
            "as_of": as_of,
            "rows": [],
            "coverage": {
                "total_matched": 0,
                "returned": 0,
                "page": page,
                "size": size,
                "truncated": False,
                "partial_reasons": [],
                "scope": None,
                "notes": ["no chronicle at this root"],
            },
        }
    kept: list[tuple[int, dict]] = []
    for item in envelope["items"]:
        kind = _kind(item)
        if seat and (kind != "entry" or item.get("source_instance") != seat):
            continue
        count = 0
        if terms:
            count = _match_count(item, kind, terms)
            if count == 0:
                continue
        kept.append((count, item))
    if terms:
        # Re-ranked on what each item may be matched on, so an order made from
        # a lived entry's content does not reach the page. Ties: newest first.
        kept.sort(
            key=lambda pair: (
                pair[0],
                stamp_key(pair[1].get("timestamp")),
                _label(pair[1]) or "",
                pair[1].get("claim_id") or "",
            ),
            reverse=True,
        )
    total = len(kept)
    offset = (page - 1) * size
    page_items = [item for _count, item in kept[offset : offset + size]]
    truncated = total > offset + len(page_items)
    reasons = [r for r in base.get("partial_reasons", []) if not r.startswith("truncated:")]
    if truncated:
        reasons.append(f"truncated:{total}")
    scope = dict(base.get("scope") or {})
    # recall's note keys on ITS total; this one on what the explorer shows.
    scope["note"] = "an empty result is a measurement of these stores only" if total == 0 else None
    notes = _notes(base["items"])
    notes.append(
        "lived entries and protected records are matched only on what they show "
        "(time, layer, label): a word search matches their label, a seat filter "
        "never matches them"
    )
    return {
        "as_of": as_of,
        "order": "relevance" if terms else "newest",
        "rows": [row(item) for item in page_items],
        "coverage": {
            "total_matched": total,
            "returned": len(page_items),
            "page": page,
            "size": size,
            "truncated": truncated,
            "next_page": page + 1 if truncated else None,
            "partial_reasons": reasons,
            "scope": scope,
            "notes": notes,
        },
    }


def open_entry(params: dict) -> dict | None:
    """One entry by its full claim id; None when the read does not hold it."""
    cid = (params.get("id") or "").strip().lower()
    if not _CLAIM_ID.match(cid):
        raise BadRequest("id must be a full claim id: 64 hexadecimal characters")
    start = _int(params, "from", 0)
    envelope = _recall(order="newest")
    if envelope is None:
        return None
    items = envelope["items"]
    by_id = {i.get("claim_id"): i for i in items if isinstance(i.get("claim_id"), str)}
    item = by_id.get(cid)
    if item is None:
        return None
    return {
        "as_of": stack_clock.stack_time(),
        "entry": opened(item, items, by_id, start),
        "partial_reasons": [
            r for r in envelope.get("partial_reasons", []) if not r.startswith("truncated:")
        ],
        "notes": _notes([item]),
    }


# ── The routes ───────────────────────────────────────────────────────────────

_STATIC_DIR = Path(__file__).parent / "dashboard_web_static"
_ASSETS = {
    PREFIX: ("explorer.html", "text/html; charset=utf-8"),
    PREFIX + "/": ("explorer.html", "text/html; charset=utf-8"),
    PREFIX + "/explorer.js": ("explorer.js", "application/javascript; charset=utf-8"),
    PREFIX + "/explorer.css": ("explorer.css", "text/css; charset=utf-8"),
}
# The page loads only its own files and the console's style.css (whose fonts
# are inline data: URLs); it may fetch only this server; it cannot be framed.
_PAGE_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; "
    "font-src 'self' data:; img-src 'self' data:; connect-src 'self'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
# Keys whose values were filtered when built (rows, an opened entry).
_BUILT_KEYS = frozenset({"rows", "entry"})
_SAFETY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


def _json(handler, code: int, payload: dict) -> None:
    """Every string of a JSON answer passes through the one text filter exactly
    once: rows and an opened entry were filtered when they were built (_sent,
    which also marks them), and everything else here (coverage, notes, scope,
    errors) is filtered now. Once, because the filter is not idempotent (its
    authorization pattern can take the word after an earlier replacement), so
    a second pass would change text whose offsets were already counted."""
    headers = dict(handler._read_cors_headers())
    headers.update(_SAFETY_HEADERS)
    payload = {k: v if k in _BUILT_KEYS else _filtered(v)[0] for k, v in payload.items()}
    handler._send_json(code, payload, cors=False, headers=headers)


def _asset(handler, name: str, content_type: str) -> None:
    p = _STATIC_DIR / name
    try:
        body = p.read_bytes()
    except OSError:
        _json(handler, 500, {"error": f"{name} missing"})
        return
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    for k, v in _SAFETY_HEADERS.items():
        handler.send_header(k, v)
    if name.endswith(".html"):
        handler.send_header("Content-Security-Policy", _PAGE_CSP)
    handler.end_headers()
    handler.wfile.write(body)


def handle(handler, parsed) -> None:
    """Answer one GET under /explorer. `handler` is the console's
    DashboardHandler; its own Host, peer and cross-site rules are used."""
    path = parsed.path
    if not enabled():
        _json(handler, 404, {"error": "not enabled", "switch": SWITCH_ENV})
        return
    if not handler._host_ok():
        _json(handler, 403, {"error": "host not allowlisted"})
        return
    reason = handler._studio_only()
    if reason is not None:
        _json(handler, 403, {"error": reason.replace("panel", "explorer", 1)})
        return
    if path in _ASSETS:
        _asset(handler, *_ASSETS[path])
        return
    params = {k: v[-1] for k, v in urllib.parse.parse_qs(parsed.query).items()}
    try:
        if path == PREFIX + "/api/list":
            _json(handler, 200, browse(params))
        elif path == PREFIX + "/api/search":
            _json(handler, 200, browse(params, query=params.get("q") or ""))
        elif path == PREFIX + "/api/entry":
            answer = open_entry(params)
            if answer is None:
                _json(handler, 404, {"error": "no entry with that id in this read"})
            else:
                _json(handler, 200, answer)
        else:
            _json(handler, 404, {"error": "not found"})
    except protected.ProtectedLedgerUnreadable as exc:
        # The message names protected.jsonl under the chronicle folder, and no
        # absolute path or content (protected._unreadable).
        _json(handler, 503, {"error": f"the explorer refuses: {exc}", "file": "protected.jsonl"})
    except BadRequest as exc:
        _json(handler, 400, {"error": str(exc)})
    except Exception as exc:  # noqa: BLE001 - a read failure must not leak text
        _json(handler, 500, {"error": f"the chronicle could not be read ({type(exc).__name__})"})
