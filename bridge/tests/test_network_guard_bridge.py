"""The bridge suite carries the touch guard's network half too (2026-12-02).

This suite already refuses every TCP connect in a test (conftest's
_no_inet_sockets). The network half of the touch guard is its backstop: at
collection, in threads outside a test, and for a test marked allow_inet. The
probes below are marked allow_inet so that only the guard stands between them
and the socket, and each first asserts the guard is armed and opens no socket
if it is not.
"""

from __future__ import annotations

import socket
import sys

import bridge  # noqa: F401  (imported first, so the autouse fixture finds it)
import pytest

from sovereign_stack import live_store_guard as lsg


def _armed() -> None:
    armed = getattr(lsg, "network_guard_armed", None)
    if armed is None or not armed():
        pytest.fail("the network guard is not armed: refusing to open any socket")


@pytest.mark.allow_inet
def test_a_connect_to_the_live_bridge_port_is_refused_naming_test_and_address(request):
    _armed()
    sock = socket.socket()
    try:
        with pytest.raises(lsg.LiveServiceConnectRefused) as e:
            sock.connect(("127.0.0.1", 8100))
    finally:
        sock.close()
    assert request.node.nodeid in str(e.value) and "127.0.0.1:8100" in str(e.value)
    assert lsg.take_network_refusals()  # consumed: the refusal above is the proof


@pytest.mark.allow_inet
def test_a_tests_own_server_on_a_spare_loopback_port_is_untouched():
    _armed()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    client = socket.create_connection(server.getsockname(), timeout=5)
    conn, _ = server.accept()
    try:
        client.sendall(b"made up")
        assert conn.recv(16) == b"made up"
    finally:
        for s in (conn, client, server):
            s.close()
    assert lsg.take_network_refusals() == []


def test_the_apps_clock_probe_is_a_no_op_in_the_suite():
    """The sntp child the port survey found: conftest's _no_clock_probe has
    replaced the loop the lifespan starts. Read, never called: the real loop
    would run sntp."""
    assert sys.modules.get("bridge") is bridge
    assert "_no_clock_probe" in bridge._clock_probe_loop.__qualname__
