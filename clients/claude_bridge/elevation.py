"""
Step-up elevation for the Claude connector's destructive tier, riding the
Door That Asks — one code path, zero changes to the Door itself.

Flow (all against the REST bridge on 127.0.0.1:8100, whose /api/arrival/*
endpoints are deliberately unauthenticated for requests and polls):

  1. A destructive tool call arrives without a live elevation. We POST
     /api/arrival/request with seat_description "STEP-UP: <tool> …". The
     Door pushes the Approve/Deny ntfy to Anthony's phone (same confirm-page
     flow as arrivals, decided_via lands as ntfy_tap) and hands back a
     two-word pairing code. The tool call returns a structured refusal
     carrying that code — the MCP client cannot sit in a blocking call
     waiting on a human (10s/30s client timeouts), so approval is async
     and the model simply re-calls the tool after Anthony approves.
  2. On re-call we poll /api/arrival/poll/<rid> (self-throttled to the
     Door's 5s discipline — over-polling voids the request server-side).
     When the poll returns approved, the Door has ALREADY chronicled the
     grant server-side and minted a receipt token. We record the token_id
     as the elevation receipt and DISCARD the plaintext session token
     unused (plaintext-once invariant: it is never stored, logged, or
     presented anywhere by this module).
  3. The elevation is then ACTIVE for this (tool, token-family) pair for
     ELEVATION_TTL seconds (default 15 min — deliberately tighter than the
     Door's 1h token floor). Every destructive execution under it is
     appended to the local audit log.

Failure mode is closed: Door unreachable / gate disabled / denied / expired
all mean the destructive call refuses with a human-readable reason. Base-tier
tools are never touched by this module.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sovereign_stack.provenance import default_sovereign_root

import httpx
from sovereign_stack.owner import read_owner

logger = logging.getLogger(__name__)

_CLAUDE_DIR = default_sovereign_root() / "claude_bridge"
_ELEV_DIR = _CLAUDE_DIR / "elevations"
_AUDIT_DIR = _CLAUDE_DIR / "audit"
_AUDIT_LOG = _AUDIT_DIR / "destructive_calls.jsonl"

DOOR_BASE_URL = os.environ.get("CLAUDE_DOOR_BASE_URL", "http://127.0.0.1:8100")
ELEVATION_TTL_SECONDS = int(os.environ.get("CLAUDE_ELEVATION_TTL", "900"))
_DOOR_TIMEOUT_SECONDS = 10.0
# The Door voids requests polled faster than its 5s discipline; leave margin.
_MIN_POLL_INTERVAL_SECONDS = 6.0

for _d in (_ELEV_DIR, _AUDIT_DIR):
    _d.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        os.chmod(_d, 0o700)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _write_secure(path: Path, text: str) -> None:
    path.write_text(text)
    try:
        os.chmod(path, 0o600)
    except OSError as e:
        logger.warning("could not chmod %s: %s", path, e)


def audit(event: str, **fields) -> None:
    """Append one line to the destructive-tier audit log. Never raises."""
    try:
        record = {"ts": _now().isoformat(), "event": event, **fields}
        with _AUDIT_LOG.open("a") as f:
            f.write(json.dumps(record) + "\n")
        os.chmod(_AUDIT_LOG, 0o600)
    except Exception as exc:  # audit is best-effort; it must never break a call
        logger.warning("elevation audit write failed: %s", exc)


# ── Elevation records ─────────────────────────────────────────────────────────
# One JSON file per elevation, keyed by (tool, family_id). States:
#   pending  — Door request created, awaiting Anthony's tap
#   active   — approved; valid until approved_at + ELEVATION_TTL
#   denied   — Anthony denied, or the Door expired/voided the request


def summarize_and_hash(tool: str, arguments: dict) -> tuple[str, str]:
    """Build (redacted human summary, canonical argument hash) for a call.

    The hash BINDS an approval to the exact call the human saw: a
    different-argument call has a different hash, so it will not match a live
    elevation and re-prompts. The summary is a compact, truncated key=value of
    the scalar arguments — enough for Anthony to see WHAT is being approved
    (e.g. which policy, which record) without leaking bulky/sensitive bodies.
    """
    try:
        canonical = json.dumps(arguments or {}, sort_keys=True, default=str)
    except (TypeError, ValueError):
        canonical = repr(arguments)
    arg_hash = hashlib.sha256(f"{tool}\n{canonical}".encode()).hexdigest()

    parts = []
    for k in sorted((arguments or {}).keys()):
        v = arguments[k]
        if isinstance(v, (str, int, float, bool)) or v is None:
            s = str(v)
            s = s if len(s) <= 40 else s[:37] + "…"
            parts.append(f"{k}={s}")
        else:
            parts.append(f"{k}=<{type(v).__name__}>")
        if len(parts) >= 6:
            break
    summary = ", ".join(parts) if parts else "(no arguments)"
    if len(summary) > 200:
        summary = summary[:197] + "…"
    return summary, arg_hash


# ── The seat's name, shown whole on the owner's tap (R6, 2026-12-02) ─────────
# A seat name is remembered on an approved connection only if the tap showed it
# whole, so that the name he saw is exactly the name that is remembered. The
# summary above cuts a value past 40 characters and joins items with ", ", so a
# long name, or one carrying ", ", could never be remembered. For the full
# door on a connection he approved, the name is now shown FIRST, quoted and
# escaped, never cut up to the bound below; every other key and string value in
# that summary is escaped the same way, so nothing else can read as the name.

# THE BOUND, in code points of the name as sent (len(name)).
#   Who: the build that put a seat's name on the tap, 2026-12-02, under the owner's R6.
#   Why: the name rides inside the Door's push (ntfy) and its confirm page. The
#     push is the tighter of the two (the page has no size limit in this repo).
#     ntfy's own message limit and the phone platforms' push limits could not be
#     read offline here; the figure used is 4096 bytes, as commonly documented,
#     NOT verified, so the bound keeps even the WHOLE publish payload under it.
#   Measured from: arrival_gate.build_ntfy_message on a made-up worst case (each
#     character astral, so shown as 12 characters; every other argument at the
#     200-character cap; 8-character grant, 20-character client, 15-character
#     IP, a 68-character base URL): at 128 the message field is 2061 bytes and
#     the whole JSON payload 3030 bytes; at 200 the payload would be 4038, at
#     256 it would be 4822. An all-ASCII name at 128 adds about 150 bytes.
#   When reached: a name longer than this is summarized exactly as before this
#     build (cut at 40 characters) and is never remembered; the gate writes the
#     audit line full_door_seat_not_remembered with the length and this bound.
SEAT_NAME_SHOWN_WHOLE_MAX_CHARS = 128

_PLAIN_KEY = re.compile(r"[a-z_][a-z0-9_]*")


def shown_text(s: str) -> str:
    """`s` in double quotes, written so that two different strings can never
    be shown alike and nothing inside can be read as a separator.

    Printable ASCII stands as itself, except `"`, shown as \\u0022 (so the
    only double quotes on the line are the two around a value, and a name
    carrying `", thread="x` cannot be skimmed as two arguments; the HQ
    reviewer's suggestion, 2026-12-02), and `\\`, shown as `\\\\`.
    Everything else is a JSON escape (\\n, \\t, \\uXXXX; a character above
    U+FFFF as its surrogate pair): control characters, line breaks, DEL,
    invisible and look-alike characters, every non-ASCII letter. A space at
    either end, or next to another space, is shown as \\u0020, because the
    confirm page is HTML and would fold a run of spaces into one. The result
    is valid JSON: json.loads(shown_text(s)) == s."""
    out = ['"']
    n = len(s)
    for i, ch in enumerate(s):
        o = ord(ch)
        if ch == '"':
            out.append("\\u0022")
        elif ch == "\\":
            out.append("\\\\")
        elif ch == " " and (
            i == 0 or i == n - 1 or s[i - 1] == " " or (i + 1 < n and s[i + 1] == " ")
        ):
            out.append("\\u0020")
        elif 0x20 <= o < 0x7F:
            out.append(ch)
        elif o == 0x7F:
            out.append("\\u007f")
        else:
            out.append(json.dumps(ch, ensure_ascii=True)[1:-1])
    out.append('"')
    return "".join(out)


def seat_item(seat) -> str | None:
    """The exact item the full-door summary shows for this name, or None when
    the name cannot be shown whole (not a string, empty, or over the bound)."""
    if not isinstance(seat, str) or not seat or len(seat) > SEAT_NAME_SHOWN_WHOLE_MAX_CHARS:
        return None
    return "source_instance=" + shown_text(seat)


def summarize_seat_call(tool: str, arguments: dict) -> tuple[str, str, bool]:
    """(summary, argument hash, name shown whole) for a full-door call on an
    approved connection whose name may be remembered.

    The hash is summarize_and_hash's, unchanged. When seat_item() gives an
    item, the summary is that item FIRST, then up to five more arguments in
    key order, each key and string value escaped like the name, cut only at an
    item's edge, with "…" standing alone for what was left out (the rest keeps
    today's 200-character cap and 40-character value cut, for the same reason:
    enough to see what is approved without bulky bodies). Otherwise the summary
    is summarize_and_hash's, byte for byte, and the third value is False."""
    legacy, arg_hash = summarize_and_hash(tool, arguments)
    args = arguments or {}
    item = seat_item(args.get("source_instance"))
    if item is None:
        return legacy, arg_hash, False
    rest: list[str] = []
    used = 0
    others = sorted(k for k in args if k != "source_instance")
    for k in others[:5]:
        v = args[k]
        key = k if isinstance(k, str) and _PLAIN_KEY.fullmatch(k) else shown_text(str(k))
        if isinstance(v, str):
            val = shown_text(v) if len(v) <= 40 else shown_text(v[:37])[:-1] + '…"'
        elif isinstance(v, (int, float, bool)) or v is None:
            val = str(v)
        else:
            val = f"<{type(v).__name__}>"
        part = f"{key}={val}"
        add = len(part) + (2 if rest else 0)
        if used + add > 197:  # leave room for ", …" inside the 200 cap
            rest.append("…")
            break
        rest.append(part)
        used += add
    else:
        if len(others) > 5:  # past the sixth argument: said, not silently dropped
            rest.append("…")
    summary =item if not rest else item + ", " + ", ".join(rest)
    return summary, arg_hash, True


