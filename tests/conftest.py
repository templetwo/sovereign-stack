"""
Shared pytest fixtures for the sovereign-stack test suite.

Available fixtures
------------------

tmp_sovereign_root(monkeypatch, tmp_path)
    Yields a Path that mirrors the ~/.sovereign/ directory layout.
    Sets the SOVEREIGN_ROOT environment variable to that path so any
    code that reads ``os.environ["SOVEREIGN_ROOT"]`` picks up the sandbox
    automatically.  The fixture name is deliberately distinct from the
    per-file ``tmp_sovereign`` and ``sovereign_root`` fixtures already
    defined in individual test modules — pytest's local scope always wins,
    so there is no shadowing.

    Subdirs created:
        chronicle/insights, chronicle/open_threads,
        daemons/halts, decisions, nape, comms, handoffs, reflexive,
        consciousness

    Usage::

        def test_something(tmp_sovereign_root):
            assert (tmp_sovereign_root / "chronicle").is_dir()

silent_subprocess(monkeypatch)
    Patches ``subprocess.run`` (looked up via the ``subprocess`` module)
    to return a ``CompletedProcess`` with returncode=0, stdout=b"",
    stderr=b"" — no real processes are spawned.  Pass keyword overrides
    as attributes on the returned mock when you need a specific returncode
    or output::

        def test_non_zero(silent_subprocess):
            silent_subprocess.returncode = 1
            ...

frozen_now(monkeypatch)
    Monkeypatches ``datetime.datetime`` in the ``datetime`` module so that
    ``datetime.now()`` always returns the same stable instant
    (2026-04-24 12:00:00 UTC).  Useful for tests that write timestamps
    and compare them to expected strings.

    Usage::

        def test_stamped(frozen_now):
            from datetime import datetime, timezone
            assert datetime.now(timezone.utc).year == 2026
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Generator
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

# The console's Phase 3 push poller (hq_push) is a daemon thread that web.serve()
# would start in whichever test first builds a server, and that would keep ticking
# against the real ~/.sovereign after the test's SOVEREIGN_ROOT is gone. The push
# tests drive PushLink.tick() directly; the poller stays off for the suite.
os.environ.setdefault("HQ_PUSH_DISABLED", "1")

# THE SUITE'S DOORS HAVE A MADE-UP ADDRESS (2026-12-22). The four sign-in doors
# take their public address from the owner's settings when they are imported and
# have no built-in one, so the suite sets one here, before any test module loads
# them. Assigned, not defaulted, and the doors' own settings are cleared: a run
# must never depend on, or publish, the address of whoever runs it. What a door
# does with nothing set is tested in a fresh Python (tests/test_door_addresses.py).
os.environ["PUBLIC_BASE_URL"] = "https://stack.example"
for _name in ("CLAUDE", "GEMINI", "OPENAI", "GROK"):
    os.environ.pop(f"{_name}_BRIDGE_ISSUER", None)


# ── NO TEST READS OR WRITES THE LIVE RECORD (housekeeping build, 2026-12-02) ─
#
# Two halves, both here at conftest import, before pytest collects one module.
#
# (1) THE TESTS' HOME APPLIES BEFORE IMPORT. Many modules bind their store at
# import: server.py builds DEFAULT_ROOT from SOVEREIGN_ROOT or Path.home(), then
# LOADS the spiral state and makes six folders under it; the connectors' OAuth
# and elevation modules make and chmod folders under Path.home()/.sovereign;
# bridge, metabolism, comms, policies and others hold Path.home() paths. A test
# collected after that inherited the real root, and the per-store guards below
# only ever covered writes. So HOME points at a folder made for this run, and
# any SOVEREIGN_* variable naming the live root is dropped: every import-time
# binding lands in the run's own folder. Chosen over teaching each module to
# read its root when called, because it is one place and changes no running
# code (plan 2 of October, Tasks 18 and 19).
#
# (2) THE TOUCH GUARD (live_store_guard.install_touch_guard): an audit hook
# that fails any test, or the collection of any module, that opens, lists,
# makes, renames, removes or chmods a path under the live root, naming the test
# and the path. The live root comes from the password database, which HOME does
# not move. SOVEREIGN_TEST_TOUCH_GUARD=report records without raising, to list
# every offender in one run; each still fails at its teardown.
import atexit as _atexit  # noqa: E402
import shutil as _shutil  # noqa: E402

from sovereign_stack import live_store_guard as _lsg  # noqa: E402

_SUITE_HOME = Path(tempfile.mkdtemp(prefix="sovereign-suite-home-"))
_atexit.register(_shutil.rmtree, _SUITE_HOME, ignore_errors=True)
_lsg.redirect_home_for_tests(_SUITE_HOME)
_lsg.install_touch_guard(raise_on_touch=os.environ.get("SOVEREIGN_TEST_TOUCH_GUARD") != "report")
# The real account home and live root, for the guards below that measure or
# refuse the live store itself. Never derived from HOME, which now points above.
_REAL_HOME = _lsg._account_home()

# THE CONSOLE'S WATCHER THREAD NEVER STARTS IN THE SUITE (2026-12-02).
# dashboard_web.serve() starts _watcher_loop once per process, and it then runs
# until the process exits: every two seconds it probes connectivity.ENDPOINTS
# (the live SSE server, the live bridge and the public heartbeat) and asks
# launchctl about each launchd job it watches. The port survey (scripts/port_survey) found
# it doing exactly that from the first test that built a console server to the
# end of every Stack run, charged to whichever test happened to be running.
# No test reads what the watcher gathers; the routes the console tests drive
# are served by the handler without it. Marked started here, before any test
# can call serve(), so it is never launched; the network half of the touch
# guard fails any test that reaches a live port all the same.
from sovereign_stack import dashboard_web as _dashboard_web  # noqa: E402

_dashboard_web._watcher_started = True

# THE CONSOLE'S PROBES NEVER LEAVE THE PROCESS, EVEN BETWEEN TESTS (same build).
# A console test that opens /events leaves a handler thread behind: it builds a
# snapshot every three seconds until its next write fails, i.e. once or twice
# AFTER its test has ended and that test's monkeypatches are undone. The survey
# caught those late snapshots probing the live SSE server, bridge and public
# heartbeat through connectivity._http_probe and the bridge-heartbeat reader,
# charged to whichever test ran next. So both seams are closed for the whole
# process, not per test: the readers' own switch is set here as well as in
# _no_live_dashboard_probes below (a test that deletes it gets it back after),
# and _http_probe answers "down" for the health addresses connectivity.ENDPOINTS
# names and for any live service port, without a socket. Any other address
# reaches the real function, and a test that patches _http_probe itself wins.
os.environ.setdefault("SOVEREIGN_DASHBOARD_NO_EXTERNAL_PROBES", "1")

from sovereign_stack import connectivity as _connectivity  # noqa: E402

_LIVE_HEALTH_URLS = frozenset(e.health_url for e in _connectivity.ENDPOINTS if e.health_url)
_real_http_probe = _connectivity._http_probe


def _suite_http_probe(url: str, timeout: float = 2.0) -> dict:
    from urllib.parse import urlsplit

    try:
        port = urlsplit(url).port
    except ValueError:
        port = None
    if url in _LIVE_HEALTH_URLS or port in _lsg.LIVE_SERVICE_PORTS:
        return {
            "http_status": None,
            "body": "",
            "error": "url_error: the test suite never probes a live service (tests/conftest.py)",
        }
    return _real_http_probe(url, timeout=timeout)


_connectivity._http_probe = _suite_http_probe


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


# ── NO TEST READS THE REAL OWNER SETTINGS (owner-everywhere build, 2026-12-01) ─
#
# The owner reader (sovereign_stack.owner) resolves owner.json under
# SOVEREIGN_ROOT, else ~/.sovereign, at every call. A shell that exports
# SOVEREIGN_ROOT (or a home holding a real owner.json) therefore handed the
# real owner's words to every test that did not set its own root: measured on
# 6796640, two start_here tests compared a door run under run_door (fixture
# root, "them") with text built outside it (real root, "him") and failed.
#
# The fix is HERE, at conftest import, before any test module imports
# sovereign_stack.server: texts built ONCE AT IMPORT (the MCP instructions, the
# tool descriptions, the connectors' manifests) are then built from the empty
# root too. The reader's root resolver is replaced: a SOVEREIGN_ROOT that a
# test or run_door sets is honoured; an unset one, or one equal to a live root
# (the value inherited from the shell, ~/.sovereign by HOME, ~/.sovereign by
# the password database), resolves to an empty folder made for this run. The
# four environment overrides are removed. A test that wants an owner sets one
# (owner_as_today, or its own owner.json under its own root).
import pwd as _pwd  # noqa: E402

from sovereign_stack import owner as _owner_mod  # noqa: E402


def _owner_live_roots() -> set[Path]:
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
    _owner_mod.ENV_NAME,
    _owner_mod.ENV_HOUSE,
    _owner_mod.ENV_PRONOUNS,
    _owner_mod.ENV_HOUSE_URL,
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


_owner_mod._root = _isolated_owner_root
for _key in _OWNER_ENV:
    os.environ.pop(_key, None)


@pytest.fixture(autouse=True)
def _no_real_owner_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every test starts with the isolated resolver and no owner overrides; a
    test's own setenv or owner.json under its own root still wins."""
    monkeypatch.setattr(_owner_mod, "_root", _isolated_owner_root)
    for key in _OWNER_ENV:
        monkeypatch.delenv(key, raising=False)


