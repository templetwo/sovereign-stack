"""Small repairs on the second server and its doors (the hardening of 2026-12-18).

1. The value of a `token=` query never reaches the access log.
2. The identity gate compares its static value in constant time.
3. A seat header is honoured only from a caller on this machine: a loopback
   peer that carries no header naming a forwarded client.

Every credential-shaped value in this file is made up for the test.
"""

from __future__ import annotations

import inspect
import logging
import logging.config

import pytest
from bridge_core import identity_gate

from sovereign_stack import sse_server

MADE_UP = "made-up-value-AbCdEfGhIjKlMnOp-0123456789"

# ── 1: the access log ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "line,expected",
    [
        (f"/sse?token={MADE_UP}", "/sse?token=<masked>"),
        (f"/sse?a=1&token={MADE_UP}&b=2", "/sse?a=1&token=<masked>&b=2"),
        (f"/messages?session_id=abc&TOKEN={MADE_UP}", "/messages?session_id=abc&TOKEN=<masked>"),
        (f"/x?access_token={MADE_UP}", "/x?access_token=<masked>"),
        ("/sse?token=", "/sse?token=<masked>"),
        ("/sse?tokens=3&mytoken=4", "/sse?tokens=3&mytoken=4"),
        ("/health", "/health"),
    ],
)
def test_a_token_query_value_is_masked_and_nothing_else_changes(line, expected):
    assert sse_server.mask_token_query(line) == expected


def test_the_filter_masks_an_access_record_and_never_drops_it():
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5000", "GET", f"/sse?token={MADE_UP}", "1.1", 200),
        None,
    )
    assert sse_server._MaskTokenQuery().filter(record) is True
    assert MADE_UP not in record.getMessage()
    assert "token=<masked>" in record.getMessage() and record.args[4] == 200


def test_every_handler_uvicorn_is_given_carries_the_mask():
    config = sse_server._uvicorn_log_config()
    assert config["handlers"], "uvicorn's own settings have handlers"
    for name, handler in config["handlers"].items():
        assert "mask_token_query" in handler["filters"], name
    assert "access" in config["handlers"]


def test_an_access_line_written_under_these_settings_does_not_hold_the_value(capsys):
    names = ("uvicorn", "uvicorn.error", "uvicorn.access")
    saved = {
        n: (
            logging.getLogger(n).handlers[:],
            logging.getLogger(n).level,
            logging.getLogger(n).propagate,
        )
        for n in names
    }
    try:
        logging.config.dictConfig(sse_server._uvicorn_log_config())
        logging.getLogger("uvicorn.access").info(
            '%s - "%s %s HTTP/%s" %d',
            "127.0.0.1:5000",
            "GET",
            f"/sse?token={MADE_UP}",
            "1.1",
            200,
        )
        for handler in logging.getLogger("uvicorn.access").handlers:
            handler.flush()
        captured = capsys.readouterr()
        written = captured.out + captured.err
        assert "token=<masked>" in written
        assert MADE_UP not in written
    finally:
        for n, (handlers, level, propagate) in saved.items():
            log = logging.getLogger(n)
            log.handlers[:] = handlers
            log.setLevel(level)
            log.propagate = propagate


def test_the_server_is_started_with_those_settings():
    src = inspect.getsource(sse_server.main)
    assert "log_config=_uvicorn_log_config()" in src


# ── 2: the identity gate ─────────────────────────────────────────────────────


@pytest.fixture
def door(monkeypatch):
    identity = identity_gate.SubstrateIdentity(
        substrate="walls-test-substrate",
        bearer_token_env="WALLS_TEST_DOOR_VALUE",
        audit_path="unused",
        pending_writes_path="unused",
        sessions_path="unused",
    )
    monkeypatch.setitem(identity_gate._REGISTRY, identity.substrate, identity)
    monkeypatch.setenv("WALLS_TEST_DOOR_VALUE", MADE_UP)

    def knock(value):
        scope = {"headers": [(b"authorization", f"Bearer {value}".encode())]}
        return identity_gate.verify_at_door(scope, identity.substrate)

    return knock


def test_the_right_value_opens_the_door_and_near_misses_do_not(door):
    assert door(MADE_UP).allowed is True
    for wrong in (MADE_UP[:-1], MADE_UP + "x", MADE_UP[:-1] + "X", "x" * len(MADE_UP), ""):
        assert door(wrong).allowed is False, wrong


def test_a_value_outside_ascii_is_refused_and_does_not_raise(door):
    assert door("ключ-" + MADE_UP).allowed is False


def test_the_static_value_is_compared_in_constant_time():
    src = inspect.getsource(identity_gate.verify_at_door)
    assert "hmac.compare_digest(" in src
    assert "presented == expected_token" not in src


# ── 3: the seat header ───────────────────────────────────────────────────────


def _sse_scope(peer="127.0.0.1", extra=()):
    return {
        "type": "http",
        "path": "/sse",
        "client": (peer, 50000),
        "headers": [(b"x-sovereign-seat", b"hq-studio"), *extra],
    }


def test_a_seat_header_from_this_machine_is_still_honoured():
    seat, refusal = sse_server.seat_from_scope(_sse_scope())
    assert refusal is None and seat and "hq-studio" in seat


@pytest.mark.parametrize("header", sse_server._FORWARDED_CLIENT_HEADERS)
def test_a_loopback_peer_carrying_a_forwarded_client_may_not_assert_a_seat(header):
    seat, refusal = sse_server.seat_from_scope(_sse_scope(extra=[(header, b"203.0.113.9")]))
    assert seat is None
    assert refusal and "forwarded" in refusal
    assert "203.0.113.9" not in refusal


def test_the_tunnels_own_header_is_in_the_list():
    assert b"cf-connecting-ip" in sse_server._FORWARDED_CLIENT_HEADERS


def test_a_peer_that_is_not_loopback_is_refused_as_before():
    seat, refusal = sse_server.seat_from_scope(_sse_scope(peer="203.0.113.9"))
    assert seat is None and refusal and "loopback" in refusal


def test_a_forwarded_request_with_no_seat_header_is_not_touched():
    scope = _sse_scope(extra=[(b"cf-connecting-ip", b"203.0.113.9")])
    scope["headers"] = [h for h in scope["headers"] if h[0] != b"x-sovereign-seat"]
    assert sse_server.seat_from_scope(scope) == (None, None)
