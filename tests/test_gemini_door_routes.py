"""Routes and discovery for the Gemini door through the SSE app's own router
(TEST_LIST D1-D4). No network; no session manager is entered."""

from __future__ import annotations

import asyncio
import json

import pytest

from sovereign_stack import sse_server

RESOURCE = "https://stack.templetwo.com/gemini/mcp"
ISSUER = "https://stack.templetwo.com/gemini"


def _call(method: str, path: str, body: bytes = b"", headers=None):
    scope = {
        "type": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": headers or [],
        "client": ("127.0.0.1", 1),
        "server": ("t", 80),
        "scheme": "http",
        "http_version": "1.1",
        "root_path": "",
    }
    sent = []
    done = False

    async def receive():
        nonlocal done
        if not done:
            done = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(msg):
        sent.append(msg)

    asyncio.run(sse_server.app(scope, receive, send))
    start = next(m for m in sent if m["type"] == "http.response.start")
    data = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return start["status"], dict(start.get("headers", [])), data


def test_the_door_loaded():
    assert sse_server._GEMINI_BRIDGE_ENABLED is True


AS_FORMS = [
    "/gemini/.well-known/oauth-authorization-server",
    "/gemini/.well-known/openid-configuration",
    "/.well-known/oauth-authorization-server/gemini",
    "/.well-known/openid-configuration/gemini",
]
PR_FORMS = [
    "/gemini/.well-known/oauth-protected-resource",
    "/gemini/mcp/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/gemini/mcp",
    "/.well-known/oauth-protected-resource/gemini",
]


@pytest.mark.parametrize("path", AS_FORMS)
def test_d1_every_authorization_server_form_answers_200_with_the_required_fields(path):
    status, _h, body = _call("GET", path)
    assert status == 200
    meta = json.loads(body)
    assert meta["issuer"] == ISSUER
    for key in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        assert meta[key].startswith(ISSUER + "/oauth/"), key
    assert "code" in meta["response_types_supported"]
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["scopes_supported"] == ["ring1"]


@pytest.mark.parametrize("path", PR_FORMS)
def test_d1_every_protected_resource_form_names_this_door_byte_for_byte(path):
    status, _h, body = _call("GET", path)
    assert status == 200
    meta = json.loads(body)
    assert meta["resource"] == RESOURCE
    assert meta["authorization_servers"] == [ISSUER]


def test_d1_the_bare_root_well_knowns_are_not_the_doors():
    """Not answered by this door: Google appends the
    well-known to the issuer's path, so the bare root is not expected."""
    for path in (
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource",
    ):
        status, _h, _b = _call("GET", path)
        assert status == 404


@pytest.mark.parametrize(
    "method,path,body,expect_status,expect_text",
    [
        (
            "POST",
            "/gemini/oauth/register",
            b'{"redirect_uris": ["https://claude.ai/api/mcp/auth_callback"]}',
            400,
            b"Google",
        ),
        ("POST", "/gemini/oauth/token", b"grant_type=password", 400, b"unsupported_grant_type"),
        ("POST", "/gemini/oauth/revoke", b"token=nothing", 200, b"{}"),
        ("GET", "/gemini/oauth/authorize", b"", 400, b"unsupported_response_type"),
        ("GET", "/gemini/oauth/authorize/status", b"", 400, b"approval_id required"),
        ("GET", "/gemini/mcp", b"", 401, b"Valid audience-bound Bearer"),
        ("POST", "/gemini/mcp", b"{}", 401, b"Valid audience-bound Bearer"),
    ],
)
def test_d2_every_route_reaches_the_gemini_handlers(method, path, body, expect_status, expect_text):
    status, _h, data = _call(method, path, body)
    assert status == expect_status, (path, status, data[:200])
    assert expect_text in data


def test_d2_there_is_no_sse_transport_at_this_door():
    assert _call("GET", "/gemini/sse")[0] == 404


@pytest.mark.parametrize(
    "switch,mode", [(None, "held"), ("as-chatgpt-door", "as-chatgpt-door"), ("true", "held")]
)
def test_d3_the_info_route_shows_the_mode_in_force(monkeypatch, switch, mode):
    if switch is None:
        monkeypatch.delenv("GEMINI_DOOR_PROTECTED_RECORDS", raising=False)
    else:
        monkeypatch.setenv("GEMINI_DOOR_PROTECTED_RECORDS", switch)
    status, _h, body = _call("GET", "/gemini/info")
    assert status == 200
    info = json.loads(body)
    assert info["protected_records"]["mode"] == mode
    assert info["endpoint"] == RESOURCE
    assert "spiral_inherit" not in info["ring_1"]


def test_d4_the_lineage_family_of_the_doors_names():
    from sovereign_stack.witness import _model_family

    assert _model_family("gemini-3-pro") == "gemini"
    assert _model_family("gemini-google") == "gemini"
