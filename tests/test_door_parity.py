"""THE DOOR MATCHES THE HOUSE: every door's published tool list against the server's own.

A model reaches this Stack through several doors (connectors). Each door
publishes its own list of tools and parameters to the model on the other side.
The server has one list; several doors keep hand-written copies of parts of it.
Until this module nothing failed when a copy and the server drifted apart: a
door could offer a tool the server retired, or a parameter the server does not
know, and the model found out only by being refused.

THE TWO SIDES, AND WHERE EACH COMES FROM
  * The server's side is read from the server's own declarations and nowhere
    else: ``server.list_tools()`` (the list its list-tools handler returns),
    ``server.RETIRED_TOOLS`` (its table of retired names) and
    ``server._ADDITIONAL_ALLOWED_PARAMS`` (the undeclared keys its own unknown-
    argument guard accepts on a commit target). Never from a copy.
  * A door's side is what that door's own publishing function returns, the
    function its MCP list-tools handler is, run here with no network and on the
    test suite's temporary root (tests/conftest.py). The two ringed doors fetch
    the server's list at run time and filter it, so they are run in all three
    of their modes: ``live`` (their HTTP fetch, answered here from the server's
    REAL registry, never a port), ``registry`` (the in-process registry, the
    real one) and ``static`` (both unreachable: only their hand-written copies
    remain, and those are the copies most likely to drift).

THE DOORS (each one found by searching for every MCP ``Server(`` and every
``list_tools`` handler under src/, clients/ and bridge/):
  openai       clients/openai_bridge/mcp_filtered.py  list_bridge_tools
  grok         clients/grok_bridge/mcp_filtered.py    list_bridge_tools
  claude       clients/claude_bridge/mcp_native.py    claude_list_tools
  antigravity  clients/antigravity_connector/bridge_setup.py governed_tool_list,
               which filters the spawned server's raw tools/list; run here on
               the server's real list (sovereign_connector.py:360 and its
               proxy's raw_to_parent call nothing else)
  bridge-rest  bridge/bridge.py GET /api/tools: the server's own list filtered
               by session_tokens.tool_allowed for a scoped token (bridge.py,
               the line ``items = [t for t in items if st.tool_allowed(...)]``).
               The filter function itself is run here on the server's real
               list; the FastAPI handler is not imported into this suite.
  The native /sse and stdio transports publish ``server.list_tools()`` itself.

WHAT FAILS (never allow-listable): a published name the server does not have
(and the door has not declared as its own, see DOOR_ONLY_NAMES); a published
name the server has retired; one name published twice; a parameter whose type
differs; a parameter the server requires that the door neither requires nor
supplies. A parameter the door declares and the server does not, a parameter
the server has and the door lacks, and allowed values that differ in either
direction are differences too: each one is fixed, or it is written into
ALLOW_LIST below, one entry per door, tool, parameter and kind, with a reason.
No wildcard. The list must equal the differences found, in both directions, so
removing an entry turns this red and so does an entry nothing needs any more.

WHAT IS COMPARED, PER PARAMETER: ``type`` (as a set), the allowed values
(``enum`` as a set, and the bounds ``minimum``/``maximum``: a tighter or added
bound narrows, a looser or missing one widens) and, for an array, the same for
``items``. NOT compared: ``description`` and ``default`` (text and a value the
server applies itself, not a contract the model can break), ``exclusiveMinimum``
/``exclusiveMaximum`` (no schema on either side uses them today) and nested
object properties.

A RING-2 PROPOSAL NAME (``propose_insight``, ``propose_learning``,
``end_bridge_session``) is compared with the server's declaration of its
COMMIT TARGET, read from bridge_core.rings.CANONICAL_COMMIT_TARGETS, because
the door forwards its arguments there once the owner approves. A parameter the
door takes for itself before that forward (session_id, the compass fields,
receipt_url) is a ``door_consumed`` entry, and test_every_door_consumed_entry_
is_really_consumed runs the door's own code to prove it never reaches the Stack.

Set by the door-matches-house build, 2026-12-01.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
from collections import namedtuple
from copy import deepcopy
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

Diff = namedtuple("Diff", "door tool param kind")

# Kinds a difference may have. These can never be allow-listed: each one is
# fixed in the door, or the test stays red.
FAILING_KINDS = frozenset(
    {
        "unknown_name",  # a published name the server does not have
        "retired_name",  # a published name the server retired
        "duplicate_name",  # one name published twice by one door
        "type",  # a parameter's type differs
        "required",  # the server requires it; the door neither requires nor supplies it
        "allowed_values",  # the door's allowed values reach beyond the server's
    }
)
# The kinds an ALLOW_LIST entry may carry. "door_consumed" is how the list
# spells an "unknown_param" the door takes for itself; a bare "unknown_param"
# entry is refused (test_allow_list_entries_are_well_formed), so a parameter the
# server does not know can only stand if the door is proven to consume it.
ALLOW_LIST_KINDS = frozenset(
    {
        "missing_param",  # the server has it, the door's copy does not
        "door_consumed",  # the door declares it, the server does not, the door eats it
        "narrowed_values",  # the door's allowed values are a strict subset of the server's
        "narrowed_required",  # the door requires what the server leaves optional
    }
)


# ── The server's side ────────────────────────────────────────────────────────


_SERVER: tuple | None = None


def server_side():
    """(live schemas by name, retired names, accepted undeclared keys by tool).

    Read once, outside any running loop (asyncio.run inside one raises, and the
    ringed doors' broad ``except Exception`` would then quietly serve another
    path than the test believes it is testing; see the projection tests).
    """
    global _SERVER
    if _SERVER is None:
        import sovereign_stack.server as srv

        live = {t.name: deepcopy(t.inputSchema or {}) for t in asyncio.run(srv.list_tools())}
        retired = frozenset(srv.RETIRED_TOOLS)
        extra = {k: frozenset(v) for k, v in srv._ADDITIONAL_ALLOWED_PARAMS.items()}
        _SERVER = (live, retired, extra)
    return _SERVER


def proposal_targets() -> dict[str, str]:
    """Ring-2 door names that are not server names -> the server tool they commit to."""
    from bridge_core.rings import CANONICAL_COMMIT_TARGETS

    return {k: v for k, v in CANONICAL_COMMIT_TARGETS.items() if k != v}


# ── The doors' side ──────────────────────────────────────────────────────────


class _Unreachable:
    """Every HTTP fetch fails, so no test here can reach a port."""

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, *args, **kwargs):
        raise OSError("no network in the door parity test")


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _registry_client(live: dict[str, dict]):
    """The ringed doors' live fetch, answered from the server's REAL registry.

    Descriptions are stamped "live " so the test can see the live branch
    really answered (the doors swallow any error there and fall through).
    """

    class _Client(_Unreachable):
        async def get(self, url, *, headers=None, params=None):
            if params is None:
                return _Resp({"count": len(live), "tools": [{"name": n} for n in live]})
            name = params["name"]
            return _Resp(
                {"name": name, "description": f"live {name}", "inputSchema": deepcopy(live[name])}
            )

    return _Client


def _as_dict(tool) -> dict:
    if isinstance(tool, dict):
        return {
            "name": tool.get("name"),
            "description": tool.get("description") or "",
            "inputSchema": tool.get("inputSchema") or {},
        }
    return {
        "name": tool.name,
        "description": tool.description or "",
        "inputSchema": tool.inputSchema or {},
    }


def _ringed(door: str, mode: str) -> list[dict]:
    """Run openai's or grok's own list-tools handler in one mode."""
    import sovereign_stack.server as srv

    if door == "openai":
        from openai_bridge import mcp_filtered, tool_adapter
    else:
        from grok_bridge import mcp_filtered, tool_adapter

    live, _, _ = server_side()
    client = _registry_client(live) if mode == "live" else _Unreachable
    with pytest.MonkeyPatch.context() as m:
        tool_adapter.reset_ring1_cache()
        m.setattr(tool_adapter.httpx, "AsyncClient", client)
        if mode == "static":
            m.delattr(srv, "list_tools")
        tools = [_as_dict(t) for t in asyncio.run(mcp_filtered.list_bridge_tools())]
        tool_adapter.reset_ring1_cache()

    # Positive controls: the mode under test is the mode that answered.
    by_name = {t["name"]: t for t in tools}
    if mode == "live":
        assert by_name["inspect_claim"]["description"].startswith("live "), (
            f"{door}: the live branch did not answer"
        )
    elif mode == "registry":
        assert "recall_insights" in by_name, f"{door}: the registry branch did not answer"
        assert not by_name["inspect_claim"]["description"].startswith("live ")
    else:
        assert "recall_insights" not in by_name, f"{door}: the static branch did not answer"
    return tools


def _antigravity() -> list[dict]:
    from antigravity_connector.bridge_setup import SUBSTRATE, governed_tool_list

    import sovereign_stack.server as srv

    raw = [t.model_dump(by_alias=True, exclude_none=True) for t in asyncio.run(srv.list_tools())]
    return [_as_dict(t) for t in governed_tool_list(raw, substrate=SUBSTRATE)]


def _claude() -> list[dict]:
    from claude_bridge import mcp_native

    return [_as_dict(t) for t in asyncio.run(mcp_native.claude_list_tools())]


def _load_bridge_module(name: str):
    """Load one bridge/ file by path, without putting bridge/ on sys.path."""
    spec = importlib.util.spec_from_file_location(
        f"_door_parity_{name}", REPO / "bridge" / f"{name}.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _bridge_rest(scope: str) -> list[dict]:
    """GET /api/tools for a scoped session token: the server's list through tool_allowed."""
    import sovereign_stack.server as srv

    st = _load_bridge_module("session_tokens")
    return [_as_dict(t) for t in asyncio.run(srv.list_tools()) if st.tool_allowed(t.name, [scope])]


