"""The Door That Asks — Phase 2: consent-gated arrival (spec §2, §4, §7, §12).

A tokenless seat POSTs /api/arrival/request, Anthony's phone gets an ntfy
push with Approve/Deny action buttons, the seat polls, and on approval the
poll returns a scoped session token exactly once.

HQ review correction #1 applied: the decision is ALWAYS a POST. The ntfy
action buttons fire POSTs directly (ntfy `http` actions), and the signed
GET decide URL renders a confirm page whose button POSTs — a link-preview
fetcher can never decide a request.

Implementation note vs spec §4.2/§9: the session token is minted at the
FIRST POLL AFTER APPROVAL (atomically approved→consumed), not at decide
time. This keeps invariant §10.1 exact — plaintext exists nowhere but the
one poll response, not even in process memory across requests. The
chronicle grant entry is written at that same moment, carrying the human
decision (decided_at / decided_via) from the request row.

Env (read from the process env, loaded by bridge.py from the same env file
as BRIDGE_TOKEN):
  ARRIVAL_GATE_ENABLED   default "true"; "false" → all /api/arrival/* 404
  ARRIVAL_DECIDE_SECRET  HMAC key for decide URLs. REQUIRED — gate is
                         disabled (fail-closed) when missing.
  NTFY_SERVER            default https://ntfy.sh
  NTFY_TOPIC             the high-entropy topic Anthony subscribes to.
                         Gate still works without it (HQ admin path);
                         notification delivery is best-effort, consent is not.
  PUBLIC_BASE_URL        no default. Unset, the routes that send approval links
                         refuse (503) and nothing is stored or sent.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from datetime import datetime, timezone

import session_tokens as st
from owner_text import read_owner

PENDING_WINDOW_SECONDS = 900  # 15 min (spec §12)
# An APPROVED row must be polled within this long of the decision, or it can
# never release a token. Measured 2026-11-11: with no bound, 29 approved rows
# nobody polled sat able to release from 2026-07-04 until HQ closed them by
# hand, and the poll route has no login by design (the rid is the secret).
# Measured from decided_at; created_at when decided_at is missing or
# unreadable; nothing readable at all counts as stale.
APPROVED_WINDOW_SECONDS = 900
POLL_INTERVAL_SECONDS = 5
# request_fingerprint (2026-11-11): an opaque string the caller chooses so two
# different asks are never the same request (the connector sends its argument
# hash, 64 hex chars). fullmatch, never match + "$", which accepts a trailing
# newline. Empty is refused, not read as "none": omit the field for none.
REQUEST_FINGERPRINT_MAX = 128
REQUEST_FINGERPRINT_RE = re.compile(r"[A-Za-z0-9_-]{1,%d}" % REQUEST_FINGERPRINT_MAX)
REQUEST_FINGERPRINT_RULE = (
    "request_fingerprint must be 1 to 128 characters, letters, digits, '_' and "
    "'-' only (omit the field to send none)"
)
# Two pools (2026-11-11, round 2). Connector step-ups (seat_description begins
# `STEP-UP:`, exactly how claude.ai's connector marks them) count against their
# own pending cap and their own hourly per-IP cap; every other ask counts
# against the pair below, as it always did. Before the split, three untapped
# step-ups (each now its own row for 900 s) made every other ask, an iPhone
# pairing or the Jetson's 24 h re-tap, answer 429 for up to 15 minutes.
# Labelling a non-step-up ask `STEP-UP:` only moves it into the other pool:
# scope, ttl, owner gate and what a tap grants do not read the label.
MAX_PENDING_GLOBAL = 3
MAX_PENDING_STEP_UP = 3
STEP_UP_MARKER = "STEP-UP:"

# ── The hardening of 2026-12-18 ──────────────────────────────────────────────
# Set by the build seat for that work, on the owner's ruling of that evening
# that the public doors be made strong at once. Until then the two pending caps
# above were counted over EVERY caller, so two or three outside addresses could
# hold all six slots and every real arrival answered 429; and a caller chose its
# pool by typing a label, which doubled its hourly budget.
#
# MAX_PENDING_PER_ADDRESS. Each of the two figures above is now counted per
# requesting address, the way approval_gate counts its own (its FIX 3).
#   Derived from: the most requests any one address had waiting at once in the
#   house's own store, measured on 2026-12-18 (the counts themselves are not
#   published). The old figure already covered it, so the figure stays 3.
#   When reached: 429 naming the address cap and the count; nobody else is affected.
MAX_PENDING_PER_ADDRESS = 3
# MAX_PENDING_PUBLIC_TOTAL. A backstop over all requests from outside (those
# that came through the tunnel), so a table cannot be filled across many
# addresses. Requests that start on this machine are not counted in it and are
# never refused by it: the house's own seats cannot be locked out from outside.
#   Measured from: not measured. It is the approval gate's own backstop figure,
#   so the two doors agree; at 3 per address it takes 17 addresses to reach.
#   When reached: 429 to outside callers only, naming the backstop and the count.
MAX_PENDING_PUBLIC_TOTAL = 50
# MAX_CREATES_PER_HOUR_PER_IP. ONE hourly budget per address across both pools.
#   Derived from: the busiest hour of any one address in the same measurement,
#   which 10 covers with room, so the figure needs no rise.
#   When reached: 429 naming the hourly cap and the count. A request that was
#   voided or closed still counts for its hour: nothing gives budget back.
MAX_CREATES_PER_HOUR_PER_IP = 10
# The step-up pool belongs to the connector, which asks from this machine. In
# the same measurement no step-up had come from outside. A request from outside is
# always counted as an ordinary ask, whatever its description begins with.
# A row voided for polling too fast (poll(), VOID_AT_VIOLATIONS) keeps its
# pending slot until its own fifteen minutes are over, so voiding one's own
# request is not a way to get a slot back.
VOID_AT_VIOLATIONS = 5
# Field lengths. Measured from the same store: the longest
# source_instance was 120 characters and the longest seat_description 296.
# Each cap is twice the longest on record, rounded up to the next fifty.
#   When reached: 422 naming the field and its limit; nothing is stored.
SOURCE_INSTANCE_MAX = 250
SEAT_DESCRIPTION_MAX = 600
DUP_SUPPRESS_SECONDS = 60
DECIDE_URL_TTL_SECONDS = 900

# Two-word human codes (decision #5). Small, unambiguous, phone-screen safe.
_WORDS = (
    "amber", "birch", "cedar", "delta", "ember", "falcon", "granite", "harbor",
    "indigo", "juniper", "kestrel", "lantern", "maple", "north", "otter",
    "prairie", "quartz", "raven", "spruce", "timber", "umber", "violet",
    "walnut", "yarrow", "zephyr", "anchor", "beacon", "canyon", "drift",
    "evergreen", "fern", "glacier",
)


def _env(name: str, default: str | None = None) -> str | None:
    v = os.environ.get(name)
    return v if v not in (None, "") else default


def gate_enabled() -> bool:
    if (_env("ARRIVAL_GATE_ENABLED", "true") or "").lower() == "false":
        return False
    # Fail closed: no decide secret, no gate.
    return bool(_env("ARRIVAL_DECIDE_SECRET"))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _connect() -> sqlite3.Connection:
    conn = st._connect()  # same DB file; session_tokens ensures its own table
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS arrival_requests (
            rid             TEXT PRIMARY KEY,
            code            TEXT NOT NULL,
            source_instance TEXT,
            seat_description TEXT,
            requested_scope TEXT,
            granted_scope   TEXT,
            ttl_hours       INTEGER,
            status          TEXT NOT NULL,
            created_at      TEXT NOT NULL,
            decided_at      TEXT,
            decided_via     TEXT,
            requester_ip    TEXT,
            token_id        TEXT,
            last_poll_at    TEXT,
            poll_violations INTEGER NOT NULL DEFAULT 0,
            owner_pubkey    TEXT,
            key_id          TEXT,
            request_fingerprint TEXT,
            origin          TEXT
        )
        """
    )
    # CREATE TABLE IF NOT EXISTS never adds a column to an existing store, and
    # the live arrival_requests table predates the phone gate. Idempotent,
    # PRAGMA-guarded migration; a concurrent connection that adds the column
    # first makes ours raise "duplicate column", which is the success case.
    # Every column added here is nullable and LAST, so code from before it
    # (which names its INSERT columns and reads with SELECT *) still runs on
    # the upgraded file. request_fingerprint: 2026-11-11 (fault 2). origin:
    # 2026-12-18 (the hardening), 'public' for a request that came through the
    # tunnel and 'local' for one that started on this machine; NULL on rows
    # written before it, which are counted for neither.
    have = {r["name"] for r in conn.execute("PRAGMA table_info(arrival_requests)")}
    for col in ("owner_pubkey", "key_id", "request_fingerprint", "origin"):
        if col not in have:
            try:
                conn.execute(f"ALTER TABLE arrival_requests ADD COLUMN {col} TEXT")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc).lower():
                    raise
    return conn


