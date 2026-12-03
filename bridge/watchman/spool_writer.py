#!/usr/bin/env python3
"""
Sovereign Stack — Watchman spool writer.

Appends sweep envelopes to <root>/watchman/spool.jsonl and renders
<root>/watchman/latest.md for the next booting seat.

The spool is machine-local WORKING MEMORY — helix-side of the two-layer
boundary. It is NOT the Stack record and nothing here writes to the Stack.
Durable findings travel only when the HQ seat reads the spool and lands them
with receipts. Escalation ceiling: an 'urgent' line in this spool. The
watchman never texts Anthony — his phone is an HQ-and-him channel only.

Envelope honesty rules (the fail-open class is the one we hunt):
  - surfaces_watched lists ALL FIVE surfaces every sweep, each with ok/error.
    A surface that could not be read is REPORTED, never silently omitted, and
    contributes a mechanical 'attend' line about the surface itself.
  - counts state items_seen / items_previewed / items_metadata_only with
    per-reason breakdown, so a partial view can never read as a full one.
  - grok_invoked is TRUE only when a process actually spawned; grok_process_state
    separates {spawned, spawn-failed, not-attempted} so a reader auditing spend
    from the spool alone cannot miscount.
  - an unparseable Grok reply is recorded as 'grok-reply-unparseable' with the
    raw kept in a quarantine file — never silently dropped.
  - reply_coverage states expected/answered/omitted/extra/duplicated and the
    arithmetic behind them, and every omitted, extra or duplicated item raises
    its own 'attend' line HERE so severity_ceiling reflects it. A reply that
    does not cover the digest is 'parsed-partial'; one that covers it but
    judges an item twice is 'parsed-with-anomalies'. Only an exact cover is
    'parsed'.
  - the instrument reports its own blindness: N consecutive sweeps in which
    every preview attempt failed sanitization raise an 'urgent' line.
  - a sweep that raised AFTER collection is recorded with sweep_error and its
    own 'attend' line; its high-water mark was not advanced, so the filesystem
    deltas re-fire next sweep (comms does not — see the README residual).
"""

import json
from datetime import datetime, timezone
from pathlib import Path


def _owner_words() -> tuple[str, str, str]:
    """(who, possessive, object) for the latest.md text, from the Stack's one
    reader (sovereign_stack.owner; the owner-everywhere build, 2026-12-01).
    The watchman runs as its own process, so the import is guarded: with no
    Stack importable, or no owner set, the reader's own neutral words. Never
    raises. TEXT ONLY."""
    try:
        from sovereign_stack.owner import read_owner

        o = read_owner()
        return o.who(), o.possessive, o.object
    except Exception:  # noqa: BLE001 - any failure reads as "no owner set"
        return "the owner of this Stack", "their", "them"

SEVERITIES = ("info", "attend", "urgent")


def _now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _local_stamp():
    # Rendered for the human/next seat in the machine's local time (Eastern on
    # HQ), with UTC alongside so the stamp travels unambiguously.
    now = datetime.now().astimezone()
    return now.strftime("%Y-%m-%d %H:%M %Z")


