"""The Claude connector gives a retired name the server's own retirement text.

Added 2026-12-02 (version-2 build-out; rulings R4 A and R31 B). A seat on
claude.ai keeps the tool list it was given when its connector was connected,
so it can still call a name the server retired since. The OpenAI and Grok
doors answer such a call with the server's retirement text
(bridge_core.retired); before this change the Claude connector answered
method_not_found ("Unknown tool"), which reads as a typo or a broken Stack.

Every test runs claude_call_tool, the connector's own call path, under a
made-up grant, with the native dispatcher stubbed to a recorder and every
module-level storage path of the connector pointed into tmp_path.
"""

import asyncio
import json
import sys
from pathlib import Path

import pytest
from mcp.types import TextContent

_CLIENTS = Path(__file__).parent.parent / "clients"
if _CLIENTS.exists() and str(_CLIENTS) not in sys.path:
    sys.path.insert(0, str(_CLIENTS))

from claude_bridge import elevation, mcp_native, oauth  # noqa: E402
from claude_bridge.elevation import ElevationStatus  # noqa: E402

GRANT = {
    "family_id": "fam_made_up_0001",
    "client_id": "client_made_up",
    "scope": "native",
    "owner_tapped": True,
    "owner_tapped_seats": [],
}

# The thirteen names the server retired in version 2 (2026-12-02). Written out
# so the test fails if the server's table and this list ever part.
V2_RETIRED = frozenset(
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
        "post_fix_verify",
        "recall_reflections",
    }
)


@pytest.fixture
def door(monkeypatch, tmp_path):
    """Hermetic connector: storage in tmp_path, native dispatch recorded,
    every way to ask for a tap or write an audit line recorded."""
    dirs = {
        "elev": tmp_path / "elevations",
        "audit": tmp_path / "audit",
        "tokens": tmp_path / "oauth" / "tokens",
        "refresh": tmp_path / "oauth" / "refresh",
        "codes": tmp_path / "oauth" / "codes",
    }
    for d in dirs.values():
        d.mkdir(parents=True)
    monkeypatch.setattr(elevation, "_ELEV_DIR", dirs["elev"])
    monkeypatch.setattr(elevation, "_AUDIT_DIR", dirs["audit"])
    monkeypatch.setattr(elevation, "_AUDIT_LOG", dirs["audit"] / "destructive_calls.jsonl")
    monkeypatch.setattr(oauth, "_TOKENS_DIR", dirs["tokens"])
    monkeypatch.setattr(oauth, "_REFRESH_DIR", dirs["refresh"])
    monkeypatch.setattr(oauth, "_CODES_DIR", dirs["codes"])
    monkeypatch.setattr(oauth, "_CLIENTS_FILE", tmp_path / "oauth_clients.json")

    from sovereign_stack.server import list_tools as real_list_tools

    rec = {"native": [], "ensure": [], "push": [], "audit": [], "executed": []}

    async def fake_handle_tool(name, arguments):
        rec["native"].append((name, arguments))
        return [TextContent(type="text", text="native-ok")]

    async def fake_ensure(tool, family_id, client_id, req_hash, summary=""):
        rec["ensure"].append(tool)
        return ElevationStatus("pending", "waiting", code="made-up-code")

    async def fake_push(*args, **kwargs):
        rec["push"].append((args, kwargs))
        raise AssertionError("a tap was asked for")

    monkeypatch.setattr(mcp_native, "_native", lambda: (real_list_tools, fake_handle_tool))
    monkeypatch.setattr(mcp_native, "_registry_names", None)
    monkeypatch.setattr(elevation, "ensure_elevation", fake_ensure)
    monkeypatch.setattr(elevation, "_door_request", fake_push)
    monkeypatch.setattr(elevation, "audit", lambda event, **f: rec["audit"].append(event))
    monkeypatch.setattr(
        elevation, "record_destructive_execution", lambda **kw: rec["executed"].append(kw)
    )
    rec["tmp"] = tmp_path
    return rec


def _call(name, arguments):
    async def run():
        token = mcp_native._current_grant.set(GRANT)
        try:
            return await mcp_native.claude_call_tool(name, arguments)
        finally:
            mcp_native._current_grant.reset(token)

    return asyncio.run(run())


