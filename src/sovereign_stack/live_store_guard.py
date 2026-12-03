"""
Live-store guard: a pytest run can never write the operator's live record.

Every write funnel for a store under ~/.sovereign (the chronicle's insights,
open threads, learnings, transformations, thread touches, archives and
supersession ledger; the handoffs; the nape store) calls
``refuse_if_test_targets_live`` as its first statement. Outside pytest the
call returns at once. Under pytest it refuses a target that resolves inside
the live root, so nothing lands and the failing test is named.

WHY REFUSE AT THE WRITE AND NOT DIFF THE STORE. Live seats write the record
during every test run, so a before/after size check would fail tests for
another process's writes. A refusal at the moment of the write says something
true whatever else is running on the machine, and no erratum is ever needed
for a catch.

WHY THE LIVE ROOT IGNORES SOVEREIGN_ROOT. Tests redirect stores by setting
SOVEREIGN_ROOT (the ``tmp_sovereign_root`` fixture points it at a tmp root),
so that variable cannot also be what defines "live": keyed on it, the guard
would refuse every fixture write. The leak this exists to stop is the other
direction: a module-level singleton (``server.experiential``,
``server.handoff_engine``, ``server.nape_daemon``) built from the live root at
import keeps writing there after a test sets SOVEREIGN_ROOT.

WHY IT IGNORES $HOME AND Path.home() TOO. Tests redirect the home directory as
well: they set HOME or patch Path.home() (seven sites in the suite when this was
written; the contract walker patches Path.home() for its whole fixture while it
walks every tool). A root read through either moves to the fake home for as long
as such a test runs, and that is exactly when a writer still bound to the real
store at import goes unrefused. So the account's home comes from the password
database, read on every call. Only a uid with no passwd entry (or a platform
with no pwd module) falls back to $HOME as it stood when this module was
imported: the same import-time binding tests/conftest.py gives its own
_LIVE_SOVEREIGN.

A SECOND GUARD LIVES BELOW (2026-12-02): the touch guard, an audit hook the
test suites install at their conftest import, which fails a test that READS or
writes anything under the live root, and redirect_home_for_tests, which points
HOME at a folder made for the run before any module binds a path at import.
The same hook's network half (2026-12-02) fails a test that
connects to a live service port or to any address that is not loopback.

Moved here from ``handoff._refuse_live_store_during_tests``, written
2026-08-01 to guard the handoff store alone after two test fixtures
(tests/test_resume_in_context.py and tests/test_nape_autohook.py
``_isolated_server``) had, through the stale ``server.handoff_engine``
singleton, respectively consumed 249 of 251 real handoffs and written 51
"healthy probe" records into ~/.sovereign/handoffs/. The containment test is the same one,
widened from ~/.sovereign/handoffs to the whole ~/.sovereign tree (design
T0.1).
"""

from __future__ import annotations

import ipaddress as _ipaddress
import os
import sys as _sys
import threading as _threading
from pathlib import Path

try:
    import pwd
except ImportError:  # not a POSIX platform: _account_home() falls back
    pwd = None

# $HOME as it stood when this module was first imported, before any test could
# move it. Read only when the password database has no entry for this account.
_HOME_AT_IMPORT = Path(os.path.expanduser("~"))


class LiveStoreWriteRefused(RuntimeError):
    """A write aimed at the live ~/.sovereign tree from inside a pytest run.

    A RuntimeError, as the handoff guard it replaces raised, and deliberately
    NOT an AssertionError: conftest's own containment guards raise that, and
    the two stay distinguishable in a failure.
    """

    def __init__(self, path: Path, store: str, test_id: str) -> None:
        self.path = path
        self.store = store
        self.test_id = test_id
        super().__init__(
            f"Refusing to write to the live Sovereign Stack store {store!r} from inside "
            f"a pytest run ({test_id}): {path} resolves inside the live root "
            "(~/.sovereign). Root the writer at tmp_path or the tmp_sovereign_root "
            "fixture. A module-level singleton built from the live root at import "
            "(server.experiential, server.handoff_engine, server.nape_daemon) does not "
            "move when a test sets SOVEREIGN_ROOT afterwards: rebind the singleton itself "
            "to an instance rooted at a tmp path."
        )


