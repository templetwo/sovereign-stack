"""Scoped session tokens for the Sovereign Bridge — Phase 1 of The Door That Asks.

Spec: consent-gated arrival, DRAFT v1.0 (2026-07-01, claude-fable-5 web seat,
relayed by Anthony), implemented with the four HQ review corrections:
scope-map fixes, default-deny on non-/api/call routes, house 401/403
semantics, SQLite for atomic one-time state transitions.

Design invariants (spec §10):
  * Plaintext tokens exist in exactly one HTTP response / one stdout. The
    store holds sha256 hashes only. Nothing here logs plaintext.
  * No session token, at any scope, can mint/revoke tokens, call set_policy,
    or touch the protected drawer (reads included).
  * The master bridge token's semantics are untouched — resolution of the
    master token never reaches this module.

Storage is SQLite (not the house JSON-file pattern) deliberately: the
exactly-once token release in Phase 2 and use_count increments here need
atomic transactions that a JSON file cannot give under concurrent polls.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Under the Stack's root (SOVEREIGN_ROOT when set and not empty, else
# ~/.sovereign), read once at import (paths-follow-the-root build, 2026-12-02).
DB_PATH = Path(os.environ.get("SOVEREIGN_ROOT") or (Path.home() / ".sovereign")) / "bridge" / "session_tokens.db"

TOKEN_PREFIX = "svs_"
TTL_MIN_HOURS = 1
TTL_MAX_HOURS = 24
TTL_DEFAULT_HOURS = 12

# ── Scope model (spec §6, corrected in HQ review 2026-07-01) ─────────────────
#
# Default-deny: a tool with no mapping here is refused to session tokens and
# allowed to the master token. A newly added stack tool is master-only until
# someone deliberately classifies it.
#
# Review corrections applied:
#   * check_mistakes moved write → read (it searches learnings, writes nothing)
#   * where_did_i_leave_off NOT in read — scoped seats arrive through
#     arrive_lineage. THE STATED REASON HAS CHANGED, the mapping has not.
#     The 2026-07-01 review gave it as "it consumes handoffs (side effect)",
#     and that reason no longer exists: the signature ledger (2026-08-31,
#     sovereign-stack 7bf249f + 2d698f8) made receipt additive and per-reader,
#     so reading retires nothing for anyone. Two reasons survive and are why
#     this stays out of `read`: the door still WRITES (it signs the ledger for
#     the reading seat), and it is the full boot surface, reserved to the
#     master token on purpose. Not a pending cleanup — do not "fix" it by
#     adding it to read on the strength of the dead rationale.
#   * close_session / spiral_inherit pulled out of write into a separate
#     'session' scope — they mutate global spiral state and are granted
#     deliberately, never bundled.
#
# ── 2026-09-06, AFTER THE STACK'S RETIREMENT CENSUS ─────────────────────────
#
# `ask_scribe` (read) and `reflection_ack` (write) were REMOVED. Both were
# retired on the stack the same day (sovereign_stack.server.RETIRED_TOOLS), so
# both grants had become dead entries: a scoped seat could see them enumerated
# on GET /api/tools and every call it made would be refused by the stack. A
# menu that lists what cannot be ordered is the read-side of a fail-open — it
# reports capability the surface does not have.
#
# `signals_summary` was ADDED to read. The heartbeat already carries
# `unacked_signals`, so an outside seat with a read grant could see that a
# count existed and had no tool to read what it counted. It is a read by the
# stack's own classification — sovereign_stack.signal_ledger.SIGNAL_TOOL_INTENTS
# maps it to "read" — and its two modes ('summary' counts, 'list' rows) mutate
# nothing.
#
# ⚠ `signal_ack` IS DELIBERATELY NOT HERE, IN ANY SCOPE. Acknowledging a
# signal writes to the ledger, and whether an OUTSIDE seat (an
# arrival-granted, non-seated caller) may close a Temple signal is a
# seat-permission question — Anthony's, not this module's. The local seat path
# admits it under HQ decision D1 (seat_identity.SEAT_NEVER_TOOLS) because a
# kernel-verified seat is a different actor from a bearer token. Read half
# granted, write half withheld, on purpose: do not "complete the pair".
#
# The drift itself is now guarded — tests/test_session_scope_retirement.py
# fails if any TOOL_SCOPES member is retired by the stack.
#
# ── 2026-10-10, ANTHONY'S WORD ───────────────────────────────────────────────
#
# `descend` was ADDED to read. THE DESCENT's index over the close store
# (stack, 2026-10-08): a pure read through the same supersession + protected
# filter as The Ground, and the stack's own taxonomy says intent "read"
# (sovereign_stack.descent.DESCENT_TOOL_INTENTS). Same ruling classified it
# BASE on the claude.ai connector (clients/claude_bridge/tiers.py).
#
# ── 2026-12-01, THE OWNER'S RULING R7 ────────────────────────────────────────
#
# `arrive` was ADDED to read: the front room (the foyer door). Before this a
# seat holding a scoped pass could not reach it at all, because an unmapped
# tool is master-only. What a call does, read from the stack's own code: it
# builds the foyer through the same projection as the deep door and signs no
# handoffs, records no arrival and spawns no scribe (sovereign_stack.server,
# the `arrive` branch; arrival_state.build_arrival_state is documented
# read-only). Like every tool reached through MCP, the call still moves the
# shared spiral call counter and appends one Nape observation; those are the
# same for every read tool here. Exactly this one entry was added; the
# grantable scopes did not change (tests/test_bridge_doors.py pins the map).
#
# ── 2026-12-02, VERSION 2 (the owner's ruling R4 as changed by R31) ─────────
#
# `recall_reflections` was REMOVED from read: the stack retired it that day,
# so the grant had become a dead entry, the same case as ask_scribe above.
# Nothing was added.
TOOL_SCOPES: dict[str, str] = {
    # read — orientation + recall, no side effects
    "arrive": "read",
    "arrive_lineage": "read",
    "start_here": "read",
    "my_toolkit": "read",
    "recall_insights": "read",
    "get_open_threads": "read",
    "current_policies": "read",
    "inspect_claim": "read",
    "season_review": "read",
    "signals_summary": "read",
    "descend": "read",
    "compass_check": "read",
    "check_mistakes": "read",
    "spiral_status": "read",
    # write — chronicle authorship (read is NOT implied; grant both when meant)
    "record_insight": "write",
    "record_open_thread": "write",
    "handoff": "write",
    "archive_exchange": "write",
    "spiral_reflect": "write",
    # session — global spiral-state mutation, granted deliberately
    "close_session": "session",
    "spiral_inherit": "session",
}

# `owner` (phone gate, 2026-11-02): grantable, but mapped to NO tool in
# TOOL_SCOPES on purpose, so /api/call never treats it as read or write. It is
# accepted by exactly three routes (/api/owner/inbox|nonce|decide) and, even
# there, only together with an owner key bound to the pass (owner_keys table).
GRANTABLE_SCOPES = ("read", "write", "session", "owner")

# Never grantable / never reachable by session tokens regardless of scope
# (spec §6 "never" list). These are hard-denied even if a mapping above were
# ever added by mistake — belt and suspenders.
NEVER_TOOLS = frozenset(
    {
        "set_policy",
        "designate_protected",
        "list_protected_thresholds",
        "open_protected_record",
        "decline_protected_record",
        "audit_decoupling",
    }
)


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS session_tokens (
            token_id        TEXT PRIMARY KEY,
            token_hash      TEXT UNIQUE NOT NULL,
            scope           TEXT NOT NULL,
            source_instance TEXT,
            arrival_request_id TEXT,
            label           TEXT,
            issued_at       TEXT NOT NULL,
            expires_at      TEXT NOT NULL,
            revoked_at      TEXT,
            last_used_at    TEXT,
            use_count       INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    # Phone gate (contract 2026-11-02 §2, §3, §5). Same file as the tokens so a
    # revoked pass and its key are one atomic store; created idempotently like
    # the table above.
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS owner_keys (
            key_id       TEXT PRIMARY KEY,
            pubkey_x963  BLOB NOT NULL,
            token_id     TEXT,
            arrival_rid  TEXT,
            created_at   TEXT NOT NULL,
            revoked_at   TEXT
        )
        """
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS owner_server (id INTEGER PRIMARY KEY CHECK (id = 1),"
        " server_id TEXT NOT NULL, created_at TEXT NOT NULL)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS owner_nonces (
            nonce        TEXT PRIMARY KEY,
            key_id       TEXT NOT NULL,
            item_kind    TEXT NOT NULL,
            substrate    TEXT NOT NULL,
            item_id      TEXT NOT NULL,
            payload_hash TEXT NOT NULL,
            expires      INTEGER NOT NULL,
            created_at   TEXT NOT NULL,
            consumed_at  TEXT
        )
        """
    )
    return conn


def _now() -> datetime:
    return datetime.now(timezone.utc)


def clamp_ttl(ttl_hours: int | float | None, cap_hours: int | None = None) -> int:
    """The pass length: the ask, or the default, clamped to TTL_MIN_HOURS and
    the cap. `cap_hours` is None for every pass except the edge seat's read
    pass (edge_read_pass_cap), so every other pass keeps TTL_MAX_HOURS."""
    top = TTL_MAX_HOURS if cap_hours is None else cap_hours
    if ttl_hours is None:
        return max(TTL_MIN_HOURS, min(top, TTL_DEFAULT_HOURS))
    return max(TTL_MIN_HOURS, min(top, int(ttl_hours)))


# ── THE EDGE SEAT'S READ PASS (the owner's ruling R28 A) ─────────────────────
#
# Ruled 2026-12-01: one named edge seat may hold a read-only pass of up to seven
# days; no other seat gets it. Which seat
# that is, and how long its pass may last, come from the owner's own settings
# file, owner.json in the Stack's root (SOVEREIGN_ROOT, else ~/.sovereign), key
#
#     "edge_seat_read_pass": {"source_instance": "<the seat's name>", "hours": 168}
#
# Read here and only here. NOT through sovereign_stack.owner.read_owner(), whose
# contract keeps it to text a seat reads, never a condition: this is a
# condition, so it has its own reader, and it fails NARROW: a missing, unreadable
# or malformed file or key, a seat that does not match exactly, or a grant that
# is anything but read alone, gives today's TTL_MAX_HOURS cap.
#
# EDGE_READ_PASS_MAX_HOURS: set by the owner's ruling R28 on 2026-12-01 (a week
# = 168 hours, the length October's plan 2, Task 17, asked for). It is the
# ceiling for that seat's read pass whatever the setting says; a setting above
# it is held to it, and the arrival response says so (ttl_note). HQ's ruling on
# 2026-12-02 (so the week needs no change on the edge machine): a request from
# that seat for read alone that NAMES NO LENGTH gets the setting's hours; one
# that names a shorter length gets what it asked; one that asks for anything
# beyond read is treated like every other seat (arrival_gate.create_request).
# The owner's tap shows the hours before he approves.
EDGE_READ_PASS_MAX_HOURS = 168
EDGE_READ_PASS_KEY = "edge_seat_read_pass"
_OWNER_SETTINGS_FILE = "owner.json"


def _owner_settings_path() -> Path:
    """owner.json in the Stack's root, resolved fresh (SOVEREIGN_ROOT honoured)."""
    root = os.environ.get("SOVEREIGN_ROOT")
    return (Path(root) if root else Path.home() / ".sovereign") / _OWNER_SETTINGS_FILE


