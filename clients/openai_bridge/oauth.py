from __future__ import annotations

"""
OAuth 2.1 + PKCE + Dynamic Client Registration shim for the OpenAI bridge.

Ported from grok_bridge/oauth.py. ChatGPT's MCP connector (openai-mcp/1.0.0)
does the modern MCP authorization flow: it sends no static bearer, expects a
401 carrying a WWW-Authenticate resource_metadata pointer, then walks
discovery -> dynamic client registration -> authorize -> token, and finally
connects to /openai/sse with the issued Bearer token. This module presents
that OAuth surface and maps issued tokens back to the chatgpt-openai-bridge
substrate via the identity gate. The rest of the bridge pipeline is unchanged.

What this adds over the grok port:
  - Dynamic Client Registration (RFC 7591) at POST /openai/oauth/register.
    grok relied on a pre-registered client in oauth_clients.json; ChatGPT
    self-registers, so we mint client_ids on demand (validated, https-only
    redirect_uris).
  - Storage hardened: oauth dir 0700, code/token/client files 0600.

Endpoints (wired in sse_server.py):
  GET  /openai/oauth/authorize                          — consent page
  POST /openai/oauth/authorize                          — issue code, redirect
  POST /openai/oauth/token                              — exchange code (PKCE)
  POST /openai/oauth/register                           — RFC 7591 DCR
  GET  /openai/.well-known/oauth-authorization-server   — RFC 8414 AS metadata
  GET  /openai/.well-known/oauth-protected-resource     — RFC 9728 RS metadata

Storage:
  ~/.sovereign/openai_bridge/oauth/codes/<code>.json    — pending auth codes
  ~/.sovereign/openai_bridge/oauth/tokens/<token>.json  — issued access tokens
  ~/.sovereign/openai_bridge/oauth_clients.json         — registered clients

Sign-in is CLOSED by default (the hardening of 2026-12-18, HQ):
  - authorize (GET and POST) and register answer 404 with a fixed body, create
    no state, write nothing, and log one line, unless OPENAI_BRIDGE_SIGNIN_OPEN
    is exactly "true" in the process environment (read on every request).
  - the token endpoint still answers, but while closed it turns no stored code
    into a pass. Passes already issued keep authenticating
    (is_valid_oauth_token is unchanged).
  - when the owner opens the switch, an approval POST must carry the one-time
    value the consent page handed out, from the same browser (cookie),
    unexpired and unused; the code is minted from what the server stored at
    GET, never from posted fields. This proves the page was shown; it does NOT
    prove the owner approved (no phone tap, unlike the Claude and Gemini
    doors). That gap is named in tests/test_walls_signin_closed.py.

Security notes:
  - Public clients (no client_secret), PKCE S256 preferred ('plain' tolerated
    with a warning, for compatibility).
  - Codes are single-use, 10-min TTL.
  - Tokens are long-lived for parity with the grok seat (no expiry yet;
    rotation/refresh is a deliberate Phase 2 follow-up, not required for the
    initial handshake). is_valid_oauth_token still honours TOKEN_TTL_SECONDS
    if a future config sets it > 0.
  - DCR validates redirect_uris (must be present and https) before issuing a
    client_id.
"""

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import tempfile
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sovereign_stack.provenance import default_sovereign_root
from sovereign_stack.public_address import door_address, door_not_set_up
from typing import Optional

from bridge_core import register_token_validator

logger = logging.getLogger(__name__)

# ── Config ────────────────────────────────────────────────────────────────────

_OPENAI_DIR = default_sovereign_root() / "openai_bridge"
_OAUTH_DIR = _OPENAI_DIR / "oauth"
_CODES_DIR = _OAUTH_DIR / "codes"
_TOKENS_DIR = _OAUTH_DIR / "tokens"
_CLIENTS_FILE = _OPENAI_DIR / "oauth_clients.json"

CODE_TTL_SECONDS = 600          # 10 minutes
TOKEN_TTL_SECONDS = 0           # 0 = never expires (parity w/ grok; Phase 2 rotates)
SUBSTRATE = "chatgpt-openai-bridge"

# Issuer used in discovery metadata. The MCP server itself is at /openai/sse;
# the OAuth AS is at the parent path.
# The owner's own address: OPENAI_BRIDGE_ISSUER, else PUBLIC_BASE_URL + "/openai",
# else None: the door is not set up and publishes nothing (2026-12-22,
# sovereign_stack.public_address). Read once, at import.
BRIDGE_ISSUER = door_address("openai")


def resource_metadata_url() -> Optional[str]:
    """Where a refused caller is told to look for the sign-in details; None when
    the door is not set up, and the refusal then names no address."""
    if BRIDGE_ISSUER is None:
        return None
    return f"{BRIDGE_ISSUER}/.well-known/oauth-protected-resource"


