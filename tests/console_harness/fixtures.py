"""Made-up snapshot data for the console preview harness.

Every value here is invented. Hosts, seats, people and texts that could be
mistaken for real ones carry the word DEMO. Nothing is read from disk, from a
chronicle or from any service: each state is built from the clock alone.

The key contract is the console's own (dashboard_web.build_snapshot, schema
version 3, 28 top-level keys in a fixed order). tests/test_console_harness_fixtures.py
holds every state to that order, so the made-up data cannot drift from what
the real server sends.

States:
  healthy  every source present, fresh and green
  stale    sources present but old; two services degraded or stale
  down     services down, the bridge unreachable, an open halt and honks
  unknown  most readers failed (null sections), the clock unavailable
  empty    a fresh install: every source readable, nothing in it yet
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

STATES = ("healthy", "stale", "down", "unknown", "empty")

# Two lengths of the header's text (Console V3, a note of 2026-12-08: a
# finding seen on the made-up text must not rest on one length).
#   long   the text as first written: version "2.0.2-demo", the push link
#          "held" (its longest wording), guardian issues of a full sentence;
#   short  typical lengths: version "2.0.2", the push link "on", one short
#          guardian issue.
HEADER_VARIANTS = ("long", "short")

SNAPSHOT_KEYS = (
    "timestamp",
    "connectivity",
    "halts_count",
    "decisions_count",
    "unacked_honks",
    "unacked_signals",
    "listener_stale",
    "latest",
    "feed",
    "service_telemetry",
    "watchman",
    "spiral",
    "self_model",
    "guardian",
    "open_threads",
    "arrival_gate",
    "bridge_heartbeat",
    "lineage",
    "open_threads_index",
    "honk_counts",
    "hq_panel",
    "halts_open",
    "halts_open_source",
    "stack_time",
    "running",
    "schema_version",
    "governance",
    "seats",
)

ZONE = "America/New_York"
SIGNAL_SOURCES = ("decision", "guardian", "halt", "honk", "proposal", "thread", "watchman")
ENDPOINTS = (
    # (name, kind, label) — the console's own endpoint names (connectivity.ENDPOINTS);
    # the launchd labels are made up.
    ("sse", "always_on", "com.example.demo-sse"),
    ("bridge", "always_on", "com.example.demo-bridge"),
    ("tunnel", "always_on", "com.example.demo-tunnel"),
    ("edge", "always_on", None),
    ("watchman", "periodic", "com.example.demo-watchman"),
)
DEMO_COMMIT = "d3m0c0ffee0000000000000000000000000000aa"
DEMO_COMMIT_OTHER = "d3m0beef00000000000000000000000000000bb"

_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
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


# ── small builders ───────────────────────────────────────────────────────────


def _utc_iso(ts: float) -> str:
    return (
        datetime.fromtimestamp(ts, tz=timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _local(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=ZoneInfo(ZONE)).replace(microsecond=0)


def _plain(dt: datetime) -> str:
    hour = dt.hour % 12 or 12
    ampm = "AM" if dt.hour < 12 else "PM"
    return (
        f"{_DAYS[dt.weekday()]}, {_MONTHS[dt.month - 1]} {dt.day}, {dt.year}, "
        f"{hour}:{dt.minute:02d}:{dt.second:02d} {ampm} {dt.tzname()}"
    )


def stack_moment(ts: float) -> dict:
    """The four-field form of stack_time.stack_time for one moment."""
    dt = _local(ts)
    return {"local_iso": dt.isoformat(), "plain": _plain(dt), "zone": ZONE, "utc_iso": _utc_iso(ts)}


def _hhmmss(ts: float) -> str:
    return _local(ts).strftime("%H:%M:%S")


def _endpoint(name, kind, label, status, *, now, http_ok=True, notes=()):
    always_on = kind == "always_on"
    return {
        "name": name,
        "label": label,
        "kind": kind,
        "status": status,
        "launchctl_state": None
        if label is None
        else ("running" if status == "ok" else "not running"),
        "pid": (41000 + len(name)) if (status == "ok" and always_on and label) else None,
        "last_exit_code": 0 if label else None,
        "http_status": (200 if http_ok else None) if name in ("sse", "bridge", "edge") else None,
        "http_ok": http_ok if name in ("sse", "bridge", "edge") else None,
        "http_error": None
        if http_ok or name not in ("sse", "bridge", "edge")
        else "connection refused (DEMO)",
        "log_age_seconds": 42.0 if status == "ok" else 7300.0,
        "notes": list(notes),
    }


def _connectivity(statuses: dict, *, now, overall: str) -> dict:
    eps = []
    for name, kind, label in ENDPOINTS:
        st = statuses.get(name, "ok")
        notes = []
        if st == "down":
            notes = ["DEMO: the service is not running"]
        elif st == "degraded":
            notes = ["DEMO: health answered slowly"]
        elif st == "stale":
            notes = ["DEMO: last periodic run is older than its window"]
        elif st == "unknown":
            notes = ["DEMO: could not be measured"]
        eps.append(
            _endpoint(name, kind, label, st, now=now, http_ok=st in ("ok", "degraded"), notes=notes)
        )
    counts: dict[str, int] = {}
    for e in eps:
        counts[e["status"]] = counts.get(e["status"], 0) + 1
    return {"overall": overall, "counts": counts, "endpoints": eps, "timestamp": now}


def _signals(now, *, by_source=None, stale=None, partial=False, degraded=()) -> dict:
    by_source = by_source or dict.fromkeys(SIGNAL_SOURCES, 0)
    stale = stale or dict.fromkeys(SIGNAL_SOURCES, 0)
    return {
        "error": None,
        # The real ledger says "ok" when its last scan is good (signal_ledger.py);
        # "fresh" was not a value it sends.
        "ingestion": "partial" if partial else "ok",
        "scanned_at": _utc_iso(now - 30),
        "refresh_started_at": None,
        "partial": partial,
        "unreached": [],
        "measured": True,
        "not_configured": [],
        "by_source": dict(by_source),
        "stale_24h_by_source": dict(stale),
        "note": "DEMO: open signals by source, from the made-up ledger",
        "source_labels": {"thread": "open threads (DEMO label)"},
        "by_source_detail": {
            s: {
                "open": by_source[s],
                "stale_24h": stale[s],
                "stale_7d": 0,
                "oldest_unacked": _utc_iso(now - 3 * 86400) if by_source[s] else None,
            }
            for s in SIGNAL_SOURCES
        },
        "corrupt_rows": 0,
        "source_status": {s: ("degraded" if s in degraded else "ok") for s in SIGNAL_SOURCES},
        "sources_degraded": list(degraded),
    }


def _signals_unmeasured(now) -> dict:
    return {
        "error": "DEMO: the signal ledger could not be read",
        "ingestion": "failed",
        "scanned_at": _utc_iso(now - 30),
        "refresh_started_at": None,
        "partial": False,
        "unreached": None,
        "measured": False,
        "not_configured": None,
        "by_source": None,
        "stale_24h_by_source": None,
        "note": "DEMO: open signals by source, from the made-up ledger",
        "source_labels": {"thread": "open threads (DEMO label)"},
        "by_source_detail": None,
        "corrupt_rows": None,
        "source_status": None,
        "sources_degraded": None,
    }


_FEED_SCRIPT = (
    # (minutes ago, category, message) — all invented
    (2, "INSIGHT", "DEMO insight recorded · demo,console-preview · hypothesis"),
    (9, "COMMIT", "DEMO commit d3m0c0f: preview harness fixture"),
    (24, "THREAD", "DEMO open thread: which panel should hold the seat list?"),
    (41, "DEPLOY", "DEMO service bridge restarted"),
    (75, "DECISION", "DEMO decision note filed"),
    (130, "INSIGHT", "DEMO insight recorded · demo,mesh · ground_truth"),
    (190, "HONK", "DEMO honk · low · declare-before-verify"),
    (260, "STARTUP", "DEMO dashboard watcher started"),
    (380, "COMMIT", "DEMO commit d3m0bee: tidy the fixture states"),
    (520, "THREAD", "DEMO thread touched"),
    (700, "INSIGHT", "DEMO insight recorded · demo,governance · hypothesis"),
    (910, "DEPLOY", "DEMO service sse started"),
    (1150, "DECISION", "DEMO decision note filed"),
    (1300, "COMMIT", "DEMO commit d3m0abc: first fixture"),
)


def _feed(now, extra=()) -> list:
    rows = []
    for minutes, cat, msg in tuple(extra) + _FEED_SCRIPT:
        ts = now - minutes * 60.0
        rows.append({"time": _hhmmss(ts), "ts": ts, "category": cat, "message": msg})
    rows.sort(key=lambda r: r["ts"], reverse=True)
    return rows


def _latest(now, *, honk_level="low") -> dict:
    return {
        "insight": {
            "timestamp": _utc_iso(now - 120),
            "domain": "demo,console-preview",
            "layer": "hypothesis",
            "preview": "DEMO: a made-up insight line for the preview harness.",
        },
        "open_thread": {
            "timestamp": _utc_iso(now - 1440),
            "domain": "demo,layout",
            "thread_id": "thread_demo_0001",
            "preview": "DEMO: which panel should hold the seat list?",
        },
        "learning": {
            "timestamp": _utc_iso(now - 86400),
            "applies_to": "demo",
            "preview": "DEMO: a made-up learning for the preview.",
        },
        "handoff": {
            "timestamp": _utc_iso(now - 5400),
            "source_instance": "DEMO seat",
            "thread": "demo-handoff",
            "consumed_by": None,
            "preview": "DEMO: a made-up handoff note.",
        },
        "decision": {
            "timestamp": _utc_iso(now - 4500),
            "filename": "demo_decision.md",
            "preview": "DEMO: a made-up decision note.",
        },
        "halt": {
            "timestamp": _utc_iso(now - 9 * 86400),
            "filename": "demo_halt.md",
            "preview": "DEMO: a made-up halt note.",
        },
        "honk": {
            "timestamp": _utc_iso(now - 11400),
            "honk_id": "honk_demo_0001",
            "level": honk_level,
            "pattern": "declare-before-verify",
            "trigger_tool": "demo_tool",
            "preview": "DEMO: a made-up honk.",
        },
    }


def _latest_none() -> dict:
    return dict.fromkeys(
        ("insight", "open_thread", "learning", "handoff", "decision", "halt", "honk")
    )


def _telemetry(statuses: dict) -> dict:
    out = {}
    for name, kind, _label in ENDPOINTS:
        st = statuses.get(name, "ok")
        up = st == "ok" and kind == "always_on" and name != "edge"
        out[name] = {
            "restart_count": (2 if up else None) if kind == "always_on" else None,
            "current_uptime_seconds": 186400.0 if up else None,
            "p95_probe_ms": (3.4 if name in ("sse", "bridge") and st == "ok" else None),
            "recent_log_lines": [f"DEMO {name} log line {i}" for i in (1, 2)] if up else [],
        }
    return out


def _watchman(now, *, last_age=900.0, status="quiet", sweeps=4, ceiling="info") -> dict:
    rows = []
    for i in range(sweeps):
        ts = now - last_age - i * 1800.0
        rows.append(
            {
                "sweep_id": f"sweep_demo_{i:04d}",
                "timestamp": ts,
                "items_seen": 3 - (i % 3),
                "grok_scope": {"classified": 1, "mechanical_only": 2},
                "grok_reply_state": "replied",
                "severity_ceiling": ceiling if i == 0 else "info",
                "reasons": ["DEMO: a made-up sweep reason"] if i == 0 else [],
            }
        )
    return {
        "sweeps": rows,
        "malformed_skipped": 0,
        "summary": {
            "last_sweep_age_seconds": last_age if sweeps else None,
            "status": status,
            "surfaces_watched": 6,
            "flagged_trend": "DEMO: steady",
        },
    }


def _spiral(now, *, age=12.0, phase="RECURSIVE_INTEGRATION", tools=4812) -> dict:
    return {
        "session_id": "spiral_demo_0001",
        "current_phase": phase,
        "reflection_depth": 3,
        "tool_call_count": tools,
        "phase_history_count": 7,
        "started": _utc_iso(now - 6 * 86400),
        "session_age_seconds": 6 * 86400.0,
        "source": "DEMO spiral_state.json",
        "age_seconds": age,
    }


def _self_model(now, *, stale=False, age=3600.0) -> dict:
    cats = (
        ("strength", "DEMO: reads the source before answering."),
        ("tendency", "DEMO: declares before verifying when hurried."),
        ("blind_spot", "DEMO: a made-up blind spot."),
    )
    return {
        "entries": [
            {
                "category": c,
                "observation": o,
                "timestamp": _utc_iso(now - age - i * 600),
                "age_seconds": age + i * 600,
                "entry_count": 3 + i,
            }
            for i, (c, o) in enumerate(cats)
        ],
        "stale": stale,
        "stale_after_days": 14,
        "source": "DEMO self_model.json",
        "age_seconds": age,
    }


def _expected_listeners(status: str = "found") -> dict:
    """guardian_tools._evaluate_status's expected_view, by the real reader's
    statuses only (guardian_tools.load_expected_listeners): "found", "absent",
    "unreadable:<reason>", "malformed:<reason>", plus the evaluator's own
    "not_supplied". Any status but "found" carries the evaluator's note, in its
    own words; with no list, nothing is expected."""
    found = status == "found"
    view = {
        "path": "DEMO expected_listeners.json",
        "status": status,
        "every_interface_commands": ["demo-room"] if found else [],
        "lan_ports": [8095] if found else [],
    }
    if not found:
        view["note"] = (
            f"no expected list found ({status}): every listener on every interface "
            "or on the house network counts as an issue"
        )
    return view


def _guardian(now, *, score=96, issues=(), expected="found") -> dict:
    return {
        "health_score": score,
        "listeners": 9,
        "distinct_ports": 7,
        "bind_scopes": {"loopback": 6, "every_interface": 1, "specific_address": 0},
        "expected_listeners": _expected_listeners(expected),
        "ollama_localhost_only": True,
        "issues": list(issues),
        "issue_count": len(issues),
        "services": {"ollama": False, "sovereign": True},
        "listener_control_seen": True,
        "listener_returncode": 0,
        "unparsed_lines": 0,
        "timestamp": _utc_iso(now - 40),
        "source": "DEMO guardian probe",
        "cache_ttl_seconds": 45.0,
        "age_seconds": 40.0,
    }


def _open_threads(now, *, count=4) -> dict:
    qs = (
        "DEMO: which panel should hold the seat list?",
        "DEMO: should the mesh view show model placement?",
        "DEMO: how long should a watchman sweep be shown?",
        "DEMO: is the latency window long enough?",
    )
    threads = [
        {
            "thread_id": f"thread_demo_{i:04d}",
            "question": qs[i % len(qs)],
            "domain": "demo,console-preview",
            "timestamp": _utc_iso(now - (i + 1) * 7200),
            "age_seconds": (i + 1) * 7200.0,
        }
        for i in range(min(count, 6))
    ]
    return {
        "unresolved_count": count,
        "threads": threads,
        "files_scanned": 12,
        "malformed_skipped": 0,
        "unreadable_files": 0,
        "source": "DEMO chronicle/open_threads",
        "age_seconds": 7200.0 if count else None,
    }


def _arrival(now, *, pending=0) -> dict:
    return {
        "status": "asked" if pending else "quiet",
        "pending": [
            {"seat": "DEMO-seat-remote", "asked_at": _utc_iso(now - 300), "age_seconds": 300.0}
        ][:pending],
        "pending_count": pending,
        "expired_by_cutoff": 0,
        "pending_window_seconds": 900,
        "total_requests": 11,
        "tokens_available": False,
        "tokens_note": "DEMO: session tokens are not shown here",
        "source": "DEMO session_tokens.db",
        "age_seconds": 5.0,
    }


def _heartbeat(now, *, predates=False, age=12.0) -> dict:
    surf = lambda n: {"on_disk": n, "default_shown": "10", "widen_with": "limit"}  # noqa: E731
    return {
        "version": "2.0.2-demo",
        "tools": 40,
        "source_commit": DEMO_COMMIT,
        "bridge_commit": DEMO_COMMIT,
        "service_start_time": _utc_iso(now - 186400),
        "service_uptime_seconds": 186400.0,
        "arrival_gate": True,
        "aperture_surfaces": {
            "handoffs": {
                **surf(31),
                "legacy_unconsumed": 0,
                "legacy_unconsumed_is": "DEMO",
                "note": "DEMO",
            },
            "insights": {
                **surf(1200),
                "domains": 340,
                "envelope": "DEMO",
                "note": "DEMO",
                "orders_available": ["newest", "oldest", "relevance"],
                "default_order": {"bare_browse": "newest", "query_with_a_term": "relevance"},
            },
            "lineage_breakthroughs": surf(5),
            "lineage_to_arrival": surf(9),
            "lineage_to_self": {**surf(14), "note": "DEMO"},
            "open_threads": {**surf(44), "unresolved": 4},
        },
        "gate_total_pending_all_substrates": 2,
        "gate_total_pending_claim_bearing": 1,
        "served_predates_head": predates,
        "served_predates_head_reason": (
            "HEAD is not the commit the service loaded"
            if predates
            else "service started after HEAD's commit"
        ),
        "source": "DEMO bridge heartbeat",
        "cache_ttl_seconds": 20.0,
        "age_seconds": age,
    }


def _lineage(now, *, letters=3) -> dict:
    rows = (
        ("to_arrival", "DEMO: to whoever arrives next"),
        ("breakthroughs", "DEMO: the night the harness worked"),
        ("to_self", "DEMO: a made-up letter to the line"),
    )[:letters]
    return {
        "letters": [
            {
                "bucket": b,
                "title": t,
                "date": _local(now - (i + 1) * 86400 * 3).date().isoformat(),
                "from": "DEMO seat",
                "age_seconds": (i + 1) * 86400 * 3.0,
            }
            for i, (b, t) in enumerate(rows)
        ],
        "counts": {
            "to_arrival": 1 if letters > 0 else 0,
            "breakthroughs": 1 if letters > 1 else 0,
            "to_self": 1 if letters > 2 else 0,
        },
        "total": letters,
        "source": "DEMO comms/letters",
        "age_seconds": 3 * 86400.0 if letters else None,
    }


def _otindex(now, *, age=3600.0) -> dict:
    return {
        "status": "present",
        "open_count": 44,
        "never_touched": 30,
        "touched": 14,
        "answered_elsewhere": 3,
        "duplicate_clusters": 2,
        "duplicate_cluster_members": 5,
        "cluster_method": "DEMO",
        "by_category": [
            {"name": f"DEMO category {c}", "count": n} for c, n in (("a", 20), ("b", 14), ("c", 10))
        ],
        "by_month": [
            {"name": m, "count": n} for m, n in (("2026-10", 12), ("2026-11", 18), ("2026-12", 14))
        ],
        "by_shape": [{"name": "DEMO shape", "count": 6}],
        "generated_at": _utc_iso(now - age),
        "age_seconds": age,
        "stale_after_days": 7,
        "counts_reconcile": True,
        "declared_open_including_nested": 44,
        "entries_total": 52,
        "author": "DEMO index builder",
        "source": "DEMO open-threads-index/LATEST.json",
    }


def _otindex_absent(now) -> dict:
    return {
        "source": "DEMO open-threads-index/LATEST.json",
        "status": "absent",
        "reason": "no catalog has been written yet (DEMO)",
        "last_seen_source": None,
        "last_seen_at": None,
        "last_seen_age_seconds": None,
        "age_seconds": None,
    }


def _honk_counts(all_time, ledger, informational=1) -> dict:
    return {
        "all_time_unacked": all_time,
        "all_time_label": "DEMO: unacked honks that want an ack",
        "informational_unacked": informational,
        "informational_label": "DEMO: informational honks, counted apart",
        "ledger_open": ledger,
        "ledger_label": "DEMO: open honk signals in the ledger",
        "ledger_since": "2026-09-07",
    }


def _hq_panel(now, *, running=True) -> dict:
    return {
        "running": running,
        "pid": 51234 if running else None,
        "started_at": _utc_iso(now - 5400) if running else None,
        "age_seconds": 5400 if running else None,
        "transcript_bytes": 48211 if running else 0,
        "seq": 812 if running else 0,
        "over_24h": False,
        "listening": False,
        "chat_db_readable": True,
        "checked_at": _utc_iso(now - 120),
        "truncated_before": 0,
        "last_exit": None,
    }


def hq_panel_stopped(now: float | None = None) -> dict:
    """The snapshot's hq_panel when the harness's HQ switch is off."""
    now = time.time() if now is None else float(now)
    return _hq_panel(now, running=False)


def _running(now, *, agree=True, reachable=True) -> dict:
    disk = DEMO_COMMIT if agree else DEMO_COMMIT_OTHER
    verdict = (
        ["The console, the Stack and the disk agree (DEMO)."]
        if agree
        else ["The disk holds a newer commit than the console loaded (DEMO)."]
    )
    if not reachable:
        verdict = ["Cannot tell what the Stack serves: the bridge did not answer (DEMO)."]
    return {
        "console": {
            "commit": DEMO_COMMIT[:7],
            "dirty_at_load": False,
            "code_loaded": stack_moment(now - 186000),
            "process_started": stack_moment(now - 186010),
            "process_started_reason": None,
        },
        "stack": {
            "reachable": reachable,
            "commit": DEMO_COMMIT[:7] if reachable else None,
            "version": "2.0.2-demo" if reachable else None,
            "service_started": stack_moment(now - 186400) if reachable else None,
            "served_predates_head": (not agree) if reachable else None,
            "served_predates_head_reason": (
                (
                    "HEAD is not the commit the service loaded"
                    if not agree
                    else "the service started at or after HEAD's commit"
                )
                if reachable
                else None
            ),
            "heartbeat_age_seconds": 12.0 if reachable else None,
        },
        "disk": {"commit": disk[:7], "dirty": False, "reason": None},
        "agree": (agree if reachable else None),
        "complete": reachable,
        "verdict": verdict,
        "not_covered": "DEMO: the bridge's own process is not compared",
        "source": "DEMO running reader",
        "age_seconds": 1.0,
    }


def _governance(now, *, pending=2) -> dict:
    rows = [
        {
            "age_seconds": 3 * 86400 if pending > 1 else 7200,
            "filed_utc": _utc_iso(now - 3 * 86400),
            "status": "pending",
            "tool": "record_insight",
            "target": "chronicle",
            "claim_bearing": True,
        },
        {
            "age_seconds": 7200,
            "filed_utc": _utc_iso(now - 7200),
            "status": "pending",
            "tool": "handoff",
            "target": "handoffs",
            "claim_bearing": False,
        },
    ][:pending]
    queue = {
        "queue": "DEMO-connector-a",
        "status": "measured",
        "files": 9 + pending,
        "pending": pending,
        "pending_claim_bearing": sum(1 for r in rows if r["claim_bearing"]),
        "oldest_pending_age_seconds": max((r["age_seconds"] for r in rows), default=None),
        "by_status": {
            "pending": pending,
            "approved": 1,
            "committed": 7,
            "rejected": 1,
            "commit_failed": 0,
        },
        "rows": rows,
        "rows_shown": len(rows),
        "rows_truncated": False,
        "unreadable": 0,
        "over_size_cap": 0,
        "size_cap_bytes": 65536,
    }
    queue_b = {
        **queue,
        "queue": "DEMO-connector-b",
        "pending": 0,
        "pending_claim_bearing": 0,
        "oldest_pending_age_seconds": None,
        "rows": [],
        "rows_shown": 0,
        "files": 3,
        "by_status": {
            "pending": 0,
            "approved": 0,
            "committed": 3,
            "rejected": 0,
            "commit_failed": 0,
        },
    }
    return {
        "proposals": {
            "status": "measured",
            "queues": [queue, queue_b],
            "total_pending": pending,
            "total_claim_bearing": queue["pending_claim_bearing"],
            "any_unmeasured": False,
        },
        "policies": {
            "status": "measured",
            "active": [
                {
                    "id": "pol_demo_0001",
                    "title": "DEMO: a made-up standing policy",
                    "set_date": "2026-09-01",
                    "versions": 1,
                },
                {
                    "id": "pol_demo_0002",
                    "title": "DEMO: a second made-up policy",
                    "set_date": "2026-11-30",
                    "versions": 2,
                },
            ],
            "active_count": 2,
            "retired_count": 0,
        },
        "source": "DEMO proposal queues and policy registry",
        "age_seconds": 2.0,
    }


def _governance_absent() -> dict:
    return {
        "proposals": {"status": "absent", "reason": "no proposal queues under the Stack's root"},
        "policies": {"status": "absent", "reason": "no policy registry under the Stack's root"},
        "source": "DEMO proposal queues and policy registry",
        "age_seconds": 2.0,
    }


def _seats(now) -> dict:
    names = (
        ("DEMO-seat-one", True),
        ("DEMO-seat-two", True),
        ("DEMO-seat-three", False),
        ("DEMO-remote-connector", True),
    )
    return {
        "source": "DEMO seat registry",
        "status": "measured",
        "seats": [
            {
                "name": n,
                "enabled": e,
                "scope": ["read", "write"] if e else ["read"],
                "last_seen": None,
            }
            for n, e in names
        ],
        "count": len(names),
        "enabled_count": sum(1 for _, e in names if e),
        "seats_truncated": False,
        "last_seen_note": "DEMO: the registry records no last-seen time",
        "age_seconds": 3.0,
    }


def _seats_absent() -> dict:
    return {
        "source": "DEMO seat registry",
        "status": "absent",
        "reason": "no seat registry under the Stack's root",
        "age_seconds": None,
    }


# ── the states ───────────────────────────────────────────────────────────────


def snapshot(state: str, now: float | None = None, header: str = "long") -> dict:
    """One made-up snapshot, keys in the console's order."""
    if state not in STATES:
        raise ValueError(f"unknown state {state!r}; one of {STATES}")
    now = time.time() if now is None else float(now)
    build = {
        "healthy": _healthy,
        "stale": _stale,
        "down": _down,
        "unknown": _unknown,
        "empty": _empty,
    }[state]
    snap = build(now)
    if header not in HEADER_VARIANTS:
        raise ValueError(f"unknown header variant {header!r}; one of {HEADER_VARIANTS}")
    if header == "short":
        _shorten(snap)
    return {k: snap[k] for k in SNAPSHOT_KEYS}