def _account_home() -> Path:
    """This account's home directory, from the password database, never from $HOME.

    Falls back to ``_HOME_AT_IMPORT`` only when the database cannot answer: a uid
    with no passwd entry (some containers), an empty home field, or no pwd module.
    """
    if pwd is not None:
        try:
            home = pwd.getpwuid(os.getuid()).pw_dir
        except KeyError:
            home = ""
        if home:
            return Path(home)
    return _HOME_AT_IMPORT


def live_root() -> Path:
    """The operator's live store root, resolved on every call.

    The account's home plus ``.sovereign``. The home is read from the password
    database, so a test that sets HOME or patches Path.home() does not move it,
    and SOVEREIGN_ROOT is never consulted (see the module docstring for both).
    A module-level function so a test can repoint it at a tmp root to prove a
    funnel refuses.
    """
    return (_account_home() / ".sovereign").resolve()


def refuse_if_test_targets_live(path: Path | str, *, store: str) -> None:
    """Raise LiveStoreWriteRefused when a pytest run aims a write at the live root.

    Refuses only while ``PYTEST_CURRENT_TEST`` is set (pytest sets it for every
    test's setup, call and teardown) AND ``path`` resolves equal to, under, or
    above the live root, or a suite's registered stand-in for it (_SUITE_ROOTS,
    below: since 2026-12-02 the suites point HOME at a folder of their own). Both sides are resolved, so a symlink is judged by
    where it lands, not how it is spelled. ``store`` names the store in the
    refusal (e.g. "chronicle/insights").
    """
    test_id = os.environ.get("PYTEST_CURRENT_TEST")
    if not test_id:
        return
    target = Path(path)
    try:
        resolved = target.resolve()
    except (OSError, RuntimeError):  # a symlink loop: judge the spelled path
        resolved = Path(os.path.abspath(target))
    for root in (Path(live_root()).resolve(), *_SUITE_ROOTS):
        if resolved == root or root in resolved.parents or resolved in root.parents:
            raise LiveStoreWriteRefused(target, store, test_id)


# The test suites' stand-ins for the live root (see redirect_home_for_tests):
# the .sovereign under the HOME a suite made for its run. Every module that
# binds Path.home() / ".sovereign" at import lands there, so this guard refuses
# it exactly as it refused the real root when the two were one folder. Fixed
# when registered, never read from HOME per call (the reason live_root() is not).
_SUITE_ROOTS: list[Path] = []


# ── THE TOUCH GUARD: no test reads OR writes under the live root ─────────────
#
# The write funnels above refuse a write from inside pytest; they say nothing of
# a READ, and a read decides tests as surely as a write corrupts the record: a
# test that reads the owner's live seat registry, protected list or chronicle
# passes or fails by what his machine holds this hour (two such tests went red
# without a commit before this existed). Plan 2 of October asked for a read
# guard (Task 19); this is it, for both suites (tests/conftest.py and
# bridge/conftest.py install it at their own import, before collection).
#
# HOW. One audit hook (sys.addaudithook) sees every open, directory listing,
# directory creation, rename, removal, mode change, copy and sqlite connect the
# interpreter makes, wherever it is called from, so no module has to be taught
# about it. While installed, an event whose path lies under the live root is a
# TOUCH: it is recorded, and LiveStoreTouched is raised at once. The suites'
# autouse fixture fails the test at teardown on any touch recorded during it,
# so a touch inside a broad ``except Exception`` still fails, by test name.
#
# THE LIVE ROOT IS FIXED AT INSTALL, from the password database (the same home
# live_root() uses), and never re-read: tests repoint live_root() at tmp roots
# to prove the write funnels refuse, and the hook must not follow them.
#
# NAMED LIMITS. (1) A child process is not watched: the hook lives in this
# interpreter only. (2) A path is judged as it is spelled after making it
# absolute (no symlinks are resolved per event, which would cost a syscall on
# every open in the suite): a symlink elsewhere that points INTO the live root
# is not seen. (3) A stat, exists() or is_dir() raises no audit event and is not
# a touch; reading a file's bytes, listing a folder or writing is.

# Audit events that touch a path, and the argument positions holding a path.
# Names from the CPython audit events table; os.replace raises "os.rename".
_TOUCH_EVENTS: dict[str, tuple[int, ...]] = {
    "open": (0,),
    "os.listdir": (0,),
    "os.scandir": (0,),
    "os.mkdir": (0,),
    "os.rename": (0, 1),
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.chmod": (0,),
    "os.chown": (0,),
    "os.link": (0, 1),
    "os.symlink": (0, 1),
    "os.truncate": (0,),
    "os.utime": (0,),
    "os.chdir": (0,),
    "shutil.copyfile": (0, 1),
    "shutil.copytree": (0, 1),
    "shutil.rmtree": (0,),
    "shutil.move": (0, 1),
    "sqlite3.connect": (0,),
}


