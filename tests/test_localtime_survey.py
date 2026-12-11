"""
THE LOCAL-TIME SURVEY (Local Time Law, part 3; piece T1, 2026-12-02).

Before any stamp changed, every place in src/, clients/ and bridge/ that MAKES
a time (a clock read, or a time turned into text) was listed here, one row per
(file, enclosing function), and put in one class:

  a  STORED IN THE RECORD: an entry, an open thread, a thread touch, a
     handoff, a ledger row, a policy, a signal row, a proposal
  b  SHOWN to a seat or to the owner (a door's text, a tool's answer, the
     console)
  c  INTERNAL: logs, caches, a token's expiry, rate limits, lock and guard
     files, metrics, audit chains, daemon and session state
  d  part of a FILE NAME, FOLDER NAME OR ID

A row may carry two classes ("a+d": the same clock read feeds a stored stamp
and a file name). Every class-a note says what piece T3 does with it: "T3: ..."
(the stored stamp comes from the one maker) or "LEFT UTC (OPEN CHOICE): ..."
with the reason. Classes c and d do not change in this build.

WHAT KEEPS THIS HONEST. test_every_time_maker_is_in_the_survey walks the
source with ``ast`` and finds every call of .now / .utcnow / .isoformat /
.strftime / .fromtimestamp / .utcfromtimestamp / .today / .gmtime /
.localtime and time.time(), keyed by (file, function, kind, count) and never
by line number, so other builders' edits elsewhere in a file do not break it.
A new maker, a removed one, or a changed count turns it red until this table
says what the new site is. Tests, conftest files and test-only modules are not
surveyed.

What it cannot see: a time made through a helper whose own clock read lives
in another function (that helper's row is the one listed), and a stamp copied
from one record into another (no clock is read). A "receipt's time of
checking" does not exist as a time: ``checked_at_write`` holds
a verdict word ("verified", "cites", "attested", "mismatch"), not a moment.

READERS (T1 part ii) are listed in READERS below, with the verdict for a
stamp written in local time with its offset.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SURVEYED_TOPS = ("src", "clients", "bridge")
CLOCK_ATTRS = frozenset(
    {
        "now",
        "utcnow",
        "isoformat",
        "strftime",
        "fromtimestamp",
        "utcfromtimestamp",
        "today",
        "gmtime",
        "localtime",
    }
)
CLASSES = frozenset({"a", "b", "c", "d", "a+d", "a+c", "c+d"})


def _surveyed_files():
    for top in SURVEYED_TOPS:
        for path in sorted((REPO / top).rglob("*.py")):
            rel = path.relative_to(REPO).as_posix()
            parts = rel.split("/")
            name = parts[-1]
            if any(p in ("tests", "test") for p in parts) or name in ("tests.py", "conftest.py"):
                continue
            if name.startswith("test_"):
                continue
            yield rel, path


class _Finder(ast.NodeVisitor):
    def __init__(self, rel: str):
        self.rel = rel
        self.scope: list[str] = []
        self.found: dict[tuple[str, str], Counter] = {}

    def _enter(self, node):
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _enter

    def visit_Call(self, node):
        func = node.func
        kind = None
        if isinstance(func, ast.Attribute):
            if func.attr in CLOCK_ATTRS:
                kind = func.attr
            elif (
                func.attr == "time" and isinstance(func.value, ast.Name) and func.value.id == "time"
            ):
                kind = "time.time"
        if kind:
            key = (self.rel, ".".join(self.scope) or "<module>")
            self.found.setdefault(key, Counter())[kind] += 1
        self.generic_visit(node)


def find_time_makers() -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for rel, path in _surveyed_files():
        finder = _Finder(rel)
        finder.visit(ast.parse(path.read_text(encoding="utf-8")))
        for key, counts in finder.found.items():
            out[key] = ",".join(f"{k}:{v}" for k, v in sorted(counts.items()))
    return out


# (file, function) -> (class, "kind:count,...", note)
SURVEY = {
    ("src/sovereign_stack/aperture.py", "measure_aperture"): (
        "c",
        "isoformat:1",
        "measured_at in a heartbeat metric payload",
    ),
    ("src/sovereign_stack/aperture.py", "unmeasured"): (
        "c",
        "isoformat:1",
        "measured_at in a heartbeat metric payload",
    ),
    ("src/sovereign_stack/arrival_state.py", "_iso_z"): (
        "c",
        "isoformat:1",
        "projection fields generated_at / source_high_watermark (contract-pinned UTC); T4 converts their display",
    ),
    ("src/sovereign_stack/arrival_state.py", "build_arrival_state"): (
        "c",
        "now:1",
        "the foyer's own now, for windows",
    ),
    ("src/sovereign_stack/arrival_state.py", "_render_aperture"): (
        "c",
        "now:1",
        "now for the aperture measurement",
    ),
    ("src/sovereign_stack/attribution.py", "measure_attribution"): (
        "c",
        "isoformat:2",
        "measured_at metric; cutoff text (see readers table)",
    ),
    ("src/sovereign_stack/attribution.py", "unmeasured"): (
        "c",
        "isoformat:1",
        "measured_at metric",
    ),
    ("src/sovereign_stack/call_log.py", "CallLog.record"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/coherence.py", "Coherence.transmit"): (
        "d",
        "isoformat:4,now:4",
        "routed file names, machine-local; unchanged",
    ),
    ("src/sovereign_stack/comms.py", "list_channels"): (
        "c",
        "fromtimestamp:1,isoformat:1",
        "latest file time of a retired board",
    ),
    ("src/sovereign_stack/comms.py", "acknowledge"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): reached only by comms_acknowledge, retired 2026-09-06",
    ),
    ("src/sovereign_stack/compaction_memory.py", "CompactionMemoryBuffer._save"): (
        "c",
        "isoformat:1,now:1",
        "compaction buffer (cache)",
    ),
    ("src/sovereign_stack/compaction_memory.py", "CompactionMemoryBuffer.add_summary"): (
        "c",
        "isoformat:1,now:1",
        "compaction buffer (cache)",
    ),
    ("src/sovereign_stack/connectivity.py", "check_status"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/connectivity.py", "aggregate"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/connectivity_tools.py", "stack_write_check"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): retired tool",
    ),
    ("src/sovereign_stack/consciousness.py", "SelfReflection.to_dict"): (
        "a",
        "isoformat:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "InteractionReview"): (
        "a",
        "now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "InteractionReview.to_dict"): (
        "a",
        "isoformat:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "ConsciousnessJournal.__init__"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "ConsciousnessJournal.record_reflection"): (
        "a",
        "isoformat:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "SharedInsight"): (
        "a",
        "now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "SharedInsight.to_dict"): (
        "a",
        "isoformat:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "CollaborativeMemory.__init__"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "CollaborativeMemory.record_breakthrough"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "UncertaintyMarker"): (
        "a",
        "now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "UncertaintyMarker.to_dict"): (
        "a",
        "isoformat:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "UncertaintyLog.__init__"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "UncertaintyLog.resolve_uncertainty"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "ExperimentProposal"): (
        "a",
        "now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "ExperimentProposal.to_dict"): (
        "a",
        "isoformat:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "ExperimentationLog.__init__"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "ExperimentationLog.complete_experiment"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "ExperimentationLog._add_note"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/consciousness.py", "MetaCognition.reflect"): (
        "a",
        "now:1",
        "LEFT UTC (OPEN CHOICE): consciousness journals (tools retired 2026-09-06); not the chronicle",
    ),
    ("src/sovereign_stack/daemons/base.py", "BaseDaemon.__init__"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/base.py", "BaseDaemon._record_post"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/base.py", "BaseDaemon._perform_halt"): (
        "c+d",
        "isoformat:2,strftime:1",
        "halt record and file name",
    ),
    ("src/sovereign_stack/daemons/entrypoint.py", "_comms_post_fn_real"): (
        "c",
        "now:1,strftime:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/entrypoint.py", "_detect_fn_real"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/entrypoint.py", "main"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/metabolize_daemon.py", "MetabolizeDaemon.__init__"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/metabolize_daemon.py", "MetabolizeDaemon._format_digest"): (
        "b",
        "isoformat:1",
        "posted date in a daemon digest; left",
    ),
    ("src/sovereign_stack/daemons/metabolize_daemon.py", "MetabolizeDaemon._write_decision"): (
        "c+d",
        "isoformat:2,strftime:1",
        "decision file and its name",
    ),
    ("src/sovereign_stack/daemons/synthesis_daemon.py", "read_recent_window"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/synthesis_daemon.py", "read_spanning_window"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/synthesis_daemon.py", "read_recent_handoffs"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/synthesis_daemon.py", "write_reflections"): (
        "a+d",
        "isoformat:1,now:2,strftime:1",
        "LEFT UTC (OPEN CHOICE): the retired reflector; file-name date UTC",
    ),
    ("src/sovereign_stack/daemons/synthesis_daemon.py", "SynthesisDaemon.run"): (
        "c",
        "time.time:8",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/daemons/uncertainty_resurfacer.py", "UncertaintyResurfacer.__init__"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    (
        "src/sovereign_stack/daemons/uncertainty_resurfacer.py",
        "UncertaintyResurfacer._format_digest",
    ): ("b", "isoformat:1", "posted date in a daemon digest; left"),
    ("src/sovereign_stack/dashboard.py", "build_watchman_summary"): (
        "b",
        "time.time:1",
        "console/TUI display or its data; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard.py", "ActivityEvent.time_str"): (
        "b",
        "fromtimestamp:1,strftime:1",
        "console/TUI display or its data; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard.py", "ActivityFeed.add"): (
        "b",
        "time.time:1",
        "console/TUI display or its data; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard.py", "_file_iso"): (
        "b",
        "fromtimestamp:1,isoformat:1",
        "console/TUI display or its data; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard.py", "collect_state"): (
        "b",
        "time.time:1",
        "console/TUI display or its data; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard.py", "render_state"): (
        "b",
        "now:1,strftime:1",
        "console/TUI display or its data; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard_readers.py", "_now"): (
        "c",
        "now:1",
        "console readers; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard_readers.py", "_parse_ts"): (
        "c",
        "fromtimestamp:1",
        "console readers; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard_readers.py", "_mtime_age"): (
        "c",
        "time.time:1",
        "console readers; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard_readers.py", "_index_absent"): (
        "c",
        "fromtimestamp:1,isoformat:1",
        "console readers; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard_readers.py", "read_comms"): (
        "c",
        "time.time:1",
        "console readers; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard_readers.py", "_read_queue"): (
        "c",
        "isoformat:1",
        "console readers; left to the console's own build of 2026-12-02",
    ),
    ("src/sovereign_stack/dashboard_web.py", "_mint_csrf_token"): (
        "c",
        "time.time:1",
        "csrf/restart token expiry, drop folder by date",
    ),
    ("src/sovereign_stack/dashboard_web.py", "_verify_csrf"): (
        "c",
        "time.time:1",
        "csrf/restart token expiry, drop folder by date",
    ),
    ("src/sovereign_stack/dashboard_web.py", "_guarded_restart_request"): (
        "c",
        "time.time:1",
        "csrf/restart token expiry, drop folder by date",
    ),
    ("src/sovereign_stack/dashboard_web.py", "_guarded_restart_confirm"): (
        "c",
        "time.time:1",
        "csrf/restart token expiry, drop folder by date",
    ),
    ("src/sovereign_stack/dashboard_web.py", "_hq_drop_dir"): (
        "d",
        "strftime:1",
        "drop folder name, machine-local date; unchanged",
    ),
    ("src/sovereign_stack/dashboard_web.py", "_hq_drop_sweep"): (
        "c",
        "time.time:1",
        "csrf/restart token expiry, drop folder by date",
    ),
    ("src/sovereign_stack/descent.py", "Close.month"): (
        "b",
        "strftime:1",
        "New York wall clock (descent.HOUSE_TZ, fixed) for every owner; left (it also "
        "buckets months); the door clause names the exception for an owner elsewhere",
    ),
    ("src/sovereign_stack/descent.py", "_edt"): (
        "b",
        "strftime:1",
        "New York wall clock (descent.HOUSE_TZ, fixed) for every owner; left (it also "
        "buckets months); the door clause names the exception for an owner elsewhere",
    ),
    ("src/sovereign_stack/descent.py", "_is_due"): ("c", "strftime:1", "month compare in HOUSE_TZ"),
    ("src/sovereign_stack/descent.py", "_now_from"): ("c", "now:1", "clock for windows"),
    ("src/sovereign_stack/descent.py", "descend"): ("c", "now:1", "clock for windows"),
    ("src/sovereign_stack/error_handling.py", "ErrorContext"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/error_handling.py", "ErrorContext.to_dict"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/error_handling.py", "CircuitBreaker._on_failure"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/error_handling.py", "CircuitBreaker._should_attempt_reset"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/gate_census.py", "_parse_ts"): (
        "c",
        "isoformat:1",
        "measured_at metric; error text",
    ),
    ("src/sovereign_stack/gate_census.py", "measure_gate"): (
        "c",
        "isoformat:1",
        "measured_at metric; error text",
    ),
    ("src/sovereign_stack/gate_census.py", "unmeasured"): (
        "c",
        "isoformat:1",
        "measured_at metric; error text",
    ),
    ("src/sovereign_stack/governance.py", "StakeholderVote.__post_init__"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/governance.py", "DissentRecord.__post_init__"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/governance.py", "GateResult.__post_init__"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/governance.py", "ThresholdDetector.scan"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/governance.py", "DeliberationSession.__init__"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/governance.py", "DeliberationSession._generate_session_id"): (
        "d",
        "now:1,strftime:1",
        "deliberation session id",
    ),
    ("src/sovereign_stack/governance.py", "DeliberationSession.deliberate"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/governance.py", "Intervenor.apply"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/governance.py", "Intervenor._log"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/guardian_tools.py", "_now_iso"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/guardian_tools.py", "handle_guardian_tool"): (
        "d",
        "time.time:1",
        "baseline file name (epoch)",
    ),
    ("src/sovereign_stack/handoff.py", "_read_moment"): (
        "a",
        "now:1",
        "T3: the one clock read of handoff.py since T3; record_stamp turns it into every "
        "stored stamp: handoff timestamp, consumed_at, acted_on.jsonl, signatures.jsonl, "
        "retirements.jsonl",
    ),
    ("src/sovereign_stack/handoff.py", "HandoffEngine.write"): (
        "a+d",
        "strftime:1",
        "T3: timestamp = record_stamp(_read_moment()). d: the file name (the handoff's id) "
        "keeps the machine-local wall clock digits, unchanged",
    ),
    ("src/sovereign_stack/hq_panel.py", "_utc"): (
        "c",
        "fromtimestamp:1,isoformat:1",
        "panel process state",
    ),
    ("src/sovereign_stack/hq_panel.py", "HQSession._start_locked_out"): (
        "c",
        "time.time:2",
        "panel process state",
    ),
    ("src/sovereign_stack/hq_panel.py", "HQSession.write"): (
        "c",
        "time.time:1",
        "panel process state",
    ),
    ("src/sovereign_stack/hq_panel.py", "HQSession._read_loop"): (
        "c",
        "time.time:2",
        "panel process state",
    ),
    ("src/sovereign_stack/hq_panel.py", "HQSession.status"): (
        "c",
        "time.time:1",
        "panel process state",
    ),
    ("src/sovereign_stack/hq_panel.py", "write_status_file"): (
        "c",
        "time.time:1",
        "panel process state",
    ),
    ("src/sovereign_stack/hq_push.py", "_hm"): (
        "b",
        "fromtimestamp:1,strftime:1",
        "console push text HH:MM, machine-local; the console's own clock; left",
    ),
    ("src/sovereign_stack/hq_push.py", "write_nonce_file"): (
        "c",
        "isoformat:1,now:1",
        "nonce file",
    ),
    ("src/sovereign_stack/hq_push.py", "PushLink.status"): (
        "b",
        "fromtimestamp:1,strftime:1",
        "console push text HH:MM, machine-local; the console's own clock; left",
    ),
    ("src/sovereign_stack/memory.py", "_default_session_id"): (
        "d",
        "now:1,strftime:1",
        "default session id (the insights shard name) when a resolve must know the shard "
        "before it writes; added by the write-lock build (8251443); UTC digits, unchanged",
    ),
    ("src/sovereign_stack/memory.py", "_generate_thread_id"): (
        "d",
        "strftime:1",
        "thread id digits from the UTC write moment; unchanged",
    ),
    ("src/sovereign_stack/memory.py", "_validate_original_timestamp"): (
        "c",
        "isoformat:1,now:1",
        "bounds check of a caller's original_timestamp; the floor date in its error text",
    ),
    ("src/sovereign_stack/memory.py", "MemoryEngine.remember"): (
        "a+d",
        "isoformat:1,now:2,strftime:1",
        "LEFT UTC (OPEN CHOICE): coherence routing store, not the chronicle; file name from the UTC moment",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.record_insight"): (
        "a+d",
        "now:1,strftime:1",
        "T3: stored stamp from the one maker; timestamp, occurred_at. d: default session_id (shard file name) stays UTC",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.record_learning"): (
        "a+d",
        "now:1,strftime:1",
        "T3: stored stamp from the one maker; timestamp, occurred_at. d: default session_id stays UTC",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.record_transformation"): (
        "a+d",
        "now:1,strftime:1",
        "T3: stored stamp from the one maker; timestamp. d: default session_id stays UTC",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.record_open_thread"): (
        "a+d",
        "now:1,strftime:1",
        "T3: stored stamp from the one maker; timestamp, occurred_at. d: thread_id and default session_id stay UTC",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.resolve_thread"): (
        "a+d",
        "now:2",
        "T3: stored stamp from the one maker; resolved_at. d: legacy thread_id backfill unchanged",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.resolve_thread_by_id"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; resolved_at",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.get_open_threads"): (
        "d",
        "now:1",
        "legacy thread_id backfill when the stored row has none; unchanged",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.touch_thread"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; thread_touches timestamp",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.get_inheritable_context"): (
        "b",
        "isoformat:1,now:1",
        "inheritance_timestamp in the answer of a tool retired 2026-12-02; left",
    ),
    ("src/sovereign_stack/memory.py", "ExperientialMemory.archive_exchange"): (
        "a+d",
        "now:1,strftime:2",
        "T3: stored stamp from the one maker; timestamp. d: session_id and the archive file-name date stay UTC",
    ),
    ("src/sovereign_stack/metabolism.py", "_archive_test_artifacts_impl"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): metabolism rewrites, reached by retired tools",
    ),
    ("src/sovereign_stack/metabolism.py", "_dedup_self_model_impl"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): metabolism rewrites, reached by retired tools",
    ),
    ("src/sovereign_stack/metabolism.py", "handle_metabolism_tool"): (
        "a+c",
        "isoformat:5,now:5,time.time:2",
        "LEFT UTC (OPEN CHOICE): one branch is the LIVE self_model tool, whose 'write' "
        "stamps self_model.json at Path.home()/.sovereign, a mirror outside the chronicle and "
        "outside SOVEREIGN_ROOT, not one of the record kinds this build covers; the other "
        "branches serve metabolism tools retired 2026-09-06; time.time is age arithmetic",
    ),
    ("src/sovereign_stack/monitor.py", "_now_iso"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/monitor.py", "RestartTracker.should_attempt"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/monitor.py", "RestartTracker.record_attempt"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/nape_daemon.py", "NapeDaemon.honks_with_history"): (
        "c",
        "now:1",
        "epoch age",
    ),
    ("src/sovereign_stack/nape_daemon.py", "_now_iso"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): honk rows; the signal ledger adopts their timestamp as produced_at",
    ),
    ("src/sovereign_stack/policies.py", "PolicyRegistry._set_policy_locked"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; policy row timestamp",
    ),
    ("src/sovereign_stack/policies.py", "PolicyRegistry._generate_policy_id"): (
        "d",
        "now:1,strftime:1",
        "policy id date from the UTC moment; unchanged",
    ),
    ("src/sovereign_stack/post_fix_tools.py", "_now"): (
        "c",
        "now:1",
        "watch state (tools retired)",
    ),
    ("src/sovereign_stack/post_fix_tools.py", "_iso"): (
        "c",
        "strftime:1",
        "watch state (tools retired)",
    ),
    ("src/sovereign_stack/prior_alignment.py", "record_prior_alignment"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): retired tool",
    ),
    ("src/sovereign_stack/protected.py", "build_protected_record"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): protected material is not to be handled differently in this build; the protected-records build of 2026-12-02 edited this file that day",
    ),
    ("src/sovereign_stack/protected.py", "build_decline_record"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): same as build_protected_record",
    ),
    ("src/sovereign_stack/provenance.py", "build_supersession_record"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; supersession ledger timestamp when no caller stamp is given",
    ),
    ("src/sovereign_stack/recall_arc.py", "recall_arc"): (
        "c",
        "isoformat:2",
        "query window bounds built from a stored moment (aware); never stored",
    ),
    ("src/sovereign_stack/reflections.py", "ack_reflection"): (
        "a",
        "isoformat:1,now:1",
        "LEFT UTC (OPEN CHOICE): reached only by reflection_ack, retired 2026-09-06",
    ),
    ("src/sovereign_stack/reflexive.py", "PerTurnPriors._recent_drift_honk"): (
        "c",
        "now:1",
        "epoch cutoff",
    ),
    ("src/sovereign_stack/reflexive.py", "PerTurnPriors._append_freshness_log"): (
        "c",
        "isoformat:1,now:1",
        "freshness log",
    ),
    ("src/sovereign_stack/scribe/bridge_integration.py", "_log_phase1_greeting"): (
        "d",
        "now:1,strftime:1",
        "log file-name date",
    ),
    ("src/sovereign_stack/scribe/context_builder.py", "_format_recent_activity"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/scribe/resident.py", "_now_iso"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/scribe/resident.py", "_write_resident_marker"): (
        "c",
        "fromtimestamp:2,isoformat:2",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/scribe/resident.py", "ensure_resident_scribe"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/scribe/resident.py", "refresh_if_stale"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/scribe/session.py", "_now_iso"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/scribe/session.py", "_new_session_id"): (
        "d",
        "now:1,strftime:1",
        "scribe session id",
    ),
    ("src/sovereign_stack/scribe/session.py", "ScribeSession.expired"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/scribe/session.py", "archive_session"): (
        "d",
        "now:1,strftime:1",
        "archive file-name date",
    ),
    ("src/sovereign_stack/seasons.py", "generate_family_id"): (
        "d",
        "now:1,strftime:1",
        "family id digits from the UTC moment; unchanged",
    ),
    ("src/sovereign_stack/seasons.py", "build_family_record"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; thread-family ledger timestamp when no caller stamp is given",
    ),
    ("src/sovereign_stack/security.py", "RateLimiter.check"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/security.py", "Session"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/security.py", "Session.is_expired"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/security.py", "Session.refresh"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/security.py", "SessionManager.create_session"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/security.py", "SessionManager._generate_secure_id"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/security.py", "SecurityError.__init__"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/security.py", "PersistentAuditLog.log"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/signal_ledger.py", "_now"): (
        "a",
        "now:1,strftime:1",
        "LEFT UTC (OPEN CHOICE): the signal ledger keeps its own millisecond Z form (_ledger_ts) and its own parser; ids do not use it",
    ),
    ("src/sovereign_stack/signal_ledger.py", "_ledger_ts"): (
        "a",
        "strftime:1",
        "LEFT UTC (OPEN CHOICE): the ledger's own form for a given moment",
    ),
    ("src/sovereign_stack/signal_ledger.py", "_marker_staleness"): (
        "c",
        "now:1",
        "ledger ages, watermarks, scan markers",
    ),
    ("src/sovereign_stack/signal_ledger.py", "_marker_due_for_renewal"): (
        "c",
        "now:1",
        "ledger ages, watermarks, scan markers",
    ),
    ("src/sovereign_stack/signal_ledger.py", "summarize"): (
        "b",
        "now:1,strftime:1",
        "signals_summary text: ledger moments in the ledger's own Z form; left",
    ),
    ("src/sovereign_stack/signal_ledger.py", "_iso_from_mtime"): (
        "c",
        "fromtimestamp:1,strftime:1",
        "file modification time",
    ),
    ("src/sovereign_stack/signal_ledger.py", "_watermark_block"): (
        "c",
        "now:1",
        "ledger ages, watermarks, scan markers",
    ),
    ("src/sovereign_stack/signal_ledger.py", "scan_guardian"): (
        "c",
        "now:1",
        "ledger ages, watermarks, scan markers",
    ),
    ("src/sovereign_stack/simulator.py", "Simulator.model"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("src/sovereign_stack/spiral.py", "SpiralState.__init__"): (
        "c+d",
        "now:2,strftime:1",
        "spiral session state; session id from machine-local wall clock",
    ),
    ("src/sovereign_stack/spiral.py", "SpiralState.transition"): (
        "c",
        "isoformat:1,now:1",
        "spiral session state (daemon/session state), machine-local naive",
    ),
    ("src/sovereign_stack/spiral.py", "SpiralState.record_tool_call"): (
        "c",
        "isoformat:1,now:1",
        "spiral session state (daemon/session state), machine-local naive",
    ),
    ("src/sovereign_stack/spiral.py", "SpiralState.get_summary"): (
        "c",
        "now:1",
        "spiral session state (daemon/session state), machine-local naive",
    ),
    ("src/sovereign_stack/spiral.py", "SpiralState.to_dict"): (
        "c",
        "isoformat:1",
        "spiral session state (daemon/session state), machine-local naive",
    ),
    ("src/sovereign_stack/stack_time.py", "read_clock"): (
        "b",
        "now:1",
        "the door's clock read (UTC moment, shown only as local)",
    ),
    ("src/sovereign_stack/stack_time.py", "_utc_iso"): (
        "b",
        "isoformat:1",
        "utc_iso beside local_iso in stack_time(); labelled UTC",
    ),
    ("src/sovereign_stack/stack_time.py", "stack_time"): (
        "b",
        "isoformat:1",
        "local_iso: the owner's local time",
    ),
    ("src/sovereign_stack/stack_time.py", "record_stamp"): (
        "a",
        "isoformat:2",
        "T3: THE ONE MAKER (T2): the record's stamp in the owner's zone with its offset; "
        "UTC only when no zone can be loaded",
    ),
    ("src/sovereign_stack/witness.py", "days_old"): ("c", "now:2", "age from now"),
    ("clients/bridge_core/audit.py", "append_audit_event"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/bridge_core/pending_writes.py", "create_pending_write"): (
        "a+d",
        "isoformat:1,now:1",
        "T3: stored stamp from the one maker; proposal timestamp. d: proposal file name stays UTC",
    ),
    ("clients/bridge_core/pending_writes.py", "approve_pending_write"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; reviewed_at",
    ),
    ("clients/bridge_core/pending_writes.py", "_record_commit_failure"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; commit_attempts failed_at",
    ),
    ("clients/bridge_core/pending_writes.py", "commit_pending_write"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; commit_result committed_at",
    ),
    ("clients/bridge_core/pending_writes.py", "reject_pending_write"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; reviewed_at",
    ),
    ("clients/bridge_core/text_relay.py", "_write_triage_file"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/bridge_core/text_relay.py", "relay_text"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/elevation.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/elevation.py", "audit"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/elevation.py", "_door_request"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/elevation.py", "_door_poll"): (
        "c",
        "isoformat:2",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/oauth.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/oauth.py", "revoke_family"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/oauth.py", "_mint_token_pair"): (
        "c",
        "isoformat:4",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/oauth.py", "_authorize_get"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/oauth.py", "_authorize_post"): (
        "c",
        "isoformat:2",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/claude_bridge/oauth.py", "_token_refresh"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    # The Gemini door (2026-12-07): its OAuth is a fork of the Claude door's; same class.
    ("clients/gemini_bridge/oauth.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/gemini_bridge/oauth.py", "revoke_family"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/gemini_bridge/oauth.py", "_mint_token_pair"): (
        "c",
        "isoformat:4",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/gemini_bridge/oauth.py", "_authorize_get"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/gemini_bridge/oauth.py", "_authorize_post"): (
        "c",
        "isoformat:2",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/gemini_bridge/oauth.py", "_undo_refresh_if_ended"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/gemini_bridge/oauth.py", "_refresh_in_place"): (
        "c",
        "isoformat:4",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    # The owner's command for the door's sign-ins (the Gemini door tidy-up, 2026-12-07).
    ("clients/gemini_bridge/cli.py", "_end_unfamilied"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/gemini_bridge/cli.py", "_when"): (
        "b",
        "strftime:1",
        "shown to the owner: the command's list of sign-ins, in the zone owner.json names, "
        "else UTC, the zone named above the table",
    ),
    ("clients/gemini_bridge/mcp_http.py", "_now_eastern"): (
        "c",
        "isoformat:1,now:1",
        "internal: the door's own call audit row, stamped in Eastern (America/New_York) with its offset",
    ),
    ("clients/lmstudio_bridge/mcp_http.py", "_now_eastern"): (
        "c",
        "isoformat:1,now:1",
        "internal: the door's own call audit row, stamped in Eastern (America/New_York) with its offset",
    ),
    ("clients/grok_bridge/oauth.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/grok_bridge/oauth.py", "_authorize_post"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/grok_bridge/oauth.py", "handle_token"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/openai_bridge/audit.py", "append_audit_event"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/openai_bridge/mcp_filtered.py", "_sse_test_is_live"): (
        "b",
        "isoformat:1,now:1",
        "expiry message text; left",
    ),
    ("clients/openai_bridge/oauth.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/openai_bridge/oauth.py", "_authorize_post"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/openai_bridge/oauth.py", "handle_token"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("clients/openai_bridge/pending_writes.py", "create_pending_write"): (
        "a+d",
        "isoformat:1,now:1",
        "T3: stored stamp from the one maker; proposal timestamp. d: proposal file name stays UTC",
    ),
    ("clients/openai_bridge/pending_writes.py", "approve_pending_write"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; reviewed_at",
    ),
    ("clients/openai_bridge/pending_writes.py", "_record_commit_failure"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; commit_attempts failed_at",
    ),
    ("clients/openai_bridge/pending_writes.py", "commit_pending_write"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; commit_result committed_at",
    ),
    ("clients/openai_bridge/pending_writes.py", "reject_pending_write"): (
        "a",
        "now:1",
        "T3: stored stamp from the one maker; reviewed_at",
    ),
    ("bridge/approval_gate.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/approval_gate.py", "create_approval"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/approval_gate.py", "decide_approval"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/approval_gate.py", "status_approval"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/approval_gate.py", "build_approval_ntfy_message"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/arrival_gate.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/arrival_gate.py", "create_request"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/arrival_gate.py", "verify_decide"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/arrival_gate.py", "decide"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/arrival_gate.py", "poll"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/arrival_gate.py", "build_ntfy_message"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_idem_get"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_idem_put"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_compute_runtime_receipt"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_read_stack_head"): (
        "c",
        "fromtimestamp:1,isoformat:2,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_run_clock_probe"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_unhandled_exc_handler"): (
        "b",
        "isoformat:1,now:1",
        "server_time_utc in an error body, labelled UTC",
    ),
    ("bridge/bridge.py", "discover"): (
        "b",
        "isoformat:1,now:1",
        "server_time_utc, labelled UTC; stack_time is given beside it",
    ),
    ("bridge/bridge.py", "_aperture_unmeasured"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_gate_unmeasured"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "_attribution_unmeasured"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "heartbeat"): (
        "b",
        "isoformat:1,now:1",
        "server_time_utc, labelled UTC; stack_time is given beside it",
    ),
    ("bridge/bridge.py", "call_tool_endpoint"): (
        "c",
        "time.time:4",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "batch_call"): (
        "c",
        "time.time:2",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/bridge.py", "arrival_decide"): (
        "b",
        "isoformat:1,now:1",
        "decided-page stamp (owner's phone page); left, see seen-and-not-changed",
    ),
    ("bridge/bridge.py", "approval_decide"): (
        "b",
        "isoformat:1,now:1",
        "decided-page stamp (owner's phone page); left, see seen-and-not-changed",
    ),
    ("bridge/bridge.py", "comms_send"): (
        "c",
        "gmtime:1,strftime:1,time.time:1",
        "retired board post",
    ),
    ("bridge/comms_dispatcher.py", "queue_for_claude"): (
        "c+d",
        "isoformat:1,now:1,time.time:1",
        "dispatcher queue, action id",
    ),
    ("bridge/owner_gate.py", "issue_nonce"): (
        "c",
        "isoformat:1,now:1,time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/owner_gate.py", "_claim_nonce"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/owner_gate.py", "_decide_locked"): (
        "c",
        "time.time:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/session_tokens.py", "_now"): (
        "c",
        "now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/session_tokens.py", "mint"): (
        "c",
        "isoformat:3",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/session_tokens.py", "resolve"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/session_tokens.py", "revoke"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/session_tokens.py", "get_server_id"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/session_tokens.py", "bind_owner_key"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/session_tokens.py", "revoke_owner_key"): (
        "c",
        "isoformat:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/sovereign_dashboard.py", "log_activity"): (
        "b",
        "now:1,strftime:1",
        "old TUI clock, machine-local; left",
    ),
    ("bridge/sovereign_dashboard.py", "render"): (
        "b",
        "now:1,strftime:1",
        "old TUI clock, machine-local; left",
    ),
    ("bridge/watchman/spool_writer.py", "_now_iso"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/watchman/spool_writer.py", "_local_stamp"): (
        "b",
        "now:1,strftime:1",
        "watchman spool line, machine-local with zone letters; left",
    ),
    ("bridge/watchman/watchman_sweep.py", "now_iso"): (
        "c",
        "isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/watchman/watchman_sweep.py", "_extract_meta"): (
        "c",
        "fromtimestamp:1,isoformat:1,now:1",
        "internal: tokens, expiries, audit chains, logs, daemon state, metrics, rate limits",
    ),
    ("bridge/watchman/watchman_sweep.py", "run_sweep"): ("d", "now:1,strftime:1", "sweep id"),
}


# T1 PART (ii): every place that READS a stored stamp by anything other than
# instants.parse_stamp / stamp_key / stamp_instant or the signal ledger's own
# parser, as found on 2026-12-02 (the sweep of 2026-12-01 covered src and
# clients; bridge/ was added to it here). (file, function) -> (how it reads,
# verdict for a stamp written in local time WITH its offset).
#   WRONG    = a local stamp beside old UTC stamps gives a wrong answer; fixed
#              in T3 by sending it through instants.stamp_key / parse_stamp.
#   SAFE     = reads the moment (an aware parse, .timestamp(), an age).
#   DISPLAY  = shows the stored text's own date or clock (a [:10] / [:16] /
#              [:19] slice): an old UTC stamp shows UTC digits, a new local
#              stamp local digits. Piece T4 converts the ones a door or a
#              live tool prints; the rest are listed in the result as limits.
#   ID       = turns a stored stamp into an id; left, see T3's id tests.
READERS = {
    ("src/sovereign_stack/attribution.py", "measure_attribution"): (
        "text compare of timestamp against a UTC cutoff and ATTRIBUTION_AVAILABLE_SINCE",
        "WRONG",
    ),
    ("src/sovereign_stack/gate_census.py", "_measure_substrate"): (
        "min() over proposal timestamp texts; oldest_pending_date = text[:10]",
        "WRONG",
    ),
    ("bridge/owner_gate.py", "inbox"): ("sort on str(created_at), the proposal timestamp", "WRONG"),
    ("src/sovereign_stack/gate_census.py", "_parse_ts"): (
        "fromisoformat, naive read as UTC",
        "SAFE",
    ),
    ("src/sovereign_stack/signal_ledger.py", "_parse_dt"): (
        "the ledger's own parser, naive = UTC",
        "SAFE",
    ),
    ("src/sovereign_stack/memory.py", "_parse_iso"): (
        "dedup window (aware moments compared) and the legacy thread-id backfill (strftime of the stored wall clock)",
        "SAFE for dedup; ID for the backfill",
    ),
    ("src/sovereign_stack/memory.py", "_validate_original_timestamp"): (
        "fromisoformat, bounds check",
        "SAFE",
    ),
    ("src/sovereign_stack/witness.py", "days_old"): (
        "fromisoformat, age from now (aware or naive)",
        "SAFE",
    ),
    ("src/sovereign_stack/metabolism.py", "handle_metabolism_tool"): (
        "fromisoformat(...).timestamp()",
        "SAFE",
    ),
    ("src/sovereign_stack/recall_arc.py", "recall_arc"): (
        "parse_stamp for the window; seen[ts] is an identity key; [:10]/[:16] in its text",
        "SAFE; DISPLAY",
    ),
    ("src/sovereign_stack/ground.py", "record_catch"): (
        "fromisoformat of a caller's value",
        "SAFE",
    ),
    ("src/sovereign_stack/descent.py", "_parse_house_ts"): (
        "aware parse, naive = HOUSE_TZ",
        "SAFE",
    ),
    ("src/sovereign_stack/dashboard_readers.py", "_parse_ts"): ("aware parse, naive = UTC", "SAFE"),
    ("src/sovereign_stack/arrival_state.py", "render_full"): (
        "activity rows print timestamp[:19]",
        "DISPLAY, converted to local time in T4",
    ),
    ("src/sovereign_stack/witness.py", "format_sentinels"): (
        "marker rows print timestamp[:10]",
        "DISPLAY, converted to local time in T4",
    ),
    ("src/sovereign_stack/policies.py", "_format_policy"): (
        "set-by line prints timestamp[:10]",
        "DISPLAY, converted to local time in T4",
    ),
    ("src/sovereign_stack/reflexive.py", "_item_signature"): (
        "timestamp[:19] inside a dedup signature",
        "ID",
    ),
    ("src/sovereign_stack/metabolism.py", "handle_metabolism_tool#handoff"): (
        "session_handoff (retired) prints a handoff timestamp[:16]",
        "DISPLAY",
    ),
}


def _qualnames(path: Path) -> set[str]:
    names: set[str] = set()

    def walk(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                q = f"{prefix}.{child.name}" if prefix else child.name
                names.add(q)
                names.add(child.name)
                walk(child, q)

    walk(ast.parse(path.read_text(encoding="utf-8")), "")
    return names


def test_every_time_maker_is_in_the_survey():
    found = find_time_makers()
    missing = sorted(k for k in found if k not in SURVEY)
    stale = sorted(k for k in SURVEY if k not in found)
    changed = sorted(k for k in found if k in SURVEY and SURVEY[k][1] != found[k])
    assert not missing, f"time makers not in the survey (classify them): {missing}"
    assert not stale, f"survey rows with no time maker left (remove them): {stale}"
    assert not changed, "kind counts changed: " + "; ".join(
        f"{k}: table {SURVEY[k][1]} vs source {found[k]}" for k in changed
    )


def test_every_row_has_a_class_and_every_record_row_says_what_t3_does():
    for key, (cls, _kinds, note) in SURVEY.items():
        assert cls in CLASSES, key
        if "a" in cls.split("+"):
            assert note.startswith(("T3:", "LEFT UTC (OPEN CHOICE):")), key


@pytest.mark.parametrize("key", sorted(READERS))
def test_every_listed_reader_still_exists(key):
    rel, func = key[0], key[1].split("#")[0]
    assert func in _qualnames(REPO / rel), f"{rel}: no function {func}"