def _shorten(snap: dict) -> None:
    """The short header variant: typical-length strings where the long ones were."""
    if snap.get("bridge_heartbeat"):
        snap["bridge_heartbeat"]["version"] = "2.0.2"
    if snap.get("running") and snap["running"].get("stack", {}).get("version"):
        snap["running"]["stack"]["version"] = "2.0.2"
    if snap.get("hq_panel"):
        snap["hq_panel"]["listening"] = True
    g = snap.get("guardian")
    if g and g.get("issues"):
        g["issues"] = ["DEMO: open port"][: len(g["issues"])]
        g["issue_count"] = len(g["issues"])


def _base(now: float) -> dict:
    ok = {}
    return {
        "timestamp": now,
        "connectivity": _connectivity(ok, now=now, overall="ok"),
        "halts_count": 1,
        "decisions_count": 3,
        "unacked_honks": 0,
        "unacked_signals": _signals(now),
        "listener_stale": False,
        "latest": _latest(now),
        "feed": _feed(now),
        "service_telemetry": _telemetry(ok),
        "watchman": _watchman(now),
        "spiral": _spiral(now),
        "self_model": _self_model(now),
        "guardian": _guardian(now),
        "open_threads": _open_threads(now),
        "arrival_gate": _arrival(now),
        "bridge_heartbeat": _heartbeat(now),
        "lineage": _lineage(now),
        "open_threads_index": _otindex(now),
        "honk_counts": _honk_counts(0, 0),
        "hq_panel": _hq_panel(now),
        "halts_open": 0,
        "halts_open_source": "the signal ledger (DEMO)",
        "stack_time": stack_moment(now),
        "running": _running(now),
        "schema_version": 3,
        "governance": _governance(now),
        "seats": _seats(now),
    }