# ── Sign-in switch (the hardening of 2026-12-18, HQ) ──────────────────────────
# Default CLOSED. Only the exact value "true" opens it; anything else, unset
# included, is closed. Read on every request, so the owner can close it again
# without a code change (a restart re-reads the plist's environment).
SIGNIN_SWITCH_ENV = "OPENAI_BRIDGE_SIGNIN_OPEN"
# The same words Starlette answers an unknown path with, so a closed handler
# and a closed dispatch look the same from outside.
CLOSED_BODY = "Not Found"


def signin_open() -> bool:
    """True only when the owner has set the switch to exactly "true"."""
    return os.environ.get(SIGNIN_SWITCH_ENV) == "true"


# ── Limits (each: who, why, measured from, what happens when reached) ─────────
# MAX_OAUTH_BODY_BYTES. Set by HQ, 2026-12-18 (the hardening). Why: these routes
# take bodies from callers with no credential, and the old reader joined every
# chunk with no ceiling. Measured from: the largest legitimate body in this
# door's existing tests is the token exchange, 242 bytes
# (tests/test_signin_presented_values.py); a realistic ChatGPT registration is
# under 1 KiB. 64 KiB is the ceiling the Claude and Gemini doors already use
# (claude_bridge/oauth.py MAX_OAUTH_BODY_BYTES), so the four doors agree.
# When reached: the caller gets 413 "request body too large", nothing is
# parsed or written, and the log says "body limit reached".
MAX_OAUTH_BODY_BYTES = 64 * 1024

# MAX_REGISTERED_CLIENTS. Set by HQ, 2026-12-18 (the hardening). Why: every
# registration used to add a permanent record with no cap. Measured from: one
# connector per owner is the expected use of this door; 50 mirrors the Claude door's
# cap (claude_bridge/oauth.py MAX_REGISTERED_CLIENTS). When reached: the caller
# is not refused: the OLDEST client registered by this route (registered_by
# "dcr") that holds no pass in the tokens folder is dropped to make room, and
# the log says "client registry full" with its id. A client that holds a pass
# (the owner's own connector) and a client entered by hand are never dropped.
# Only when every candidate holds a pass is the caller refused, with 429
# registration_limit_reached, nothing written, and the log saying "client
# registry limit reached" (HQ review of the first build, 2026-12-18).
MAX_REGISTERED_CLIENTS = 50

# CONSENT_TTL_SECONDS. Set by HQ, 2026-12-18 (the hardening). Why: a one-time
# value handed out by the consent page must not live forever. Measured from:
# the code lifetime this module already uses (CODE_TTL_SECONDS, 10 minutes),
# which is how long the owner has between page and code anyway. When reached:
# the approval POST is refused with 400 and the log says the value expired.
CONSENT_TTL_SECONDS = CODE_TTL_SECONDS

# MAX_PENDING_CONSENTS. Set by HQ, 2026-12-18 (the hardening). Why: each consent
# page load (only while the switch is open) holds one small entry in memory
# until it is used or expires; this bounds that memory. Measured from: the
# flow, not from live use: the owner's
# sign-in is one or two page loads, so 20 is room for four addresses at their
# per-address bound. When reached (after expired entries are pruned): the
# OLDEST pending entry is dropped and the new one admitted, and the log says
# "pending sign-in store full" with the count. A pending entry is a one-time
# value with a ten-minute life, so dropping it costs its holder one page
# reload. Nobody is refused for the store being full: that was a shared cap one
# caller could fill for everyone (HQ review of the first build, 2026-12-18).
MAX_PENDING_CONSENTS = 20

# MAX_PENDING_PER_ADDRESS. Set by HQ, 2026-12-18 (review of the first build). Why: so
# one caller cannot fill the store and push out everyone else's pending
# sign-ins. The address is the tunnel's cf-connecting-ip header when present,
# else the peer address (_requester_address). Measured from: one sign-in
# attempt loads the consent page once; 5 allows five attempts inside one
# ten-minute life, half the burst of 10 OAuth requests per address the Claude
# and Gemini doors already allow (sse_server.py _CLAUDE_OAUTH_BURST), and a
# quarter of MAX_PENDING_CONSENTS, so one address can never hold the store.
# When reached: that address alone gets 429 "too many pending sign-ins from
# this address", nothing is stored, and the log says "pending sign-in limit
# per address reached".
MAX_PENDING_PER_ADDRESS = 5

CONSENT_COOKIE = "openai_oauth_consent"
_CONSENT_ID_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")  # secrets.token_urlsafe(32)
# consent_id -> {"cookie_sha256", "created", and the request's own params}.
# In memory on purpose: the SSE server runs one worker, and a restart
# dropping unfinished sign-ins is the safe direction.
_PENDING_CONSENTS: dict[str, dict] = {}


