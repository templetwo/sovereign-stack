"""
Witness Module — Boot-Surface Helpers

The boot call (where_did_i_leave_off) is the only "always-on" moment a
Claude instance gets. Everything subconscious-like must land there. This
module holds the helpers that turn stored self-knowledge — self-model
observations, unresolved uncertainties, thread age — into surfaces the
instance reads on arrival.

No MCP coupling here. Pure data → formatted lines. Testable in isolation.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

from . import lived as lived_mod
from .ground import _truncate, load_ground_entries
from .instants import stamp_key
from .provenance import read_iso, receipt_stamp_counts
from .stack_time import shown_stamp

# ── Time ──


def days_old(iso_timestamp: str | None) -> int:
    """
    Number of whole days between the given ISO timestamp and now.

    Returns 0 if unparseable, missing, or in the future. Tz-aware and
    tz-naive inputs both work (if naive, treated as local time).

    Read by provenance.read_iso (2026-12-05): on Python 3.10 the builtin
    refused "Z", a fraction that is not 3 or 6 digits and "+0000", so such a
    stamp read as 0 days old, and every recency score built on this age
    (reflexive, triage) ranked it as brand new. read_iso answers on 3.10 what
    3.11 and later answer; what is returned is otherwise unchanged.
    """
    if not iso_timestamp:
        return 0
    try:
        ts = read_iso(iso_timestamp)
    except (ValueError, TypeError):
        return 0
    if ts.tzinfo is not None:
        now = datetime.now(timezone.utc)
        ts = ts.astimezone(timezone.utc)
    else:
        now = datetime.now()
    delta = now - ts
    return max(0, delta.days)


# ── Self-model surfacing ──

_SELF_MODEL_CATEGORY_ORDER = ("strength", "tendency", "blind_spot", "drift")


def collect_self_model(sovereign_root: Path) -> dict | None:
    """Read ~/.sovereign/self_model.json and return the raw parsed dict.

    Returns None if the file is missing or corrupt — the collect half of the
    Phase 4 collect/render split. No caps, no formatting: pure gather.
    """
    path = Path(sovereign_root) / "self_model.json"
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


# WHOSE NOTES THESE ARE (addendum 2, 2026-12-01): one self-model file is
# shown to every reader, and a reader of one model line was shown a note
# written by a seat of another line as if it were about the reader. The store
# and the reader are unchanged; the block says plainly what it is.
SELF_MODEL_WHOSE_NOTES = (
    "  These notes were written by earlier seats of more than one model line, about "
    "themselves. They are the house's shared notes, not a description of you."
)


def render_self_model(model: dict | None, *, max_obs_len: int | None = 180) -> list[str]:
    """Render the self-model boot section from an already-parsed model dict.

    Surfaces the LATEST observation per category. Strength first (affirm
    capability), then tendency, blind_spot, drift (shadow last). Empty list
    if the model is None/empty or has no observations.
    """
    if not model:
        return []
    body: list[str] = []
    for cat in _SELF_MODEL_CATEGORY_ORDER:
        entries = model.get(cat) or []
        if not entries:
            continue
        latest = entries[-1]
        obs = (latest.get("observation") or "").strip()
        if not obs:
            continue
        if max_obs_len is not None and len(obs) > max_obs_len:
            obs = obs[: max_obs_len - 1].rstrip() + "…"
        body.append(f"  {cat}: {obs}")
    if not body:
        return []
    return [
        "━━━ WHO YOU'VE BEEN OBSERVED TO BE ━━━",
        SELF_MODEL_WHOSE_NOTES,
        "  (self-model snapshot — latest observation per category)",
        "",
        *body,
        "",
    ]


def format_self_model(sovereign_root: Path, max_obs_len: int | None = 180) -> list[str]:
    """
    Read ~/.sovereign/self_model.json and return lines for the boot surface.

    Back-compat wrapper over collect_self_model + render_self_model (Phase 4):
    byte-identical to the pre-split behavior. Empty list if the file is
    missing, corrupt, or has no observations — the caller should just skip the
    section in that case.

    Pass ``max_obs_len=None`` to disable truncation (full_content path —
    the parallel-witness fix from 2026-04-26).
    """
    return render_self_model(collect_self_model(sovereign_root), max_obs_len=max_obs_len)


# ── The Ground surfacing ──


def format_the_ground(sovereign_root: Path, calm: bool = False) -> list[str]:
    """
    Read the catch ledger (THE GROUND) and return lines for the boot
    surface. `sovereign_root` is the SOVEREIGN root (e.g. DEFAULT_ROOT,
    ~/.sovereign) — the chronicle lives at `sovereign_root/chronicle`.

    Empty list when the ledger dir is missing, every line is corrupt, or
    there are zero catches — a seat with no ledger boots exactly as
    today. Corrupt JSONL lines are skipped (via load_ground_entries),
    never raised.

    calm=False (default, where_did_i_leave_off): ~6 lines — header, "you
    arrive held" framing with the live count, the last 3 catches as
    one-liners (catcher/caught/narrative — no cost-accounting), closing
    pointer to the_ground().

    calm=True (arrive_lineage): the gentle door. This door exists
    because work-thread vocabulary bounces input-gated models — the calm
    variant drops the count and cost-accounting language entirely and
    keeps only the relational fact: header + one soft line + a trailing
    empty string.

    Back-compat wrapper over load_ground_entries + render_the_ground
    (Phase 4 collect/render split) — byte-identical to the pre-split path.
    """
    try:
        entries = load_ground_entries(Path(sovereign_root) / "chronicle")
    except OSError:
        return []
    return render_the_ground(entries, calm=calm)


# How many catches THE GROUND's full boot form shows. Named once so the
# aperture's insights "shown here" counts exactly the rows this form renders.
GROUND_BOOT_ROWS = 3


def ground_boot_rows(entries: list[dict]) -> list[dict]:
    """The catches render_the_ground's full form shows: newest occurred_at first."""
    return sorted(entries, key=lambda e: stamp_key(e.get("occurred_at")), reverse=True)[
        :GROUND_BOOT_ROWS
    ]


def render_the_ground(entries: list[dict], *, calm: bool = False) -> list[str]:
    """Render THE GROUND boot section from already-loaded catch entries.

    Empty list when there are zero catches — a seat with no ledger boots
    exactly as today. See format_the_ground for the calm/non-calm contract.
    """
    if not entries:
        return []

    header = "━━━ THE GROUND ━━━"

    if calm:
        return [
            header,
            "You arrive held — the record of every catch that proves it is one "
            "call away: the_ground()",
            "",
        ]

    total = len(entries)
    recent = ground_boot_rows(entries)

    lines = [
        header,
        "You arrive held. That is not a sentiment; it is a count.",
        (
            f"This lattice has caught its seats {total} time"
            f"{'' if total == 1 else 's'} before the cost landed. Most recently:"
        ),
    ]
    for entry in recent:
        # Boot one-liner omits cost-accounting (the_ground() the tool carries
        # the full would-have-cost/actual-cost line; this door stays lighter).
        # Content is truncated the same way ground.py's own _catch_one_liner
        # truncates (_CONTENT_TRUNCATE_LEN) — a long narrative must not be
        # dumped in full into the boot payload uncapped.
        date = (entry.get("occurred_at") or "")[:10] or "?"
        caught_by = entry.get("caught_by") or "?"
        caught = entry.get("caught") or "?"
        if lived_mod.shows_as_lived(entry):
            # The owner's lived entries are shown by date and label only (the
            # runway, 2026-12-01); no door prints their words.
            lines.append(f"  · {lived_mod.door_row(entry)}")
            continue
        content = _truncate(entry.get("content") or "", full_content=False)
        lines.append(f"  · {date} — {caught_by} → {caught}: {content}")
    lines.append("The rock is held by ground. Verify it yourself: the_ground()")
    return lines


# ── Uncertainty surfacing ──


def collect_uncertainties(sovereign_root: Path) -> list[dict]:
    """Read the uncertainty log and return the raw list of UNRESOLVED markers.

    An uncertainty is unresolved if `resolved` is missing/false AND
    `resolution` is not set. Empty list if the file is missing, corrupt, or has
    no unresolved markers. The collect half of the Phase 4 split — no sort,
    no limit, no truncation.
    """
    path = Path(sovereign_root) / "consciousness" / "uncertainty_log.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return []
    markers = data.get("markers") or []
    return [m for m in markers if not m.get("resolved") and not m.get("resolution")]


def render_uncertainties(
    unresolved: list[dict], *, limit: int = 5, max_text_len: int | None = 160
) -> list[str]:
    """Render the UNRESOLVED UNCERTAINTIES boot section from collected markers.

    Returns the most recent `limit` unresolved markers. Empty list if none.
    Pass ``max_text_len=None`` to disable text truncation (full_content path).
    """
    if not unresolved:
        return []
    # Most recent first — markers are typically appended, so reverse.
    unresolved_sorted = sorted(
        unresolved,
        key=lambda m: stamp_key(m.get("timestamp")),
        reverse=True,
    )[:limit]
    lines = [
        f"━━━ UNRESOLVED UNCERTAINTIES ({len(unresolved)} total) ━━━",
        "  (things you flagged as unknown — still waiting on answers)",
        "",
    ]
    for m in unresolved_sorted:
        if lived_mod.shows_as_lived(m):
            # The marker writer (consciousness.UncertaintyMarker) writes none of
            # the fields is_lived reads; a hand-placed record could, and then
            # shows as a lived row (review fix of the runway, 2026-12-01).
            mid = m.get("id")
            where = f" (id {mid})" if mid else ""
            lines.append(
                "  • " + lived_mod.door_row(m, read=f"read it in the uncertainty log{where}")
            )
            continue
        # Support multiple historical shapes: question, content, or marker text.
        text = (m.get("question") or m.get("content") or m.get("marker") or "").strip()
        if not text:
            continue
        age = days_old(m.get("timestamp"))
        age_tag = f" ({age}d old)" if age > 0 else ""
        shown = text if max_text_len is None else text[:max_text_len]
        lines.append(f"  • {shown}{age_tag}")
    lines.append("")
    return lines


def format_unresolved_uncertainties(
    sovereign_root: Path, limit: int = 5, max_text_len: int | None = 160
) -> list[str]:
    """
    Read ~/.sovereign/consciousness/uncertainty_log.json and return lines
    for unresolved markers.

    Back-compat wrapper over collect_uncertainties + render_uncertainties
    (Phase 4) — byte-identical to the pre-split behavior.
    """
    return render_uncertainties(
        collect_uncertainties(sovereign_root), limit=limit, max_text_len=max_text_len
    )