def edge_read_pass_cap(
    source_instance: str | None,
    granted_scope: list[str] | None,
    requested_scope: list[str] | None = None,
) -> tuple[int | None, str | None]:
    """(cap_hours, note) for this pass, or (None, None) when it is not the
    owner's named edge seat asking for read alone. Read alone means the grant
    is exactly ["read"] AND, when the ask is given, it named nothing but read
    (an ask of read plus anything, even a scope that is then dropped, does not
    qualify). Never raises."""
    try:
        if list(granted_scope or []) != ["read"]:
            return None, None
        if any(s != "read" for s in (requested_scope or [])):
            return None, None
        if not isinstance(source_instance, str) or not source_instance.strip():
            return None, None
        path = _owner_settings_path()
        if not path.is_file():
            return None, None
        data = json.loads(path.read_text(encoding="utf-8"))
        setting = data.get(EDGE_READ_PASS_KEY) if isinstance(data, dict) else None
        if not isinstance(setting, dict):
            return None, None
        seat = setting.get("source_instance")
        hours = setting.get("hours")
        if not isinstance(seat, str) or not seat.strip():
            return None, None
        # EXACT, as stored and as sent: no stripping, no case folding (review
        # round 1, AC6, 2026-12-02). A name padded with a space, a tab or a
        # newline is a different name and gets today's rule.
        if seat != source_instance:
            return None, None
        if isinstance(hours, bool) or not isinstance(hours, int) or hours < TTL_MIN_HOURS:
            return None, None
        if hours > EDGE_READ_PASS_MAX_HOURS:
            return EDGE_READ_PASS_MAX_HOURS, (
                f"the owner's setting {EDGE_READ_PASS_KEY} asks {hours} h; a read pass for "
                f"this seat is held to {EDGE_READ_PASS_MAX_HOURS} h (the owner's ruling R28)"
            )
        return hours, None
    except Exception:  # noqa: BLE001 - a condition reader fails narrow, never open
        return None, None