# ── Private storage: folders 0700, files 0600, writes atomic ─────────────────


def _private_dirs() -> tuple[Path, ...]:
    """The folders this door writes in, read at call time (tests repoint them)."""
    return (_OAUTH_DIR.parent, _OAUTH_DIR, _CODES_DIR, _TOKENS_DIR, _CLIENTS_FILE.parent)


def _ensure_private_dirs() -> None:
    """Make every storage folder exist and be 0700, even if it existed looser.
    mkdir's mode is masked by the umask and ignored for an existing folder, so
    the chmod is what makes it true."""
    for d in _private_dirs():
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(d, 0o700)


try:
    _ensure_private_dirs()
except OSError as _e:  # never block import; the next write tries again and raises
    logger.warning("could not prepare private OAuth folders: %s", _e)


def _write_secure(path: Path, text: str) -> None:
    """Write a file atomically with mode 0600: a temporary file made 0600 in
    the same folder, then os.replace over the target. A file that already
    existed with a looser mode is replaced by a 0600 one; a write that dies
    part way leaves the old file whole and no temporary file behind."""
    _ensure_private_dirs()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# ── Client registry + Dynamic Client Registration (RFC 7591) ──────────────────


def _load_clients() -> dict:
    if not _CLIENTS_FILE.exists():
        return {}
    try:
        return json.loads(_CLIENTS_FILE.read_text())
    except json.JSONDecodeError as e:
        logger.error("oauth_clients.json malformed: %s", e)
        return {}


def _save_clients(clients: dict) -> None:
    _write_secure(_CLIENTS_FILE, json.dumps(clients, indent=2))


def _clients_holding_a_pass() -> Optional[set]:
    """client_ids named by any pass in the tokens folder, or None when any pass
    file could not be read (then nobody can be shown to hold no pass, so
    nothing is dropped). A client in the set is never dropped to make room."""
    holders = set()
    folder = _TOKENS_DIR
    if not folder.is_dir():
        return holders
    for path in folder.glob("*.json"):
        try:
            cid = json.loads(path.read_text()).get("client_id")
        except (OSError, ValueError, AttributeError):
            logger.warning(
                "OpenAI door: could not read pass file %s; no client will be dropped", path.name
            )
            return None
        if isinstance(cid, str):
            holders.add(cid)
    return holders


def _is_known_client(client_id: str) -> bool:
    return client_id in _load_clients()


def _redirect_uri_allowed(client_id: str, redirect_uri: str) -> bool:
    """Check redirect_uri matches one of the registered patterns for this client."""
    clients = _load_clients()
    client = clients.get(client_id, {})
    patterns = client.get("redirect_uri_patterns", [])
    for pat in patterns:
        if redirect_uri == pat or redirect_uri.startswith(pat):
            return True
    return False


# ── Storage primitives ───────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── A presented value never chooses a file ───────────────────────────────────
# A code or access pass that a caller presents becomes a file name only when it
# has exactly the shape this module mints; anything else (a separator, a parent
# segment, an absolute path, a NUL, an over-long or empty value, a non-str) is
# "not found" before any path is built. Shapes, from the minting lines:
#   code     secrets.token_urlsafe(32)   (_authorize_post)
#   access   secrets.token_hex(32)       (handle_token)
# Behind that, a built path whose parent is not the storage folder, or whose
# name is not exactly "<value>.json", is refused too. Folders are read at call
# time (tests point them elsewhere).
_CODE_SHAPE = re.compile(r"[A-Za-z0-9_-]{43}")
_ACCESS_SHAPE = re.compile(r"[0-9a-f]{64}")


def _contained(folder: Path, name: str) -> Optional[Path]:
    """The path <folder>/<name>.json, or None unless it sits directly in folder."""
    path = folder / f"{name}.json"
    if path.parent != folder or path.name != f"{name}.json":
        return None
    return path


def _presented_path(folder: Path, value, shape: re.Pattern) -> Optional[Path]:
    """The storage path for a presented value, or None if it is not the shape."""
    if type(value) is not str or shape.fullmatch(value) is None:
        return None
    return _contained(folder, value)


def _minted_path(folder: Path, value) -> Path:
    """For writers, always given a value this module minted: the containment
    check alone, and a refused write raises (never a silent no-op)."""
    path = _contained(folder, value) if type(value) is str else None
    if path is None:
        raise ValueError("refused to store a record outside its storage folder")
    return path


def _save_code(code: str, data: dict) -> None:
    _write_secure(_minted_path(_CODES_DIR, code), json.dumps(data, indent=2))


def _load_code(code: str) -> Optional[dict]:
    path = _presented_path(_CODES_DIR, code, _CODE_SHAPE)
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return None