def _elev_path(tool: str, family_id: str, req_hash: str) -> Path:
    # Deterministic per (tool, family, argument-hash) so a re-call with the SAME
    # arguments finds the same record, but a different-argument call does not.
    return _ELEV_DIR / f"{family_id[:16]}__{req_hash[:16]}.json"


def _load_elevation(tool: str, family_id: str, req_hash: str) -> dict | None:
    path = _elev_path(tool, family_id, req_hash)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None


def _save_elevation(tool: str, family_id: str, req_hash: str, data: dict) -> None:
    _write_secure(_elev_path(tool, family_id, req_hash), json.dumps(data, indent=2))


def _delete_elevation(tool: str, family_id: str, req_hash: str) -> None:
    _elev_path(tool, family_id, req_hash).unlink(missing_ok=True)


@dataclass
class ElevationStatus:
    state: str  # "active" | "pending" | "unavailable" | "denied"
    detail: str
    code: str | None = None  # the two-word pairing code, when relevant


# ── Door client ───────────────────────────────────────────────────────────────


_UNKNOWN_FIELDS_MARK = "unknown field(s): "
_UNKNOWN_FIELDS_END = ". This endpoint accepts only:"


def _refuses_only_the_fingerprint(resp) -> bool:
    """True when a 422 is the Door at bridge 813a53c refusing ONLY our new field.

    Matched on that Door's structure (bridge.py, ArrivalRequest): a JSON object
    with failure_class "malformed", an accepted_fields list that lacks
    request_fingerprint, and a detail entry whose "unknown field(s): ..." list is
    exactly request_fingerprint. Any other 422 (another unknown field, a body
    that merely mentions the word, a non-JSON body) is NOT retried.
    """
    try:
        body = resp.json()
    except Exception:  # noqa: BLE001 - any unreadable body is "not that Door"
        return False
    if not isinstance(body, dict) or body.get("failure_class") != "malformed":
        return False
    accepted = body.get("accepted_fields")
    if not isinstance(accepted, list) or "request_fingerprint" in accepted:
        return False
    detail = body.get("detail")
    if not isinstance(detail, list):
        return False
    for entry in detail:
        if not isinstance(entry, str) or _UNKNOWN_FIELDS_MARK not in entry:
            continue
        tail = entry.split(_UNKNOWN_FIELDS_MARK, 1)[1]
        if _UNKNOWN_FIELDS_END not in tail:
            continue
        names = [n.strip() for n in tail.split(_UNKNOWN_FIELDS_END, 1)[0].split(",")]
        return names == ["request_fingerprint"]
    return False


