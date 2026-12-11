"""Well-formed but unsupported methods at the Gemini door (round 1, F8).

A frame that is MALFORMED is refused with HTTP 400 and never reaches the
session manager (tests/test_gemini_door_framing.py holds that). A WELL-FORMED
request whose method this door does not serve is answered by the door itself:
HTTP 200, JSON-RPC error -32601 "Method not found", the same id, and the
session manager is not entered. A well-formed notification under
`notifications/` that the door does not pass on is answered 202 and dropped.

Same set-up as the framing tests: the real ASGI route, the mcp library's real
stateless manager (spied), a Gemini pass on a temporary token store, no network.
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
    bridge_calls = []

    async def stub_bridge(name, arguments):
        bridge_calls.append(name)
        return {"ok": True, "result": {"stub": name}}

    monkeypatch.setattr(mcp_http, "_bridge_call_tool", stub_bridge)
    audited = []
    monkeypatch.setattr(mcp_http, "_audit", lambda *a, **k: audited.append((a, k)))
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
    yield {
        "token": token,
        "manager": manager,
        "entered": entered,
        "audited": audited,
        "bridge_calls": bridge_calls,
    }
    ota.reset_ring1_cache()


def _requests(door, bodies):
    async def one(body):
        headers = [(b"authorization", f"Bearer {door['token']}".encode()), *GOOGLE_HEADERS]
        scope = {
            "type": "http",
            "method": "POST",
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
        return start["status"], data

    async def run():
        async with door["manager"].run():
            return [await one(b) for b in bodies]

    return asyncio.run(run())


def _payload(body: bytes) -> dict:
    text = body.decode()
    if text.lstrip().startswith("{"):
        return json.loads(text)
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:].strip())
    raise AssertionError(text[:300])


UNSERVED = ["prompts/list", "resources/list", "resources/templates/list", "logging/setLevel"]


@pytest.mark.parametrize("method", UNSERVED + ["resources/read", "completion/complete"])
@pytest.mark.parametrize("rid", [7, "req-7"])
def test_f8_a_well_formed_unserved_request_gets_method_not_found_at_200(door, method, rid):
    body = json.dumps({"jsonrpc": "2.0", "id": rid, "method": method, "params": {}}).encode()
    [(status, data)] = _requests(door, [body])
    assert status == 200, data[:300]
    msg = json.loads(data)
    assert msg == {
        "jsonrpc": "2.0",
        "id": rid,
        "error": {"code": -32601, "message": "Method not found"},
    }
    assert door["entered"] == []
    assert door["audited"] == [] and door["bridge_calls"] == []


def test_f8_without_params_too(door):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "prompts/list"}).encode()
    [(status, data)] = _requests(door, [body])
    assert status == 200 and json.loads(data)["error"]["code"] == -32601
    assert door["entered"] == []


@pytest.mark.parametrize(
    "method", ["notifications/roots/list_changed", "notifications/progress", "notifications/x"]
)
def test_f8_an_unpassed_notification_is_answered_202_and_dropped(door, method):
    body = json.dumps({"jsonrpc": "2.0", "method": method, "params": {}}).encode()
    [(status, data)] = _requests(door, [body])
    assert status == 202, data[:300]
    assert data == b""
    assert door["entered"] == []
    assert door["audited"] == [] and door["bridge_calls"] == []


@pytest.mark.parametrize("method", ["notifications/initialized", "notifications/cancelled"])
def test_f8_the_two_passed_notifications_still_reach_the_manager(door, method):
    body = json.dumps({"jsonrpc": "2.0", "method": method}).encode()
    [(status, _data)] = _requests(door, [body])
    assert status == 202
    assert door["entered"] == ["POST"]


@pytest.mark.parametrize(
    "obj",
    [
        {"jsonrpc": "2.0", "method": "tools/list"},  # a request method with no id
        {"jsonrpc": "2.0", "method": "prompts/list"},  # an unserved method with no id
        {"jsonrpc": "2.0", "id": None, "method": "prompts/list"},
        {"jsonrpc": "2.0", "id": True, "method": "prompts/list"},
        {"jsonrpc": "2.0", "id": 1, "method": "prompts/list", "params": [1]},
        {"jsonrpc": "1.0", "id": 1, "method": "prompts/list"},
        {"jsonrpc": "2.0", "id": 1, "method": "prompts/list", "extra": 1},
        {"jsonrpc": "2.0", "id": 1, "method": 5},
        {"jsonrpc": "2.0", "method": "notifications/x", "params": "s"},
    ],
)
def test_f8_malformed_frames_are_still_400_and_never_enter(door, obj):
    [(status, data)] = _requests(door, [json.dumps(obj).encode()])
    assert status == 400, data[:300]
    assert door["entered"] == []


def test_f8_initialize_advertises_tools_only(door):
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "Google", "version": "1"},
        },
    }
    [(status, data)] = _requests(door, [json.dumps(init).encode()])
    assert status == 200
    caps = _payload(data)["result"]["capabilities"]
    assert "tools" in caps
    for absent in ("prompts", "resources", "logging", "completions"):
        assert not caps.get(absent), (absent, caps)


def test_f8_served_methods_still_reach_the_manager(door):
    bodies = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}).encode(),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).encode(),
    ]
    results = _requests(door, bodies)
    assert [s for s, _ in results] == [200, 200]
    assert door["entered"] == ["POST", "POST"]