# ── pytest's temp root must not sit under a scratch root (design C3) ────────
#
# provenance.validate_file_ref refuses a file receipt whose path is under /tmp
# or /private/tmp (provenance.SCRATCH_ROOTS), because those are cleared and the
# receipt would dangle. On Linux CI (ubuntu-latest) tempfile.gettempdir() IS
# /tmp, so tmp_path, and every receipt a test builds in it, would be refused by
# the rule under test. On macOS the per-user temp dir (/private/var/folders/...)
# is outside both roots and nothing here moves, which is why a local run cannot
# show the failure. Measured 2026-10-22 by running the receipt suites with
# TMPDIR under /private/tmp: 38 failures, 9 of them in tests older than the rule.
#
# When the platform temp dir resolves under a scratch root, the process's
# tempfile dir moves to <rootdir>/.pytest-tmp (gitignored). pytest derives
# tmp_path from tempfile.gettempdir(), so both move together, and TMPDIR follows
# for child processes. The rule itself is never relaxed for tests: the tests
# move off it. An explicit --basetemp or PYTEST_DEBUG_TEMPROOT wins untouched.
def pytest_configure(config: pytest.Config) -> None:
    from sovereign_stack.provenance import SCRATCH_ROOTS

    if config.option.basetemp or os.environ.get("PYTEST_DEBUG_TEMPROOT"):
        return
    platform_tmp = Path(tempfile.gettempdir()).resolve()
    if not any(platform_tmp.is_relative_to(root) for root in SCRATCH_ROOTS):
        return
    relocated = Path(config.rootpath) / ".pytest-tmp"
    relocated.mkdir(exist_ok=True)
    tempfile.tempdir = str(relocated)
    os.environ["TMPDIR"] = str(relocated)