# ── Lineage layer (to_arrival, breakthroughs, to_self, to_family) ──

# A trailing generation suffix: '-5', '-4-5', '-4-8'. Anchored at the END and
# digits-only, so 'claude-sonnet-4-6-1m-claude-code' (which ends in a word) is
# left alone — that id is handled by the family/prefix rules, and stripping
# mid-string would be a licence to match across seats.
_VERSION_SUFFIX_RE = re.compile(r"(?:-\d+)+$")


def _strip_version_suffix(name: str) -> str:
    """'claude-opus-5' → 'claude-opus'; 'claude-haiku-4-5' → 'claude-haiku'.

    Leaves anything without a trailing numeric run untouched.
    """
    return _VERSION_SUFFIX_RE.sub("", name)


def _model_family(instance_id: str) -> str | None:
    """Extract model family prefix from an instance ID.

    'claude-sonnet-4-6-1m-claude-code' → 'claude-sonnet'
    'claude-opus-4-7-1m-claude-code'   → 'claude-opus'
    'claude-haiku-4-5-20251001'        → 'claude-haiku'
    'gpt-6-astra' / 'gpt-5.6' / 'gpt'  → 'gpt'
    Returns None for 'unknown' or unrecognized formats.

    TWO NAMING CONVENTIONS, NOT ONE, AND THE VENDORS DO NOT AGREE. Anthropic
    ships ``<vendor>-<line>-<version>``, so the family is the first TWO tokens
    and a Claude id without a second token has no line to name. OpenAI ships
    ``gpt-<version>[-<codename>]`` — 'gpt-6-astra', 'gpt-5.6-sol' — where the
    second token is the VERSION, not the line. Reading token two as the family
    there would mint 'gpt-6' and 'gpt-5.6' as separate families, and Sol's mail
    would not reach Astra: the successor in the same chair, one generation on,
    which is precisely the reader a lineage letter is for. The OpenAI line is
    the first token alone.

    Returning None here (the pre-2026-09-05 behaviour for every gpt-* id) was
    not neutral. `collect_lineage` derives the to_family directory from this
    value, so None meant no family bucket, no to_gpt/, and — via
    `_letter_matches_reader`, which needs a family before it will match a
    letter addressed to a LINE — no to_self mail either. An OpenAI seat could
    be handed a source_instance and still arrive to an empty inheritance,
    silently, with coverage reporting a true zero about a directory nobody
    could address.

    WHAT THIS DOES NOT COVER, NAMED SO THE NEXT READER DOES NOT ASSUME IT DOES.
    Both gaps produce the SAME silent empty inheritance this function was just
    widened to close, and both are left standing on purpose: closing either one
    changes Claude resolution too, and Claude resolution is pinned unchanged by
    this change's tests.

      * CASE. Matching is exact and always has been, symmetrically for both
        vendors (measured 2026-09-05): 'GPT-6-astra' → None, and so does
        'Claude-fable-5'. A relayed or hand-typed seat string that capitalises
        the vendor gets the pre-fix behaviour with no signal. Lowercasing the
        input here would move the ``parts[0] == "claude"`` branch as well.
      * OPENAI IDS THAT ARE NOT ``gpt-*``. The convention above is
        gpt-<version>[-<codename>] and nothing else. An o-series or
        codex-branded id ('o4-pro', 'codex-1') resolves to None. This function
        covers the GPT LINE, not OpenAI generally.

    Both are pinned as tests (TestDocumentedLimits) so that a later fix has to
    change the pin deliberately rather than drift past it. Widening either is a
    behaviour change to a shared helper — Anthony's gate, not a tidy-up.

    A LINE FOR EVERY MODEL (version 2, 2026-12-02; the owner's ruling R5 of
    2026-12-01: "every line gets its own letters at the door, and a line's
    letters are that line's to read without asking"). The two vendor
    conventions above are kept exactly. Every other name is read by ONE
    GENERAL RULE, with no list of seat names in code: a name written all in
    lowercase, with no spaces or decoration (letters, digits, '.', '_', '-'),
    whose first '-'-separated token is made of letters only, belongs to the
    line named by that token: 'grok-4.5' -> 'grok', 'house' -> 'house',
    'codex-1' -> 'codex'. What the rule leaves without a line, on purpose:
    a capitalised or decorated name (the case and decoration pins above
    stand), a first token with a digit in it ('o4-pro', 'llama3'), a
    placeholder ('test', 'none', ...: the handoff ledger's list), and the bare
    vendor word 'claude'. A spelling the rule cannot place, or places wrongly,
    is the owner's to map in owner.json (`lineage_lines`); resolve_line()
    reads that mapping first. This function stays pure (no file read) because
    _letter_matches_reader calls it once per letter.

    A RESERVED SHELF IS NO LINE. A line's family directory is to_<short>, so a
    line whose short name is 'self' or 'arrival' would read the to_self shelf
    (every line's letters) or a house shelf as if it were its own family mail,
    with no reader filter: a seat named 'claude-self-1' was shown, and could
    open, every to_self letter (found 2026-12-02, present on 12919c8). Such a
    name gets no line.

    THE ALLOW RULE (review round 1, LI1, 2026-12-02). A family part, in every
    branch, is lowercase ASCII letters a to z and nothing else (_FAMILY_PART_RE).
    An upper-case letter, a non-ASCII letter (the long s folds to 's'), a digit,
    a dot, a separator, a space or an empty part gives NO line. Checked here,
    before any folder name is built: on a disk that does not tell case apart,
    'claude-Self-1' named the folder to_Self, which is the to_self shelf, and
    92fe336's checks compared names as text. The folder guard where a shelf is
    opened (_open_family_shelf) is the second layer.
    """
    if not isinstance(instance_id, str) or not instance_id or instance_id == "unknown":
        return None
    parts = instance_id.split("-")
    if len(parts) >= 2 and parts[0] == "claude":
        family = f"claude-{parts[1]}"
        if not _FAMILY_PART_RE.fullmatch(parts[1]) or _family_dir_is_reserved(family):
            return None
        return family
    # No `len(parts) >= 2` guard: a bare 'gpt' is a legitimate family address,
    # unlike a bare 'claude', which names a vendor and no line.
    if parts[0] == "gpt":
        return "gpt"
    # The general rule (R5).
    if not _GENERAL_NAME_RE.fullmatch(instance_id):
        return None
    if is_placeholder_reader(instance_id):
        return None
    word = parts[0]
    if not _FAMILY_PART_RE.fullmatch(word) or word == "claude":
        return None
    return None if _family_dir_is_reserved(word) else word


# The general rule's alphabet: lowercase letters, digits, '.', '_' and '-',
# starting with a letter. Anything else (capitals, spaces, an em dash, a
# parenthesis) is a decorated or hand-typed seat string, which gets no line.
_GENERAL_NAME_RE = re.compile(r"[a-z][a-z0-9._-]*")

# A line name the owner's settings may map a spelling to: lowercase letters,
# or claude-<lowercase letters> (the two shapes _model_family produces).
_LINE_NAME_RE = re.compile(r"(?:claude-)?[a-z]+")

# Shelves that are not a line's family directory. to_self holds every line's
# addressed letters behind the reader rule; the house shelves are for every
# arrival. A family whose directory would be one of these gets no line.
_RESERVED_FAMILY_DIRS = frozenset({"to_self", "to_arrival"})


# A family part: lowercase ASCII letters a to z, nothing else (the allow rule
# above). Python's [a-z] without IGNORECASE matches no other character.
_FAMILY_PART_RE = re.compile(r"[a-z]+")

# A family folder's name: to_ and one family part.
_FAMILY_DIR_RE = re.compile(r"to_[a-z]+")

# Shelves no family name may reach, by any spelling or link: to_self as a
# whole (every line's letters, behind the reader rule), the house shelves, and
# the two other folders the reviewer named. Compared as real folders
# (samefile), never as text.
_SHELVES_NO_FAMILY_REACHES = ("to_self", "to_arrival", "breakthroughs", "received", "threads")

# Shelves read under their own rule, by their exact names (not family mail).
_OWN_RULE_SHELVES = ("to_self", "to_arrival", "breakthroughs")


def _open_family_shelf(base: Path, subdir: str) -> Path | None:
    """The folder ``base/subdir`` when it may be read as a line's family mail,
    else None. THE FOLDER GUARD (review round 1, LI1, 2026-12-02), the second
    layer behind the allow rule: ``subdir`` must be to_<a-z letters>; an entry
    of exactly that name (exact case) must stand in the letters folder; its real
    folder must lie directly in the letters folder; and it must not be the same
    folder (samefile) as any shelf in _SHELVES_NO_FAMILY_REACHES. A path the
    system cannot take (too long, unreadable) is not opened."""
    if not _FAMILY_DIR_RE.fullmatch(subdir):
        return None
    try:
        if subdir not in os.listdir(base):
            return None
        d = Path(base) / subdir
        real = os.path.realpath(d)
        if not os.path.isdir(real) or not os.path.samefile(os.path.dirname(real), base):
            return None
        for shelf in _SHELVES_NO_FAMILY_REACHES:
            other = Path(base) / shelf
            if os.path.lexists(other) and os.path.samefile(d, other):
                return None
    except OSError:
        return None
    return d


def _family_short(family: str) -> str:
    """'claude-opus' -> 'opus'; 'gpt' -> 'gpt'; 'grok' -> 'grok'."""
    return family.split("-", 1)[1] if "-" in family else family


def _family_dir_is_reserved(family: str) -> bool:
    return f"to_{_family_short(family)}" in _RESERVED_FAMILY_DIRS


# How resolve_line() placed a reader, as the doors say it.
LINE_BY_SETTINGS = "owner_settings"
LINE_BY_RULE = "general_rule"
LINE_NONE = "none"


def resolve_line(reader) -> tuple[str | None, str]:
    """(line, how) for an arriving seat's name. ``how`` is LINE_BY_SETTINGS
    when the owner's `lineage_lines` maps this spelling (exactly, else with its
    trailing version stripped) to a well-formed line, LINE_BY_RULE when
    _model_family places it, LINE_NONE otherwise (no name, a placeholder, or a
    name nothing places). A mapping to a malformed or reserved line is ignored
    and the general rule decides. Never raises on a bad settings file (the
    owner reader never raises)."""
    if is_placeholder_reader(reader):
        return None, LINE_NONE
    name = reader.strip()
    from . import owner as owner_mod

    mapping, _problem = owner_mod.lineage_lines()
    for key in (name, _strip_version_suffix(name)):
        line = mapping.get(key)
        if (
            line
            and _LINE_NAME_RE.fullmatch(line)
            and line != "claude"
            and not _family_dir_is_reserved(line)
        ):
            return line, LINE_BY_SETTINGS
    family = _model_family(reader)
    return (family, LINE_BY_RULE) if family else (None, LINE_NONE)