# When an approved row's window started, in epoch seconds. ONE fragment, used by
# the sweep AND by the release UPDATE in poll(), so the two cannot disagree about
# which rows are stale. strftime returns NULL for a string SQLite cannot read as
# a time, so COALESCE falls through decided_at -> created_at -> 0, and 0 is
# older than any cutoff: an unreadable time is stale, never fresh.
_APPROVED_SINCE = (
    "COALESCE(CAST(strftime('%s', decided_at) AS REAL),"
    " CAST(strftime('%s', created_at) AS REAL), 0)"
)


def collect_window_text() -> str:
    """'15 minutes', rendered from APPROVED_WINDOW_SECONDS at call time, for
    every human or caller-facing line that says when a token must be collected."""
    return f"{APPROVED_WINDOW_SECONDS // 60} minutes"


def is_step_up(seat_description: str | None) -> bool:
    """True for a connector step-up: an exact, case-sensitive, leading marker."""
    return (seat_description or "").startswith(STEP_UP_MARKER)


# The same test in SQL (substr, not LIKE: LIKE is case-insensitive), against the
# stored column. COALESCE keeps NOT well-defined for a NULL description.
_STEP_UP_SQL = f"(substr(COALESCE(seat_description,''),1,{len(STEP_UP_MARKER)}) = '{STEP_UP_MARKER}')"


