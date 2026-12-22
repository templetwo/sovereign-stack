"""Each sign-in door publishes the owner's own address, or refuses (2026-12-22).

The address is read when the Stack starts, so each case here starts a fresh
Python with only the settings it names, drives the real ASGI app in it, and
reads what every public route of the four doors answers. No network, no port,
a temporary home.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DOORS = ("claude", "gemini", "openai", "grok")
SETTINGS = {d: f"{d.upper()}_BRIDGE_ISSUER" for d in DOORS}

AS_DOCS = {
    "claude": (
        "/claude/.well-known/oauth-authorization-server",
        "/claude/.well-known/openid-configuration",
        "/.well-known/oauth-authorization-server/claude",
        "/.well-known/openid-configuration/claude",
    ),
    "gemini": (
        "/gemini/.well-known/oauth-authorization-server",
        "/gemini/.well-known/openid-configuration",
        "/.well-known/oauth-authorization-server/gemini",
        "/.well-known/openid-configuration/gemini",
    ),
    "openai": ("/openai/.well-known/oauth-authorization-server",),
    "grok": ("/grok/.well-known/oauth-authorization-server",),
}
PR_DOCS = {
    "claude": (
        "/claude/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/claude/mcp",
        "/.well-known/oauth-protected-resource/claude",
    ),
    "gemini": (
        "/gemini/.well-known/oauth-protected-resource",
        "/gemini/mcp/.well-known/oauth-protected-resource",
        "/.well-known/oauth-protected-resource/gemini/mcp",
        "/.well-known/oauth-protected-resource/gemini",
    ),
    "openai": ("/openai/.well-known/oauth-protected-resource",),
    "grok": ("/grok/.well-known/oauth-protected-resource",),
}
# The route that asks for a pass, and the sign-in routes.
GUARDED = {
    "claude": (("POST", "/claude/mcp"),),
    "gemini": (("POST", "/gemini/mcp"),),
    "openai": (("GET", "/openai/sse"), ("POST", "/openai/messages")),
    "grok": (("GET", "/grok/sse"), ("POST", "/grok/messages")),
}
SIGN_IN = {
    "claude": (
        ("GET", "/claude/oauth/authorize"),
        ("POST", "/claude/oauth/authorize"),
        ("GET", "/claude/oauth/authorize/status"),
        ("POST", "/claude/oauth/register"),
        ("POST", "/claude/oauth/token"),
        ("GET", "/claude/info"),
    ),
    "gemini": (
        ("GET", "/gemini/oauth/authorize"),
        ("POST", "/gemini/oauth/authorize"),
        ("GET", "/gemini/oauth/authorize/status"),
        ("POST", "/gemini/oauth/register"),
        ("POST", "/gemini/oauth/token"),
        ("GET", "/gemini/info"),
    ),
    "openai": (
        ("GET", "/openai/oauth/authorize"),
        ("POST", "/openai/oauth/authorize"),
        ("POST", "/openai/oauth/register"),
        ("POST", "/openai/oauth/token"),
    ),
    "grok": (
        ("GET", "/grok/oauth/authorize"),
        ("POST", "/grok/oauth/authorize"),
        ("POST", "/grok/oauth/token"),
    ),
}
OPEN = {"OPENAI_BRIDGE_SIGNIN_OPEN": "true", "GROK_BRIDGE_SIGNIN_OPEN": "true"}

PROBE = """
import asyncio, json, sys
from sovereign_stack import sse_server

def call(method, path):
    sent = []
    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}
    async def send(message):
        sent.append(message)
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(),
             "query_string": b"", "headers": [], "client": ("127.0.0.1", 1),
             "server": ("127.0.0.1", 3434), "scheme": "http", "root_path": "",
             "http_version": "1.1"}
    asyncio.run(sse_server.app(scope, receive, send))
    headers = {k.decode().lower(): v.decode() for k, v in sent[0]["headers"]}
    body = b"".join(m.get("body", b"") for m in sent[1:]).decode()
    return {"status": sent[0]["status"], "headers": headers, "body": body}