def _healthy(now: float) -> dict:
    return _base(now)


def _stale(now: float) -> dict:
    s = _base(now)
    statuses = {"tunnel": "degraded", "watchman": "stale"}
    s["connectivity"] = _connectivity(statuses, now=now, overall="degraded")
    s["service_telemetry"] = _telemetry(statuses)
    stale_counts = dict.fromkeys(SIGNAL_SOURCES, 0)
    stale_counts.update({"thread": 3, "proposal": 1})
    by = dict.fromkeys(SIGNAL_SOURCES, 0)
    by.update({"thread": 5, "proposal": 2, "watchman": 1})
    s["unacked_signals"] = _signals(
        now, by_source=by, stale=stale_counts, partial=True, degraded=("watchman",)
    )
    s["watchman"] = _watchman(now, last_age=5 * 3600.0, status="quiet", ceiling="attend")
    s["self_model"] = _self_model(now, stale=True, age=20 * 86400.0)
    s["spiral"] = _spiral(now, age=4 * 3600.0)
    s["bridge_heartbeat"] = _heartbeat(now, predates=True, age=600.0)
    s["open_threads_index"] = _otindex(now, age=9 * 86400.0)
    s["running"] = _running(now, agree=False)
    s["governance"] = _governance(now, pending=2)
    s["honk_counts"] = _honk_counts(1, 1)
    s["unacked_honks"] = 1
    return s


