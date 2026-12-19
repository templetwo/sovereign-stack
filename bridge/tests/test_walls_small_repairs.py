"""Small repairs on the bridge (the hardening of 2026-12-18).

1. An unexpected fault answers with a fixed sentence and a short reference.
   The fault's own text, which can carry a file path, goes to the log only.
2. No part of a presented credential is ever written to a log.
3. The interactive documentation routes are off.
"""

import logging
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402

MASTER = "test-master-token-0123456789abcdef-0123456789abcdef"
# A made-up value shaped like a credential, long enough to pass the length test.
PRESENTED = "made-up-credential-AbCdEfGhIjKlMnOpQrStUvWxYz-0123456789"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(bridge, "BEARER_TOKEN", MASTER)
    bridge._rate_buckets.clear()
    return TestClient(bridge.app, raise_server_exceptions=False)


def _logged(caplog):
    return "\n".join(rec.getMessage() for rec in caplog.records)


# ── 1: the fault answer ──────────────────────────────────────────────────────


def test_an_unexpected_fault_answers_with_a_fixed_sentence_and_a_reference(
    client, monkeypatch, caplog
):
    secret_path = "/Users/someone/.sovereign/private/file.jsonl"

    async def boom(tool, args, seat=None):
        raise OSError(f"[Errno 2] No such file or directory: '{secret_path}'")

    monkeypatch.setattr(bridge, "call_mcp_tool", boom)
    with caplog.at_level(logging.ERROR):
        r = client.post(
            "/api/call",
            json={"tool": "x", "arguments": {}},
            headers={"Authorization": f"Bearer {MASTER}"},
        )
    assert r.status_code == 500
    body = r.json()
    assert body["failure_class"] == "internal"
    assert secret_path not in r.text and "Errno" not in r.text and "OSError" not in r.text
    assert len(body["reference"]) == 12
    assert "timestamp" in body and body["server_time_utc"]
    # The detail is in the log, under the same reference.
    log = _logged(caplog)
    assert body["reference"] in log and secret_path in log


def test_two_faults_get_two_references_and_the_same_sentence(client, monkeypatch):
    async def boom(tool, args, seat=None):
        raise RuntimeError("anything")

    monkeypatch.setattr(bridge, "call_mcp_tool", boom)
    auth = {"Authorization": f"Bearer {MASTER}"}
    a = client.post("/api/call", json={"tool": "x", "arguments": {}}, headers=auth).json()
    b = client.post("/api/call", json={"tool": "x", "arguments": {}}, headers=auth).json()
    assert a["detail"] == b["detail"] and a["reference"] != b["reference"]


# ── 2: credentials and the log ───────────────────────────────────────────────


@pytest.mark.parametrize(
    "header",
    [
        PRESENTED,  # no scheme word at all
        f"bearer {PRESENTED}",  # the wrong case
        f"Token {PRESENTED}",  # another scheme
        f"Bearer  {PRESENTED}"[:38],  # too short
        f"Bearer{PRESENTED}",  # no space
    ],
)
def test_a_malformed_header_puts_no_part_of_the_value_in_the_log(client, caplog, header):
    with caplog.at_level(logging.DEBUG):
        r = client.post(
            "/api/batch", json={"calls": []}, headers={"Authorization": header}
        )
    assert r.status_code in (401, 403)
    log = _logged(caplog)
    for n in range(0, len(PRESENTED) - 5):
        assert PRESENTED[n : n + 6] not in log, "six characters of the value reached the log"
    assert f"length: {len(header)}" in log or "length=" in log


def test_a_wrong_token_puts_no_part_of_it_in_the_log(client, caplog):
    with caplog.at_level(logging.DEBUG):
        r = client.post(
            "/api/batch", json={"calls": []}, headers={"Authorization": f"Bearer {PRESENTED}"}
        )
    assert r.status_code == 403
    log = _logged(caplog)
    for n in range(0, len(PRESENTED) - 5):
        assert PRESENTED[n : n + 6] not in log
    assert f"length={len(PRESENTED)}" in log


def test_the_shape_line_names_a_scheme_only_from_a_fixed_list():
    assert bridge._auth_shape(None) == "absent"
    assert bridge._auth_shape("Bearer abc") == "scheme: bearer; length: 10"
    assert bridge._auth_shape(PRESENTED) == f"scheme: none recognised; length: {len(PRESENTED)}"
    assert PRESENTED[:6] not in bridge._auth_shape(PRESENTED + " tail")


# ── 3: the documentation routes ──────────────────────────────────────────────


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_the_interactive_documentation_is_off(client, path):
    assert client.get(path).status_code == 404


def test_the_app_is_built_with_the_three_documentation_routes_off():
    assert bridge.app.docs_url is None
    assert bridge.app.redoc_url is None
    assert bridge.app.openapi_url is None
