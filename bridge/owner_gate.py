"""The phone gate: owner-key approvals of Ring 2 proposals (wire contract v1).

Spec: ~/.sovereign/hq/lanes/runs/2026-11-02_phone-gate/CONTRACT.md (HQ, 2026-11-02).

TRUST MODEL, in one paragraph. A bearer pass alone NEVER approves anything.
Every decision carries an ECDSA P-256 signature made by the phone's owner key
over a message that names the server, the key, the exact item, the decision, the
hash of the exact payload and a single-use nonce. The public key was bound to
the pass by Anthony's own arrival tap (one decision approves pass + key), and
the server verifies against THAT binding, never against anything in the request.

WHAT THIS MODULE REFUSES TO BE. It is not a second drain. It reads proposals
only through `bridge_core.cli._SubstrateOps` (the dispatcher the `bridge`
console and the gate census use) and acts only through that dispatcher's
`approve` / `reject`. APPROVE IS NEVER COMMIT: nothing here can write to the
Stack, and the reviewer string is always `owner_key:<key_id>`.

FAIL CLOSED. Every path that raises, or that cannot read a queue, becomes a
refusal or an `unmeasured` row. Nothing here returns ok on a partial.

One thing the dispatcher does not give: `_SubstrateOps` has no "load the full
proposal" method (its `list` returns summaries without arguments), so the
payload is read from the one file the dispatcher's own listing named
(`ops.pending_dir / row["file"]`), and the wire arguments are built by the same
module function `commit` uses (`build_commit_arguments`), per substrate.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec

import session_tokens as st

SIGNING_DOMAIN = "sovstack-gate-v2"
NONCE_TTL_SECONDS = 120
MAX_LIVE_NONCES_PER_KEY = 20
INBOX_DEFAULT_LIMIT = 50
INBOX_MAX_LIMIT = 200

# Substrates whose queue can be decided from the phone: the two the `bridge`
# console routes (`bridge_core.cli._SubstrateOps`).
DECIDABLE_SUBSTRATES = ("grok", "openai")
# Substrates shown but never decidable (no drain route). Discovery adds more.
KNOWN_NOT_DECIDABLE = ("antigravity",)

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_decide_lock = threading.Lock()


class OwnerRefusal(Exception):
    """A refusal with a stable machine code. Rendered as non-2xx {"ok":false,"error":code}."""

    def __init__(self, code: str, status: int = 400, detail: str | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.detail = detail


class OwnerRequestError(ValueError):
    """The arrival request's owner key fields are wrong (HTTP 400 at the route)."""


# ── Key handling ─────────────────────────────────────────────────────────────


def key_id_for(x963: bytes) -> str:
    return hashlib.sha256(x963).hexdigest()[:16]


def validate_owner_request(scope: list[str] | None, owner_pubkey, key_id) -> tuple[str, str] | None:
    """Validate the owner fields of an arrival request (contract §2).

    Returns (pubkey_b64, key_id) to store, or None when the request carries no
    owner key AND does not ask for `owner`. Raises OwnerRequestError otherwise.
    """
    owner_asked = "owner" in (scope or [])
    if owner_pubkey is None and key_id is None:
        if owner_asked:
            raise OwnerRequestError(
                "owner scope requires owner_pubkey (base64 X9.63 P-256 point) and key_id"
            )
        return None
    if not owner_asked:
        raise OwnerRequestError(
            "owner_pubkey/key_id are only accepted when 'owner' is in requested_scope"
        )
    if not isinstance(owner_pubkey, str) or not isinstance(key_id, str):
        raise OwnerRequestError("owner_pubkey and key_id must both be strings")
    try:
        raw = base64.b64decode(owner_pubkey, validate=True)
    except (binascii.Error, ValueError):
        raise OwnerRequestError("owner_pubkey is not valid standard base64") from None
    if base64.b64encode(raw).decode() != owner_pubkey:
        raise OwnerRequestError("owner_pubkey must be canonical padded base64")
    if len(raw) != 65 or raw[0] != 0x04:
        raise OwnerRequestError("owner_pubkey must be the 65-byte uncompressed X9.63 point")
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    except Exception:  # noqa: BLE001
        raise OwnerRequestError("owner_pubkey is not a valid P-256 point") from None
    if key_id != key_id_for(raw):
        raise OwnerRequestError("key_id does not match SHA-256(owner_pubkey)[:8] in lowercase hex")
    state = st.owner_key_state(key_id)
    if state is not None:
        if bytes(state["pubkey_x963"]) != raw:
            raise OwnerRequestError("key_id is already bound to a different public key")
        if state["revoked_at"]:
            raise OwnerRequestError(
                "this owner key was revoked; a revoked key cannot be paired again"
            )
    return owner_pubkey, key_id