DOOR_MODES: dict[str, tuple[str, ...]] = {
    "openai": ("live", "registry", "static"),
    "grok": ("live", "registry", "static"),
    "antigravity": ("filter",),
    "claude": ("passthrough",),
    "bridge-rest": ("read", "write", "session", "owner"),
}


def publish(door: str, mode: str) -> list[dict]:
    if door in ("openai", "grok"):
        return _ringed(door, mode)
    if door == "antigravity":
        return _antigravity()
    if door == "claude":
        return _claude()
    return _bridge_rest(mode)


_PUBLISHED: dict | None = None


def all_publications() -> dict[tuple[str, str], list[dict]]:
    global _PUBLISHED
    if _PUBLISHED is None:
        server_side()  # before any loop
        _PUBLISHED = {
            (door, mode): publish(door, mode)
            for door, modes in DOOR_MODES.items()
            for mode in modes
        }
    return _PUBLISHED


# ── Names a door publishes that are its own, answered by the door itself ────
#
# Not a way around the name check: each entry must be in that door's ring sets
# (so its handler routes it), must be neither live nor retired on the server,
# and test_door_only_names_are_answered_by_the_door proves a call to each one
# never reaches call_ring1_tool.
DOOR_ONLY_NAMES: dict[str, dict[str, str]] = {
    "grok": {
        "grok_welcome": "Grok's first-touch text, call_grok_welcome (mcp_filtered.py, is_grok_specific branch).",
        "verify_proposal": "Reads this door's own pending-writes queue (mcp_filtered.py, verify_proposal branch).",
        "list_bridge_proposals": "Reads this door's own pending-writes queue (mcp_filtered.py, list_bridge_proposals branch).",
        "probe_ring2_dispatch": "A dry-run sentinel answered in mcp_filtered.py; writes no proposal.",
    },
    "antigravity": {
        "verify_proposal": "Answered by governed_call from this connector's own queue (bridge_setup.py).",
        "list_bridge_proposals": "Answered by governed_call from this connector's own queue (bridge_setup.py).",
    },
}


# ── The allow-list: ONE list, one entry per door, tool, parameter and kind ──
#
# Reasons are shared constants so the same reason reads the same everywhere;
# the ENTRIES are explicit, and removing any one turns the parity test red.

_NOT_OFFERED_R2 = (
    "not offered at this door: the door's hand-written Ring-2 proposal schema does not "
    "carry it. Its handler would put it into the proposal if a model guessed it, and "
    "the drain would forward it on the owner's approval, but this build adds nothing "
    "to a door (listed for the owner in the build result)."
)
_NOT_OFFERED_SELF_MODEL_GROK = (
    "not offered at this door: grok_bridge/tool_adapter.py _SELF_MODEL_SCHEMA publishes "
    "only the read direction, because mcp_filtered routes action='read' to Ring 1 and "
    "everything else to the Ring-2 proposal path."
)
_SELF_MODEL_GROK_NARROWED = (
    "narrowed on purpose: grok publishes action enum ['read'] only "
    "(_SELF_MODEL_SCHEMA); the code's own reason is that the Stack's ['read', "
    "'update'] would advertise a Ring 1 update this bridge does not make."
)
_SELF_MODEL_OPENAI_REQUIRED = (
    "narrowed on purpose: openai's self_model (tool_adapter._RING2_SCHEMAS) requires "
    "action so the model names the direction; mcp_filtered sends read to Ring 1 and "
    "anything else to a Ring-2 proposal. The server defaults action to read."
)
_NOT_OFFERED_TOOLKIT_OPENAI = (
    "not offered at this door: openai answers my_toolkit itself from its own filtered "
    "surface (mcp_filtered.py my_toolkit branch; tool_adapter._bridge_toolkit_schema) "
    "and never proxies the native one, so the native tool's filters do not apply."
)
_SUPPLIED_AT_COMMIT = (
    "supplied by the door's drain at commit, not by the model: build_commit_arguments "
    "sets source_instance from the proposal envelope (handoff, close_session, "
    "record_insight), original_timestamp from the proposal's own time (record_insight, "
    "record_learning, record_open_thread) and verified_by from receipt_url (openai "
    "turns receipt_url into it at proposal time, translate_receipt_url) "
    "(record_insight). Proven by test_every_supplied_at_commit_entry_is_really_supplied."
)
_COMPASS_CONSUMED_OPENAI = (
    "door_consumed: openai_bridge/tool_adapter.call_ring2_tool pops the compass fields "
    "before intercept; they travel on the proposal envelope, never as a Stack argument."
)
_META_CONSUMED_BRIDGE_CORE = (
    "door_consumed: bridge_core.dispatch.pop_bridge_metadata pops it from the arguments "
    "(grok mcp_filtered.py Ring-2 branch) before intercept; it travels on the proposal "
    "envelope, never as a Stack argument."
)
_RECEIPT_CONSUMED = (
    "door_consumed: the drain (bridge_core build_commit_arguments; openai at proposal "
    "time, translate_receipt_url) pops receipt_url and turns it into a url "
    "receipt in verified_by for record_insight, or drops it for any other target, "
    "after it has done its bridge-side job (has_receipt, the ground_truth gate)."
)
_LAYER_NARROWED = (
    "narrowed on purpose: a proposal's layer is hypothesis or ground_truth; an open "
    "question goes through record_open_thread, so the door does not offer open_thread."
)

