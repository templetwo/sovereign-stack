"""What /gemini/info says about this door. Built per request, so the protected
mode shown is the one in force in this process right now."""

from __future__ import annotations

from .rings import DOOR_LOCAL_TOOLS, RING_1_TOOLS, RING_2_TOOLS


def manifest() -> dict:
    from . import oauth
    from .mcp_http import (
        MODE_HELD,
        PROTECTED_SWITCH_ENV,
        READS_THAT_WRITE,
        protected_mode,
    )

    mode = protected_mode()
    return {
        "door": "gemini",
        "substrate": "gemini-google",
        "endpoint": oauth.CANONICAL_RESOURCE,
        "transport": "MCP Streamable HTTP, stateless; POST only (GET and DELETE answer 405)",
        "authorization_server": oauth.BRIDGE_ISSUER,
        "sign_in": (
            "OAuth 2.1 authorization code with PKCE S256 (required), dynamic client "
            "registration, audience-bound tokens, revocation; every sign-in needs the "
            "owner's phone tap. Refresh tokens do not rotate."
        ),
        "protected_records": {
            "mode": "held" if mode == MODE_HELD else "as-chatgpt-door",
            "switch": PROTECTED_SWITCH_ENV,
            "note": "Each read ends with a line counting what this door held back.",
        },
        "ring_1": sorted(RING_1_TOOLS),
        "ring_2_proposals": sorted(RING_2_TOOLS),
        "answered_by_the_door": sorted(DOOR_LOCAL_TOOLS),
        "reads_that_write": READS_THAT_WRITE,
        "schemas": (
            "Fixed when a client connects. The Gemini app refreshes them with 'Sync "
            "schema'; a stateless door sends no tools/list_changed, so the Antigravity "
            "CLI re-reads the list when it reconnects."
        ),
    }