def clamp_scope(requested: list[str] | None) -> list[str]:
    """Reduce to grantable scopes (behaviour per spec §4.1, unchanged). Empty → read.

    The word "silently" was removed on 2026-09-07 and its removal is the whole
    point of that commit: the reduction still happens exactly as it always did,
    and the arrival flow now REPORTS it. §4.1 mandated the reduction; the
    silence was this function's own addition, and a reduction nobody is told
    about reports success on a partial — the fail-open class this house hunts.

    Callers that must tell a seat what became of its ask use `scope_report()`.
    """
    granted = [s for s in (requested or []) if s in GRANTABLE_SCOPES]
    return granted or ["read"]


def scope_report(requested: list[str] | None) -> dict:
    """What was asked, what would be granted, and what was dropped.

    `clamp_scope` answers only the last of the three questions a caller has.
    This answers all three, so the seat and the human deciding for it read the
    same three facts off one computation.

    `defaulted` is True when the ask was EMPTY. "requested nothing, default
    read" and "requested read" are different events, and collapsing them is
    how a seat that asked for write ends up unable to tell why it did not get
    it — which is the report this endpoint owed an outside seat on 2026-09-06
    and did not deliver.
    """
    asked = list(requested or [])
    granted = clamp_scope(asked)
    dropped = [s for s in asked if s not in GRANTABLE_SCOPES]
    return {
        "requested_scope": asked,
        "granted_scope": granted,
        "dropped_scope": dropped,
        "defaulted": not asked,
    }