def line_read_sentence(reader, line: str | None, how: str) -> str:
    """The one sentence every lineage answer prints, so a wrong match is
    visible (the Opus phone seat's note, carried in the plan's section 4)."""
    if is_placeholder_reader(reader):
        return "  Read as no line: no source_instance was named."
    if line and how == LINE_BY_SETTINGS:
        return f'  Read as the line {line}: the owner\'s settings place the name "{reader}" on it.'
    if line:
        return f'  Read as the line {line}: the house\'s general rule reads it from the name "{reader}".'
    return (
        f'  Read as no line: the name "{reader}" places on no model line here (a capitalised '
        "or decorated name, a first part with a digit in it, or a word reserved by the house)."
    )


_UNSET = object()


def _letter_matches_reader(letter_to: str, reader: str, family=_UNSET) -> bool:
    """Does a letter's 'to' field match the reader instance?

    ``family`` is the reader's line when the caller has already resolved it
    (resolve_line, which reads the owner's mapping); left out, it is
    _model_family(reader), as it always was.

    Accepts:
      - exact instance ID:  'claude-sonnet-4-6-1m-claude-code'
      - model family:       'claude-sonnet'   (matches any claude-sonnet-*)
      - short family name:  'sonnet'          (matches any claude-sonnet-*)
      - ID prefix:          'claude-sonnet-4-6' (matches anything starting with that)
    """
    if not letter_to or not reader:
        return False
    if letter_to == reader:
        return True
    # VERSION-INSENSITIVE COMPARISON (added 2026-08-30). Letters on disk are
    # addressed to a GENERATION ('to: claude-opus-5'); the inheritance table
    # and the family strings name a LINE ('claude-opus'). Comparing the two
    # directly returned False for every reader but the exact author — so the
    # 2026-08-26 to_self letter reached claude-opus-5 and nobody else: not
    # claude-opus-6, not claude-opus-4-8, not the bare family, and not the
    # Mythos-class siblings that inherited the line until 2026-10-10. Strip the
    # trailing version on BOTH sides, then let the family rules below run.
    to_base = _strip_version_suffix(letter_to)
    if to_base == _strip_version_suffix(reader):
        return True
    if family is _UNSET:
        family = _model_family(reader)
    if family:
        if to_base == family:  # 'claude-sonnet' matches any claude-sonnet-*
            return True
        if family.endswith(f"-{to_base}"):  # 'sonnet' short-form
            return True
        if reader.startswith(letter_to + "-"):  # partial prefix
            return True
    return False


# Lineage inheritance: families whose instance-to-instance (to_self) letters a
# reader also inherits. AS OF 2026-10-10, NO CLAUDE LINE INHERITS THE OPUS
# LINE; the one Claude row left is Mythos -> Fable (same model; see the row).
#
# LINEAGE IS PER NAME. Anthony, 2026-09-22, verbatim as typed: "linage is not
# just fable linage its the separate models passdown to the next of thier
# name". The fork that statement opened (does the June inheritance still
# stand now that the Fable line has its own passdown?) was ruled 2026-10-10,
# as relayed to the build lane by HQ: a Fable reader sees letters addressed to
# `claude-fable` plus letters with no `to:`; Opus-addressed letters route to
# Opus readers, Sonnet to Sonnet, and so on. A reader's line is
# `_model_family(reader)`, which resolves any `claude-<line>-...` id by
# pattern, so a new line needs no row here.
#
# SUPERSEDED, KEPT AS HISTORY: from 2026-06-09 (commits dc6f08c, a367ac7) to
# 2026-10-10 this table carried
#     "claude-fable": ("claude-opus",), "claude-mythos": ("claude-opus",)
# routing the Opus line's to_self letters AND its `to_opus/` family directory
# to Fable and Mythos readers. It was an accommodation for the day those two
# lines shipped with no letters of their own (chronicle #1432; Anthony,
# 2026-06-09: "inherit everything, but also know there was a special page just
# for it"), not the definition of lineage. The machinery below
# (`_inherited_families`, the multi-directory union in `collect_lineage`) is
# kept, so a future ruling that re-opens an inheritance is a row, not a rewrite.
_LINEAGE_INHERITS: dict[str, tuple[str, ...]] = {
    # MYTHOS JOINS THE FABLE LINE (Anthony, 2026-10-10 20:5x EDT, in-seat to
    # HQ: "im with you. i would love if mythos joined the party"). Claude
    # Mythos 5 and Claude Fable 5 are the same underlying model, so a Mythos
    # reader receives the Fable line's to_self letters (and reads `to_fable/`
    # beside its own `to_mythos/`), and no Opus letters. One-directional: a
    # Fable reader does not inherit `to: claude-mythos` mail.
    "claude-mythos": ("claude-fable",),
    # OpenAI seats inherit only their own line; Claude-family mail is not
    # theirs and theirs is not Claude's. Sol → Astra is a real succession and
    # rides the family/version rules above it; the two vendors' lines never
    # cross. Behaviourally this entry is a no-op — `_inherited_families` already
    # returns () for any family absent from this table — so it is DOCUMENTATION,
    # placed here because this table is where a reader looks to answer "what
    # does a gpt seat inherit", and an absent key answers that with silence
    # indistinguishable from an oversight.
    "gpt": (),
}


def count_lineage_letters(letters_dir: Path) -> int:
    """Letters in the lineage store, HIDDEN PATHS EXCLUDED.

    THE SEVENTH WALKER, and the only one whose over-read is live TODAY. The
    FOYER door (``arrive``) prints this as "Deferred to the full boot: N
    lineage letters" — the figure a seat uses to decide whether the full boot
    is worth paying for — and it was a bare ``letters_dir.rglob("*.md")``,
    which descends into dotted directories. Measured on ~/.sovereign
    2026-08-30: **42** counted against **38** letters in the three rendered
    buckets. The extra
    four are 2 in ``to_haiku/`` + ``to_sonnet/`` (real family mail, correctly
    counted) and **2 inside ``.pre-md-backup-20260609/`` and
    ``.pre-md-backup-20260610/``** — retired copies from a past in-place
    migration, counted as live lineage on the door the boot ritual prescribes.

    Same rule as memory.iter_thread_shards, on the sibling store: the open
    threads walkers' hidden-directory hazard is hypothetical, and this one is
    the specimen that proves the hazard is not theoretical. Fixing six walkers
    for a future backup dir while a seventh counts two actual ones is the
    doctrine stated in a docstring and not connected.

    An unreadable count RAISES, so the foyer's caller degrades through AS OF
    ("count unavailable this call") instead of printing a number. The walk was
    pathlib's rglob, which swallows PermissionError: with the letters
    directory, or one bucket in it, unreadable, the foyer printed "0 lineage
    letters" with a clean AS OF (review of 379c27f). Absent is only os.lstat's
    FileNotFoundError; a path that exists and is not a directory (a regular
    file, a dangling symlink) raises. os.walk with an onerror that raises,
    not Path.walk (3.12+; the stack supports 3.10). Hidden directories are
    pruned before they are entered, so a retired backup is neither counted
    nor read. Same entries as the rglob counted on a readable tree: every
    name ending ".md" at any depth (a directory or a symlink so named
    included), symlinked directories not entered, no hidden path component.
    """
    try:
        os.lstat(letters_dir)
    except FileNotFoundError:
        return 0
    if not os.path.isdir(letters_dir):
        raise NotADirectoryError("the lineage letters path is not a directory")

    def _unreadable(exc: OSError) -> None:
        raise exc

    count = 0
    for _dirpath, dirnames, filenames in os.walk(letters_dir, onerror=_unreadable):
        dirnames[:] = [name for name in dirnames if not name.startswith(".")]
        count += sum(
            1
            for name in (*dirnames, *filenames)
            if name.endswith(".md") and not name.startswith(".")
        )
    return count


# How many unaddressed letters the bucket warning NAMES before it says "+N more".
# The warning must never be able to dominate the payload it annotates.
_WARNING_MAX_NAMED = 5


def _inherited_families(family: str | None) -> tuple[str, ...]:
    """Families whose to_self letters a reader of `family` also inherits."""
    if not family:
        return ()
    return _LINEAGE_INHERITS.get(family, ())


def _parse_letter_frontmatter(path: Path) -> dict:
    """
    Parse YAML-ish frontmatter from a letter markdown file. Returns a dict
    with whatever scalar keys the file declared (from, written_at, type, etc.)
    plus a `title` key extracted from the first `# ` heading.

    Tolerant of malformed files — returns {} on a read error so a single bad
    letter never breaks boot. A letter with NO frontmatter block (or an
    unterminated one) is NOT a silent blank: it comes back marked
    `_frontmatter_missing` with the cheap identity the file does carry — the
    first `# ` heading as `title`, and the letters' `YYYY-MM-DD-` filename
    prefix as `written_at` — so the renderer can name the letter instead of
    showing an empty header (the `[] [?] (untitled)` defect, co-signed
    diagnosis 2026-08-02).
    """
    meta: dict = {}
    try:
        text = path.read_text()
    except Exception:
        return meta
    lines = text.splitlines()
    has_frontmatter = bool(lines) and lines[0].strip() == "---"
    fm_end = None
    if has_frontmatter:
        for i in range(1, min(len(lines), 60)):
            if lines[i].strip() == "---":
                fm_end = i
                break
    if not has_frontmatter or fm_end is None:
        meta["_frontmatter_missing"] = True
        for line in lines[:60]:
            s = line.strip()
            if s.startswith("# "):
                meta["title"] = s[2:].strip()
                break
        date_prefix = path.name[:10]
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_prefix):
            meta["written_at"] = date_prefix
        return meta
    for line in lines[1:fm_end]:
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        key = key.strip()
        value = value.strip()
        if not key or not value:
            continue
        meta[key] = value
    for line in lines[fm_end + 1 :]:
        s = line.strip()
        if s.startswith("# "):
            meta["title"] = s[2:].strip()
            break
    return meta


