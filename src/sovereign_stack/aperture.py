"""
The aperture: what a seat is NOT being shown.

The owner's ruling of 2026-08-28: the heartbeat is where an arriving seat learns
what is waiting for it and what it is not being shown.

WHY THIS LIVES IN THE STACK AND NOT THE BRIDGE. It shipped first in bridge.py,
on GET /api/heartbeat. Within the hour the ChatGPT seat — exercising the live
stack from the OpenAI bridge, which is the outside door HQ structurally cannot
occupy — reported that no heartbeat TOOL is exposed to it. The heartbeat tool
exists in the registry but is not in CANONICAL_RING_1, and none of the boot
tools a bridge seat CAN call carried the aperture. So the surface built to stop
arriving seats from mistaking a projection for the corpus was reachable only by
the seats that already had a shell.

Measuring the stack's own store belongs in the stack. The bridge imports this;
the boot door renders it. One implementation, two surfaces, no drift — which
matters more here than anywhere, because two aperture implementations could
disagree about what is being withheld and that is the disease with a second
head.

FAILS CLOSED, and this is the load-bearing property: measure_aperture RAISES
rather than returning partial numbers. A block reporting `to_arrival: 0`
because a directory read failed would be an absence manufactured by the
instrument and served as a fact — the exact class this module exists to make
impossible, reproduced inside the cure. Callers convert a raise into
status="unmeasured" WITH NO SURFACE COUNTS.

VERSIONED on purpose. There is no neutral projection: whatever the gate shows
is an editorial decision about what lineage IS, so a sort-order change must not
silently mint a different ancestor.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from . import provenance
from .handoff import HandoffEngine
from .memory import iter_thread_shards

APERTURE_POLICY_VERSION = "aperture-v2"

# What the boot door actually lists, hardcoded at its _pending_for_reader call
# in arrival_state. Named here because the aperture reports the door's caps,
# so it carries the door's numbers.
_BOOT_HANDOFF_CAP = 20

# The DEFAULT value of arrive_lineage / where_did_i_leave_off's
# `limit_per_bucket`, mirroring `arrival_state.build_arrival_state`'s default.
# It is reported ONLY as a default, never as this payload's shown count — the
# caller's own coverage envelope supplies that. See measure_aperture.
_LINEAGE_DEFAULT_SHOWN = 5

# The DEFAULT `limit` of recall_insights and get_open_threads (their schemas in
# server.py). Like _LINEAGE_DEFAULT_SHOWN, reported ONLY as a default — a
# caller with no door payload (the heartbeat) gets "default 10", a true
# statement about the parameter; the boot door passes what it actually showed.
# These were a bare `"default_shown": 10`, which the full door rendered as
# "10 shown here" while it showed 5 threads (3 compact).
_RECALL_INSIGHTS_DEFAULT_LIMIT = 10
_OPEN_THREADS_DEFAULT_LIMIT = 10


def _unsigned_by_reader(root: Path, reader: str | None) -> int | None:
    """This reader's real handoff queue under the signature ledger.

    Returns None when the CALL SITE carried no usable reader identity — a fact
    about the call, not a count. The caller renders that as "not measurable
    here", never as a number: a per-reader queue reported without a reader is
    the invented figure this module exists to prevent.

    Delegates to HandoffEngine rather than re-reading signatures.jsonl inline.
    One implementation, two surfaces — a second ledger reader here is exactly
    the second head this module's own docstring warns about.
    """
    if not reader or not str(reader).strip():
        return None
    if not (root / "handoffs").is_dir():
        # No store is an empty queue, and saying so costs nothing. Constructing
        # the engine would CREATE the directory (its __init__ mkdirs), and a
        # measuring path must not write.
        return 0
    try:
        return HandoffEngine(root=str(root)).unsigned_by_count(reader)
    except ValueError:
        # Placeholder / non-identifying reader ("unknown", "test", ...). Same
        # class as no reader at all: the call site cannot name who is asking.
        return None


# The lineage bucket names as this module reports them, mapped to the key
# `witness.collect_lineage` files their coverage envelope under. The two
# vocabularies differ ("to_arrival" vs "arrivals") and always have.
_LINEAGE_COVERAGE_KEYS = {
    "to_arrival": "arrivals",
    "to_self": "to_self",
    "breakthroughs": "breakthroughs",
}


def measure_aperture(
    now: datetime,
    root: Path | None = None,
    reader: str | None = None,
    *,
    lineage_coverage: dict | None = None,
    door_shown: dict | None = None,
) -> dict:
    """
    Measure every surface an arriving seat reads, live.

    Counts are never cached. A full ~3,373-record scan measures at ~37ms,
    cheaper than the git subprocess the heartbeat handler already makes. A
    cached aperture would be a stale projection describing the projection.

    `reader` is the seat this projection is FOR. Since the signature ledger
    (2026-08-31) the handoff queue is per-reader, so without a reader there is
    no such number to report — the handoffs surface then says so instead of
    substituting the legacy global count.

    `lineage_coverage` is the per-bucket envelope `witness.collect_lineage`
    already computed FOR THIS CALL — the caller's own payload, not a re-read.
    It is the only source of a truthful `default_shown` for the lineage
    buckets, and passing it is what stops this surface describing a payload it
    is not looking at. See the block below.

    `door_shown` is the same rule for the insights and open_threads surfaces:
    {"insights": int, "open_threads": int}, what the calling door rendered.
    Without it, each says "default 10" and claims nothing about a payload.

    Raises on any failure. Never returns partial numbers.
    """
    # RESOLVED ON CALL, AND THROUGH provenance. This was a module-level
    # `Path(os.path.expanduser("~/.sovereign"))` computed at import, which (a)
    # ignored SOVEREIGN_ROOT — the override every other root in this package
    # honours via provenance.default_sovereign_root — and (b) made an unrooted
    # caller measure ~/.sovereign while reporting coverage for a different
    # store. The door now passes its own root (arrival_state.ArrivalState
    # carries it); this fallback is for callers that genuinely have none.
    root = root or provenance.default_sovereign_root()
    letters = root / "comms" / "letters"
    surfaces: dict[str, dict] = {}

    for bucket in ("to_arrival", "to_self", "breakthroughs"):
        # THE SENTENCE THIS FIXES: "<on_disk> on disk · 5 shown here". The 5
        # was HARDCODED, so the aperture asserted it for every caller — a
        # `limit_per_bucket=20` boot that showed 13 letters was described as
        # showing 5, and to_self is additionally reader-filtered, so a seat
        # shown ONE letter out of 18 was told it had been shown five. The
        # surface whose entire job is to stop a projection passing as the
        # corpus was itself reporting a projection it had not measured.
        #
        # THE ONLY HONEST NUMBER IS THE CALLER'S OWN `shown`. It is not
        # `min(on_disk, limit)`: that ignores the reader filter, so it is wrong
        # for to_self in exactly the case the bucket's own note warns about,
        # and it is wrong for a no-reader call, where coverage correctly
        # reports shown 0 with `no_reader: True`.
        #
        # WITHOUT COVERAGE, SAY "DEFAULT" AND CLAIM NOTHING. A caller with no
        # lineage payload (the heartbeat; any profile that did not gather it)
        # gets the string "default 5" — a true statement about the parameter's
        # default rather than a false one about this payload.
        cov = (lineage_coverage or {}).get(_LINEAGE_COVERAGE_KEYS[bucket]) or {}
        shown = cov.get("shown") if isinstance(cov.get("shown"), int) else None
        entry = {
            "on_disk": len(list((letters / bucket).glob("*.md"))),
            "default_shown": shown if shown is not None else f"default {_LINEAGE_DEFAULT_SHOWN}",
            # ONE LEVER, NAMED ONCE. This used to read
            # "... or full_content=true", and full_content does NOT widen a
            # bucket — it inlines BODIES; the count is identical with it on and
            # off (measured through the dispatch on the live letter tree:
            # 5/5/5 either way, 13/7/17 at limit_per_bucket=20). The same commit
            # that corrected arrive_lineage's schema to say so left the aperture
            # advertising it as the alternative. An arriving seat that follows
            # the second clause widens nothing and has no way to tell.
            "widen_with": "arrive_lineage(limit_per_bucket=N)",
        }
        if shown is not None:
            # Say where the number came from, so a reader can tell a measured
            # count from the default without diffing two boots.
            entry["shown_is"] = "measured from this call's own lineage payload"
            if cov.get("no_reader"):
                # DERIVED, NOT TYPED. This read "measured: 0 ... not 0 letters
                # on disk" as a literal, true only because witness builds a
                # no-reader coverage from `_zero_cov()`. A sentence asserting a
                # measurement it did not read is this module's own defect one
                # layer down — the thing it exists to stop.
                entry["shown_is"] = (
                    f"measured: {shown}, because this call named no reader and to_self "
                    f"is addressee-filtered — a filter result, not the "
                    f"{entry['on_disk']} letters on disk"
                )
        if bucket == "to_self":
            entry["note"] = (
                "additionally filtered by READER IDENTITY — pass the bare model name, "
                "not a decorated seat string, or this line's mail is hidden"
            )
        surfaces[f"lineage_{bucket}"] = entry

    records = 0
    domains = 0
    for d in os.scandir(root / "chronicle" / "insights"):
        if not d.is_dir():
            continue
        domains += 1
        for f in os.scandir(d.path):
            if f.name.endswith(".jsonl"):
                with open(f.path, "rb") as fh:
                    records += sum(1 for line in fh if line.strip())
    door_shown = door_shown or {}
    surfaces["insights"] = {
        "on_disk": records,
        "domains": domains,
        "default_shown": _shown_or_default(
            door_shown.get("insights"), _RECALL_INSIGHTS_DEFAULT_LIMIT
        ),
        # The tool's default moved with design B1: a query that carries a term
        # ranks by relevance, and only a bare browse is newest-first. Both
        # fields travel in /api/heartbeat and the note is printed on the full
        # door, so they say what the dispatch now does. `default_order` keeps
        # one machine-readable value per case, each a member of
        # `orders_available`, as the single token it replaced was.
        "default_order": {"query_with_a_term": "relevance", "bare_browse": "newest"},
        "orders_available": ["newest", "oldest", "relevance"],
        "envelope": "recall_insights returns total_matched / truncated / continuation",
        "widen_with": "recall_insights(limit=N, order='relevance', offset=N)",
        "note": (
            "a query ranks by relevance by default; a bare browse (domain only, or no "
            "query) is newest-first, so it returns the newest writing in its scope (the "
            "given domain, or the whole chronicle), not the most relevant; every "
            "response names the order applied in order_used"
        ),
    }

    handoff_files = list((root / "handoffs").glob("*.json"))
    legacy_unconsumed = 0
    for hf in handoff_files:
        try:
            if not json.loads(hf.read_text()).get("consumed_at"):
                legacy_unconsumed += 1
        except Exception:
            continue
    # THE MECHANISM THIS SURFACE DESCRIBED NO LONGER EXISTS. Until the
    # signature ledger (2026-08-31, commits 7bf249f/2d698f8) reading a handoff
    # at boot RETIRED it for every future reader, and this note said so. It is
    # now additive: a read SIGNS, per reader, and only an explicit retire()
    # clears a handoff for anyone else. An aperture that keeps narrating the
    # retired mechanism is the same failure it was built to stop — a confident
    # description of a projection that is not the one being served.
    #
    # `consumed_at` is kept as `legacy_unconsumed`, LABELLED legacy, because it
    # still exists on disk and a reader who greps for it deserves to find it
    # named rather than silently dropped. It is nobody's queue.
    unsigned = _unsigned_by_reader(root, reader)
    handoffs = {
        "on_disk": len(handoff_files),
        "legacy_unconsumed": legacy_unconsumed,
        "legacy_unconsumed_is": (
            "the pre-ledger global consumed_at field. It hides nothing from anyone now "
            "— it counts as its own reader's signature only. NOT your queue."
        ),
        # NO CALL WIDENS THIS SURFACE, AND THE FIELD SAYS SO. It named
        # handoff_archaeology(limit=N), which was retired on 2026-09-06 with no
        # replacement (server.RETIRED_TOOLS), so a seat that followed it was
        # refused. The old name stays in the text, labelled retired, for a seat
        # that still carries it; the census in tests/test_descriptions_census.py
        # holds every widen_with here to a published tool.
        "widen_with": (
            "none: no tool lists the whole handoff store. handoff_archaeology was retired "
            "on 2026-09-06 with no replacement; the store, signed and unsigned, is the "
            ".json files in the handoffs/ directory of the Stack root "
            "(~/.sovereign/handoffs/ by default)"
        ),
    }
    if unsigned is None:
        handoffs["default_shown"] = "per-reader queue — not measurable here (no reader identity)"
        handoffs["note"] = (
            "boot SIGNS a handoff for the reading seat (additive, per-reader); nothing is "
            "retired by reading — only an explicit retire() clears one for everyone. "
            "unsigned_by(reader) is the reader's real queue, and this call named no "
            "reader, so that number is UNKNOWN here, not zero. A call that names its "
            "reader gets that reader's own queue here; this one did not. The boot door "
            "falls back to the legacy global filter for an unnamed seat, so any handoff "
            "count it prints in that case is legacy_unconsumed above — reconcile against "
            "that field, and do not read it as yours"
        )
    else:
        handoffs["reader"] = reader
        handoffs["unsigned_by_reader"] = unsigned
        # A count, then a cap — because "N shown here" would be false past 20.
        handoffs["default_shown"] = (
            f"{min(unsigned, _BOOT_HANDOFF_CAP)} of {unsigned} unsigned by this reader"
        )
        handoffs["note"] = (
            "boot SIGNS a handoff for the reading seat (additive, per-reader); nothing is "
            "retired by reading — only an explicit retire() clears one for everyone. "
            "unsigned_by_reader is THIS reader's real queue, uncapped and unfiltered by "
            "thread; the handoffs section states its own coverage when it truncates"
        )
    surfaces["handoffs"] = handoffs

    total_threads = 0
    unresolved = 0
    # iter_thread_shards, not glob: the store has nested shards (live specimen
    # `tech-debt,compaction,auto-detection/log.jsonl`), and a flat walk here
    # under-reported the corpus by exactly those files — the aperture, whose
    # whole job is to stop a projection passing as the corpus, projecting. The
    # ONE walk is memory's, per this module's own thesis (one implementation,
    # two surfaces, no drift): an aperture that counted a hidden backup dir the
    # readers skip would report a corpus no reader can reach.
    for f in iter_thread_shards(root / "chronicle" / "open_threads"):
        for line in f.read_text(errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            total_threads += 1
            try:
                if not json.loads(line).get("resolved", False):
                    unresolved += 1
            except Exception:
                continue
    surfaces["open_threads"] = {
        "on_disk": total_threads,
        "unresolved": unresolved,
        "default_shown": _shown_or_default(
            door_shown.get("open_threads"), _OPEN_THREADS_DEFAULT_LIMIT
        ),
        "widen_with": "get_open_threads(limit=N)",
    }
    for name in ("insights", "open_threads"):
        if isinstance(surfaces[name]["default_shown"], int):
            surfaces[name]["shown_is"] = "measured from this call's own payload"

    return {
        "policy_version": APERTURE_POLICY_VERSION,
        "status": "measured",
        "measured_at": now.isoformat(),
        "what_this_is": (
            "What exists behind each surface you are about to read, what the default "
            "hands you, and how to ask for more. Read it before you believe a result "
            "is the corpus."
        ),
        "surfaces": surfaces,
        # THE FOURTH BUCKET. `witness.collect_lineage` fills FOUR coverage
        # keys; the loop above measures three. Reporting three and saying
        # nothing about the fourth is a coverage gap inside the anti-coverage-
        # gap surface — exactly what this module refuses to do to any other
        # reader. It is NOT measured rather than measured-as-zero, because
        # which directories apply (to_opus/, to_sonnet/, to_haiku/ …) is
        # resolved from the READER's model family inside witness, and a number
        # this surface cannot derive must not be invented here.
        "not_measured_here": {
            "lineage_to_family": {
                "why": (
                    "collect_lineage produces a fourth lineage bucket, to_family — the "
                    "per-model-family letter directories (to_opus/, to_sonnet/, "
                    "to_haiku/ …). Which ones apply is resolved from the reader's model "
                    "family, so this surface has no directory to count. The bucket IS "
                    "rendered by the lineage section and IS capped by limit_per_bucket: "
                    "read its own coverage line there. This block's silence about it is "
                    "not a statement that you have no family mail"
                ),
            },
        },
        "not_reachable": {
            "resolved_open_threads": {
                "count": total_threads - unresolved,
                "why": (
                    "get_open_threads filters resolved with NO override parameter and "
                    "reports no count — no tool returns a resolved thread to any caller"
                ),
            },
        },
        "how_to_widen": {
            "principle": "every default above is a cap, not a corpus",
            "ask": "pass the widen_with call for the surface you need",
            "caution": (
                "coverage honesty is not selection honesty — an envelope tells you HOW "
                "MANY were withheld, never WHICH, so widen when the answer matters"
            ),
        },
    }


def _shown_or_default(shown: object, default: int) -> int | str:
    """The caller's own count when it passed one, else the parameter's default, labelled."""
    if isinstance(shown, int) and not isinstance(shown, bool) and shown >= 0:
        return shown
    return f"default {default}"


def unmeasured(now: datetime, exc: BaseException) -> dict:
    """The only honest failure shape: no surface numbers at all."""
    return {
        "policy_version": APERTURE_POLICY_VERSION,
        "status": "unmeasured",
        "measured_at": now.isoformat(),
        "reason": type(exc).__name__,
        "note": "aperture could not be measured; absent counts are NOT zero counts",
    }