# A row that holds a pending slot: one still waiting for a decision, or one that
# was voided for polling too fast and whose own window has not yet ended. The
# second half is why voiding a request does not hand its slot back. Takes one
# parameter: the oldest created_at (epoch seconds) still inside the window.
_HOLDS_SLOT_SQL = (
    "(status='pending' OR (status='expired' AND poll_violations >= "
    f"{VOID_AT_VIOLATIONS}"
    " AND CAST(strftime('%s', created_at) AS REAL) >= ?))"
)


def _expire_stale(conn: sqlite3.Connection, now: datetime | None = None) -> None:
    now = now or _now()
    conn.execute(
        "UPDATE arrival_requests SET status='expired' WHERE status='pending'"
        " AND CAST(strftime('%s', created_at) AS REAL) < ?",
        (now.timestamp() - PENDING_WINDOW_SECONDS,),
    )
    # The table tells the truth: an approval nobody polled in time is expired.
    # This sweep is NOT what stops the release; poll()'s guarded UPDATE is.
    conn.execute(
        "UPDATE arrival_requests SET status='expired' WHERE status='approved'"
        f" AND ({_APPROVED_SINCE}) < ?",
        (now.timestamp() - APPROVED_WINDOW_SECONDS,),
    )


def describe_scope(requested: list[str] | None, granted: list[str] | None) -> str:
    """One sentence naming the ask AND the grant, for every human surface.

    ⚠ ONE IMPLEMENTATION, THREE SURFACES, ON PURPOSE. This string is what the
    POST response tells the seat, what the ntfy push tells Anthony's phone, and
    what the confirm page tells him again before he taps. Two implementations
    could disagree about what was asked for, which would put the seat and the
    human who is consenting FOR that seat on different facts — the failure this
    whole change exists to close.

    "requested read+write, would grant read+write" · "requested nothing,
    default read" · "requested read+admin, would grant read (dropped, not
    grantable: admin)".
    """
    grant = list(granted or ["read"])
    if requested is None:
        # ⚠ NOT THE SAME AS AN EMPTY ASK. None means nobody measured the ask —
        # a caller that omitted the key — and answering "requested nothing" to
        # that would put a fact on Anthony's phone that this function invented.
        return f"would grant {'+'.join(grant)} (ask not recorded)"
    asked = list(requested)
    if not asked:
        return "requested nothing, default read"
    line = f"requested {'+'.join(asked)}, would grant {'+'.join(grant)}"
    dropped = [s for s in asked if s not in st.GRANTABLE_SCOPES]
    if dropped:
        line += f" (dropped, not grantable: {'+'.join(dropped)})"
    return line


