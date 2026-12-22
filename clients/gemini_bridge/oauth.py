"""
OAuth 2.1 authorization server for the Gemini door (/gemini/mcp).

A FORK of clients/claude_bridge/oauth.py at version 2.0.3 (option B of the build, 2026-12-07):
the Claude connector's sign-in module is NOT shared and NOT edited, so the
sign-in the owner uses every day is untouched by the change that opens this
door. Folding the two back into one module is a later, separately reviewed
change (option A). tests/test_gemini_door_auth.py carries a
parity test that pins this fork's security behaviour to the Claude module's.

What is THE SAME as the Claude door, deliberately:
  1. PKCE S256 is MANDATORY, at /authorize (GET and POST) and at /token.
  2. RFC 8707 audience binding to this door's resource URL; the resource
     route refuses any token whose audience is not exactly this door.
  3. The owner's phone tap is the ONLY way a code is minted: GET /authorize
     asks the bridge (loopback, master BRIDGE_TOKEN) to create a pending
     approval and push the owner's phone; POST /authorize mints only when the
     submitted params bind (sha256, constant-time) to what the GET stored AND
     the bridge's atomic approved->consumed confirm returns {approved: true}.
     Any bridge failure mints nothing.
  4. Dynamic client registration with a bounded registry; revocation of a
     whole family (RFC 7009), always 200.

What is DIFFERENT, each one a requirement, not styling:
  a. REFRESH TOKENS DO NOT ROTATE. Google's Connected Apps OAuth page asks a
     server to "return the exact same Refresh Token ... and extend its
     expiration date". A refresh returns the same
     refresh token, pushes its expiry out by the refresh window, and mints a
     new access token. There is no rotated token, so no reuse detection;
     revocation still removes the whole family.
  b. REDIRECTS are Google's: the three oauth-redirect*.googleusercontent.com
     hosts with a path under /r/ or /a/, compared by PARSED host and path,
     never by string prefix; plus exactly https://antigravity.google/oauth-callback
     (the Antigravity terminal client). Nothing else: no claude.ai callback,
     no loopback, no Remote Agents callback.
  c. No static bearer for this door at all (GEMINI_BRIDGE_TOKEN ships unset
     and is not read): only tokens this module minted after a tap open it.
  d. The Claude door's seat-memory extras (R6: remembered seat names on a
     family) are not carried: this door has no step-up tier to waive.
  e. Own storage under <sovereign root>/gemini_bridge/oauth/, own substrate
     name (gemini-google), own issuer (the owner's address + /gemini).

Endpoints (wired in sse_server.py):
  GET  /gemini/oauth/authorize                 phone-tap waiting page
  POST /gemini/oauth/authorize                 issue code, redirect
  GET  /gemini/oauth/authorize/status          poll target for the waiting page
  POST /gemini/oauth/token                     code + refresh grants
  POST /gemini/oauth/register                  RFC 7591 DCR
  POST /gemini/oauth/revoke                    RFC 7009 revocation
  GET  /gemini/.well-known/oauth-authorization-server   RFC 8414 (and every
       other discovery form listed in sse_server.py)

Storage (0700 dirs, 0600 files):
  <root>/gemini_bridge/oauth/{codes,tokens,refresh,approvals}/
  <root>/gemini_bridge/oauth_clients.json
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import stat
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from bridge_core import approval_refusal, register_token_validator

from sovereign_stack.owner import read_owner
from sovereign_stack.provenance import default_sovereign_root
from sovereign_stack.public_address import door_address, door_not_set_up

logger = logging.getLogger(__name__)


# ── Phone-tap approval delegation (bridge, port 8100) ──────────────────────────
#
# The ntfy tap on the owner's phone is the load-bearing "is this really the
# owner" control, delegated to the bridge over loopback exactly as the Claude
# door does it. This module never holds NTFY_TOPIC or ARRIVAL_DECIDE_SECRET; it
# only ever speaks request/status/confirm, authenticated outbound with the
# BRIDGE_TOKEN the SSE process already carries for other loopback calls.

_DOOR_BASE_URL = os.environ.get("GEMINI_DOOR_BASE_URL", "http://127.0.0.1:8100")
_BRIDGE_TOKEN = os.environ.get("BRIDGE_TOKEN", "")
# Set by: copied from the Claude door. Why: a loopback call to the bridge
# answers in milliseconds; ten seconds bounds a wedged bridge. Measured from:
# not measured here. Reached: the call returns None and the caller fails
# closed (no approval created, no code minted), logged as a warning.
_BRIDGE_CALL_TIMEOUT_SECONDS = 10.0

# A modest, unambiguous word bank for the human-matching code shown on both
# the waiting page and the owner's phone push. This is NOT a security boundary
# (the approval_id capability + SSE-side binding check are) — it exists only
# so the owner can tell which pending push corresponds to which open browser
# tab when two authorize attempts race (spec §7 threat 4).
_CODE_WORDS = [
    "amber",
    "ash",
    "birch",
    "cedar",
    "coral",
    "cove",
    "delta",
    "ember",
    "fern",
    "flint",
    "garnet",
    "harbor",
    "hazel",
    "indigo",
    "ivory",
    "jasper",
    "kestrel",
    "lagoon",
    "maple",
    "nectar",
    "onyx",
    "opal",
    "pearl",
    "quartz",
    "raven",
    "sable",
    "slate",
    "teal",
    "umber",
    "violet",
    "willow",
    "aspen",
    "basalt",
    "cinder",
    "dune",
    "ebony",
    "feather",
    "granite",
    "heron",
    "island",
    "juniper",
    "lark",
    "meadow",
    "nimbus",
    "otter",
    "plume",
    "ridge",
    "sparrow",
    "thistle",
]


def _mint_tap_code() -> str:
    """A fresh two-word code, regenerated per authorize GET — never reused."""
    return f"{secrets.choice(_CODE_WORDS)}-{secrets.choice(_CODE_WORDS)}"


def _compute_binding(
    client_id: str, redirect_uri: str, bound_audience: str, code_challenge: str
) -> str:
    """The canonical connector-authorize binding (a build ruling of 2026-12-07):
    sha256 over the four fields that must match between the GET that created
    the approval and the POST that redeems it. Both call sites use this SAME
    derivation so absent-resource normalization agrees."""
    binding_src = (
        "connector-authorize\nv1\n"
        + client_id
        + "\n"
        + redirect_uri
        + "\n"
        + bound_audience
        + "\n"
        + code_challenge
    )
    return hashlib.sha256(binding_src.encode()).hexdigest()


async def _bridge_call(method: str, path: str, json_body: dict | None = None) -> dict | None:
    """POST/GET a loopback call to the bridge's /api/approval/* surface,
    authenticated with the master BRIDGE_TOKEN (build ruling: master-gated,
    zero new secrets — the SSE plist already carries it).

    Returns the parsed JSON body on any 2xx response; None on ANY failure —
    connection error, timeout, non-2xx status, or an unparseable body. Every
    caller MUST treat None as "mint/advance nothing" (fail-closed). Never
    logs BRIDGE_TOKEN.
    """
    if not _BRIDGE_TOKEN:
        logger.warning("OAuth: %s", approval_refusal.STACK_KEY_MISSING)
        return None
    headers = {"Authorization": f"Bearer {_BRIDGE_TOKEN}"}
    try:
        async with httpx.AsyncClient(timeout=_BRIDGE_CALL_TIMEOUT_SECONDS) as client:
            resp = await client.request(
                method, f"{_DOOR_BASE_URL}{path}", json=json_body, headers=headers
            )
    except httpx.HTTPError as exc:
        logger.warning(
            "OAuth: approval-bridge call %s %s failed: %s (%s)",
            method,
            path,
            exc,
            approval_refusal.BRIDGE_NOT_ANSWERING,
        )
        return None
    if resp.status_code // 100 != 2:
        try:
            refusal = resp.json()
        except ValueError:
            refusal = None
        logger.warning(
            "OAuth: approval-bridge call %s %s returned HTTP %s: %s",
            method,
            path,
            resp.status_code,
            approval_refusal.why_refused(resp.status_code, refusal),
        )
        return None
    try:
        return resp.json()
    except ValueError:
        logger.warning("OAuth: approval-bridge call %s %s returned a non-JSON body", method, path)
        return None


async def _bridge_approval_request(
    *,
    summary: str,
    client_id: str,
    redirect_uri: str,
    audience: str,
    code: str,
    requester_ip: str = "",
) -> dict | None:
    """POST /api/approval/request — create the pending approval + push ntfy.
    Returns {approval_id, code, ...} on success, None on any failure.

    `requester_ip` (FIX 3) is the REAL browser client IP for the /authorize
    request that triggered this call (see `_real_client_ip`) — forwarded so
    the bridge's per-IP create-rate cap and per-IP pending cap key on the
    actual caller instead of collapsing to the SSE's loopback address (every
    caller would otherwise share one bucket, including the owner's own
    attempts). The bridge trusts this value because the call itself is
    already master-BRIDGE_TOKEN-authed loopback from the SSE — no new trust
    surface, per the build ruling."""
    return await _bridge_call(
        "POST",
        "/api/approval/request",
        {
            "summary": summary,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "audience": audience,
            "code": code,
            "requester_ip": requester_ip,
        },
    )


# The approval id as the bridge mints it: "apr_" + secrets.token_urlsafe(24)
# (bridge/approval_gate.py create_approval), 32 characters after the prefix.
# a build ruling of 2026-12-07 (commit review of this fork): a presented id must
# have exactly this shape, must be one this door stored itself, and is
# encoded with NO safe characters when it goes into a path. A DELIBERATE
# DIFFERENCE from the Claude module: in version 2.0.3 its status route forwarded any
# non-empty value with "/" left unescaped; since the sign-in hardening it accepts only the
# bridge's character class with a 64-character ceiling, encoded the same way,
# but neither the exact "apr_" shape nor "stored by this door" (its existing
# tests present ids such as "aid-x"). This fork asks for both.
_APPROVAL_ID_RE = re.compile(r"apr_[A-Za-z0-9_-]{32}")


def _valid_approval_id(aid) -> bool:
    return isinstance(aid, str) and _APPROVAL_ID_RE.fullmatch(aid) is not None


async def _bridge_approval_status(aid: str) -> dict | None:
    """GET /api/approval/status/{aid} — read-only, no flip, no mint. Only ever
    called with a well-shaped id this door stored (see the status handler)."""
    if not _valid_approval_id(aid):
        return None
    return await _bridge_call("GET", f"/api/approval/status/{urllib.parse.quote(aid, safe='')}")


async def _bridge_approval_confirm(aid: str) -> dict | None:
    """POST /api/approval/confirm — the atomic approved→consumed flip. Only
    a returned {approved: true} may ever proceed to mint a code."""
    return await _bridge_call("POST", "/api/approval/confirm", {"approval_id": aid})


# ── Config ────────────────────────────────────────────────────────────────────

_GEMINI_DIR = default_sovereign_root() / "gemini_bridge"
_OAUTH_DIR = _GEMINI_DIR / "oauth"
_CODES_DIR = _OAUTH_DIR / "codes"
_TOKENS_DIR = _OAUTH_DIR / "tokens"
_REFRESH_DIR = _OAUTH_DIR / "refresh"
_APPROVALS_DIR = _OAUTH_DIR / "approvals"
_CLIENTS_FILE = _GEMINI_DIR / "oauth_clients.json"

# LIMITS AND LIFETIMES. Each one: who set it, why, what it was measured from,
# and what happens when it is reached (the rule of 2026-11-29, and a build ruling of
# 2026-12-07 for this door).
#
# CODE_TTL_SECONDS. Set by: copied unchanged from the Claude door
# (claude_bridge/oauth.py at version 2.0.3). Why: an authorization code is a
# single-use bearer of the owner's tap and should die quickly. Measured from:
# not measured here; the Claude door has run with it since July 2026. Reached:
# the token exchange answers invalid_grant "Code expired", one INFO log line
# names the code's age and the lifetime, and the code file is already deleted
# (single use).
CODE_TTL_SECONDS = 600
# ACCESS_TOKEN_TTL_SECONDS. Set by: copied from the Claude door's default.
# Why: a short access token limits what a leaked one is worth; Google's client
# refreshes automatically. Measured from: not measured for Gemini (no live
# client yet). Reached: the door answers 401 and lazily deletes the token
# file; the client refreshes.
ACCESS_TOKEN_TTL_SECONDS = int(os.environ.get("GEMINI_ACCESS_TOKEN_TTL", "3600"))
# REFRESH_TOKEN_TTL_SECONDS. Set by: a build ruling of 2026-12-07 (30 days, the
# Claude door's window). Why: with no rotation the refresh token is long-lived,
# and the window is how long a connection survives without the client ever
# refreshing; each refresh pushes it out again (Google asks for exactly that).
# Measured from: the Claude door's live default; not measured for Gemini.
# Reached: refresh answers invalid_grant "Refresh token expired" and one INFO
# log line names the lifetime; the owner signs in again with a new tap.
# NOTE (reader A, round 1): a refresh pass that keeps being used never ages
# out, by Google's requirement (each refresh extends it), so revocation is the
# only end of a pass in use.
REFRESH_TOKEN_TTL_SECONDS = int(os.environ.get("GEMINI_REFRESH_TOKEN_TTL", str(30 * 86400)))
# MAX_REGISTERED_CLIENTS. Set by: copied from the Claude door. Why: registration
# is unauthenticated and public, so the registry must be bounded. Measured
# from: not measured; one owner with a web app and a terminal client needs a
# handful. Reached: the oldest registered client that never received a token
# is evicted (logged as a warning); if every client holds a token the
# registration answers 429 registration_limit_reached and one WARNING log
# line names the count and the bound.
MAX_REGISTERED_CLIENTS = int(os.environ.get("GEMINI_MAX_REGISTERED_CLIENTS", "50"))
# MAX_OAUTH_BODY_BYTES. Set by: copied from the Claude door. Why: these
# endpoints are public and unauthenticated; do not rely on the tunnel to cap a
# body. Measured from: an OAuth form or a DCR document is well under 4 KB.
# Reached: 413 request_entity_too_large, read with a ceiling (never buffered
# past it), and one WARNING log line names the bytes read and the bound.
MAX_OAUTH_BODY_BYTES = int(os.environ.get("GEMINI_MAX_OAUTH_BODY_BYTES", str(64 * 1024)))
SUBSTRATE = "gemini-google"
# The ring scope string is recorded on grants; the ring sets in code are what
# enforce, as on the other ringed doors.
DEFAULT_SCOPE = "ring1"
DOOR_LABEL = "Gemini door"

# ── Resource-owner authentication (the load-bearing control) ──────────────────
# OAuth authenticates the CLIENT, never the human. Without the owner's phone
# tap, completing the OAuth dance would equal "the owner consented", so any
# internet caller could self-approve. The gate is the tap, delegated to the
# bridge over loopback exactly as the Claude door does it: GET /authorize asks
# the bridge to create a pending approval and push the owner's phone; POST
# /authorize mints a code ONLY when (a) the submitted params bind,
# constant-time, to the approval the GET created, AND (b) the bridge's atomic
# approved->consumed confirm returns {approved: true}. FAIL CLOSED: any bridge
# unreachability, non-2xx, or {approved: false} means no code is ever minted.
# There is no passphrase, no admin-approve fallback and no static token.

# Issuer used in discovery metadata. The MCP endpoint is at /gemini/mcp; the
# OAuth AS is at the parent path (Google appends the well-known to this path).
# The owner's own address: GEMINI_BRIDGE_ISSUER, else PUBLIC_BASE_URL + "/gemini",
# else None: the door is not set up and publishes nothing (2026-12-22,
# sovereign_stack.public_address). Read once, at import.
BRIDGE_ISSUER = door_address("gemini")

# RFC 8707: the one audience this AS will bind tokens to. It is exactly the URL
# the owner pastes into Gemini's box (Antigravity requires the protected
# resource's `resource` to equal the server URL).
# None on a door that is not set up: then no resource is acceptable and no pass
# is valid (resource_acceptable and load_valid_access say so before comparing).
CANONICAL_RESOURCE = f"{BRIDGE_ISSUER}/mcp" if BRIDGE_ISSUER else None

# ── Redirects: Google's, by PARSED host and path ─────────────────────────────
# Google's documentation lists these as wildcards:
#   https://oauth-redirect{,-sandbox,-test}.googleusercontent.com/{r,a}/*
# and the Antigravity terminal client's callback (AG-MCP):
#   https://antigravity.google/oauth-callback
# A build ruling of 2026-12-07: exactly these; the Remote Agents callback
# (https://antigravity.google.com/oauth/callback) is NOT included.
#
# Never a string prefix: "https://oauth-redirect.googleusercontent.com" is a
# prefix of "https://oauth-redirect.googleusercontent.com.evil.example/..."
# (the ChatGPT door's flaw).
GOOGLE_REDIRECT_HOSTS = frozenset(
    {
        "oauth-redirect.googleusercontent.com",
        "oauth-redirect-sandbox.googleusercontent.com",
        "oauth-redirect-test.googleusercontent.com",
    }
)
GOOGLE_REDIRECT_FAMILIES = ("r", "a")
EXACT_REDIRECT_URIS = frozenset({"https://antigravity.google/oauth-callback"})

# One path segment after /r/ or /a/: unreserved characters only (RFC 3986
# section 2.3). No percent-encoding at all, so %2e%2e and %2f cannot smuggle a
# traversal past the segment check; "." and ".." are refused separately.
_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._~-]+$")
# Bounded so a registration cannot store an unbounded string. Set by: this
# build. Why: Google's documented app-specific form is
# /r/<app-id>-<sanitized-domain>, well under this. Measured from: the example
# in Google's documentation. Reached: the redirect is refused, and one
# WARNING log line names the length and the bound (never the URI itself).
MAX_REDIRECT_URI_CHARS = 512


def _google_redirect_ok(uri: str) -> bool:
    """True iff `uri` is https on one of Google's three redirect hosts, exactly,
    with a path /r/<segments> or /a/<segments> and nothing else (no port, no
    user info, no query, no fragment, no dot segments, no percent-encoding, no
    backslash, no trailing-dot host)."""
    if not isinstance(uri, str):
        return False
    if len(uri) > MAX_REDIRECT_URI_CHARS:
        logger.warning(
            "OAuth: a redirect URI of %d characters refused, over the %d-character bound",
            len(uri),
            MAX_REDIRECT_URI_CHARS,
        )
        return False
    if any(c in uri for c in ("\\", " ", "\t", "\n", "\r", "%")) or not uri.isascii():
        return False
    try:
        parts = urllib.parse.urlsplit(uri)
    except ValueError:
        return False
    if parts.scheme != "https":
        return False
    # netloc compared WHOLE and exact: a port, user info, a trailing dot or a
    # different case is a different string and is refused.
    if parts.netloc not in GOOGLE_REDIRECT_HOSTS:
        return False
    if parts.query or parts.fragment or "?" in uri or "#" in uri:
        return False
    segments = parts.path.split("/")
    # "/r/x".split("/") -> ["", "r", "x"]
    if len(segments) < 3 or segments[0] != "" or segments[1] not in GOOGLE_REDIRECT_FAMILIES:
        return False
    for seg in segments[2:]:
        if seg in ("", ".", "..") or not _SEGMENT_RE.match(seg):
            return False
    return True


def redirect_uri_pinned(uri: str) -> bool:
    """True iff the redirect target is one this door will ever send a code to."""
    if isinstance(uri, str) and uri in EXACT_REDIRECT_URIS:
        return True
    return _google_redirect_ok(uri)


# Initialize storage at import, with restrictive permissions (auth membrane).
# A filesystem error here must NOT crash import (that would take down the
# whole SSE server); the handlers surface errors per request instead.
for _d in (_CODES_DIR, _TOKENS_DIR, _REFRESH_DIR, _APPROVALS_DIR, _OAUTH_DIR / "ended"):
    try:
        _d.mkdir(parents=True, exist_ok=True)
        os.chmod(_d, 0o700)
    except OSError as _e:  # best-effort hardening; never block import
        logger.warning("gemini_bridge storage init could not prepare %s: %s", _d, _e)
try:
    os.chmod(_OAUTH_DIR, 0o700)
    os.chmod(_GEMINI_DIR, 0o700)
except OSError:
    pass


def _write_secure(path: Path, text: str) -> None:
    """Write a file then tighten its mode to 0600 (owner read/write only)."""
    path.write_text(text)
    try:
        os.chmod(path, 0o600)
    except OSError as e:
        logger.warning("could not chmod %s: %s", path, e)


# ── RFC 8707 resource / audience ─────────────────────────────────────────────


def _normalize_resource(value: str) -> str:
    """Normalize a resource indicator for comparison (scheme/host case, trailing /)."""
    try:
        p = urllib.parse.urlsplit(value.strip())
    except ValueError:
        return value.strip()
    return urllib.parse.urlunsplit(
        (p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/"), p.query, "")
    )


def resource_acceptable(presented: str) -> bool:
    """
    RFC 8707 validation. Absent is handled by callers (defaults to canonical —
    the token is still audience-bound either way); when present it must
    identify this MCP endpoint and nothing else.
    """
    if CANONICAL_RESOURCE is None:
        return False
    return _normalize_resource(presented) == _normalize_resource(CANONICAL_RESOURCE)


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


def _is_known_client(client_id: str) -> bool:
    return client_id in _load_clients()


def _redirect_uri_allowed(client_id: str, redirect_uri: str) -> bool:
    """Exact-match against the client's registered URIs AND the global pin set."""
    if not redirect_uri_pinned(redirect_uri):
        return False
    clients = _load_clients()
    client = clients.get(client_id, {})
    return redirect_uri in client.get("redirect_uris", [])


