"""No test reaches a live service or the network (2026-12-02).

The touch guard's network half (sovereign_stack.live_store_guard), installed by
tests/conftest.py at its own import, refuses every connect or send to a live
service port on any host, or to any host that is not loopback, and every name
lookup that is not loopback, BEFORE the system call, and fails the test at its
teardown naming the test and the address.

EVERY PROBE HERE FIRST ASSERTS THAT THE GUARD IS ARMED, and does not touch a
socket if it is not: on a tree without the guard these tests fail without ever
asking the operating system to connect, so a broken guard can never let a
probe of this file reach a real service. The non-loopback probes use
192.0.2.1, a documentation address (RFC 5737) that routes nowhere.
"""

from __future__ import annotations

import os
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
from pathlib import Path

import pytest

from sovereign_stack import live_store_guard as lsg

WT = Path(__file__).resolve().parent.parent
REAL_LIVE = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".sovereign"
DOC_ADDRESS = "192.0.2.1"  # RFC 5737 TEST-NET-1: never a real host


def _armed() -> None:
    armed = getattr(lsg, "network_guard_armed", None)
    if armed is None or not armed():
        pytest.fail("the network guard is not armed: refusing to open any socket")


def test_the_network_guard_is_armed_with_the_live_ports():
    _armed()
    assert {8100, 3434, 3435, 8095} <= set(lsg.LIVE_SERVICE_PORTS)


@pytest.mark.parametrize("port", [8100, 3434, 3435, 8095])
def test_a_connect_to_a_live_port_is_refused_naming_test_and_address(port, request):
    _armed()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        with pytest.raises(lsg.LiveServiceConnectRefused) as e:
            sock.connect(("127.0.0.1", port))
    finally:
        sock.close()
    message = str(e.value)
    assert "TRIED TO REACH THE NETWORK" in message
    assert request.node.nodeid in message
    assert f"127.0.0.1:{port}" in message and "a live service port" in message
    # It is an OSError, so code under test degrades as when the service is down.
    assert isinstance(e.value, ConnectionRefusedError)
    taken = lsg.take_network_refusals()
    assert [t[2] for t in taken] == [f"127.0.0.1:{port}"]


def test_connect_ex_is_refused_too():
    _armed()
    sock = socket.socket()
    try:
        with pytest.raises(lsg.LiveServiceConnectRefused):
            sock.connect_ex(("localhost", 8100))
    finally:
        sock.close()
    assert lsg.take_network_refusals()


def test_an_address_that_is_not_loopback_is_refused_on_any_port():
    _armed()
    sock = socket.socket()
    try:
        with pytest.raises(lsg.LiveServiceConnectRefused) as e:
            sock.connect((DOC_ADDRESS, 443))
    finally:
        sock.close()
    assert "not loopback" in str(e.value)
    assert lsg.take_network_refusals()


def test_a_udp_send_off_loopback_is_refused():
    _armed()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        with pytest.raises(lsg.LiveServiceConnectRefused):
            sock.sendto(b"made up", (DOC_ADDRESS, 123))
    finally:
        sock.close()
    assert lsg.take_network_refusals()


def test_a_name_lookup_off_loopback_is_refused():
    _armed()
    with pytest.raises(lsg.LiveServiceConnectRefused) as e:
        socket.getaddrinfo("made-up-host.invalid", 443)
    assert "made-up-host.invalid:443" in str(e.value)
    assert lsg.take_network_refusals()


def test_a_refusal_in_a_background_thread_names_the_thread():
    _armed()
    errors = []

    def reach():
        sock = socket.socket()
        try:
            sock.connect(("127.0.0.1", 3434))
        except OSError as exc:
            errors.append(exc)
        finally:
            sock.close()

    t = threading.Thread(target=reach, name="made-up-watcher")
    t.start()
    t.join()
    assert errors and isinstance(errors[0], lsg.LiveServiceConnectRefused)
    taken = lsg.take_network_refusals()
    assert taken and taken[0][4] == " [thread made-up-watcher]"
    assert "[thread made-up-watcher]" in str(errors[0])