def signing_message(
    server_id: str,
    key_id: str,
    item_kind: str,
    substrate: str,
    item_id: str,
    decision: str,
    payload_hash: str,
    nonce: str,
    expires: int,
) -> bytes:
    """The exact bytes the phone signs (contract §6): newline-joined, no trailing newline."""
    return "\n".join(
        [
            SIGNING_DOMAIN,
            server_id,
            key_id,
            item_kind,
            substrate,
            item_id,
            decision,
            payload_hash,
            nonce,
            str(int(expires)),
        ]
    ).encode("utf-8")


def verify_signature(x963: bytes, message: bytes, sig_b64: str) -> bool:
    """ECDSA P-256 / SHA-256 over `message` (the library hashes once, as CryptoKit does)."""
    try:
        der = base64.b64decode(sig_b64, validate=True)
        pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), x963)
        pub.verify(der, message, ec.ECDSA(hashes.SHA256()))
        return True
    except InvalidSignature:
        return False
    except Exception:  # noqa: BLE001 — malformed anything is a failed signature
        return False


# ── Auth ─────────────────────────────────────────────────────────────────────


def require_owner(ctx: dict | None) -> dict:
    """ctx is check_auth()'s return: None for the MASTER token, a dict for a pass.

    The master token has no key, so it can never decide here (ctx None is
    refused, not waved through). A pass needs `owner` in its granted scope AND
    a live key bound to it."""
    if not ctx or ctx.get("status") != "ok" or "owner" not in (ctx.get("scope") or []):
        raise OwnerRefusal("no_owner_scope", 403)
    key = st.owner_key_for_token(ctx.get("token_id") or "")
    if key is None:
        raise OwnerRefusal("no_owner_key", 403)
    return key


# ── Reading the queues (only through the console's dispatcher) ───────────────


def _ops(substrate: str):
    from bridge_core.cli import _SubstrateOps

    return _SubstrateOps(substrate)


def _build_wire(substrate: str, d: dict) -> tuple[str, dict]:
    """(commit_target, arguments) exactly as `commit` would send them."""
    if substrate == "openai":
        from openai_bridge.pending_writes import Proposal, build_commit_arguments

        p = Proposal.from_dict(d)
        args = build_commit_arguments(p)
    elif substrate == "grok":
        import grok_bridge  # noqa: F401  (registers the grok-xai context, as the console does)
        from bridge_core import get_context
        from bridge_core.pending_writes import Proposal, build_commit_arguments

        p = Proposal.from_dict(d)
        args = build_commit_arguments(get_context("grok-xai"), p)
    else:
        raise OwnerRefusal("not_decidable", 403)
    if not p.commit_target:
        raise ValueError("proposal has no commit_target")
    return p.commit_target, args