wanted = json.loads(sys.argv[1])
print("PROBE" + json.dumps({f"{m} {p}": call(m, p) for m, p in wanted}))
"""


def _start_and_ask(home: Path, settings: dict, wanted) -> dict:
    """Start a fresh Python with these door settings and no others, and return
    what each (method, path) answers."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("SOVEREIGN_")
        and k not in {*SETTINGS.values(), *OPEN, "PUBLIC_BASE_URL", "BRIDGE_TOKEN"}
        and not k.endswith("_API_KEY")
        and k != "GROK_BRIDGE_TOKEN"
    }
    env.update(
        HOME=str(home),
        SOVEREIGN_ROOT=str(home / ".sovereign"),
        SCRIBE_BOOT_GREETING="off",
        PYTHONPATH=os.pathsep.join([str(REPO / "src"), str(REPO / "clients")]),
        **settings,
    )
    done = subprocess.run(
        [sys.executable, "-c", PROBE, json.dumps(list(wanted))],
        env=env,
        cwd=str(home),
        capture_output=True,
        text=True,
        timeout=120,  # one import of the server takes a few seconds; a hang fails the test
        check=False,
    )
    lines = [line for line in done.stdout.splitlines() if line.startswith("PROBE")]
    assert lines, done.stderr[-2000:]
    return json.loads(lines[-1][len("PROBE") :])


def _everything(door: str) -> list[tuple[str, str]]:
    docs = [("GET", p) for p in (*AS_DOCS[door], *PR_DOCS[door])]
    return [*docs, *SIGN_IN[door], *GUARDED[door]]


@pytest.fixture(scope="module")
def nothing_set(tmp_path_factory) -> dict:
    wanted = [w for door in DOORS for w in _everything(door)] + [("GET", "/health")]
    return _start_and_ask(tmp_path_factory.mktemp("none"), OPEN, wanted)


@pytest.fixture(scope="module")
def own_setting(tmp_path_factory) -> dict:
    wanted = [w for door in DOORS for w in _everything(door)]
    settings = {SETTINGS[d]: f"https://stack.example/{d}" for d in DOORS}
    # A different public base, so a door that ignored its own setting shows.
    settings["PUBLIC_BASE_URL"] = "https://wrong.example"
    return _start_and_ask(tmp_path_factory.mktemp("own"), settings, wanted)


@pytest.fixture(scope="module")
def base_only(tmp_path_factory) -> dict:
    wanted = [w for door in DOORS for w in _everything(door)]
    settings = {"PUBLIC_BASE_URL": "https://stack.example/"}
    return _start_and_ask(tmp_path_factory.mktemp("base"), settings, wanted)


# ── nothing set: the door refuses and names the settings, never an address ───


@pytest.mark.parametrize("door", DOORS)
def test_with_nothing_set_the_door_refuses_and_names_the_settings(nothing_set, door):
    docs = [("GET", p) for p in (*AS_DOCS[door], *PR_DOCS[door])]
    for method, path in [*docs, *SIGN_IN[door]]:
        answer = nothing_set[f"{method} {path}"]
        assert answer["status"] == 503, (path, answer)
        body = json.loads(answer["body"])
        assert body["error"] == "door_not_set_up"
        assert "PUBLIC_BASE_URL" in body["error_description"]
        assert SETTINGS[door] in body["error_description"]


@pytest.mark.parametrize("door", DOORS)
def test_with_nothing_set_no_answer_of_the_door_names_any_address(nothing_set, door):
    for method, path in _everything(door):
        answer = nothing_set[f"{method} {path}"]
        said = answer["body"] + json.dumps(answer["headers"])
        assert "://" not in said, (path, said)
        assert "None" not in said, (path, said)


@pytest.mark.parametrize("door", DOORS)
def test_with_nothing_set_a_call_with_no_pass_is_still_401(nothing_set, door):
    for method, path in GUARDED[door]:
        answer = nothing_set[f"{method} {path}"]
        assert answer["status"] == 401, (path, answer)
        assert "resource_metadata" not in answer["headers"]["www-authenticate"]


def test_with_nothing_set_the_stack_still_starts(nothing_set):
    assert nothing_set["GET /health"]["status"] == 200


def test_a_closed_sign_in_stays_closed_when_no_address_is_set(tmp_path):
    """The owner's sign-in switch answers first, exactly as it did."""
    wanted = [
        ("GET", "/openai/oauth/authorize"),
        ("POST", "/openai/oauth/register"),
        ("GET", "/grok/oauth/authorize"),
    ]
    for answer in _start_and_ask(tmp_path, {}, wanted).values():
        assert (answer["status"], answer["body"]) == (404, "Not Found")


# ── the door's own setting: the documents of version bda258c, byte for byte ──


def _as_doc(door: str, at: str) -> dict:
    if door in ("claude", "gemini"):
        return {
            "issuer": at,
            "authorization_endpoint": f"{at}/oauth/authorize",
            "token_endpoint": f"{at}/oauth/token",
            "registration_endpoint": f"{at}/oauth/register",
            "revocation_endpoint": f"{at}/oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_methods_supported": ["none"],
            "code_challenge_methods_supported": ["S256"],
            "scopes_supported": ["native" if door == "claude" else "ring1"],
            "service_documentation": f"{at}/info",
        }
    register = {"registration_endpoint": f"{at}/oauth/register"} if door == "openai" else {}
    return {
        "issuer": at,
        "authorization_endpoint": f"{at}/oauth/authorize",
        "token_endpoint": f"{at}/oauth/token",
        **register,
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code"],
        "token_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256", "plain"],
        "scopes_supported": ["ring1"],
        "service_documentation": f"{at}/info",
    }