def test_a_tests_own_server_on_a_spare_loopback_port_is_untouched():
    _armed()
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    port = server.getsockname()[1]
    assert port not in lsg.LIVE_SERVICE_PORTS
    client = socket.create_connection(("127.0.0.1", port), timeout=5)
    conn, _ = server.accept()
    try:
        client.sendall(b"made up")
        assert conn.recv(16) == b"made up"
    finally:
        conn.close()
        client.close()
        server.close()
    assert lsg.take_network_refusals() == []


def test_a_unix_socket_under_the_live_root_is_a_touch():
    """The seats' socket lives under the live root. A made-up name that does not
    exist: a broken guard could only get 'no such file'."""
    _armed()
    path = REAL_LIVE / "__network_guard_probe_made_up__" / "x.sock"
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        with pytest.raises(lsg.LiveStoreTouched):
            sock.connect(str(path))
    finally:
        sock.close()
    taken = lsg.take_touches()
    assert taken and taken[0][2] == str(path)


def test_a_unix_socket_elsewhere_is_untouched():
    _armed()
    # A short folder of its own: pytest's tmp_path is longer than an AF_UNIX
    # address may be on macOS (104 bytes).
    folder = tempfile.mkdtemp(prefix="ng-")
    path = os.path.join(folder, "s.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.connect(path)
    finally:
        client.close()
        server.close()
        shutil.rmtree(folder, ignore_errors=True)
    assert lsg.take_network_refusals() == [] and lsg.take_touches() == []


def test_the_console_watcher_never_starts_in_the_suite():
    """The thread the port survey found probing the live services."""
    from sovereign_stack import dashboard_web

    assert dashboard_web._watcher_started is True
    server = dashboard_web.serve(host="127.0.0.1", port=0)
    server.server_close()
    names = {t.name for t in threading.enumerate()}
    assert "sovereign-dashboard-watcher" not in names


# ── Review fixes (HQ, 2026-12-02): names vs literals, paths on every call,
# ── exact test ids, and the network half's own re-entry flag ────────────────


@pytest.mark.parametrize(
    "host", ["127.made-up.example", "127.0.0.1.made-up.example", "localhost.made-up.example"]
)
def test_a_host_name_that_only_looks_like_loopback_is_refused(host):
    """Judged two ways, neither of which asks a resolver: the lookup a client
    makes first (refused at its audit event, before resolution), and the
    connect address itself, through the guard's own judgement. A real
    connect((name, port)) is not used here: CPython resolves a name inside
    connect BEFORE that call's audit event fires (a named limit)."""
    _armed()
    with pytest.raises(lsg.LiveServiceConnectRefused) as e:
        socket.getaddrinfo(host, 54321)  # a spare port: only the NAME is judged
    assert "not loopback" in str(e.value)
    assert len(lsg.take_network_refusals()) == 1
    target, reason = lsg._net_refusal("socket.connect", (None, (host, 54321)))
    assert target == f"{host}:54321" and reason == "an address that is not loopback"


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "127.1.2.3", "::1", "::ffff:127.0.0.1", "localhost", "LOCALHOST", "localhost."],
)
def test_real_loopback_literals_and_names_are_loopback(host):
    assert lsg._is_loopback(host)


@pytest.mark.parametrize(
    "host", ["127.made-up.example", "0.0.0.0", "::", "", "192.0.2.1", "::ffff:192.0.2.1", "x"]
)
def test_everything_else_is_not_loopback(host):
    assert not lsg._is_loopback(host)


def test_a_loopback_literal_on_a_spare_port_is_not_refused():
    _armed()
    server = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    server.bind(("::1", 0))
    server.listen(1)
    client = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        client.connect(("::1", server.getsockname()[1]))
    finally:
        client.close()
        server.close()
    assert lsg.take_network_refusals() == []


def test_a_sendto_a_unix_path_under_the_real_root_is_caught(monkeypatch):
    """The guard's root pointed at a made-up "real root" (a short folder of its
    own); a datagram sent to a socket path under it is a touch. The audit event
    fires before the system call, so nothing is sent."""
    _armed()
    fake_root = tempfile.mkdtemp(prefix="ng-root-")
    monkeypatch.setattr(lsg._GUARD, "root", os.path.normpath(fake_root))
    path = os.path.join(fake_root, "x.sock")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        with pytest.raises(lsg.LiveStoreTouched):
            sock.sendto(b"made up", path)
    finally:
        sock.close()
        monkeypatch.undo()  # the guard's root back first: the made-up root goes next
        shutil.rmtree(fake_root, ignore_errors=True)
    taken = lsg.take_touches()
    assert taken and taken[0][2] == path and lsg.take_network_refusals() == []