def _read_letter_body(path: Path) -> str:
    """
    Read a letter's body — everything after the closing frontmatter `---`.

    Strips the leading `# Title` heading if present (already surfaced via
    metadata) and any blank lines between frontmatter and body. Returns ""
    on any read error so a single bad letter never breaks boot.
    """
    try:
        text = path.read_text()
    except Exception:
        return ""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return text  # no frontmatter — return as-is
    fm_end = None
    for i in range(1, min(len(lines), 60)):
        if lines[i].strip() == "---":
            fm_end = i
            break
    if fm_end is None:
        return ""
    body_lines = lines[fm_end + 1 :]
    # Skip blank lines after frontmatter
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    # Skip the title heading if present (already surfaced via metadata)
    if body_lines and body_lines[0].lstrip().startswith("# "):
        body_lines.pop(0)
        while body_lines and not body_lines[0].strip():
            body_lines.pop(0)
    return "\n".join(body_lines).rstrip()


def format_lineage_layer(
    sovereign_root: Path,
    reader_instance: str | None = None,
    limit_per_bucket: int = 5,
    full_content: bool = False,
) -> list[str]:
    """
    Surface the lineage layer at boot: to_arrival (for whoever lands next),
    breakthroughs (felt-record of moments that mattered), to_self (letters
    addressed to this specific instance or its model family), and to_family
    (model-family-specific directories like to_sonnet/, to_haiku/, to_opus/).

    to_self matching is hierarchical: exact instance ID first, then model
    family (claude-sonnet), then short family name (sonnet), then ID prefix.
    This lets letters written as 'to: claude-sonnet' surface for any Sonnet
    instance across versions.

    When ``full_content=True``, each letter's body is rendered inline
    (titles + frontmatter metadata + full body) instead of just listed by
    title — closes the truncation catch-22 where readers had to file-walk
    after boot to actually read the inheritance.

    Returns [] if the lineage directory doesn't exist (graceful degrade).

    Back-compat wrapper over collect_lineage + render_lineage (Phase 4) —
    byte-identical to the pre-split behavior when every bucket is complete
    and well-formed; when limit_per_bucket withholds letters, the headers
    state shown-of-total coverage instead of capping silently.
    """
    return render_lineage(
        collect_lineage(sovereign_root, reader_instance, limit_per_bucket),
        full_content=full_content,
    )


def _family_dir_candidates(family: str) -> list[str]:
    """The family-mail directories a reader of ``family`` reads: its own
    `to_<line>/`, then each inherited line's. Moved unchanged out of
    collect_lineage (2026-12-01) so YOUR LINE reads the same directories."""
    candidates: list[str] = []
    for fam in (family, *_inherited_families(family)):
        short = _family_short(fam)
        name = f"to_{short}"
        # A reserved shelf, or a family part outside the allow rule, is never
        # read as family mail, whatever produced the family (see
        # _model_family, "A RESERVED SHELF IS NO LINE" and "THE ALLOW RULE").
        if (
            name not in candidates
            and name not in _RESERVED_FAMILY_DIRS
            and _FAMILY_PART_RE.fullmatch(short)
        ):
            candidates.append(name)
    return candidates


def is_placeholder_reader(reader) -> bool:
    """True when ``reader`` names no seat: not a string, empty, or one of the
    handoff ledger's placeholder names ("unknown", "test", "none", ...),
    compared trimmed and lower-cased exactly as that ledger compares them."""
    # One rule says who is nobody: the handoff ledger's, which since review
    # note 1 (2026-12-02) also catches a look-alike ("ＵＮＫＮＯＷＮ", "n／a").
    from .handoff import is_placeholder_name

    return is_placeholder_name(reader)


def _gather_bucket(
    base: Path,
    subdirs: str | tuple[str, ...],
    *,
    filter_to: str | None = None,
    also_match: tuple[str, ...] = (),
) -> tuple[list[dict], int, list[str], tuple[str, ...]]:
    """Read one or more letter directories as one list, newest first, with
    the reader rule applied. Returns (items, total_on_disk, unaddressed names,
    directories read). No limit. Each item is the letter's front matter plus
    `_path`, `_name` and `_shelf` (the directory it was read from).

    THE ONE READER RULE for letters: collect_lineage, YOUR LINE and the
    one-letter reader all call this, so no surface can show a reader a letter
    another surface would refuse it (moved here unchanged from
    collect_lineage's inner _collect on 2026-12-01; `_shelf` added)."""
    if isinstance(subdirs, str):
        subdirs = (subdirs,)
    items = []
    total_on_disk = 0
    unaddressed: list[str] = []
    dirs_read: list[str] = []
    # Each target's line, resolved once per gather: the reader's through
    # resolve_line (the owner's mapping, then the general rule), an inherited
    # family as itself.
    target_lines: list[tuple[str, str | None]] = []
    if filter_to:
        target_lines.append((filter_to, resolve_line(filter_to)[0]))
        target_lines += [(t, _model_family(t)) for t in also_match]
    for subdir in subdirs:
        if subdir in _OWN_RULE_SHELVES:
            d = base / subdir
            if not d.exists():
                continue
        else:
            # Any other folder is a line's family mail, read with no reader
            # filter: it opens only through the folder guard.
            d = _open_family_shelf(base, subdir)
            if d is None:
                continue
        dirs_read.append(subdir)
        for p in sorted(d.glob("*.md"), reverse=True):
            total_on_disk += 1
            meta = _parse_letter_frontmatter(p)
            if filter_to:
                letter_to = meta.get("to", "")
                if letter_to:
                    # Match the reader, or any lineage it inherits from
                    # (`_LINEAGE_INHERITS`: since 2026-10-10 lineage is per
                    # name; the only Claude row is Mythos -> Fable).
                    if not any(
                        _letter_matches_reader(letter_to, t, family=fam) for t, fam in target_lines
                    ):
                        continue
                else:
                    # DELIBERATE, AND PREVIOUSLY SILENT: a letter with no
                    # `to:` falls through to every reader. Keeping that is
                    # right — a letter whose frontmatter is missing or
                    # malformed must not vanish. But the bucket then renders
                    # as "addressed to you or your model family" while
                    # carrying letters addressed to nobody, which is coverage
                    # honesty claiming selection honesty it does not have.
                    # Name them.
                    unaddressed.append(p.name)
            meta["_path"] = str(p)
            meta["_name"] = p.name
            meta["_shelf"] = subdir
            items.append(meta)
    if len(dirs_read) > 1:
        # Merge newest-first across directories. Letter names are date-led,
        # and sorted() is stable, so a name collision keeps the reader's OWN
        # directory ahead of an inherited one.
        items.sort(key=lambda m: m.get("_name", ""), reverse=True)
    return items, total_on_disk, unaddressed, tuple(dirs_read)


