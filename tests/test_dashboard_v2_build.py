"""
The version 2 console (2026-12-02): what is running, governance, seats, the
owner's name, narrow windows.

Every record below is made up. Every root is a temporary folder. Nothing here
reaches the live bridge, launchctl or lsof (the autouse fixture stubs them).

D1  WHAT IS RUNNING. The console reads its own loaded commit when its process
    starts, not at request time, so a console that was not restarted after the
    disk moved says so. The snapshot says, in plain words, whether the console,
    the Stack (the bridge heartbeat) and the disk agree, and gives the start
    times in Stack time with the zone. `running` and `schema_version` are
    appended after `stack_time`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from sovereign_stack import connectivity as conn
from sovereign_stack import dashboard, instants
from sovereign_stack import dashboard_readers as readers
from sovereign_stack import dashboard_web as web

STATIC_DIR = Path(web.__file__).parent / "dashboard_web_static"

# The real heartbeat reader, captured before any fixture replaces it, so a
# test can run the real projection over a planted payload (only the HTTP GET
# is replaced).
_REAL_FETCH_HEARTBEAT = readers.fetch_bridge_heartbeat

# The 24 keys before this build, by name and order (pinned elsewhere too).
KEYS_BEFORE = [
    "timestamp",
    "connectivity",
    "halts_count",
    "decisions_count",
    "unacked_honks",
    "unacked_signals",
    "listener_stale",
    "latest",
    "feed",
    "service_telemetry",
    "watchman",
    "spiral",
    "self_model",
    "guardian",
    "open_threads",
    "arrival_gate",
    "bridge_heartbeat",
    "lineage",
    "open_threads_index",
    "honk_counts",
    "hq_panel",
    "halts_open",
    "halts_open_source",
    "stack_time",
]


#: How long a test waits for console request threads to finish.
#:   Who set it: the version 2 console build, on HQ's note of 2026-12-02 (a
#:     reviewer's suite run caught an /events thread left by an earlier test's
#:     server rebuilding the snapshot inside one of these tests).
#:   Measured from: an /events request thread lived 5.6 s after its client
#:     closed (measured 2026-12-02: the loop sleeps 3 s, its first write after
#:     the close still succeeds, the second fails); 8 s covers that.
#:   When reached: the test goes on; a thread still alive is not waited for
#:     further (it is not this file's to stop).
REQUEST_THREAD_WAIT_SECONDS = 8.0


def _request_threads() -> list:
    """The console server's per-request threads still alive in this process
    (socketserver names them "...(process_request_thread)")."""
    import threading

    return [t for t in threading.enumerate() if "process_request_thread" in t.name]


def _wait_for_request_threads() -> None:
    import time

    deadline = time.monotonic() + REQUEST_THREAD_WAIT_SECONDS
    for t in _request_threads():
        t.join(max(0.0, deadline - time.monotonic()))


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    # An /events thread left by an earlier test's server (in this file or
    # another) rebuilds the snapshot every 3 s until it finds its client
    # gone; let it finish before this test sets anything up.
    _wait_for_request_threads()
    readers.reset_caches()
    # This file's own /events streams end after their first frame: the
    # stream's 3 s pause, in a request thread only, ends the stream the way a
    # gone client does. Every other thread (the activity watcher included)
    # keeps the real clock. dashboard_web's `time` name only; the global time
    # module is not touched.
    import threading
    import time as _real_time
    import types

    def _sleep(seconds):
        if "process_request_thread" in threading.current_thread().name:
            raise BrokenPipeError("test: one /events frame only")
        _real_time.sleep(seconds)

    fake_time = types.SimpleNamespace(
        **{k: getattr(_real_time, k) for k in dir(_real_time) if not k.startswith("_")}
    )
    fake_time.sleep = _sleep
    monkeypatch.setattr(web, "time", fake_time)
    monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: None)
    monkeypatch.setattr(readers, "read_guardian", lambda: None)
    monkeypatch.setattr(conn, "_launchctl_print_text", lambda label: None)
    monkeypatch.setattr(
        conn,
        "_http_probe",
        lambda url, timeout=2.0: {"http_status": None, "body": "", "error": "mocked"},
    )
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path / "root"))
    # A temporary HOME too (COMMON_RULES: any server a test starts, and any
    # reader that falls back to the home folder, sees no real one).
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SOVEREIGN_LOCAL_TZ", "America/New_York")
    for name in (
        "SOVEREIGN_OWNER_NAME",
        "SOVEREIGN_HOUSE_NAME",
        "SOVEREIGN_OWNER_PRONOUNS",
        "SOVEREIGN_HOUSE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(web, "_GLOBAL_FEED", dashboard.ActivityFeed(maxlen=200))
    (tmp_path / "root").mkdir()
    instants.local_tz.cache_clear()
    yield
    # This test's own servers: their request threads (the /events one
    # included) end here, while this test's settings still stand, so none
    # outlives the test.
    _wait_for_request_threads()
    instants.local_tz.cache_clear()
    readers.reset_caches()


# ── D1: what is running ──────────────────────────────────────────────────────


def _git(repo: Path, *args: str) -> str:
    env = dict(
        os.environ,
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_SYSTEM=os.devnull,
        GIT_AUTHOR_NAME="made-up",
        GIT_AUTHOR_EMAIL="made-up@example.invalid",
        GIT_COMMITTER_NAME="made-up",
        GIT_COMMITTER_EMAIL="made-up@example.invalid",
    )
    out = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, env=env, check=True
    )
    return out.stdout.strip()


@pytest.fixture
def repo(tmp_path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    (r / "a.txt").write_text("one\n")
    _git(r, "add", "a.txt")
    _git(r, "commit", "-q", "-m", "first made-up commit")
    return r


def _commit_again(r: Path) -> str:
    (r / "a.txt").write_text("two\n")
    _git(r, "commit", "-q", "-am", "second made-up commit")
    return _git(r, "rev-parse", "HEAD")


# Process start as `ps -o lstart=` prints it in UTC with the C locale.
PS_START = "Tue Dec  1 16:35:02 2026"


def _loaded(r: Path, ps=PS_START):
    return readers.capture_loaded(r, 4242, proc_start=lambda pid: ps)


def _heartbeat(commit_short, *, predates=False, reason="made-up reason"):
    return {
        "source": "made-up",
        "version": "2.0.0",
        "tools": 1,
        "source_commit": commit_short,
        "bridge_commit": commit_short,
        "service_start_time": "2026-12-02T14:00:00+00:00",
        "service_uptime_seconds": 60.0,
        "served_predates_head": predates,
        "served_predates_head_reason": reason,
        "age_seconds": 0.0,
    }


class TestRunningKeys:
    def test_running_and_schema_version_are_appended(self):
        snap = web.build_snapshot()
        keys = list(snap)
        assert keys[:24] == KEYS_BEFORE
        assert keys[24:26] == ["running", "schema_version"]
        assert snap["schema_version"] == web.SNAPSHOT_SCHEMA_VERSION
        assert isinstance(snap["schema_version"], int)


class TestWhatIsRunning:
    def test_console_not_restarted_after_the_disk_moved_says_so(self, repo, monkeypatch):
        loaded = _loaded(repo)
        first = _git(repo, "rev-parse", "HEAD")
        second = _commit_again(repo)
        monkeypatch.setattr(web, "_LOADED", loaded)
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: _heartbeat(second[:9]))
        run = web.build_snapshot()["running"]
        assert run["console"]["commit"] == first[:7]
        assert run["disk"]["commit"] == second[:7]
        assert run["stack"]["commit"] == second[:7]  # shown shortened
        assert run["agree"] is False
        text = " ".join(run["verdict"])
        assert "console" in text and "not running the commit on disk" in text
        assert first[:7] in text and second[:7] in text

    def test_all_three_agree_in_plain_words(self, repo, monkeypatch):
        head = _git(repo, "rev-parse", "HEAD")
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        # A short sha of another length is the same commit (prefix, not equality).
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: _heartbeat(head[:10]))
        run = web.build_snapshot()["running"]
        assert run["agree"] is True
        assert (
            run["verdict"][0]
            == f"All three agree: the console, the Stack and the disk are on {head[:7]}."
        )

    def test_stack_behind_disk_is_a_difference(self, repo, monkeypatch):
        first = _git(repo, "rev-parse", "HEAD")
        loaded = _loaded(repo)
        second = _commit_again(repo)
        monkeypatch.setattr(
            web, "_LOADED", readers.capture_loaded(repo, 1, proc_start=lambda p: PS_START)
        )
        monkeypatch.setattr(
            readers, "fetch_bridge_heartbeat", lambda: _heartbeat(first[:7], predates=True)
        )
        run = web.build_snapshot()["running"]
        assert loaded["commit"] == first
        assert run["agree"] is False
        text = " ".join(run["verdict"])
        assert "The Stack is not serving the commit on disk" in text
        # The bridge's flag is shown; its free text is not (review DA11 a): a
        # reason in no known shape reads "reason not shown".
        assert "The bridge itself says it predates HEAD: reason not shown." in text
        assert "made-up reason" not in text
        assert run["stack"]["served_predates_head"] is True
        assert second[:7] in text

    def test_no_heartbeat_is_cannot_tell_never_agree(self, repo, monkeypatch):
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        run = web.build_snapshot()["running"]
        assert run["agree"] is None
        assert run["stack"]["reachable"] is False
        assert any("Cannot tell what the Stack serves" in line for line in run["verdict"])

    def test_dirty_disk_is_named(self, repo, monkeypatch):
        head = _git(repo, "rev-parse", "HEAD")
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        (repo / "a.txt").write_text("changed, not committed\n")
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: _heartbeat(head[:7]))
        run = web.build_snapshot()["running"]
        assert run["disk"]["dirty"] is True
        assert run["agree"] is False
        assert any("uncommitted changes" in line for line in run["verdict"])

    def test_times_are_stack_time_with_the_zone(self, repo, monkeypatch):
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        head = _git(repo, "rev-parse", "HEAD")
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: _heartbeat(head[:7]))
        run = web.build_snapshot()["running"]
        started = run["console"]["process_started"]
        assert started["utc_iso"] == "2026-12-01T16:35:02Z"
        assert started["plain"] == "Tuesday, December 1, 2026, 11:35:02 AM EST"
        assert started["zone"] == "America/New_York"
        svc = run["stack"]["service_started"]
        assert svc["plain"] == "Wednesday, December 2, 2026, 9:00:00 AM EST"
        assert run["stack"]["version"] == "2.0.0"

    def test_process_start_unknown_is_said_not_guessed(self, repo, monkeypatch):
        monkeypatch.setattr(web, "_LOADED", _loaded(repo, ps=None))
        run = web.build_snapshot()["running"]
        assert run["console"]["process_started"] is None
        assert "could not be read" in run["console"]["process_started_reason"]

    def test_loaded_state_is_read_once_at_import(self):
        # The module captured it when it was imported; nothing re-reads it.
        assert isinstance(web._LOADED, dict)
        assert "commit" in web._LOADED and "code_loaded_at" in web._LOADED

    def test_repo_path_never_leaves_the_server(self, repo, monkeypatch):
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        text = json.dumps(web.build_snapshot()["running"])
        assert str(repo) not in text

    def test_page_has_the_running_panel(self):
        html = (STATIC_DIR / "index.html").read_text()
        js = (STATIC_DIR / "app.js").read_text()
        assert 'id="running-body"' in html and 'id="running-note"' in html
        assert "\nfunction renderRunning(" in js
        assert "renderRunning(snapshot);" in js


class TestRunningReviewFixes:
    """HQ's review of D1 (2026-12-02): four findings, one test each."""

    def test_git_failure_is_a_fixed_reason_with_no_git_text(self, tmp_path, monkeypatch):
        not_repo = tmp_path / "not-a-repo-zz9"
        not_repo.mkdir()
        # The console's reader asks git itself (`git -C <folder> ...`), so the
        # test tells git where to stop looking: tmp_path may sit inside a
        # checkout (tests/conftest.py moves it into <checkout>/.pytest-tmp when
        # the platform temp folder is a scratch root, as on Linux). Git never
        # looks at a ceiling folder or above it, so only not_repo is searched.
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))
        monkeypatch.delenv("GIT_DIR", raising=False)
        monkeypatch.delenv("GIT_WORK_TREE", raising=False)
        if shutil.which("git") is not None:  # with no git the reader says "git not found"
            probe = subprocess.run(
                ["git", "-C", str(not_repo), "rev-parse", "--git-dir"],
                capture_output=True,
                text=True,
                check=False,
            )
            assert probe.returncode != 0 and "not a git repository" in probe.stderr.lower(), (
                "precondition: git must agree the folder is outside any repository"
            )
        monkeypatch.setattr(web, "_LOADED", readers.capture_loaded(not_repo, 1, proc_start=None))
        run = web.build_snapshot()["running"]
        assert run["disk"]["commit"] is None
        assert run["disk"]["reason"] in readers.GIT_REASONS
        assert run["agree"] is None
        text = json.dumps(run)
        assert "not-a-repo-zz9" not in text and "fatal" not in text
        assert "commit_full" not in run["console"] and "commit_full" not in run["disk"]

    @pytest.mark.parametrize("which", ["loaded_dirty", "disk_dirty", "predates"])
    def test_an_unknown_reading_is_cannot_tell_not_agree(self, repo, monkeypatch, which):
        head = _git(repo, "rev-parse", "HEAD")
        loaded = _loaded(repo)
        if which == "loaded_dirty":
            loaded["dirty"] = None
        monkeypatch.setattr(web, "_LOADED", loaded)
        if which == "disk_dirty":
            real = readers.git_head_state
            monkeypatch.setattr(
                readers,
                "git_head_state",
                lambda r: {**real(r), "dirty": None, "reason": "git timed out"},
            )
        hb = _heartbeat(head[:7], predates=None if which == "predates" else False)
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: hb)
        run = web.build_snapshot()["running"]
        assert run["agree"] is None
        assert not run["verdict"][0].startswith("All three agree")
        assert any(
            line.startswith("Cannot tell") or "could not say" in line for line in run["verdict"]
        )

    def test_disk_read_is_single_flight_and_caches_failure(self, repo, monkeypatch):
        import threading
        import time

        calls = []

        real = readers.git_head_state

        def slow(r):
            if Path(r) != repo:
                # A read for any other folder (another thread's snapshot of
                # the console's own repository) is not this test's to count.
                return real(r)
            calls.append(r)
            time.sleep(0.2)
            return {"commit": None, "dirty": None, "reason": "git timed out"}

        loaded = _loaded(repo)  # the console's own reading, taken before the patch
        monkeypatch.setattr(readers, "git_head_state", slow)
        threads = [threading.Thread(target=readers.read_running, args=(loaded,)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        readers.read_running(loaded)  # a failure is cached too
        # Only the reads for this test's own made-up folder are counted.
        assert len(calls) == 1

    @pytest.mark.parametrize("bad", ["<b>not-a-sha</b>", "abc12", "f" * 65, 1234567, None])
    def test_stack_commit_must_be_hex(self, repo, monkeypatch, bad):
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: _heartbeat(bad))
        run = web.build_snapshot()["running"]
        assert run["stack"]["commit"] is None
        assert run["agree"] is None
        if isinstance(bad, str):
            assert bad not in json.dumps(run)

    def test_stack_commit_is_shown_shortened(self, repo, monkeypatch):
        head = _git(repo, "rev-parse", "HEAD")
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: _heartbeat(head))
        run = web.build_snapshot()["running"]
        assert run["stack"]["commit"] == head[:7]
        assert run["agree"] is True
        assert head not in json.dumps(run)

    def test_a_known_difference_beside_an_unknown_reading(self, repo, monkeypatch):
        """HQ's second message on finding 2: a difference that was read is
        never hidden by a reading that was not, and the reverse. agree is
        False, complete is False, and the words say both."""
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        _commit_again(repo)
        run = web.build_snapshot()["running"]  # no heartbeat: the Stack is unknown
        assert run["agree"] is False
        assert run["complete"] is False
        text = " ".join(run["verdict"])
        assert "not running the commit on disk" in text
        assert "Cannot tell what the Stack serves" in text

    def test_unknown_alone_is_cannot_tell_and_incomplete(self, repo, monkeypatch):
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        run = web.build_snapshot()["running"]  # no heartbeat, nothing differs
        assert run["agree"] is None and run["complete"] is False

    def test_all_read_and_equal_is_agree_and_complete(self, repo, monkeypatch):
        head = _git(repo, "rev-parse", "HEAD")
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: _heartbeat(head[:7]))
        run = web.build_snapshot()["running"]
        assert run["agree"] is True and run["complete"] is True

    def test_page_says_when_readings_are_missing(self):
        js = (STATIC_DIR / "app.js").read_text()
        fn = js[js.index("\nfunction renderRunning(") :]
        fn = fn[: fn.index("\n}\n")]
        assert "run.complete === false" in fn and "some readings are missing" in fn