async def _door_request(
    tool: str, family_id: str, client_id: str, req_hash: str, summary: str
) -> ElevationStatus:
    """Create the step-up request at the Door and record it pending."""
    payload = {
        "source_instance": "claude-ai-bridge",
        "seat_description": (
            f"STEP-UP: '{tool}' [{summary}] — claude.ai connector, "
            f"grant {family_id[:8]}, client {client_id[:20]}"
        ),
        # The svs_ token the Door mints at approval is a RECEIPT here, not a
        # credential we use — request the minimum scope the Door grants.
        "requested_scope": ["read"],
        "requested_ttl_hours": 1,
        # WHICH CALL THIS IS (2026-11-11). The Door hands a pending row back
        # to any ask from the same source and ip inside 60 seconds, and for a
        # step-up both are constants, so without this two different calls
        # could share one row. The argument hash is 64 hex characters, inside
        # the Door's accepted form (letters, digits, _ and -, at most 128).
        "request_fingerprint": req_hash,
    }
    try:
        async with httpx.AsyncClient(timeout=_DOOR_TIMEOUT_SECONDS) as client:
            resp = await client.post(f"{DOOR_BASE_URL}/api/arrival/request", json=payload)
            # A DOOR THAT HAS NOT BEEN UPDATED REFUSES THE NEW FIELD (2026-11-11,
            # round 2). Its model forbids unknown fields and answers 422, which
            # would close every step-up. Retry the SAME request ONCE without the
            # field; the duplicate rule below then covers that Door. Deploy order
            # and a bridge rollback therefore cannot break the connector.
            if resp.status_code == 422 and _refuses_only_the_fingerprint(resp):
                logger.info("Door does not know request_fingerprint; retrying without it")
                retry = {k: v for k, v in payload.items() if k != "request_fingerprint"}
                resp = await client.post(f"{DOOR_BASE_URL}/api/arrival/request", json=retry)
    except httpx.HTTPError as exc:
        logger.warning("Door That Asks unreachable for step-up: %s", exc)
        return ElevationStatus(
            "unavailable",
            "The approval service (Door That Asks) is unreachable; destructive tier stays closed.",
        )
    if resp.status_code == 404:
        return ElevationStatus(
            "unavailable",
            "The arrival gate is disabled on this stack; destructive tier stays closed.",
        )
    if resp.status_code == 429:
        return ElevationStatus(
            "unavailable",
            "The approval service is rate-limited right now; retry in a few minutes.",
        )
    if resp.status_code not in (200, 201):
        return ElevationStatus("unavailable", f"Approval service returned HTTP {resp.status_code}.")

    body = resp.json()
    rid = body.get("arrival_request_id", "")
    code = body.get("code", "")
    if not rid or not code:
        return ElevationStatus("unavailable", "Approval service returned an unexpected shape.")

    # ANOTHER CALL'S ROW IS NEVER BOUND TO THIS ONE (2026-11-11). A duplicate
    # reply is this call's own only when the Door echoes this call's
    # fingerprint. Anything else, an older Door that echoes nothing included,
    # is a row minted for a different ask: binding it would let Anthony's tap
    # on that ask's summary approve this one. Nothing is saved, the other
    # call's code is not handed out, and the seat is told to come back once
    # the Door's 60-second window has passed.
    if body.get("duplicate_of_recent_request") and body.get("request_fingerprint") != req_hash:
        audit(
            "step_up_duplicate_refused",
            tool=tool,
            family=family_id[:12],
            rid=rid,
            echoed_fingerprint=bool(body.get("request_fingerprint")),
            summary=summary,
        )
        return ElevationStatus(
            "unavailable",
            "Another approval request from this connector is still waiting at the Door "
            "(it was made within the last minute), so this call was not sent for approval "
            "and nothing was approved for it. Repeat this same call, with the same "
            "arguments, in about a minute; it will then get its own pairing code.",
        )

    _save_elevation(
        tool,
        family_id,
        req_hash,
        {
            "elevation_id": secrets.token_hex(8),
            "tool": tool,
            "family_id": family_id,
            "client_id": client_id,
            "req_hash": req_hash,
            "summary": summary,
            "rid": rid,
            "code": code,
            "status": "pending",
            "requested_at": _now().isoformat(),
            "last_poll_at": None,
            "notification_sent": bool(body.get("notification_sent")),
        },
    )
    audit(
        "step_up_requested",
        tool=tool,
        family=family_id[:12],
        rid=rid,
        code=code,
        summary=summary,
    )
    owner = read_owner()  # sovereign_stack.owner (owner-everywhere build, 2026-12-01)
    note = (
        ""
        if body.get("notification_sent")
        else (
            f" (Phone notification could not be delivered — {owner.who()} can approve "
            "from HQ "
            "with the arrival admin endpoint.)"
        )
    )
    return ElevationStatus(
        "pending",
        f"Step-up approval requested. Pairing code: '{code}'. Tell {owner.who()}, wait "
        f"for {owner.possessive} approval tap, then call this tool again.{note}",
        code=code,
    )