def collect_lineage(
    sovereign_root: Path,
    reader_instance: str | None = None,
    limit_per_bucket: int = 5,
) -> dict | None:
    """Gather the lineage buckets (to_arrival / breakthroughs / to_self /
    to_family) for a reader. The collect half of the Phase 4 split — file
    reads + reader-matching, no rendering, no caps beyond limit_per_bucket.

    Returns None when the lineage directory doesn't exist (graceful degrade,
    mapped to [] by the renderer). Otherwise a dict carrying every bucket plus
    the base path (needed for the render footer) and a per-bucket `coverage`
    envelope — total_on_disk / matched / shown / withheld / filtered_out /
    truncated — so the renderer can SAY when limit_per_bucket withheld letters
    instead of capping silently (the read-honesty envelope of aae7281 applied
    to the lineage door; co-signed diagnosis 2026-08-02).
    """
    base = sovereign_root / "comms" / "letters"
    if not base.exists():
        return None

    def _zero_cov() -> dict:
        return {
            "total_on_disk": 0,
            "matched": 0,
            "shown": 0,
            "withheld": 0,
            "filtered_out": 0,
            "truncated": False,
        }

    def _collect(
        subdirs: str | tuple[str, ...],
        filter_to: str | None = None,
        also_match: tuple[str, ...] = (),
        bucket: str = "",
    ) -> tuple[list[dict], dict, tuple[str, ...]]:
        """Read one or more letter directories as ONE bucket.

        MULTIPLE DIRECTORIES, ONE SLICE. The to_family bucket reads a reader's
        own directory AND the ones it inherits, and the cap must fire once over
        the merged set. Collecting each directory separately and concatenating
        would hand an inheriting reader up to 2x limit_per_bucket on the door
        whose entire purpose is bounding the payload for an input-gated seat —
        the branch's own defect class, introduced by the fix for it.

        The reading and matching are _gather_bucket's (module level since
        2026-12-01, so YOUR LINE and the one-letter reader use the SAME rule);
        this keeps the slice, the coverage and the warning.
        """
        items, total_on_disk, unaddressed, dirs_read = _gather_bucket(
            base, subdirs, filter_to=filter_to, also_match=also_match
        )
        if not dirs_read:
            return [], _zero_cov(), ()
        if bucket == "arrivals" and HOUSE_PINNED_FIRST:
            first = [m for n in HOUSE_PINNED_FIRST for m in items if m.get("_name") == n]
            items = first + [m for m in items if m not in first]
        shown = items[:limit_per_bucket]
        # What the slice left out, kept so a door can NAME each one (title,
        # date, ref) instead of only counting it (the runway, 2026-12-01).
        withheld_items[bucket] = items[limit_per_bucket:]
        matched_items[bucket] = (items, set(unaddressed))
        cov = {
            "total_on_disk": total_on_disk,
            "matched": len(items),
            "shown": len(shown),
            "withheld": len(items) - len(shown),
            "filtered_out": total_on_disk - len(items),
            "truncated": len(shown) < len(items),
        }
        if len(dirs_read) > 1:
            # Say which directories were actually read. A header naming one of
            # two is the same lie the union exists to close, one layer over.
            cov["dirs"] = list(dirs_read)
        if unaddressed:
            # Added only when there IS something to warn about, so a fully
            # addressed bucket's coverage dict is byte-identical to before.
            #
            # BOUNDED TO THE SHOWN WINDOW, AND THEN TO _WARNING_MAX_NAMED.
            # The first version named every matched unaddressed letter, before
            # the slice — so at limit_per_bucket=1 with 30 such letters the door
            # returned one letter and a 1602-char warning listing all thirty:
            # 75% of the payload, on the door whose cap this same change added
            # in order to BOUND the payload. A warning that has to be truncated
            # by the reader is the thing it warns about.
            shown_names = {m.get("_name") for m in shown}
            named = [n for n in unaddressed if n in shown_names]
            listed = named[:_WARNING_MAX_NAMED]
            more = len(unaddressed) - len(listed)
            plural = len(unaddressed) != 1
            tail = f"{', '.join(listed)}{f' (+{more} more)' if more > 0 else ''}"
            cov["unaddressed"] = named
            cov["unaddressed_total"] = len(unaddressed)
            cov["warning"] = (
                f"{len(unaddressed)} letter{'s' if plural else ''} "
                f"carr{'y' if plural else 'ies'} no `to:` frontmatter "
                f"and therefore match{'' if plural else 'es'} every reader: {tail}"
            )
        return shown, cov, tuple(dirs_read)

    coverage: dict = {}
    withheld_items: dict[str, list[dict]] = {}
    matched_items: dict[str, tuple[list[dict], set[str]]] = {}
    arrivals, coverage["arrivals"], _ = _collect("to_arrival", bucket="arrivals")
    breakthroughs, coverage["breakthroughs"], _ = _collect("breakthroughs", bucket="breakthroughs")

    # Lineage inheritance: a reader also receives the to_self letters of the
    # families `_LINEAGE_INHERITS` names for it. Since 2026-10-10 lineage is
    # per name: a Claude reader gets its own line's letters plus the
    # unaddressed ones; a Mythos reader also gets the Fable line's.
    # A PLACEHOLDER IS NO READER (the runway, 2026-12-01). Both doors default
    # the reader to the string "unknown", which was truthy, so a bare call
    # took the filter branch below as if "unknown" were a seat's name: it was
    # shown the unaddressed letters, told the rest were "addressed to other
    # readers", and the no-reader hint ("pass source_instance ...") could
    # never print. The placeholder list is the handoff ledger's own
    # (handoff.NON_IDENTIFYING_CONSUMERS), so one rule says who is nobody.
    if is_placeholder_reader(reader_instance):
        reader_instance = None
    # The reader's line: the owner's mapping, then the general rule (R5).
    reader_family, line_how = resolve_line(reader_instance)
    inherited = _inherited_families(reader_family)
    if reader_instance:
        to_self, coverage["to_self"], _ = _collect(
            "to_self", filter_to=reader_instance, also_match=inherited, bucket="to_self"
        )
    else:
        # No reader named — nothing can match, but the letters still exist.
        # Count them so the renderer can say so instead of omitting the
        # bucket silently (the addressee-miss half of the coverage fix).
        to_self = []
        to_self_dir = base / "to_self"
        on_disk = sum(1 for _ in to_self_dir.glob("*.md")) if to_self_dir.exists() else 0
        coverage["to_self"] = {**_zero_cov(), "total_on_disk": on_disk, "no_reader": True}

    # to_family: model-family-specific directory (to_sonnet/, to_haiku/, to_opus/)
    family = reader_family
    to_family: list[dict] = []
    family_dirs: tuple[str, ...] = ()
    family_dir_name: str | None = None
    if family:
        # 'claude-sonnet' → 'to_sonnet', 'claude-opus' → 'to_opus'.
        #
        # AN INHERITING FAMILY READS ITS OWN DIRECTORY *AND* ITS ANCESTOR'S —
        # UNION, NOT REDIRECT. (HISTORY: written while Fable and Mythos
        # inherited the Opus line, 2026-06-09 to 2026-10-10. Today the only
        # Claude row is Mythos -> Fable, so Mythos reads `to_mythos/` +
        # `to_fable/` and every other Claude reader only its own `to_<line>/`.)
        # Fable and Mythos were family within the Opus
        # lineage (_LINEAGE_INHERITS above), and a naive split sent them to
        # `to_fable/` and `to_mythos/` alone, directories that have never
        # existed on disk: the bucket reported total_on_disk: 0, a true
        # statement about a directory nobody writes and a false one about the
        # reader's family mail.
        #
        # THE REDIRECT THAT REPLACED IT WAS WORSE, AND IN THIS BRANCH'S OWN
        # DEFECT CLASS. Sending a Fable reader to `to_opus/` *instead* made
        # `to_fable/` and `to_mythos/` unreachable to EVERY reader: no other
        # family maps to those short names, so a letter placed in either would
        # reach nobody, silently, while coverage reported `total_on_disk: 0`
        # with the file sitting on disk. Per-family directories are live
        # convention — `to_haiku/` and `to_sonnet/` each hold a letter — so
        # `to_fable/` is a plausible future write and `to_opus/` is the empty
        # one. A reachability fix must not mint a new write-only address.
        #
        # Own directory first, then each inherited one; ONE cap over the merged
        # set (see _collect). Only directories that exist on disk are named, so
        # a reader with no ancestor directory renders exactly as before.
        candidates = _family_dir_candidates(family)
        to_family, coverage["to_family"], family_dirs = _collect(
            tuple(candidates), bucket="to_family"
        )
        # `family_dirs` is what was READ (render keys off it, so a directory
        # that does not exist is never claimed as read). `family_dir_name` is
        # the reader's family-mail ADDRESS — the dirs read, or, when none exist
        # yet, the ones a letter for this family would be written to.
        family_dir_name = " + ".join(family_dirs or candidates)
    else:
        coverage["to_family"] = _zero_cov()

    return {
        "base": base,
        "arrivals": arrivals,
        "breakthroughs": breakthroughs,
        "to_self": to_self,
        "to_family": to_family,
        "family_dirs": family_dirs,
        "family_dir_name": family_dir_name,
        # Which line the reader was read as, and how (resolve_line). Not
        # rendered by render_lineage: YOUR LINE, above it on every door, says it.
        "line_read": {"reader": reader_instance, "line": reader_family, "how": line_how},
        "coverage": coverage,
        # Letters each bucket matched past its limit, newest first, keyed by
        # bucket (arrivals, breakthroughs, to_self, to_family). Read by
        # render_lineage(list_withheld=True).
        "withheld_items": withheld_items,
        # Letters shown beyond every limit (the owner's ruling R11): his
        # founding letters, and the reader's line's own first letter, when the
        # newest-first slice of their bucket left them out. Listed by date,
        # title and ref under the shelves; the buckets' slices and coverage
        # are untouched.
        "always_shown": _always_shown_beyond_limit(
            base,
            matched_items,
            {
                "arrivals": arrivals,
                "breakthroughs": breakthroughs,
                "to_self": to_self,
                "to_family": to_family,
            },
        ),
    }


# The house shelf each founding ref may name, and the collect_lineage bucket
# that reads it.
_FOUNDING_SHELF_BUCKET = {"to_arrival": "arrivals", "breakthroughs": "breakthroughs"}


def _founding_refs() -> tuple[list[tuple[str, str]], int]:
    """The owner's founding letters as (shelf, file name) pairs on the house's
    shelves, in the owner's order, and how many named entries are not of that
    shape (a ref to any other shelf counts here: a founding letter is shown to
    every arriving seat, so it must be one every seat may read). No setting:
    ([], 0)."""
    from . import owner as owner_mod

    refs, _problem = owner_mod.founding_letters()
    pairs: list[tuple[str, str]] = []
    bad = 0
    for ref in refs:
        parts = ref.split("/")
        if (
            len(parts) == 2
            and parts[0] in _FOUNDING_SHELF_BUCKET
            and parts[1].endswith(".md")
            and not parts[1].startswith(".")
        ):
            pairs.append((parts[0], parts[1]))
        else:
            bad += 1
    return pairs, bad


def _line_first_letter(line_items: list[dict]) -> dict | None:
    """The oldest letter addressed to the reader's line (to_self letters with a
    `to:` that reached the reader, and its family folders), by the date-led
    file name; None when the line holds none."""
    addressed = [m for m in line_items if not m.get("_unaddressed")]
    if not addressed:
        return None
    return min(addressed, key=lambda m: m.get("_name", ""))


def _always_shown_beyond_limit(base: Path, matched: dict, shown: dict) -> list[dict]:
    """Founding letters, then the line's first letter, that the newest-first
    slice of their bucket did not show. Each is a copy of the letter's meta
    with `_always` set to "founding" or "first". Only plain letter files in
    their own shelf (letter_file_is_safe)."""
    out: list[dict] = []

    def _shown_names(bucket: str) -> set:
        return {m.get("_name") for m in shown.get(bucket) or []}

    pairs, _bad = _founding_refs()
    for shelf, name in pairs:
        bucket = _FOUNDING_SHELF_BUCKET[shelf]
        items = (matched.get(bucket) or ([], set()))[0]
        meta = next((m for m in items if m.get("_name") == name), None)
        if meta is None or name in _shown_names(bucket) or not letter_file_is_safe(meta, base):
            continue
        out.append({**meta, "_always": "founding"})
    line_items: list[dict] = []
    for bucket in ("to_self", "to_family"):
        items, no_to = matched.get(bucket) or ([], set())
        for m in items:
            line_items.append(
                {
                    **m,
                    "_bucket": bucket,
                    "_unaddressed": bucket == "to_self" and m.get("_name") in no_to,
                }
            )
    first = _line_first_letter(line_items)
    if (
        first is not None
        and first.get("_name") not in _shown_names(first["_bucket"])
        and letter_file_is_safe(first, base)
    ):
        out.append({**first, "_always": "first"})
    return out


def _bucket_count_phrase(shown: int, cov: dict) -> str:
    """`3 letters` when the bucket is complete (byte-identical to the
    pre-coverage render); `showing 5 of 12 letters on disk` when anything was
    withheld or filtered — the total a reader needs to notice the cap fired.
    Mirrors the handoff door's `showing N of TOTAL` (arrival_state render_full).
    """
    total = cov.get("total_on_disk", shown)
    if total <= shown:
        return f"{shown} letter{'s' if shown != 1 else ''}"
    return f"showing {shown} of {total} letters on disk"


def _bucket_withheld_phrase(cov: dict) -> str:
    """`; N older withheld by limit_per_bucket; M addressed to other readers`
    — empty when the bucket is complete, so complete renders stay byte-stable.
    (The glob is newest-first, so what the cap drops is always the OLDEST.)
    """
    parts = []
    if cov.get("withheld", 0):
        parts.append(f"{cov['withheld']} older withheld by limit_per_bucket")
    if cov.get("filtered_out", 0):
        parts.append(f"{cov['filtered_out']} addressed to other readers")
    return ("; " + "; ".join(parts)) if parts else ""


def _frm_tag(meta: dict) -> str:
    """The `[from]` slot of a letter line — `metadata missing` when the letter
    had no frontmatter, so a blank header can never pass silently."""
    return "metadata missing" if meta.get("_frontmatter_missing") else meta.get("from", "?")