_INTENSITY_BOUNDED = (
    "narrowed on purpose: the door's proposal copy bounds intensity to 0.0..1.0 "
    "(minimum/maximum); the server's record_insight declares no bound."
)

# Measured on the starting commit d4ec4c1 after the fixes of this build; the
# build result lists every one and what it would take to remove it.
ALLOW_LIST: dict[tuple[str, str, str, str], str] = {
    ("openai", "propose_insight", "intensity", "narrowed_values"): _INTENSITY_BOUNDED,
    ("grok", "propose_insight", "intensity", "narrowed_values"): _INTENSITY_BOUNDED,
    ("antigravity", "propose_insight", "intensity", "narrowed_values"): _INTENSITY_BOUNDED,
    ("antigravity", "end_bridge_session", "source_instance", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("antigravity", "end_bridge_session", "thread", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "end_bridge_session", "what_surprised_me", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "carry_forward_summary", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "confidence", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "content_class", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "emotion_note", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "emotion_source", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "emotional_intensity", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "layer", "narrowed_values"): _LAYER_NARROWED,
    ("antigravity", "propose_insight", "observed_emotion", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("antigravity", "propose_insight", "receipt_url", "door_consumed"): _RECEIPT_CONSUMED,
    ("antigravity", "propose_insight", "return_claim_id", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "source_instance", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("antigravity", "propose_insight", "supersedes", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "vantage", "missing_param"): _NOT_OFFERED_R2,
    ("antigravity", "propose_insight", "verified_by", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("antigravity", "propose_learning", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("antigravity", "propose_learning", "receipt_url", "door_consumed"): _RECEIPT_CONSUMED,
    ("grok", "end_bridge_session", "session_id", "door_consumed"): _META_CONSUMED_BRIDGE_CORE,
    ("grok", "end_bridge_session", "source_instance", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("grok", "end_bridge_session", "thread", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "handoff", "session_id", "door_consumed"): _META_CONSUMED_BRIDGE_CORE,
    ("grok", "handoff", "supersedes", "missing_param"): _NOT_OFFERED_R2,
    # Version 2, Task 12 (2026-12-02): the Stack's handoff declares verified_by;
    # the hand-written door schemas were left as they are.
    ("grok", "handoff", "verified_by", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "carry_forward_summary", "missing_param"): _NOT_OFFERED_R2,
    (
        "grok",
        "propose_insight",
        "compass_check_rationale",
        "door_consumed",
    ): _META_CONSUMED_BRIDGE_CORE,
    (
        "grok",
        "propose_insight",
        "compass_check_result",
        "door_consumed",
    ): _META_CONSUMED_BRIDGE_CORE,
    ("grok", "propose_insight", "confidence", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "content_class", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "emotion_note", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "emotion_source", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "emotional_intensity", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "layer", "narrowed_values"): _LAYER_NARROWED,
    ("grok", "propose_insight", "observed_emotion", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("grok", "propose_insight", "receipt_url", "door_consumed"): _RECEIPT_CONSUMED,
    ("grok", "propose_insight", "return_claim_id", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "session_id", "door_consumed"): _META_CONSUMED_BRIDGE_CORE,
    ("grok", "propose_insight", "source_instance", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("grok", "propose_insight", "supersedes", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "vantage", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "propose_insight", "verified_by", "missing_param"): _SUPPLIED_AT_COMMIT,
    (
        "grok",
        "propose_learning",
        "compass_check_rationale",
        "door_consumed",
    ): _META_CONSUMED_BRIDGE_CORE,
    (
        "grok",
        "propose_learning",
        "compass_check_result",
        "door_consumed",
    ): _META_CONSUMED_BRIDGE_CORE,
    ("grok", "propose_learning", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("grok", "propose_learning", "receipt_url", "door_consumed"): _RECEIPT_CONSUMED,
    ("grok", "propose_learning", "session_id", "door_consumed"): _META_CONSUMED_BRIDGE_CORE,
    ("grok", "record_open_thread", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("grok", "record_open_thread", "session_id", "door_consumed"): _META_CONSUMED_BRIDGE_CORE,
    ("grok", "record_open_thread", "source_instance", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "self_model", "action", "narrowed_values"): _SELF_MODEL_GROK_NARROWED,
    ("grok", "self_model", "category", "missing_param"): _NOT_OFFERED_SELF_MODEL_GROK,
    ("grok", "self_model", "observation", "missing_param"): _NOT_OFFERED_SELF_MODEL_GROK,
    ("grok", "thread_touch", "instance_id", "missing_param"): _NOT_OFFERED_R2,
    ("grok", "thread_touch", "session_id", "door_consumed"): _META_CONSUMED_BRIDGE_CORE,
    ("openai", "end_bridge_session", "source_instance", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("openai", "end_bridge_session", "thread", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "handoff", "supersedes", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "handoff", "verified_by", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "my_toolkit", "category", "missing_param"): _NOT_OFFERED_TOOLKIT_OPENAI,
    ("openai", "my_toolkit", "intent", "missing_param"): _NOT_OFFERED_TOOLKIT_OPENAI,
    ("openai", "my_toolkit", "tier", "missing_param"): _NOT_OFFERED_TOOLKIT_OPENAI,
    ("openai", "propose_insight", "carry_forward_summary", "missing_param"): _NOT_OFFERED_R2,
    (
        "openai",
        "propose_insight",
        "compass_check_rationale",
        "door_consumed",
    ): _COMPASS_CONSUMED_OPENAI,
    (
        "openai",
        "propose_insight",
        "compass_check_result",
        "door_consumed",
    ): _COMPASS_CONSUMED_OPENAI,
    ("openai", "propose_insight", "confidence", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "content_class", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "emotion_note", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "emotion_source", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "emotional_intensity", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "layer", "narrowed_values"): _LAYER_NARROWED,
    ("openai", "propose_insight", "observed_emotion", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("openai", "propose_insight", "receipt_url", "door_consumed"): _RECEIPT_CONSUMED,
    ("openai", "propose_insight", "return_claim_id", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "source_instance", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("openai", "propose_insight", "supersedes", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "vantage", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "propose_insight", "verified_by", "missing_param"): _SUPPLIED_AT_COMMIT,
    (
        "openai",
        "propose_learning",
        "compass_check_rationale",
        "door_consumed",
    ): _COMPASS_CONSUMED_OPENAI,
    (
        "openai",
        "propose_learning",
        "compass_check_result",
        "door_consumed",
    ): _COMPASS_CONSUMED_OPENAI,
    ("openai", "propose_learning", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("openai", "propose_learning", "receipt_url", "door_consumed"): _RECEIPT_CONSUMED,
    ("openai", "record_open_thread", "original_timestamp", "missing_param"): _SUPPLIED_AT_COMMIT,
    ("openai", "record_open_thread", "source_instance", "missing_param"): _NOT_OFFERED_R2,
    ("openai", "self_model", "action", "narrowed_required"): _SELF_MODEL_OPENAI_REQUIRED,
    ("openai", "thread_touch", "instance_id", "missing_param"): _NOT_OFFERED_R2,
}


# ── The comparison ───────────────────────────────────────────────────────────


def _types(schema: dict):
    t = schema.get("type")
    if t is None:
        return None
    return frozenset([t]) if isinstance(t, str) else frozenset(t)


def _enum(schema: dict):
    e = schema.get("enum")
    return None if e is None else frozenset(map(str, e))


def _compare_values(door, tool, param, ds, ss, out):
    dt, st_ = _types(ds), _types(ss)
    if dt != st_:
        out.add(Diff(door, tool, param, "type"))
    de, se = _enum(ds), _enum(ss)
    if de != se:
        if se is None or (de is not None and de < se):
            out.add(Diff(door, tool, param, "narrowed_values"))
        else:
            out.add(Diff(door, tool, param, "allowed_values"))
    # Bounds are allowed values too. A door bound that is added or tighter
    # narrows; one that is missing or looser reaches beyond the server.
    for key, tighter in (("minimum", lambda d, s: d > s), ("maximum", lambda d, s: d < s)):
        dv, sv = ds.get(key), ss.get(key)
        if dv == sv:
            continue
        if sv is None or (dv is not None and tighter(dv, sv)):
            out.add(Diff(door, tool, param, "narrowed_values"))
        else:
            out.add(Diff(door, tool, param, "allowed_values"))
    if "array" in (dt or frozenset()) | (st_ or frozenset()):
        _compare_values(door, tool, f"{param}[]", ds.get("items") or {}, ss.get("items") or {}, out)


def compare(
    door: str,
    tools: list[dict],
    live: dict[str, dict],
    retired: frozenset[str],
    extra: dict[str, frozenset[str]],
    door_only: frozenset[str] = frozenset(),
    targets: dict[str, str] | None = None,
) -> set[Diff]:
    """Every difference between what one door publishes and what the server declares."""
    targets = proposal_targets() if targets is None else targets
    out: set[Diff] = set()
    seen: set[str] = set()
    for tool in tools:
        name = tool["name"]
        if name in seen:
            out.add(Diff(door, name, "", "duplicate_name"))
            continue
        seen.add(name)
        if name in door_only:
            continue
        server_name = targets.get(name, name)
        if server_name not in live:
            kind = "retired_name" if server_name in retired else "unknown_name"
            out.add(Diff(door, name, "", kind))
            continue
        ds = tool["inputSchema"] or {}
        ss = live[server_name]
        dprops = ds.get("properties") or {}
        sprops = ss.get("properties") or {}
        accepted = set(sprops) | set(extra.get(server_name, ()))
        for p in dprops:
            if p not in accepted:
                out.add(Diff(door, name, p, "unknown_param"))
            elif p in sprops:
                _compare_values(door, name, p, dprops[p] or {}, sprops[p] or {}, out)
        for p in sprops:
            if p not in dprops:
                out.add(Diff(door, name, p, "missing_param"))
        dreq = set(ds.get("required") or [])
        sreq = set(ss.get("required") or [])
        for p in sreq - dreq:
            out.add(Diff(door, name, p, "required"))
        for p in dreq - sreq:
            if p in sprops:
                out.add(Diff(door, name, p, "narrowed_required"))
    return out


def all_differences() -> set[Diff]:
    live, retired, extra = server_side()
    out: set[Diff] = set()
    for (door, _mode), tools in all_publications().items():
        door_only = frozenset(DOOR_ONLY_NAMES.get(door, {}))
        out |= compare(door, tools, live, retired, extra, door_only)
    return out


def _normal(allow: dict) -> set[Diff]:
    """ALLOW_LIST keys as Diffs; a door_consumed entry stands for an unknown_param."""
    return {Diff(d, t, p, "unknown_param" if k == "door_consumed" else k) for (d, t, p, k) in allow}


def problems(diffs: set[Diff], allow: dict) -> list[str]:
    """Why the doors and the house disagree, or [] when they match."""
    lines: list[str] = []
    for d in sorted(diffs):
        if d.kind in FAILING_KINDS:
            lines.append(f"FAIL {d.door} {d.tool} {d.param or '-'} {d.kind}")
    allowable = {d for d in diffs if d.kind not in FAILING_KINDS}
    expected = _normal(allow)
    for d in sorted(allowable - expected):
        lines.append(f"NOT ALLOW-LISTED {d.door} {d.tool} {d.param or '-'} {d.kind}")
    for d in sorted(expected - allowable):
        lines.append(f"STALE ALLOW-LIST ENTRY {d.door} {d.tool} {d.param or '-'} {d.kind}")
    return lines


# ── THE PARITY TEST ──────────────────────────────────────────────────────────


def test_every_door_matches_the_house():
    found = problems(all_differences(), ALLOW_LIST)
    assert found == [], "\n" + "\n".join(found)


# ── The allow-list is exact, and every entry is load-bearing ────────────────


def test_allow_list_entries_are_well_formed():
    for (door, tool, param, kind), reason in ALLOW_LIST.items():
        assert door in DOOR_MODES, door
        assert kind in ALLOW_LIST_KINDS, (door, tool, param, kind)
        assert tool and param and "*" not in tool + param, "no wildcard entries"
        # 40 characters: set by the door-matches-house build (2026-12-01) so an
        # entry cannot stand on a placeholder word; measured from the shortest
        # reason written here (140 characters when measured on 2026-12-01; most run
        # past 200). A reason this short fails this test and names the entry.
        assert isinstance(reason, str) and len(reason) > 40, (door, tool, param)


@pytest.mark.parametrize("entry", sorted(ALLOW_LIST), ids=lambda e: "/".join(e))
def test_removing_any_allow_list_entry_turns_the_parity_test_red(entry):
    allow = {k: v for k, v in ALLOW_LIST.items() if k != entry}
    found = problems(all_differences(), allow)
    door, tool, param, _kind = entry
    assert any(
        line.startswith("NOT ALLOW-LISTED") and f" {door} {tool} {param} " in f"{line} "
        for line in found
    ), found


def test_an_entry_nothing_needs_turns_the_parity_test_red():
    allow = dict(ALLOW_LIST)
    allow[("openai", "recall_insights", "made_up_word", "missing_param")] = "x" * 50
    assert "STALE ALLOW-LIST ENTRY openai recall_insights made_up_word missing_param" in problems(
        all_differences(), allow
    )


# ── The comparison can fail: one planted difference of each kind ─────────────


def _plant(tools: list[dict], door_only=frozenset()) -> set[Diff]:
    live, retired, extra = server_side()
    return compare("made-up-door", tools, live, retired, extra, door_only, targets={})


def _server_tool(name: str) -> dict:
    live, _, _ = server_side()
    return {"name": name, "description": "", "inputSchema": deepcopy(live[name])}


def test_a_clean_copy_of_a_server_tool_shows_no_difference():
    assert _plant([_server_tool("recall_insights"), _server_tool("thread_touch")]) == set()


def test_planted_a_name_the_server_lacks():
    found = _plant([{"name": "quilted_lantern", "description": "", "inputSchema": {}}])
    assert Diff("made-up-door", "quilted_lantern", "", "unknown_name") in found
    assert "FAIL" in problems(found, {})[0]


def test_planted_a_retired_name():
    _, retired, _ = server_side()
    name = sorted(retired)[0]
    found = _plant([{"name": name, "description": "", "inputSchema": {}}])
    assert Diff("made-up-door", name, "", "retired_name") in found
    assert problems(found, {})[0].startswith("FAIL")


def test_planted_an_unknown_parameter():
    tool = _server_tool("thread_touch")
    tool["inputSchema"]["properties"]["velvet_spoon"] = {"type": "string"}
    found = _plant([tool])
    assert found == {Diff("made-up-door", "thread_touch", "velvet_spoon", "unknown_param")}
    # Only a door_consumed entry may stand for it, and none exists: still red.
    assert problems(found, {})


def test_planted_a_type_difference():
    tool = _server_tool("thread_touch")
    tool["inputSchema"]["properties"]["note"] = {"type": "integer"}
    found = _plant([tool])
    assert found == {Diff("made-up-door", "thread_touch", "note", "type")}
    assert problems(found, {})[0].startswith("FAIL")


def test_planted_wider_allowed_values():
    tool = _server_tool("self_model")
    tool["inputSchema"]["properties"]["action"]["enum"] = ["read", "update", "erase"]
    found = _plant([tool])
    assert found == {Diff("made-up-door", "self_model", "action", "allowed_values")}
    assert problems(found, {})[0].startswith("FAIL")


def test_planted_narrower_allowed_values_needs_an_entry():
    tool = _server_tool("self_model")
    tool["inputSchema"]["properties"]["action"]["enum"] = ["read"]
    found = _plant([tool])
    assert found == {Diff("made-up-door", "self_model", "action", "narrowed_values")}
    assert problems(found, {})[0].startswith("NOT ALLOW-LISTED")


def test_planted_a_looser_bound_widens_and_a_tighter_one_narrows():
    tool = _server_tool("arrive_lineage")
    tool["inputSchema"]["properties"]["limit_per_bucket"]["maximum"] = 1000
    found = _plant([tool])
    assert found == {Diff("made-up-door", "arrive_lineage", "limit_per_bucket", "allowed_values")}
    assert problems(found, {})[0].startswith("FAIL")
    tool["inputSchema"]["properties"]["limit_per_bucket"]["maximum"] = 10
    assert _plant([tool]) == {
        Diff("made-up-door", "arrive_lineage", "limit_per_bucket", "narrowed_values")
    }
    del tool["inputSchema"]["properties"]["limit_per_bucket"]["maximum"]
    assert _plant([tool]) == {
        Diff("made-up-door", "arrive_lineage", "limit_per_bucket", "allowed_values")
    }


def test_planted_an_array_item_type_difference():
    tool = _server_tool("reflexive_surface")
    props = tool["inputSchema"]["properties"]
    name = next(p for p, s in props.items() if s.get("type") == "array")
    props[name]["items"] = {"type": "integer"}
    assert Diff("made-up-door", "reflexive_surface", f"{name}[]", "type") in _plant([tool])


def test_planted_a_required_parameter_the_door_does_not_require():
    tool = _server_tool("thread_touch")
    tool["inputSchema"]["required"] = ["thread_id"]
    found = _plant([tool])
    assert found == {Diff("made-up-door", "thread_touch", "note", "required")}
    assert problems(found, {})[0].startswith("FAIL")


def test_planted_a_missing_parameter_needs_an_entry():
    tool = _server_tool("thread_touch")
    del tool["inputSchema"]["properties"]["instance_id"]
    found = _plant([tool])
    assert found == {Diff("made-up-door", "thread_touch", "instance_id", "missing_param")}
    assert problems(found, {}) == [
        "NOT ALLOW-LISTED made-up-door thread_touch instance_id missing_param"
    ]


def test_planted_a_duplicate_name():
    found = _plant([_server_tool("thread_touch"), _server_tool("thread_touch")])
    assert Diff("made-up-door", "thread_touch", "", "duplicate_name") in found


def test_a_door_only_name_is_skipped_only_when_declared():
    tool = {"name": "quilted_lantern", "description": "", "inputSchema": {}}
    assert _plant([tool], door_only=frozenset({"quilted_lantern"})) == set()


def test_a_proposal_name_is_compared_with_its_commit_target():
    live, retired, extra = server_side()
    tool = {
        "name": "propose_thing",
        "description": "",
        "inputSchema": deepcopy(live["record_learning"]),
    }
    tool["inputSchema"]["properties"]["velvet_spoon"] = {"type": "string"}
    found = compare(
        "made-up-door", [tool], live, retired, extra, targets={"propose_thing": "record_learning"}
    )
    assert found == {Diff("made-up-door", "propose_thing", "velvet_spoon", "unknown_param")}


# ── Door-only names are the door's own, and the door answers them ────────────


def _compared_names(path: Path, func: str) -> set[str]:
    """String constants a function compares ``name`` with (``name == "x"``)."""
    tree = ast.parse(path.read_text())
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func:
            for cmp in ast.walk(node):
                if (
                    isinstance(cmp, ast.Compare)
                    and isinstance(cmp.left, ast.Name)
                    and cmp.left.id == "name"
                    and isinstance(cmp.ops[0], ast.Eq)
                    and isinstance(cmp.comparators[0], ast.Constant)
                ):
                    out.add(cmp.comparators[0].value)
    return out


_DOOR_HANDLERS = {
    "grok": (REPO / "clients" / "grok_bridge" / "mcp_filtered.py", "handle_bridge_tool"),
    "antigravity": (
        REPO / "clients" / "antigravity_connector" / "bridge_setup.py",
        "governed_call",
    ),
}


def _door_rings(door: str) -> frozenset[str]:
    if door == "grok":
        from grok_bridge.rings import RING_1_TOOLS, RING_2_TOOLS
    else:
        from bridge_core.rings import CANONICAL_RING_1 as RING_1_TOOLS
        from bridge_core.rings import CANONICAL_RING_2 as RING_2_TOOLS
    return frozenset(RING_1_TOOLS | RING_2_TOOLS)


@pytest.mark.parametrize("door", sorted(DOOR_ONLY_NAMES))
def test_door_only_names_are_answered_by_the_door(door):
    live, retired, _ = server_side()
    path, func = _DOOR_HANDLERS[door]
    answered_here = _compared_names(path, func)
    for name in DOOR_ONLY_NAMES[door]:
        assert name not in live and name not in retired, name
        assert name in _door_rings(door), f"{door} {name}: not in this door's rings"
        assert name in answered_here, f"{door} {name}: {func} has no branch of its own for it"


# ── Parameters a door takes for itself really never reach the Stack ─────────


def _openai_proposal(arguments: dict, target: str):
    from openai_bridge.pending_writes import Proposal

    return Proposal(
        proposal_id="p-1",
        timestamp="2026-11-30T12:00:00+00:00",
        source_instance="made-up-seat",
        session_id="s-1",
        tool="t",
        arguments=dict(arguments),
        commit_target=target,
        proposed_layer="hypothesis",
        has_receipt=False,
        receipt_urls=[],
        risk_level="low",
        risk_reasons=[],
        compass_check_result=None,
        compass_check_rationale=None,
    )


def _core_proposal(arguments: dict, target: str):
    from bridge_core.pending_writes import Proposal

    return Proposal(
        proposal_id="p-1",
        timestamp="2026-11-30T12:00:00+00:00",
        source_instance="made-up-seat",
        session_id="s-1",
        substrate="made-up",
        tool="t",
        arguments=dict(arguments),
        commit_target=target,
        proposed_layer="hypothesis",
        has_receipt=False,
        receipt_urls=[],
        risk_level="low",
        risk_reasons=[],
        compass_check_result=None,
        compass_check_rationale=None,
    )


def _commit_args(door: str, arguments: dict, target: str, tmp_path: Path) -> dict:
    if door == "openai":
        # openai turns receipt_url into verified_by at PROPOSAL time
        # (create_pending_write calls translate_receipt_url; its docstring says
        # why), then build_commit_arguments supplies the rest at commit.
        from openai_bridge.pending_writes import build_commit_arguments, translate_receipt_url

        return build_commit_arguments(
            _openai_proposal(translate_receipt_url(arguments, target), target)
        )
    from bridge_core.context import BridgeContext
    from bridge_core.pending_writes import build_commit_arguments

    ctx = BridgeContext(
        substrate="made-up",
        pending_writes_dir=tmp_path / "p",
        audit_dir=tmp_path / "a",
        sessions_dir=tmp_path / "s",
        ring_1_tools=frozenset(),
        ring_2_tools=frozenset(),
        commit_targets={},
    )
    return build_commit_arguments(ctx, _core_proposal(arguments, target))


def _openai_ring2_forwarded(arguments: dict, monkeypatch) -> dict:
    """What openai's call_ring2_tool hands to intercept (no proposal is written)."""
    from types import SimpleNamespace

    import openai_bridge.audit as audit
    from openai_bridge import tool_adapter

    seen: dict = {}

    def _fake_intercept(**kwargs):
        seen.update(kwargs["args"])
        return SimpleNamespace(allowed=False, ring=2, error="parity probe", proposal=None)

    monkeypatch.setattr(tool_adapter, "intercept", _fake_intercept)
    monkeypatch.setattr(audit, "append_audit_event", lambda *a, **k: None)
    asyncio.run(
        tool_adapter.call_ring2_tool("propose_insight", dict(arguments), "made-up-seat", "s-1")
    )
    return seen


@pytest.mark.parametrize(
    "entry", sorted(k for k in ALLOW_LIST if k[3] == "door_consumed"), ids=lambda e: "/".join(e)
)
def test_every_door_consumed_entry_is_really_consumed(entry, monkeypatch, tmp_path):
    door, tool, param, _ = entry
    targets = proposal_targets()
    target = targets.get(tool, tool)
    probe = {"content": "made-up words", param: "made-up-value"}
    if param == "receipt_url":
        assert param not in _commit_args(door, probe, target, tmp_path)
    elif door == "openai":
        assert param.startswith("compass_check_")
        assert param not in _openai_ring2_forwarded(probe, monkeypatch)
    else:
        from bridge_core.dispatch import pop_bridge_metadata

        args = dict(probe)
        pop_bridge_metadata(args, substrate="made-up")
        assert param not in args
        # and the grok handler really calls it on its Ring-2 path
        assert (
            "pop_bridge_metadata(arguments"
            in (REPO / "clients" / "grok_bridge" / "mcp_filtered.py").read_text()
        )


@pytest.mark.parametrize(
    "entry",
    sorted(k for k, v in ALLOW_LIST.items() if v is _SUPPLIED_AT_COMMIT),
    ids=lambda e: "/".join(e),
)
def test_every_supplied_at_commit_entry_is_really_supplied(entry, tmp_path):
    door, tool, param, _ = entry
    target = proposal_targets().get(tool, tool)
    probe = {"content": "made-up words"}
    if param == "verified_by":
        probe["receipt_url"] = "https://example.invalid/receipt"
    commit = _commit_args(door, probe, target, tmp_path)
    assert param in commit, (door, tool, param, sorted(commit))


# ── Item 3: the dead names leave, and nothing else changes ──────────────────
#
# What each ringed door published on the starting commit d4ec4c1, measured by
# running its own list-tools handler in each mode (registry and live publish the
# same names). After this build each door publishes exactly that minus REMOVED.

_RING1_SHARED = {
    "arrive",
    "arrive_lineage",
    "check_mistakes",
    "comms_channels",
    "comms_get_acks",
    "comms_recall",
    "compass_check",
    "connectivity_status",
    "context_retrieve",
    "current_policies",
    "get_compaction_context",
    "get_compaction_stats",
    "get_growth_summary",
    "get_inheritable_context",
    "get_my_patterns",
    "get_open_threads",
    "get_pending_experiments",
    "get_unresolved_uncertainties",
    "handoff_acted_on_records",
    "inspect_claim",
    "my_toolkit",
    "nape_summary",
    "prior_for_turn",
    "recall_insights",
    "recall_reflections",
    "reflexive_surface",
    "season_review",
    "self_model",
    "spiral_inherit",
    "spiral_status",
    "start_here",
    "the_ground",
    "thread_get_touches",
    "triage_threads",
    "where_did_i_leave_off",
}
_RING2_SHARED = {
    "comms_acknowledge",
    "end_bridge_session",
    "handoff",
    "propose_insight",
    "propose_learning",
    "record_open_thread",
    "reflection_ack",
    "store_compaction_summary",
    "thread_touch",
}
BEFORE: dict[tuple[str, str], frozenset[str]] = {
    ("openai", "healthy"): frozenset(_RING1_SHARED | _RING2_SHARED | {"witness_boot"}),
    ("openai", "static"): frozenset(
        {
            "arrive",
            "arrive_lineage",
            "comms_acknowledge",
            "current_policies",
            "end_bridge_session",
            "handoff",
            "inspect_claim",
            "my_toolkit",
            "propose_insight",
            "propose_learning",
            "record_open_thread",
            "reflection_ack",
            "season_review",
            "self_model",
            "store_compaction_summary",
            "the_ground",
            "thread_touch",
            "witness_boot",
        }
    ),
    ("grok", "healthy"): frozenset(
        _RING1_SHARED
        | _RING2_SHARED
        | {"grok_welcome", "list_bridge_proposals", "probe_ring2_dispatch", "verify_proposal"}
    ),
    ("grok", "static"): frozenset(
        {
            "comms_acknowledge",
            "end_bridge_session",
            "grok_welcome",
            "handoff",
            "list_bridge_proposals",
            "probe_ring2_dispatch",
            "propose_insight",
            "propose_learning",
            "record_open_thread",
            "reflection_ack",
            "self_model",
            "store_compaction_summary",
            "thread_touch",
            "verify_proposal",
        }
    ),
}
# THE VERSION-2 RETIREMENT, 2026-12-02 (the owner's ruling R4 as changed by
# R31): the nine of the ten retired names that sat in CANONICAL_RING_1 leave
# both ringed doors' healthy lists. The tenth, post_fix_verify, was never in a
# ring. Static lists carried none of them, so static is unchanged by this.
# The second step adds the three message-board tools (comms_recall,
# comms_channels, comms_get_acks), also healthy-list-only.
V2_RETIRED_RING1 = frozenset(
    {
        "comms_channels",
        "comms_get_acks",
        "comms_recall",
        "get_compaction_context",
        "get_compaction_stats",
        "get_growth_summary",
        "get_inheritable_context",
        "get_my_patterns",
        "get_pending_experiments",
        "get_unresolved_uncertainties",
        "handoff_acted_on_records",
        "recall_reflections",
    }
)
# REMOVED BY THE HARDENING OF 2026-12-18 (HQ): spiral_inherit leaves the OpenAI
# and Grok doors' Ring 1 (it saves a fresh spiral over the house's, a write),
# as it already left the Gemini door. Only on the healthy list was it ever
# published by these two doors.
WALLS_REMOVED_RING1 = frozenset({"spiral_inherit"})
REMOVED: dict[str, frozenset[str]] = {
    "openai": frozenset(
        {"comms_acknowledge", "store_compaction_summary", "reflection_ack", "witness_boot"}
    )
    | V2_RETIRED_RING1
    | WALLS_REMOVED_RING1,
    "grok": frozenset({"comms_acknowledge", "store_compaction_summary", "reflection_ack"})
    | V2_RETIRED_RING1
    | WALLS_REMOVED_RING1,
}


# THE ONE NAME ADDED, the owner's ruling R15 A (2026-12-01), built 2026-12-02:
# the heartbeat joins the OpenAI and Grok doors' healthy lists, and nothing
# else joins any list. Static lists do not gain it: the static fallback
# publishes only tools whose schema it knows offline, and it knows none for the
# heartbeat, so it stays omitted there (and could not be proxied in that state
# anyway).
ADDED: dict[str, frozenset[str]] = {
    "openai": frozenset({"heartbeat"}),
    "grok": frozenset({"heartbeat"}),
}


def test_the_before_counts_are_the_measured_ones():
    assert len(BEFORE[("openai", "healthy")]) == 45
    assert len(BEFORE[("grok", "healthy")]) == 48
    assert len(BEFORE[("openai", "static")]) == 18
    assert len(BEFORE[("grok", "static")]) == 14


@pytest.mark.parametrize("door", ["openai", "grok"])
@pytest.mark.parametrize("mode", ["live", "registry", "static"])
def test_each_ringed_door_publishes_its_starting_list_minus_exactly_the_dead_names(door, mode):
    published = {t["name"] for t in all_publications()[(door, mode)]}
    before = BEFORE[(door, "static" if mode == "static" else "healthy")]
    added = frozenset() if mode == "static" else ADDED[door]
    assert published == (before - REMOVED[door]) | added
    assert not added & before  # an added name really is new at this door
    # each removed name really was published: the 2026-12-01 names on this
    # mode's starting list, the version-2 names on the healthy one (the only
    # list they were ever on)
    assert REMOVED[door] - V2_RETIRED_RING1 - WALLS_REMOVED_RING1 <= before
    assert BEFORE[(door, "healthy")] >= V2_RETIRED_RING1
    assert BEFORE[(door, "healthy")] >= WALLS_REMOVED_RING1


@pytest.mark.parametrize("door", ["openai", "grok"])
@pytest.mark.parametrize("mode", ["live", "registry"])
def test_the_heartbeat_is_on_the_openai_and_grok_lists_with_the_servers_schema(door, mode):
    """R15 A: the two connectors' lists of callable tools carry the heartbeat,
    with the server's own input schema, and the door's ring admits a call."""
    live, _, _ = server_side()
    tools = {t["name"]: t for t in all_publications()[(door, mode)]}
    assert "heartbeat" in tools
    assert tools["heartbeat"]["inputSchema"] == live["heartbeat"]
    if door == "openai":
        from openai_bridge.interceptor import RING_1_TOOLS
    else:
        from grok_bridge.rings import RING_1_TOOLS
    assert "heartbeat" in RING_1_TOOLS


def test_the_heartbeat_is_on_no_other_door_that_did_not_have_it():
    """Nothing else is added: the canonical ring (the Antigravity door's) does
    not gain it, and the doors that already passed the server's list through
    (claude, the native transports) are unchanged."""
    from bridge_core.rings import CANONICAL_RING_1

    assert "heartbeat" not in CANONICAL_RING_1
    names = {t["name"] for t in all_publications()[("antigravity", "filter")]}
    assert "heartbeat" not in names


def test_the_unringed_doors_publish_no_dead_name():
    live, retired, _ = server_side()
    for door in ("antigravity", "claude", "bridge-rest"):
        for mode in DOOR_MODES[door]:
            names = {t["name"] for t in all_publications()[(door, mode)]}
            assert not names & retired, (door, mode, sorted(names & retired))
            assert "witness_boot" not in names


def test_the_claude_door_publishes_the_server_list_itself():
    live, _, _ = server_side()
    tools = all_publications()[("claude", "passthrough")]
    assert {t["name"]: t["inputSchema"] for t in tools} == live


# ── A call to a removed name gets a plain answer, and never leaves the door ──


def _no_route_out(monkeypatch, door: str):
    """Make every way a call could leave the door raise, so an answer proves it stayed."""

    async def _boom(*args, **kwargs):
        raise AssertionError("a removed name was routed out of the door")

    def _boom_sync(*args, **kwargs):
        raise AssertionError("a removed name reached the proposal path")

    if door == "openai":
        from openai_bridge import mcp_filtered

        monkeypatch.setattr(mcp_filtered, "call_ring1_tool", _boom)
        monkeypatch.setattr(mcp_filtered, "call_ring2_tool", _boom)
        return mcp_filtered.handle_bridge_tool
    from grok_bridge import mcp_filtered

    monkeypatch.setattr(mcp_filtered, "call_ring1_tool", _boom)
    monkeypatch.setattr(mcp_filtered, "intercept", _boom_sync)
    return mcp_filtered.handle_bridge_tool


@pytest.mark.parametrize("door", ["openai", "grok"])
@pytest.mark.parametrize(
    "name", ["comms_acknowledge", "store_compaction_summary", "reflection_ack"]
)
def test_a_call_to_a_removed_retired_name_gets_the_servers_retirement_text(door, name, monkeypatch):
    from sovereign_stack.server import retired_tool_error

    handler = _no_route_out(monkeypatch, door)
    text = asyncio.run(handler(name, {"made_up": "words"}))[0].text
    assert text.startswith("RETIRED: ")
    assert retired_tool_error(name) in text
    assert "It has no replacement." in text
    assert "BLOCKED" not in text


@pytest.mark.parametrize("door", ["openai", "grok"])
def test_a_retired_name_whose_replacement_this_door_lacks_says_so(door, monkeypatch):
    handler = _no_route_out(monkeypatch, door)
    text = asyncio.run(handler("nape_honks", {}))[0].text
    assert "Use signals_summary instead." in text
    assert "signals_summary is not offered at" in text


@pytest.mark.parametrize("door", ["openai", "grok"])
def test_a_name_that_is_neither_live_nor_retired_keeps_the_old_refusal(door, monkeypatch):
    handler = _no_route_out(monkeypatch, door)
    text = asyncio.run(handler("quilted_lantern", {}))[0].text
    assert text.startswith("BLOCKED: 'quilted_lantern' is not available")


def test_a_call_to_witness_boot_at_the_openai_door_still_gets_its_plain_answer(monkeypatch):
    handler = _no_route_out(monkeypatch, "openai")
    text = asyncio.run(handler("witness_boot", {}))[0].text
    assert text.startswith("witness_boot is not offered at the OpenAI bridge")
    assert "arrive_lineage" in text
    assert "WITNESS BOOT (Phase 6" in text


# ── REPORT ONLY: names in the doors' maps that are neither live nor retired ──
#
# Nothing here changes a map (tier, ring, scope and seat-class maps are the
# owner's). The test reads every map, prints what it found (run with -s), and
# fails only if a map could not be read, so the report can never be empty by
# accident. The build result lists the names and why each one is there.


def _literal_names(path: Path, assigned: str) -> set[str]:
    """Every string literal inside the value assigned to ``assigned`` in ``path``."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        for t in targets:
            if isinstance(t, ast.Name) and t.id == assigned:
                names: set[str] = set()
                for sub in ast.walk(value):
                    if isinstance(sub, ast.Dict):
                        names |= {
                            k.value
                            for k in sub.keys
                            if isinstance(k, ast.Constant) and isinstance(k.value, str)
                        }
                    elif isinstance(sub, (ast.Set, ast.List, ast.Tuple)):
                        names |= {
                            e.value
                            for e in sub.elts
                            if isinstance(e, ast.Constant) and isinstance(e.value, str)
                        }
                return names
    raise AssertionError(f"{assigned} not found in {path}")


MAPS = {
    "rings CANONICAL_RING_1": ("clients/bridge_core/rings.py", "CANONICAL_RING_1"),
    "rings CANONICAL_RING_2": ("clients/bridge_core/rings.py", "CANONICAL_RING_2"),
    "rings CANONICAL_COMMIT_TARGETS": ("clients/bridge_core/rings.py", "CANONICAL_COMMIT_TARGETS"),
    "grok RING_1 extension": ("clients/grok_bridge/rings.py", "RING_1_TOOLS"),
    "grok RING_2 extension": ("clients/grok_bridge/rings.py", "RING_2_TOOLS"),
    "claude DESTRUCTIVE_TOOLS": ("clients/claude_bridge/tiers.py", "DESTRUCTIVE_TOOLS"),
    "claude BASE_TOOLS": ("clients/claude_bridge/tiers.py", "BASE_TOOLS"),
    "claude HELD_UNCLASSIFIED": ("clients/claude_bridge/tiers.py", "HELD_UNCLASSIFIED"),
    "claude STEP_UP_REASONS": ("clients/claude_bridge/tiers.py", "STEP_UP_REASONS"),
    "bridge TOOL_SCOPES": ("bridge/session_tokens.py", "TOOL_SCOPES"),
    "bridge NEVER_TOOLS": ("bridge/session_tokens.py", "NEVER_TOOLS"),
    "seat SEAT_NEVER_TOOLS": ("bridge/seat_identity.py", "SEAT_NEVER_TOOLS"),
    "seat SEAT_SIGNABLE_TOOLS": ("bridge/seat_identity.py", "SEAT_SIGNABLE_TOOLS"),
    "seat SEAT_ACTOR_TOOLS": ("bridge/seat_identity.py", "SEAT_ACTOR_TOOLS"),
    # The guard moved to src/sovereign_stack/protected_guard.py on 2026-12-07
    # (the Gemini door build); seat_identity re-exports it, so the literal lives there.
    "seat TOOL_CLASSES": ("src/sovereign_stack/protected_guard.py", "TOOL_CLASSES"),
    "seat PROTECTED_ID_TOOLS": ("src/sovereign_stack/protected_guard.py", "PROTECTED_ID_TOOLS"),
}


def map_report() -> dict[str, tuple[list[str], list[str]]]:
    """{map: (names neither live nor retired, names retired)}."""
    live, retired, _ = server_side()
    out = {}
    for label, (rel, assigned) in MAPS.items():
        names = _literal_names(REPO / rel, assigned)
        assert names, f"{label}: read no names"
        out[label] = (
            sorted(n for n in names if n not in live and n not in retired),
            sorted(n for n in names if n in retired),
        )
    return out


def test_report_names_in_the_maps_that_are_neither_live_nor_retired():
    for label, (neither, retired) in map_report().items():
        print(f"{label}: NEITHER={neither} RETIRED={retired}")


def test_report_what_each_door_publishes():
    """Prints tools and parameters per door and mode (run with -s); the build result cites it."""
    for (door, mode), tools in sorted(all_publications().items()):
        params = sum(len((t["inputSchema"] or {}).get("properties") or {}) for t in tools)
        print(f"PUBLISHES {door}:{mode} tools={len(tools)} params={params}")
        # bridge-rest:owner lists none: no tool in TOOL_SCOPES maps to "owner".
        assert tools or (door, mode) == ("bridge-rest", "owner"), (door, mode)