def _down(now: float) -> dict:
    s = _base(now)
    statuses = {"sse": "down", "bridge": "down", "tunnel": "down", "edge": "down", "watchman": "ok"}
    s["connectivity"] = _connectivity(statuses, now=now, overall="down")
    s["service_telemetry"] = _telemetry(statuses)
    s["halts_count"] = 2
    s["halts_open"] = 1
    s["unacked_honks"] = 3
    s["honk_counts"] = _honk_counts(3, 2)
    by = dict.fromkeys(SIGNAL_SOURCES, 0)
    by.update({"halt": 1, "honk": 2, "guardian": 1})
    s["unacked_signals"] = _signals(now, by_source=by)
    s["latest"] = _latest(now, honk_level="sharp")
    s["latest"]["halt"]["timestamp"] = _utc_iso(now - 600)
    s["feed"] = _feed(
        now,
        extra=(
            (1, "ERROR", "DEMO bridge health check failed"),
            (3, "HALT", "DEMO halt note filed"),
            (4, "HONK", "DEMO honk · sharp · repeated-mistake"),
        ),
    )
    # The file is there and broken: a fault the server reports (malformed:...).
    s["guardian"] = _guardian(
        now,
        score=41,
        issues=("DEMO: a listener on every interface", "DEMO: an unexpected port"),
        expected="malformed:lan_ports is not a list of port numbers",
    )
    s["bridge_heartbeat"] = None
    s["running"] = _running(now, reachable=False)
    s["arrival_gate"] = _arrival(now, pending=1)
    s["watchman"] = _watchman(now, last_age=600.0, status="active", ceiling="urgent")
    return s


