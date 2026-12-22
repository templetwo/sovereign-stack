"""Manifest for GET /claude/info — what this route is and how to connect."""

from .oauth import (
    ACCESS_TOKEN_TTL_SECONDS,
    BRIDGE_ISSUER,
    CANONICAL_RESOURCE,
    DEFAULT_SCOPE,
    REFRESH_TOKEN_TTL_SECONDS,
)
from sovereign_stack.owner import read_owner

from .tiers import DESTRUCTIVE_TOOLS

# The owner as these texts name them, read once at import (the
# owner-everywhere build, 2026-12-01; sovereign_stack.owner).
_OWNER = read_owner()



def _at(path: str) -> str | None:
    """An endpoint of this door; None when the door is not set up. /claude/info
    then answers with that refusal and never publishes this manifest."""
    return f"{BRIDGE_ISSUER}{path}" if BRIDGE_ISSUER else None


MANIFEST = {
    "bridge": "claude-ai-bridge",
    "description": (
        "Claude connector for the Sovereign Stack: the native tool surface over "
        "Streamable HTTP, OAuth 2.1-gated. 'Unfiltered identity, gated blast "
        "radius' — full-trust tool access with a destructive tier that requires "
        "a per-use step-up approval through the Door That Asks."
    ),
    "mcp_endpoint": CANONICAL_RESOURCE,
    "transport": "streamable-http (stateless)",
    "authorization": {
        "type": "oauth2.1",
        "issuer": BRIDGE_ISSUER,
        "authorization_endpoint": _at("/oauth/authorize"),
        "token_endpoint": _at("/oauth/token"),
        "registration_endpoint": _at("/oauth/register"),
        "revocation_endpoint": _at("/oauth/revoke"),
        "pkce": "S256 (mandatory)",
        "audience_binding": "RFC 8707 — tokens are bound to the mcp_endpoint and refused elsewhere",
        "access_token_ttl_seconds": ACCESS_TOKEN_TTL_SECONDS,
        "refresh_token_ttl_seconds": REFRESH_TOKEN_TTL_SECONDS,
        "refresh_rotation": "single-use; reuse revokes the token family",
        "scopes": [DEFAULT_SCOPE],
    },
    "resource_owner_auth": (
        "completing the OAuth dance alone does NOT equal operator consent — "
        "GET /authorize delegates a fresh approval to the Sovereign Bridge, "
        f"which pushes an ntfy notification to {_OWNER.whose()} phone; POST /authorize "
        f"mints a code only after {_OWNER.possessive} tap flips that approval to approved "
        "(bridge-side, HMAC-signed, atomic single-use). No passphrase, no "
        "admin-approve fallback — the phone tap is the only gate"
    ),
    "access_model": {
        "base_tier": "every native tool except the destructive tier",
        "destructive_tier": sorted(DESTRUCTIVE_TOOLS),
        "step_up": (
            "destructive tools return step_up_required with a two-word pairing "
            f"code; {_OWNER.who()} approves on {_OWNER.possessive} phone via the Door That "
            "Asks; re-call "
            "the tool after approval. Single-use and argument-bound: one tap "
            f"authorizes exactly one call with the arguments {_OWNER.who()} saw"
        ),
        # R6 (the owner's ruling of 2026-12-01, built 2026-12-02).
        "full_door": (
            "where_did_i_leave_off is in the destructive tier. On a connection whose "
            f"own authorize {_OWNER.who()} tapped, and whose grant is still in force, a "
            f"seat name {_OWNER.subject} once approved for it by tap is not asked again "
            "under that exact name. Any other call meets the step-up above"
        ),
        "unknown_tools": (
            "fabricated tool names return method_not_found; a real tool not "
            "classified at review time fails closed to step-up"
        ),
    },
    "revocation": "python -m clients.claude_bridge.cli revoke-all (HQ) or POST oauth/revoke (client)",
}
