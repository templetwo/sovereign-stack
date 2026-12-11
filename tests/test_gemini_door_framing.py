"""The Gemini door over its real ASGI route and the mcp library's real stateless
Streamable HTTP manager (TEST_LIST F1-F7).

Each test builds its OWN session manager (a manager's run() can be entered
once), mints a Gemini pass on a temporary token store, and drives
handle_gemini_mcp with raw ASGI messages. No network: the published schemas
come from the in-process registry, and the bridge dispatch is stubbed.
"""

from __future__ import annotations

import asyncio
import json

import pytest
from gemini_bridge import mcp_http, oauth

GOOGLE_HEADERS = [
    (b"content-type", b"application/json"),
    (b"accept", b"application/json, text/event-stream"),
    (b"user-agent", b"Google"),
]


class _Unreachable:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def get(self, *a, **k):
        raise OSError("no network in the Gemini door tests")


@pytest.fixture
def door(tmp_path, monkeypatch):
    for name in ("codes", "tokens", "refresh", "approvals"):
        (tmp_path / name).mkdir()
    monkeypatch.setattr(oauth, "_TOKENS_DIR", tmp_path / "tokens")
    monkeypatch.setattr(oauth, "_REFRESH_DIR", tmp_path / "refresh")
    monkeypatch.setattr(oauth, "_CODES_DIR", tmp_path / "codes")
    monkeypatch.delenv("GEMINI_DOOR_PROTECTED_RECORDS", raising=False)
    from openai_bridge import tool_adapter as ota

    monkeypatch.setattr(ota.httpx, "AsyncClient", _Unreachable)
    ota.reset_ring1_cache()

    async def stub_bridge(name, arguments):
        return {"ok": True, "result": {"stub": name}}

    monkeypatch.setattr(mcp_http, "_bridge_call_tool", stub_bridge)
    token = oauth._mint_token_pair("c", "ring1", oauth.CANONICAL_RESOURCE, "fam-frame")[
        "access_token"
    ]
    manager = mcp_http.new_session_manager()
    monkeypatch.setattr(mcp_http, "session_manager", manager)
    entered = []
    real = manager.handle_request

    async def spy(scope, receive, send):
        entered.append(scope.get("method"))
        return await real(scope, receive, send)

    monkeypatch.setattr(manager, "handle_request", spy)
    yield {"token": token, "manager": manager, "entered": entered}
    ota.reset_ring1_cache()


def _requests(door, items):
    """items: list of (method, body_bytes, extra_headers). Returns [(status, headers, body)]."""

    async def one(method, body, extra):
        headers = [(b"authorization", f"Bearer {door['token']}".encode()), *GOOGLE_HEADERS, *extra]
        scope = {
            "type": "http",
            "method": method,
            "path": "/gemini/mcp",
            "raw_path": b"/gemini/mcp",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 1),
            "server": ("t", 80),
            "scheme": "http",
            "http_version": "1.1",
            "root_path": "",
        }
        sent = []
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

        await asyncio.wait_for(mcp_http.handle_gemini_mcp(scope, receive, send), timeout=30)
        start = next(m for m in sent if m["type"] == "http.response.start")
        data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        return start["status"], dict(start.get("headers", [])), data

    async def run():
        async with door["manager"].run():
            return [await one(*it) for it in items]

    return asyncio.run(run())


def _rpc(method, params=None, rid=1):
    obj = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        obj["params"] = params
    return json.dumps(obj).encode()


def _payload(body: bytes) -> dict:
    """The JSON-RPC message, whether sent as JSON or as one SSE event."""
    text = body.decode()
    if text.lstrip().startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise AssertionError(text[:300])


INIT = {
    "protocolVersion": "2025-11-25",
    "capabilities": {},
    "clientInfo": {"name": "Google", "version": "1"},
}


# ── F1: malformed frames never enter the dispatcher ─────────────────────────

MALFORMED = {
    "batch": json.dumps([{"jsonrpc": "2.0", "id": 1, "method": "tools/list"}]).encode(),
    "missing_jsonrpc": json.dumps({"id": 1, "method": "tools/list"}).encode(),
    "jsonrpc_1_0": json.dumps({"jsonrpc": "1.0", "id": 1, "method": "tools/list"}).encode(),
    "null_id": json.dumps({"jsonrpc": "2.0", "id": None, "method": "tools/list"}).encode(),
    "bool_id": json.dumps({"jsonrpc": "2.0", "id": True, "method": "tools/list"}).encode(),
    "request_without_id": json.dumps({"jsonrpc": "2.0", "method": "tools/list"}).encode(),
    "params_not_object": json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": [1]}
    ).encode(),
    "params_string": json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": "x"}
    ).encode(),
    "not_json": b"\x00\xffnot json at all",
    "empty_body": b"",
    "a_response": json.dumps({"jsonrpc": "2.0", "id": 1, "result": {}}).encode(),
    "an_error_response": json.dumps(
        {"jsonrpc": "2.0", "id": 1, "error": {"code": 1, "message": "x"}}
    ).encode(),
    "unknown_member": json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "extra": 1}
    ).encode(),
    "json_scalar": b"42",
}


@pytest.mark.parametrize("case", sorted(MALFORMED))
def test_f1_a_malformed_frame_is_refused_before_the_dispatcher(door, case):
    [(status, _h, body)] = _requests(door, [("POST", MALFORMED[case], [])])
    assert status == 400, (case, status, body[:200])
    msg = json.loads(body)
    assert msg["jsonrpc"] == "2.0" and msg["error"]["code"] in (-32700, -32600, -32601, -32602)
    assert door["entered"] == []