def _unknown(now: float) -> dict:
    s = _base(now)
    statuses = {name: "unknown" for name, _k, _l in ENDPOINTS}
    s["connectivity"] = _connectivity(statuses, now=now, overall="unknown")
    s["service_telemetry"] = _telemetry(statuses)
    s["unacked_signals"] = _signals_unmeasured(now)
    s["unacked_honks"] = None
    s["honk_counts"] = _honk_counts(None, None, informational=None)
    s["halts_open"] = None
    s["halts_open_source"] = "not measured: DEMO the ledger could not be read"
    s["latest"] = _latest_none()
    s["feed"] = []
    s["watchman"] = {
        "sweeps": [],
        "malformed_skipped": 0,
        "summary": {
            "last_sweep_age_seconds": None,
            "status": "unknown",
            "surfaces_watched": None,
            "flagged_trend": None,
        },
    }
    for key in (
        "spiral",
        "self_model",
        "guardian",
        "open_threads",
        "arrival_gate",
        "bridge_heartbeat",
        "lineage",
        "open_threads_index",
        "hq_panel",
        "running",
        "governance",
        "seats",
    ):
        s[key] = None
    s["stack_time"] = {
        "local_iso": None,
        "plain": None,
        "zone": None,
        "utc_iso": None,
        "unavailable": "DEMO: the clock could not be read",
    }
    return s


