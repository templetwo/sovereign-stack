"""Suite-wide isolation from Anthony's live credentials and from the network.

Codex review 2026-09-06, F6: *"the suite is not isolated from live
credentials/upstream by default."* The review instrumented ONE test
(`test_the_field_is_on_the_heartbeat_at_all`), watched it pass, and recorded
**one intercepted read of `~/.config/sovereign-bridge.env` and two attempted
connections to 127.0.0.1:3434** while it did. The test was green and the
environment was not isolated; only the reviewer's sandbox stopped the
connections from landing. That is the shape this house calls a fail-open on the
instrument: the suite reported a clean result about a condition it was not
measuring.

⚠ WHY THIS IS A ROOT `conftest.py` AND WHY HALF OF IT IS NOT A FIXTURE.

`bridge.py` reads the credential file at **import**, and a test module imports
bridge at **collection** — before any fixture, including an autouse one, has
ever run. So no fixture can close that read. The credential redirect below is
therefore executed at conftest MODULE scope, which pytest evaluates before it
collects a single test, and it works by pointing `SOVEREIGN_BRIDGE_ENV_FILE`
(the seam added to bridge.py / bridge_config.py / watchman_sweep.py in the same
commit) at a synthetic file. Nothing here decrypts, copies, prints or reads the
real file; the suite simply never opens it.

Root rather than `tests/` because `watchman/tests/` needs the same guarantee and
`watchman_sweep.load_bridge_token()` reads the same path.

THE FOUR GUARANTEES, and the honest bound on the last:

  1. ZERO reads of `~/.config/sovereign-bridge.env`. The path is never resolved.
  2. ZERO upstream MCP traffic. The block is on `bridge.sse_client`, the ONE
     transport both `call_mcp_tool` and `_list_tools_raw` open — not on those
     two functions. Blocking the functions was the first draft and it was
     wrong: `tests/test_p1_envelope.py` calls `call_mcp_tool` deliberately with
     its own fake transport to prove the isError fail-closed gate, and a
     fixture that replaced the function under test would have deleted that
     proof while the suite went green. Blocking the transport leaves every
     real code path intact and only removes the socket. A test that installs
     its own `sse_client` overrides this, which is the intended order.
  3. ZERO writes to a live store. `bridge._IDEM_PATH`, `bridge.COMMS_DIR`,
     `bridge.LEGACY_LEDGER_FILE` and `session_tokens.DB_PATH` are module-level
     constants pointing into `~/.sovereign`, and only the tests that already
     knew redirected them. See `_no_live_stores` for how that was found.
  4. ZERO TCP/UDP connect attempts. AF_UNIX connects are ALLOWED and that is
     not a loophole being smuggled past: `tests/test_seat_socket.py` exists to
     exercise a Unix-domain socket, and every path it opens is a pytest
     `tmp_path` the test created. "Zero connection attempts" is therefore true
     of the internet and false of the filesystem, and the isolation instrument
     (`tests/isolation_audit.py`) reports the two counts SEPARATELY rather than
     summing them into a reassuring zero.
  5. `SOVEREIGN_ROOT` IS REDIRECTED TO A TMP DIR FOR EVERY TEST. Added
     2026-09-06. Guarantee 3 closed the WRITE side and left the read side open,
     and a read decides tests too: `seat_identity.sovereign_root()` resolves
     `SOVEREIGN_ROOT` fresh per call and falls back to `~/.sovereign`, so any
     test that did not set it consulted the LIVE seat registry. See
     `_no_live_sovereign_root` for the failure that found it.

     ⚠ AND THIS IS NOT "ZERO READS OF THE LIVE STORE" — THE HEADING SAYS WHAT
     THE FIXTURE DOES, NOT WHAT ONE MIGHT WISH IT DID. An env-var redirect
     reaches only the code that resolves through `sovereign_root()` /
     `provenance.default_sovereign_root()`. It does NOT reach:
       * a test that spells `Path.home() / ".sovereign"` itself —
         `tests/test_heartbeat_aperture.py` did, which is why it had to be
         rewritten rather than merely redirected;
       * `sovereign_stack.gate_census`, which every `GET /api/heartbeat` in
         this suite calls, and which reaches Anthony's live store through
         `clients/bridge_core` (measured 2026-09-06: ~696 live opens per
         heartbeat request, 41,064 across one full run — read-only, no verdict
         in this suite depends on them today, and the resolution lives in
         sovereign-stack, not here).
     Writing "zero reads" here would be the shape guarantees 1-4 exist to
     prevent: a surface claiming completeness it does not have.
     `tests/isolation_audit.py` therefore COUNTS opens under the live root and
     prints the number as its own field rather than asserting an absolute
     nobody measured.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
from pathlib import Path

import pytest

# ── 1. The credential redirect. MODULE SCOPE, BEFORE COLLECTION. ────────────
_SYNTHETIC_ENV_DIR = Path(tempfile.mkdtemp(prefix="sovereign-bridge-test-env-"))
_SYNTHETIC_ENV_FILE = _SYNTHETIC_ENV_DIR / "sovereign-bridge.env"
_SYNTHETIC_ENV_FILE.write_text(
    # Deliberately worthless, and deliberately SHAPED like the real thing so a
    # code path that parses the file is still exercised. A bridge running on
    # this token can authenticate nothing.
    "BRIDGE_TOKEN=synthetic-test-token-not-a-credential\n"
    "ARRIVAL_GATE_ENABLED=0\n"
)
os.environ["SOVEREIGN_BRIDGE_ENV_FILE"] = str(_SYNTHETIC_ENV_FILE)


# ── 1b. NO TEST READS OR WRITES THE LIVE RECORD (housekeeping build, 2026-12-02)
#
# The same two halves as the Stack suite's tests/conftest.py (read the block
# there for the reasons): HOME points at a folder made for this run, and any
# SOVEREIGN_* variable naming the live root is dropped, BEFORE `bridge`,
# `session_tokens`, `watchman_sweep` or a connector is imported, so every
# `Path.home() / ".sovereign"` bound at import lands in the run's own folder;
# then an audit hook fails any test, or any module's collection, that opens,
# lists, makes, renames, removes or chmods a path under the live root, naming
# the test and the path. This closes the half guarantee 5 above names as open
# ("NOT zero reads of the live store"). The live root comes from the password
# database, which HOME does not move. SOVEREIGN_TEST_TOUCH_GUARD=report records
# without raising, to list every offender in one run; each still fails.
import atexit as _atexit  # noqa: E402
import shutil as _shutil  # noqa: E402

from sovereign_stack import live_store_guard as _lsg  # noqa: E402

# The watchman's redactor runs code from the t2helix checkout, which lives in
# the home folder and is CODE, not the record: keep it where it is before HOME
# moves (an explicit T2HELIX_ROOT wins). Without it the watchman suites read a
# missing redactor and every sanitized path reports "sanitizer-failed".
os.environ.setdefault("T2HELIX_ROOT", str(Path.home() / "t2helix"))
_SUITE_HOME = Path(tempfile.mkdtemp(prefix="sovereign-bridge-suite-home-"))
_atexit.register(_shutil.rmtree, _SUITE_HOME, ignore_errors=True)
_lsg.redirect_home_for_tests(_SUITE_HOME)
_lsg.install_touch_guard(raise_on_touch=os.environ.get("SOVEREIGN_TEST_TOUCH_GUARD") != "report")


@pytest.fixture(autouse=True)
def _no_test_touches_the_live_record():
    """Defined first, so it is set up first and torn down last."""
    _lsg.begin_test()
    yield
    message = _lsg.end_test()
    if message:
        pytest.fail(message, pytrace=False)


def pytest_collectstart(collector):
    _lsg.set_touch_phase(f"collecting {collector.nodeid or collector.path}")


def pytest_collection_finish(session):
    _lsg.set_touch_phase("between tests")


def pytest_sessionfinish(session, exitstatus):
    message = _lsg.session_report()
    if message:
        session.config.get_terminal_writer().line("\n" + message, red=True)
        if session.exitstatus == 0:
            session.exitstatus = 1

# The repo root, so `import bridge` resolves to THIS tree from any suite dir.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# THE STACK PACKAGE IS BOUND HERE, BEFORE ANY TEST IMPORTS `bridge` (added
# 2026-12-01, the door-gives-time build). `bridge` puts the live checkout's
# `src` at the FRONT of sys.path when it is imported, so a run that names a
# stack tree on PYTHONPATH (a worktree under review) silently tested the live
# checkout instead, and a bridge change that calls a NEW stack function could
# only ever see that function missing. Importing the package first lets the
# interpreter's own path decide; when nothing names a tree, the installed
# stack package is the one bound, as before.
try:
    import sovereign_stack  # noqa: E402,F401
except ImportError:  # a bridge checkout with no stack beside it
    pass

# ── NO TEST READS THE REAL OWNER SETTINGS (owner-everywhere build, 2026-12-01) ─
# The same isolation as the Stack suite's tests/conftest.py, applied here at
# conftest import, BEFORE `bridge`, `seat_identity` or a client is imported,
# so texts built once at import (manifests, tool descriptions, the gate texts)
# are built from an empty root too. A SOVEREIGN_ROOT a test sets (including
# `_no_live_sovereign_root` below) is honoured; an unset one, or one equal to a
# live root (inherited from the shell, ~/.sovereign by HOME or by the password
# database), resolves to an empty folder made for this run. The four owner
# environment overrides are removed; a test that wants an owner sets one.
import pwd as _pwd  # noqa: E402

try:
    from sovereign_stack import owner as _owner_mod  # noqa: E402
except ImportError:  # no stack beside the bridge: the bridge reads neutral words
    _owner_mod = None


def _owner_live_roots() -> set:
    found = set()
    for candidate in (
        os.environ.get("SOVEREIGN_ROOT"),
        os.path.expanduser("~/.sovereign"),
        os.path.join(_pwd.getpwuid(os.getuid()).pw_dir, ".sovereign"),
    ):
        if candidate:
            try:
                found.add(Path(candidate).resolve())
            except OSError:
                found.add(Path(candidate))
    return found


_OWNER_LIVE_ROOTS = _owner_live_roots()
_OWNER_EMPTY_ROOT = Path(tempfile.mkdtemp(prefix="sovereign-owner-isolation-"))
_OWNER_ENV = (
    "SOVEREIGN_OWNER_NAME",
    "SOVEREIGN_HOUSE_NAME",
    "SOVEREIGN_OWNER_PRONOUNS",
    "SOVEREIGN_HOUSE_URL",
)


def _isolated_owner_root() -> Path:
    env = os.environ.get("SOVEREIGN_ROOT")
    if env:
        try:
            resolved = Path(env).resolve()
        except OSError:
            resolved = Path(env)
        if resolved not in _OWNER_LIVE_ROOTS:
            return Path(env)
    return _OWNER_EMPTY_ROOT


if _owner_mod is not None:
    _owner_mod._root = _isolated_owner_root
for _key in _OWNER_ENV:
    os.environ.pop(_key, None)


@pytest.fixture(autouse=True)
def _no_real_owner_settings(monkeypatch):
    """Every test starts with the isolated resolver and no owner overrides; a
    test's own setenv or owner.json under its own root still wins."""
    if _owner_mod is not None:
        monkeypatch.setattr(_owner_mod, "_root", _isolated_owner_root)
    for key in _OWNER_ENV:
        monkeypatch.delenv(key, raising=False)


