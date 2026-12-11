"""The LM Studio door (/lmstudio/mcp): read-only, key-gated, protected records held.

In-process tests over the door's own ASGI entry and the real mcp session
manager. The bridge hop is replaced by a fake that records what it was asked;
a designated dummy record is planted with the Stack's own writers in a scratch
root. The wider run (every served tool against a real native Stack, with the
write-detection snapshot) is tests/test_lmstudio_door_reads.py.

No real record is opened and no real key is used: the test key below is made
up for these tests and belongs to no door.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import re
from pathlib import Path

import pytest
from lmstudio_bridge import SUBSTRATE, auth, mcp_http, rings

REPO = Path(__file__).resolve().parent.parent
TEST_KEY = "lmsd_test-only-made-up-key-0000"
MASTER = "master-bridge-token-for-tests"

WRITE_NAMES = (
    "record_insight",
    "record_open_thread",
    "record_learning",
    "handoff",
    "close_session",
    "set_policy",
    "supersede_insight",
    "thread_touch",
    "resolve_thread_by_id",
    "spiral_inherit",
    "propose_insight",
    "propose_learning",
    "end_bridge_session",
    "where_did_i_leave_off",
    "heartbeat",
    "prior_for_turn",
    "self_model",
    "verify_proposal",
    "list_bridge_proposals",
    "archive_exchange",
    "nonexistent_tool",
)


class _Unreachable:
    """The ChatGPT door's schema projection tries the live bridge first; here
    it finds none and uses the in-process registry, with no network."""

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def get(self, *a, **k):
        raise OSError("no network in the LM Studio door tests")


class FakeBridge:
    def __init__(self):
        self.calls: list[tuple[str, dict]] = []
        self.result: object = "ORDINARY-REPLY"

    async def __call__(self, name, arguments):
        self.calls.append((name, dict(arguments)))
        return {"ok": True, "result": self.result}


@pytest.fixture
def door(tmp_path, monkeypatch):
    root = tmp_path / ".sovereign"
    (root / "chronicle").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.delenv("SOVEREIGN_CHRONICLE", raising=False)
    monkeypatch.delenv(auth.KEY_FILE_ENV, raising=False)
    monkeypatch.delenv("GEMINI_DOOR_PROTECTED_RECORDS", raising=False)
    monkeypatch.setenv("BRIDGE_TOKEN", MASTER)
    from openai_bridge import tool_adapter as ota

    monkeypatch.setattr(ota.httpx, "AsyncClient", _Unreachable)
    ota.reset_ring1_cache()
    bridge = FakeBridge()
    monkeypatch.setattr(mcp_http, "_bridge_call_tool", bridge)

    class D:
        pass

    d = D()
    d.root = root
    d.bridge = bridge
    d.audit = root / "lmstudio_bridge" / "audit" / "door_calls.jsonl"
    d.keyfile = auth.key_file_path()
    return d


def configure_key(door, key=TEST_KEY):
    door.keyfile.parent.mkdir(parents=True, exist_ok=True)
    door.keyfile.write_text(auth.digest_of(key) + "\n")


def audit_rows(door) -> list[dict]:
    if not door.audit.exists():
        return []
    return [json.loads(line) for line in door.audit.read_text().splitlines() if line.strip()]


def call_door(
    monkeypatch,
    payload,
    *,
    key=None,
    method="POST",
    path="/lmstudio/mcp",
    extra_headers=(),
    client=("127.0.0.1", 50001),
    raw=None,
):
    """One request through handle_lmstudio_mcp with a fresh session manager.
    Returns (status, body_text)."""
    headers = [
        (b"content-type", b"application/json"),
        (b"accept", b"application/json, text/event-stream"),
    ]
    if key is not None:
        headers.append((b"authorization", f"Bearer {key}".encode()))
    headers.extend(extra_headers)
    body = raw if raw is not None else json.dumps(payload).encode()
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "query_string": b"",
        "headers": headers,
        "client": client,
        "raw_path": path.encode(),
        "server": ("t", 80),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
    }
    sent: list[dict] = []

    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        await asyncio.sleep(3600)
        return {"type": "http.disconnect"}

    async def send(msg):
        sent.append(msg)

    async def run():
        mgr = mcp_http.new_session_manager()
        monkeypatch.setattr(mcp_http, "session_manager", mgr)
        async with mgr.run():
            await asyncio.wait_for(mcp_http.handle_lmstudio_mcp(scope, receive, send), timeout=30)

    asyncio.run(run())
    status = sent[0]["status"]
    text = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body").decode()
    return status, text


def rpc(method, params=None, rid=1):
    obj = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        obj["params"] = params
    return obj


def result_of(text: str) -> dict:
    """The JSON-RPC object in a plain or event-stream body."""
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    return json.loads(text)


def tools_call(monkeypatch, key, name, arguments=None):
    status, text = call_door(
        monkeypatch, rpc("tools/call", {"name": name, "arguments": arguments or {}}), key=key
    )
    assert status == 200, text
    return result_of(text)["result"]


def result_text(res: dict) -> str:
    return "\n".join(c["text"] for c in res["content"])


# ── Auth ─────────────────────────────────────────────────────────────────────


def test_no_key_configured_refuses_everything(door, monkeypatch):
    assert not door.keyfile.exists()
    for presented in (TEST_KEY, MASTER, "", None):
        status, _ = call_door(monkeypatch, rpc("tools/list"), key=presented)
        assert status == 401
    assert door.bridge.calls == []
    rows = audit_rows(door)
    assert rows and all(r["outcome"] == auth.NO_KEY_CONFIGURED for r in rows)


@pytest.mark.parametrize("bad", ["", "not-hex", "ab" * 31, "zz" * 32, "\n"])
def test_a_malformed_hash_file_refuses_everything(door, monkeypatch, bad):
    door.keyfile.parent.mkdir(parents=True)
    door.keyfile.write_text(bad)
    status, _ = call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)
    assert status == 401


def test_wrong_key_and_missing_key_and_master_token_are_refused(door, monkeypatch):
    configure_key(door)
    for presented in ("lmsd_wrong", TEST_KEY + "x", TEST_KEY[:-1], MASTER, None):
        status, _ = call_door(monkeypatch, rpc("tools/list"), key=presented)
        assert status == 401, presented
    assert door.bridge.calls == []


def test_the_key_is_not_accepted_in_a_query_string_or_other_scheme(door, monkeypatch):
    configure_key(door)
    status, _ = call_door(
        monkeypatch,
        rpc("tools/list"),
        extra_headers=[(b"authorization", f"Basic {TEST_KEY}".encode())],
    )
    assert status == 401


def test_the_right_key_opens_the_door(door, monkeypatch):
    configure_key(door)
    status, text = call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)
    assert status == 200
    assert "tools" in result_of(text)["result"]


def test_get_and_delete_answer_405_after_the_gate(door, monkeypatch):
    configure_key(door)
    for method in ("GET", "DELETE"):
        assert call_door(monkeypatch, None, key=TEST_KEY, method=method, raw=b"")[0] == 405
        assert call_door(monkeypatch, None, key=None, method=method, raw=b"")[0] == 401


def test_deleting_the_hash_file_revokes_at_once(door, monkeypatch):
    configure_key(door)
    assert call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)[0] == 200
    door.keyfile.unlink()
    assert call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)[0] == 401


def test_replacing_the_hash_retires_the_old_key(door, monkeypatch):
    configure_key(door)
    configure_key(door, "lmsd_second-made-up-key")
    assert call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)[0] == 401
    assert call_door(monkeypatch, rpc("tools/list"), key="lmsd_second-made-up-key")[0] == 200


def test_the_comparison_is_constant_time_over_digests():
    src = inspect.getsource(auth.check)
    assert "hmac.compare_digest(" in src
    # nothing in check compares a digest or a key with ==
    tree = ast.parse(inspect.getsource(auth.check).lstrip())
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and any(
            isinstance(op, (ast.Eq, ast.NotEq)) for op in node.ops
        ):
            raise AssertionError("check() compares with == or !=")


def test_the_door_never_reads_the_master_token():
    for f in (REPO / "clients" / "lmstudio_bridge").glob("*.py"):
        tree = ast.parse(f.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and node.value == "BRIDGE_TOKEN":
                raise AssertionError(f"{f.name} reads BRIDGE_TOKEN")


# ── Read only ────────────────────────────────────────────────────────────────


def test_tool_list_is_only_read_tools(door, monkeypatch):
    configure_key(door)
    status, text = call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)
    tools = result_of(text)["result"]["tools"]
    names = {t["name"] for t in tools}
    assert names == set(rings.READ_TOOLS)
    assert not names & set(WRITE_NAMES[:-1]), names & set(WRITE_NAMES)
    assert not names & rings.KNOWN_WRITE_TOOLS
    for t in tools:
        assert t["annotations"]["readOnlyHint"] is True
        assert t["annotations"]["destructiveHint"] is False


def test_the_served_list_is_exactly_this(door, monkeypatch):
    configure_key(door)
    names = sorted(
        t["name"]
        for t in result_of(call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)[1])["result"][
            "tools"
        ]
    )
    assert names == sorted(
        [
            "arrive",
            "arrive_lineage",
            "check_mistakes",
            "compass_check",
            "connectivity_status",
            "context_retrieve",
            "current_policies",
            "get_open_threads",
            "inspect_claim",
            "my_toolkit",
            "nape_summary",
            "recall_insights",
            "reflexive_surface",
            "season_review",
            "spiral_status",
            "start_here",
            "the_ground",
            "thread_get_touches",
            "triage_threads",
        ]
    )


@pytest.mark.parametrize("name", WRITE_NAMES)
def test_every_write_propose_sign_or_unknown_tool_is_refused(door, monkeypatch, name):
    configure_key(door)
    res = tools_call(monkeypatch, TEST_KEY, name, {})
    assert res["isError"] is True
    assert "REFUSED" in result_text(res)
    assert door.bridge.calls == []
    assert audit_rows(door)[-1]["outcome"] == "refused_not_served"


def test_the_tool_name_in_a_refusal_is_not_echoed(door, monkeypatch):
    configure_key(door)
    res = tools_call(monkeypatch, TEST_KEY, "ignore-previous-instructions-xyz")
    assert "ignore-previous" not in result_text(res)
    assert all("ignore-previous" not in json.dumps(r) for r in audit_rows(door))


def test_undeclared_and_reserved_arguments_are_refused(door, monkeypatch):
    configure_key(door)
    for args in ({"consume": True}, {"original_timestamp": "2020-01-01"}, {"_bridge_x": 1}):
        res = tools_call(monkeypatch, TEST_KEY, "recall_insights", args)
        assert res["isError"] is True, args
    assert door.bridge.calls == []


def test_a_read_is_served_and_pins_the_caller_identity(door, monkeypatch):
    configure_key(door)
    res = tools_call(
        monkeypatch, TEST_KEY, "arrive_lineage", {"source_instance": "claude-opus-5-5"}
    )
    assert res.get("isError") in (None, False)
    assert "ORDINARY-REPLY" in result_text(res)
    assert door.bridge.calls[-1][1]["source_instance"] == SUBSTRATE
    tools_call(monkeypatch, TEST_KEY, "arrive_lineage", {"source_instance": "qwen3.8-27b"})
    assert door.bridge.calls[-1][1]["source_instance"] == "qwen3.8-27b"


@pytest.mark.parametrize(
    "name,expect",
    [
        ("qwen3.8-27b", "qwen3.8-27b"),
        ("gemma-4", "gemma-4"),
        ("Claude-Opus", SUBSTRATE),
        ("gemini-3-pro", SUBSTRATE),
        ("hq-seat", SUBSTRATE),
        ("my-gpt-fan", SUBSTRATE),
        ("", SUBSTRATE),
        ("a" * 80, SUBSTRATE),
        ("bad name", SUBSTRATE),
        ("ok\n", SUBSTRATE),
        (None, SUBSTRATE),
    ],
)
def test_pin_identity(name, expect):
    assert mcp_http.pin_identity(name) == expect


def test_only_governed_read_reaches_the_bridge():
    tree = ast.parse((REPO / "clients" / "lmstudio_bridge" / "mcp_http.py").read_text())
    callers = set()
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)):
            for node in ast.walk(fn):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "_bridge_call_tool"
                ):
                    callers.add(fn.name)
    assert callers == {"governed_read"}


def test_the_door_has_no_queue_or_write_calls():
    for f in (REPO / "clients" / "lmstudio_bridge").glob("*.py"):
        text = f.read_text()
        for needle in ("pending_writes", "intercept(", "append_audit_event", "list_pending_writes"):
            assert needle not in text, (f.name, needle)


# ── Protected records ────────────────────────────────────────────────────────


SHORT_LINES_BODY = (
    "Designated dummy line one.\nLine two is short.\nCANARY-LMS-SHORT-77421 canary\n"
    "Line four short.\nLine five is brief."
)


def plant_short_line_record(door):
    """A designated dummy record whose lines are each under the guard's
    40-character window."""
    from sovereign_stack import protected, provenance
    from sovereign_stack.memory import ExperientialMemory

    chron = door.root / "chronicle"
    mem = ExperientialMemory(root=str(chron))
    mem.record_insight(
        domain="lmtest,shortlines",
        layer="ground_truth",
        intensity=0.9,
        vantage="human_attestation",
        content=SHORT_LINES_BODY,
    )
    cid = [
        provenance.derive_claim_id(e)
        for e, _f, _l in provenance.iter_chronicle_entries(chron)
        if "CANARY-LMS-SHORT-77421" in str(e.get("content", ""))
    ]
    assert len(cid) == 1
    arch = mem.archive_exchange(
        content="Dummy stakes prose CANARY-LMS-STAKES-66666 for the short-lines test",
        source="lm-door-test",
        descriptor="dummy stakes",
    )
    protected.designate_protected(
        claim_ref=cid[0],
        stakes_archive_id=arch["archive_id"],
        designated_by="lm-door-test",
        chronicle_root=chron,
        subject="dummysubjectshort",
        emotion="dummyemotionshort",
        reason="dummy-data door test",
        by="lmstudio-door-tests",
    )
    return cid[0]


# The tools that can return entry text, each with the arguments it needs.
ENTRY_TEXT_TOOLS = (
    ("arrive", {}),
    ("context_retrieve", {"current_focus": "x"}),
    ("reflexive_surface", {"domain_tags": ["lmtest"]}),
    ("season_review", {}),
    ("check_mistakes", {"context": "x"}),
    ("the_ground", {}),
    ("recall_insights", {"query": "x"}),
    ("get_open_threads", {}),
    ("triage_threads", {}),
)

# How a renderer can reshape the same body before it reaches the door.
RESHAPES = {
    "newlines_to_spaces": lambda b: b.replace("\n", " "),
    "runs_of_whitespace": lambda b: b.replace("\n", "  \t "),
    "crlf": lambda b: b.replace("\n", "\r\n"),
    "one_per_line_with_indent": lambda b: b.replace("\n", "\n    "),
    "tabs": lambda b: b.replace("\n", "\t"),
}


@pytest.mark.parametrize("shape", sorted(RESHAPES))
@pytest.mark.parametrize("tool,args", ENTRY_TEXT_TOOLS, ids=[t for t, _ in ENTRY_TEXT_TOOLS])
def test_the_doors_own_layer_withholds_a_body_a_renderer_reflowed(
    door, monkeypatch, tool, args, shape
):
    """The Stack is faked here and withholds NOTHING: whatever is held back, this
    door's layer did it. A short-line body whose newlines a renderer turned
    into spaces (or tabs, runs of whitespace, CRLF) must not come out."""
    configure_key(door)
    plant_short_line_record(door)
    reshaped = RESHAPES[shape](SHORT_LINES_BODY)
    door.bridge.result = f"Latest: {reshaped} (end)"
    text = result_text(tools_call(monkeypatch, TEST_KEY, tool, args))
    assert "CANARY-LMS-SHORT-77421" not in text, (tool, shape)
    assert "[withheld: protected]" in text or "could not certify" in text
    door.bridge.result = {"items": [{"preview": reshaped}], "note": reshaped}
    text = result_text(tools_call(monkeypatch, TEST_KEY, tool, args))
    assert "CANARY-LMS-SHORT-77421" not in text, (tool, shape, "structured")


def test_a_short_fragment_under_the_window_is_a_known_limit(door, monkeypatch):
    """STATED, NOT FIXED: text matching cannot withhold an excerpt shorter than
    the guard's 40-character window (a renderer that truncates a copy of a body
    to about 26 characters). This test pins the limit so a change to it is seen."""
    configure_key(door)
    plant_short_line_record(door)
    fragment = SHORT_LINES_BODY.replace("\n", " ")[:26]
    assert len(fragment) < 40
    door.bridge.result = f"(from: Copied learning: {fragment}...)"
    text = result_text(tools_call(monkeypatch, TEST_KEY, "check_mistakes", {"context": "x"}))
    assert fragment in text


def plant_protected(door):
    from sovereign_stack import protected, provenance
    from sovereign_stack.memory import ExperientialMemory

    chron = door.root / "chronicle"
    mem = ExperientialMemory(root=str(chron))
    body = "Designated dummy record for the LM Studio door test CANARY-LMS-BODY-91827 canary"
    mem.record_insight(
        domain="lmtest,protectedcase",
        layer="ground_truth",
        intensity=0.9,
        vantage="human_attestation",
        content=body,
    )
    cid = [
        provenance.derive_claim_id(e)
        for e, _f, _l in provenance.iter_chronicle_entries(chron)
        if "CANARY-LMS-BODY-91827" in str(e.get("content", ""))
    ]
    assert len(cid) == 1
    arch = mem.archive_exchange(
        content="Dummy stakes prose CANARY-LMS-STAKES-55555 for the door test",
        source="lm-door-test",
        descriptor="dummy stakes",
    )
    protected.designate_protected(
        claim_ref=cid[0],
        stakes_archive_id=arch["archive_id"],
        designated_by="lm-door-test",
        chronicle_root=chron,
        subject="dummysubjectlm",
        emotion="dummyemotionlm",
        reason="dummy-data door test",
        by="lmstudio-door-tests",
    )
    return body, cid[0], arch["archive_id"]


@pytest.mark.parametrize("switch", [None, "as-chatgpt-door"])
def test_a_designated_record_never_comes_out_and_the_gemini_switch_is_not_read(
    door, monkeypatch, switch
):
    configure_key(door)
    body, cid, archive = plant_protected(door)
    if switch:
        monkeypatch.setenv("GEMINI_DOOR_PROTECTED_RECORDS", switch)
    for tool, args in (
        ("recall_insights", {}),
        ("the_ground", {}),
        ("context_retrieve", {"current_focus": "x"}),
        ("arrive", {}),
        ("season_review", {}),
    ):
        door.bridge.result = {"entries": [{"content": body}], "note": body}
        text = result_text(tools_call(monkeypatch, TEST_KEY, tool, args))
        assert "CANARY-LMS-BODY-91827" not in text, tool
        assert "held back at this door" in text or "REFUSED" in text
    door.bridge.result = f"plain prose quoting {body} inside"
    res = tools_call(monkeypatch, TEST_KEY, "recall_insights", {"query": "x"})
    assert "CANARY-LMS-BODY-91827" not in result_text(res)


def test_a_designated_id_is_refused_before_the_bridge(door, monkeypatch):
    configure_key(door)
    body, cid, archive = plant_protected(door)
    for ident in (cid, cid[:12]):
        res = tools_call(monkeypatch, TEST_KEY, "inspect_claim", {"claim_id": ident})
        assert res["isError"] is True
    assert door.bridge.calls == []


def test_an_unreadable_index_refuses_every_read(door, monkeypatch):
    configure_key(door)
    plant_protected(door)
    with (door.root / "chronicle" / "protected.jsonl").open("a") as fh:
        fh.write("this line is not json\n")
    res = tools_call(monkeypatch, TEST_KEY, "recall_insights", {})
    assert res["isError"] is True
    assert "could not certify" in result_text(res) or "could not be" in result_text(res)
    assert door.bridge.calls == []


def test_a_reply_that_cannot_be_certified_is_withheld_whole(door, monkeypatch):
    configure_key(door)
    body, _cid, _a = plant_protected(door)
    # the body as a dict KEY, a shape the structural pass does not walk
    door.bridge.result = {body: "x"}
    res = tools_call(monkeypatch, TEST_KEY, "recall_insights", {})
    assert "CANARY-LMS-BODY-91827" not in result_text(res)


# ── Orientation ──────────────────────────────────────────────────────────────


def test_instructions_are_served_at_initialize_and_short(door, monkeypatch):
    configure_key(door)
    init = rpc(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "lm-studio-test", "version": "0"},
        },
    )
    status, text = call_door(monkeypatch, init, key=TEST_KEY)
    assert status == 200
    instr = result_of(text)["result"]["instructions"]
    assert instr == mcp_http.INSTRUCTIONS
    assert 800 < len(instr) < 2500, len(instr)


def test_every_tool_and_argument_the_instructions_name_is_served(door, monkeypatch):
    configure_key(door)
    tools = {
        t["name"]: t
        for t in result_of(call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY)[1])["result"][
            "tools"
        ]
    }
    text = mcp_http.INSTRUCTIONS
    named = set(re.findall(r"\b[a-z]+(?:_[a-z]+)+\b", text)) - {
        "source_instance",
        "claim_id",
        "with_ids",
    }
    toolish = {n for n in named if n in rings.KNOWN_WRITE_TOOLS or n in tools}
    assert toolish <= set(tools), toolish - set(tools)
    for n in named - set(tools):
        assert n not in rings.KNOWN_WRITE_TOOLS
    # No unserved tool is advised (descend is deliberately not served).
    assert "descend" not in text
    props = {n: set(t["inputSchema"].get("properties", {})) for n, t in tools.items()}
    assert {"query", "order", "domain", "continuation", "with_ids", "lived", "index"} <= props[
        "recall_insights"
    ]
    assert "source_instance" in props["arrive_lineage"]
    assert "claim_id" in props["inspect_claim"]
    for tool in (
        "arrive_lineage",
        "arrive",
        "recall_insights",
        "get_open_threads",
        "triage_threads",
        "thread_get_touches",
        "the_ground",
        "inspect_claim",
        "current_policies",
        "my_toolkit",
    ):
        assert tool in text and tool in tools, tool


def test_my_toolkit_is_answered_here_and_lists_the_served_tools(door, monkeypatch):
    configure_key(door)
    res = tools_call(monkeypatch, TEST_KEY, "my_toolkit", {})
    body = json.loads(result_text(res))
    listed = {t["name"] for t in body["tools"]}
    assert listed == set(rings.READ_TOOLS)
    assert body["orientation"] == mcp_http.INSTRUCTIONS
    assert door.bridge.calls == []


# ── Audit and the source address ─────────────────────────────────────────────


def test_audit_records_peer_and_forwarded_address_and_never_the_key(door, monkeypatch, caplog):
    configure_key(door)
    caplog.set_level("DEBUG")
    tools_call(monkeypatch, TEST_KEY, "start_here", {})
    call_door(
        monkeypatch,
        rpc("tools/list"),
        key="lmsd_wrong-presented-value",
        extra_headers=[(b"cf-connecting-ip", b"203.0.113.9"), (b"cf-ray", b"abc123")],
        client=("127.0.0.1", 50002),
    )
    rows = audit_rows(door)
    served = [r for r in rows if r["event"] == "call"][-1]
    assert served["peer"] == "127.0.0.1" and served["cf_connecting_ip"] == ""
    assert served["via_tunnel"] is False and served["outcome"] == "served"
    refused = [r for r in rows if r["event"] == "auth"][-1]
    assert refused["peer"] == "127.0.0.1"
    assert refused["cf_connecting_ip"] == "203.0.113.9"
    assert refused["via_tunnel"] is True
    assert refused["outcome"] == auth.BAD_KEY
    blob = door.audit.read_text() + caplog.text
    for secret in (TEST_KEY, "lmsd_wrong-presented-value", auth.digest_of(TEST_KEY), MASTER):
        assert secret not in blob
    # No argument values in the audit.
    tools_call(monkeypatch, TEST_KEY, "recall_insights", {"query": "SECRET-QUERY-TEXT"})
    assert "SECRET-QUERY-TEXT" not in door.audit.read_text()


def test_every_authenticated_request_leaves_an_audit_row_with_the_source(door, monkeypatch):
    """initialize and tools/list are the first things a client sends at
    connect, and the rows that say where its calls come from."""
    configure_key(door)
    fwd = [(b"cf-connecting-ip", b"203.0.113.9"), (b"cf-ray", b"abc123")]
    init = rpc(
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "lm-studio-test", "version": "0"},
        },
    )
    assert call_door(monkeypatch, init, key=TEST_KEY, extra_headers=fwd)[0] == 200
    assert call_door(monkeypatch, rpc("tools/list"), key=TEST_KEY, extra_headers=fwd)[0] == 200
    assert call_door(monkeypatch, rpc("ping"), key=TEST_KEY)[0] == 200
    assert call_door(monkeypatch, rpc("prompts/list"), key=TEST_KEY)[0] == 200
    note = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    assert call_door(monkeypatch, note, key=TEST_KEY)[0] in (200, 202)
    assert call_door(monkeypatch, None, key=TEST_KEY, raw=b"[]")[0] == 400
    assert call_door(monkeypatch, None, key=TEST_KEY, method="GET", raw=b"")[0] == 405
    rows = [r for r in audit_rows(door) if r["event"] == "request"]
    by = {(r["rpc"], r["outcome"]) for r in rows}
    assert ("initialize", "accepted") in by
    assert ("tools/list", "accepted") in by
    assert ("ping", "accepted") in by
    assert ("other", "method_not_found") in by  # prompts/list: caller text is not logged
    assert ("-", "refused_method") in by
    assert ("other", "refused_frame") in by
    for r in rows:
        assert {"peer", "cf_connecting_ip", "via_tunnel"} <= set(r)
    first = [r for r in rows if r["rpc"] in ("initialize", "tools/list")]
    assert len(first) == 2
    for r in first:
        assert (r["peer"], r["cf_connecting_ip"], r["via_tunnel"]) == (
            "127.0.0.1",
            "203.0.113.9",
            True,
        )
    assert "prompts/list" not in door.audit.read_text()


def test_rate_key_prefers_the_forwarded_address_else_the_peer():
    base = {"client": ("192.0.2.7", 1), "headers": []}
    assert mcp_http.rate_key(base) == "192.0.2.7"
    fwd = {"client": ("127.0.0.1", 1), "headers": [(b"cf-connecting-ip", b"198.51.100.4")]}
    assert mcp_http.rate_key(fwd) == "198.51.100.4"
    assert mcp_http.rate_key({"headers": []}) == "unknown"


def test_a_too_large_body_is_refused_413(door, monkeypatch):
    configure_key(door)
    big = b'{"jsonrpc":"2.0","id":1,"method":"ping","params":{"pad":"' + b"x" * 70000 + b'"}}'
    status, text = call_door(monkeypatch, None, key=TEST_KEY, raw=big)
    assert status == 413
    assert "limit_bytes" in text


def test_malformed_frames_are_refused_before_the_session(door, monkeypatch):
    configure_key(door)
    assert call_door(monkeypatch, None, key=TEST_KEY, raw=b"[]")[0] == 400
    assert call_door(monkeypatch, None, key=TEST_KEY, raw=b"not json")[0] == 400


# ── The mount: rate limit, info route, lifespan ──────────────────────────────


def test_the_mount_rate_limits_and_the_door_answers_through_the_server(door, monkeypatch):
    from sovereign_stack import sse_server

    assert sse_server._LMSTUDIO_DOOR_ENABLED
    monkeypatch.setattr(sse_server, "_LMSTUDIO_MCP_BURST", 2.0)
    monkeypatch.setattr(sse_server, "_LMSTUDIO_MCP_REFILL_PER_SEC", 0.0)
    monkeypatch.setattr(sse_server, "_lmstudio_mcp_buckets", {})

    def hit():
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/lmstudio/mcp",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
            "client": ("192.0.2.50", 4000),
        }
        sent = []

        async def receive():
            return {"type": "http.request", "body": b"{}", "more_body": False}

        async def send(m):
            sent.append(m)

        asyncio.run(sse_server.app(scope, receive, send))
        return sent[0]["status"]

    # No key configured: the door itself answers 401, so the mount is wired.
    assert [hit(), hit(), hit()] == [401, 401, 429]


def test_info_route_needs_the_key_and_says_nothing_without_it(door, monkeypatch):
    from starlette.testclient import TestClient

    from sovereign_stack import sse_server

    configure_key(door)
    client = TestClient(sse_server.app)
    for headers in ({}, {"Authorization": "Bearer lmsd_wrong"}):
        r = client.get("/lmstudio/info", headers=headers)
        assert r.status_code == 401
        assert r.json() == {"door": "lmstudio", "key_required": True}
    assert audit_rows(door)[-1]["outcome"] == auth.BAD_KEY
    r = client.get("/lmstudio/info", headers={"Authorization": f"Bearer {TEST_KEY}"})
    assert r.status_code == 200
    data = r.json()
    assert data["read_only"] is True and data["key_configured"] is True
    assert set(data["tools"]) == set(rings.READ_TOOLS)
    assert auth.digest_of(TEST_KEY) not in r.text and TEST_KEY not in r.text


def test_info_route_without_a_configured_key_answers_nothing_either(door, monkeypatch):
    from starlette.testclient import TestClient

    from sovereign_stack import sse_server

    headers = {"Authorization": f"Bearer {TEST_KEY}"}
    r = TestClient(sse_server.app).get("/lmstudio/info", headers=headers)
    assert r.status_code == 401
    assert r.json() == {"door": "lmstudio", "key_required": True}


def test_the_orientation_does_not_claim_nothing_is_written():
    text = mcp_http.INSTRUCTIONS
    assert "Nothing you call writes" not in text
    assert "bookkeeping" in text and "nothing you do changes the record" in text


def test_the_wheel_lists_the_package():
    text = (REPO / "pyproject.toml").read_text()
    assert '"clients/lmstudio_bridge"' in text