def _files_under(path: Path) -> list[Path]:
    return sorted(p for p in path.rglob("*") if p.is_file())


def test_the_thirteen_are_the_servers_version_2_retirements():
    from sovereign_stack.server import RETIRED_TOOLS, V2_RETIREMENT_DATE

    v2 = {n for n, e in RETIRED_TOOLS.items() if e.date == V2_RETIREMENT_DATE}
    assert v2 == V2_RETIRED
    assert len(V2_RETIRED) == 13


@pytest.mark.parametrize("name", sorted(V2_RETIRED))
def test_a_retired_name_gets_the_servers_retirement_text_and_asks_no_tap(door, name):
    from sovereign_stack.server import retired_tool_error

    result = _call(name, {"source_instance": "made-up-seat", "made_up": "words"})
    assert len(result) == 1
    text = result[0].text
    assert (
        text
        == f"RETIRED: {retired_tool_error(name)}\n'{name}' is not offered at the Claude connector."
    )
    assert "method_not_found" not in text
    # No tap asked, nothing classified for the Door, nothing dispatched.
    assert door["push"] == []
    assert door["ensure"] == []
    assert door["native"] == []
    # Nothing written: no audit line, no execution record, no file anywhere
    # under the connector's storage.
    assert door["audit"] == []
    assert door["executed"] == []
    assert _files_under(door["tmp"]) == []


def test_an_older_retired_name_gets_the_same_answer_with_its_replacement(door):
    """The source is the server's whole table, not only version 2: a name
    retired 2026-09-06 with a replacement names it, and the replacement is
    published here, so no 'not offered either' line is added."""
    text = _call("nape_honks", {})[0].text
    assert text.startswith("RETIRED: nape_honks was retired on ")
    assert "Use signals_summary instead." in text
    assert "not offered at the Claude connector either" not in text
    assert door["native"] == [] and door["ensure"] == [] and door["push"] == []


def test_a_made_up_name_gets_todays_exact_bytes(door):
    result = _call("quilted_lantern", {})
    assert len(result) == 1
    assert result[0].text == (
        '{\n  "error": "method_not_found",\n  "detail": "Unknown tool: quilted_lantern"\n}'
    )
    assert door["native"] == [] and door["ensure"] == [] and door["push"] == []


def test_a_published_read_tool_behaves_as_before(door):
    result = _call("recall_insights", {"query": "made up"})
    assert door["native"] == [("recall_insights", {"query": "made up"})]
    assert result[0].text == "native-ok"
    assert door["ensure"] == []


def test_a_published_write_tool_behaves_as_before(door):
    result = _call("record_insight", {"content": "made up", "domain": "made-up"})
    assert door["native"] == [("record_insight", {"content": "made up", "domain": "made-up"})]
    assert result[0].text == "native-ok"
    assert door["ensure"] == []


def test_a_published_step_up_tool_still_asks_for_its_tap(door):
    payload = json.loads(_call("set_policy", {})[0].text)
    assert payload["error"] == "step_up_required"
    assert door["ensure"] == ["set_policy"]
    assert door["native"] == []


def test_no_retirement_source_falls_back_to_method_not_found(door, monkeypatch):
    """If bridge_core.retired cannot be imported, the connector answers as it
    did before this change, never with an error of its own."""
    monkeypatch.setitem(sys.modules, "bridge_core.retired", None)
    payload = json.loads(_call("recall_reflections", {})[0].text)
    assert payload == {"error": "method_not_found", "detail": "Unknown tool: recall_reflections"}
    assert door["native"] == [] and door["ensure"] == [] and door["push"] == []


def test_a_failing_retirement_source_falls_back_to_method_not_found(door, monkeypatch):
    import bridge_core.retired as retired_mod

    def _broken(*args, **kwargs):
        raise RuntimeError("made-up failure")

    monkeypatch.setattr(retired_mod, "retired_name_answer", _broken)
    payload = json.loads(_call("recall_reflections", {})[0].text)
    assert payload == {"error": "method_not_found", "detail": "Unknown tool: recall_reflections"}