def mechanical_lines(envelope):
    """Attend/urgent lines the MECHANICAL tier owns (no Grok involved).

    Every one of these is about the INSTRUMENT, not the traffic. They are
    derived here rather than set by the caller because severity_ceiling reads
    this function, and write_sweep recomputes it — a caller-set list would be
    clobbered and the ceiling would understate, which is the exact failure
    these lines exist to prevent.
    """
    lines = []
    # Surface errors come from the envelope's own mechanically-named list when
    # it exists. Walking the SANITIZED surfaces block instead would lose every
    # one of these the moment that block collapses under a dead redactor — a
    # fail-open in the reporting path. The walk stays as a fallback for older
    # envelopes, and skips anything that is not dict-shaped.
    entries = envelope.get("surface_errors")
    if entries is None:
        entries = [
            {"surface": name, "error": info.get("error", "unknown error")}
            for name, info in (envelope.get("surfaces") or {}).items()
            if isinstance(info, dict) and not info.get("ok", False)
        ]
    for entry in entries:
        lines.append(
            {
                "severity": "attend",
                "ref": f"surface:{entry.get('surface')}",
                "reason": (
                    "surface could not be read: "
                    f"{entry.get('error') or 'unknown error'}"
                ),
                "source": "mechanical",
            }
        )

    # A sweep that failed after collection. The high-water mark was NOT
    # advanced, so the filesystem deltas re-fire; the reader must be told that
    # this envelope is a partial view of a sweep that did not finish.
    if envelope.get("sweep_error"):
        lines.append(
            {
                "severity": "attend",
                "ref": "sweep:partial-failure",
                "reason": (
                    "the sweep raised after collection and did not finish: "
                    f"{envelope['sweep_error']}. The high-water mark was NOT "
                    "advanced, so filesystem deltas re-fire next sweep "
                    "(at-least-once). Comms messages are NOT covered — they "
                    "were already marked read server-side during collection."
                ),
                "source": "mechanical",
                "flagged_for_richer_review": True,
            }
        )

    # The eyes policy file itself. Anything other than a clean load is an
    # instrument condition the reader must be told about — the old loader
    # coerced malformed config silently and still reported 'loaded'.
    policy_state = envelope.get("policy_state")
    if policy_state and policy_state != "loaded":
        detail = {
            "builtin-fallback": (
                "eyes policy file absent; using compiled-in seeds (identical to "
                "the shipped file, so nothing widened)"
            ),
            "floor-fallback": (
                "eyes policy file present but INVALID (schema check failed); the "
                "eyes are CLOSED — metadata-only for every item this sweep"
            ),
        }.get(policy_state, f"eyes policy in state {policy_state!r}")
        lines.append(
            {
                "severity": "attend",
                "ref": f"policy:{envelope.get('policy_path') or 'eyes_policy.json'}",
                "reason": detail,
                "source": "mechanical",
                "flagged_for_richer_review": policy_state == "floor-fallback",
            }
        )

    # The mind resting is the spend loop broken — say so, urgently.
    mind = envelope.get("mind") or {}
    if mind.get("resting"):
        lines.append(
            {
                "severity": "urgent",
                "ref": "instrument:mind",
                "reason": (
                    f"THE MIND IS RESTING: {mind['failure_streak']} consecutive "
                    f"spawned-but-unsaved grok failure(s) (threshold "
                    f"{mind['threshold']}) — the spend loop is broken, grok is "
                    f"not being invoked, and mechanical digests continue "
                    f"landing here. Repair the grok phase (check the "
                    f"quarantine files), then run watchman_sweep.py "
                    f"--reset-mind."
                ),
                "source": "mechanical",
                "flagged_for_richer_review": True,
            }
        )

    # The instrument reporting its own blindness.
    blind = envelope.get("blindness") or {}
    if blind.get("streak", 0) >= blind.get("threshold", 0) > 0:
        lines.append(
            {
                "severity": "urgent",
                "ref": "instrument:sanitizer",
                "reason": (
                    f"THE WATCHMAN IS BLIND: {blind['streak']} consecutive sweep(s) "
                    f"in which every preview attempt failed sanitization "
                    f"(threshold {blind['threshold']}). Bodies are being withheld "
                    f"because the redactor cannot run, not because the policy "
                    f"denied them. Check node ($WATCHMAN_NODE_BIN) and "
                    f"$T2HELIX_ROOT/lib/secrets.js."
                ),
                "source": "mechanical",
                "flagged_for_richer_review": True,
            }
        )

    # A cosmic-cli process that never spawned is not an invocation.
    if envelope.get("grok_process_state") == "spawn-failed":
        lines.append(
            {
                "severity": "attend",
                "ref": "grok:spawn",
                "reason": (
                    "cosmic-cli never spawned, so no judgment was made and no "
                    "xAI spend occurred: "
                    f"{envelope.get('grok_spawn_error', 'unknown spawn error')}"
                ),
                "source": "mechanical",
                "flagged_for_richer_review": True,
            }
        )

    # Reply coverage: the directive commands that every digest item appear
    # exactly once. An omission used to be visible only by eyeballing which
    # items lacked a 'grok:' sub-line — visible by eye, absent by field.
    coverage = envelope.get("reply_coverage") or {}
    for miss in coverage.get("omitted_refs") or []:
        lines.append(
            {
                "severity": "attend",
                "ref": miss.get("ref") or miss.get("digest_id"),
                "digest_id": miss.get("digest_id"),
                "reason": (
                    "grok-omitted: this digest item was handed to the mind and "
                    "came back unjudged, so nothing about it has been assessed"
                ),
                "source": "grok-omitted",
                "flagged_for_richer_review": True,
            }
        )
    for extra in coverage.get("extra_refs") or []:
        lines.append(
            {
                "severity": "attend",
                "ref": extra.get("ref") or extra.get("digest_id") or "(unnamed)",
                "digest_id": extra.get("digest_id"),
                "reason": (
                    "grok-extra: the reply judged an item that was NOT in the "
                    "digest. Treat this judgment with skepticism — it rests on "
                    "no input this sweep provided."
                ),
                "source": "grok-extra",
                "flagged_for_richer_review": True,
            }
        )
    for dup in coverage.get("duplicated_refs") or []:
        lines.append(
            {
                "severity": "attend",
                "ref": dup.get("ref") or dup.get("digest_id"),
                "digest_id": dup.get("digest_id"),
                "reason": (
                    f"grok-duplicate: judged {dup.get('times')} times; the "
                    f"directive requires exactly once. The reply is recorded as "
                    f"'parsed-with-anomalies' — its judgments are present but "
                    f"its accounting does not match the digest"
                ),
                "source": "grok-duplicate",
                "flagged_for_richer_review": True,
            }
        )
    return lines


