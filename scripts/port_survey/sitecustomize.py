"""Port survey: which tests reach a live service or the network (a TEST INSTRUMENT).

Nothing imports this module. Python loads a ``sitecustomize`` at start-up from
the first folder on its path that holds one, so it is active ONLY in a process
whose PYTHONPATH names this folder, and in every Python child that inherits
that environment. Run a suite under it like this (WT = the checkout):

    cd WT && PORT_SURVEY_LOG=/some/new/folder/stack.jsonl \\
      PYTHONPATH=WT/scripts/port_survey:WT/src:WT/clients \\
      python -m pytest -q -p no:cacheprovider tests/
    cd WT/bridge && PORT_SURVEY_LOG=/some/new/folder/bridge.jsonl \\
      PYTHONPATH=WT/scripts/port_survey:WT/src:WT/clients:WT/bridge \\
      python -m pytest -q -p no:cacheprovider -p port_survey_plugin
    python WT/scripts/port_survey/summarize.py /some/new/folder/*.jsonl

WHAT IT DOES. One audit hook, installed before anything else runs (so it also
covers module imports during collection and every thread):
  * REFUSES, and logs, every ``socket.connect`` / ``connect_ex`` / ``sendto`` /
    ``sendmsg`` to one of LIVE_PORTS on any host, or to any host that is not
    loopback, every ``getaddrinfo`` / ``gethostbyname`` of a name that is not
    loopback, and every ``gethostbyaddr`` / ``getnameinfo`` of a host that is
    not loopback (the same events the suites' guard judges). The refusal
    happens before the system call, so nothing reaches a real service. It is
    raised as ConnectionRefusedError (an OSError), so the code under test
    degrades exactly as it does when the service is down and the suite's own
    pass and fail counts stay comparable with a run where nothing is listening.
  * logs every child-process launch (program and first arguments), because a
    child that is not Python (curl, sntp, a shell) is not watched by any hook.
Each log line carries the pytest test running at that moment
(PYTEST_CURRENT_TEST, process-wide) and the thread's name: an event from a
background thread is charged to whichever test happened to be running.

It writes nothing but the log file named by PORT_SURVEY_LOG (no log without
it) and never prints. Not part of the product; the suites' own guard
(sovereign_stack.live_store_guard, the connect half) is what holds the line.
"""

import ipaddress
import json
import os
import sys
import threading

_LOG = os.environ.get("PORT_SURVEY_LOG")

# The live services' ports, named for the test guard's build of 2026-12-02:
# 8100 the REST bridge, 3434 the Stack's SSE server, 3435 the console, 8095 a
# local service the suite must never call (the guardian tests already name it).
# A connect to one of them on ANY host is refused and logged.
LIVE_PORTS = frozenset({8100, 3434, 3435, 8095})
_LOOP_NAMES = frozenset({"localhost", "localhost.", "ip6-localhost"})
_SPAWN_EVENTS = frozenset({"subprocess.Popen", "os.system", "os.posix_spawn", "os.exec"})
# Per thread: one thread's logging must never let another thread's event through.
_local = threading.local()


class PortSurveyRefused(ConnectionRefusedError):
    """A connect the survey refused: an OSError, as when nothing listens."""


class PortSurveyNoName(OSError):
    """A name lookup the survey refused."""


def is_loopback(host) -> bool:
    """The same rule as the suites' guard: a loopback NAME, or an IP address
    LITERAL that is loopback. "127.x.example" is a name and is not loopback."""
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    if not isinstance(host, str):
        return False
    h = host.strip().lower()
    if h in _LOOP_NAMES:
        return True
    bare = h[1:-1] if h.startswith("[") and h.endswith("]") else h
    try:
        ip = ipaddress.ip_address(bare.split("%", 1)[0])
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def write(rec: dict) -> None:
    if not _LOG:
        return
    rec["pid"] = os.getpid()
    rec["thread"] = threading.current_thread().name
    rec["where"] = os.environ.get("PYTEST_CURRENT_TEST") or (
        "no test: " + " ".join(os.path.basename(a) for a in sys.argv[:2])[:120]
    )
    fd = os.open(_LOG, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(fd, (json.dumps(rec) + "\n").encode())
    finally:
        os.close(fd)


def _logged(rec: dict) -> None:
    _local.busy = True
    try:
        write(rec)
    finally:
        _local.busy = False


def _hook(event, args):
    if getattr(_local, "busy", False):
        return
    if event in ("socket.connect", "socket.sendto", "socket.sendmsg"):
        addr = args[1]
        if not isinstance(addr, tuple) or len(addr) < 2:
            return  # an AF_UNIX path: not the network
        host, port = addr[0], addr[1]
        if is_loopback(host) and port not in LIVE_PORTS:
            return  # a test's own server on a spare loopback port
        _logged({"kind": event, "host": str(host), "port": port})
        raise PortSurveyRefused(f"port survey refused {event} to {host}:{port}")
    if event in ("socket.gethostbyaddr", "socket.getnameinfo"):
        host = args[0][0] if isinstance(args[0], tuple) and args[0] else args[0]
        if is_loopback(host):
            return
        _logged({"kind": event, "host": str(host), "port": ""})
        raise PortSurveyNoName(f"port survey refused the lookup of {host}")
    if event in ("socket.getaddrinfo", "socket.gethostbyname"):
        host = args[0]
        port = args[1] if len(args) > 1 else None
        if host is None or is_loopback(host):
            return
        h = host.decode() if isinstance(host, bytes) else str(host)
        try:
            ipaddress.ip_address(h.strip("[]").split("%", 1)[0])
            return  # an address literal is judged at connect
        except ValueError:
            pass
        _logged({"kind": event, "host": h, "port": str(port)})
        raise PortSurveyNoName(f"port survey refused the name lookup of {h}")
    if event in _SPAWN_EVENTS:
        if event == "subprocess.Popen":
            argv, env = args[1], args[3]
            text = argv if isinstance(argv, (str, bytes)) else " ".join(map(str, argv or []))
            _logged({"kind": event, "argv": str(text)[:300], "env_given": env is not None})
        else:
            _logged({"kind": event, "argv": str(args[:2])[:300]})


sys.addaudithook(_hook)