# ── THE NETWORK HALF (2026-12-02): no test reaches a live service ─────────────
#
# The same hook also judges every socket the interpreter opens. A test, a
# fixture, a module default or a background thread that connects or sends to
# one of LIVE_SERVICE_PORTS on any host, or to any host that is not loopback,
# or looks up a name that is not loopback, is refused BEFORE the system call,
# recorded, and failed at its teardown like a touch. A test's own server on a
# spare loopback port, and every AF_UNIX socket outside the live root, are
# untouched. Found by the port survey (scripts/port_survey): the console's
# background watcher, started by the first test that built a console server,
# probed the live SSE server, the live bridge and the public heartbeat every
# two seconds for the rest of a Stack run.
#
# NAMED LIMITS of this half. (1) As for files, a child process is not watched:
# the survey found the bridge app's clock probe running sntp against a public
# time server, which bridge/conftest.py now switches off; a child that reaches
# the network can only be found by a survey like that one. (2) A socket opened
# by C code that does not go through Python's socket module raises no audit
# event. (3) The bridge suite's own _no_inet_sockets refuses every TCP connect
# before this hook sees it; this half is its backstop at collection and for
# tests marked allow_inet. (4) connect((NAME, port)) resolves the name inside
# CPython BEFORE the connect's audit event fires: the connect is refused, but
# that one lookup has already been asked of the resolver (measured
# 2026-12-02 with made-up names). A lookup through socket.getaddrinfo, as
# HTTP clients make, is refused before it is asked.
#
# LIVE_SERVICE_PORTS: set for the test guard's build of 2026-12-02, from the
# services a test must never reach: 8100 the REST bridge, 3434 the Stack's SSE
# server, 3435 the console (each this code's own default port), and 8095 a
# local service the suite must never call (the guardian tests already name
# it). Reaching one
# is refused and fails the test, naming the test and the address. Another
# house's services on other ports are still refused whenever they are not on
# loopback; a loopback service on another port is indistinguishable from a
# test's own server and is the limit of this list.
LIVE_SERVICE_PORTS: frozenset[int] = frozenset({8100, 3434, 3435, 8095})

# EVERY audit event the interpreter's socket module raises with an address or a
# host in it, read from the _socket extension of the Python 3.12.12 these suites
# run on (a fix of 2026-12-02), and what this half does with each:
#   connect (also raised by connect_ex), sendto, sendmsg: an (host, port)
#     address is judged (live port, or not loopback: refused); a PATH address
#     (AF_UNIX) is judged by the file half.
#   bind: a server's OWN address, so an (host, port) is never refused (a test's
#     own server, on any port it can get); a PATH is judged by the file half,
#     because binding there makes a socket file under the record.
#   getaddrinfo, gethostbyname (also raised by gethostbyname_ex): a forward
#     lookup; a name that is not a loopback name is refused, a literal passes
#     (it is judged when it is connected to).
#   gethostbyaddr, getnameinfo: a reverse (or forward) lookup; refused unless the
#     host is loopback.
# Not judged, because they carry no address: socket.__new__, gethostname,
# sethostname, getservbyname, getservbyport (the local services table).
_ADDRESS_EVENTS = frozenset({"socket.connect", "socket.sendto", "socket.sendmsg", "socket.bind"})
_FORWARD_LOOKUPS = frozenset({"socket.getaddrinfo", "socket.gethostbyname"})
_NET_EVENTS = _ADDRESS_EVENTS | _FORWARD_LOOKUPS | {"socket.gethostbyaddr", "socket.getnameinfo"}
_LOOPBACK_NAMES = frozenset({"localhost", "localhost.", "ip6-localhost"})


def _host_text(host) -> str | None:
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    if not isinstance(host, str):
        return None
    return host.strip().lower()


def _ip_literal(text: str) -> _ipaddress.IPv4Address | _ipaddress.IPv6Address | None:
    """The address a host text spells as an IP LITERAL, or None for a name."""
    bare = text[1:-1] if text.startswith("[") and text.endswith("]") else text
    try:
        return _ipaddress.ip_address(bare.split("%", 1)[0])
    except ValueError:
        return None