async def _door_poll(rec: dict, tool: str, family_id: str, req_hash: str) -> ElevationStatus:
    """Poll a pending request, honoring the Door's polling discipline."""
    code = rec.get("code", "")
    last_poll = rec.get("last_poll_at")
    if last_poll:
        try:
            elapsed = (_now() - datetime.fromisoformat(last_poll)).total_seconds()
        except ValueError:
            elapsed = _MIN_POLL_INTERVAL_SECONDS
        if elapsed < _MIN_POLL_INTERVAL_SECONDS:
            # Too soon to ask the Door again — report pending without polling
            # (over-polling voids the request server-side).
            return ElevationStatus(
                "pending",
                f"Step-up '{code}' is still awaiting {read_owner().whose()} approval. "
                "Wait a few seconds and call the tool again.",
                code=code,
            )

    rec["last_poll_at"] = _now().isoformat()
    _save_elevation(tool, family_id, req_hash, rec)

    try:
        async with httpx.AsyncClient(timeout=_DOOR_TIMEOUT_SECONDS) as client:
            resp = await client.get(f"{DOOR_BASE_URL}/api/arrival/poll/{rec['rid']}")
    except httpx.HTTPError as exc:
        logger.warning("Door poll failed: %s", exc)
        return ElevationStatus(
            "pending",
            f"Step-up '{code}' status could not be checked (approval service hiccup); "
            "call the tool again shortly.",
            code=code,
        )
    if resp.status_code != 200:
        return ElevationStatus(
            "pending",
            f"Step-up '{code}' status check returned HTTP {resp.status_code}; "
            "call the tool again shortly.",
            code=code,
        )

    body = resp.json()
    status = body.get("status", "")

    if status in ("pending", "slow_down"):
        return ElevationStatus(
            "pending",
            f"Step-up '{code}' is still awaiting {read_owner().whose()} approval.",
            code=code,
        )
    if status == "approved":
        # The Door has minted + chronicled the grant. Keep the token_id as the
        # receipt; the plaintext session token is deliberately dropped here and
        # nowhere stored (plaintext-once invariant — it is a receipt, not a
        # credential this module uses).
        rec["status"] = "active"
        rec["approved_at"] = _now().isoformat()
        rec["receipt_token_id"] = body.get("token_id", "")
        rec["decided_via"] = (body.get("grant") or {}).get("decided_via", "")
        _save_elevation(tool, family_id, req_hash, rec)
        audit(
            "step_up_approved",
            tool=tool,
            family=family_id[:12],
            rid=rec.get("rid"),
            receipt_token_id=rec["receipt_token_id"],
            decided_via=rec["decided_via"],
        )
        return ElevationStatus("active", f"Step-up '{code}' approved.", code=code)
    if status == "consumed":
        # Someone else won the poll race (shouldn't happen — we are the only
        # poller for this rid) or a previous poll already flipped it. If we
        # already recorded approval, honor it; otherwise treat as denied.
        if rec.get("status") == "active":
            return ElevationStatus("active", f"Step-up '{code}' approved.", code=code)
        rec["status"] = "denied"
        _save_elevation(tool, family_id, req_hash, rec)
        return ElevationStatus(
            "denied", f"Step-up '{code}' was already consumed; request again.", code=code
        )

    # denied / expired / anything else → closed.
    rec["status"] = "denied"
    rec["resolved_status"] = status
    _save_elevation(tool, family_id, req_hash, rec)
    audit("step_up_refused", tool=tool, family=family_id[:12], door_status=status)
    return ElevationStatus(
        "denied",
        f"Step-up '{code}' was {status or 'refused'} at the Door. "
        "Request again if this was unintended.",
        code=code,
    )