def _empty(now: float) -> dict:
    s = _base(now)
    s["halts_count"] = 0
    s["decisions_count"] = 0
    s["latest"] = _latest_none()
    s["feed"] = []
    s["watchman"] = _watchman(now, sweeps=0, status="unknown")
    s["spiral"] = _spiral(now, phase="INITIALIZATION", tools=0)
    s["self_model"] = {
        "entries": [],
        "stale": False,
        "stale_after_days": 14,
        "source": "DEMO self_model.json",
        "age_seconds": None,
    }
    s["open_threads"] = _open_threads(now, count=0)
    s["lineage"] = _lineage(now, letters=0)
    s["open_threads_index"] = _otindex_absent(now)
    # No expected-listeners file yet: an unknown, not a fault (the real
    # reader's "absent").
    s["guardian"] = _guardian(now, expected="absent")
    s["governance"] = _governance_absent()
    s["seats"] = _seats_absent()
    s["hq_panel"] = _hq_panel(now, running=False)
    s["honk_counts"] = _honk_counts(0, 0, informational=0)
    return s


# ── the HQ status route and the terminal stream (both made up) ───────────────


def hq_status(
    state: str, now: float | None = None, *, hq_running: bool = True, header: str = "long"
) -> dict:
    """GET /hq/status: the panel status plus comms, push and the owner's name.
    The owner is the neutral words a Stack with no owner name uses."""
    now = time.time() if now is None else float(now)
    st = _hq_panel(now, running=hq_running)
    st.update(
        {
            "seq_changed_at": _utc_iso(now - 25) if hq_running else None,
            "seq_idle_seconds": 25.0 if hq_running else None,
            "last_input_at": _utc_iso(now - 60) if hq_running else None,
            "listening": False,
            "comms": None
            if state == "unknown"
            else {
                "spool_ok": state != "down",
                "spool_age_s": 12 if state != "stale" else 4000,
                "spool_stale": state == "stale",
                "inbound_readable": True,
                "last_inbound_at": _utc_iso(now - 3 * 3600),
                "last_inbound_age_s": 3 * 3600,
            },
            "push": None
            if state == "unknown"
            else {
                "listening": False,
                "reason": "DEMO: the push link is not part of the preview",
                "last_tick_at": _utc_iso(now - 10),
                "sources": {},
                "blind": [],
                "nonce_file_ok": False,
                "inbound": "hold",
                "batches_handed": 0,
                "last_handed_at": None,
                "events_waiting": 0,
                "min_interval_s": 900,
                "last_error": None,
            },
            "owner": "the owner of this Stack",
        }
    )
    if header == "short":
        st["listening"] = True
        if st.get("push"):
            st["push"].update({"listening": True, "reason": None, "inbound": "accept"})
    return st


