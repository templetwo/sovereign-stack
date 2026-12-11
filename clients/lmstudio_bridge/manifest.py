"""What /lmstudio/info says about this door. No key, no hash, no path to either."""

from __future__ import annotations

from .rings import LOCAL_TOOLS, PROXIED_TOOLS


def manifest() -> dict:
    from . import SUBSTRATE, auth
    from .mcp_http import MAX_MCP_BODY_BYTES

    return {
        "door": "lmstudio",
        "substrate": SUBSTRATE,
        "transport": "MCP Streamable HTTP, stateless; POST only (GET and DELETE answer 405)",
        "sign_in": (
            "One static key for this door only, sent as 'Authorization: Bearer <key>'. "
            "The door refuses everything while no key is configured."
        ),
        "key_configured": auth.configured_digest() is not None,
        "read_only": True,
        "protected_records": "always held back; no switch; each read ends with a count",
        "tools": sorted(PROXIED_TOOLS | LOCAL_TOOLS),
        "answered_by_the_door": sorted(LOCAL_TOOLS),
        "max_request_bytes": MAX_MCP_BODY_BYTES,
    }