def canonical_payload(tool: str, arguments: dict) -> str:
    return json.dumps(
        {"tool": tool, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def payload_hash_of(canonical: str) -> str:
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _read_proposal_file(ops, row: dict) -> dict:
    """Read the one file the dispatcher's listing named, and require it to be the row."""
    name = row.get("file")
    if not isinstance(name, str) or Path(name).name != name or not name.endswith(".json"):
        raise ValueError("listing row carries no usable file name")
    d = json.loads((Path(ops.pending_dir) / name).read_text())
    if d.get("proposal_id") != row.get("proposal_id"):
        raise ValueError("proposal file does not match its listing row")
    return d


def commit_check(substrate: str, d: dict) -> tuple[bool | None, list[str]]:
    """Would `commit` accept this proposal once approved? (addendum 1, section A)

    Calls the substrate's OWN `_precondition_check`, never a re-implementation,
    on an IN-MEMORY copy of the proposal whose status is set to "approved" (the
    status check is the only thing neutralised; the audit-hash check already
    resets lifecycle fields). Nothing is written: the check reads only, and the
    copy is discarded. Any exception -> (None, one blocker), never committable.
    """
    try:
        if substrate == "openai":
            from openai_bridge.pending_writes import Proposal, _precondition_check

            p = Proposal.from_dict(dict(d))
            p.status = "approved"
            blockers = list(_precondition_check(p))
        elif substrate == "grok":
            import grok_bridge  # noqa: F401  (registers the grok-xai context)
            from bridge_core import get_context
            from bridge_core.pending_writes import Proposal, _precondition_check

            p = Proposal.from_dict(dict(d))
            p.status = "approved"
            blockers = list(_precondition_check(get_context("grok-xai"), p))
        else:
            raise ValueError("no commit path for this substrate")
        blockers = [str(b) for b in blockers]
        return (not blockers), blockers
    except Exception as exc:  # noqa: BLE001 — fail closed: unknown is never committable
        return None, [f"commit check could not run: {type(exc).__name__}"]


def _item_from(substrate: str, ops, row: dict, *, with_commit_check: bool = False) -> dict:
    d = _read_proposal_file(ops, row)
    tool, args = _build_wire(substrate, d)
    canonical = canonical_payload(tool, args)
    extra: dict = {}
    if with_commit_check:
        # Server say-so about its current rules: NOT covered by payload_hash and
        # NOT in the signed bytes (they describe the rules, not the content).
        committable, blockers = commit_check(substrate, d)
        extra = {"committable": committable, "commit_blockers": blockers}
    return {
        **extra,
        "item_kind": "ring2",
        "substrate": substrate,
        "item_id": d["proposal_id"],
        "status": d.get("status"),
        "source_instance": d.get("source_instance"),
        "created_at": d.get("timestamp"),
        "risk_level": d.get("risk_level"),
        "tool": tool,
        "proposed_tool": d.get("tool"),
        "payload_canonical": canonical,
        "payload_hash": payload_hash_of(canonical),
        "decidable": True,
        "_reviewed_by": d.get("reviewed_by"),
    }


def _discovered_not_decidable() -> list[str]:
    """Queue directories under the sovereign root that no console route reaches."""
    import seat_identity

    from sovereign_stack.gate_census import _DIR_TO_SOURCE

    out: list[str] = []
    try:
        base = seat_identity.sovereign_root()
        for qdir in sorted(base.glob("*/pending_writes")):
            if not qdir.is_dir() or qdir.parent.name in _DIR_TO_SOURCE:
                continue
            name = re.sub(r"_(connector|bridge)$", "", qdir.parent.name)
            out.append(name)
    except Exception:  # noqa: BLE001
        pass
    return out


def _not_decidable_names() -> list[str]:
    names = list(KNOWN_NOT_DECIDABLE)
    for n in _discovered_not_decidable():
        if n not in names and n not in DECIDABLE_SUBSTRATES:
            names.append(n)
    return names


def _created_key(item: dict) -> tuple:
    """Newest-first order of inbox items by the MOMENT of created_at (the
    proposal's timestamp), then its text (2026-12-02). A text sort put a
    proposal stamped in the owner's local time with its offset (the Local Time
    Law, part 3) on the wrong side of one stamped in UTC. A naive value is UTC,
    the proposal writer's own convention (gate_census._parse_ts); an unreadable
    or missing one sorts oldest."""
    raw = item.get("created_at")
    text = str(raw or "")
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        dt = datetime.min.replace(tzinfo=timezone.utc)
    return (dt, text)


def inbox(limit: int | None = None) -> dict:
    """Pending Ring 2 items across the decidable substrates, newest first (contract §4)."""
    lim = INBOX_DEFAULT_LIMIT if limit is None else max(1, min(int(limit), INBOX_MAX_LIMIT))
    substrates: list[dict] = []
    items: list[dict] = []
    total_pending = 0
    for name in DECIDABLE_SUBSTRATES:
        entry = {"name": name, "status": "ok", "decidable": True, "pending": 0, "error": None}
        try:
            ops = _ops(name)
            pending_rows = [r for r in ops.list(None) if r.get("status") == "pending"]
            entry["pending"] = len(pending_rows)
            bad = 0
            for row in pending_rows:
                try:
                    it = _item_from(name, ops, row, with_commit_check=True)
                    if it["status"] != "pending":
                        raise ValueError("file status disagrees with listing")
                    items.append(it)
                except Exception:  # noqa: BLE001
                    bad += 1
            total_pending += entry["pending"]
            if bad:
                entry["status"] = "unmeasured"
                entry["error"] = f"{bad} pending proposal(s) could not be read or decoded"
        except Exception as exc:  # noqa: BLE001 — unreadable queue is unmeasured, never zero
            entry.update(
                status="unmeasured", pending=None, error=f"{type(exc).__name__}: {exc}"[:300]
            )
        substrates.append(entry)
    for name in _not_decidable_names():
        substrates.append(
            {
                "name": name,
                "status": "unmeasured",
                "decidable": False,
                "pending": None,
                "error": "no console dispatcher routes this substrate; its queue cannot be read or decided from here",
            }
        )
    items.sort(key=_created_key, reverse=True)
    shown = items[:lim]
    for it in shown:
        it.pop("_reviewed_by", None)
    return {
        "server_id": st.get_server_id(),
        "substrates": substrates,
        "items": shown,
        "coverage": {
            "shown": len(shown),
            "total_pending": total_pending,
            "truncated": len(shown) < total_pending,
        },
    }


def _current_item(substrate: str, item_id: str, *, require_pending: bool = True):
    """(ops, item) for one proposal, found by EXACT id in the dispatcher's listing."""
    if substrate not in DECIDABLE_SUBSTRATES:
        raise OwnerRefusal(
            "not_decidable" if substrate in _not_decidable_names() else "unknown_item",
            403 if substrate in _not_decidable_names() else 404,
        )
    if not isinstance(item_id, str) or not _UUID_RE.match(item_id):
        raise OwnerRefusal("unknown_item", 404)
    try:
        ops = _ops(substrate)
        rows = [r for r in ops.list(None) if r.get("proposal_id") == item_id]
    except Exception as exc:  # noqa: BLE001
        raise OwnerRefusal("server_error", 503, f"queue unreadable: {type(exc).__name__}") from exc
    if len(rows) != 1:
        raise OwnerRefusal("unknown_item", 404)
    try:
        item = _item_from(substrate, ops, rows[0])
    except Exception as exc:  # noqa: BLE001
        raise OwnerRefusal(
            "server_error", 500, f"proposal unreadable: {type(exc).__name__}"
        ) from exc
    if require_pending and item["status"] != "pending":
        raise OwnerRefusal("not_pending", 409)
    return ops, item


# ── Nonce (contract §5) ──────────────────────────────────────────────────────


def issue_nonce(key: dict, item_kind: str, substrate: str, item_id: str) -> dict:
    if item_kind != "ring2":
        raise OwnerRefusal("unknown_item", 404)
    _, item = _current_item(substrate, item_id)
    now = int(time.time())
    nonce = secrets.token_hex(16)
    expires = now + NONCE_TTL_SECONDS
    with st._connect() as conn:
        conn.execute("DELETE FROM owner_nonces WHERE expires < ?", (now - 3600,))
        live = conn.execute(
            "SELECT COUNT(*) c FROM owner_nonces WHERE key_id = ? AND consumed_at IS NULL"
            " AND expires >= ?",
            (key["key_id"], now),
        ).fetchone()["c"]
        if live >= MAX_LIVE_NONCES_PER_KEY:
            raise OwnerRefusal("rate_limited", 429)
        conn.execute(
            "INSERT INTO owner_nonces (nonce, key_id, item_kind, substrate, item_id,"
            " payload_hash, expires, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                nonce,
                key["key_id"],
                item_kind,
                substrate,
                item_id,
                item["payload_hash"],
                expires,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
    return {
        "server_id": st.get_server_id(),
        "key_id": key["key_id"],
        "nonce": nonce,
        "expires": expires,
        "payload_hash": item["payload_hash"],
    }


def _claim_nonce(nonce: str) -> bool:
    """Atomic single use: exactly one caller can flip consumed_at."""
    with st._connect() as conn:
        cur = conn.execute(
            "UPDATE owner_nonces SET consumed_at = ? WHERE nonce = ? AND consumed_at IS NULL",
            (datetime.now(timezone.utc).isoformat(), nonce),
        )
        return cur.rowcount == 1


# ── Decide (contract §6) ─────────────────────────────────────────────────────


def decide(key: dict, body: dict) -> dict:
    """Server order: scope+key (done by the caller) -> nonce -> payload -> signature
    -> pending -> approve|reject. The nonce is claimed as soon as it has been found
    live and bound to this key/item, so EVERY later failure (payload_changed,
    bad_signature, not_pending ...) has already spent it: no retry on one nonce."""
    with _decide_lock:
        return _decide_locked(key, body)


def _decide_locked(key: dict, body: dict) -> dict:
    if not isinstance(body, dict):
        raise OwnerRefusal("bad_request", 400)
    kind, substrate, item_id = body.get("item_kind"), body.get("substrate"), body.get("item_id")
    decision, nonce = body.get("decision"), body.get("nonce")
    expires, claimed_hash, sig = (
        body.get("expires"),
        body.get("payload_hash"),
        body.get("signature"),
    )
    if decision not in ("approve", "deny"):
        raise OwnerRefusal("bad_request", 400, "decision must be approve or deny")
    for v in (kind, substrate, item_id, nonce, claimed_hash, sig):
        if not isinstance(v, str) or not v:
            raise OwnerRefusal("bad_request", 400)
    if isinstance(expires, bool) or not isinstance(expires, int):
        raise OwnerRefusal("bad_request", 400, "expires must be an integer")
    if kind != "ring2":
        raise OwnerRefusal("unknown_item", 404)
    # Decidability is a property of the substrate, so it is settled before a nonce
    # is even looked at (a nonce for a not-decidable queue can never exist).
    if substrate not in DECIDABLE_SUBSTRATES:
        listed = substrate in _not_decidable_names()
        raise OwnerRefusal("not_decidable" if listed else "unknown_item", 403 if listed else 404)

    now = int(time.time())
    with st._connect() as conn:
        row = conn.execute("SELECT * FROM owner_nonces WHERE nonce = ?", (nonce,)).fetchone()
    if row is None or row["consumed_at"] is not None:
        raise OwnerRefusal("bad_nonce", 400)
    if row["expires"] < now:
        _claim_nonce(nonce)
        raise OwnerRefusal("nonce_expired", 400)
    if (
        row["key_id"] != key["key_id"]
        or row["item_kind"] != kind
        or row["substrate"] != substrate
        or row["item_id"] != item_id
        or row["expires"] != expires
    ):
        raise OwnerRefusal("nonce_mismatch", 400)
    if not _claim_nonce(nonce):
        raise OwnerRefusal("bad_nonce", 400)

    ops, item = _current_item(substrate, item_id, require_pending=False)
    if claimed_hash != item["payload_hash"] or row["payload_hash"] != item["payload_hash"]:
        raise OwnerRefusal("payload_changed", 409)

    message = signing_message(
        st.get_server_id(),
        key["key_id"],
        kind,
        substrate,
        item_id,
        decision,
        claimed_hash,
        nonce,
        row["expires"],
    )
    if not verify_signature(key["pubkey_x963"], message, sig):
        raise OwnerRefusal("bad_signature", 403)

    if item["status"] != "pending":
        raise OwnerRefusal("not_pending", 409)

    by = f"owner_key:{key['key_id']}"
    try:
        if decision == "approve":
            ops.approve(item_id, by)
        else:
            ops.reject(item_id, "denied from phone", by, False)
    except (ValueError, FileNotFoundError) as exc:
        raise OwnerRefusal("not_pending", 409, str(exc)[:200]) from exc
    except Exception as exc:  # noqa: BLE001
        raise OwnerRefusal("server_error", 500, f"decision failed: {type(exc).__name__}") from exc

    # Read the outcome back from the store; never echo what we meant to write.
    _, after = _current_item(substrate, item_id, require_pending=False)
    expected = "approved" if decision == "approve" else "rejected"
    if after["status"] != expected or after.get("_reviewed_by") != by:
        raise OwnerRefusal("server_error", 500, "read-back did not match the decision")
    return {
        "ok": True,
        "server_id": st.get_server_id(),
        "key_id": key["key_id"],
        "item_id": item_id,
        "status": after["status"],
        "reviewed_by": after["_reviewed_by"],
    }