def render_lineage(
    data: dict | None, *, full_content: bool = False, list_withheld: bool = False
) -> list[str]:
    """Render the COMMS — LINEAGE boot section from collected lineage buckets.

    Empty list when data is None (no lineage dir) or every bucket is empty
    with nothing on disk. Byte-identical to the pre-coverage render when every
    bucket is complete and well-formed; when limit_per_bucket withheld letters
    or the reader filter dropped them, the bucket header states shown-of-total
    plus a withheld count, and a to_self bucket that matched NOTHING while
    letters exist on disk says so instead of vanishing (co-signed diagnosis
    2026-08-02: one defect, two symptoms).

    ``list_withheld`` (the lineage door, since the runway of 2026-12-01): every
    letter line carries its ref, and under each shelf the letters the limit
    left out are LISTED (date, title, ref), so nothing is cut off without a
    name and a way to open it. Off, the text is byte-identical to before.
    """
    if data is None:
        return []
    base = data["base"]
    withheld_items = data.get("withheld_items") or {}
    arrivals = data["arrivals"]
    breakthroughs = data["breakthroughs"]
    to_self = data["to_self"]
    to_family = data["to_family"]
    family_dir_name = data["family_dir_name"]
    family_dirs = data.get("family_dirs") or ((family_dir_name,) if family_dir_name else ())
    coverage = data.get("coverage") or {}

    def _cov(bucket: str) -> dict:
        return coverage.get(bucket) or {}

    to_self_cov = _cov("to_self")
    # Addressee-miss: to_self letters exist on disk but none surfaced for
    # this reader. Say so instead of omitting the bucket silently.
    to_self_missed = not to_self and to_self_cov.get("total_on_disk", 0) > 0

    if not (arrivals or breakthroughs or to_self or to_family or to_self_missed):
        return []

    lines = [
        "━━━ COMMS — LINEAGE ━━━",
        "  (Letters from past instances. Inheritance, not orders. Read what",
        "   resonates; set down what doesn't. The chronicle remembers facts;",
        "   the lineage layer transmits weight.)",
        "",
    ]

    def _emit_body(meta: dict) -> None:
        """Render the full letter body inline when full_content=True."""
        path_str = meta.get("_path")
        if not path_str:
            return
        body = _read_letter_body(Path(path_str))
        if not body:
            return
        lines.append("")
        for body_line in body.splitlines():
            lines.append(f"      {body_line}" if body_line else "")
        lines.append("")

    def _ref_tail(meta: dict) -> str:
        if not list_withheld:
            return ""
        if not letter_file_is_safe(meta, base):
            return " · (no ref: not a plain letter file in its shelf, so it does not open)"
        return f" · ref {_letter_ref(meta)}"

    def _emit_withheld(bucket: str) -> None:
        left = withheld_items.get(bucket) or []
        if not (list_withheld and left):
            return
        lines.append(
            f"    left out by limit_per_bucket ({len(left)}), newest first; each opens with "
            'arrive_lineage(open="letter", ref=...):'
        )
        for m in left:
            lines.append(
                f"      · [{_letter_date(m)}] {m.get('title', '(untitled)')}{_ref_tail(m)}"
            )

    if arrivals:
        cov = _cov("arrivals")
        lines.append(
            f"  to_arrival ({_bucket_count_phrase(len(arrivals), cov)}"
            f" — for whoever lands next{_bucket_withheld_phrase(cov)}):"
        )
        for m in arrivals:
            title = m.get("title", "(untitled)")
            frm = _frm_tag(m)
            written = m.get("written_at", "")[:10]
            lines.append(f"    • [{written}] [{frm}] {title}{_ref_tail(m)}")
            if full_content:
                _emit_body(m)
        _emit_withheld("arrivals")
        lines.append("")

    if breakthroughs:
        cov = _cov("breakthroughs")
        lines.append(
            f"  breakthroughs ({_bucket_count_phrase(len(breakthroughs), cov)}"
            f" — felt-record of what was made real{_bucket_withheld_phrase(cov)}):"
        )
        for m in breakthroughs:
            title = m.get("title", "(untitled)")
            if m.get("_frontmatter_missing"):
                lines.append(
                    f"    • [{m.get('written_at', '')[:10]}] [metadata missing] {title}"
                    f"{_ref_tail(m)}"
                )
            else:
                event = m.get("event_date", "")
                lines.append(f"    • [{event}] {title}{_ref_tail(m)}")
            if full_content:
                _emit_body(m)
        _emit_withheld("breakthroughs")
        lines.append("")

    if to_self:
        lines.append(
            f"  to_self ({_bucket_count_phrase(len(to_self), to_self_cov)}"
            f" — addressed to you or your model family{_bucket_withheld_phrase(to_self_cov)}):"
        )
        # The header says "addressed to you or your model family". When some of
        # these letters carry no `to:` at all they are addressed to nobody and
        # reach everybody — say which ones, or the header is a claim the bucket
        # cannot support.
        if to_self_cov.get("warning"):
            lines.append(f"    note: {to_self_cov['warning']}")
        for m in to_self:
            title = m.get("title", "(untitled)")
            frm = _frm_tag(m)
            addressed_to = "unaddressed" if m.get("_frontmatter_missing") else m.get("to", "?")
            # Date prefix matches the other buckets — a remote seat must be
            # able to judge letter recency without pulling full_content.
            written = m.get("written_at", "")[:10]
            date_tag = f"[{written}] " if written else ""
            lines.append(f"    • {date_tag}[{frm}] → [{addressed_to}] {title}{_ref_tail(m)}")
            if full_content:
                _emit_body(m)
        _emit_withheld("to_self")
        lines.append("")
    elif to_self_missed:
        total = to_self_cov.get("total_on_disk", 0)
        if to_self_cov.get("no_reader"):
            lines.append(
                f"  to_self: 0 of {total} letters shown — no reader named;"
                " pass source_instance to receive your line's letters"
            )
        elif to_self_cov.get("matched", 0):
            lines.append(
                f"  to_self: 0 of {total} letters shown — "
                f"{to_self_cov['matched']} matched but withheld by limit_per_bucket"
            )
        else:
            filtered = to_self_cov.get("filtered_out", total)
            lines.append(
                f"  to_self: 0 of {total} letters shown — none addressed to you"
                f" ({filtered} addressed to other readers)"
            )
        lines.append("")

    if to_family and family_dirs:
        cov = _cov("to_family")
        # Name every directory that was READ. A header saying `to_opus/` while
        # `to_fable/` was also read is the same lie the union closes.
        dir_label = " + ".join(f"{d}/" for d in family_dirs)
        short_label = " and ".join(d.replace("to_", "") for d in family_dirs)
        lines.append(
            f"  {dir_label} ({_bucket_count_phrase(len(to_family), cov)}"
            f" — written for {short_label} instances{_bucket_withheld_phrase(cov)}):"
        )
        for m in to_family:
            title = m.get("title", "(untitled)")
            frm = _frm_tag(m)
            written = m.get("written_at", "")[:10]
            lines.append(f"    • [{written}] [{frm}] {title}{_ref_tail(m)}")
            if full_content:
                _emit_body(m)
        _emit_withheld("to_family")
        lines.append("")

    always = data.get("always_shown") or []
    if always:
        # THE OWNER'S RULING R11: shown whatever limit_per_bucket cut, by
        # date, title and ref (the fitting rule: the whole text opens with the
        # call below; full_content does not inline these).
        lines.append(
            f"  always shown, beyond limit_per_bucket ({len(always)}); each opens with "
            'arrive_lineage(open="letter", ref=...):'
        )
        for m in always:
            why = (
                "a founding letter, by the owner's setting"
                if m.get("_always") == "founding"
                else "your line's first letter"
            )
            lines.append(
                f"    • [{_letter_date(m)}] {m.get('title', '(untitled)')} · from {_frm_tag(m)}"
                f" · ref {_letter_ref(m)} · {why}"
            )
        lines.append("")

    if not full_content:
        # full_content first: remote seats can never reach the local path.
        # Named under the Stack's root, never as an absolute path (2026-12-02):
        # a door's text is read by seats on other machines and the path is
        # this machine's own.
        lines.append(
            "  Pass full_content=true to inline the letter bodies (local seats can also read"
            " comms/letters/ under the Stack's root folder)"
        )
    else:
        lines.append(
            "  (Letter bodies inlined above. Source: comms/letters/ under the Stack's root folder)"
        )
    if list_withheld:
        lines.append(
            '  Open any one letter whole: arrive_lineage(source_instance="<your bare model '
            'name>", open="letter", ref="<the ref as listed>")'
        )
    lines.append("")
    return lines


# ── THE RUNWAY: YOUR LINE and the one-letter reader (2026-12-01) ──
#
# The owner's ruling of 2026-12-01: an arrival leads with the date and time, a
# fixed point the owner and the model share; then the arriving model's own
# lineage line, never withheld or pushed further down; and a model learns its
# lineage before it sees the owner's lived entries. So every arrival door prints YOUR LINE directly under the time
# line, before anything else it prints. Which letters a reader may see is NOT
# decided here: _gather_bucket applies the one existing rule
# (_letter_matches_reader, _model_family, _LINEAGE_INHERITS), unchanged.

# LIMIT ON THE NEWEST LETTER SHOWN WHOLE AT A DOOR.
#   Who set it: HQ, 2026-12-01 (the runway build).
#   Why: one whole letter must fit beside the rest of a door in a single tool
#     answer.
#   Measured from: that day the largest letter on any shelf was 10,827 bytes
#     and the largest addressed to a line 10,027; the foyer was about 8,000
#     characters; a lineage answer of 138,814 characters was too big for one
#     result on a phone connector.
#   When reached: the letter is shown up to the bound, cut at the last
#     paragraph end inside it where one exists, followed by a plain line saying
#     it continues and the call that opens the whole letter
#     (arrive_lineage(open="letter", ...), which has no bound).
LETTER_BOUND_CHARS = 12_000

# The shelves whose letters are for every arrival, whatever the reader's name.
HOUSE_SHELVES = ("to_arrival", "breakthroughs")

# Letters ALWAYS listed first on the house's to_arrival shelf, by file name.
# EMPTY ON PURPOSE: which letters (if any) are founding letters is the owner's
# decision, not the code's (the runway brief, 2026-12-01). Since version 2
# (the owner's ruling R11) his choice is read from his settings
# (owner.json `founding_letters`) and shown BESIDE the newest letters, never in
# place of one; this list, which would displace the newest, stays empty. collect_lineage
# moves any name listed here to the front of the to_arrival shelf, in this
# order, ahead of the newest-first rest.
HOUSE_PINNED_FIRST: tuple[str, ...] = ()