def _is_loopback(host) -> bool:
    """True only for one of the loopback NAMES, or an IP address LITERAL that is
    a loopback address (an IPv4-mapped IPv6 literal judged by its IPv4 half).
    A name and an address are judged separately: "127.x.example" is a name, not
    a loopback address, and every name but the loopback names counts as off
    this machine. Names are judged as spelled, never resolved. The unspecified
    address (0.0.0.0, ::) is not loopback."""
    text = _host_text(host)
    if text is None:
        return False
    if text in _LOOPBACK_NAMES:
        return True
    ip = _ip_literal(text)
    if ip is None:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


class LiveServiceConnectRefused(ConnectionRefusedError):
    """A test (or collection) tried to reach a live service or the network.

    An OSError (ConnectionRefusedError), unlike LiveStoreTouched, ON PURPOSE:
    the code under test then degrades exactly as it does when the service is
    down, instead of crashing on an exception no production path expects, and
    the record taken before the raise still fails the test at its teardown,
    so a broad ``except OSError`` cannot hide the attempt.
    """

    def __init__(self, where: str, event: str, target: str, reason: str) -> None:
        self.where = where
        self.event = event
        self.target = target
        super().__init__(
            f"THE TEST SUITE TRIED TO REACH THE NETWORK: {where} made {event!r} to "
            f"{target}, {reason}. No test may reach a live service (ports "
            f"{', '.join(str(p) for p in sorted(LIVE_SERVICE_PORTS))} on any host) or "
            "any address that is not loopback. Start a server of the test's own on "
            "port 0, or stub the call."
        )


class LiveStoreTouched(RuntimeError):
    """A test (or test collection) read or wrote under the live record's root.

    A RuntimeError, like LiveStoreWriteRefused, and not an OSError: code that
    treats an unreadable file as absent (``except OSError``) must not swallow it
    and read on as if the store were empty.
    """

    def __init__(self, where: str, event: str, path: str) -> None:
        self.where = where
        self.event = event
        self.path = path
        super().__init__(
            f"THE TEST SUITE TOUCHED THE LIVE RECORD: {where} made {event!r} on "
            f"{path}, which is under the live root. No test may read or write the "
            "owner's own record. Root the code at tmp_path or the tmp_sovereign_root "
            "fixture; a module that bound its path at import needs that binding "
            "rebound, or its root read when called."
        )


class _TouchGuard:
    def __init__(self) -> None:
        self.installed = False
        self.root = ""  # the live root as a normalised absolute string
        self.phase = "collection"  # what runs when no test does
        self.raise_on_touch = True
        self.touches: list[tuple[str, str, str]] = []  # (where, event, path)
        # (where, event, target, reason, thread): the network half's refusals.
        # `where` is the exact test id (or phase); the thread note is apart.
        self.net: list[tuple[str, str, str, str, str]] = []
        self._local = _threading.local()


_GUARD = _TouchGuard()


def _as_text(value) -> str | None:
    if isinstance(value, int) or value is None:
        return None  # a file descriptor or "the current folder": no path
    try:
        text = os.fsdecode(value)
    except TypeError:
        return None
    if not text:
        return None
    if not os.path.isabs(text):
        text = os.path.join(os.getcwd(), text)
    return os.path.normpath(text)


def _under_root(text: str) -> bool:
    root = _GUARD.root
    return text == root or text.startswith(root + os.sep)


def _where() -> str:
    return os.environ.get("PYTEST_CURRENT_TEST") or _GUARD.phase


def _thread_note() -> str:
    thread = _threading.current_thread()
    return "" if thread is _threading.main_thread() else f" [thread {thread.name}]"


def _net_refusal(event: str, args: tuple) -> tuple[str, str] | None:
    """(target, reason) when this socket event must be refused, else None."""
    if event in _FORWARD_LOOKUPS:
        host = args[0] if args else None
        if host is None or _is_loopback(host):
            return None
        text = _host_text(host)
        if text is not None and _ip_literal(text) is not None:
            return None  # an address literal: judged when it is connected to
        port = args[1] if len(args) > 1 else None
        return f"{host!s}:{port}", "a name lookup of a host that is not loopback"
    if event == "socket.gethostbyaddr":
        host = args[0] if args else None
        if _is_loopback(host):
            return None
        return f"{host!s}", "a host lookup of an address or name that is not loopback"
    if event == "socket.getnameinfo":
        sockaddr = args[0] if args else None
        host = sockaddr[0] if isinstance(sockaddr, tuple) and sockaddr else sockaddr
        if _is_loopback(host):
            return None
        return f"{host!s}", "a reverse lookup of an address that is not loopback"
    if event == "socket.bind":
        return None  # a server's own address (see _ADDRESS_EVENTS above)
    address = args[1] if len(args) > 1 else None
    if not isinstance(address, tuple) or len(address) < 2:
        return None  # not an (host, port) address: see the path branch in _audit_net
    host, port = address[0], address[1]
    if port in LIVE_SERVICE_PORTS:
        return f"{host}:{port}", "a live service port"
    if not _is_loopback(host):
        return f"{host}:{port}", "an address that is not loopback"
    return None