def _delete_code(code: str) -> None:
    path = _presented_path(_CODES_DIR, code, _CODE_SHAPE)
    if path is not None and path.exists():
        path.unlink()


def _save_token(token: str, data: dict) -> None:
    _write_secure(_minted_path(_TOKENS_DIR, token), json.dumps(data, indent=2))


def _load_token(token: str) -> Optional[dict]:
    path = _presented_path(_TOKENS_DIR, token, _ACCESS_SHAPE)
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except json.JSONDecodeError:
        return None


# ── PKCE ──────────────────────────────────────────────────────────────────────


def _verify_pkce(code_verifier: str, code_challenge: str, method: str) -> bool:
    """Verify PKCE per RFC 7636."""
    if not code_verifier or not code_challenge:
        return False
    if method == "S256":
        h = hashlib.sha256(code_verifier.encode("ascii")).digest()
        derived = base64.urlsafe_b64encode(h).decode("ascii").rstrip("=")
        return secrets.compare_digest(derived, code_challenge)
    if method == "plain":
        logger.warning("PKCE method=plain accepted for compatibility; prefer S256")
        return secrets.compare_digest(code_verifier, code_challenge)
    return False


# ── Token validator (registered with identity_gate at module import) ─────────


def is_valid_oauth_token(token: str) -> bool:
    """Return True if the presented bearer token was issued by this OAuth shim."""
    data = _load_token(token)
    if data is None:
        return False
    if data.get("substrate") != SUBSTRATE:
        return False
    if TOKEN_TTL_SECONDS > 0:
        try:
            issued_at = datetime.fromisoformat(data["issued_at"])
        except (ValueError, KeyError):
            return False
        if _now() - issued_at > timedelta(seconds=TOKEN_TTL_SECONDS):
            return False
    return True


register_token_validator(SUBSTRATE, is_valid_oauth_token)


# ── ASGI helpers ──────────────────────────────────────────────────────────────


async def _send_json(send, status: int, body_dict: dict) -> None:
    body = json.dumps(body_dict).encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
        ],
    })
    await send({"type": "http.response.body", "body": body})


async def _send_html(send, status: int, html: str, extra_headers=()) -> None:
    body = html.encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"text/html; charset=utf-8"),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", b"no-store"),
            *extra_headers,
        ],
    })
    await send({"type": "http.response.body", "body": body})


async def _send_text(send, status: int, text: str) -> None:
    body = text.encode()
    await send({
        "type": "http.response.start",
        "status": status,
        "headers": [
            (b"content-type", b"text/plain; charset=utf-8"),
            (b"content-length", str(len(body)).encode()),
        ],
    })
    await send({"type": "http.response.body", "body": body})


async def _redirect(send, url: str) -> None:
    await send({
        "type": "http.response.start",
        "status": 302,
        "headers": [
            (b"location", url.encode()),
            (b"content-length", b"0"),
            (b"cache-control", b"no-store"),
        ],
    })
    await send({"type": "http.response.body", "body": b""})


class _BodyTooLarge(Exception):
    """A request body passed MAX_OAUTH_BODY_BYTES."""


async def _read_body(receive) -> bytes:
    """Read the body with a hard ceiling (MAX_OAUTH_BODY_BYTES)."""
    parts: list[bytes] = []
    size = 0
    while True:
        msg = await receive()
        chunk = msg.get("body", b"")
        size += len(chunk)
        if size > MAX_OAUTH_BODY_BYTES:
            raise _BodyTooLarge()
        parts.append(chunk)
        if not msg.get("more_body", False):
            break
    return b"".join(parts)


def _declared_length(scope) -> Optional[int]:
    for k, v in scope.get("headers") or []:
        if k.lower() == b"content-length":
            try:
                return int(v)
            except ValueError:
                return None
    return None


async def _read_body_or_413(scope, receive, send) -> Optional[bytes]:
    """The body, or None after answering 413 and logging that the limit was
    reached. A declared Content-Length over the limit is refused unread."""
    declared = _declared_length(scope)
    try:
        if declared is not None and declared > MAX_OAUTH_BODY_BYTES:
            raise _BodyTooLarge()
        return await _read_body(receive)
    except _BodyTooLarge:
        logger.warning(
            "OpenAI door: body limit reached on %s (limit %d bytes); refused with 413",
            scope.get("path", "?"), MAX_OAUTH_BODY_BYTES,
        )
        await _send_text(send, 413, f"request body too large (limit {MAX_OAUTH_BODY_BYTES} bytes)")
        return None


async def _refuse_closed(scope, send) -> None:
    """Answer a closed sign-in route: fixed 404, nothing read, nothing written."""
    logger.warning(
        "OpenAI door: sign-in refused because sign-ins are closed (%s %s; %s is not \"true\")",
        scope.get("method", "?"), scope.get("path", "?"), SIGNIN_SWITCH_ENV,
    )
    await _send_text(send, 404, CLOSED_BODY)


