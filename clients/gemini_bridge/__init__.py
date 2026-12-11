"""
Sovereign Stack — Gemini door (/gemini/mcp)

Google's Gemini (the Gemini app, web and phone, and Gemini in a terminal
through the Antigravity CLI) reaching the Stack. Built 2026-12-07 on the
owner's picks: Gemini gets its own door like ChatGPT and Grok; it reads
directly, and every write lands as a proposal he approves.

  - Transport and sign-in are modelled on the Claude door: MCP Streamable
    HTTP, stateless, OAuth 2.1 with mandatory PKCE S256, audience-bound tokens,
    revocation, and the owner's phone tap on every sign-in (oauth.py, a fork).
  - Governance is the ringed doors': reads from the ring-1 list, writes become
    proposals in THIS door's own queue under its own substrate name, nothing
    lands directly, unknown tools refused (rings.py, mcp_http.py).
  - Protected records are held back at this door by default
    (sovereign_stack.protected_guard, the same guard the bridge's seat path
    runs); the other behaviour sits behind one switch that ships off.

On import:
  - registers the gemini-google SubstrateIdentity with the identity gate, with
    NO static bearer env (only tokens this door's OAuth minted open it; the
    master BRIDGE_TOKEN never does);
  - registers the gemini-google BridgeContext (queue, audit, rings);
  - imports oauth.py, which registers the audience-checking token validator.
"""

from bridge_core import (
    BridgeContext,
    SubstrateIdentity,
    register_context,
    register_substrate,
)

from sovereign_stack.provenance import default_sovereign_root

from .rings import COMMIT_TARGETS, RING_1_TOOLS, RING_2_TOOLS

SUBSTRATE = "gemini-google"

_SOVEREIGN_ROOT = default_sovereign_root() / "gemini_bridge"

GEMINI_IDENTITY = SubstrateIdentity(
    substrate=SUBSTRATE,
    # Deliberately empty (a build ruling of 2026-12-07): GEMINI_BRIDGE_TOKEN ships
    # unset and is not read at all. A static key would open the door without
    # the owner's tap; the Gemini app has no field for one anyway.
    bearer_token_env="",
    audit_path=str(_SOVEREIGN_ROOT / "audit"),
    pending_writes_path=str(_SOVEREIGN_ROOT / "pending_writes"),
    sessions_path=str(_SOVEREIGN_ROOT / "sessions"),
    session_id_pattern=None,
    session_id_required_in_first_call=False,
)

register_substrate(GEMINI_IDENTITY)

GEMINI_CONTEXT = BridgeContext(
    substrate=SUBSTRATE,
    pending_writes_dir=_SOVEREIGN_ROOT / "pending_writes",
    audit_dir=_SOVEREIGN_ROOT / "audit",
    sessions_dir=_SOVEREIGN_ROOT / "sessions",
    ring_1_tools=RING_1_TOOLS,
    ring_2_tools=RING_2_TOOLS,
    commit_targets=COMMIT_TARGETS,
    bridge_rest_url="http://127.0.0.1:8100",
    bridge_rest_token_env="BRIDGE_TOKEN",
)

register_context(GEMINI_CONTEXT)

from . import oauth  # noqa: F401, E402