import seat_identity  # noqa: E402  (must follow the sys.path insert above)

# ⚠ THE PINNED SURFACE LIVES IN suite_support.py, NOT HERE, FOR ONE REASON:
# watchman/tests/ has its OWN conftest.py, so `from conftest import X` in a test
# module resolves to whichever conftest pytest imported last and dies at
# collection. A plain module has one name and one meaning.
from suite_support import PINNED_SURFACE  # noqa: E402


class UpstreamBlocked(RuntimeError):
    """A test reached for the live stack. Stub the seam; do not open a socket."""


@pytest.fixture(autouse=True)
def _no_live_upstream(monkeypatch):
    """Fail CLOSED on the upstream TRANSPORT, for every test, unless it stubs it.

    `call_mcp_tool` then returns its own `{"ok": False, failure_class:
    "egress"}` and `_list_tools_raw` raises, exactly as they do when the SSE
    server is down — so every caller's real degradation path is exercised
    instead of bypassed.

    `bridge` is looked up in `sys.modules` rather than imported: the watchman
    suite has no reason to pull in FastAPI, and an autouse fixture that forced
    the import would make every watchman test depend on the bridge's import
    side effects.
    """
    bridge = sys.modules.get("bridge")
    if bridge is None:
        return

    def _blocked_sse(url, headers=None, **kwargs):
        # ⚠ `**kwargs` IS LOAD-BEARING, NOT TIDINESS. `sse_client` takes
        # `httpx_client_factory`, `timeout`, `sse_read_timeout` and `auth`, and
        # the bridge now passes the first of those. A stub pinned to the old
        # two-argument signature raises TypeError instead of UpstreamBlocked —
        # which `call_mcp_tool` catches and classifies `stack` rather than
        # `egress`, so every "the SSE server is down" test would go green on a
        # degradation path it never exercised, and the block itself would be
        # reporting the wrong failure while looking like it worked.
        raise UpstreamBlocked(
            f"SSE connection to {url!r} blocked by conftest.py: the suite does "
            "not talk to the live stack. Install a fake transport in the test."
        )

    monkeypatch.setattr(bridge, "sse_client", _blocked_sse, raising=False)