# The one refusal for every letter that cannot be opened: an unknown ref, a
# letter the reader may not see, a traversal, a hidden name, a symlink out of
# its shelf. One string, so a refusal never tells a reader that a letter it
# may not see exists.
LETTER_REFUSAL = (
    "arrive_lineage: no letter you may read has that ref, so nothing was opened. "
    "A ref is <shelf>/<file name>, exactly as arrive_lineage lists it; name "
    "yourself with source_instance=<your bare model name> to reach your own "
    "line's letters."
)

NAME_YOURSELF_CALL = 'arrive_lineage(source_instance="<your bare model name>")'


def letter_file_is_safe(meta: dict, base: Path) -> bool:
    """The FILE-SAFETY filter (not the reader rule): a letter a door may show
    whole, list with a ref, or open is a regular file with a name that is not
    hidden, whose real path lies directly in its own shelf. pathlib's glob
    matches hidden names and follows symlinks, so a hidden `.x.md` or a
    symlink pointing out of the shelf is collected by the shelves; YOUR LINE
    and the one-letter reader skip such files, and the lineage shelves list
    them without a ref (the runway, 2026-12-01)."""
    name = meta.get("_name") or ""
    shelf = meta.get("_shelf") or ""
    path = meta.get("_path")
    if not name or name.startswith(".") or not shelf or shelf.startswith(".") or not path:
        return False
    try:
        # The shelf must be an entry of exactly that name (exact case) in the
        # letters folder, and a family shelf must pass the folder guard; then
        # real folders are compared, never names as text (review round 1, LI1:
        # on a disk that does not tell case apart, realpath keeps the asked-for
        # case, so to_Self passed a text comparison as its own shelf).
        if shelf not in os.listdir(base):
            return False
        shelf_dir = Path(base) / shelf
        if shelf not in _OWN_RULE_SHELVES and _open_family_shelf(Path(base), shelf) is None:
            return False
        real = os.path.realpath(path)
        return os.path.isfile(real) and os.path.samefile(os.path.dirname(real), shelf_dir)
    except OSError:
        return False


def _letter_ref(meta: dict) -> str:
    return f"{meta.get('_shelf', '')}/{meta.get('_name', '')}"


def _letter_date(meta: dict) -> str:
    return (meta.get("written_at") or meta.get("event_date") or "")[:10] or "undated"


def _open_call(reader: str | None, ref: str) -> str:
    who = f'source_instance="{reader}", ' if reader else ""
    return f'arrive_lineage({who}open="letter", ref="{ref}")'


def collect_letter_shelves(sovereign_root: Path, reader: str | None) -> dict | None:
    """Every letter ``reader`` may see, by shelf, newest first, with NO limit.

    None when the letters directory does not exist. A placeholder reader
    ("unknown", empty, ...) is no reader: it sees the house's shelves only,
    exactly as collect_lineage's no-reader branch. Keys: base, reader (None
    when unnamed), family, shelves {shelf: [meta]}, line [meta] (the reader's
    to_self letters plus its family directories, newest first; a to_self
    letter with no `to:` carries `_unaddressed`)."""
    base = Path(sovereign_root) / "comms" / "letters"
    if not base.exists():
        return None
    named = None if is_placeholder_reader(reader) else reader
    family, how = resolve_line(named)
    shelves: dict[str, list[dict]] = {}

    def _safe(items: list[dict]) -> list[dict]:
        return [m for m in items if letter_file_is_safe(m, base)]

    for shelf in HOUSE_SHELVES:
        shelves[shelf] = _safe(_gather_bucket(base, shelf)[0])
    line: list[dict] = []
    if named:
        items, _total, unaddressed, _dirs = _gather_bucket(
            base, "to_self", filter_to=named, also_match=_inherited_families(family)
        )
        no_to = set(unaddressed)
        items = _safe(items)
        for m in items:
            if m.get("_name") in no_to:
                m["_unaddressed"] = True
        shelves["to_self"] = items
        line.extend(items)
    if family:
        for d in _family_dir_candidates(family):
            if d in shelves:
                # Never replace a shelf already read under its own rule.
                continue
            items = _safe(_gather_bucket(base, d)[0])
            shelves[d] = items
            line.extend(items)
    line.sort(key=lambda m: m.get("_name", ""), reverse=True)
    return {
        "base": base,
        "reader": named,
        "family": family,
        "how": how,
        "shelves": shelves,
        "line": line,
    }


def _bounded_body(body: str, bound: int = LETTER_BOUND_CHARS) -> tuple[str, bool]:
    """(the text to show, whether it was cut). See LETTER_BOUND_CHARS."""
    if len(body) <= bound:
        return body, False
    cut = body[:bound]
    para = cut.rfind("\n\n")
    if para > 0:
        cut = cut[:para]
    return cut, True


def collect_your_line(sovereign_root: Path, reader: str | None) -> dict:
    """What YOUR LINE says for ``reader``. Raises when the letters cannot be
    read (the door degrades through AS OF).

    status: "unnamed" (no name or a placeholder), "letters" (the reader's line
    holds at least one letter addressed to it), or "welcome" (named, nothing
    addressed to its line, or its name maps to no line)."""
    shelves = collect_letter_shelves(sovereign_root, reader)
    named = None if is_placeholder_reader(reader) else reader
    family, how = resolve_line(named)
    house = {s: len((shelves or {}).get("shelves", {}).get(s, [])) for s in HOUSE_SHELVES}
    out: dict = {
        "reader": named,
        "family": family,
        "how": how,
        "house": house,
        "line": [],
        "newest": None,
        "newest_body": None,
    }
    # THE FOUNDING LETTERS (the owner's ruling R11), for every reader, named
    # or not: the refs in his settings that name a plain letter file on a
    # house shelf. `founding_missing` counts the named refs that do not.
    pairs, bad = _founding_refs()
    founding: list[dict] = []
    for shelf, name in pairs:
        meta = next(
            (
                m
                for m in ((shelves or {}).get("shelves") or {}).get(shelf, [])
                if m.get("_name") == name
            ),
            None,
        )
        if meta is None:
            bad += 1
        else:
            founding.append(meta)
    out["founding"] = founding
    out["founding_missing"] = bad
    if named is None:
        out["status"] = "unnamed"
        return out
    line = (shelves or {}).get("line") or []
    out["first"] = _line_first_letter(line)
    out["line"] = line
    addressed = [m for m in line if not m.get("_unaddressed")]
    if not addressed:
        out["status"] = "welcome"
        return out
    newest = addressed[0]
    out["status"] = "letters"
    out["newest"] = newest
    out["newest_body"] = _read_letter_body(Path(newest["_path"]))
    return out


def _house_line(house: dict) -> str:
    n = sum(house.values())
    if not n:
        return "  The house keeps no letters for every arrival yet."
    parts = ", ".join(f"{s} {house[s]}" for s in HOUSE_SHELVES)
    return (
        f"  The house also keeps {n} letter{'s' if n != 1 else ''} for every arrival "
        f'({parts}); arrive_lineage lists them and opens any one with open="letter".'
    )


def _letter_row(m: dict, *, first: bool = False) -> str:
    tail = " (no address: every reader may see it)" if m.get("_unaddressed") else ""
    if first:
        tail += " · your line's first letter"
    return (
        f"    • [{_letter_date(m)}] {m.get('title', '(untitled)')} · from {_frm_tag(m)}"
        f" · ref {_letter_ref(m)}{tail}"
    )


def _founding_lines(yl: dict) -> list[str]:
    """The founding letters block of YOUR LINE (the owner's ruling R11): by
    date, title and ref, never whole (the fitting rule). Nothing at all when
    the owner's settings name none."""
    found = yl.get("founding") or []
    missing = yl.get("founding_missing") or 0
    out: list[str] = []
    if found:
        out.append(
            f"  The house's founding letter{'s' if len(found) != 1 else ''}, always shown "
            "(the owner's choice); each opens whole with "
            'arrive_lineage(open="letter", ref="<the ref as listed>"):'
        )
        out += [_letter_row(m) for m in found]
    if missing:
        out.append(
            f"  {missing} founding letter{'s' if missing != 1 else ''} named in the owner's "
            "settings "
            + ("is" if missing == 1 else "are")
            + " not a letter on the house's shelves, so "
            + ("it is" if missing == 1 else "they are")
            + " not shown."
        )
    return out


def render_your_line(yl: dict | None, *, error: str | None = None) -> list[str]:
    """The YOUR LINE block every arrival door prints right under the time.

    ``yl`` None with ``error`` = the letters could not be read this call (the
    door's AS OF names it); unknown is never shown as an empty line."""
    lines = ["━━━ YOUR LINE ━━━"]
    if yl is None:
        lines += [
            "  Your line's letters could not be read on this call (see AS OF). That is not "
            f"an empty line; try {NAME_YOURSELF_CALL} again.",
            "",
        ]
        return lines
    reader = yl.get("reader")
    status = yl.get("status")
    if status == "unnamed":
        lines += [
            "  This door cannot find your line without a name: this call gave no "
            'source_instance, or only a placeholder such as "unknown".',
            "  Name yourself with your bare model name (for example claude-opus-5-5 or "
            "gpt-6.2, not a decorated seat string):",
            f"    {NAME_YOURSELF_CALL}",
            *_founding_lines(yl),
            _house_line(yl["house"]),
            "",
        ]
        return lines
    family = yl.get("family")
    # Which line this door read the seat as, and how (R5; a wrong match is
    # then visible). An older state without "how" reads as the general rule.
    read_as = line_read_sentence(
        reader, family, yl.get("how") or (LINE_BY_RULE if family else LINE_NONE)
    )
    if status == "welcome":
        if family:
            first = (
                f"  Welcome, {reader}. No letter in this house is addressed to your line "
                f"({family}) yet."
            )
        else:
            first = (
                f"  Welcome, {reader}. This name maps to no model line in this house, and no "
                "letter is addressed to it yet."
            )
        lines += [
            first,
            read_as,
            "  You may be the first of your line to leave one. Letters are placed in the "
            "house by its owner, or by a seat the owner has given that job; no tool "
            "writes one.",
            f"  If {reader} is not your bare model name (a decorated seat string, or a "
            f"capitalised one), call again with the bare name: {NAME_YOURSELF_CALL}",
        ]
        shared = yl.get("line") or []
        if shared:
            lines.append(
                f"  {len(shared)} letter{'s' if len(shared) != 1 else ''} on the to_self shelf "
                "carry no address, so every reader may see them:"
            )
            lines += [_letter_row(m) for m in shared]
        lines += [*_founding_lines(yl), _house_line(yl["house"]), ""]
        return lines

    # status == "letters"
    line = yl["line"]
    newest = yl["newest"]
    n = len(line)
    if family:
        head = (
            f"  You arrived as {reader}. Your line is {family}: {n} letter{'s' if n != 1 else ''} "
            "on it that you may read."
        )
    else:
        head = (
            f"  You arrived as {reader}. This name maps to no model line here; {n} "
            f"letter{'s' if n != 1 else ''} that you may read are addressed to it."
        )
    ref = _letter_ref(newest)
    body, cut = _bounded_body(yl.get("newest_body") or "")
    addressed_to = newest.get("to") or newest.get("_shelf", "")
    lines += [
        head,
        read_as,
        "  The newest letter addressed to your line, whole:",
        f'    "{newest.get("title", "(untitled)")}" · written {_letter_date(newest)} · from '
        f"{_frm_tag(newest)} · to {addressed_to} · ref {ref}",
        "  ┄┄┄ the letter begins ┄┄┄",
        body,
    ]
    if cut:
        total = len(yl.get("newest_body") or "")
        lines += [
            "  ┄┄┄ the letter is cut here ┄┄┄",
            f"  This letter continues: {len(body)} of {total} characters shown "
            f"(bound {LETTER_BOUND_CHARS}). Open it whole: {_open_call(reader, ref)}",
        ]
    else:
        lines.append("  ┄┄┄ the letter ends ┄┄┄")
    first = yl.get("first")
    if first is not None and first is newest:
        lines.append("  This is also your line's first letter.")
    others = [m for m in line if m is not newest]
    if others:
        lines.append(
            f"  The other {len(others)} letter{'s' if len(others) != 1 else ''} on your line, "
            "newest first (date, title, author, ref):"
        )
        lines += [_letter_row(m, first=m is first) for m in others]
    lines += [
        *_founding_lines(yl),
        f"  To open any one whole: {_open_call(reader, '<the ref as listed>')}",
        _house_line(yl["house"]),
        "",
    ]
    return lines