# ── D2: governance, read-only ────────────────────────────────────────────────

# A made-up word that must never reach a browser: it sits in every free-text
# field of every made-up proposal and policy below.
MARKER = "zephyrquandle"


def _root() -> Path:
    return Path(os.environ["SOVEREIGN_ROOT"])


def _proposal(status="pending", tool="propose_insight", ts="2026-12-01T10:00:00", **extra) -> dict:
    rec = {
        "proposal_id": f"{MARKER}-0000-0000",
        "timestamp": ts,
        "source_instance": f"seat-{MARKER}",
        "session_id": f"s-{MARKER}",
        "substrate": "made-up",
        "tool": tool,
        "arguments": {"content": f"{MARKER} body text", "domain": f"{MARKER},made-up"},
        "commit_target": "record_insight",
        "proposed_layer": "hypothesis",
        "risk_level": "low",
        "risk_reasons": [MARKER],
        "status": status,
        "title": f"{MARKER} title",
        f"{MARKER}_unknown_key": MARKER,
    }
    rec.update(extra)
    return rec


def _queue(name: str, records: list[dict]) -> Path:
    d = _root() / name / "pending_writes"
    d.mkdir(parents=True, exist_ok=True)
    for i, rec in enumerate(records):
        (d / f"2026-12-01T10-00-0{i}_{rec.get('tool')}_{i:08d}.json").write_text(json.dumps(rec))
    return d