# ── Storage primitives ───────────────────────────────────────────────────────


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── Presented values: shape first, then a path (a build ruling of 2026-12-07) ──────
# A one-time code, an access pass and a refresh pass come from the caller.
# They become file names, and the code exchange REMOVES the file it finds, so
# a value carrying a path separator or a parent segment could read or delete a
# JSON file outside the storage folder. Every presented value must have the
# exact shape this module mints, checked BEFORE any path is built; a value of
# any other shape is "not found". Behind that, a built path must sit directly
# in its storage folder. The Claude module this fork came from (version 2.0.3) had
# no such check; since the sign-in hardening it has the same rule, with
# its own refresh prefix "cbr_". What still differs is held in
# tests/test_gemini_door_auth.py (DELIBERATE_DIFFERENCES).
#   one-time code  secrets.token_urlsafe(32)         43 chars [A-Za-z0-9_-]
#   access pass    secrets.token_hex(32)              64 lowercase hex
#   refresh pass   "gbr_" + secrets.token_urlsafe(32) prefix + 43 chars
_PRESENTED_SHAPES = {
    "code": re.compile(r"[A-Za-z0-9_-]{43}"),
    "access": re.compile(r"[0-9a-f]{64}"),
    "refresh": re.compile(r"gbr_[A-Za-z0-9_-]{43}"),
}