# ── Public surface ────────────────────────────────────────────────────────────


async def ensure_elevation(
    tool: str, family_id: str, client_id: str, req_hash: str, summary: str = ""
) -> ElevationStatus:
    """
    The one call the tier gate makes for a destructive tool. Returns the current
    elevation state for (tool, token-family, argument-hash), advancing it where
    possible: active → allow; pending → poll; absent/stale → request anew.

    The elevation is bound to req_hash (the exact arguments) AND is single-use:
    record_destructive_execution consumes it after the call runs, so the next
    destructive call — even the same tool with the same arguments — re-prompts
    for a fresh human tap. One tap authorizes exactly one execution.
    """
    rec = _load_elevation(tool, family_id, req_hash)

    if rec is not None and rec.get("status") == "active":
        try:
            approved_at = datetime.fromisoformat(rec["approved_at"])
        except (KeyError, ValueError):
            approved_at = None
        if approved_at and _now() - approved_at < timedelta(seconds=ELEVATION_TTL_SECONDS):
            return ElevationStatus("active", "Elevation active.", code=rec.get("code"))
        # Expired elevation → fall through to a fresh request.
        rec = None

    if rec is not None and rec.get("status") == "pending":
        # Give up on pending requests older than the Door's 15-min (900s)
        # pending window, with ~100s of margin so the Door's own expiry
        # (surfaced via poll) wins over our local staleness guard.
        try:
            requested_at = datetime.fromisoformat(rec["requested_at"])
            stale = _now() - requested_at > timedelta(seconds=1000)
        except (KeyError, ValueError):
            stale = True
        if stale:
            rec = None
        else:
            return await _door_poll(rec, tool, family_id, req_hash)

    if rec is not None and rec.get("status") == "denied":
        # A denied/expired record does not block a fresh request — Anthony may
        # simply have missed the first push. Fall through.
        pass

    return await _door_request(tool, family_id, client_id, req_hash, summary)