def mint(
    scope: list[str] | None = None,
    ttl_hours: int | None = None,
    label: str | None = None,
    source_instance: str | None = None,
    arrival_request_id: str | None = None,
    ttl_cap_hours: int | None = None,
) -> dict:
    """Create a session token. Returns the plaintext token EXACTLY ONCE —
    the caller is responsible for it never being stored or logged.

    `ttl_cap_hours` is passed only by the arrival gate, for the edge seat's
    read pass (edge_read_pass_cap); every other caller keeps TTL_MAX_HOURS."""
    granted = clamp_scope(scope)
    ttl = clamp_ttl(ttl_hours, ttl_cap_hours)
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    token_id = token_hash[:12]
    issued = _now()
    expires = issued + timedelta(hours=ttl)
    with _connect() as conn:
        conn.execute(
            "INSERT INTO session_tokens (token_id, token_hash, scope, source_instance,"
            " arrival_request_id, label, issued_at, expires_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                token_id,
                token_hash,
                json.dumps(granted),
                source_instance,
                arrival_request_id,
                label,
                issued.isoformat(),
                expires.isoformat(),
            ),
        )
    return {
        "session_token": token,  # plaintext — the one appearance
        "token_id": token_id,
        "scope": granted,
        "ttl_hours": ttl,
        "expires_at": expires.isoformat(),
    }


def resolve(token: str) -> dict:
    """Resolve a bearer that starts with TOKEN_PREFIX.

    Returns {"status": "ok", "token_id", "scope", "source_instance"} on a
    live token (and atomically stamps last_used_at / use_count), or
    {"status": "unknown" | "expired" | "revoked"}.
    """
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    now = _now()
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM session_tokens WHERE token_hash = ?", (token_hash,)
        ).fetchone()
        if row is None:
            return {"status": "unknown"}
        if row["revoked_at"]:
            return {"status": "revoked"}
        if now > datetime.fromisoformat(row["expires_at"]):
            return {"status": "expired"}
        conn.execute(
            "UPDATE session_tokens SET last_used_at = ?, use_count = use_count + 1"
            " WHERE token_id = ?",
            (now.isoformat(), row["token_id"]),
        )
        return {
            "status": "ok",
            "token_id": row["token_id"],
            "scope": json.loads(row["scope"]),
            "source_instance": row["source_instance"],
        }


def tool_allowed(tool: str, scopes: list[str]) -> bool:
    """Default-deny scope check for session tokens (spec §6)."""
    if tool in NEVER_TOOLS:
        return False
    required = TOOL_SCOPES.get(tool)
    if required is None:
        return False  # unmapped → master-only
    return required in scopes


def revoke(token_id: str | None = None, revoke_all: bool = False) -> int:
    """Revoke one token by id, or every active token. Returns count revoked."""
    now = _now().isoformat()
    with _connect() as conn:
        if revoke_all:
            cur = conn.execute(
                "UPDATE session_tokens SET revoked_at = ? WHERE revoked_at IS NULL", (now,)
            )
        elif token_id:
            cur = conn.execute(
                "UPDATE session_tokens SET revoked_at = ? WHERE token_id = ? AND revoked_at IS NULL",
                (now, token_id),
            )
        else:
            return 0
        return cur.rowcount