def create_request(
    source_instance: str | None,
    seat_description: str | None,
    requested_scope: list[str] | None,
    requested_ttl_hours: int | None,
    requester_ip: str | None,
    owner_pubkey: str | None = None,
    key_id: str | None = None,
    request_fingerprint: str | None = None,
    ttl_named: bool = True,
    public_origin: bool = False,
) -> dict:
    """Create a pending arrival request. Raises ValueError('rate_limited')
    over the caps (spec §12).

    `public_origin` is True when the request came through the tunnel (the
    bridge reads that from the tunnel's client-address header) and False when
    it started on this machine. It decides which caps apply; see the
    hardening constants above.

    `owner_pubkey` (base64 X9.63) and `key_id` are ALREADY VALIDATED by the
    caller (owner_gate.validate_owner_request); this function stores them.
    `request_fingerprint` is ALREADY VALIDATED by the caller too (the bridge's
    request model, against REQUEST_FINGERPRINT_RE below).

    `ttl_named` is False when the caller's body named no length (the bridge's
    model fills in the default); a None `requested_ttl_hours` also counts as
    naming none. It matters only for the edge seat's read pass (R28 A)."""
    now = _now()
    report = st.scope_report(requested_scope)
    # The edge seat's read pass (R28 A, as ruled by HQ on 2026-12-02): for the
    # one seat named in the owner's settings, asking for read alone, the pass
    # lasts the setting's hours when no length is named, what it asks when it
    # names a shorter one, and never more than the setting (at most 168). Any
    # other ask: None, today's rule. The same cap is applied again at mint
    # (poll, on release), so the hours on the owner's tap are the hours the
    # pass lasts.
    edge_cap, edge_note = st.edge_read_pass_cap(
        source_instance, report["granted_scope"], report["requested_scope"]
    )
    ask_ttl = requested_ttl_hours if ttl_named else None
    if edge_cap is not None and ask_ttl is None:
        ask_ttl = edge_cap
        edge_note = edge_note or (
            f"no length was named, so this read pass takes the owner's setting: {edge_cap} h"
        )
    granted_ttl = st.clamp_ttl(ask_ttl, edge_cap)
    requested_json = json.dumps(report["requested_scope"])
    with _connect() as conn:
        _expire_stale(conn, now)
        # Duplicate suppression reuses a pending row ONLY for the SAME ask.
        #
        # ⚠ UNTIL 2026-11-11 THIS MATCHED source_instance + requester_ip ALONE,
        # and both are constants for the claude.ai connector, so two DIFFERENT
        # step-up calls a few seconds apart were handed one rid and one code:
        # Anthony read the first call's summary, and whichever call was retried
        # first after his tap would have run (seen twice in the connector's
        # log; neither ran). The same shape handed a second scope or a second
        # owner key the first row, with an "ask_not_applied" note. Now every
        # part of the ask must match, `IS` throughout so two NULLs match, and
        # anything that differs gets its own row, its own code and its own push.
        # Each IS compares against the value as STORED: the requested scope as
        # its JSON (order-sensitive, as stored), the TTL after clamping (the
        # requested TTL is not stored; the clamped one is what a tap grants).
        dup = conn.execute(
            "SELECT rid, code, requested_scope, granted_scope, request_fingerprint"
            " FROM arrival_requests"
            " WHERE status='pending'"
            " AND source_instance IS ? AND requester_ip IS ?"
            " AND seat_description IS ? AND requested_scope IS ? AND ttl_hours IS ?"
            " AND key_id IS ? AND owner_pubkey IS ? AND request_fingerprint IS ?"
            " AND CAST(strftime('%s', created_at) AS REAL) > ?",
            (
                source_instance,
                requester_ip,
                seat_description,
                requested_json,
                granted_ttl,
                key_id,
                owner_pubkey,
                request_fingerprint,
                now.timestamp() - DUP_SUPPRESS_SECONDS,
            ),
        ).fetchone()
        if dup:
            pending_requested = json.loads(dup["requested_scope"] or "[]")
            pending_granted = json.loads(dup["granted_scope"] or "[]")
            return {
                "arrival_request_id": dup["rid"],
                "code": dup["code"],
                "status": "pending",
                "poll_interval_seconds": POLL_INTERVAL_SECONDS,
                "expires_in_seconds": PENDING_WINDOW_SECONDS,
                "duplicate_of_recent_request": True,
                # Echoed from the ROW, so a caller can tell whose row it was
                # handed (null when that ask carried none).
                "request_fingerprint": dup["request_fingerprint"],
                "requested_scope": pending_requested,
                "granted_scope": pending_granted,
                "dropped_scope": [
                    s for s in pending_requested if s not in st.GRANTABLE_SCOPES
                ],
                "scope_note": describe_scope(pending_requested, pending_granted),
            }
        # The step-up pool is the connector's, and the connector asks from this
        # machine: an outside caller is an ordinary ask whatever it typed.
        step_up = is_step_up(seat_description) and not public_origin
        window_start = now.timestamp() - PENDING_WINDOW_SECONDS
        if public_origin:
            # One pending cap per outside address, across both labels.
            held = conn.execute(
                "SELECT COUNT(*) c FROM arrival_requests WHERE requester_ip IS ?"
                f" AND {_HOLDS_SLOT_SQL}",
                (requester_ip, window_start),
            ).fetchone()["c"]
            if held >= MAX_PENDING_PER_ADDRESS:
                raise ValueError(
                    "rate_limited: pending cap reached for this address "
                    f"({held} of {MAX_PENDING_PER_ADDRESS}); wait for a decision or for a "
                    f"request to pass its {PENDING_WINDOW_SECONDS // 60} minutes"
                )
            held_outside = conn.execute(
                "SELECT COUNT(*) c FROM arrival_requests WHERE origin = 'public'"
                f" AND {_HOLDS_SLOT_SQL}",
                (window_start,),
            ).fetchone()["c"]
            if held_outside >= MAX_PENDING_PUBLIC_TOTAL:
                raise ValueError(
                    "rate_limited: pending backstop reached for requests from outside "
                    f"({held_outside} of {MAX_PENDING_PUBLIC_TOTAL}); try again within "
                    f"{PENDING_WINDOW_SECONDS // 60} minutes"
                )
        else:
            # This machine's own asks: each pool counted for this address alone.
            pool = _STEP_UP_SQL if step_up else f"NOT {_STEP_UP_SQL}"
            held = conn.execute(
                "SELECT COUNT(*) c FROM arrival_requests WHERE requester_ip IS ?"
                f" AND {pool} AND {_HOLDS_SLOT_SQL}",
                (requester_ip, window_start),
            ).fetchone()["c"]
            if step_up and held >= MAX_PENDING_STEP_UP:
                raise ValueError(
                    "rate_limited: step-up pending cap reached for this address "
                    f"({held} of {MAX_PENDING_STEP_UP})"
                )
            if not step_up and held >= MAX_PENDING_GLOBAL:
                raise ValueError(
                    "rate_limited: pending cap reached for this address "
                    f"({held} of {MAX_PENDING_GLOBAL})"
                )
        # One hourly budget per address, across both pools and every status.
        recent_ip = conn.execute(
            "SELECT COUNT(*) c FROM arrival_requests WHERE requester_ip IS ?"
            " AND CAST(strftime('%s', created_at) AS REAL) > ?",
            (requester_ip, now.timestamp() - 3600),
        ).fetchone()["c"]
        if recent_ip >= MAX_CREATES_PER_HOUR_PER_IP:
            raise ValueError(
                "rate_limited: per-IP hourly cap reached for this address "
                f"({recent_ip} of {MAX_CREATES_PER_HOUR_PER_IP} in the last hour, "
                "step-ups and other asks counted together)"
            )

        rid = "arq_" + secrets.token_urlsafe(24)  # 192 bits
        code = f"{secrets.choice(_WORDS)}-{secrets.choice(_WORDS)}"
        conn.execute(
            "INSERT INTO arrival_requests (rid, code, source_instance, seat_description,"
            " requested_scope, granted_scope, ttl_hours, status, created_at, requester_ip,"
            " owner_pubkey, key_id, request_fingerprint, origin)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                rid,
                code,
                source_instance,
                seat_description,
                requested_json,
                json.dumps(report["granted_scope"]),
                granted_ttl,
                "pending",
                now.isoformat(),
                requester_ip,
                owner_pubkey,
                key_id,
                request_fingerprint,
                "public" if public_origin else "local",
            ),
        )
    owner_words = read_owner()  # owner_text (owner-everywhere build, 2026-12-01)
    return {
        "arrival_request_id": rid,
        "code": code,
        "status": "pending",
        "poll_interval_seconds": POLL_INTERVAL_SECONDS,
        "expires_in_seconds": PENDING_WINDOW_SECONDS,
        "request_fingerprint": request_fingerprint,
        # The ask and the grant, side by side, in the FIRST response the seat
        # gets. Before this, a seat asking read+write received 201 and a read
        # grant with nothing anywhere saying so.
        "requested_scope": report["requested_scope"],
        "granted_scope": report["granted_scope"],
        "dropped_scope": report["dropped_scope"],
        "scope_note": describe_scope(report["requested_scope"], report["granted_scope"]),
        **({"owner_key_id": key_id} if key_id else {}),
        # TTL is clamped by the same kind of quiet reduction (clamp_ttl). The
        # requested value is NOT persisted — the arrival_requests table is
        # created with CREATE TABLE IF NOT EXISTS, so a new column would never
        # reach an existing store without a migration — so it is reported here,
        # where the caller is, and not on the tap surfaces, which read the row.
        "requested_ttl_hours": requested_ttl_hours,
        "granted_ttl_hours": granted_ttl,
        **({"ttl_note": edge_note} if edge_note else {}),
        # The owner named through owner_text (owner-everywhere build, 2026-12-01).
        "instructions": (
            f"Tell {owner_words.who()} your code is '{code}' in the conversation, then poll "
            f"GET /api/arrival/poll/{rid} every {POLL_INTERVAL_SECONDS}s. Once "
            f"{owner_words.subject} {owner_words.verb('approves', 'approve')}, collect the token "
            f"within {collect_window_text()} of {owner_words.possessive} "
            "decision: after that the approval expires and releases nothing."
        ),
    }