# ── AUTOUSE GUARD 1 of 6: the live-audit tripwire ───────────────────────────
#
# COUNT UPDATED 2026-09-06 (was "1 of 4", and "1 of 2" before that). Three more
# guards were added in the middle of this file, each in its own labelled block
# exactly as the note below asks: the scribe containment, the nape autohook
# containment, the spiral-state containment, and the signal-ledger containment.
# Six autouse guards now, all protecting the same thing from different write
# paths.
#
# DELIBERATELY PLACED HERE, ABOVE THE FIXTURES, NOT APPENDED AT THE END.
# feat/console-v2-reskin adds its own autouse guard (probe containment) at the
# bottom of this file, and two branches appending different blocks to the same
# last line is an add/add conflict every time. Keeping this one up here means
# both guards land, both stay autouse, and the merge is clean. If you add a
# third, give it its own labelled block somewhere neither of these two ends.
#
# WHY THIS EXISTS, in one incident: on 2026-08-30 a fixture in
# test_ring2_post_v121_regressions.py rebound openai_bridge.pending_writes
# .PENDING_DIR and hash_chain.AUDIT_DIR, and believed itself sandboxed. It was
# not. audit.py does `from .hash_chain import AUDIT_DIR, AUDIT_LOG`, and a
# from-import copies the VALUE at import time — so append_audit_event kept
# writing through audit.AUDIT_LOG to Anthony's real hash chain. 383 rows across
# 114 synthetic proposal ids landed in
# ~/.sovereign/openai_bridge/audit/audit.jsonl, and the whole suite reported
# green throughout. The test could not see its own blast radius.
#
# Every existing defence was aimed one layer too high: tmp_sovereign_root sets
# an env var these modules never read, and the fixture patched the names it
# could see rather than the names the writer actually resolves.
#
# So this asserts on the ONE thing that cannot be faked — the bytes on disk.
# Function-scoped deliberately: a session-scoped check would say "something in
# 2445 tests wrote to the live chain" and leave the bisect to a human, while
# this names the test in its own failure.
#
# Scope note: bridge audit logs are written only by a bridge drain, so a daemon
# is not expected to move them mid-run. If this ever fires without a test being
# at fault, that is still worth knowing — something wrote to Anthony's audit
# chain while the suite was running.
_LIVE_AUDIT_GLOB = ".sovereign/*/audit/audit.jsonl"

# The home whose audit chains are live, read ONCE, when this conftest is
# imported, before any test can move it: the same import-time binding
# _LIVE_SOVEREIGN below has. It used to be Path.home() at setup and teardown,
# and a test that redirects HOME or patches Path.home() through its own
# monkeypatch has not been undone yet when this autouse guard's teardown runs
# (autouse fixtures set up first and tear down last), so the guard measured the
# fake home and passed without looking at the live chains (plan 1's final
# review, finding I-7; 3b1b415 had moved one fixture's redirect out of the way,
# and the guard stayed blind for every other test that redirects the home).
#
# Since 2026-12-02 HOME points at the run's own folder (see the top of this
# file), so the live home comes from the password database, and the glob below
# runs exempt from the touch guard: measuring the live chains is this guard's
# whole job, and it reads sizes, never bytes.
_LIVE_AUDIT_HOME = _REAL_HOME


def _live_audit_sizes() -> dict[str, int]:
    home = _LIVE_AUDIT_HOME
    if not (home / ".sovereign").is_dir():
        return {}
    sizes: dict[str, int] = {}
    with _lsg.exempt_from_touch_guard():
        for p in home.glob(_LIVE_AUDIT_GLOB):
            try:
                sizes[str(p)] = p.stat().st_size
            except OSError:
                continue
    return sizes


@pytest.fixture(autouse=True)
def no_live_audit_writes():
    """Fail any test that changes a live bridge audit log on disk.

    Fail-closed and content-based: it compares real byte sizes, so it holds
    regardless of which module global a future test forgets to rebind. Skips
    cleanly when ~/.sovereign does not exist (CI, a fresh clone).
    """
    before = _live_audit_sizes()
    yield
    after = _live_audit_sizes()
    grew = {
        path: (before.get(path), size) for path, size in after.items() if before.get(path) != size
    }
    assert not grew, (
        "THIS TEST WROTE TO A LIVE AUDIT CHAIN under ~/.sovereign — "
        f"{grew}. Isolate EVERY write path the code can reach, not just the "
        "obvious one: openai_bridge needs all five of "
        "pending_writes.PENDING_DIR, hash_chain.AUDIT_DIR, hash_chain.AUDIT_LOG, "
        "audit.AUDIT_DIR and audit.AUDIT_LOG rebound, because audit.py "
        "from-imports the last two by value."
    )