@pytest.fixture(autouse=True)
def _no_clock_probe(monkeypatch):
    """The app's lifespan never runs its NTP clock probe in a test.

    Found by the port survey (scripts/port_survey, 2026-12-02):
    every test that enters the app's lifespan (TestClient as a context manager:
    test_approval_gate, test_public_base, test_owner_everywhere_bridge) started
    `_clock_probe_loop`, which runs `sntp` against a public time server, 34
    times in one bridge run. It is a CHILD process, so neither
    `_no_inet_sockets` nor the touch guard's network half can see it. Replaced
    with a no-op exactly as tests/test_served_predates_head.py already did for
    its own two tests; `bridge` is looked up in sys.modules for the reason
    `_no_live_upstream` gives.
    """
    bridge = sys.modules.get("bridge")
    if bridge is None:
        return

    async def _no_probe():
        return None

    monkeypatch.setattr(bridge, "_clock_probe_loop", _no_probe, raising=False)


@pytest.fixture(autouse=True)
def _no_live_stores(monkeypatch, tmp_path_factory):
    """Every module-level path that points at a LIVE store is redirected.

    ⚠ FOUND BY DOING IT. Writing `tests/test_seat_protected.py` put one
    synthetic idempotency entry into Anthony's real
    `~/.sovereign/bridge/idempotency.json`, because `bridge._IDEM_PATH` is a
    module-level constant and only the tests that already knew about it
    monkeypatched it. The entry was removed; the hole is closed here rather
    than in the one test that happened to expose it.

    This is the exact class SOP #12's closing bullet names: *"isolate EVERY
    write path a test can reach, not just the obvious store."* It fired in
    sovereign-stack in August (a token-DB test writing 14 real chronicle
    records) and it fired here. A per-test opt-in is not isolation — it is a
    convention, and a convention is only as good as the next author's memory.

    `st.DB_PATH` is redirected for the same reason: the session-token store is
    a live SQLite file at `~/.sovereign/bridge/session_tokens.db`.
    """
    root = tmp_path_factory.mktemp("live-store-isolation")
    bridge = sys.modules.get("bridge")
    if bridge is not None:
        monkeypatch.setattr(bridge, "_IDEM_PATH", root / "idempotency.json", raising=False)
        monkeypatch.setattr(bridge, "COMMS_DIR", root / "comms", raising=False)
        monkeypatch.setattr(
            bridge, "LEGACY_LEDGER_FILE", root / "legacy_callers.json", raising=False
        )
    session_tokens = sys.modules.get("session_tokens")
    if session_tokens is not None:
        monkeypatch.setattr(
            session_tokens, "DB_PATH", root / "session_tokens.db", raising=False
        )