def _audit_net(event: str, args: tuple) -> None:
    local = _GUARD._local
    # Its OWN re-entry flag, set only while this half records: a connect made
    # while the file half is recording is still judged.
    if getattr(local, "net_busy", False):
        return
    # A socket address that is a PATH (an AF_UNIX socket: the seats' socket lives
    # under the live root), whichever call carries it (connect, connect_ex,
    # sendto, sendmsg, bind), is judged by the file half, like an open.
    address = args[1] if len(args) > 1 else None
    if event in _ADDRESS_EVENTS and isinstance(address, (str, bytes, bytearray, os.PathLike)):
        _audit("open", (bytes(address) if isinstance(address, bytearray) else address,))
        return
    refusal = _net_refusal(event, args)
    if refusal is None:
        return
    target, reason = refusal
    # Deliberately NOT honouring exempt_from_touch_guard: that exemption is for
    # the suites' own measurement of live FILE sizes; nothing measures a socket.
    local.net_busy = True
    try:
        where, thread = _where(), _thread_note()
        _GUARD.net.append((where, event, target, reason, thread))
        raise LiveServiceConnectRefused(where + thread, event, target, reason)
    finally:
        local.net_busy = False


def _audit(event: str, args: tuple) -> None:
    if event in _NET_EVENTS:
        _audit_net(event, args)
        return
    positions = _TOUCH_EVENTS.get(event)
    if positions is None:
        return
    local = _GUARD._local
    if getattr(local, "exempt", 0) or getattr(local, "busy", False):
        return
    local.busy = True
    try:
        for i in positions:
            if i >= len(args):
                continue
            text = _as_text(args[i])
            if text is None or not _under_root(text):
                continue
            where = _where()
            _GUARD.touches.append((where, event, text))
            if _GUARD.raise_on_touch:
                raise LiveStoreTouched(where, event, text)
    finally:
        local.busy = False


def install_touch_guard(*, raise_on_touch: bool = True) -> None:
    """Install the audit hook once per process (an audit hook cannot be removed).

    ``raise_on_touch=False`` records without raising: for listing every test that
    trips the guard in one run. The suites still fail each such test at teardown.
    """
    _GUARD.raise_on_touch = raise_on_touch
    if _GUARD.installed:
        return
    _GUARD.root = os.path.normpath(str(_account_home() / ".sovereign"))
    resolved = os.path.normpath(str(Path(_GUARD.root).resolve()))
    if resolved != _GUARD.root:
        # The live root is itself a link: judge the place it lands. A path
        # spelled through the link is then the named limit (2) above.
        _GUARD.root = resolved
    _sys.addaudithook(_audit)
    _GUARD.installed = True


def touch_guard_root() -> str:
    """The live root the guard judges against (empty until installed)."""
    return _GUARD.root


def set_touch_phase(phase: str) -> None:
    """Name what is running when no test is (e.g. "collecting tests/x.py")."""
    _GUARD.phase = phase


def network_guard_armed() -> bool:
    """True once the hook is installed: its network half judges every socket."""
    return _GUARD.installed


def take_network_refusals(
    where: str | None = None,
) -> list[tuple[str, str, str, str, str]]:
    """Remove and return the recorded network refusals: all, or exactly those
    made while ``where`` (a test id as PYTEST_CURRENT_TEST spells it, or a
    phase) was running. Matched whole, never by prefix: test ``t`` must not
    take the refusals of ``t_more``. Each is (where, event, target, reason,
    thread note)."""
    if where is None:
        out, _GUARD.net[:] = list(_GUARD.net), []
        return out
    out = [r for r in _GUARD.net if r[0] == where]
    _GUARD.net[:] = [r for r in _GUARD.net if r[0] != where]
    return out