def list_tokens(include_dead: bool = False) -> list[dict]:
    """Active tokens (or all with include_dead). Never returns plaintext —
    plaintext is never stored, so it cannot."""
    now = _now()
    out = []
    with _connect() as conn:
        for row in conn.execute(
            "SELECT token_id, label, scope, source_instance, issued_at, expires_at,"
            " revoked_at, last_used_at, use_count FROM session_tokens ORDER BY issued_at DESC"
        ):
            alive = not row["revoked_at"] and now <= datetime.fromisoformat(row["expires_at"])
            if not alive and not include_dead:
                continue
            d = dict(row)
            d["scope"] = json.loads(d["scope"])
            d["status"] = (
                "active" if alive else ("revoked" if row["revoked_at"] else "expired")
            )
            out.append(d)
    return out


# ── Owner keys (phone gate, contract 2026-11-02) ─────────────────────────────


def get_server_id() -> str:
    """The server's random 16-hex identity, generated once and kept in this DB.

    The phone pins it on first sight; a change must be shown as an error. The
    insert is INSERT OR IGNORE against a single-row table, so two processes
    racing on first use still agree on one value."""
    with _connect() as conn:
        row = conn.execute("SELECT server_id FROM owner_server WHERE id = 1").fetchone()
        if row is None:
            conn.execute(
                "INSERT OR IGNORE INTO owner_server (id, server_id, created_at) VALUES (1, ?, ?)",
                (secrets.token_hex(8), _now().isoformat()),
            )
            row = conn.execute("SELECT server_id FROM owner_server WHERE id = 1").fetchone()
        return row["server_id"]


def owner_key_state(key_id: str) -> dict | None:
    """The stored row for a key id (revoked or not), or None if never bound."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT key_id, pubkey_x963, token_id, arrival_rid, created_at, revoked_at"
            " FROM owner_keys WHERE key_id = ?",
            (key_id,),
        ).fetchone()
        return dict(row) if row else None


def bind_owner_key(
    key_id: str, pubkey_x963: bytes, token_id: str, arrival_rid: str | None
) -> None:
    """Bind an owner key to the pass minted for it (called from the arrival poll,
    right after mint, so the human tap approved pass and key in one decision).

    RE-PAIRING: passes live at most 24 h and the phone keeps ONE synchronizable
    key, so the same key_id arrives again on every renewal. The row is therefore
    an UPSERT that moves token_id / arrival_rid to the new pass. It deliberately
    does NOT touch revoked_at: a revoked key stays revoked across renewals, and
    the arrival request refuses a revoked key outright so the failure is loud at
    request time instead of a silently dead pairing.

    A key whose stored point differs from the presented one is refused (a
    key_id is a 64-bit truncation, so a collision must never rebind a point)."""
    with _connect() as conn:
        existing = conn.execute(
            "SELECT pubkey_x963 FROM owner_keys WHERE key_id = ?", (key_id,)
        ).fetchone()
        if existing is not None and bytes(existing["pubkey_x963"]) != bytes(pubkey_x963):
            raise ValueError("key_id already bound to a different public key")
        conn.execute(
            "INSERT INTO owner_keys (key_id, pubkey_x963, token_id, arrival_rid, created_at)"
            " VALUES (?,?,?,?,?)"
            " ON CONFLICT(key_id) DO UPDATE SET token_id = excluded.token_id,"
            " arrival_rid = excluded.arrival_rid",
            (key_id, bytes(pubkey_x963), token_id, arrival_rid, _now().isoformat()),
        )


def owner_key_for_token(token_id: str) -> dict | None:
    """The LIVE (unrevoked) owner key bound to this pass, or None."""
    with _connect() as conn:
        row = conn.execute(
            "SELECT key_id, pubkey_x963 FROM owner_keys"
            " WHERE token_id = ? AND revoked_at IS NULL",
            (token_id,),
        ).fetchone()
        return {"key_id": row["key_id"], "pubkey_x963": bytes(row["pubkey_x963"])} if row else None


def revoke_owner_key(key_id: str) -> int:
    """Revoke an owner key (a separate act from revoking a pass)."""
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE owner_keys SET revoked_at = ? WHERE key_id = ? AND revoked_at IS NULL",
            (_now().isoformat(), key_id),
        )
        return cur.rowcount


def list_owner_keys() -> list[dict]:
    """Every owner key row, newest first. Never returns the public key bytes."""
    with _connect() as conn:
        return [
            dict(r)
            for r in conn.execute(
                "SELECT key_id, token_id, arrival_rid, created_at, revoked_at"
                " FROM owner_keys ORDER BY created_at DESC"
            )
        ]
