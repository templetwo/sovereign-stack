"""The phone-approval links' address (the owner-everywhere build, 2026-12-01).

`_public_base()` used to fall back to the first owner's own public address
when PUBLIC_BASE_URL was unset, so a new owner who turned the phone gate on
without the setting sent approval links that pointed at someone else's
bridge. Now:

  * PUBLIC_BASE_URL SET: every path, link, message and status code is as on
    the starting commit 6796640;
  * UNSET (or empty): no link is built for any address. The arrival request
    and the connector's approval request are refused (503, failure_class
    "no_public_address") with one plain reason; nothing is stored and no
    notification is sent.
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402
import session_tokens as st  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"
SECRET = "test-decide-secret"
HIS_ADDRESS = "https://stack.templetwo.com"
REASON = (
    "The owner has not set a public address for this bridge (PUBLIC_BASE_URL), "
    "so it cannot build the approval links a notification carries. Nothing was "
    "stored and no notification was sent. The owner can set PUBLIC_BASE_URL in "
    "the bridge's environment or its credential file."
)


@pytest.fixture
def gate(monkeypatch, tmp_path):
    monkeypatch.setattr(st, "DB_PATH", tmp_path / "session_tokens.db")
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", SECRET)
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "true")
    monkeypatch.setenv("NTFY_TOPIC", "a-test-topic")
    pushed = []

    async def spy_ntfy(payload):
        pushed.append(payload)
        return True

    monkeypatch.setattr(bridge, "_ntfy_publish", spy_ntfy)

    async def fake_tool(tool, args, seat=None):
        return {"ok": True, "result": "recorded"}

    monkeypatch.setattr(bridge, "call_mcp_tool", fake_tool)
    with TestClient(bridge.app) as c:
        c.pushed = pushed
        c.db = tmp_path / "session_tokens.db"
        yield c


def _rows(db: Path, table: str) -> int:
    if not db.exists():
        return 0
    with sqlite3.connect(db) as conn:
        try:
            return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
        except sqlite3.OperationalError:  # the table was never created
            return 0


def _arrival(gate):
    return gate.post(
        "/api/arrival/request",
        json={"source_instance": "claude-test", "seat_description": "pytest seat"},
    )


def _approval(gate):
    return gate.post(
        "/api/approval/request",
        json={"client_id": "claude-ai", "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
              "requester_ip": "9.9.9.9"},
        headers={"Authorization": f"Bearer {MASTER}"},
    )


def _links(payload: dict) -> list[str]:
    return [a["url"] for a in payload.get("actions", []) if "url" in a]


# ── set: as on the starting commit ──────────────────────────────────────────


@pytest.mark.parametrize("configured", [HIS_ADDRESS, HIS_ADDRESS + "/", "https://stack.lantern.example"])
def test_set_the_links_are_built_on_the_set_address_as_before(gate, monkeypatch, configured):
    monkeypatch.setenv("PUBLIC_BASE_URL", configured)
    assert bridge._public_base() == configured.rstrip("/")
    r = _arrival(gate)
    assert r.status_code == 201, r.text
    assert r.json()["notification_sent"] is True
    links = _links(gate.pushed[-1])
    assert links and all(
        u.startswith(configured.rstrip("/") + "/api/arrival/decide?rid=") for u in links
    )
    a = _approval(gate)
    assert a.status_code == 201, a.text
    assert a.json()["notification_sent"] is True
    links = _links(gate.pushed[-1])
    assert links and all(u.startswith(configured.rstrip("/") + "/api/approval/") for u in links)


def test_set_the_answer_keys_are_as_before(gate, monkeypatch):
    """The arrival answer with an address set carries exactly the keys it
    carried on 6796640 (measured there with PUBLIC_BASE_URL unset, which then
    meant the same address)."""
    monkeypatch.setenv("PUBLIC_BASE_URL", HIS_ADDRESS)
    body = _arrival(gate).json()
    assert "failure_class" not in body
    assert {"arrival_request_id", "code", "status", "notification_sent", "stack_time"} <= set(body)


# ── unset: refused, nothing stored, nothing sent ────────────────────────────


@pytest.mark.parametrize("unset", ["delete", ""])
def test_unset_the_arrival_request_is_refused_and_nothing_is_sent(gate, monkeypatch, unset):
    if unset == "delete":
        monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("PUBLIC_BASE_URL", unset)
    assert bridge._public_base() is None
    r = _arrival(gate)
    assert r.status_code == 503
    assert r.json() == {"detail": REASON, "failure_class": "no_public_address"}
    assert gate.pushed == []
    assert _rows(gate.db, "arrival_requests") == 0
    assert "templetwo" not in r.text


def test_unset_the_connector_approval_request_is_refused_and_nothing_is_sent(gate, monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    r = _approval(gate)
    assert r.status_code == 503
    assert r.json() == {"detail": REASON, "failure_class": "no_public_address"}
    assert gate.pushed == []
    assert _rows(gate.db, "approval_requests") == 0


def test_unset_the_gate_still_answers_404_first_and_a_bad_body_422(gate, monkeypatch):
    """The order is unchanged: a disabled gate is invisible (404) and a body
    that does not parse is named (422) before the address is looked at."""
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert gate.post("/api/arrival/request", json={"nope": 1}).status_code == 422
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "false")
    assert _arrival(gate).status_code == 404
    assert gate.pushed == []


def test_the_reason_names_no_owner_and_no_address():
    """The reason is a plain sentence a person reads; it carries no owner's
    name and no address."""
    for word in ("Anthony", "Temple of Two", "templetwo", "http"):
        assert word not in bridge.NO_PUBLIC_BASE_DETAIL
    assert bridge.NO_PUBLIC_BASE_DETAIL == REASON