def test_refusals_of_t_and_t_more_are_kept_apart(monkeypatch):
    _armed()
    own = os.environ["PYTEST_CURRENT_TEST"]
    for name in ("made_up.py::t", "made_up.py::t_more"):
        monkeypatch.setenv("PYTEST_CURRENT_TEST", name)
        sock = socket.socket()
        try:
            with pytest.raises(lsg.LiveServiceConnectRefused):
                sock.connect((DOC_ADDRESS, 80))
        finally:
            sock.close()
    monkeypatch.setenv("PYTEST_CURRENT_TEST", own)
    t_only = lsg.take_network_refusals("made_up.py::t")
    assert [r[0] for r in t_only] == ["made_up.py::t"]
    rest = lsg.take_network_refusals("made_up.py::t_more")
    assert [r[0] for r in rest] == ["made_up.py::t_more"]
    assert lsg.take_network_refusals() == []


def test_a_connect_made_while_the_file_half_records_is_still_recorded(monkeypatch):
    """The file half's re-entry flag set, as it is while that half records: the
    network half has its own flag and still judges the connect."""
    _armed()
    monkeypatch.setattr(lsg._GUARD._local, "busy", True, raising=False)
    sock = socket.socket()
    try:
        with pytest.raises(lsg.LiveServiceConnectRefused):
            sock.connect(("127.0.0.1", 8100))
    finally:
        sock.close()
        monkeypatch.undo()
    assert [r[2] for r in lsg.take_network_refusals()] == ["127.0.0.1:8100"]


# ── The fix after review (CK7 b): every socket audit event carrying an address.
# ── Each probe is a sys.audit call with no socket behind it, or a unix-socket
# ── call to a made-up temporary path; no real port, no name lookup. ───────────


@pytest.mark.parametrize("address", [("127.0.0.1", 8100), ("localhost", 3434), (DOC_ADDRESS, 123)])
def test_sendmsg_to_a_live_port_or_off_loopback_is_refused(address):
    _armed()
    with pytest.raises(lsg.LiveServiceConnectRefused):
        sys.audit("socket.sendmsg", None, address)
    assert [r[1] for r in lsg.take_network_refusals()] == ["socket.sendmsg"]


def test_sendmsg_on_a_connected_socket_and_to_a_spare_loopback_port_passes():
    _armed()
    sys.audit("socket.sendmsg", None, None)
    sys.audit("socket.sendmsg", None, ("127.0.0.1", 54321))
    assert lsg.take_network_refusals() == []


def test_sendmsg_to_a_unix_path_under_the_real_root_is_caught(monkeypatch):
    _armed()
    fake_root = tempfile.mkdtemp(prefix="ng-root-")
    monkeypatch.setattr(lsg._GUARD, "root", os.path.normpath(fake_root))
    path = os.path.join(fake_root, "x.sock")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        with pytest.raises(lsg.LiveStoreTouched):
            sock.sendmsg([b"made up"], [], 0, path)
        with pytest.raises(lsg.LiveStoreTouched):
            sys.audit("socket.sendmsg", None, path)
    finally:
        sock.close()
        monkeypatch.undo()
        shutil.rmtree(fake_root, ignore_errors=True)
    taken = lsg.take_touches()
    assert [t[2] for t in taken] == [path, path]


def test_bind_to_any_port_is_a_servers_own_and_passes():
    _armed()
    for address in (("127.0.0.1", 8100), ("0.0.0.0", 0), (DOC_ADDRESS, 80)):
        sys.audit("socket.bind", None, address)
    assert lsg.take_network_refusals() == []


def test_bind_to_a_unix_path_under_the_real_root_is_caught(monkeypatch):
    """Binding there would make a socket FILE under the record."""
    _armed()
    fake_root = tempfile.mkdtemp(prefix="ng-root-")
    monkeypatch.setattr(lsg._GUARD, "root", os.path.normpath(fake_root))
    path = os.path.join(fake_root, "x.sock")
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        with pytest.raises(lsg.LiveStoreTouched):
            sock.bind(path)
        made = os.path.exists(path)
    finally:
        sock.close()
        monkeypatch.undo()
        shutil.rmtree(fake_root, ignore_errors=True)
    assert not made  # refused before the system call
    assert [t[2] for t in lsg.take_touches()] == [path]