def sign_decide(rid: str, action: str, exp: int) -> str:
    secret = _env("ARRIVAL_DECIDE_SECRET") or ""
    msg = f"{rid}|{action}|{exp}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def verify_decide(rid: str, action: str, exp: int, sig: str) -> bool:
    if not _env("ARRIVAL_DECIDE_SECRET"):
        return False
    if exp < time.time():
        return False
    return hmac.compare_digest(sign_decide(rid, action, exp), sig)


def decide(rid: str, action: str, via: str) -> dict:
    """Apply a decision. Single-use: first valid decision wins; later
    attempts return already_decided."""
    if action not in ("approve", "deny"):
        raise ValueError("action must be approve or deny")
    now = _now()
    with _connect() as conn:
        _expire_stale(conn)
        row = conn.execute(
            "SELECT status, code FROM arrival_requests WHERE rid = ?", (rid,)
        ).fetchone()
        if row is None:
            return {"outcome": "unknown_request"}
        if row["status"] != "pending":
            return {"outcome": "already_decided", "status": row["status"], "code": row["code"]}
        conn.execute(
            "UPDATE arrival_requests SET status = ?, decided_at = ?, decided_via = ?"
            " WHERE rid = ? AND status = 'pending'",
            ("approved" if action == "approve" else "denied", now.isoformat(), via, rid),
        )
        return {"outcome": action + "d", "code": row["code"]}