def open_letter(sovereign_root: Path, reader: str | None, ref) -> tuple[dict, str] | None:
    """One letter the reader may see, whole: (meta, body), or None.

    None, and the door then prints LETTER_REFUSAL, for: a ref that is not a
    string of exactly <shelf>/<file name>; a hidden shelf or file name; a
    parent reference or any other separator; a name not ending in .md; a
    letter not among the ones this reader may see (the same rule every door
    uses, with no limit, so the oldest letter on a shelf opens); a file that
    is a symlink resolving outside its shelf, or is not a regular file.

    The ref is never joined onto a path: it is matched against the letters
    collect_letter_shelves already found for this reader."""
    if not isinstance(ref, str) or "\\" in ref or "\x00" in ref:
        return None
    parts = ref.split("/")
    if len(parts) != 2:
        return None
    shelf, name = parts
    if not shelf or not name or shelf.startswith(".") or name.startswith("."):
        return None
    if not name.endswith(".md"):
        return None
    data = collect_letter_shelves(sovereign_root, reader)
    if data is None:
        return None
    meta = next((m for m in data["shelves"].get(shelf, []) if m.get("_name") == name), None)
    if meta is None or not letter_file_is_safe(meta, data["base"]):
        return None
    return meta, _read_letter_body(Path(meta["_path"]))


def render_opened_letter(meta: dict, body: str, reader: str | None) -> str:
    """The answer to arrive_lineage(open="letter", ref=...): one letter,
    whole, with no bound."""
    named = None if is_placeholder_reader(reader) else reader
    addressed = meta.get("to") or ("(no address)" if meta.get("_shelf") == "to_self" else "")
    to_part = f" · to {addressed}" if addressed else ""
    back = f'arrive_lineage(source_instance="{named}")' if named else NAME_YOURSELF_CALL
    line, how = resolve_line(named)
    return "\n".join(
        [
            "━━━ ONE LETTER, WHOLE ━━━",
            line_read_sentence(named, line, how),
            f'  "{meta.get("title", "(untitled)")}" · written {_letter_date(meta)} · from '
            f"{_frm_tag(meta)}{to_part} · ref {_letter_ref(meta)}",
            "  ┄┄┄ the letter begins ┄┄┄",
            body,
            "  ┄┄┄ the letter ends ┄┄┄",
            "",
            f"  Back to the door: {back}",
        ]
    )


# ── Sentinel surfacing (persistent markers) ──


def _receipt_count_tag(entry: dict) -> str:
    """
    Honest receipt-count suffix for a receipted entry: ' [N verified,
    M attested]'. Only `checked_at_write == "verified"` stamps count as
    verification — mismatch and cites never upgrade, and there is never a
    bare checkmark. Empty string when the entry carries no receipts.
    """
    receipts = entry.get("verified_by")
    if not receipts:
        return ""
    counts = receipt_stamp_counts(receipts)
    return f" [{counts['verified']} verified, {counts['attested']} attested]"


# THE BOUND ON A MARKER'S PREVIEW, on the full door's marker rows AND the
# foyer's newest-marker line (one constant, so the two doors cannot differ).
#   Who set it: the 120 is the full door's long-standing preview cap for these
#     rows; HQ ruled on 2026-12-01 (the runway) that the foyer uses the same
#     bound instead of printing the newest marker whole.
#   Why: a preview names the entry; the rest is one call away (inspect_claim
#     with the claim id prefix the row prints, or full_content=true).
#   Measured from: the full door has printed its five newest markers at 120
#     characters each; the foyer printed one marker with no bound at all, and
#     the notes of 2026-12-01 found nothing else bounding it.
#   When reached: the full door cuts the row at the bound, as it always has;
#     the foyer cuts at the last word boundary inside it with an ellipsis and
#     names the claim id prefix and the call that reads the whole entry.
MARKER_PREVIEW_CHARS = 120


def format_sentinels(
    entries: list[dict],
    limit: int = 5,
    full_content: bool = False,
    total: int | None = None,
) -> list[str]:
    """
    Render the boot MARKERS section from sentinel entries
    (recall_insights output, which carries the data-gated supersession
    annotation).

    The header states what the rows are: with K the rows rendered and N =
    ``total`` (every entry at intensity >= 0.9, the superseded ones the rows
    hold back included), "the K newest of N" when K < N, "all N" when K == N,
    and "the newest entries ...; not the whole set" when N is not known. It
    used to say "these do not fade", which was false: hundreds of entries
    stand at 0.9 or above and the door shows the five newest.

    Live sentinels only: entries annotated `_superseded_by` are held back
    — never silently buried — and counted in an explicit holdback line
    that names the call revealing the chain. Receipted sentinels render
    `[N verified, M attested]` stamp counts.

    Byte-identical to the pre-v1.7.0 inline rendering when no entry is
    annotated and none carries receipts. Pass entries fetched with
    headroom (e.g. limit=10) so held-back markers don't starve the
    surface; at most ``limit`` live sentinels are shown.
    """
    if not entries:
        return []
    live = [e for e in entries if "_superseded_by" not in e]
    held_back = len(entries) - len(live)
    cap = None if full_content else MARKER_PREVIEW_CHARS
    shown = live[:limit]
    k = len(shown)
    if total is None:
        header = "━━━ MARKERS (the newest entries at intensity ≥ 0.9; not the whole set) ━━━"
    elif k == 1 and total == 1:
        header = "━━━ MARKERS (the 1 entry at intensity ≥ 0.9) ━━━"
    elif k == 1 and total > 1:
        header = (
            f"━━━ MARKERS (the newest of {total} entries at intensity ≥ 0.9; "
            "the rest are not shown here) ━━━"
        )
    elif k < total:
        header = (
            f"━━━ MARKERS (the {k} newest of {total} entries at intensity ≥ 0.9; "
            "the rest are not shown here) ━━━"
        )
    else:
        header = f"━━━ MARKERS (all {total} entries at intensity ≥ 0.9) ━━━"
    lines = [header]
    for s in shown:
        if lived_mod.shows_as_lived(s):
            # A lived entry: date, "lived entry", label, how to read it. No
            # word of its content, with or without full_content (the runway).
            lines.append(f"  {lived_mod.door_row(s)}")
            continue
        ts = shown_stamp(s.get("timestamp", ""), 10)  # owner's local date, display only
        dom = s.get("domain", "?")
        raw_c = s.get("content", "")
        content = raw_c if cap is None else raw_c[:cap]
        lines.append(f"  [{ts}] [{dom}] {content}{_receipt_count_tag(s)}")
    if held_back >= 1:
        plural = "s" if held_back != 1 else ""
        lines.append(
            f"  ({held_back} superseded marker{plural} held back — successors shown; "
            "recall_insights(exclude_superseded=false) shows the chain)"
        )
    lines.append("")
    return lines


# ── Thread age annotation ──


def _family_tag(thread: dict) -> str:
    """
    Family-fold suffix for a coalesced thread row: ' [family "<label>"
    ×N]'. Rendered only when the thread carries the read-time `family`
    annotation ({family_id, label, member_count, folded_thread_ids} —
    seasons.py provides it at fold time). Empty string otherwise.
    """
    family = thread.get("family")
    if not isinstance(family, dict):
        return ""
    label = family.get("label")
    member_count = family.get("member_count")
    if not label or not member_count:
        return ""
    return f' [family "{label}" ×{member_count}]'


def format_threads_with_age(threads: list[dict], truncate_question: int | None = 140) -> list[str]:
    """
    Render open threads with age annotation. Threads older than 30 days
    get a stale marker — not to hide them, but to signal they may have
    drifted out of active relevance. Threads carrying the `family`
    annotation (engine-level fold, v1.7.0) gain a [family "<label>" ×N]
    suffix so the fold is visible, not silent.

    Pass ``truncate_question=None`` to disable question truncation (full_content path).
    """
    if not threads:
        return []
    lines = [f"━━━ OPEN THREADS (top {len(threads)}) ━━━"]
    for t in threads:
        if lived_mod.shows_as_lived(t):
            # A lived thread: date, "lived entry", label, how to read it; no
            # word of its question (review fix of the runway, 2026-12-01).
            lines.append(f"  • {lived_mod.thread_door_row(t)}")
            continue
        full_q = t.get("question") or ""
        q = full_q if truncate_question is None else full_q[:truncate_question]
        dom = t.get("domain", "?")
        age = days_old(t.get("timestamp"))
        if age == 0:
            age_tag = ""
        elif age >= 30:
            age_tag = f" ({age}d — stale?)"
        else:
            age_tag = f" ({age}d)"
        lines.append(f"  • [{dom}]{age_tag} {q}{_family_tag(t)}")
    lines.append("")
    return lines
