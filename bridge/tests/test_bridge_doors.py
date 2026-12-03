"""The bridge's doors (2026-12-01): the owner's rulings R14 and R7.

R14: the old status page at the bridge's root address is retired. `GET /`
answers with one plain line of text that names the bridge and sends a seat to
`/api/discover`. It reads nothing from the address and echoes nothing back.

R7: a scoped pass holding `read` may call the front room, the Stack tool
`arrive`. That is one entry added to `session_tokens.TOOL_SCOPES` and nothing
else: the map is pinned whole below, so any other change to it fails here by
name.

Offline: a temporary token store, a made-up master value, made-up passes, and
the Stack side replaced by a stub of `bridge.call_mcp_tool` (the same seam the
other scoped-token tests use), so no call leaves the process.
"""

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402
import session_tokens as st  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"

# The line, written out here rather than imported, so a change to the text in
# bridge.py has to change this file too.
ROOT_LINE = (
    "This is a Sovereign Stack bridge. A seat starts at GET /api/discover, "
    "which needs no pass.\n"
)

# A made-up pass, long enough that the old page would have accepted it (it
# refused anything under 32 characters).
FAKE_PASS = "svs_madeup-pass-for-the-root-test-0123456789abcdef"

# Strings that only the old page carried, to show none of it comes back from
# any address.
OLD_PAGE_MARKERS = ("<html", "<script", "URLSearchParams", "Open Threads")


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    calls: list[str] = []

    async def fake_call_mcp_tool(tool_name, arguments, seat=None):
        calls.append(tool_name)
        return {"ok": True, "result": f"stubbed {tool_name}"}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake_call_mcp_tool)
    c = TestClient(bridge.app)
    c.stack_calls = calls
    return c


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _mint(client, scope):
    r = client.post(
        "/api/admin/tokens/mint",
        json={"scope": scope, "ttl_hours": 12},
        headers=_auth(MASTER),
    )
    assert r.status_code == 200, r.text
    return r.json()["session_token"]


# ── R14: the root answers with one plain line ───────────────────────────────


def test_the_root_answers_one_plain_line(client):
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/plain")
    assert r.text == ROOT_LINE
    assert r.text.count("\n") == 1


def test_the_root_line_draws_nothing_and_names_no_one(client):
    body = client.get("/").text
    for marker in OLD_PAGE_MARKERS:
        assert marker not in body
    # It names the bridge and the next address, and no owner or house.
    assert "/api/discover" in body
    owner = bridge._read_owner()
    for word in {getattr(owner, "name", None), owner.house_short()} - {None, ""}:
        assert word not in body


def test_a_pass_in_the_address_is_neither_read_nor_echoed(client):
    plain = client.get("/")
    r = client.get(f"/?token={FAKE_PASS}", follow_redirects=False)
    assert r.status_code == 200
    assert r.content == plain.content
    assert r.text == ROOT_LINE
    assert FAKE_PASS not in r.text
    for name, value in r.headers.items():
        assert FAKE_PASS not in name and FAKE_PASS not in value


@pytest.mark.parametrize(
    "path", ["/index.html", "/dashboard/index.html", "/dashboard/", "/dashboard"]
)
def test_the_old_page_is_served_by_no_route(client, path):
    r = client.get(path, follow_redirects=False)
    assert r.status_code == 404
    for marker in OLD_PAGE_MARKERS:
        assert marker not in r.text


def test_the_old_page_has_left_the_tree():
    bridge_dir = Path(bridge.__file__).resolve().parent
    assert not (bridge_dir / "dashboard" / "index.html").exists()
    assert not hasattr(bridge, "DASHBOARD_DIR")


# ── R7: the front room in a scoped pass ─────────────────────────────────────

# The whole map at d4ec4c1, plus exactly the one entry the ruling adds, minus
# the one entry the version-2 retirement (2026-12-02, R4 as changed by R31)
# took: recall_reflections, retired on the stack that day. Any other change to
# TOOL_SCOPES has to edit this literal, which puts it on the record in the same
# diff.
EXPECTED_TOOL_SCOPES = {
    "arrive": "read",  # R7, 2026-12-01: the one entry added
    "arrive_lineage": "read",
    "start_here": "read",
    "my_toolkit": "read",
    "recall_insights": "read",
    # "recall_reflections": "read" removed 2026-12-02 (retired on the stack)
    "get_open_threads": "read",
    "current_policies": "read",
    "inspect_claim": "read",
    "season_review": "read",
    "signals_summary": "read",
    "descend": "read",
    "compass_check": "read",
    "check_mistakes": "read",
    "spiral_status": "read",
    "record_insight": "write",
    "record_open_thread": "write",
    "handoff": "write",
    "archive_exchange": "write",
    "spiral_reflect": "write",
    "close_session": "session",
    "spiral_inherit": "session",
}


def test_the_scope_map_is_the_starting_map_plus_the_front_room():
    assert st.TOOL_SCOPES == EXPECTED_TOOL_SCOPES
    assert len(st.TOOL_SCOPES) == 21


def test_the_grantable_scopes_did_not_change():
    assert st.GRANTABLE_SCOPES == ("read", "write", "session", "owner")
    assert "arrive" not in st.NEVER_TOOLS


def test_a_read_pass_reaches_the_front_room(client):
    tok = _mint(client, ["read"])
    client.stack_calls.clear()
    r = client.post(
        "/api/call",
        json={"tool": "arrive", "arguments": {"source_instance": "made-up-model"}},
        headers=_auth(tok),
    )
    assert r.status_code == 200, r.text
    assert r.json().get("ok") is True
    assert client.stack_calls == ["arrive"]


def test_a_write_only_pass_is_refused_the_front_room_like_any_read_tool(client):
    """Green before and after on purpose: the refusal is unchanged. It shows
    that adding `arrive` to read did not make it reachable without read."""
    tok = _mint(client, ["write"])
    client.stack_calls.clear()
    front = client.post(
        "/api/call", json={"tool": "arrive", "arguments": {}}, headers=_auth(tok)
    )
    other = client.post(
        "/api/call", json={"tool": "recall_insights", "arguments": {}}, headers=_auth(tok)
    )
    assert front.status_code == other.status_code == 403
    assert front.json()["failure_class"] == other.json()["failure_class"] == "scope"
    assert client.stack_calls == []