def poll(rid: str) -> dict:
    """Poll state machine (spec §4.2). Minting happens HERE, atomically with
    the approved→consumed flip, so plaintext exists only in this response."""
    now = _now()
    with _connect() as conn:
        _expire_stale(conn, now)
        row = conn.execute(
            "SELECT * FROM arrival_requests WHERE rid = ?", (rid,)
        ).fetchone()
        if row is None:
            return {"status": "expired", "failure_class": "arrival_expired"}
        status = row["status"]

        # Polling discipline: two early polls → slow_down; five → voided.
        if status == "pending":
            interval = POLL_INTERVAL_SECONDS
            violations = row["poll_violations"]
            if row["last_poll_at"]:
                elapsed = (now - datetime.fromisoformat(row["last_poll_at"])).total_seconds()
                if elapsed < POLL_INTERVAL_SECONDS - 0.5:
                    violations += 1
            conn.execute(
                "UPDATE arrival_requests SET last_poll_at = ?, poll_violations = ? WHERE rid = ?",
                (now.isoformat(), violations, rid),
            )
            if violations >= VOID_AT_VIOLATIONS:
                conn.execute(
                    "UPDATE arrival_requests SET status='expired' WHERE rid = ?", (rid,)
                )
                return {"status": "expired", "failure_class": "arrival_expired",
                        "note": "voided for polling discipline"}
            if violations >= 2:
                return {"status": "slow_down", "poll_interval_seconds": interval * 2}
            return {"status": "pending", "poll_interval_seconds": interval}

        if status == "denied":
            return {"status": "denied", "failure_class": "arrival_denied"}
        if status == "expired":
            return {"status": "expired", "failure_class": "arrival_expired"}
        if status == "consumed":
            return {"status": "consumed",
                    "note": "token already released once; it will not be shown again"}

        # approved → flip to consumed FIRST (this UPDATE is the atomic gate:
        # exactly one poll can win rowcount==1, so exactly one mint happens).
        # The approved window is bounded HERE, in the same UPDATE, so a stale
        # approval cannot release even if no sweep has run.
        cur = conn.execute(
            "UPDATE arrival_requests SET status='consumed' WHERE rid = ? AND status='approved'"
            f" AND ({_APPROVED_SINCE}) >= ?",
            (rid, now.timestamp() - APPROVED_WINDOW_SECONDS),
        )
        won = cur.rowcount == 1
        if not won:
            # Lost the flip: either a concurrent poll consumed it, or the
            # window bound refused it. Ask the row which, and make a refused
            # approval say so in the table.
            refused = conn.execute(
                "UPDATE arrival_requests SET status='expired' WHERE rid = ? AND status='approved'",
                (rid,),
            ).rowcount == 1
            if refused:
                return {"status": "expired", "failure_class": "arrival_expired"}

    if not won:  # raced by a concurrent poll
        return {"status": "consumed",
                "note": "token already released once; it will not be shown again"}

    # Mint outside the first transaction (same-file second connection would
    # deadlock inside it). The flip above guarantees single execution.
    grant_scope = json.loads(row["granted_scope"] or "[]")
    owner_note = None
    owner_bind = None
    if "owner" in grant_scope:
        # The key was validated at request time and rides this row. `owner`
        # is only ever minted together with a key that is bound to the pass;
        # anything short of that drops `owner` and says so (fail closed).
        pub_b64, kid = row["owner_pubkey"], row["key_id"]
        state = st.owner_key_state(kid) if kid else None
        if not pub_b64 or not kid:
            owner_note = "owner dropped: the request carried no owner key"
        elif state is not None and state["revoked_at"]:
            owner_note = f"owner dropped: key {kid} was revoked"
        else:
            import base64

            owner_bind = (kid, base64.b64decode(pub_b64))
        if owner_bind is None:
            grant_scope = [s for s in grant_scope if s != "owner"]
    # The edge seat's read pass (R28 A), re-read now against the scope that
    # is actually granted: if the setting changed since the ask, or `owner`
    # was dropped above, the cap follows what is true at release.
    edge_cap, _ = st.edge_read_pass_cap(
        row["source_instance"], grant_scope, json.loads(row["requested_scope"] or "[]")
    )
    minted = st.mint(
        scope=grant_scope,
        ttl_hours=row["ttl_hours"],
        label=f"arrival {row['code']}",
        source_instance=row["source_instance"],
        arrival_request_id=rid,
        ttl_cap_hours=edge_cap,
    )
    if owner_bind is not None:
        try:
            st.bind_owner_key(owner_bind[0], owner_bind[1], minted["token_id"], rid)
        except Exception:  # noqa: BLE001 — a pass with `owner` and no key must not leave
            st.revoke(token_id=minted["token_id"])
            return {
                "status": "error",
                "failure_class": "owner_key_bind_failed",
                "note": "the owner key could not be bound; the pass was revoked. Ask again.",
            }
    with _connect() as conn:
        conn.execute(
            "UPDATE arrival_requests SET token_id = ? WHERE rid = ?",
            (minted["token_id"], rid),
        )
    return {
        "status": "approved",
        "session_token": minted["session_token"],  # the one appearance
        "token_id": minted["token_id"],
        "scope": minted["scope"],
        **({"owner_key_id": owner_bind[0]} if owner_bind is not None else {}),
        **({"owner_note": owner_note} if owner_note else {}),
        # The seat asked once, minutes ago, and this is the last thing it reads
        # before it starts working. Carrying only the grant here is how "I asked
        # for write twice and got read twice and could not tell why" happens.
        "requested_scope": json.loads(row["requested_scope"] or "[]"),
        "scope_note": describe_scope(
            json.loads(row["requested_scope"] or "[]"), minted["scope"]
        ),
        "expires_at": minted["expires_at"],
        "grant": {
            "code": row["code"],
            "decided_at": row["decided_at"],
            "decided_via": row["decided_via"],
        },
    }