def _cookie(scope, name: str) -> str:
    for k, v in scope.get("headers") or []:
        if k.lower() != b"cookie":
            continue
        for part in v.decode("latin-1").split(";"):
            key, _, value = part.strip().partition("=")
            if key == name:
                return value
    return ""


def _requester_address(scope) -> str:
    """The caller's address: the tunnel's cf-connecting-ip header when the
    request carries it, else the peer address, else "unknown"."""
    for k, v in scope.get("headers") or []:
        if k.lower() == b"cf-connecting-ip":
            ip = v.decode("latin-1").strip()
            if ip:
                return ip
    client = scope.get("client")
    if client:
        return str(client[0])
    return "unknown"


def _prune_consents() -> None:
    now = _now()
    for cid in [c for c, e in _PENDING_CONSENTS.items()
                if now - e["created"] > timedelta(seconds=CONSENT_TTL_SECONDS)]:
        _PENDING_CONSENTS.pop(cid, None)


def _take_consent(consent_id, cookie_value: str) -> Optional[dict]:
    """Consume a one-time value. It is removed first, so a failed attempt
    spends it too; then it must be unexpired and match this browser's cookie."""
    if type(consent_id) is not str or _CONSENT_ID_SHAPE.fullmatch(consent_id) is None:
        return None
    entry = _PENDING_CONSENTS.pop(consent_id, None)
    if entry is None:
        return None
    if _now() - entry["created"] > timedelta(seconds=CONSENT_TTL_SECONDS):
        logger.warning("OpenAI door: approval refused: the one-time value expired")
        return None
    presented = hashlib.sha256(cookie_value.encode()).hexdigest()
    if not cookie_value or not secrets.compare_digest(presented, entry["cookie_sha256"]):
        logger.warning("OpenAI door: approval refused: the one-time value is from another browser")
        return None
    return entry


def _q(scope: dict) -> dict:
    """Parse query string from ASGI scope."""
    raw = scope.get("query_string", b"").decode()
    return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}


# ── Dynamic Client Registration endpoint (RFC 7591) ───────────────────────────


async def handle_register(scope, receive, send) -> None:
    """
    POST /openai/oauth/register — RFC 7591 Dynamic Client Registration.

    ChatGPT's connector self-registers before the authorize step. We accept the
    client metadata, validate redirect_uris (must be present and https), mint a
    public client_id, persist it, and return the registration response.
    """
    if not signin_open():
        await _refuse_closed(scope, send)
        return
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("openai"))
        return
    if scope.get("method", "POST") != "POST":
        await _send_json(send, 405, {"error": "method_not_allowed"})
        return

    raw = await _read_body_or_413(scope, receive, send)
    if raw is None:
        return
    try:
        meta = json.loads(raw.decode() or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        await _send_json(send, 400, {
            "error": "invalid_client_metadata",
            "error_description": "Body must be a JSON object",
        })
        return

    if not isinstance(meta, dict):
        await _send_json(send, 400, {
            "error": "invalid_client_metadata",
            "error_description": "Body must be a JSON object",
        })
        return
    redirect_uris = meta.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        await _send_json(send, 400, {
            "error": "invalid_redirect_uri",
            "error_description": "redirect_uris (non-empty array) is required",
        })
        return
    for uri in redirect_uris:
        if not isinstance(uri, str) or not uri.startswith("https://"):
            await _send_json(send, 400, {
                "error": "invalid_redirect_uri",
                "error_description": f"redirect_uri must be https: {uri!r}",
            })
            return

    clients = _load_clients()
    while len(clients) >= MAX_REGISTERED_CLIENTS:
        holders = _clients_holding_a_pass()
        candidates = [] if holders is None else [
            cid for cid, rec in clients.items()
            if isinstance(rec, dict) and rec.get("registered_by") == "dcr" and cid not in holders
        ]
        if not candidates:
            break
        oldest = min(candidates, key=lambda c: clients[c].get("client_id_issued_at") or 0)
        clients.pop(oldest)
        logger.warning(
            "OpenAI door: client registry full (%d of %d); dropped the oldest client with no "
            "pass, %s, to admit a new registration",
            MAX_REGISTERED_CLIENTS, MAX_REGISTERED_CLIENTS, oldest,
        )
    if len(clients) >= MAX_REGISTERED_CLIENTS:
        logger.warning(
            "OpenAI door: client registry limit reached (%d of %d, every droppable client "
            "holds a pass); registration refused with 429",
            len(clients), MAX_REGISTERED_CLIENTS,
        )
        await _send_json(send, 429, {
            "error": "registration_limit_reached",
            "error_description": (
                f"Client registry limit reached ({MAX_REGISTERED_CLIENTS}). "
                "The owner prunes oauth_clients.json by hand."
            ),
        })
        return

    client_id = "openai-" + secrets.token_urlsafe(16)
    issued_at = int(_now().timestamp())
    record = {
        "client_id": client_id,
        "client_name": meta.get("client_name", "ChatGPT MCP connector"),
        "redirect_uri_patterns": redirect_uris,
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "scope": meta.get("scope", "ring1"),
        "client_id_issued_at": issued_at,
        "registered_by": "dcr",
    }
    clients[client_id] = record
    _save_clients(clients)
    logger.info("OAuth DCR: registered client_id=%s redirect_uris=%s",
                client_id, redirect_uris)

    # RFC 7591 registration response
    response = {
        "client_id": client_id,
        "client_id_issued_at": issued_at,
        "redirect_uris": redirect_uris,
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code"],
        "response_types": ["code"],
        "client_name": record["client_name"],
        "scope": record["scope"],
    }
    await _send_json(send, 201, response)


# ── Authorize endpoint ───────────────────────────────────────────────────────


async def handle_authorize(scope, receive, send) -> None:
    if not signin_open():
        await _refuse_closed(scope, send)
        return
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("openai"))
        return
    method = scope.get("method", "GET")
    if method == "GET":
        await _authorize_get(scope, send)
    elif method == "POST":
        await _authorize_post(scope, receive, send)
    else:
        await _send_text(send, 405, "Method not allowed")