@pytest.fixture(autouse=True)
def _no_live_sovereign_root(monkeypatch, tmp_path_factory):
    """`SOVEREIGN_ROOT` points at an empty tmp dir unless a test says otherwise.

    ⚠ FOUND BY A TEST THAT WENT RED WITHOUT A COMMIT.
    `tests/test_seat_socket.py::test_a_child_declaring_a_seat_its_environment_does_not_name_is_denied`
    passed on 2026-09-06 morning and failed the same afternoon on the same
    source. Nothing in this repo moved: Anthony added `grok-build-studio` to
    `~/.sovereign/hq/seats/registry.json` (mtime 15:15) and the test's own
    FALSIFIER — "the same stamp, declaring truthfully, stops on the NEXT
    condition instead" — stopped holding, because the next condition is
    `registry["seats"][seat_id]["enabled"]` and the live registry now says
    True. `resolve_seat` returned ok and `pytest.raises` saw no raise.

    That is the class SOP #12's closing bullet named after `a6f42cf`
    (sovereign-stack boot tests asserting against the live protected drawer)
    and `28592c7` (a token-DB test writing 14 real chronicle records): a suite
    deciding against Anthony's production state. Guarantee 3 closed the WRITE
    half of it here in the same release and left this half open, because
    `sovereign_root()` is a FUNCTION reading an env var rather than a
    module-level constant — so it was invisible to a fixture that redirects
    constants, and it is a read, so nothing was ever corrupted to give it away.

    Autouse and suite-wide for the reason `_no_live_stores` gives verbatim: a
    per-test opt-in is not isolation, it is a convention, and a convention is
    only as good as the next author's memory. Most tests here already set
    `SOVEREIGN_ROOT` themselves; their `monkeypatch.setenv` still wins, which
    is the intended order. What changes is the default for the ones that do
    not — an EMPTY directory, so an unset test gets "no registry" (the switch's
    documented off position) rather than whatever Anthony's machine happens to
    hold this hour.
    """
    monkeypatch.setenv(
        "SOVEREIGN_ROOT", str(tmp_path_factory.mktemp("sovereign-root-isolation"))
    )