DEMO_TERMINAL_TEXT = (
    "\x1b[2m[DEMO terminal: the preview harness has no HQ session behind it]\x1b[0m\r\n"
    "\r\n"
    "  \x1b[38;5;141m†⟡†\x1b[0m  DEMO HQ\r\n"
    "\r\n"
    "  > read the made-up snapshot\r\n"
    "    28 keys, schema 3 (DEMO)\r\n"
    "  > nothing here runs; typing is refused by the harness\r\n"
    "\r\n"
    "\x1b[2m  DEMO prompt ❯\x1b[0m "
)


# ── the explorer's three routes (made up, in the form row() and opened() build) ──

_EXPLORER_ITEMS = (
    # (minutes ago, kind, layer, label, seat, first line, more text)
    (
        5,
        "entry",
        "hypothesis",
        "demo,console-preview",
        "DEMO seat a",
        "DEMO: the observatory layout reads well at 1440 wide.",
        "DEMO: a second paragraph of made-up text.",
    ),
    (
        40,
        "entry",
        "ground_truth",
        "demo,harness,receipt",
        "DEMO seat b",
        "DEMO: the preview harness served 28 keys, schema 3.",
        "",
    ),
    (95, "lived", "ground_truth", "lived,demo", None, None, None),
    (
        180,
        "entry",
        "open_thread",
        "demo,mesh",
        "DEMO seat a",
        "DEMO: should the mesh view show model placement when the payload has none?",
        "",
    ),
    (300, "protected", None, "demo,protected", None, None, None),
    (
        720,
        "entry",
        "hypothesis",
        "demo,motion",
        "DEMO seat c",
        "DEMO: edges stay still unless an event on that edge is observed. " + "DEMO filler. " * 12,
        "DEMO: more made-up text.",
    ),
)