# ── Stable reference time used by frozen_now ────────────────────────────────
_FROZEN_UTC = datetime(2026, 4, 24, 12, 0, 0, tzinfo=timezone.utc)

# ── Subdirectories that mirror a populated ~/.sovereign/ tree ────────────────
_SOVEREIGN_SUBDIRS = [
    "chronicle/insights",
    "chronicle/open_threads",
    "daemons/halts",
    "decisions",
    "nape",
    "comms",
    "handoffs",
    "reflexive",
    "consciousness",
    "signals",
]


# ── Fixtures ─────────────────────────────────────────────────────────────────


@pytest.fixture
def owner_as_today(monkeypatch: pytest.MonkeyPatch) -> None:
    """The owner's values as his own owner.json carries them, through the
    environment overrides (which win over any owner.json, real or made up).

    For the tests written before the one-repository build (2026-12-01) that pin
    the doors' text as it read then: with these values set, the text must read
    exactly as it did, and those tests are the proof. The doors with a made-up
    owner and with none are covered in tests/test_owner.py."""
    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Anthony")
    monkeypatch.setenv("SOVEREIGN_HOUSE_NAME", "the Temple of Two")
    monkeypatch.setenv("SOVEREIGN_OWNER_PRONOUNS", "he/him/his")


@pytest.fixture
def tmp_sovereign_root(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Generator[Path, None, None]:
    """Sandbox ~/.sovereign/ layout; sets SOVEREIGN_ROOT env var."""
    root = tmp_path / ".sovereign"
    for subdir in _SOVEREIGN_SUBDIRS:
        (root / subdir).mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    yield root


@pytest.fixture
def silent_subprocess(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace subprocess.run with a no-op stub (returncode=0)."""
    fake = MagicMock(
        spec=subprocess.CompletedProcess,
        returncode=0,
        stdout=b"",
        stderr=b"",
    )
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: fake)
    return fake


@pytest.fixture
def frozen_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """
    Monkeypatch datetime.datetime so .now() / .utcnow() return a stable
    instant (2026-04-24 12:00:00 UTC).

    Only patches the ``datetime`` class inside the ``datetime`` module.
    Code that already holds a reference to the real ``datetime`` class
    (imported at module load time) will not see the patch — standard
    monkeypatch limitation.
    """
    import datetime as _dt_module

    class _FrozenDatetime(_dt_module.datetime):
        @classmethod
        def now(cls, tz=None):  # type: ignore[override]
            return _FROZEN_UTC.astimezone(tz) if tz else _FROZEN_UTC.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):  # type: ignore[override]
            return _FROZEN_UTC.replace(tzinfo=None)

    monkeypatch.setattr(_dt_module, "datetime", _FrozenDatetime)
    return _FROZEN_UTC


# ── AUTOUSE GUARD (own labelled block, per the note at the top of this file) ─
#   THE SCRIBE NEVER BILLS, AND NEVER WRITES INTO THE LIVE STORE, FROM A TEST
#
# WHY THIS EXISTS, measured: on 2026-09-05 a review of this branch snapshotted
# ~/.sovereign around one full-suite run and found 61 files changed, 55 of them
# under ~/.sovereign/scribe_threads/ — 53 brand-new scribe session logs carrying
# "parent_instance": "test" / "test-instance" / "test-refactor" / "test-compact",
# real generated greeting prose, and a per-session cost_usd. Every boot-path test
# was making a LIVE Sonnet call on Anthony's account and writing the result into
# his live store. Across one day of runs: 385 sessions, $18.17.
#
# The receipt that missed it globbed `*.jsonl`. The writes are `.log` and
# `.json`. A filter narrower than the write path CANNOT FAIL, and a check that
# cannot fail is not a receipt — the same fail-open shape this branch exists to
# close on record_learning.
#
# MECHANISM, and note that neither half is a bug in this branch's diff:
#   1. scribe/bridge_integration.py defaulted SCRIBE_BOOT_GREETING to "on"
#      (an unset variable meant on); server.py then spawned a session and
#      awaited a live model call on EVERY where_did_i_leave_off. (HQ doctrine
#      called this flag "a valve connected to nothing" — it is connected; the
#      DEFAULT was what was wrong.) SINCE 2.0.1 (the owner's ruling of
#      2026-12-02) the default is OFF: only "on", "1", "true" or "yes" (any
#      case) turn the greeting on, and an unset or empty variable is off. This
#      guard still sets it off, so a test that sets it on must do so itself.
#   2. server.py calls ensure_resident_scribe() BEFORE that flag is read,
#      and it writes ~/.sovereign/scribe_threads/_resident/state.json. The flag
#      does not gate it. Closing only limb 1 would have been a second false
#      receipt.
#
# WHY IT IS AN IN-PROCESS SEAM GUARD AND NOT A DISK DIFF, unlike the audit
# tripwire above: scribe_threads is a CONCURRENTLY WRITTEN directory. The live
# bridge serves real boots, and a sibling worktree running this same suite
# writes there too (observed live, 361 -> 385 files in ~15 minutes while this
# fixture was being written). A per-test before/after stat of that tree would
# fail tests for another process's writes. Everything below is process-local,
# so it says something true regardless of what else is running on the machine.
#
# THREE LIMBS, because the spend and the write happen at different moments:
#   (a) SCRIBE_BOOT_GREETING=off — read per call by
#       bridge_integration.boot_greeting_enabled(), so setenv works; skips
#       spawn, model call and log entirely. Off is also the default since
#       2.0.1; setting it here keeps the suite off whatever the environment.
#   (b) HaikuClient cannot be CONSTRUCTED. get_client() imports it inside the
#       function body, so the patch lands; it already swallows the failure and
#       returns None, which is the same degraded path as "no API key". This is
#       the limb that stops MONEY: the log write happens after the API call
#       returns, so a write-only guard would report a charge already made.
#       Tests that inject their own fake client (test_scribe_navigational uses
#       HaikuClient.__new__) are unaffected — they never construct one.
#   (c) The three scribe writers refuse a destination inside the real
#       ~/.sovereign, resolved AT CALL TIME so a test that redirects the module
#       constants (test_scribe_resident, test_scribe_navigational) still passes
#       and an unisolated caller fails BY TEST NAME.
#
# This guard is demonstrated able to fail in tests/test_scribe_containment.py —
# an unfalsifiable containment fixture is the artifact class it replaces.
_LIVE_SOVEREIGN = (_REAL_HOME / ".sovereign").resolve()  # not HOME: see the top of this file


# The suite's own ~/.sovereign (HOME points at the run's folder, see the top of
# this file) is where every import-time binding now lands, so the guards below
# refuse it exactly as they refused the real root when both were the same
# folder: what they caught before, they still catch. The real root is refused
# here too, and reads of it by the touch guard.
_SUITE_SOVEREIGN = (_SUITE_HOME / ".sovereign").resolve()


def _is_under_live_sovereign(path: Path) -> bool:
    """True if `path` lands inside the operator's real ~/.sovereign, or inside
    the run's stand-in for it (the suite home's .sovereign)."""
    try:
        candidate = Path(path).expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    return any(
        candidate == root or root in candidate.parents
        for root in (_LIVE_SOVEREIGN, _SUITE_SOVEREIGN)
    )


class _LiveScribeWriteRefused(AssertionError):
    """Raised in-process when a test aims a scribe writer at the live store."""


_IMPORT_TIME_BINDING_HINT = (
    "these are bound from SOVEREIGN_ROOT AT MODULE IMPORT, so setting that env "
    "var inside a test cannot redirect them."
)


def _refuse_live_root(kind: str, dest: Path, hint: str) -> None:
    if _is_under_live_sovereign(dest):
        raise _LiveScribeWriteRefused(f"THIS TEST AIMED {kind} AT THE LIVE STORE: {dest}. {hint}")


@pytest.fixture(autouse=True)
def _scribe_never_bills_or_writes_live(monkeypatch: pytest.MonkeyPatch) -> None:
    import inspect

    from sovereign_stack.scribe import bridge_integration as _bi
    from sovereign_stack.scribe import haiku_client as _hc
    from sovereign_stack.scribe import resident as _res
    from sovereign_stack.scribe import session as _sess

    # (a) the real cost kill switch, suite-wide.
    monkeypatch.setenv("SCRIBE_BOOT_GREETING", "off")

    # (b) no test may construct a live model client.
    class _RefusedHaikuClient:
        def __init__(self, *_args, **_kwargs):
            raise RuntimeError(
                "the test suite may not construct a live HaikuClient "
                "(tests/conftest.py::_scribe_never_bills_or_writes_live)"
            )

    monkeypatch.setattr(_hc, "HaikuClient", _RefusedHaikuClient)

    # (c) the three writers refuse the live root, resolved at call time.
    scribe_hint = (
        "Redirect the module constant the writer actually resolves "
        "(scribe.bridge_integration.PHASE1_LOG_ROOT, "
        "scribe.resident.RESIDENT_STATE_PATH, scribe.session.ARCHIVE_ROOT / "
        f"ScribeSessionStore(archive_root=...)) — {_IMPORT_TIME_BINDING_HINT}"
    )

    _orig_log = _bi._log_phase1_greeting

    def _guarded_log(session, greeting_text, result_meta):
        _refuse_live_root("THE SCRIBE'S greeting log", _bi.PHASE1_LOG_ROOT, scribe_hint)
        return _orig_log(session, greeting_text, result_meta)

    monkeypatch.setattr(_bi, "_log_phase1_greeting", _guarded_log)

    _orig_marker = _res._write_resident_marker

    def _guarded_marker(*args, **kwargs):
        _refuse_live_root("THE SCRIBE'S resident marker", _res.RESIDENT_STATE_PATH, scribe_hint)
        return _orig_marker(*args, **kwargs)

    monkeypatch.setattr(_res, "_write_resident_marker", _guarded_marker)

    _orig_archive = _sess.archive_session
    _archive_sig = inspect.signature(_orig_archive)

    def _guarded_archive(*args, **kwargs):
        # Bind against the real signature so the archive_root DEFAULT we check
        # is the one the function will actually use, not a re-read of the
        # module constant (which a test may have patched without the default
        # following it).
        bound = _archive_sig.bind(*args, **kwargs)
        bound.apply_defaults()
        _refuse_live_root(
            "THE SCRIBE'S session archive", bound.arguments["archive_root"], scribe_hint
        )
        return _orig_archive(*args, **kwargs)

    monkeypatch.setattr(_sess, "archive_session", _guarded_archive)


# ── AUTOUSE GUARD (own labelled block) ──────────────────────────────────────
#     THE NAPE AUTOHOOK NEVER OBSERVES INTO THE LIVE STORE
#
# The scribe was the loud half of the 2026-09-05 finding (53 of 61 changed
# files). This is one of the quiet ones, and it is the SAME SHAPE ONE MODULE
# OVER: `server.py:182` builds `nape_daemon = NapeDaemon(root=DEFAULT_ROOT)` as
# a MODULE-LEVEL SINGLETON, so the live ~/.sovereign/nape path is captured at
# import. Every tool dispatch then calls `nape_daemon.observe(...)`
# (server.py:3923, 4355, 4365) and appends a row carrying the tool name, the
# arguments and a slice of the result.
#
# MEASURED, not inferred: a full-suite run on 2026-09-05 left rows in
# ~/.sovereign/nape/observations.jsonl stamped
# "source_instance": "test", tool_name "where_did_i_leave_off", inside the run
# window. Anthony's live drift-detection telemetry was carrying the test
# suite's synthetic tool calls.
#
# WHY THE EXISTING DEFENCES MISS IT, which is the instructive part: the
# phase-4 fixture patches `server.DEFAULT_ROOT`, and `tmp_sovereign_root` sets
# `SOVEREIGN_ROOT` — but the singleton read that value ONCE, at import, and
# holds a Path built from it. Patching the name a writer was built FROM does
# not move the writer. That is verbatim the lesson the audit-chain guard at the
# top of this file was written for.
#
# TWO LIMBS, redirect and refuse, because either alone is weaker than it looks:
#   - REDIRECT the singleton to a session-scoped tmp root, so dispatch-driven
#     tests keep exercising the real autohook and simply land elsewhere. No
#     test needs changing, and none is silently skipped.
#   - REFUSE at `_append_jsonl`, the one function all three nape stores
#     (observations, honks, acks) go through, so ANY daemon instance still
#     pointed at the live root fails BY TEST NAME rather than appending. This
#     is what makes the redirect falsifiable instead of assumed.


@pytest.fixture(scope="session")
def _nape_tmp_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One tmp nape root for the whole run — the autohook's rows are telemetry
    no test asserts on, so a per-test directory would be 3,000 mkdirs for
    nothing."""
    return tmp_path_factory.mktemp("nape-autohook-sink")


@pytest.fixture(autouse=True)
def _nape_never_writes_live(monkeypatch: pytest.MonkeyPatch, _nape_tmp_root: Path) -> None:
    # IMPORTED, NOT LOOKED UP IN sys.modules. The first draft did the latter to
    # avoid paying for the import, and it made the redirect ORDER-DEPENDENT: it
    # applied in the full suite (where some other module had already imported
    # the server at collection) and silently did NOT apply when this file was
    # run on its own, because pytest.importorskip runs inside the test, after
    # the fixture. Its own containment test caught that on the first run — a
    # guard whose coverage depends on which files you selected is the fail-open
    # shape again. Measured: importing sovereign_stack.server writes nothing to
    # the live store (0 files added or changed beyond the bridge's own logs),
    # and it is paid once per process, not per test.
    import sovereign_stack.server as _server
    from sovereign_stack import nape_daemon as _nape

    _orig_append = _nape._append_jsonl
    nape_hint = (
        "The nape daemon that wrote this is rooted at the live store. "
        "server.nape_daemon is a module-level singleton built from DEFAULT_ROOT "
        f"at import ({_IMPORT_TIME_BINDING_HINT}) — rebind "
        "sovereign_stack.server.nape_daemon itself, or construct "
        "NapeDaemon(root=<tmp>)."
    )

    def _guarded_append(path, record):
        _refuse_live_root("THE NAPE STORE", path, nape_hint)
        return _orig_append(path, record)

    monkeypatch.setattr(_nape, "_append_jsonl", _guarded_append)
    monkeypatch.setattr(_server, "nape_daemon", _nape.NapeDaemon(root=str(_nape_tmp_root)))


# ── AUTOUSE GUARD: THE CALL LOG IS NEVER WRITTEN INTO THE LIVE STORE ────────
#
# The same shape as the nape block above, one singleton over (version 2,
# 2026-12-02): `server.call_log = CallLog(root=DEFAULT_ROOT)` is built at
# import, and `handle_tool` appends one line to it for every call. REDIRECT it
# to a session-scoped tmp root so dispatch-driven tests keep exercising the
# real writer and land elsewhere. The REFUSE limb is the writer's own:
# CallLog.record calls live_store_guard.refuse_if_test_targets_live, and
# handle_tool lets that one refusal through (it swallows every other log
# failure), so a test that reaches a live-rooted log fails by name.


@pytest.fixture(scope="session")
def _call_log_tmp_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("call-log-sink")


@pytest.fixture(autouse=True)
def _call_log_never_writes_live(monkeypatch: pytest.MonkeyPatch, _call_log_tmp_root: Path) -> None:
    import sovereign_stack.server as _server
    from sovereign_stack.call_log import CallLog

    monkeypatch.setattr(_server, "call_log", CallLog(root=_call_log_tmp_root))


# ── AUTOUSE GUARD (own labelled block, per the note at the top of this file) ─
#        THE SPIRAL STATE IS NEVER SAVED INTO THE OPERATOR'S LIVE STORE
#
# THE THIRD INSTANCE OF THE SAME SHAPE, and the one that reached the most tests.
# `server.py:116` binds `SPIRAL_STATE_PATH = Path(DEFAULT_ROOT) / "spiral_state
# .json"` AT IMPORT, and `_dispatch_registered_tool` calls
# `save_spiral_state(spiral_state, SPIRAL_STATE_PATH)` on EVERY dispatch, before
# any branch matches. So every test in the suite that reaches the dispatcher —
# arrival, heartbeat, reflector, retirement, the new open_thread author test —
# wrote Anthony's live ~/.sovereign/spiral_state.json.
#
# MEASURED, not inferred: the 2026-09-06 adversarial review's full-suite log
# contains 139 `PermissionError` lines naming
# /Users/tony_studio/.sovereign/spiral_state.json. Those writes were REFUSED
# only because that reviewer ran under a sandbox that denied them. An
# unrestricted run has no such barrier — the count is the reach of the defect,
# not the damage it did that day.
#
# WHY EVERY EXISTING DEFENCE MISSED IT, and it is the same sentence three
# guards up: `tmp_sovereign_root` sets SOVEREIGN_ROOT, which server.py read ONCE
# at import; the individual test files that DO isolate it (test_nape_autohook,
# test_server_handler_fixes, test_contract_walker, _phase4_fixture) each rebind
# `server.SPIRAL_STATE_PATH` by hand, which is exactly the evidence that a
# per-file fix leaves every other file exposed.
#
# TWO LIMBS, redirect and refuse, for the reason the nape block states:
#   - REDIRECT `server.SPIRAL_STATE_PATH` to a session-scoped tmp file, so
#     dispatch-driven tests keep exercising the real writer and simply land
#     elsewhere. No test needs changing and none is skipped. Session-scoped
#     because the spiral counter is telemetry no test asserts across tests —
#     the tests that DO care about spiral state rebind the path themselves and
#     keep working, since monkeypatch restores the live value after them, not
#     during.
#   - REFUSE inside `save_spiral_state` itself, so ANY call still aimed at the
#     live root fails BY TEST NAME instead of writing. Patched on
#     `sovereign_stack.server.save_spiral_state` and NOT on `spiral.py`'s,
#     because server.py does `from .spiral import save_spiral_state` — a
#     from-import copies the function object, so patching the source module
#     would leave the caller untouched. That is the audit-chain lesson at the
#     top of this file, third time.
#
# The redirect alone would be assumed rather than falsifiable; the refuse limb
# is what makes it a receipt. Both are demonstrated able to fail in
# tests/test_live_store_containment.py.


@pytest.fixture(scope="session")
def _spiral_tmp_state_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One tmp spiral_state.json for the whole run."""
    return tmp_path_factory.mktemp("spiral-state-sink") / "spiral_state.json"


@pytest.fixture(autouse=True)
def _spiral_state_never_writes_live(
    monkeypatch: pytest.MonkeyPatch, _spiral_tmp_state_path: Path
) -> None:
    import sovereign_stack.server as _server

    _orig_save = _server.save_spiral_state
    spiral_hint = (
        "server.SPIRAL_STATE_PATH is built from DEFAULT_ROOT at import "
        f"({_IMPORT_TIME_BINDING_HINT}) — rebind "
        "sovereign_stack.server.SPIRAL_STATE_PATH itself."
    )

    def _guarded_save(state, path):
        _refuse_live_root("THE SPIRAL STATE", Path(path), spiral_hint)
        return _orig_save(state, path)

    monkeypatch.setattr(_server, "save_spiral_state", _guarded_save)
    monkeypatch.setattr(_server, "SPIRAL_STATE_PATH", _spiral_tmp_state_path)
    # THIRD LIMB, ADDED FOR REVIEW N8. The two above are patches on NAMES, and
    # a from-import copies the function object, so they cover the server's
    # binding and leave `spiral.save_spiral_state` — the same writer, reached
    # by its original name — unguarded. The reviewer called the server binding
    # (refused) and the original binding (wrote) in one fixture and got both
    # answers. `spiral.WRITE_GUARD` sits INSIDE the function body, so it is on
    # the common writer boundary and covers every binding there will ever be.
    import sovereign_stack.spiral as _spiral

    def _refuse_spiral_destination(path: Path) -> None:
        _refuse_live_root("THE SPIRAL STATE", Path(path), spiral_hint)

    monkeypatch.setattr(_spiral, "WRITE_GUARD", _refuse_spiral_destination)


# ── AUTOUSE GUARD (own labelled block) ──────────────────────────────────────
#      THE SIGNAL LEDGER NEVER SCANS OR WRITES THE OPERATOR'S LIVE STORE
#
# NEW SURFACE, ADDED THE SAME DAY AS THE THING IT GUARDS. The 2026-09-06
# release wires ingestion INTO THE READ (review F4): the native `heartbeat`
# tool and `signals_summary` now call `heartbeat_field(scan=True)`, which runs
# `scan_all` — seven source sweeps and an append-only ledger write. The native
# heartbeat passes `root=None`, which resolves to `default_sovereign_root()`,
# which is the operator's real ~/.sovereign.
#
# So a fix for "ingestion never runs" would, unguarded, have made every
# heartbeat test in this suite sweep Anthony's live chronicle and mint
# ~/.sovereign/signals/ledger.jsonl — a file that does not exist on that
# machine today. The guard is written in the same commit as the feature
# precisely because the feature is what creates the exposure; discovering it
# in a review afterwards is the pattern this file already documents three
# times over.
#
# TWO LIMBS, as everywhere else in this file:
#   - REDIRECT `signal_ledger.default_sovereign_root` (imported by VALUE into
#     that module, so patching provenance.py would not move it) to a
#     session-scoped tmp root. Tests that pass an explicit root are unaffected;
#     tests that reach the root=None default land in the sink and keep
#     exercising the real scanner.
#   - REFUSE at the two writers every ledger mutation funnels through,
#     `_append` and `_write_scan_marker`, so any call still aimed at the live
#     store fails BY TEST NAME rather than appending.


@pytest.fixture(scope="session")
def _signals_tmp_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("signal-ledger-sink")
    (root / "signals").mkdir(parents=True, exist_ok=True)
    return root


@pytest.fixture(autouse=True)
def _signal_ledger_never_touches_live(
    monkeypatch: pytest.MonkeyPatch, _signals_tmp_root: Path
) -> None:
    from sovereign_stack import signal_ledger as _sl

    signals_hint = (
        "signal_ledger._root() falls back to default_sovereign_root() when the "
        "caller passes root=None — pass an explicit tmp root, or rebind "
        "sovereign_stack.signal_ledger.default_sovereign_root."
    )

    _orig_append = _sl._append
    _orig_marker = _sl._write_scan_marker

    def _guarded_append(row, root=None):
        _refuse_live_root("THE SIGNAL LEDGER", _sl.ledger_path(root), signals_hint)
        return _orig_append(row, root)

    def _guarded_marker(counts, source_status, root=None, **kwargs):
        # **kwargs, NOT A RETYPED SIGNATURE. The guard exists to refuse a live
        # path, and it must not also be a second copy of the writer's parameter
        # list — the incremental release added watermarks/partial/unreached and
        # a fixed signature here turned every scan in the suite into a
        # TypeError raised from the guard, which reads as a product bug.
        _refuse_live_root("THE SIGNAL SCAN MARKER", _sl.scan_marker_path(root), signals_hint)
        return _orig_marker(counts, source_status, root, **kwargs)

    # THIRD WRITER, ADDED WITH THE FEATURE THAT CREATED IT (review N9).
    # `_log_diagnostic` writes tracebacks to <root>/signals/diagnostics.log on
    # the READ path, so a scanner exception in any test would otherwise mint a
    # new file in the operator's live store. Two guarded writers and one
    # unguarded one is the shape this whole file exists to prevent.
    _orig_diag = _sl._log_diagnostic

    def _guarded_diagnostic(root, label, exc):
        _refuse_live_root("THE SIGNAL DIAGNOSTICS LOG", _sl.diagnostics_path(root), signals_hint)
        return _orig_diag(root, label, exc)

    monkeypatch.setattr(_sl, "default_sovereign_root", lambda: _signals_tmp_root)
    monkeypatch.setattr(_sl, "_append", _guarded_append)
    monkeypatch.setattr(_sl, "_write_scan_marker", _guarded_marker)
    monkeypatch.setattr(_sl, "_log_diagnostic", _guarded_diagnostic)


# ── The dashboard's two external probes never leave the test process ────────
#
# `SOVEREIGN_ROOT` redirects neither of them: `dashboard_readers.read_guardian`
# shells out to `lsof -iTCP` + two `pgrep`s, and `fetch_bridge_heartbeat` GETs
# the operator's live bridge on :8100. Containment used to live in ONE test
# file's autouse fixture, which meant any other test file that touched
# `build_snapshot()` silently probed the real machine. This puts the guard on
# the seam instead, for the whole suite.
#
# A test that stubs `_guardian_probe` / `_http_get_json` with an in-process
# fake REPLACES the guarded function and keeps exercising the real reader —
# that is why the guard sits at those two functions and not at the readers.
@pytest.fixture(scope="session")
def _suite_guardian_root(tmp_path_factory: pytest.TempPathFactory):
    return tmp_path_factory.mktemp("guardian-root")


@pytest.fixture(autouse=True)
def _no_live_dashboard_probes(monkeypatch: pytest.MonkeyPatch, _suite_guardian_root) -> None:
    monkeypatch.setenv("SOVEREIGN_DASHBOARD_NO_EXTERNAL_PROBES", "1")
    # The guardian's expected-listeners list (2026-11-14) is a FILE the real
    # reader opens at <guardian root>/expected_listeners.json. Several console
    # tests drive the real read_guardian with a fake probe; without this they
    # would read the operator's live ~/.guardian, and their result would change
    # the day HQ writes that file. Tests that need their own root still set
    # GUARDIAN_ROOT themselves and win.
    monkeypatch.setenv("GUARDIAN_ROOT", str(_suite_guardian_root))


# ── AUTOUSE GUARD (own labelled block) ──────────────────────────────────────
#          THE DISPATCH CONTEXT DOES NOT LEAK BETWEEN TESTS
#
# `dispatch_context.CALLER_SEAT` is a ContextVar, and a sync pytest test runs
# in the main thread's context — so a test that sets a seat and fails before
# its reset would hand that identity to every test after it, and the tests
# that assert "an unestablished identity is a refusal" would pass or fail
# depending on file order. Restoring it here makes that impossible.
@pytest.fixture(autouse=True)
def _dispatch_context_is_clean() -> None:
    from sovereign_stack.dispatch_context import CALLER_SEAT

    token = CALLER_SEAT.set(None)
    try:
        yield
    finally:
        CALLER_SEAT.reset(token)