def _seed_queues():
    _queue(
        "openai_bridge",
        [
            _proposal(ts="2026-11-30T10:00:00"),
            _proposal(tool="thread_touch", ts="2026-12-01T09:00:00"),
            _proposal(status="approved"),
            _proposal(status="committed"),
        ],
    )
    _queue("grok_bridge", [_proposal(tool=f"{MARKER} tool")])
    _queue("antigravity_connector", [_proposal(status="needs_revision")])


class TestGovernance:
    def test_governance_key_is_appended(self):
        snap = web.build_snapshot()
        assert list(snap)[24:27] == ["running", "schema_version", "governance"]
        # 2 when governance was appended; it rises with every key after it.
        assert snap["schema_version"] == web.SNAPSHOT_SCHEMA_VERSION >= 2

    def test_queue_metadata_only_and_no_word_of_content(self):
        _seed_queues()
        snap = web.build_snapshot()
        gov = snap["governance"]["proposals"]
        assert gov["status"] == "measured"
        assert MARKER not in json.dumps(snap)
        queues = {q["queue"]: q for q in gov["queues"]}
        oa = queues["openai_bridge"]
        assert oa["by_status"] == {"pending": 2, "approved": 1, "committed": 1}
        assert oa["pending"] == 2 and oa["pending_claim_bearing"] == 1
        assert oa["oldest_pending_age_seconds"] > 0
        rows = oa["rows"]
        assert [r["tool"] for r in rows] == ["propose_insight", "thread_touch"]  # oldest first
        assert [r["claim_bearing"] for r in rows] == [True, False]
        assert set(rows[0]) == {
            "status",
            "age_seconds",
            "filed_utc",
            "tool",
            "target",
            "claim_bearing",
        }
        assert rows[0]["filed_utc"] == "2026-11-30T10:00:00Z"  # naive stamps are UTC
        # A tool name that is not a tool name is not repeated.
        assert queues["grok_bridge"]["rows"][0]["tool"] == "unrecognized"
        assert gov["total_pending"] == 3

    def test_counts_match_the_drain_console_reader(self):
        """gate_census rule 1: one source of truth. The console reads the files
        itself (the grok context is pinned to the home folder, and both list
        readers create folders), so it must agree with the openai drain's own
        list on the same files."""
        from openai_bridge.pending_writes import list_pending_writes

        _seed_queues()
        mine = {q["queue"]: q for q in web.build_snapshot()["governance"]["proposals"]["queues"]}[
            "openai_bridge"
        ]["by_status"]
        theirs: dict[str, int] = {}
        for r in list_pending_writes():
            theirs[r["status"]] = theirs.get(r["status"], 0) + 1
        assert mine == theirs

    def test_no_queue_is_absent_never_zero(self):
        gov = web.build_snapshot()["governance"]["proposals"]
        assert gov["status"] == "absent"
        assert "no proposal queues" in gov["reason"]
        assert "total_pending" not in gov and "queues" not in gov
        # And reading created nothing.
        assert list(_root().iterdir()) == []

    def test_unreadable_proposal_is_counted_not_dropped(self):
        d = _queue("openai_bridge", [_proposal()])
        (d / "broken.json").write_text("{not json")
        q = web.build_snapshot()["governance"]["proposals"]["queues"][0]
        assert q["files"] == 2 and q["unreadable"] == 1

    def test_an_oversized_proposal_says_the_cap_was_reached(self):
        d = _queue("openai_bridge", [_proposal()])
        (d / "huge.json").write_text(json.dumps({"status": "pending", "pad": "x" * (1024 * 1024)}))
        q = web.build_snapshot()["governance"]["proposals"]["queues"][0]
        assert q["files"] == 2 and q["over_size_cap"] == 1 and q["unreadable"] == 0
        assert q["size_cap_bytes"] == readers.PROPOSAL_FILE_MAX_BYTES

    def test_policies_id_title_date_versions(self):
        path = _root() / "policies" / "policies.jsonl"
        path.parent.mkdir(parents=True)
        recs = [
            {
                "policy_id": "pol_20261101_made-up-law",
                "version": 1,
                "timestamp": "2026-11-01T15:00:00+00:00",
                "statement": f"The made-up law. Its body says {MARKER}.",
                "domain": f"{MARKER}",
                "status": "active",
                "set_by": f"{MARKER}",
                "source_refs": [{"type": "human", "ref": MARKER}],
            },
            {
                "policy_id": "pol_20261101_made-up-law",
                "version": 2,
                "timestamp": "2026-11-20T15:00:00+00:00",
                "statement": f"The made-up law, amended. Body {MARKER}.",
                "domain": f"{MARKER}",
                "status": "active",
                "set_by": f"{MARKER}",
                "source_refs": [],
            },
            {
                "policy_id": "pol_20261102_retired-one",
                "version": 1,
                "timestamp": "2026-11-02T15:00:00+00:00",
                "statement": "A retired made-up law.",
                "domain": "made-up",
                "status": "retired",
                "set_by": "made-up",
                "source_refs": [],
            },
        ]
        path.write_text("".join(json.dumps(r) + "\n" for r in recs))
        snap = web.build_snapshot()
        pol = snap["governance"]["policies"]
        assert MARKER not in json.dumps(snap)
        assert pol["status"] == "measured"
        assert pol["active"] == [
            {
                "id": "pol_20261101_made-up-law",
                "title": "The made-up law, amended",
                "set_date": "2026-11-01",
                "versions": 2,
            }
        ]
        assert pol["active_count"] == 1 and pol["retired_count"] == 1

    def test_no_policy_file_is_absent(self):
        pol = web.build_snapshot()["governance"]["policies"]
        assert pol["status"] == "absent" and "active" not in pol

    def test_served_snapshot_and_event_frame_carry_no_word(self):
        import http.client
        import threading
        import time

        _seed_queues()
        server = web.serve(host="127.0.0.1", port=0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        time.sleep(0.05)
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/snapshot.json")
            body = c.getresponse().read().decode()
            c.close()
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/events")
            resp = c.getresponse()
            frame = resp.fp.readline().decode()
            resp.close()  # the client side really closes, so the stream's thread ends
            c.close()
        finally:
            server.shutdown()
        assert '"governance"' in body and MARKER not in body
        assert frame.startswith("data: ") and MARKER not in frame

    def test_page_has_the_governance_panel_and_no_action(self):
        html = (STATIC_DIR / "index.html").read_text()
        js = (STATIC_DIR / "app.js").read_text()
        assert 'id="governance-body"' in html
        assert "\nfunction renderGovernance(" in js and "renderGovernance(snapshot);" in js
        fn = js[js.index("\nfunction renderGovernance(") :]
        fn = fn[: fn.index("\n}\n")]
        for word in ("fetch(", "POST", "<button", "'button'", "href", "approve", "commit("):
            assert word not in fn, word


# ── D4: the owner's name ─────────────────────────────────────────────────────

# The texts a person or a seat reads that named the first owner (HQ's count of
# eight, as rebuilt by this builder from the console's files): the push notice
# (four lines in hq_push.py), the page banner, the page's comms line (two
# lines), and the dormant restart refusal. Comments and docstrings are history
# and stay, as build O left them.
FIRST_OWNER = "Anth" + "ony"  # split so a grep of this file for the name finds only this line


def _batch(pending: dict) -> str:
    from sovereign_stack import hq_push

    return hq_push.format_batch(pending, batch_no=1, now=1796250000.0, since=None, console_pid=7)


_ALL = {
    "texts": {"count": 1, "newest_rowid": 5, "newest_hm": "10:00"},
    "over_24h": {"at": 1796250000.0},
}


class TestOwnerName:
    def test_push_notice_names_the_owner_from_settings(self, monkeypatch):
        monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
        monkeypatch.setenv("SOVEREIGN_OWNER_PRONOUNS", "she/her/her")
        text = _batch(_ALL)
        assert FIRST_OWNER not in text
        assert "It is not a message from Mara Quill " in text
        assert "on Mara Quill's thread" in text
        assert "before treating one as Mara Quill's own." in text

    def test_push_notice_names_nobody_with_no_settings(self):
        text = _batch(_ALL)
        assert FIRST_OWNER not in text
        assert "It is not a message from the owner of this Stack " in text
        assert "on the owner's thread" in text

    def test_the_clock_ruling_is_history_true_for_every_owner(self, monkeypatch):
        """R23's wording: a ruling of 2026-11-04 by this Stack's first owner,
        never credited to whoever owns this Stack now."""
        monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
        text = _batch(_ALL)
        assert "this Stack's first owner removed the clock on 2026-11-04" in text
        assert "Mara Quill removed" not in text
        html = (STATIC_DIR / "index.html").read_text()
        banner = html[html.index('id="hq-banner"') :]
        banner = banner[: banner.index("</div>")]
        assert "this Stack's first owner removed the clock on 2026-11-04" in banner
        assert FIRST_OWNER not in banner

    def test_page_comms_line_takes_the_name_from_hq_status(self, monkeypatch):
        js = (STATIC_DIR / "app.js").read_text()
        body = js[js.index("function renderHqComms") : js.index("function renderHqPanel")]
        assert FIRST_OWNER not in body
        assert "st.owner" in body
        monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
        assert web._hq_status_payload()["owner"] == "Mara Quill"
        monkeypatch.delenv("SOVEREIGN_OWNER_NAME")
        assert web._hq_status_payload()["owner"] == "the owner of this Stack"

    def test_restart_refusal_names_the_owner_from_settings(self, monkeypatch):
        monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
        with pytest.raises(RuntimeError) as exc:
            web._guarded_restart_confirm("made-up", "made-up-token")
        assert "Mara Quill's explicit go" in str(exc.value)
        assert FIRST_OWNER not in str(exc.value)

    def test_no_text_a_person_reads_names_the_first_owner(self):
        """Every non-comment line of the console's page files."""
        js = (STATIC_DIR / "app.js").read_text().splitlines()
        code = [ln for ln in js if not ln.strip().startswith("//")]
        assert not [ln for ln in code if FIRST_OWNER in ln]
        html = (STATIC_DIR / "index.html").read_text()
        import re as _re

        visible = _re.sub(r"<!--.*?-->", "", html, flags=_re.S)
        assert FIRST_OWNER not in visible


# ── D5: narrow windows and calm ──────────────────────────────────────────────
# No browser runs here: these are checks on the style sheet's text only.


def _css() -> str:
    return (STATIC_DIR / "style.css").read_text()


def _media_block(css: str, query: str) -> str:
    i = css.index(query)
    j = css.index("{", i) + 1
    depth = 1
    k = j
    while depth:
        depth += {"{": 1, "}": -1}.get(css[k], 0)
        k += 1
    return css[j : k - 1]


class TestNarrowAndCalm:
    def test_under_768_the_header_wraps_into_one_column(self):
        block = _media_block(_css(), "@media (max-width: 767px)")
        for rule in (".stats", ".search-input", ".ecg", ".topbar"):
            assert rule in block, rule
        assert "flex-wrap: wrap" in block
        assert "display: none" in block  # the moving ECG trace is dropped, not added

    def test_cockpit_is_one_column_below_1020(self):
        css = _css()
        assert "grid-template-columns: minmax(0, 1fr);" in css
        assert '"cola" "act" "colc" "cold"' in css

    def test_reduced_motion_rule_stands(self):
        block = _media_block(_css(), "@media (prefers-reduced-motion: reduce)")
        assert "animation: none !important" in block and "transition: none !important" in block

    def test_version_2_rules_add_no_motion(self):
        css = _css()
        tail = css[css.index("Version 2 console (2026-12-02): WHAT IS RUNNING") :]
        for word in ("animation", "transition", "@keyframes"):
            assert word not in tail, word


# ── D3: seats ────────────────────────────────────────────────────────────────


def _seat_marker() -> str:
    """A made-up marker, built at run time from a plain word, so no
    credential-shaped literal sits in this file (HQ, 2026-12-02)."""
    import hashlib

    return "m" + hashlib.sha256(b"made-up seat marker").hexdigest()[:18]


def _registry_path() -> Path:
    return _root() / "hq" / "seats" / "registry.json"


def _write_registry(text: str) -> None:
    p = _registry_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _registry_with_marker(marker: str) -> dict:
    """A made-up registry: the marker in every field that could hold
    something a seat could act with, and in one seat's name."""
    carried = {
        "token": marker,
        "bearer": marker,
        "capability_id": marker,
        "rid": marker,
        "key": marker,
        "secret": marker,
        "password": marker,
        "note": marker,
        "pid": marker,
        "cwd": marker,
        "env": {"SOVEREIGN_SEAT": marker},
        "scopes": [marker],
    }
    return {
        "seats": {
            "made-up-seat-one": {
                "enabled": True,
                "substrate": "made-up",
                "kind": "terminal",
                **carried,
            },
            "made-up-seat-two": {"enabled": "true", "substrate": marker, "kind": marker},
            f"<{marker}>": {"enabled": False, **carried},
        },
        marker: marker,
    }


class TestSeats:
    def test_seats_key_is_appended(self):
        snap = web.build_snapshot()
        assert list(snap)[24:28] == ["running", "schema_version", "governance", "seats"]
        assert snap["schema_version"] == 3 == web.SNAPSHOT_SCHEMA_VERSION

    def test_seat_list_fields_and_no_marker(self):
        marker = _seat_marker()
        _write_registry(json.dumps(_registry_with_marker(marker)))
        snap = web.build_snapshot()
        assert marker not in json.dumps(snap)
        seats = snap["seats"]
        assert seats["status"] == "measured"
        by = {s["name"]: s for s in seats["seats"]}
        # Only name, enabled, scope and last seen leave the server.
        assert by["made-up-seat-one"] == {
            "name": "made-up-seat-one",
            "enabled": True,
            "scope": ["read", "write"],
            "last_seen": None,
        }
        # Explicit true only, as the bridge reads it.
        assert by["made-up-seat-two"]["enabled"] is False
        assert "unrecognized seat name" in by
        assert seats["count"] == 3 and seats["enabled_count"] == 1
        assert "not recorded" in seats["last_seen_note"]

    def test_marker_in_no_response_of_the_server(self):
        import http.client
        import threading
        import time

        marker = _seat_marker()
        _write_registry(json.dumps(_registry_with_marker(marker)))
        server = web.serve(host="127.0.0.1", port=0)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        time.sleep(0.05)
        bodies = []
        try:
            for path in ("/snapshot.json", "/", "/static/app.js", "/health"):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                c.request("GET", path)
                bodies.append(c.getresponse().read().decode("utf-8", "replace"))
                c.close()
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", "/events")
            resp = c.getresponse()
            bodies.append(resp.fp.readline().decode())
            resp.close()  # the client side really closes, so the stream's thread ends
            c.close()
        finally:
            server.shutdown()
        assert '"seats"' in bodies[0]
        for body in bodies:
            assert marker not in body

    def test_absent_registry_says_so(self):
        seats = web.build_snapshot()["seats"]
        assert seats["status"] == "absent" and "seats" not in seats
        assert "no seat registry" in seats["reason"]
        assert not _registry_path().parent.exists()  # reading created nothing

    def test_duplicate_key_is_refused_like_the_bridge(self):
        _write_registry('{"seats": {"made-up-seat": {"enabled": false, "enabled": true}}}')
        seats = web.build_snapshot()["seats"]
        assert seats["status"] == "absent" and "could not be read" in seats["reason"]

    def test_a_fifo_does_not_block(self):
        p = _registry_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        os.mkfifo(p)
        assert web.build_snapshot()["seats"]["status"] == "absent"

    def test_oversized_registry_is_refused_and_says_the_cap(self):
        _write_registry(json.dumps({"seats": {}, "pad": "x" * (64 * 1024)}))
        seats = web.build_snapshot()["seats"]
        assert seats["status"] == "absent" and "size cap" in seats["reason"]

    def test_scope_copy_matches_the_bridge(self):
        """The console cannot import the bridge, so it carries a copy of the
        seat path's scope; this holds the copy to bridge/seat_identity.py."""
        import ast

        src = (Path(__file__).resolve().parent.parent / "bridge" / "seat_identity.py").read_text()
        value = next(
            ast.literal_eval(node.value)
            for node in ast.parse(src).body
            if isinstance(node, ast.Assign)
            and any(getattr(t, "id", None) == "SEAT_SCOPES" for t in node.targets)
        )
        assert tuple(readers.SEAT_SCOPES) == tuple(value)

    def test_page_has_the_seats_panel_and_no_action(self):
        html = (STATIC_DIR / "index.html").read_text()
        js = (STATIC_DIR / "app.js").read_text()
        assert 'id="seats-body"' in html and 'id="seats-note"' in html
        assert "\nfunction renderSeats(" in js and "renderSeats(snapshot);" in js
        fn = js[js.index("\nfunction renderSeats(") :]
        fn = fn[: fn.index("\n}\n")]
        for word in ("fetch(", "POST", "'button'", "href"):
            assert word not in fn, word


# ── Review round 1 fix (DA11 a, and the seat-name note) ─────────────────────


def _git_shaped_reason(marker: str) -> str:
    """The bridge's null-reason shape carrying git's error words and a folder
    path, as bridge.py _served_predates_head builds it."""
    return f"git metadata unreadable: git log failed: fatal: not a git repository: '/opt/{marker}/.git'"


def _served_bodies() -> list[str]:
    import http.client
    import threading
    import time

    server = web.serve(host="127.0.0.1", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(0.05)
    bodies = []
    try:
        for path in ("/snapshot.json", "/", "/static/app.js", "/health"):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            c.request("GET", path)
            bodies.append(c.getresponse().read().decode("utf-8", "replace"))
            c.close()
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/events")
        resp = c.getresponse()
        bodies.append(resp.fp.readline().decode())
        resp.close()  # the client side really closes, so the stream's thread ends
        c.close()
    finally:
        server.shutdown()
    return bodies


class TestBridgeReasonNeverForwarded:
    def test_git_text_and_path_in_no_response(self, repo, monkeypatch):
        marker = _seat_marker()
        head = _git(repo, "rev-parse", "HEAD")
        payload = {
            "version": "2.0.0",
            "tools": 1,
            "source_commit": head[:7],
            "bridge_commit": head[:7],
            "service_start_time": "2026-12-02T14:00:00+00:00",
            "served_predates_head": None,
            "served_predates_head_reason": _git_shaped_reason(marker),
            "aperture": {},
            "gate": {},
        }
        monkeypatch.setattr(readers, "fetch_bridge_heartbeat", _REAL_FETCH_HEARTBEAT)
        monkeypatch.setattr(readers, "_http_get_json", lambda url, timeout: payload)
        monkeypatch.setattr(web, "_LOADED", _loaded(repo))
        snap = web.build_snapshot()
        assert (
            snap["bridge_heartbeat"]["served_predates_head_reason"]
            == "git metadata could not be read"
        )
        assert (
            snap["running"]["stack"]["served_predates_head_reason"]
            == "git metadata could not be read"
        )
        assert any(
            "could not say whether it predates HEAD: git metadata could not be read" in line
            for line in snap["running"]["verdict"]
        )
        readers.reset_caches()
        for body in _served_bodies():
            assert marker not in body
            assert "fatal" not in body

    @pytest.mark.parametrize(
        "flag, text, plain",
        [
            (
                True,
                "service started 2026-10-17T02:26:00+00:00 before HEAD a12b51f committed at "
                "2026-10-23T12:00:00+00:00; HEAD a12b51f is not the commit the service loaded, "
                "b79d113; working tree dirty",
                "the service started before HEAD's commit; HEAD is not the commit the service "
                "loaded; the working tree is dirty now",
            ),
            (
                True,
                "working tree dirty at service start",
                "the working tree was dirty at service start",
            ),
            (
                False,
                "service started 2026-10-23T13:00:00+00:00 at or after HEAD a12b51f committed at "
                "2026-10-23T12:00:00+00:00; HEAD is the commit the service loaded; working tree "
                "clean at service start and now",
                "the service started at or after HEAD's commit, HEAD is the commit it loaded, and "
                "the working tree was clean at start and now",
            ),
            (None, "service start time unknown", "the service start time is unknown"),
            (
                None,
                "HEAD reading is stale: last read 2026-12-02T10:00:00",
                "the HEAD reading is stale",
            ),
            (
                None,
                "the commit the service loaded is unknown: source_commit was not read at service start",
                "the commit the service loaded is unknown",
            ),
            (
                None,
                "working tree state unreadable: no detail recorded",
                "the working tree state could not be read",
            ),
            (None, None, None),
        ],
    )
    def test_known_shapes_read_as_plain_reasons(self, flag, text, plain):
        assert readers.plain_predates_reason(flag, text) == plain

    @pytest.mark.parametrize(
        "flag, text",
        [
            (True, "something the console has never seen"),
            (True, "working tree dirty; and then some other words"),
            (False, "git metadata unreadable: fatal: x"),  # a null shape under false
            (
                None,
                "service started 2026 before HEAD a1 committed at 2026",
            ),  # a true shape under null
            (True, "HEAD reading is stale"),
            (None, 12345),
        ],
    )
    def test_an_unknown_shape_is_reason_not_shown(self, flag, text):
        assert readers.plain_predates_reason(flag, text) == "reason not shown"


class TestSeatNameRule:
    def test_seat_name_rule_matches_the_bridge(self):
        import ast

        src = (Path(__file__).resolve().parent.parent / "bridge" / "seat_identity.py").read_text()
        pattern = next(
            node.value.args[0].value
            for node in ast.parse(src).body
            if isinstance(node, ast.Assign)
            and any(getattr(t, "id", None) == "SEAT_HEADER_VALUE_RE" for t in node.targets)
        )
        assert readers._SEAT_NAME.pattern == pattern

    def test_a_token_shaped_seat_name_is_not_shown(self):
        import hashlib

        # Built at run time from a plain word: an underscore-prefixed,
        # token-shaped name, the shape the review's probe used.
        shaped = "gh" + "p" + "_" + hashlib.sha256(b"made-up name").hexdigest()[:36]
        _write_registry(
            json.dumps({"seats": {shaped: {"enabled": True}, "made-up-seat": {"enabled": True}}})
        )
        snap = web.build_snapshot()
        names = [s["name"] for s in snap["seats"]["seats"]]
        assert shaped not in json.dumps(snap)
        assert sorted(names) == ["made-up-seat", "unrecognized seat name"]