@pytest.fixture(autouse=True)
def _no_inet_sockets(monkeypatch, request):
    """No test opens a TCP/UDP connection. AF_UNIX is untouched.

    Marker `@pytest.mark.allow_inet` opts a test out — nothing uses it today,
    and it exists so that the day something legitimately needs a socket the
    exemption is VISIBLE in the test rather than achieved by deleting this
    fixture.
    """
    if request.node.get_closest_marker("allow_inet"):
        return

    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def _guard(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            raise UpstreamBlocked(
                f"TCP connect to {address!r} blocked by conftest.py. The suite "
                "must not reach the live bridge, the live SSE server, or "
                "anything else off this process."
            )

    def _connect(self, address):
        _guard(self, address)
        return real_connect(self, address)

    def _connect_ex(self, address):
        _guard(self, address)
        return real_connect_ex(self, address)

    monkeypatch.setattr(socket.socket, "connect", _connect)
    monkeypatch.setattr(socket.socket, "connect_ex", _connect_ex)


@pytest.fixture(autouse=True)
def surface(monkeypatch):
    """EVERY test in EVERY suite decides against PINNED_SURFACE.

    ⚠ AUTOUSE, AND SUITE-WIDE, BECAUSE THE ALTERNATIVE IS AMBIENT. Left
    unpinned, `published_surface()` resolves whatever stack tree happens to be
    importable on the machine running pytest — which on this one is the LIVE
    checkout, a tree that has no `RETIRED_TOOLS` at all. Three suites would
    then have verdicts that move when somebody deploys the stack, which is the
    exact failure `tests/test_heartbeat_signals.py`'s own docstring warns
    about: red today, green after an unrelated merge, for reasons unrelated to
    the code under test.

    The RESOLUTION logic itself is not stubbed away — it has its own tests in
    `tests/test_seat_surface.py`, which reset the cache and drive both routes
    deliberately.
    """
    seat_identity.reset_published_cache()

    async def _pinned(fetch=None):
        return PINNED_SURFACE

    monkeypatch.setattr(seat_identity, "published_surface", _pinned)
    # THE CALLER-IDENTITY ADVERTISEMENT IS THE SAME KIND OF AMBIENT STATE and
    # gets the same treatment: it is a 60-second module-level cache, so one
    # test's stubbed heartbeat would otherwise decide the next test's
    # signal_ack. Cleared on both sides, so neither ordering nor timing can
    # carry an answer between tests.
    seat_identity.reset_caller_channel_cache()
    yield PINNED_SURFACE
    seat_identity.reset_published_cache()
    seat_identity.reset_caller_channel_cache()



def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "allow_inet: this test may open a TCP/UDP socket (see conftest._no_inet_sockets)",
    )