def _pr_doc(door: str, at: str) -> dict:
    return {
        "resource": f"{at}/mcp" if door in ("claude", "gemini") else f"{at}/sse",
        "authorization_servers": [at],
        "bearer_methods_supported": ["header"],
        "scopes_supported": ["native" if door == "claude" else "ring1"],
        "resource_documentation": f"{at}/info",
    }


def _metadata_address(door: str) -> str:
    if door in ("claude", "gemini"):
        return f"https://stack.example/.well-known/oauth-protected-resource/{door}/mcp"
    return f"https://stack.example/{door}/.well-known/oauth-protected-resource"


def _assert_publishes_stack_example(door: str, answers: dict) -> None:
    at = f"https://stack.example/{door}"
    for path in AS_DOCS[door]:
        assert answers[f"GET {path}"]["status"] == 200
        assert answers[f"GET {path}"]["body"] == json.dumps(_as_doc(door, at)), path
    for path in PR_DOCS[door]:
        assert answers[f"GET {path}"]["status"] == 200
        assert answers[f"GET {path}"]["body"] == json.dumps(_pr_doc(door, at)), path
    for method, path in GUARDED[door]:
        answer = answers[f"{method} {path}"]
        assert answer["status"] == 401
        said = f'resource_metadata="{_metadata_address(door)}"'
        assert said in answer["headers"]["www-authenticate"], path
    for key, answer in answers.items():
        if f"/{door}/" in key:
            assert "wrong.example" not in answer["body"] + json.dumps(answer["headers"]), key


@pytest.mark.parametrize("door", DOORS)
def test_the_doors_own_setting_is_what_it_publishes(own_setting, door):
    _assert_publishes_stack_example(door, own_setting)


# ── only PUBLIC_BASE_URL set: the same documents, from one setting ───────────


@pytest.mark.parametrize("door", DOORS)
def test_public_base_url_alone_sets_up_every_door(base_only, door):
    _assert_publishes_stack_example(door, base_only)


# ── a door with no address accepts no pass and no resource ───────────────────


@pytest.mark.parametrize("door", ("claude", "gemini"))
@pytest.mark.parametrize("audience", (None, "", "/mcp", "None/mcp"))
def test_no_pass_is_valid_on_a_door_that_is_not_set_up(monkeypatch, door, audience):
    """A pass is good only for the door's own address. With no address there is
    nothing to match, so even a stored pass that names none is refused."""
    if door == "claude":
        from claude_bridge import oauth
    else:
        from gemini_bridge import oauth
    record = {"token_type": "access", "substrate": oauth.SUBSTRATE, "family_id": "f" * 32}
    if audience is not None:
        record["audience"] = audience
    monkeypatch.setattr(oauth, "_load_record", lambda _kind, _token: dict(record))
    monkeypatch.setattr(oauth, "_expired", lambda _data: False)
    monkeypatch.setattr(oauth, "CANONICAL_RESOURCE", None)
    assert oauth.load_valid_access("made-up-value") is None
    assert not oauth.resource_acceptable(audience or "")


# ── the reader itself ────────────────────────────────────────────────────────


@pytest.fixture
def no_settings(monkeypatch):
    for name in ("PUBLIC_BASE_URL", *SETTINGS.values()):
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


@pytest.mark.parametrize("door", DOORS)
def test_the_order_own_setting_then_base_then_nothing(no_settings, door):
    from sovereign_stack import public_address

    assert public_address.door_address(door) is None
    no_settings.setenv("PUBLIC_BASE_URL", "https://stack.example//")
    assert public_address.door_address(door) == f"https://stack.example/{door}"
    no_settings.setenv(SETTINGS[door], "   ")
    assert public_address.door_address(door) == f"https://stack.example/{door}"
    no_settings.setenv(SETTINGS[door], "https://other.example/x/")
    assert public_address.door_address(door) == "https://other.example/x/"


def test_an_empty_public_base_is_not_set(no_settings):
    from sovereign_stack import public_address

    for blank in ("", "  ", "/"):
        no_settings.setenv("PUBLIC_BASE_URL", blank)
        assert public_address.public_base_url() is None
        assert public_address.door_address("claude") is None