async def _authorize_get(scope, send) -> None:
    q = _q(scope)
    client_id = q.get("client_id", "")
    redirect_uri = q.get("redirect_uri", "")
    response_type = q.get("response_type", "")
    code_challenge = q.get("code_challenge", "")
    code_challenge_method = q.get("code_challenge_method", "plain")
    state = q.get("state", "")
    scope_str = q.get("scope", "")

    if response_type != "code":
        await _send_text(send, 400, "unsupported_response_type — must be 'code'")
        return
    if not _is_known_client(client_id):
        await _send_text(send, 400, f"unknown_client: {client_id}")
        return
    if not redirect_uri:
        await _send_text(send, 400, "redirect_uri required")
        return
    if not _redirect_uri_allowed(client_id, redirect_uri):
        await _send_text(send, 400, f"redirect_uri not allowed for client {client_id}")
        return
    # PKCE is optional: ChatGPT's platform setup flow does not send a
    # code_challenge. Validate the method only if a challenge IS present;
    # otherwise allow the auth-code flow without PKCE. Redirect-uri binding,
    # the consent gate, and single-use short-TTL codes remain the protections.
    if code_challenge and code_challenge_method not in ("S256", "plain"):
        await _send_text(send, 400, "code_challenge_method must be S256 or plain")
        return

    _prune_consents()
    address = _requester_address(scope)
    held = sum(1 for e in _PENDING_CONSENTS.values() if e.get("address") == address)
    if held >= MAX_PENDING_PER_ADDRESS:
        logger.warning(
            "OpenAI door: pending sign-in limit per address reached (%s holds %d of %d); "
            "consent page refused with 429",
            address, held, MAX_PENDING_PER_ADDRESS,
        )
        await _send_text(
            send, 429,
            "too many pending sign-ins from this address; finish or wait a few minutes",
        )
        return
    while len(_PENDING_CONSENTS) >= MAX_PENDING_CONSENTS:
        oldest = min(_PENDING_CONSENTS, key=lambda c: _PENDING_CONSENTS[c]["created"])
        _PENDING_CONSENTS.pop(oldest, None)
        logger.warning(
            "OpenAI door: pending sign-in store full (%d of %d); dropped the oldest pending "
            "sign-in to admit a new one",
            MAX_PENDING_CONSENTS, MAX_PENDING_CONSENTS,
        )
    consent_id = secrets.token_urlsafe(32)
    cookie_value = secrets.token_urlsafe(32)
    _PENDING_CONSENTS[consent_id] = {
        "cookie_sha256": hashlib.sha256(cookie_value.encode()).hexdigest(),
        "created": _now(),
        "address": address,
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "state": state,
        "scope": scope_str,
    }
    set_cookie = (
        f"{CONSENT_COOKIE}={cookie_value}; Path=/openai/oauth/authorize; "
        f"Max-Age={CONSENT_TTL_SECONDS}; HttpOnly; Secure; SameSite=Strict"
    ).encode()

    safe_client = _esc(client_id)
    safe_redirect = _esc(redirect_uri)
    safe_scope = _esc(scope_str or "default (Ring 1 read access)")

    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Approve ChatGPT Bridge — Sovereign Stack</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 560px;
       margin: 4em auto; padding: 0 1.2em; line-height: 1.55; color: #1a1a1a; }}