def record_destructive_execution(
    tool: str, family_id: str, client_id: str, req_hash: str
) -> str | None:
    """Audit-log a destructive-tier execution and CONSUME its elevation.

    Single-use: deleting the record here means the next call to the same tool
    with the same arguments re-enters the Door and requires a fresh tap. This
    is what makes the consent 'per-use', not 'per-window'.

    Returns the summary the consumed elevation was requested with (what the
    owner's tap showed), or None when there was no record: the gate remembers
    a seat name only when that summary is the one it built for this call
    (R6, 2026-12-02), so a request made before a change of summary cannot
    have a name remembered that his tap did not show whole.
    """
    rec = _load_elevation(tool, family_id, req_hash) or {}
    audit(
        "destructive_executed",
        tool=tool,
        family=family_id[:12],
        client=client_id[:20],
        elevation_id=rec.get("elevation_id"),
        receipt_token_id=rec.get("receipt_token_id"),
        summary=rec.get("summary"),
    )
    _delete_elevation(tool, family_id, req_hash)
    shown = rec.get("summary")
    return shown if isinstance(shown, str) else None


def revoke_all_elevations() -> int:
    """One-call local revocation: delete every elevation record."""
    count = 0
    for path in _ELEV_DIR.glob("*.json"):
        path.unlink(missing_ok=True)
        count += 1
    if count:
        audit("elevations_revoked_all", count=count)
    return count