def network_report(refusals: list[tuple[str, str, str, str, str]]) -> str:
    """A plain failure message: who tried to reach what, one line per target."""
    lines = []
    seen = set()
    for where, event, target, reason, thread in refusals:
        if (where, thread, event, target) in seen:
            continue
        seen.add((where, thread, event, target))
        lines.append(f"  {where}{thread}: {event} {target} ({reason})")
    return (
        "THIS TEST TRIED TO REACH THE NETWORK (a live service port, or an address "
        "that is not loopback; refused before it left the process):\n" + "\n".join(lines)
    )


def take_touches(where: str | None = None) -> list[tuple[str, str, str]]:
    """Remove and return the recorded touches (all, or those made by ``where``)."""
    if where is None:
        out, _GUARD.touches[:] = list(_GUARD.touches), []
        return out
    out = [t for t in _GUARD.touches if t[0] == where]
    _GUARD.touches[:] = [t for t in _GUARD.touches if t[0] != where]
    return out


class exempt_from_touch_guard:
    """Context manager for the suites' OWN live-store instruments (the audit-chain
    tripwire measures live file sizes by design). Per thread, re-entrant."""

    def __enter__(self):
        local = _GUARD._local
        local.exempt = getattr(local, "exempt", 0) + 1
        return self

    def __exit__(self, *exc):
        _GUARD._local.exempt -= 1
        return False


def touch_report(touches: list[tuple[str, str, str]]) -> str:
    """A plain failure message: who touched what, one line per path."""
    lines = []
    seen = set()
    for where, event, path in touches:
        key = (where, event, path)
        if key in seen:
            continue
        seen.add(key)
        lines.append(f"  {where}: {event} {path}")
    return f"THIS TEST TOUCHED THE LIVE RECORD (read or write under {_GUARD.root}):\n" + "\n".join(
        lines
    )


# ── The suites' side: one call each from their conftest hooks ────────────────

_UNATTRIBUTED: list[tuple[str, str, str]] = []
_UNATTRIBUTED_NET: list[tuple[str, str, str, str, str]] = []


def begin_test() -> None:
    """At a test's setup: touches and network refusals recorded since the last
    test belong to no test (collection, a stray thread); keep them for the
    session's end."""
    _UNATTRIBUTED.extend(take_touches())
    _UNATTRIBUTED_NET.extend(take_network_refusals())


def end_test() -> str | None:
    """At a test's teardown: the failure message for this test's touches and
    network refusals, or None."""
    mine = take_touches()
    net = take_network_refusals()
    parts = ([touch_report(mine)] if mine else []) + ([network_report(net)] if net else [])
    return "\n".join(parts) if parts else None


def session_report() -> str | None:
    """At the session's end: the touches and network refusals no test owns, or None."""
    _UNATTRIBUTED.extend(take_touches())
    _UNATTRIBUTED_NET.extend(take_network_refusals())
    parts = []
    if _UNATTRIBUTED:
        parts.append(
            touch_report(_UNATTRIBUTED).replace("THIS TEST TOUCHED", "THE SUITE TOUCHED", 1)
        )
    if _UNATTRIBUTED_NET:
        parts.append(
            network_report(_UNATTRIBUTED_NET).replace("THIS TEST TRIED", "THE SUITE TRIED", 1)
        )
    _UNATTRIBUTED.clear()
    _UNATTRIBUTED_NET.clear()
    return "\n".join(parts) if parts else None


def redirect_home_for_tests(suite_home: Path) -> None:
    """Point HOME at ``suite_home`` and drop SOVEREIGN_* variables that name the
    live root, so every module that binds ``Path.home() / ".sovereign"`` (or
    SOVEREIGN_ROOT) AT IMPORT binds a folder made for the test run instead.

    Called by the suites' conftest at its own import, before any test module is
    collected. The live root itself is still known to this module (and to the
    touch guard) from the password database, which HOME does not move.
    """
    live = os.path.normpath(str((_account_home() / ".sovereign").resolve()))
    for key in [k for k in os.environ if k.startswith("SOVEREIGN_")]:
        value = os.environ.get(key) or ""
        if not value:
            continue
        try:
            text = os.path.normpath(str(Path(value).expanduser().resolve()))
        except (OSError, RuntimeError):
            continue
        if text == live or text.startswith(live + os.sep):
            del os.environ[key]
    os.environ["HOME"] = str(suite_home)
    stand_in = (Path(suite_home) / ".sovereign").resolve()
    if stand_in not in _SUITE_ROOTS:
        _SUITE_ROOTS.append(stand_in)