def test_gethostbyname_of_a_name_off_loopback_is_refused():
    _armed()
    with pytest.raises(lsg.LiveServiceConnectRefused):
        sys.audit("socket.gethostbyname", "made-up-host.invalid")
    sys.audit("socket.gethostbyname", "localhost")
    sys.audit("socket.gethostbyname", "127.0.0.1")
    assert [r[2] for r in lsg.take_network_refusals()] == ["made-up-host.invalid:None"]


def test_gethostbyaddr_off_loopback_is_refused():
    _armed()
    for host in (DOC_ADDRESS, "127.made-up.example"):
        with pytest.raises(lsg.LiveServiceConnectRefused):
            sys.audit("socket.gethostbyaddr", host)
    sys.audit("socket.gethostbyaddr", "127.0.0.1")
    sys.audit("socket.gethostbyaddr", "::1")
    assert [r[2] for r in lsg.take_network_refusals()] == [DOC_ADDRESS, "127.made-up.example"]


def test_getnameinfo_off_loopback_is_refused():
    _armed()
    with pytest.raises(lsg.LiveServiceConnectRefused):
        sys.audit("socket.getnameinfo", (DOC_ADDRESS, 80))
    sys.audit("socket.getnameinfo", ("127.0.0.1", 80))
    assert [r[2] for r in lsg.take_network_refusals()] == [DOC_ADDRESS]


# ── Made-up tests in a pytest of their own, with this suite's conftest ────────

_MADE_UP_TESTS = textwrap.dedent(
    """
    import socket

    import pytest

    from sovereign_stack import live_store_guard as lsg


    def _armed():
        armed = getattr(lsg, "network_guard_armed", None)
        if armed is None or not armed():
            pytest.fail("NO NETWORK GUARD: this made-up test will not open a socket")


    def test_reaches_for_the_live_bridge():
        _armed()
        socket.create_connection(("127.0.0.1", 8100), timeout=2)


    def test_swallows_the_refusal():
        _armed()
        try:
            socket.create_connection(("127.0.0.1", 8100), timeout=2)
        except OSError:
            pass


    def test_starts_its_own_server():
        _armed()
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        client = socket.create_connection(server.getsockname(), timeout=5)
        conn, _ = server.accept()
        client.sendall(b"made up")
        assert conn.recv(16) == b"made up"
        for s in (conn, client, server):
            s.close()
    """
)


def _run_inner(tmp_path: Path, files: dict[str, str]) -> subprocess.CompletedProcess:
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(WT / "src"), str(WT / "clients"), str(WT)])
    env.pop("PYTEST_CURRENT_TEST", None)
    env.pop("SOVEREIGN_TEST_TOUCH_GUARD", None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "-p",
            "tests.conftest",
            "--rootdir",
            str(tmp_path),
            str(tmp_path),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def test_a_made_up_test_that_reaches_8100_fails_and_its_own_server_passes(tmp_path):
    proc = _run_inner(tmp_path, {"test_made_up_net.py": _MADE_UP_TESTS})
    out = proc.stdout + proc.stderr
    assert proc.returncode == 1, out
    assert "FAILED test_made_up_net.py::test_reaches_for_the_live_bridge" in out, out
    # Swallowed by an `except OSError`: the call passes, the teardown fails it.
    assert "ERROR test_made_up_net.py::test_swallows_the_refusal" in out, out
    assert "test_starts_its_own_server" not in out.split("short test summary")[-1], out
    assert "TRIED TO REACH THE NETWORK" in out and "127.0.0.1:8100" in out, out
    assert "test_made_up_net.py::test_reaches_for_the_live_bridge" in out


def test_a_module_that_reaches_the_network_at_import_fails_collection(tmp_path):
    proc = _run_inner(
        tmp_path,
        {
            "test_import_net.py": (
                "import socket\n"
                "from sovereign_stack import live_store_guard as lsg\n"
                "assert lsg.network_guard_armed()\n"
                f"socket.socket().connect(({DOC_ADDRESS!r}, 80))\n"
                "def test_never_runs():\n    pass\n"
            )
        },
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, out
    assert "collecting test_import_net.py" in out, out
    assert f"{DOC_ADDRESS}:80" in out, out