def _valid_presented(kind: str, value) -> bool:
    shape = _PRESENTED_SHAPES.get(kind)
    return bool(shape and isinstance(value, str) and shape.fullmatch(value))


def _store_path(kind: str, value) -> Path | None:
    """The file for a presented value, or None when the value is not of the
    minted shape or the built path would leave its folder."""
    if not _valid_presented(kind, value):
        return None
    base = {"code": _CODES_DIR, "access": _TOKENS_DIR, "refresh": _REFRESH_DIR}[kind]
    path = base / f"{value}.json"
    if path.parent != base:
        return None
    return path


def _save_code(code: str, data: dict) -> None:
    path = _store_path("code", code)
    if path is None:
        raise ValueError("refusing to store a code of an unexpected shape")
    _write_secure(path, json.dumps(data, indent=2))


def _load_code(code: str) -> dict | None:
    path = _store_path("code", code)
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        # Unreadable = invalid: the gate must degrade to a clean refusal,
        # never a 500.
        return None


def _delete_code(code: str) -> None:
    path = _store_path("code", code)
    if path is not None and path.exists():
        path.unlink()


# ── Pending phone-tap approval records (GET → POST binding carrier) ───────────
# Keyed by the approval_id the bridge mints at create time. Holds the binding
# hash (§4) the POST recomputes and compares constant-time. Storage-layer
# only — the approval's actual pending/approved/denied STATE lives on the
# bridge; this is just "what the GET render promised", never authoritative
# for whether a human tapped anything.


# APPROVAL_PAGE_STOP_SECONDS. Set by: copied from the Claude door's waiting
# page (its script's maxMs). Why: the bridge ends a pending approval after its
# own window (bridge/approval_gate.py PENDING_WINDOW_SECONDS, 900 s), so a page
# polling longer would wait for nothing. Measured from: that bridge window.
# Reached: the page stops polling, says "This request expired." and never
# submits. The page's script is rendered from this value.
APPROVAL_PAGE_STOP_SECONDS = 900
# APPROVAL_FILE_MAX_AGE_SECONDS. Set by: this build (the Gemini door tidy-up of 2026-12-07), as the tidy-up brief
# asked: derived from the longer of the two clocks a sign-in runs under, four
# times it. Why: an approval file only carries what a GET promised to its
# POST, and only the approved POST removed it, so a sign-in that was denied,
# expired or abandoned left its file for ever. Measured from: the bridge's
# pending window (bridge/approval_gate.py PENDING_WINDOW_SECONDS) and the
# waiting page's stop (APPROVAL_PAGE_STOP_SECONDS), both 900 s; four times the
# longer is 3600 s, so a file goes only well after the last moment its page
# could still submit (tests/test_gemini_door_approval_prune.py holds both
# sources to this). Reached: the file is removed at the next prune (every mint
# and refresh, and every authorize GET), one INFO log line names the count and
# the bound, never a file; a POST for it after that is refused as an unknown
# approval, as an unknown one always was. Age is the file's modification time
# (an approval file is written once), so an unreadable file is aged like any
# other and never removed young.
APPROVAL_FILE_MAX_AGE_SECONDS = 4 * APPROVAL_PAGE_STOP_SECONDS


def _prune_stale_approvals(limit: int = 500) -> int:
    """Remove approval files older than APPROVAL_FILE_MAX_AGE_SECONDS, and
    nothing else: only regular `*.json` files directly in the approvals folder
    (never a folder, a link or another name), never a younger one. Bounded by
    `limit` files looked at per call, as _prune_expired is. Returns the count
    removed."""
    cutoff = _now().timestamp() - APPROVAL_FILE_MAX_AGE_SECONDS
    removed = 0
    for i, path in enumerate(_APPROVALS_DIR.glob("*.json")):
        if i >= limit:
            break
        try:
            st = path.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_mtime >= cutoff:
            continue
        try:
            path.unlink()
        except OSError:
            continue
        removed += 1
    if removed:
        logger.info(
            "OAuth: removed %d approval file(s) older than %d seconds",
            removed,
            APPROVAL_FILE_MAX_AGE_SECONDS,
        )
    return removed


def _approval_path(aid: str) -> Path | None:
    """None only for an empty aid. The filename is sha256(aid), NOT aid
    itself — nothing pins the bridge's approval_id charset, and
    keying on the raw string would coupled this module to whatever the
    (separately-built) bridge happens to mint. Hashing sidesteps that
    entirely: any string round-trips safely as a filename, GET and POST
    still hash the identical aid and therefore still find the same record,
    and there is no path-traversal surface regardless of what the bridge
    ever puts in `approval_id`."""
    if not aid or not isinstance(aid, str):
        return None
    return _APPROVALS_DIR / f"{hashlib.sha256(aid.encode()).hexdigest()}.json"


def _save_approval(aid: str, data: dict) -> None:
    path = _approval_path(aid)
    if path is None:
        logger.warning("OAuth: refused to persist approval record for malformed aid")
        return
    _write_secure(path, json.dumps(data, indent=2))


def _load_approval(aid: str) -> dict | None:
    path = _approval_path(aid)
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        # Unreadable = invalid: the gate must degrade to a clean refusal,
        # never a 500.
        return None


def _delete_approval(aid: str) -> None:
    path = _approval_path(aid)
    if path is not None and path.exists():
        path.unlink()


def _token_path(kind: str, token: str) -> Path | None:
    """None for a value not of the minted shape (see _PRESENTED_SHAPES)."""
    return _store_path("access" if kind == "access" else "refresh", token)


def _save_record(kind: str, token: str, data: dict) -> None:
    path = _token_path(kind, token)
    if path is None:
        raise ValueError("refusing to store a pass of an unexpected shape")
    _write_secure(path, json.dumps(data, indent=2))


def _load_record(kind: str, token: str) -> dict | None:
    path = _token_path(kind, token)
    if path is None or not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        # Unreadable = invalid: the gate must degrade to a clean 401,
        # never a 500.
        return None


def _expired(data: dict) -> bool:
    try:
        return _now() >= datetime.fromisoformat(data["expires_at"])
    except (KeyError, ValueError):
        return True  # malformed = expired (fail closed)


# ── An ended family stays ended (the Gemini door tidy-up of 2026-12-07) ────────────────────────────────
# The owner's command (gemini_bridge.cli) runs in its own process, and the
# server may be answering a refresh of the same family at that moment: it has
# loaded the refresh record, the revoke marks it revoked, and the server then
# writes its copy back as active and mints an access pass. No lock is taken:
# this code runs inside the process that serves every door, and a blocked lock
# would stall them all. Instead revoke_family FIRST writes a marker for the
# family, and the marker is what decides: load_valid_access refuses a pass of a
# marked family, and the refresh grant refuses a marked family before it mints
# and looks again after its own save, undoing what it minted if the marker
# appeared meanwhile. A marker is an empty file named by the sha256 of the
# family id (the name never shows the id), mode 0600 in a 0700 folder
# <oauth>/ended/. Markers are never removed: family ids are random and never
# reused, so a leftover marker harms nothing, and one exists only for a family
# that was signed in with the owner's tap and then ended.


def _ended_dir() -> Path:
    """The marker folder, beside the token folders (so a test that moves the
    token folders moves this one with them)."""
    return _TOKENS_DIR.parent / "ended"


def _marker_path(family_id: str) -> Path:
    return _ended_dir() / hashlib.sha256(family_id.encode()).hexdigest()


def family_ended(family_id) -> bool:
    """True when the family was ended, or when there is no family to speak of
    (an empty or non-text id: such a record is no pass, the Gemini door tidy-up).
    FAIL CLOSED: a look at the marker that fails for any reason other than
    "not found" reads as ended."""
    if not isinstance(family_id, str) or not family_id:
        return True
    try:
        os.stat(_marker_path(family_id))
    except FileNotFoundError:
        return False
    except OSError as exc:
        logger.warning(
            "OAuth: the ended-family marker could not be read (%s); the family is treated as ended",
            type(exc).__name__,
        )
        return True
    return True