def _demo_claim_id(i: int) -> str:
    return f"{i:02x}" * 32  # 64 hex characters, made up


def _explorer_time(ts: float) -> dict:
    m = stack_moment(ts)
    return {"local": m["local_iso"], "plain": m["plain"], "zone": m["zone"]}


def _explorer_row(i: int, now: float) -> dict:
    minutes, kind, layer, label, seat, first, _more = _EXPLORER_ITEMS[i]
    t = _explorer_time(now - minutes * 60)
    if kind == "lived":
        return {
            "kind": "lived",
            "time": t,
            "layer": layer,
            "label": label,
            "notice": "DEMO: a lived entry shows its time, layer and label only",
        }
    if kind == "protected":
        return {
            "kind": "protected",
            "time": t,
            "label": label,
            "notice": "DEMO: a protected record shows its notice only",
        }
    return {
        "kind": "entry",
        "id": _demo_claim_id(i + 1),
        "time": t,
        "layer": layer,
        "label": label,
        "seat": seat,
        "replaced": i == 3,
        "retired": False,
        "redacted": False,
        "first_line": first[:160],
        "first_line_cut": len(first) > 160 or bool(_more),
    }


def explorer_list(params: dict, now: float | None = None) -> dict:
    now = time.time() if now is None else float(now)
    q = (params.get("q") or "").strip().lower()
    rows = [_explorer_row(i, now) for i in range(len(_EXPLORER_ITEMS))]
    if q:
        rows = [
            r
            for r in rows
            if q in (r.get("label") or "") or q in (r.get("first_line") or "").lower()
        ]
    return {
        "as_of": stack_moment(now),
        "order": "relevance" if q else "newest",
        "rows": rows,
        "coverage": {
            "total_matched": len(rows),
            "returned": len(rows),
            "page": 1,
            "size": 50,
            "truncated": False,
            "next_page": None,
            "partial_reasons": [],
            "scope": {
                "note": None if rows else "an empty result is a measurement of these stores only"
            },
            "notes": ["DEMO: made-up entries served by the preview harness"],
        },
    }


def explorer_entry(params: dict, now: float | None = None) -> dict | None:
    now = time.time() if now is None else float(now)
    cid = (params.get("id") or "").strip().lower()
    for i in range(len(_EXPLORER_ITEMS)):
        if _demo_claim_id(i + 1) != cid:
            continue
        minutes, kind, layer, label, seat, first, more = _EXPLORER_ITEMS[i]
        text = first + ("\n\n" + more if more else "")
        entry = {
            "kind": "entry",
            "id": cid,
            "time": _explorer_time(now - minutes * 60),
            "layer": layer,
            "label": label,
            "seat": seat,
            "vantage": "DEMO vantage",
            "intensity": 0.6,
            "content_chars": len(text),
            "cut": None,
            "receipts": [
                {
                    "kind": "file",
                    "ref": "DEMO/receipt.txt",
                    "status": "verified",
                    "note": "DEMO receipt",
                }
            ],
            "chain": {"replaced": [], "replaced_by": None},
            "replaced": False,
            "retired": False,
            "redacted": False,
            "content": text,
        }
        # The first item's read is partial (a coverage note the real route
        # passes on from the recall envelope), so the reader's "partial read"
        # line is drawn in the preview.
        reasons = ["DEMO: one chronicle store could not be read"] if i == 0 else []
        return {"as_of": stack_moment(now), "entry": entry, "partial_reasons": reasons, "notes": []}
    return None