h1 {{ font-size: 1.4em; margin-bottom: 0.4em; }}
.card {{ border: 1px solid #d8d8d8; border-radius: 10px; padding: 2em;
        background: #fafafa; }}
dl {{ margin: 1.2em 0; }}
dt {{ font-weight: 600; margin-top: 0.6em; color: #555; font-size: 0.85em;
      text-transform: uppercase; letter-spacing: 0.04em; }}
dd {{ margin: 0.2em 0 0.4em 0; }}
code {{ background: #ececec; padding: 0.15em 0.45em; border-radius: 4px;
        font-size: 0.92em; word-break: break-all; }}
button {{ background: #111; color: #fff; border: none; padding: 0.8em 1.6em;
         border-radius: 6px; cursor: pointer; font-size: 1em; margin-right: 0.5em;
         font-weight: 500; }}
button.deny {{ background: #888; }}
button:hover {{ opacity: 0.9; }}
.muted {{ color: #666; font-size: 0.9em; }}
</style>
</head>
<body>
<div class="card">
<h1>Approve ChatGPT Bridge access</h1>
<p>The Sovereign Stack received an OAuth authorization request from the
ChatGPT / OpenAI MCP connector.</p>
<dl>
<dt>Client</dt><dd><code>{safe_client}</code></dd>
<dt>Substrate identity</dt><dd><code>chatgpt-openai-bridge</code></dd>
<dt>Scope requested</dt><dd><code>{safe_scope}</code></dd>
<dt>Redirect target</dt><dd><code>{safe_redirect}</code></dd>
</dl>
<p class="muted">If this came from the ChatGPT connector you just added, click Approve.
The issued access token will be sent to OpenAI and used as the
<code>Authorization: Bearer</code> header on every connection to <code>/openai/sse</code>.
You can revoke later by deleting the token file under
<code>~/.sovereign/openai_bridge/oauth/tokens/</code>.</p>
<form method="post" action="/openai/oauth/authorize">
<input type="hidden" name="consent_id" value="{_esc(consent_id)}"/>
<button type="submit" name="action" value="approve">Approve</button>
<button type="submit" name="action" value="deny" class="deny">Deny</button>
</form>
</div>
</body>
</html>"""
    await _send_html(send, 200, html, extra_headers=((b"set-cookie", set_cookie),))


async def _authorize_post(scope, receive, send) -> None:
    body = await _read_body_or_413(scope, receive, send)
    if body is None:
        return
    form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8", "replace")).items()}

    # Only the action and the one-time value are taken from the POST. Every
    # other field comes from what the GET stored, so a posted redirect,
    # client, challenge or scope can never retarget the code.
    consent = _take_consent(form.get("consent_id", ""), _cookie(scope, CONSENT_COOKIE))
    if consent is None:
        logger.warning("OpenAI door: approval refused: no live one-time value for this browser")
        await _send_text(
            send, 400,
            "This sign-in request is unknown, expired, already used, or from "
            "another browser. Start the sign-in again from the connector.",
        )
        return

    action = form.get("action", "")
    client_id = consent["client_id"]
    redirect_uri = consent["redirect_uri"]
    code_challenge = consent["code_challenge"]
    code_challenge_method = consent["code_challenge_method"]
    state = consent["state"]
    scope_str = consent["scope"]

    if action != "approve":
        params = {"error": "access_denied"}
        if state:
            params["state"] = state
        await _redirect(send, _append_params(redirect_uri, params))
        return

    # Re-validate: the client may have been removed since the page was shown.
    if not _is_known_client(client_id):
        await _send_text(send, 400, f"unknown_client: {client_id}")
        return
    if not _redirect_uri_allowed(client_id, redirect_uri):
        await _send_text(send, 400, "redirect_uri not allowed")
        return

    code = secrets.token_urlsafe(32)
    code_data = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
        "scope": scope_str,
        "issued_at": _now().isoformat(),
        "substrate": SUBSTRATE,
    }
    _save_code(code, code_data)
    logger.info("OAuth: issued auth code for client=%s substrate=%s",
                client_id, SUBSTRATE)

    params = {"code": code}
    if state:
        params["state"] = state
    await _redirect(send, _append_params(redirect_uri, params))


# ── Token endpoint ───────────────────────────────────────────────────────────


async def handle_token(scope, receive, send) -> None:
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("openai"))
        return
    if scope.get("method", "POST") != "POST":
        await _send_json(send, 405, {"error": "method_not_allowed"})
        return

    body = await _read_body_or_413(scope, receive, send)
    if body is None:
        return
    form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8", "replace")).items()}

    grant_type = form.get("grant_type", "")
    code = form.get("code", "")
    code_verifier = form.get("code_verifier", "")
    redirect_uri = form.get("redirect_uri", "")
    client_id = form.get("client_id", "")

    if grant_type != "authorization_code":
        await _send_json(send, 400, {
            "error": "unsupported_grant_type",
            "error_description": "Only authorization_code is supported",
        })
        return

    code_data = _load_code(code)
    if code_data is None:
        await _send_json(send, 400, {
            "error": "invalid_grant",
            "error_description": "Authorization code not found",
        })
        return

    # Single-use: delete immediately, regardless of validation outcome below
    _delete_code(code)

    # Closed sign-in issues nothing, even for a code already on disk (minted
    # before the switch closed, or placed there). Passes already issued are
    # not touched: they authenticate through is_valid_oauth_token.
    if not signin_open():
        logger.warning(
            "OpenAI door: sign-in refused because sign-ins are closed "
            "(token exchange for a stored code; %s is not \"true\")", SIGNIN_SWITCH_ENV,
        )
        await _send_json(send, 400, {"error": "invalid_grant",
                                     "error_description": "Sign-in is closed on this door"})
        return

    try:
        issued_at = datetime.fromisoformat(code_data["issued_at"])
    except (ValueError, KeyError):
        await _send_json(send, 400, {"error": "invalid_grant",
                                     "error_description": "Code metadata corrupt"})
        return
    if _now() - issued_at > timedelta(seconds=CODE_TTL_SECONDS):
        await _send_json(send, 400, {"error": "invalid_grant",
                                     "error_description": "Code expired"})
        return

    if code_data.get("client_id") != client_id:
        await _send_json(send, 400, {"error": "invalid_client",
                                     "error_description": "client_id mismatch"})
        return
    if code_data.get("redirect_uri") != redirect_uri:
        await _send_json(send, 400, {"error": "invalid_grant",
                                     "error_description": "redirect_uri mismatch"})
        return

    stored_challenge = code_data.get("code_challenge", "")
    if stored_challenge:
        # PKCE was used at authorize time — it must verify.
        if not _verify_pkce(
            code_verifier,
            stored_challenge,
            code_data.get("code_challenge_method", "plain"),
        ):
            await _send_json(send, 400, {"error": "invalid_grant",
                                         "error_description": "PKCE verification failed"})
            return
    # else: no challenge was issued (client did not use PKCE). The code is
    # single-use, short-TTL, and bound to client_id + redirect_uri (enforced
    # above), so the auth-code flow proceeds without a verifier.

    access_token = secrets.token_hex(32)
    token_data = {
        "client_id": client_id,
        "substrate": SUBSTRATE,
        "scope": code_data.get("scope", ""),
        "issued_at": _now().isoformat(),
        "code_used": code[:12] + "...",
    }
    _save_token(access_token, token_data)
    logger.info("OAuth: issued access_token for client=%s substrate=%s",
                client_id, SUBSTRATE)

    response: dict = {
        "access_token": access_token,
        "token_type": "Bearer",
        "scope": code_data.get("scope", "") or "ring1",
    }
    if TOKEN_TTL_SECONDS > 0:
        response["expires_in"] = TOKEN_TTL_SECONDS
    await _send_json(send, 200, response)


# ── Discovery endpoints ──────────────────────────────────────────────────────


async def handle_authorization_server_metadata(scope, receive, send) -> None:
    """RFC 8414 — Authorization Server metadata."""
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("openai"))
        return
    metadata = {
        "issuer": BRIDGE_ISSUER,
        "authorization_endpoint": f"{BRIDGE_ISSUER}/oauth/authorize",
        "token_endpoint": f"{BRIDGE_ISSUER}/oauth/token",
        "registration_endpoint": f"{BRIDGE_ISSUER}/oauth/register",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "token_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256", "plain"],
        "scopes_supported": ["ring1"],
        "service_documentation": f"{BRIDGE_ISSUER}/info",
    }
    await _send_json(send, 200, metadata)


async def handle_protected_resource_metadata(scope, receive, send) -> None:
    """RFC 9728 — Protected Resource metadata."""
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("openai"))
        return
    metadata = {
        "resource": f"{BRIDGE_ISSUER}/sse",
        "authorization_servers": [BRIDGE_ISSUER],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["ring1"],
        "resource_documentation": f"{BRIDGE_ISSUER}/info",
    }
    await _send_json(send, 200, metadata)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _esc(s: str) -> str:
    """HTML-escape a string for safe injection into the consent page."""
    return (
        s.replace("&", "&amp;")
         .replace("<", "&lt;")
         .replace(">", "&gt;")
         .replace('"', "&quot;")
         .replace("'", "&#x27;")
    )


def _append_params(url: str, params: dict) -> str:
    """Append query params to a URL, respecting any existing ?."""
    if not params:
        return url
    sep = "&" if "?" in url else "?"
    return url + sep + urllib.parse.urlencode(params)