def _mark_family_ended(family_id: str) -> bool:
    """Create the family's marker (atomically; an existing one is kept).
    True when the marker is there afterwards."""
    folder = _ended_dir()
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        fd = os.open(_marker_path(family_id), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
    except FileExistsError:
        return True
    except OSError as exc:
        logger.error(
            "OAuth: the ended-family marker for family %s could not be written (%s)",
            family_id[:12],
            type(exc).__name__,
        )
        return False
    return True


def revoke_family(family_id: str) -> int:
    """
    End one token family. FIRST its marker is written (see above), so from
    that moment no pass of the family is accepted and no refresh of it
    succeeds, whatever refresh was in flight. Then its access passes are
    deleted and its refresh pass is kept as a tombstone (status=revoked,
    revoked_at), so an exchange of it answers invalid_grant "Refresh token
    revoked" until _prune_expired drops the tombstone (then "Refresh token not
    found", also invalid_grant; the marker still refuses it). Refresh passes do
    not rotate on this door, so there is no replayed rotation to catch. An
    empty family id is refused and changes nothing. Called by the revoke route
    (any pass of the family) and by the owner's command, gemini_bridge.cli
    (revoke, revoke-all). Returns the count of records changed (the marker is
    not counted).
    """
    if not family_id:
        # Never sweep on an empty id — a record missing family_id must not
        # become a wildcard that matches other malformed records.
        logger.warning("OAuth: revoke_family called with empty family_id — refused")
        return 0
    if not _mark_family_ended(family_id):
        logger.error(
            "OAuth: family %s is being ended WITHOUT its marker: its passes are deleted, but "
            "a refresh answered at this moment could write one back",
            family_id[:12],
        )
    touched = 0
    for path in _TOKENS_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("family_id") == family_id:
            path.unlink(missing_ok=True)
            touched += 1
    for path in _REFRESH_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if data.get("family_id") == family_id and data.get("status") != "revoked":
            data["status"] = "revoked"
            data["revoked_at"] = _now().isoformat()
            _write_secure(path, json.dumps(data, indent=2))
            touched += 1
    if touched:
        logger.warning("OAuth: revoked token family %s (%d records)", family_id[:12], touched)
    return touched


# ── PKCE (S256 only — spec item 3) ───────────────────────────────────────────


def _verify_pkce_s256(code_verifier: str, code_challenge: str) -> bool:
    """Verify PKCE per RFC 7636, S256 only. plain is not a supported method here."""
    if not code_verifier or not code_challenge:
        return False
    h = hashlib.sha256(code_verifier.encode("ascii")).digest()
    derived = base64.urlsafe_b64encode(h).decode("ascii").rstrip("=")
    return secrets.compare_digest(derived, code_challenge)


# ── Token issue / validation ─────────────────────────────────────────────────


def _prune_expired(limit: int = 500) -> None:
    """Opportunistic sweep, run on every mint and every refresh: expired
    access passes, expired refresh passes, refresh tombstones whose issue
    (not their revoke, and not their last refresh) is older than the refresh
    window, any file in those two folders that cannot be read as JSON, and,
    through _prune_stale_approvals, approval files past their bound. It only
    clears what is already dead, so the folders cannot grow without bound on
    an unauthenticated sign-in surface; ending live families is the owner's
    command, gemini_bridge.cli. Bounded by `limit` files per folder per call
    so a mint never turns into a huge scan."""
    now = _now()
    tombstone_cutoff = now - timedelta(seconds=REFRESH_TOKEN_TTL_SECONDS)
    for base, is_refresh in ((_TOKENS_DIR, False), (_REFRESH_DIR, True)):
        for i, path in enumerate(base.glob("*.json")):
            if i >= limit:
                break
            try:
                data = json.loads(path.read_text())
            except (OSError, json.JSONDecodeError):
                path.unlink(missing_ok=True)
                continue
            drop = _expired(data)
            if is_refresh and not drop and data.get("status") == "revoked":
                # Retire revoked tombstones once older than a full refresh TTL.
                try:
                    drop = datetime.fromisoformat(data["issued_at"]) < tombstone_cutoff
                except (KeyError, ValueError):
                    drop = True
            if drop:
                path.unlink(missing_ok=True)
    _prune_stale_approvals(limit)


# ── The owner's tap, carried by the family ──────────────────────────────────
# The authorize POST writes this stamp ONLY on its {approved: true} branch; the
# code exchange carries it into the family and every refresh carries it into
# the new access token. It is provenance on the grant, kept as the Claude door
# keeps it; this door does not branch on it (no step-up tier here).
OWNER_TAP_FIELD = "owner_tap_confirmed_at"


def family_owner_tapped(record: dict | None) -> bool:
    """True iff this live token record carries the owner's-tap stamp.

    Call it only on a record load_valid_access returned: that record is
    already in force (not run out, not revoked, right audience), so the stamp
    on it is an approval still in force for this family on this connector.
    A missing, empty or unparseable stamp reads False (fail closed)."""
    if not isinstance(record, dict):
        return False
    value = record.get(OWNER_TAP_FIELD)
    if not isinstance(value, str) or not value:
        return False
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _mint_token_pair(
    client_id: str,
    scope: str,
    audience: str,
    family_id: str,
    owner_tap_confirmed_at: str | None = None,
) -> dict:
    """Mint a short-lived access token + a refresh token for one NEW family.

    Called only by the authorization-code exchange. A refresh does NOT come
    here: on this door it keeps its refresh token (_refresh_in_place).
    `owner_tap_confirmed_at` is the owner's-tap stamp carried from the code.
    Refuses (ValueError) an empty or non-text family id: a pass with no family
    could never be ended (revoke_family refuses an empty id), so none is made
    (the Gemini door tidy-up of 2026-12-07).
    """
    if not isinstance(family_id, str) or not family_id:
        raise ValueError(
            "refusing to mint a pass with no family id: a family is how a pass is ended"
        )
    _prune_expired()
    now = _now()
    access_token = secrets.token_hex(32)
    refresh_token = "gbr_" + secrets.token_urlsafe(32)
    tap = {OWNER_TAP_FIELD: owner_tap_confirmed_at} if owner_tap_confirmed_at else {}

    _save_record(
        "access",
        access_token,
        {
            "token_type": "access",
            "client_id": client_id,
            "substrate": SUBSTRATE,
            "scope": scope,
            "audience": audience,
            "family_id": family_id,
            "issued_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS)).isoformat(),
            **tap,
        },
    )
    _save_record(
        "refresh",
        refresh_token,
        {
            "token_type": "refresh",
            "client_id": client_id,
            "substrate": SUBSTRATE,
            "scope": scope,
            "audience": audience,
            "family_id": family_id,
            "status": "active",
            "issued_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=REFRESH_TOKEN_TTL_SECONDS)).isoformat(),
            **tap,
        },
    )
    return {
        "access_token": access_token,
        "token_type": "Bearer",
        "expires_in": ACCESS_TOKEN_TTL_SECONDS,
        "refresh_token": refresh_token,
        "scope": scope,
    }


def load_valid_access(token: str) -> dict | None:
    """
    The resource-route gate. Returns the token record iff the token is a live
    access token issued by this module, bound to this substrate AND to the
    canonical resource (RFC 8707 enforcement point), with a family id, of a
    family that has not been ended (the Gemini door tidy-up: the marker is checked at
    every use). Expired files are lazily deleted.
    """
    if not token or CANONICAL_RESOURCE is None:
        return None
    data = _load_record("access", token)
    if data is None:
        return None
    if data.get("token_type") != "access" or data.get("substrate") != SUBSTRATE:
        return None
    if family_ended(data.get("family_id")):
        return None
    if _expired(data):
        _token_path("access", token).unlink(missing_ok=True)
        return None
    if _normalize_resource(data.get("audience", "")) != _normalize_resource(CANONICAL_RESOURCE):
        logger.warning("OAuth: access token refused — audience mismatch")
        return None
    return data


def is_valid_oauth_token(token: str) -> bool:
    """Boolean form for the identity gate's validator registry."""
    return load_valid_access(token) is not None


register_token_validator(SUBSTRATE, is_valid_oauth_token)


# ── ASGI helpers ──────────────────────────────────────────────────────────────


async def _send_json(send, status: int, body_dict: dict) -> None:
    body = json.dumps(body_dict).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _send_html(send, status: int, html: str) -> None:
    body = html.encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/html; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _send_text(send, status: int, text: str) -> None:
    body = text.encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


async def _redirect(send, url: str) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": 302,
            "headers": [
                (b"location", url.encode()),
                (b"content-length", b"0"),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": b""})


async def _send_handoff_page(send, url: str) -> None:
    """Answer the approval form with a 200 page that sends the browser on to
    `url` by a meta refresh, plus one plain link for a browser that does not
    follow it. No script, no other address. First connection, P3: Google's
    relay redirects on to a second Google origin, and a browser treats every
    hop after a form submission's 302 as part of that submission
    (see the note on form redirects above); a page ends the submission here.
    The caller passes only an already validated, pinned return address with
    its parameters; it is HTML-escaped where it is written. A DELIBERATE
    DIFFERENCE from the Claude module, which answers with a 302."""
    safe = _esc(url)
    page = (
        "<!doctype html>\n"
        '<html lang="en">\n<head>\n<meta charset="utf-8"/>\n'
        f'<meta http-equiv="refresh" content="0;url={safe}"/>\n'
        "<title>Returning to Google</title>\n</head>\n<body>\n"
        f'<p><a href="{safe}">Continue to Google</a></p>\n'
        "</body>\n</html>\n"
    )
    body = page.encode()
    await send(
        {
            "type": "http.response.start",
            "status": 200,
            "headers": [
                (b"content-type", b"text/html; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
                (b"referrer-policy", b"no-referrer"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class _BodyTooLarge(Exception):
    """Raised when a request body exceeds MAX_OAUTH_BODY_BYTES."""

    def __init__(self, size: int = 0):
        super().__init__(size)
        self.size = size


async def _read_body(receive) -> bytes:
    """Read the request body with a hard byte ceiling. These endpoints are
    unauthenticated and public; do not rely on Cloudflare to cap them."""
    body = b""
    while True:
        msg = await receive()
        body += msg.get("body", b"")
        if len(body) > MAX_OAUTH_BODY_BYTES:
            raise _BodyTooLarge(len(body))
        if not msg.get("more_body", False):
            break
    return body


async def _read_body_or_413(receive, send) -> bytes | None:
    """_read_body wrapper that emits a 413 and returns None on overflow."""
    try:
        return await _read_body(receive)
    except _BodyTooLarge as too_large:
        logger.warning(
            "OAuth: request body refused with 413: %d bytes read, over the %d-byte bound",
            too_large.size,
            MAX_OAUTH_BODY_BYTES,
        )
        await _send_json(send, 413, {"error": "request_entity_too_large"})
        return None


def _q(scope: dict) -> dict:
    """Parse query string from ASGI scope."""
    raw = scope.get("query_string", b"").decode()
    return {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}


def _real_client_ip(scope: dict) -> str:
    """The real browser client IP for a request hitting this ASGI app
    (FIX 3). Cloudflare terminates TLS and forwards over the tunnel to
    loopback, so `scope['client']` alone is always 127.0.0.1 for tunneled
    traffic — the true caller only survives in the `cf-connecting-ip`
    header (same precedence sse_server.py's `_public_ip` already uses for
    the connect-rate limiter). Falls back to the ASGI socket's client host
    for local/dev traffic with no Cloudflare in front. Returns "" if
    neither is present; callers must treat that as "unknown", never as
    127.0.0.1 standing in for a real address."""
    headers = dict(scope.get("headers") or [])
    cf_ip = headers.get(b"cf-connecting-ip", b"").decode("utf-8", errors="replace").strip()
    if cf_ip:
        return cf_ip
    client = scope.get("client")
    if client:
        return str(client[0])
    return ""


# ── Dynamic Client Registration endpoint (RFC 7591) ───────────────────────────


async def handle_register(scope, receive, send) -> None:
    """
    POST /gemini/oauth/register — RFC 7591 Dynamic Client Registration.

    The Gemini app and the Antigravity CLI self-register before authorize.
    Every redirect URI must pass redirect_uri_pinned (Google's hosts by parsed
    host and path, or the exact Antigravity callback); one bad URI refuses the
    whole registration.
    """
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("gemini"))
        return
    if scope.get("method", "POST") != "POST":
        await _send_json(send, 405, {"error": "method_not_allowed"})
        return

    raw = await _read_body_or_413(receive, send)
    if raw is None:
        return
    try:
        meta = json.loads(raw.decode() or "{}")
    except json.JSONDecodeError:
        await _send_json(
            send,
            400,
            {
                "error": "invalid_client_metadata",
                "error_description": "Body must be a JSON object",
            },
        )
        return

    _log_registration_asked(meta)

    redirect_uris = meta.get("redirect_uris")
    if not isinstance(redirect_uris, list) or not redirect_uris:
        await _send_json(
            send,
            400,
            {
                "error": "invalid_redirect_uri",
                "error_description": "redirect_uris (non-empty array) is required",
            },
        )
        return
    for uri in redirect_uris:
        if not isinstance(uri, str) or not redirect_uri_pinned(uri):
            await _send_json(
                send,
                400,
                {
                    "error": "invalid_redirect_uri",
                    "error_description": (
                        f"redirect_uri not allowed for this bridge: {uri!r}. "
                        "Allowed: Google's oauth-redirect hosts under /r/ or /a/, "
                        "or https://antigravity.google/oauth-callback."
                    ),
                },
            )
            return

    client_name = meta.get("client_name", "Gemini MCP client")
    clients = _load_clients()

    # Idempotent DCR: an identical (redirect_uris, client_name) request returns
    # the existing registration instead of minting a new one. Collapses the
    # retry/junk-fill vector — repeated identical registrations do not grow the
    # registry (openai/grok-style clients re-register on reconnect).
    for existing_id, rec in clients.items():
        if rec.get("redirect_uris") == redirect_uris and rec.get("client_name") == client_name:
            await _send_json(send, 201, _dcr_response(existing_id, rec))
            return

    # Bounded registry: rather than hard-locking-out legitimate onboarding when
    # full (an availability DoS an unauthenticated attacker could trigger),
    # LRU-evict the oldest client that never completed a token exchange. A
    # client that HAS issued a token (has a live family on disk) is never
    # evicted this way.
    if len(clients) >= MAX_REGISTERED_CLIENTS and not _evict_one_stale_client(clients):
        logger.warning(
            "OAuth: registration refused with 429: %d clients registered, the bound is %d, "
            "and none could be evicted",
            len(clients),
            MAX_REGISTERED_CLIENTS,
        )
        await _send_json(
            send,
            429,
            {
                "error": "registration_limit_reached",
                "error_description": (
                    "Client registry is full of active clients. The owner can prune "
                    "by clearing the gemini_bridge OAuth client registry."
                ),
            },
        )
        return

    client_id = "gemini-" + secrets.token_urlsafe(16)
    issued_at = int(_now().timestamp())
    record = {
        "client_id": client_id,
        "client_name": client_name,
        "redirect_uris": redirect_uris,
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "scope": meta.get("scope", DEFAULT_SCOPE),
        "client_id_issued_at": issued_at,
        "registered_by": "dcr",
    }
    clients[client_id] = record
    _save_clients(clients)
    logger.info("OAuth DCR: registered client_id=%s redirect_uris=%s", client_id, redirect_uris)

    await _send_json(send, 201, _dcr_response(client_id, record))


# What the registration log line may carry (first connection, P2): the body's
# top-level key NAMES, and the VALUES of these five fields only. Nothing else
# from the body (no redirect URI, no client name, no logo or other URI).
_REGISTRATION_LOGGED_FIELDS = (
    "token_endpoint_auth_method",
    "grant_types",
    "response_types",
    "scope",
    "application_type",
)
# Each logged value and key name is cut to this many characters. Set by: the
# first-connection fix of 2026-12-07. Why: one line per
# unauthenticated request must stay one readable line. Measured from: the
# values a client sends here are short words or short lists. Reached: the text
# is cut silently at 120 characters; the line still names the field.
_REGISTRATION_LOG_VALUE_CHARS = 120
# At most this many key names in the line. Set by: this build (first
# connection, 2026-12-07). Why: the key names are the caller's own strings and
# the body may be 64 KB; the line must stay bounded. Measured from: RFC 7591
# section 2 names about twenty client metadata fields, so a real client sends
# fewer. Reached: the line lists the first 20 names and says how many more
# there were ("+N more").
_REGISTRATION_LOG_MAX_KEYS = 20


def _log_registration_asked(meta) -> None:
    """One INFO line per registration request saying what the client asked
    for, and that the door answers `none` (no secret). Values are written as
    JSON (so a newline in one cannot start a new log line) and cut."""
    cut = _REGISTRATION_LOG_VALUE_CHARS
    if not isinstance(meta, dict):
        logger.info(
            "Gemini door registration asked: keys=(the body is not a JSON object) "
            "answered_auth_method=none"
        )
        return
    names = [str(k)[:cut] for k in meta]
    shown = json.dumps(names[:_REGISTRATION_LOG_MAX_KEYS])
    if len(names) > _REGISTRATION_LOG_MAX_KEYS:
        shown += f" (+{len(names) - _REGISTRATION_LOG_MAX_KEYS} more)"
    fields = " ".join(
        f"{name}={json.dumps(meta[name])[:cut] if name in meta else 'absent'}"
        for name in _REGISTRATION_LOGGED_FIELDS
    )
    logger.info(
        "Gemini door registration asked: keys=%s %s answered_auth_method=none", shown, fields
    )


def _dcr_response(client_id: str, record: dict) -> dict:
    """RFC 7591 registration response for a stored client record."""
    return {
        "client_id": client_id,
        "client_id_issued_at": record.get("client_id_issued_at"),
        "redirect_uris": record.get("redirect_uris", []),
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": record.get("client_name"),
        "scope": record.get("scope", DEFAULT_SCOPE),
    }


def _client_has_live_family(client_id: str) -> bool:
    """True if this client has ever been issued a token (a token file names it).
    Such clients are never LRU-evicted by a registration flood."""
    for base in (_TOKENS_DIR, _REFRESH_DIR):
        for path in base.glob("*.json"):
            try:
                if json.loads(path.read_text()).get("client_id") == client_id:
                    return True
            except (OSError, json.JSONDecodeError):
                continue
    return False


def _evict_one_stale_client(clients: dict) -> bool:
    """Evict the oldest DCR client that never completed a token exchange.
    Mutates `clients`. Returns True if one was evicted (room made)."""
    candidates = [
        (rec.get("client_id_issued_at", 0), cid)
        for cid, rec in clients.items()
        if rec.get("registered_by") == "dcr" and not _client_has_live_family(cid)
    ]
    if not candidates:
        return False
    candidates.sort()
    _, victim = candidates[0]
    clients.pop(victim, None)
    logger.warning("OAuth DCR: LRU-evicted stale unused client %s to make room", victim)
    return True


# ── Authorize endpoint ───────────────────────────────────────────────────────


def _validate_authorize_params(
    client_id: str,
    redirect_uri: str,
    code_challenge: str,
    code_challenge_method: str,
    resource: str,
) -> str | None:
    """Shared GET/POST validation. Returns an error string, or None if valid."""
    if not _is_known_client(client_id):
        return f"unknown_client: {client_id}"
    if not redirect_uri:
        return "redirect_uri required"
    if not _redirect_uri_allowed(client_id, redirect_uri):
        return f"redirect_uri not allowed for client {client_id}"
    # Spec item 3: PKCE S256, no exceptions. The openai bridge's optional-PKCE
    # and plain-tolerance paths are deliberately not carried over.
    if not code_challenge:
        return "code_challenge required — this authorization server mandates PKCE (S256)"
    if code_challenge_method != "S256":
        return "code_challenge_method must be S256"
    # Spec item 2: RFC 8707. Absent is tolerated (token still binds to the
    # canonical audience); a present-but-foreign resource is refused.
    if resource and not resource_acceptable(resource):
        return f"invalid_target: this authorization server only serves {CANONICAL_RESOURCE}"
    return None


async def handle_authorize(scope, receive, send) -> None:
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("gemini"))
        return
    method = scope.get("method", "GET")
    if method == "GET":
        await _authorize_get(scope, send)
    elif method == "POST":
        await _authorize_post(receive, send)
    else:
        await _send_text(send, 405, "Method not allowed")


async def _authorize_get(scope, send) -> None:
    q = _q(scope)
    client_id = q.get("client_id", "")
    redirect_uri = q.get("redirect_uri", "")
    response_type = q.get("response_type", "")
    code_challenge = q.get("code_challenge", "")
    code_challenge_method = q.get("code_challenge_method", "")
    state = q.get("state", "")
    scope_str = q.get("scope", "")
    resource = q.get("resource", "")

    if response_type != "code":
        await _send_text(send, 400, "unsupported_response_type — must be 'code'")
        return
    error = _validate_authorize_params(
        client_id, redirect_uri, code_challenge, code_challenge_method, resource
    )
    if error:
        await _send_text(send, 400, error)
        return

    # A run of sign-ins that never succeed never mints, so the approvals are
    # pruned here too, not only at a mint (the Gemini door tidy-up of 2026-12-07).
    _prune_stale_approvals()

    bound_audience = _normalize_resource(resource) if resource else CANONICAL_RESOURCE
    tap_code = _mint_tap_code()
    summary = f"Approve {DOOR_LABEL} · client {client_id} → {redirect_uri}"
    requester_ip = _real_client_ip(scope)

    # Delegate the human-approval decision to the bridge's phone-tap gate
    # (loopback, master BRIDGE_TOKEN). Fail closed on ANY error/non-2xx: no
    # approval record is persisted, no waiting page that could ever complete
    # is rendered, no code — mirrors the old unset-passphrase 503 exactly.
    approval = await _bridge_approval_request(
        summary=summary,
        client_id=client_id,
        redirect_uri=redirect_uri,
        audience=bound_audience,
        code=tap_code,
        requester_ip=requester_ip,
    )
    aid = (approval or {}).get("approval_id", "")
    if not approval or not aid or not _valid_approval_id(aid):
        await _send_text(
            send,
            503,
            "Authorization is unavailable: the phone-tap approval service could not be "
            "reached. No connector can be authorized until it is. The owner of this Stack "
            "can read the reason in its log.",
        )
        return

    display_code = approval.get("code") or tap_code
    binding = _compute_binding(client_id, redirect_uri, bound_audience, code_challenge)
    _save_approval(
        aid,
        {
            "aid": aid,
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "bound_audience": bound_audience,
            "code_challenge": code_challenge,
            "code_challenge_method": code_challenge_method,
            "scope": scope_str,
            "state": state,
            "resource": resource,
            "code": display_code,
            "binding": binding,
            "created_at": _now().isoformat(),
        },
    )

    html = _render_waiting_page(
        aid=aid,
        code=display_code,
        client_id=client_id,
        redirect_uri=redirect_uri,
        bound_audience=bound_audience,
        code_challenge=code_challenge,
        scope_str=scope_str,
        state=state,
        resource=resource,
        notification_sent=bool(approval.get("notification_sent", True)),
    )
    await _send_html(send, 200, html)


def _render_waiting_page(
    *,
    aid: str,
    code: str,
    client_id: str,
    redirect_uri: str,
    bound_audience: str,
    code_challenge: str,
    scope_str: str,
    state: str,
    resource: str,
    notification_sent: bool,
) -> str:
    """The 'check your phone' waiting page. All server-known values are
    HTML-escaped via `_esc` — no value the JS reads is ever interpolated
    into a script string literal; it is carried via HTML-attribute
    (`data-*`) round-tripping instead (`_esc` is attribute-safe; a JS
    string-literal is not the same escaping context)."""
    deny_params = {"error": "access_denied"}
    if state:
        deny_params["state"] = state
    deny_url = _append_params(redirect_uri, deny_params)
    status_url = "/gemini/oauth/authorize/status?approval_id=" + urllib.parse.quote(aid)

    safe_aid = _esc(aid)
    safe_code = _esc(code)
    safe_client = _esc(client_id)
    safe_redirect = _esc(redirect_uri)
    safe_audience = _esc(bound_audience)
    safe_scope = _esc(scope_str or f"{DEFAULT_SCOPE} (reads; every write becomes a proposal)")
    safe_state = _esc(state)
    safe_challenge = _esc(code_challenge)
    safe_resource = _esc(resource)
    safe_deny_url = _esc(deny_url)
    safe_status_url = _esc(status_url)
    owner = read_owner()  # sovereign_stack.owner (owner-everywhere build, 2026-12-01)
    safe_owner_whose = _esc_text(owner.whose())
    safe_owner_possessive = _esc_text(owner.possessive)
    notify_note = (
        ""
        if notification_sent
        else '<p class="muted" id="notify-note">Push notification may not have arrived — '
        "open the ntfy app and check the topic directly.</p>"
    )

    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>Check your phone — Sovereign Stack</title>
<style>
body {{ font-family: -apple-system, system-ui, sans-serif; max-width: 560px;
       margin: 4em auto; padding: 0 1.2em; line-height: 1.55; color: #1a1a1a; }}
h1 {{ font-size: 1.4em; margin-bottom: 0.4em; }}
.card {{ border: 1px solid #d8d8d8; border-radius: 10px; padding: 2em;
        background: #fafafa; text-align: center; }}
dl {{ margin: 1.2em 0; text-align: left; }}
dt {{ font-weight: 600; margin-top: 0.6em; color: #555; font-size: 0.85em;
      text-transform: uppercase; letter-spacing: 0.04em; }}
dd {{ margin: 0.2em 0 0.4em 0; }}
code {{ background: #ececec; padding: 0.15em 0.45em; border-radius: 4px;
        font-size: 0.92em; word-break: break-all; }}
.tapcode {{ font-size: 1.8em; font-weight: 700; letter-spacing: 0.03em;
           margin: 0.6em 0; color: #111; }}
.spinner {{ width: 28px; height: 28px; margin: 1em auto; border-radius: 50%;
           border: 3px solid #ddd; border-top-color: #111;
           animation: spin 0.8s linear infinite; }}
@keyframes spin {{ to {{ transform: rotate(360deg); }} }}
.muted {{ color: #666; font-size: 0.9em; }}
.terminal {{ display: none; }}
</style>
</head>
<body>
<div class="card" id="wait" data-aid="{safe_aid}" data-deny-url="{safe_deny_url}"
     data-status-url="{safe_status_url}">
<h1>Check your phone</h1>
<p>A Gemini client is requesting access to the Sovereign Stack through the Gemini door.
Only {safe_owner_whose} tap on {safe_owner_possessive} phone can approve it.</p>
<div class="tapcode" id="tapcode">{safe_code}</div>
<p class="muted">Match this code to the one on your phone before tapping Approve.</p>
<div class="spinner" id="spinner"></div>
<p class="muted" id="waiting-note">Waiting for approval…</p>
{notify_note}
<dl>
<dt>Client</dt><dd><code>{safe_client}</code></dd>
<dt>Substrate identity</dt><dd><code>gemini-google</code></dd>
<dt>Scope requested</dt><dd><code>{safe_scope}</code></dd>
<dt>Audience</dt><dd><code>{safe_audience}</code></dd>
<dt>Redirect target</dt><dd><code>{safe_redirect}</code></dd>
</dl>
<p class="terminal muted" id="terminal-note">This request expired. Reload the page to try again.</p>
<form method="post" action="/gemini/oauth/authorize" id="complete">
<input type="hidden" name="action" value="approve"/>
<input type="hidden" name="approval_id" value="{safe_aid}"/>
<input type="hidden" name="client_id" value="{safe_client}"/>
<input type="hidden" name="redirect_uri" value="{safe_redirect}"/>
<input type="hidden" name="code_challenge" value="{safe_challenge}"/>
<input type="hidden" name="code_challenge_method" value="S256"/>
<input type="hidden" name="state" value="{safe_state}"/>
<input type="hidden" name="scope" value="{_esc(scope_str)}"/>
<input type="hidden" name="resource" value="{safe_resource}"/>
</form>
</div>
<script>
(function () {{
  var el = document.getElementById('wait');
  var statusUrl = el.getAttribute('data-status-url');
  var denyUrl = el.getAttribute('data-deny-url');
  var spinner = document.getElementById('spinner');
  var waitingNote = document.getElementById('waiting-note');
  var terminalNote = document.getElementById('terminal-note');
  var elapsedMs = 0;
  var intervalMs = 5000;
  var maxMs = {APPROVAL_PAGE_STOP_SECONDS * 1000}; // {APPROVAL_PAGE_STOP_SECONDS}s pending window
  var timer = null;

  function stop(message) {{
    if (timer) {{ clearInterval(timer); timer = null; }}
    if (spinner) {{ spinner.style.display = 'none'; }}
    if (message && waitingNote) {{ waitingNote.textContent = message; }}
  }}

  function poll() {{
    elapsedMs += intervalMs;
    if (elapsedMs > maxMs) {{
      stop('This request expired.');
      if (terminalNote) {{ terminalNote.style.display = 'block'; }}
      return;
    }}
    fetch(statusUrl, {{ cache: 'no-store' }})
      .then(function (r) {{ return r.json(); }})
      .then(function (body) {{
        var status = body && body.status;
        if (status === 'approved') {{
          stop('Approved — completing…');
          document.getElementById('complete').submit();
        }} else if (status === 'denied' || status === 'expired') {{
          // Only these two are an actual decision the phone made. The
          // server already normalizes anything else (including a stray
          // slow_down or an unrecognized future value) to 'pending', but
          // this allowlist is belt-and-suspenders: an unexpected status
          // must NEVER abort a live wait, so only an explicit denied or
          // expired ever redirects.
          stop('Not approved.');
          window.location.href = denyUrl;
        }} else {{
          // pending | unavailable | anything unexpected: keep polling.
          // 'unavailable' is a transient bridge hiccup, not a decision.
          if (body && body.notification_sent === false && waitingNote) {{
            waitingNote.textContent = 'Waiting — push may not have arrived. Open your ntfy app.';
          }}
        }}
      }})
      .catch(function () {{ /* transient poll hiccup — try again next tick */ }});
  }}

  timer = setInterval(poll, intervalMs);
}})();
</script>
</body>
</html>"""


async def _authorize_post(receive, send) -> None:
    body = await _read_body_or_413(receive, send)
    if body is None:
        return
    form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}

    action = form.get("action", "")
    client_id = form.get("client_id", "")
    redirect_uri = form.get("redirect_uri", "")
    code_challenge = form.get("code_challenge", "")
    code_challenge_method = form.get("code_challenge_method", "")
    state = form.get("state", "")
    scope_str = form.get("scope", "")
    resource = form.get("resource", "")
    aid = form.get("approval_id", "")

    if action != "approve":
        params = {"error": "access_denied"}
        if state:
            params["state"] = state
        # Even the deny redirect only ever goes to a pinned target.
        if redirect_uri_pinned(redirect_uri):
            await _send_handoff_page(send, _append_params(redirect_uri, params))
        else:
            await _send_text(send, 400, "redirect_uri not allowed")
        return

    # THE resource-owner authentication. OAuth authenticates the client; the
    # ntfy phone-tap (delegated to the bridge, over loopback) authenticates
    # the human. No known approval_id => no code, ever.
    record = _load_approval(aid) if _valid_approval_id(aid) else None
    if record is None:
        await _send_text(
            send, 403, "Approval refused: unknown, expired, or already-used approval_id."
        )
        return

    # Binding check (SSE-side, authoritative — the SSE is the only party that
    # mints the code): recompute from the submitted form and compare
    # constant-time to what the GET render stored (a build ruling of 2026-12-07). A
    # mismatch means this POST does not describe the request the owner saw and
    # tapped approve on — replay/tamper signal.
    bound_audience = _normalize_resource(resource) if resource else CANONICAL_RESOURCE
    recomputed_binding = _compute_binding(client_id, redirect_uri, bound_audience, code_challenge)
    if not hmac.compare_digest(recomputed_binding, record.get("binding", "")):
        logger.warning(
            "OAuth: authorize binding MISMATCH aid=%s client=%s — refused",
            aid[:12],
            client_id,
        )
        await _send_text(
            send, 403, "Approval refused: submitted request does not match the approved one."
        )
        return

    # Re-validate everything (defence in depth — POST data could be tampered).
    error = _validate_authorize_params(
        client_id, redirect_uri, code_challenge, code_challenge_method, resource
    )
    if error:
        await _send_text(send, 400, error)
        return

    # The bridge's atomic approved→consumed flip (loopback, master
    # BRIDGE_TOKEN). Only a returned {approved: true} may proceed to mint —
    # any bridge error, non-2xx, or {approved: false} fails closed.
    confirmation = await _bridge_approval_confirm(aid)
    if confirmation is None or confirmation.get("approved") is not True:
        logger.warning(
            "OAuth: authorize approval NOT confirmed aid=%s client=%s reason=%s",
            aid[:12],
            client_id,
            (confirmation or {}).get("reason", "bridge_unreachable_or_non_2xx"),
        )
        await _send_text(
            send,
            403,
            "Approval refused: the phone tap was not confirmed (denied, expired, or already used).",
        )
        return

    # Belt-and-suspenders single-use on top of the bridge's atomic flip.
    # Deleted only on the success path (spec §3c step 4) — a transient
    # confirm hiccup must not strand the local record before a legitimate
    # retry finds it again.
    _delete_approval(aid)

    # THE only code-mint site in this module, reachable only through the
    # {approved: true} branch above.
    code = secrets.token_urlsafe(32)
    code_data = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "scope": scope_str or DEFAULT_SCOPE,
        "audience": bound_audience,
        "issued_at": _now().isoformat(),
        "substrate": SUBSTRATE,
        # Reached only through the {approved: true} branch above: the owner's
        # own tap, confirmed by the bridge's atomic flip. Carried into the
        # family at the code exchange (R6, 2026-12-02; see OWNER_TAP_FIELD).
        OWNER_TAP_FIELD: _now().isoformat(),
    }
    _save_code(code, code_data)
    logger.info(
        "OAuth: issued auth code for client=%s substrate=%s audience=%s",
        client_id,
        SUBSTRATE,
        code_data["audience"],
    )

    params = {"code": code}
    if state:
        params["state"] = state
    # A page, not a 302 (P3). redirect_uri was re-validated above against the
    # client's registered URIs and the pin set.
    await _send_handoff_page(send, _append_params(redirect_uri, params))


# Only these three ever count as a DECISION to the polling browser. The
# connector-authorize status endpoint is master-gated and the only poller is
# the trusted SSE (~5s, on behalf of one browser) — arrival's anti-abuse
# poll-discipline (which can emit `slow_down`) does not apply to this path,
# but even so an unexpected/unrecognized status (a bridge hiccup, a future
# status value, a `slow_down` that reaches here anyway) must NEVER read as a
# refusal and abort a live wait (FIX 1). Anything outside this set normalizes
# to "pending" — the 900s pending-window expiry is what eventually ends a
# truly stuck wait, not a misread status.
_TERMINAL_STATUSES = frozenset({"approved", "denied", "expired"})


async def handle_gemini_oauth_authorize_status(scope, receive, send) -> None:
    """GET /gemini/oauth/authorize/status?approval_id=<aid> — the waiting
    page's poll target. Proxies to the bridge's read-only status oracle
    (GET /api/approval/status/{aid}); never flips state, never mints. Fails
    closed to a non-approved status on any bridge error — an unreachable
    bridge must never read as 'approved' to the polling browser. Any status
    the bridge returns that is NOT approved/denied/expired is normalized to
    'pending' here (FIX 1, belt-and-suspenders against a bridge-side
    `slow_down` or any other unexpected value aborting the wait)."""
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("gemini"))
        return
    if scope.get("method", "GET") != "GET":
        await _send_json(send, 405, {"error": "method_not_allowed"})
        return
    aid = _q(scope).get("approval_id", "")
    if not aid:
        await _send_json(send, 400, {"error": "approval_id required"})
        return
    # A value of the wrong shape, or one this door never stored, is answered
    # exactly as the bridge answers an unknown id, and nothing is forwarded.
    if not _valid_approval_id(aid) or _load_approval(aid) is None:
        await _send_json(send, 200, {"status": "expired"})
        return
    body = await _bridge_approval_status(aid)
    if body is None:
        await _send_json(send, 503, {"status": "unavailable"})
        return
    raw_status = body.get("status", "pending")
    resp = {"status": raw_status if raw_status in _TERMINAL_STATUSES else "pending"}
    if "notification_sent" in body:
        resp["notification_sent"] = body["notification_sent"]
    if "poll_interval_seconds" in body:
        resp["poll_interval_seconds"] = body["poll_interval_seconds"]
    await _send_json(send, 200, resp)


# ── The client's id from a Basic header (first connection, P1) ──────────────
# One public report of a connector project says Gemini registers asking
# for client_secret_basic and then presents its id in `Authorization: Basic`,
# not in the form body. RFC 6749 section 2.3.1: the user part, form-url-decoded,
# is the client id. The password part is IGNORED: this door issues no secret and
# checks none; PKCE and the audience check stay the proof. A DELIBERATE
# DIFFERENCE from the Claude module, which reads the body only.


def _basic_client_id(scope: dict) -> tuple[str | None, str]:
    """(client id, error). (None, "") when no Basic header was sent; ("", why)
    when one was sent and is malformed. Never logs or returns the password."""
    values = [v for k, v in (scope.get("headers") or []) if k.lower() == b"authorization"]
    basics = [v for v in values if v.split(b" ", 1)[0].strip().lower() == b"basic"]
    if not basics:
        return None, ""
    if len(values) > 1:
        return "", "more than one Authorization header"
    rest = basics[0].split(b" ", 1)[1].strip() if b" " in basics[0] else b""
    try:
        decoded = base64.b64decode(rest, validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return "", "malformed Basic credentials"
    if ":" not in decoded:
        return "", "malformed Basic credentials"
    try:
        client_id = urllib.parse.unquote_plus(decoded.split(":", 1)[0], errors="strict")
    except UnicodeDecodeError:
        return "", "malformed Basic credentials"
    if not client_id:
        return "", "malformed Basic credentials"
    return client_id, ""


def _resolve_client_id(scope: dict, form: dict) -> tuple[str, str, str]:
    """(client id, source, error). Source is where the id came from: "body",
    "basic" or "none" (the body wins when both carry the same id). A non-empty
    error means refuse with invalid_client: a malformed Basic header, or a body
    and a header that name different clients."""
    body_id = form.get("client_id", "")
    header_id, header_error = _basic_client_id(scope)
    source = "body" if body_id else ("basic" if header_id is not None else "none")
    if header_error:
        return "", source, header_error
    if body_id and header_id is not None and header_id != body_id:
        return "", source, "client_id in the body and in the Authorization header differ"
    if body_id:
        return body_id, source, ""
    return header_id or "", source, ""


async def _send_invalid_client(send, description: str) -> None:
    # 400, as every other invalid_client this door answers. RFC 6749 section
    # 5.2 asks for 401 when the client authenticated by header; this door
    # authenticates no client (no secret exists), so it keeps one status.
    await _send_json(send, 400, {"error": "invalid_client", "error_description": description})


# ── Token endpoint ───────────────────────────────────────────────────────────


# The words the exchange line may carry (first connection, P5). The outcome is
# one of these OAuth error codes, a fixed success word, or http_<status>; the
# grant is a fixed word, never the caller's text.
_EXCHANGE_ERROR_WORDS = frozenset(
    {
        "invalid_request",
        "invalid_client",
        "invalid_grant",
        "unauthorized_client",
        "unsupported_grant_type",
        "invalid_scope",
        "invalid_target",
        "method_not_allowed",
        "request_entity_too_large",
    }
)
_EXCHANGE_GRANT_WORDS = frozenset({"authorization_code", "refresh_token"})


async def handle_token(scope, receive, send) -> None:
    """POST /gemini/oauth/token — authorization_code and refresh_token grants.

    Accepts application/x-www-form-urlencoded bodies (spec item 7). Responds
    promptly with definitive JSON errors — never a hang, never a 404 — so a
    misbehaving client cannot spiral into the #4030 discovery-retry shape.

    Every request leaves exactly one INFO line (first connection, P5): the
    grant type, where the client id came from (body, basic, none), and the
    outcome. No values: no code, verifier, pass or client id. The answer is
    watched on its way out; a success body (it holds the passes) is never read.
    """
    seen = {"grant": "unread", "source": "none", "status": None, "error": None}

    async def watched(message):
        if message.get("type") == "http.response.start":
            seen["status"] = message.get("status")
        elif (
            message.get("type") == "http.response.body"
            and seen["status"] != 200
            and seen["error"] is None
        ):
            try:
                seen["error"] = json.loads(message.get("body") or b"{}").get("error")
            except (ValueError, AttributeError):
                seen["error"] = ""
        await send(message)

    try:
        await _handle_token(scope, receive, watched, seen)
    finally:
        if seen["status"] == 200:
            outcome = "issued" if seen["grant"] == "authorization_code" else "refreshed"
        elif seen["error"] in _EXCHANGE_ERROR_WORDS:
            outcome = seen["error"]
        elif seen["status"] is None:
            outcome = "no_answer"
        else:
            outcome = f"http_{int(seen['status'])}"
        logger.info(
            "Gemini door exchange: grant=%s client_id_from=%s outcome=%s",
            seen["grant"],
            seen["source"],
            outcome,
        )


async def _handle_token(scope, receive, send, seen: dict) -> None:
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("gemini"))
        return
    if scope.get("method", "POST") != "POST":
        await _send_json(send, 405, {"error": "method_not_allowed"})
        return

    body = await _read_body_or_413(receive, send)
    if body is None:
        return
    form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
    grant_type = form.get("grant_type", "")
    seen["grant"] = grant_type if grant_type in _EXCHANGE_GRANT_WORDS else "other"

    # P1: the client id may come in a Basic header. Resolved BEFORE the code is
    # looked up, so a refused header never spends the owner's tap.
    client_id, seen["source"], client_error = _resolve_client_id(scope, form)
    if client_error:
        await _send_invalid_client(send, client_error)
        return
    form["client_id"] = client_id

    if grant_type == "authorization_code":
        await _token_authorization_code(form, send)
    elif grant_type == "refresh_token":
        await _token_refresh(form, send)
    else:
        await _send_json(
            send,
            400,
            {
                "error": "unsupported_grant_type",
                "error_description": "Supported: authorization_code, refresh_token",
            },
        )


async def _token_authorization_code(form: dict, send) -> None:
    code = form.get("code", "")
    code_verifier = form.get("code_verifier", "")
    redirect_uri = form.get("redirect_uri", "")
    client_id = form.get("client_id", "")
    resource = form.get("resource", "")

    code_data = _load_code(code)
    if code_data is None:
        await _send_json(
            send,
            400,
            {"error": "invalid_grant", "error_description": "Authorization code not found"},
        )
        return

    # Single-use: delete immediately, regardless of validation outcome below.
    _delete_code(code)

    try:
        issued_at = datetime.fromisoformat(code_data["issued_at"])
    except (ValueError, KeyError):
        await _send_json(
            send, 400, {"error": "invalid_grant", "error_description": "Code metadata corrupt"}
        )
        return
    code_age = _now() - issued_at
    if code_age > timedelta(seconds=CODE_TTL_SECONDS):
        logger.info(
            "OAuth: an authorization code expired: %d seconds old, the lifetime is %d seconds",
            int(code_age.total_seconds()),
            CODE_TTL_SECONDS,
        )
        await _send_json(send, 400, {"error": "invalid_grant", "error_description": "Code expired"})
        return

    if code_data.get("client_id") != client_id:
        await _send_json(
            send, 400, {"error": "invalid_client", "error_description": "client_id mismatch"}
        )
        return
    if code_data.get("redirect_uri") != redirect_uri:
        await _send_json(
            send, 400, {"error": "invalid_grant", "error_description": "redirect_uri mismatch"}
        )
        return

    # PKCE — mandatory, S256 only (spec item 3). Codes are only ever minted
    # with a challenge, but fail closed if one somehow lacks it.
    stored_challenge = code_data.get("code_challenge", "")
    if not stored_challenge or not _verify_pkce_s256(code_verifier, stored_challenge):
        await _send_json(
            send,
            400,
            {
                "error": "invalid_grant",
                "error_description": "PKCE verification failed (S256 required)",
            },
        )
        return

    # RFC 8707 (spec item 2): if the client repeats the resource at the token
    # endpoint it must match the audience bound at authorize time.
    audience = code_data.get("audience", CANONICAL_RESOURCE)
    if resource and _normalize_resource(resource) != _normalize_resource(audience):
        await _send_json(
            send,
            400,
            {
                "error": "invalid_target",
                "error_description": "resource does not match the authorized audience",
            },
        )
        return

    family_id = secrets.token_hex(16)
    response = _mint_token_pair(
        client_id=client_id,
        scope=code_data.get("scope") or DEFAULT_SCOPE,
        audience=audience,
        family_id=family_id,
        owner_tap_confirmed_at=code_data.get(OWNER_TAP_FIELD) or None,
    )
    logger.info(
        "OAuth: issued token pair for client=%s family=%s audience=%s",
        client_id,
        family_id[:12],
        audience,
    )
    await _send_json(send, 200, response)


async def _token_refresh(form: dict, send) -> None:
    refresh_token = form.get("refresh_token", "")
    client_id = form.get("client_id", "")
    resource = form.get("resource", "")

    data = _load_record("refresh", refresh_token)
    if data is None or data.get("substrate") != SUBSTRATE:
        await _send_json(
            send, 400, {"error": "invalid_grant", "error_description": "Refresh token not found"}
        )
        return
    # An ended family, or a record with no family, is refused before anything
    # is minted (the Gemini door tidy-up of 2026-12-07).
    if family_ended(data.get("family_id")):
        await _send_json(
            send, 400, {"error": "invalid_grant", "error_description": "Refresh token revoked"}
        )
        return

    status = data.get("status", "")
    if status != "active":
        await _send_json(
            send, 400, {"error": "invalid_grant", "error_description": "Refresh token revoked"}
        )
        return
    if _expired(data):
        logger.info(
            "OAuth: a refresh pass expired unused (family %s; the lifetime is %d seconds)",
            str(data.get("family_id", ""))[:12],
            REFRESH_TOKEN_TTL_SECONDS,
        )
        await _send_json(
            send, 400, {"error": "invalid_grant", "error_description": "Refresh token expired"}
        )
        return
    if data.get("client_id") != client_id:
        await _send_json(
            send, 400, {"error": "invalid_client", "error_description": "client_id mismatch"}
        )
        return
    audience = data.get("audience", CANONICAL_RESOURCE)
    if resource and _normalize_resource(resource) != _normalize_resource(audience):
        await _send_json(
            send,
            400,
            {
                "error": "invalid_target",
                "error_description": "resource does not match the granted audience",
            },
        )
        return

    # NO ROTATION (Google: "return the exact same Refresh Token ... and extend
    # its expiration date"). The same refresh token comes back, its expiry
    # moves out by the refresh window, and a new access token is minted in the
    # same family. Revocation still removes the whole family.
    response = _refresh_in_place(refresh_token, data)
    # The second look (the Gemini door tidy-up of 2026-12-07): the owner's revoke may have run between
    # this grant's load and its save. If the family is marked now, what was
    # just minted is undone and the refresh is refused.
    if _undo_refresh_if_ended(refresh_token, data, response):
        await _send_json(
            send, 400, {"error": "invalid_grant", "error_description": "Refresh token revoked"}
        )
        return
    logger.info(
        "OAuth: refreshed in place (no rotation) for client=%s family=%s",
        client_id,
        data.get("family_id", "")[:12],
    )
    await _send_json(send, 200, response)


def _undo_refresh_if_ended(refresh_token: str, data: dict, response: dict) -> bool:
    """After a refresh's save: if the family's marker is there now, remove the
    access pass this refresh just minted, write the refresh record back as
    revoked, and return True (the caller answers invalid_grant)."""
    family_id = data.get("family_id")
    if not family_ended(family_id):
        return False
    path = _token_path("access", response.get("access_token", ""))
    if path is not None:
        path.unlink(missing_ok=True)
    data["status"] = "revoked"
    data["revoked_at"] = _now().isoformat()
    _save_record("refresh", refresh_token, data)
    logger.warning(
        "OAuth: a refresh of family %s met its revoke; what it minted was undone",
        str(family_id)[:12],
    )
    return True


def _refresh_in_place(refresh_token: str, data: dict) -> dict:
    """Mint a new access token for the refresh record's family, extend the
    refresh record's expiry, and return the token response carrying the SAME
    refresh token. The tap stamp rides the family into the new access token."""
    _prune_expired()
    now = _now()
    new_access = secrets.token_hex(32)
    stamp = data.get(OWNER_TAP_FIELD)
    tap = {OWNER_TAP_FIELD: stamp} if isinstance(stamp, str) and stamp else {}
    scope = data.get("scope") or DEFAULT_SCOPE
    _save_record(
        "access",
        new_access,
        {
            "token_type": "access",
            "client_id": data.get("client_id", ""),
            "substrate": SUBSTRATE,
            "scope": scope,
            "audience": data.get("audience", CANONICAL_RESOURCE),
            "family_id": data.get("family_id", ""),
            "issued_at": now.isoformat(),
            "expires_at": (now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS)).isoformat(),
            **tap,
        },
    )
    data["expires_at"] = (now + timedelta(seconds=REFRESH_TOKEN_TTL_SECONDS)).isoformat()
    data["last_refreshed_at"] = now.isoformat()
    _save_record("refresh", refresh_token, data)
    return {
        "access_token": new_access,
        "token_type": "Bearer",
        "expires_in": ACCESS_TOKEN_TTL_SECONDS,
        "refresh_token": refresh_token,
        "scope": scope,
    }


# ── Revocation endpoint (RFC 7009) ───────────────────────────────────────────


async def handle_revoke(scope, receive, send) -> None:
    """
    POST /gemini/oauth/revoke — revokes the presented token's WHOLE family
    (access + refresh), honoring "every grant one-call revocable". Always
    responds 200 with an empty JSON object (RFC 7009 §2.2 — no oracle for
    probing whether a token existed).
    """
    if scope.get("method", "POST") != "POST":
        await _send_json(send, 405, {"error": "method_not_allowed"})
        return

    body = await _read_body_or_413(receive, send)
    if body is None:
        return
    form = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode()).items()}
    token = form.get("token", "")
    # P1: a client id from a Basic header counts as one presented in the body.
    client_id, _source, client_error = _resolve_client_id(scope, form)
    if client_error:
        await _send_invalid_client(send, client_error)
        return

    data = _load_record("access", token) or _load_record("refresh", token)
    if data is not None and (not client_id or data.get("client_id") == client_id):
        revoke_family(data.get("family_id", ""))
    await _send_json(send, 200, {})


# ── Discovery endpoints ──────────────────────────────────────────────────────


async def handle_authorization_server_metadata(scope, receive, send) -> None:
    """RFC 8414 — Authorization Server metadata. Also serves the
    openid-configuration alias: MCP clients probe both shapes (the #4030
    retry loop was four discovery endpoints 404ing 32 rounds), so every
    discovery shape answers 200 with the same truth."""
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("gemini"))
        return
    metadata = {
        "issuer": BRIDGE_ISSUER,
        "authorization_endpoint": f"{BRIDGE_ISSUER}/oauth/authorize",
        "token_endpoint": f"{BRIDGE_ISSUER}/oauth/token",
        "registration_endpoint": f"{BRIDGE_ISSUER}/oauth/register",
        "revocation_endpoint": f"{BRIDGE_ISSUER}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "scopes_supported": [DEFAULT_SCOPE],
        "service_documentation": f"{BRIDGE_ISSUER}/info",
    }
    await _send_json(send, 200, metadata)


async def handle_protected_resource_metadata(scope, receive, send) -> None:
    """RFC 9728 — Protected Resource metadata."""
    if BRIDGE_ISSUER is None:
        await _send_json(send, 503, door_not_set_up("gemini"))
        return
    metadata = {
        "resource": CANONICAL_RESOURCE,
        "authorization_servers": [BRIDGE_ISSUER],
        "bearer_methods_supported": ["header"],
        "scopes_supported": [DEFAULT_SCOPE],
        "resource_documentation": f"{BRIDGE_ISSUER}/info",
    }
    await _send_json(send, 200, metadata)


# ── Helpers ──────────────────────────────────────────────────────────────────


def _esc_text(s: str) -> str:
    """HTML-escape a string for a TEXT node (not an attribute): &, < and >.
    Quotes stay as they are, so an apostrophe in the owner's name reads as it
    did when the name was written into the page (owner-everywhere build,
    2026-12-01)."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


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