def severity_ceiling(envelope):
    """Highest severity present across mechanical lines and Grok's items."""
    seen = set()
    for line in mechanical_lines(envelope):
        seen.add(line["severity"])
    reply = envelope.get("grok_reply") or {}
    for item in reply.get("items", []) if isinstance(reply, dict) else []:
        sev = item.get("severity")
        if sev in SEVERITIES:
            seen.add(sev)
    for sev in reversed(SEVERITIES):
        if sev in seen:
            return sev
    return None


def write_sweep(root, envelope, *, dry_run=False):
    """Append the envelope to the spool and re-render latest.md.

    Returns the path of the spool file. The append is a single JSON line; the
    render is a full rewrite of latest.md (it is a view, not a record).
    Enriches the CALLER's envelope in place (mechanical_lines, severity_ceiling,
    spooled_at) so what the caller reports matches what was spooled.

    A DRY RUN writes to dry-run-only files. The production spool and render are
    the live record a booting seat reads; a rehearsal must not append to them
    and must not overwrite latest.md with a sweep that judged nothing.
    """
    watch_dir = Path(root) / "watchman"
    watch_dir.mkdir(parents=True, exist_ok=True)
    envelope.setdefault("spooled_at", _now_iso())
    envelope["mechanical_lines"] = mechanical_lines(envelope)
    envelope["severity_ceiling"] = severity_ceiling(envelope)

    spool_name = "dry-run-spool.jsonl" if dry_run else "spool.jsonl"
    render_name = "latest.dry-run.md" if dry_run else "latest.md"
    spool_path = watch_dir / spool_name
    with open(spool_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(envelope, ensure_ascii=False, default=str) + "\n")

    (watch_dir / render_name).write_text(render_latest(envelope), encoding="utf-8")
    return spool_path