def test_f1_a_well_formed_unknown_method_gets_method_not_found_at_200(door, monkeypatch):
    # HQ allowed this one edit after round 1 (F8): a WELL-FORMED request for a
    # method the door does not serve is answered by the door itself, HTTP 200,
    # JSON-RPC -32601, same id; the session manager and the dispatcher are not
    # entered. (It was the "unknown_method" case of MALFORMED above.)
    dispatched = []
    monkeypatch.setattr(mcp_http, "_audit", lambda *a, **k: dispatched.append(a))
    [(status, _h, body)] = _requests(door, [("POST", _rpc("resources/read", {}), [])])
    assert status == 200, body[:200]
    assert json.loads(body) == {
        "jsonrpc": "2.0",
        "id": 1,
        "error": {"code": -32601, "message": "Method not found"},
    }
    assert door["entered"] == [] and dispatched == []


def test_f1_an_oversized_body_is_refused_with_413(door, monkeypatch):
    monkeypatch.setattr(mcp_http, "MAX_MCP_BODY_BYTES", 1000)
    big = _rpc("tools/call", {"name": "propose_insight", "arguments": {"content": "x" * 5000}})
    [(status, _h, body)] = _requests(door, [("POST", big, [])])
    assert status == 413 and json.loads(body)["limit_bytes"] == 1000
    assert door["entered"] == []


# ── F2 / F3 / F4: the handshake Google's client does ────────────────────────


def test_f2_the_initialized_notification_is_accepted(door):
    note = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode()
    [(status, _h, _b)] = _requests(door, [("POST", note, [])])
    assert status == 202
    assert door["entered"] == ["POST"]


@pytest.mark.parametrize(
    "asked,expected",
    [("2025-11-25", "2025-11-25"), ("2025-03-26", "2025-03-26"), ("2099-01-01", None)],
)
def test_f3_initialize_negotiates_no_version_newer_than_google_supports(door, asked, expected):
    [(status, headers, body)] = _requests(
        door, [("POST", _rpc("initialize", {**INIT, "protocolVersion": asked}), [])]
    )
    assert status == 200, body[:300]
    result = _payload(body)["result"]
    got = result["protocolVersion"]
    if expected:
        assert got == expected
    else:
        assert got <= "2025-11-25"
    assert "Gemini door" in result["instructions"]
    assert result["serverInfo"]["name"] == "sovereign-gemini-bridge"


def test_f4_googles_headers_are_accepted_on_every_call(door):
    results = _requests(
        door,
        [
            ("POST", _rpc("initialize", INIT), []),
            ("POST", _rpc("tools/list", {}, rid=2), [(b"mcp-protocol-version", b"2025-11-25")]),
        ],
    )
    assert [r[0] for r in results] == [200, 200]


# ── F5: other methods ───────────────────────────────────────────────────────


@pytest.mark.parametrize("method", ["GET", "DELETE"])
def test_f5_get_and_delete_answer_405_never_5xx(door, method):
    [(status, headers, _b)] = _requests(door, [(method, b"", [])])
    assert status == 405 and headers[b"allow"] == b"POST"
    assert door["entered"] == []


# ── F6 / F7: what tools/list and tools/call say ─────────────────────────────


def test_f6_every_tool_carries_four_hints_and_no_output_schema(door):
    [(_s, _h, body)] = _requests(door, [("POST", _rpc("tools/list", {}), [])])
    tools = _payload(body)["result"]["tools"]
    names = {t["name"] for t in tools}
    assert "spiral_inherit" not in names and "witness_boot" not in names
    assert {"heartbeat", "verify_proposal", "list_bridge_proposals", "my_toolkit"} <= names
    for t in tools:
        ann = t.get("annotations") or {}
        for hint in ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint"):
            assert isinstance(ann.get(hint), bool), (t["name"], hint)
        assert "outputSchema" not in t, t["name"]
        assert ann["openWorldHint"] is False
        assert ann["destructiveHint"] is False


def test_f6_the_read_list_is_chatgpts_minus_spiral_inherit_plus_the_queue_tools(door):
    from gemini_bridge.rings import RING_1_TOOLS
    from openai_bridge import tool_adapter as ota

    openai_names = {t.name for t in asyncio.run(ota.get_all_bridge_schemas())}
    [(_s, _h, body)] = _requests(door, [("POST", _rpc("tools/list", {}), [])])
    gemini_names = {t["name"] for t in _payload(body)["result"]["tools"]}
    assert gemini_names == (openai_names - {"spiral_inherit"}) | {
        "verify_proposal",
        "list_bridge_proposals",
    }
    assert gemini_names & RING_1_TOOLS == (RING_1_TOOLS & gemini_names)


@pytest.mark.parametrize(
    "name,args", [("my_toolkit", {}), ("current_policies", {}), ("recall_insights", {"query": "x"})]
)
def test_f7_a_tool_result_carries_no_structured_content(door, name, args):
    [(status, _h, body)] = _requests(
        door, [("POST", _rpc("tools/call", {"name": name, "arguments": args}), [])]
    )
    assert status == 200
    result = _payload(body)["result"]
    assert "structuredContent" not in result or result["structuredContent"] is None
    assert result["content"][0]["type"] == "text"


def test_f7_a_refusal_is_a_tool_error_not_a_transport_error(door):
    call = _rpc("tools/call", {"name": "record_insight", "arguments": {}})
    [(status, _h, body)] = _requests(door, [("POST", call, [])])
    assert status == 200
    result = _payload(body)["result"]
    assert result["isError"] is True and "not available" in result["content"][0]["text"]