def get_request(rid: str) -> dict | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM arrival_requests WHERE rid = ?", (rid,)).fetchone()
        return dict(row) if row else None


def owner_key_line(key_id: str | None) -> str:
    """The sentence every consent surface shows when the ask carries an owner key
    (ntfy push AND decide page, one implementation). Empty string otherwise.
    Newline-terminated so it slots into the ntfy message as its own line."""
    if not key_id:
        return ""
    return f"This phone will be able to approve proposals. Key {key_id}.\n"


def build_ntfy_message(req: dict, base_url: str) -> dict:
    """ntfy publish payload (spec §7). Action buttons are `view` actions that
    OPEN the signed confirm page (a GET — which never decides; review
    correction #1 still holds), where one button POSTs the decision and the
    response page shows it landed. `http` actions were dropped 2026-07-04:
    the iOS ntfy app ignores `clear` on http actions and gives no tap
    feedback (ntfy issue #1728), so Approve looked dead and the notification
    never dismissed. `view` is reliable and visible on iOS."""
    exp = int(time.time()) + DECIDE_URL_TTL_SECONDS
    rid = req["arrival_request_id"]

    def _post_url(action: str) -> str:
        sig = sign_decide(rid, action, exp)
        return f"{base_url}/api/arrival/decide?rid={rid}&action={action}&exp={exp}&sig={sig}"

    return {
        "topic": _env("NTFY_TOPIC"),
        "title": f"Arrival request: {req['code']}",
        "message": (
            f"{req.get('source_instance') or 'unknown instance'} — "
            f"{req.get('seat_description') or 'no seat description'}\n"
            f"{describe_scope(req.get('requested_scope'), req.get('granted_scope'))} · "
            f"TTL {req.get('ttl_hours')}h · ip {req.get('requester_ip') or '?'}\n"
            f"{owner_key_line(req.get('key_id'))}"
            f"Tap Approve or Deny to open the decision page. Match this code "
            f"against the one claimed in your conversation first."
        ),
        "priority": 4,
        "tags": ["door"],
        # `view` opens the signed confirm page (GET renders, never decides —
        # correction #1 holds); the page's button POSTs. `http` actions were
        # dropped: iOS ntfy ignores `clear` + gives no tap feedback on them
        # (issue #1728), so they looked broken and never dismissed.
        "actions": [
            {"action": "view", "label": "Approve", "url": _post_url("approve"), "clear": True},
            {"action": "view", "label": "Deny", "url": _post_url("deny"), "clear": True},
        ],
    }


CONFIRM_PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>The Door That Asks</title></head>
<body style="font-family:-apple-system,sans-serif;max-width:26em;margin:3em auto;text-align:center">
<h2>Arrival request</h2>
<p style="font-size:1.6em;letter-spacing:.05em"><b>{code}</b></p>
<p>{source} — {seat}<br>{scope} · TTL {ttl}h</p>
{owner_note}
<p>Match this code against the one claimed in the conversation before deciding.</p>
<form method="post" action="/api/arrival/decide?rid={rid}&amp;action={action}&amp;exp={exp}&amp;sig={sig}">
<button type="submit" style="font-size:1.2em;padding:.6em 2em">{label}</button>
</form>
<p style="color:#888;font-size:.85em">A preview fetcher cannot press this button. Only you can.</p>
</body></html>"""

DECIDED_PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>The Door That Asks</title></head>
<body style="font-family:-apple-system,sans-serif;max-width:26em;margin:3em auto;text-align:center">
<h2>{heading}</h2>
<p style="font-size:1.4em"><b>{code}</b></p>
<p>{detail}</p>
<p style="color:#888;font-size:.85em">{stamp}</p>
</body></html>"""