def render_latest(envelope):
    """Render the most recent sweep for the next booting seat."""
    surfaces = envelope.get("surfaces") or {}
    counts = envelope.get("counts") or {}
    meta_only = counts.get("items_metadata_only") or {}
    reply = (
        envelope.get("grok_reply")
        if isinstance(envelope.get("grok_reply"), dict)
        else None
    )
    ceiling = envelope.get("severity_ceiling")

    lines = []
    lines.append("# Watchman — latest sweep")
    lines.append("")
    lines.append(
        f"Sweep `{envelope.get('sweep_id', '?')}` at {_local_stamp()} "
        f"(UTC {envelope.get('finished_at', envelope.get('started_at', '?'))})"
        + ("  **[DRY RUN]**" if envelope.get("dry_run") else "")
    )
    lines.append("")
    if ceiling:
        lines.append(f"**Severity ceiling this sweep: {ceiling.upper()}**")
    else:
        lines.append("Severity ceiling this sweep: none (quiet)")
    lines.append("")
    who, possessive, obj = _owner_words()
    lines.append(
        "The watchman notices, classifies, proposes. It never enacts, never "
        f"texts {who} ({possessive} phone is an HQ-and-{obj} channel), never writes the "
        "Stack chronicle. An 'urgent' line here is the escalation ceiling — "
        "the HQ seat relays."
    )
    lines.append("")

    lines.append("## Surfaces watched")
    lines.append("")
    lines.append("| surface | ok | detail |")
    lines.append("|---|---|---|")
    for name, info in surfaces.items():
        if not isinstance(info, dict):
            # The surfaces block is sanitized like any other metadata, so a
            # dead redactor collapses it to a pair-omitted counter. Render what
            # is there and say so rather than crashing the whole render.
            lines.append(f"| {name} | ? | (unsanitizable: {info}) |")
            continue
        ok = "yes" if info.get("ok") else "**NO**"
        detail = info.get("error") or info.get("note") or ""
        lines.append(f"| {name} | {ok} | {detail} |")
    lines.append("")

    lines.append("## Coverage + confidence envelope")
    lines.append("")
    lines.append(f"- items_seen: {counts.get('items_seen', 0)}")
    lines.append(f"- items_previewed (sanitized): {counts.get('items_previewed', 0)}")
    lines.append(
        "- items_metadata_only: "
        + (", ".join(f"{k}={v}" for k, v in meta_only.items() if v) or "0")
    )
    lines.append(f"- eyes policy: {envelope.get('policy_state', '?')}")
    if envelope.get("surfaces_sanitized") is False:
        lines.append(
            "- surfaces block: **NOT sanitized** — the redactor could not clean "
            "it, so its strings were withheld rather than shown"
        )
    lines.append(f"- grok_invoked: {envelope.get('grok_invoked', False)}")
    lines.append(
        f"- grok_process_state: {envelope.get('grok_process_state', 'not-attempted')}"
    )
    lines.append(
        f"- grok_reply_state: {envelope.get('grok_reply_state', 'not-invoked')}"
    )
    coverage = envelope.get("reply_coverage")
    if coverage:
        lines.append(
            f"- reply_coverage: expected={coverage.get('expected')} "
            f"answered={coverage.get('answered')} "
            f"omitted={coverage.get('omitted')} extra={coverage.get('extra')} "
            f"duplicated={coverage.get('duplicated')} "
            f"(reply carried {coverage.get('reply_items')} item(s): "
            f"{coverage.get('judgments')} matched + {coverage.get('extra')} extra)"
        )
    blind = envelope.get("blindness") or {}
    if blind.get("sanitizer_attempts"):
        lines.append(
            f"- sanitizer: {blind.get('sanitizer_failures')}/"
            f"{blind.get('sanitizer_attempts')} attempt(s) failed "
            f"(blind streak {blind.get('streak')}/{blind.get('threshold')})"
        )
    if envelope.get("quarantine_file"):
        lines.append(f"- quarantined raw reply: `{envelope['quarantine_file']}`")
    lines.append("")

    mech = envelope.get("mechanical_lines") or []
    if mech:
        lines.append("## Mechanical attention lines (instrument, not traffic)")
        lines.append("")
        for m in mech:
            flag = (
                " · flagged for richer review"
                if m.get("flagged_for_richer_review")
                else ""
            )
            source = f" ({m['source']})" if m.get("source") else ""
            lines.append(
                f"- [{m['severity'].upper()}]{source} {m['ref']}: {m['reason']}{flag}"
            )
        lines.append("")

    items = envelope.get("items") or []
    if items:
        lines.append("## Delta items")
        lines.append("")
        # KEYED ON digest_id ONLY (H5, the render-side twin of the coverage
        # rule). `ref` is attacker-derived, so keying on it let a reply attach a
        # judgment to an item it never named — and the render was the surface a
        # human actually reads. An item Grok omitted now renders as omitted,
        # never with someone else's judgment borrowed onto it.
        reply_by_key = {}
        if reply:
            for it in reply.get("items", []) if isinstance(reply, dict) else []:
                if not isinstance(it, dict):
                    continue
                if it.get("digest_id"):
                    reply_by_key.setdefault(it["digest_id"], it)
        for item in items:
            ref = item.get("ref", "?")
            head = (
                f"- `{ref}` ({item.get('digest_id', '?')}) "
                f"[{item.get('change', '?')}] "
                f"size={item.get('size', '?')} risk={item.get('risk_level') or '-'} "
                f"preview={item.get('preview_state', '?')}"
            )
            lines.append(head)
            judged = reply_by_key.get(item.get("digest_id"))
            if judged:
                flag = (
                    " · flagged for richer review"
                    if judged.get("flagged_for_richer_review")
                    else ""
                )
                lines.append(
                    f"  - grok: [{judged.get('severity', '?')}] "
                    f"{judged.get('reason', '')}{flag}"
                )
                if judged.get("confidence_basis"):
                    lines.append(f"  - confidence basis: {judged['confidence_basis']}")
            elif reply is not None:
                lines.append("  - grok: **UNJUDGED (grok-omitted)** — no assessment")
        lines.append("")

    if reply:
        obs = reply.get("observation") or {}
        prop = reply.get("proposal") or {}
        lines.append("## Grok — OBSERVATION")
        lines.append("")
        lines.append(str(obs.get("summary", "")).strip() or "(none)")
        for a in obs.get("anomalies", []) or []:
            lines.append(f"- {a}")
        lines.append("")
        lines.append("## Grok — PROPOSAL (proposals only; nothing here is enacted)")
        lines.append("")
        lines.append(str(prop.get("summary", "")).strip() or "(none)")
        for a in prop.get("actions_proposed", []) or []:
            lines.append(f"- {a}")
        lines.append("")

    lines.append("---")
    lines.append(
        "*This spool is machine-local working memory (helix-side of the "
        "two-layer boundary), not the Stack record. Durable findings are HQ's "
        "to land, with receipts.*"
    )
    lines.append("")
    return "\n".join(lines)
