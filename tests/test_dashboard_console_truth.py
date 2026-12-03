"""
Console truth (2026-12-01): what the console sends a browser, and whose clock it shows.

The owner ruled on 2026-12-01 that a lived entry is shown at a door by its date
and label only, never its words, and that every time is his local time, given
by the Stack. These tests carry both rulings to the console
(``sovereign-dashboard-web``):

  1. A lived entry (``lived.is_lived``, the one rule) sends NONE of its words
     through /snapshot.json or /events: the latest-insight preview, the
     activity feed, the open-threads panel. Each carries its time, its layer,
     the words "lived entry" and its label. Ordinary entries are unchanged and
     protected records keep exactly the handling they had.
  2. ``stack_time`` is the snapshot's last key, from stack_time.stack_time().
  3. The page shows that time (never the browser's), says "Stack time
     unavailable" when it is unavailable, and measures every age from the
     snapshot's own time. Run under node, with the browser's clock and zone
     deliberately wrong.
  4. /snapshot.json and /events send the cross-site header only to the
     console's own origin and refuse a Host that is not a local name.

Every entry below is made up. Every root is a temporary folder.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sovereign_stack import connectivity as conn
from sovereign_stack import dashboard, instants
from sovereign_stack import dashboard_readers as readers
from sovereign_stack import dashboard_web as web
from sovereign_stack import stack_time as stack_time_mod
from sovereign_stack.protected import PROTECTED_PREVIEW_NOTICE

STATIC_DIR = Path(web.__file__).parent / "dashboard_web_static"
NODE = shutil.which("node")

# Made-up words that must never reach a browser. Each is unusual enough that a
# substring hit can only mean the content travelled.
LIVED_WORDS = ["quillmarrow", "lanternfjord", "pemberwhistle", "oxbowlarkin"]
LIVED_CONTENT = " ".join(LIVED_WORDS) + " a made-up lived account for a test"
OTHER_LIVED_WORDS = ["thistlegrove", "copperwren"]
OTHER_LIVED_CONTENT = " ".join(OTHER_LIVED_WORDS) + " another made-up lived account"
ORDINARY_CONTENT = "an ordinary made-up engineering note about the console poll loop"

LIVED_TS = "2026-11-30T15:04:05Z"
LIVED_DOMAIN = "lived,made-up,console-test"
LIVED_LAYER = "ground_truth"


@pytest.fixture(autouse=True)
def _no_external_probes(monkeypatch):
    """Same discipline as test_dashboard_console_v2: nothing here reaches the
    live bridge, lsof or launchctl."""
    readers.reset_caches()
    monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: None)
    monkeypatch.setattr(readers, "read_guardian", lambda: None)
    monkeypatch.setattr(conn, "_launchctl_print_text", lambda label: None)
    monkeypatch.setattr(
        conn,
        "_http_probe",
        lambda url, timeout=2.0: {"http_status": None, "body": "", "error": "mocked"},
    )
    monkeypatch.delenv("SOVEREIGN_LOCAL_TZ", raising=False)
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()
    readers.reset_caches()


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    monkeypatch.setattr(web, "_GLOBAL_FEED", dashboard.ActivityFeed(maxlen=200))
    return tmp_path


def _write_jsonl(path: Path, records: list[dict], mtime: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def _lived(**extra) -> dict:
    rec = {
        "timestamp": LIVED_TS,
        "domain": LIVED_DOMAIN,
        "content": LIVED_CONTENT,
        "intensity": 0.9,
        "layer": LIVED_LAYER,
    }
    rec.update(extra)
    return rec


# The five triggers of lived.is_lived, each on its own (the label is ordinary
# unless the trigger IS the label).
TRIGGERS = {
    "a_lived_field": {"domain": "made-up,console-test", "lived": True},
    "b_observed_emotion": {"domain": "made-up,console-test", "observed_emotion": ["calm"]},
    "b_emotional_intensity_zero": {"domain": "made-up,console-test", "emotional_intensity": 0},
    "c_vantage": {"domain": "made-up,console-test", "vantage": "human_attestation"},
    "d_first_tag_lived": {"domain": LIVED_DOMAIN},
    "e_grief_tag": {"domain": "made-up,grief"},
}


def _seed_lived_newest(root: Path, trigger: dict) -> dict:
    """An ordinary entry in an older shard and a lived entry as the newest."""
    now = time.time()
    _write_jsonl(
        root / "chronicle" / "insights" / "console-test" / "a.jsonl",
        [
            {
                "timestamp": "2026-11-29T10:00:00Z",
                "domain": "console-test",
                "content": ORDINARY_CONTENT,
                "intensity": 0.5,
                "layer": "hypothesis",
            }
        ],
        now - 600,
    )
    rec = _lived(**trigger)
    _write_jsonl(root / "chronicle" / "insights" / "lived" / "b.jsonl", [rec], now)
    return rec


def _feed_insight(path: Path, chronicle_root: Path) -> None:
    """What the web watcher does for one new insight shard, through its own
    helper (the loop body calls exactly this)."""
    tail = dashboard.read_chronicle_tail(path, chronicle_root)
    web._GLOBAL_FEED.add(dashboard.CAT_INSIGHT, web._insight_feed_message(tail))


def _assert_no_lived_words(text: str, words=LIVED_WORDS) -> None:
    for w in words:
        assert w not in text, f"lived content word {w!r} reached the browser payload"


# ── 1. Lived entries in the snapshot ─────────────────────────────────────────


class TestLivedLatestPreview:
    @pytest.mark.parametrize("trigger", sorted(TRIGGERS))
    def test_lived_newest_insight_sends_no_words(self, root, trigger):
        rec = _seed_lived_newest(root, TRIGGERS[trigger])
        snap = web.build_snapshot()
        _assert_no_lived_words(json.dumps(snap))
        assert snap["latest"]["insight"] == {
            "timestamp": LIVED_TS,
            "domain": rec["domain"],
            "layer": LIVED_LAYER,
            "preview": "lived entry",
        }

    def test_ordinary_newest_insight_preview_unchanged(self, root):
        now = time.time()
        _write_jsonl(
            root / "chronicle" / "insights" / "console-test" / "a.jsonl",
            [
                {
                    "timestamp": "2026-11-29T10:00:00Z",
                    "domain": "console-test",
                    "content": ORDINARY_CONTENT,
                    "intensity": 0.5,
                    "layer": "hypothesis",
                }
            ],
            now,
        )
        snap = web.build_snapshot()
        assert snap["latest"]["insight"] == {
            "timestamp": "2026-11-29T10:00:00Z",
            "domain": "console-test",
            "layer": "hypothesis",
            "preview": dashboard._preview_text(ORDINARY_CONTENT),
        }

    def test_lived_open_thread_and_learning_send_no_words(self, root):
        now = time.time()
        _write_jsonl(
            root / "chronicle" / "open_threads" / "lived" / "t.jsonl",
            [
                {
                    "timestamp": LIVED_TS,
                    "domain": LIVED_DOMAIN,
                    "question": LIVED_CONTENT,
                    "thread_id": "thread_made_up",
                    "resolved": False,
                }
            ],
            now,
        )
        _write_jsonl(
            root / "chronicle" / "learnings" / "x.jsonl",
            [
                {
                    "timestamp": LIVED_TS,
                    "domain": "made-up,grief",
                    "what_happened": LIVED_CONTENT,
                    "what_learned": LIVED_CONTENT,
                    "applies_to": "console-test",
                }
            ],
            now,
        )
        snap = web.build_snapshot()
        _assert_no_lived_words(json.dumps(snap))
        assert snap["latest"]["open_thread"]["preview"] == "lived entry"
        assert snap["latest"]["open_thread"]["timestamp"] == LIVED_TS
        assert snap["latest"]["open_thread"]["domain"] == LIVED_DOMAIN
        assert snap["latest"]["learning"]["preview"] == "lived entry"
        thread = snap["open_threads"]["threads"][0]
        assert thread["question"] == "lived entry"
        assert thread["timestamp"] == LIVED_TS and thread["domain"] == LIVED_DOMAIN


class TestLivedFeed:
    def test_feed_rows_carry_locator_only(self, root):
        _seed_lived_newest(root, TRIGGERS["d_first_tag_lived"])
        now = time.time()
        other = _write_jsonl(
            root / "chronicle" / "insights" / "grief" / "c.jsonl",
            [_lived(domain="made-up,grief", content=OTHER_LIVED_CONTENT, layer="hypothesis")],
            now,
        )
        ordinary = root / "chronicle" / "insights" / "console-test" / "a.jsonl"
        lived_path = root / "chronicle" / "insights" / "lived" / "b.jsonl"
        for p in (ordinary, lived_path, other):
            _feed_insight(p, root / "chronicle")

        snap = web.build_snapshot()
        text = json.dumps(snap)
        _assert_no_lived_words(text)
        _assert_no_lived_words(text, OTHER_LIVED_WORDS)
        msgs = [row["message"] for row in snap["feed"] if row["category"] == dashboard.CAT_INSIGHT]
        assert f"[hypothesis] {ORDINARY_CONTENT[:80]}…" in msgs  # ordinary row unchanged
        lived_rows = [m for m in msgs if "lived entry" in m]
        assert len(lived_rows) == 2
        assert f"[{LIVED_LAYER}] lived entry · {LIVED_TS} · {LIVED_DOMAIN}" in lived_rows
        assert f"[hypothesis] lived entry · {LIVED_TS} · made-up,grief" in lived_rows

    def test_thread_feed_row_carries_locator_only(self, root):
        path = _write_jsonl(
            root / "chronicle" / "open_threads" / "lived" / "t.jsonl",
            [{"timestamp": LIVED_TS, "domain": LIVED_DOMAIN, "question": LIVED_CONTENT}],
            time.time(),
        )
        msg = web._thread_feed_message(dashboard.read_chronicle_tail(path))
        _assert_no_lived_words(msg)
        assert msg == f"lived entry · {LIVED_TS} · {LIVED_DOMAIN}"

    def test_event_stream_frame_carries_no_words(self, root):
        _seed_lived_newest(root, TRIGGERS["c_vantage"])
        _feed_insight(root / "chronicle" / "insights" / "lived" / "b.jsonl", root / "chronicle")
        server, port = _serve()
        try:
            conn_ = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn_.request("GET", "/events")
            resp = conn_.getresponse()
            assert resp.status == 200
            frame = b""
            while not frame.endswith(b"\n\n"):
                chunk = resp.fp.readline()
                if not chunk:
                    break
                frame += chunk
            conn_.close()
        finally:
            server.shutdown()
        text = frame.decode("utf-8")
        assert text.startswith("data: ")
        _assert_no_lived_words(text)
        data = json.loads(text[len("data: ") :])
        assert data["latest"]["insight"]["preview"] == "lived entry"
        assert any("lived entry" in r["message"] for r in data["feed"])


class TestProtectedUnchanged:
    """A protected record keeps exactly the base handling: the content is the
    protected notice, locators survive, and a protected record that is also
    lived is still handled as protected (the protected check runs first)."""

    def _seed_protected(self, root: Path, domain: str) -> dict:
        from sovereign_stack.memory import ExperientialMemory
        from sovereign_stack.protected import designate_protected
        from sovereign_stack.provenance import derive_claim_id

        mem = ExperientialMemory(root=str(root / "chronicle"))
        path = mem.record_insight(
            domain=domain,
            content="made-up protected content for a console test",
            intensity=0.9,
            layer="ground_truth",
        )
        rec = json.loads(Path(path).read_text().splitlines()[-1])
        archive = mem.archive_exchange(
            content="made-up stakes prose for a console test",
            source="human-relay",
            descriptor="stakes",
            vector_id="protected_stakes",
        )
        designate_protected(
            claim_ref=derive_claim_id(rec),
            stakes_archive_id=archive["archive_id"],
            designated_by="test",
            chronicle_root=str(mem.root),
            subject="test",
            emotion="test",
        )
        return rec

    @pytest.mark.parametrize("domain", ["personal", "lived,personal"])
    def test_protected_snapshot_preview_is_the_base_notice(self, root, domain):
        """Runs unchanged on the base commit 87083de (green there and here)."""
        rec = self._seed_protected(root, domain)
        snap = web.build_snapshot()
        assert snap["latest"]["insight"] == {
            "timestamp": rec["timestamp"],
            "domain": domain,
            "layer": "ground_truth",
            "preview": dashboard._preview_text(PROTECTED_PREVIEW_NOTICE),
        }
        assert "made-up protected content" not in json.dumps(snap)

    @pytest.mark.parametrize("domain", ["personal", "lived,personal"])
    def test_protected_feed_row_is_the_base_line(self, root, domain):
        self._seed_protected(root, domain)
        path = next((root / "chronicle" / "insights").rglob("*.jsonl"))
        tail = dashboard.read_chronicle_tail(path, root / "chronicle")
        assert tail["_protected"] is True and tail["content"] == PROTECTED_PREVIEW_NOTICE
        assert web._insight_feed_message(tail) == (
            f"[ground_truth] {PROTECTED_PREVIEW_NOTICE[:80]}…"
        )


# ── 2. stack_time, the last key ──────────────────────────────────────────────

INJECTED = datetime(2026, 12, 1, 16, 35, 2, tzinfo=timezone.utc)
INJECTED_ST = {
    "local_iso": "2026-12-01T11:35:02-05:00",
    "plain": "Tuesday, December 1, 2026, 11:35:02 AM EST",
    "zone": "America/New_York",
    "utc_iso": "2026-12-01T16:35:02Z",
}


class TestStackTimeKey:
    def test_last_key_carries_the_injected_moment(self, root, monkeypatch):
        monkeypatch.setattr(stack_time_mod, "read_clock", lambda: INJECTED)
        snap = web.build_snapshot()
        # Key 24. Appended last on 2026-12-01; the version 2 console keys were
        # appended after it on 2026-12-02, so it is pinned by position now.
        assert list(snap)[23] == "stack_time"
        assert snap["stack_time"] == INJECTED_ST

    def test_unavailable_form_rides_the_snapshot(self, root, monkeypatch):
        monkeypatch.setattr(stack_time_mod, "read_clock", lambda: INJECTED)

        def _no_zone():
            raise RuntimeError("no zone for a test")

        monkeypatch.setattr(stack_time_mod, "local_tz", _no_zone)
        snap = web.build_snapshot()
        st = snap["stack_time"]
        assert st["local_iso"] is None and st["plain"] is None and st["zone"] is None
        assert "unavailable" in st and "no zone for a test" in st["unavailable"]


# ── 3. The page: header, ages, stamps (app.js under node) ────────────────────


def _js_function(name: str) -> str:
    js = (STATIC_DIR / "app.js").read_text()
    m = re.search(r"\nfunction " + re.escape(name) + r"\(.*?\n\}\n", js, re.S)
    assert m, f"app.js has no top-level function {name}"
    return m.group(0)


_PURE = (
    "zoneParts",
    "parseStamp",
    "relTime",
    "fmtAge",
    "stackTimeReading",
    "fmtZoned",
    "fmtFeedTimeIn",
)


def _node(expr: str, tz: str = "Asia/Tokyo") -> object:
    """Evaluate ``expr`` after app.js's pure time functions, with the process
    zone set to ``tz`` and the browser clock (Date.now) pinned to a moment a
    year off, so neither can leak into a result."""
    src = "".join(_js_function(n) for n in _PURE)
    prog = (
        "Date.now = () => Date.UTC(2025, 0, 1);\n"
        + src
        + f"\nprocess.stdout.write(JSON.stringify({expr}));"
    )
    env = dict(os.environ, TZ=tz)
    out = subprocess.run([NODE, "-e", prog], capture_output=True, text=True, timeout=20, env=env)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="node not installed")
class TestPageTime:
    def test_header_shows_stack_time_with_zone_not_browser_clock(self):
        r = _node(f"stackTimeReading({json.dumps(INJECTED_ST)}, 0, 11000)")
        assert r["available"] is True
        assert r["time"] == "11:35:02 EST"
        assert r["date"] == "TUE 01 DEC 2026 · STACK TIME"
        assert r["old"] is False

    def test_header_advances_by_elapsed_and_says_when_old(self):
        r = _node(f"stackTimeReading({json.dumps(INJECTED_ST)}, 15000, 11000)")
        assert r["time"] == "11:35:17 EST"
        assert r["old"] is True
        assert "LAST SNAPSHOT 15S OLD" in r["date"]

    def test_unavailable_reaches_header_text(self, root, monkeypatch):
        monkeypatch.setattr(stack_time_mod, "read_clock", lambda: INJECTED)

        def _no_zone():
            raise RuntimeError("no zone for a test")

        monkeypatch.setattr(stack_time_mod, "local_tz", _no_zone)
        st = web.build_snapshot()["stack_time"]
        r = _node(f"stackTimeReading({json.dumps(st)}, 0, 11000)")
        assert r["available"] is False
        assert r["time"] == "Stack time unavailable"
        assert not re.search(r"\d{1,2}:\d{2}", r["time"])
        assert "no zone for a test" in r["date"]
        r = _node("stackTimeReading(null, 0, 11000)")
        assert r["time"] == "Stack time unavailable"

    def test_ages_are_measured_from_the_snapshot_time(self):
        ref = Date_ms("2026-12-01T16:35:02Z")
        assert (
            _node(f"relTime(parseStamp('2026-12-01T16:30:02Z', 'America/New_York'), {ref})")
            == "5m ago"
        )
        # A zone-less stored stamp is read in the Stack's zone (11:30 EST).
        assert (
            _node(f"relTime(parseStamp('2026-12-01T11:30:02', 'America/New_York'), {ref})")
            == "5m ago"
        )
        # Epoch seconds, as the feed and the snapshot carry them.
        assert (
            _node(f"relTime(parseStamp({ref / 1000 - 7200}, 'America/New_York'), {ref})")
            == "2h ago"
        )
        # No snapshot time: no age, rather than one from the browser clock.
        assert _node("relTime(parseStamp('2026-12-01T16:30:02Z', 'America/New_York'), null)") == ""

    def test_absolute_times_are_in_the_stack_zone_with_a_label(self):
        ms = Date_ms("2026-12-01T16:35:02Z")
        assert _node(f"fmtZoned({ms}, 'America/New_York', 'hms')") == "11:35:02 EST"
        assert _node(f"fmtZoned({ms}, 'America/New_York', 'hm')") == "11:35 EST"
        assert _node(f"fmtZoned({ms}, 'America/New_York', 'iso')") == "2026-12-01 11:35:02 EST"
        assert _node(f"fmtFeedTimeIn({ms}, {ms}, 'America/New_York')") == "11:35 EST"
        # No Stack zone yet: no time at all, never a stand-in zone.
        assert _node(f"fmtZoned({ms}, null, 'hm')") == "—"
        assert _node(f"fmtFeedTimeIn({ms}, {ms}, null)") == ""
        assert _node("parseStamp('2026-12-01T11:30:02', null)") is None  # NaN
        day_before = ms - 86400000
        assert _node(f"fmtFeedTimeIn({day_before}, {ms}, 'America/New_York')") == "11-30 11:35 EST"


def Date_ms(iso: str) -> int:  # noqa: N802 - mirrors the JS name it stands for
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


class TestPageWiring:
    def test_no_browser_clock_feeds_a_shown_time(self):
        js = (STATIC_DIR / "app.js").read_text()
        assert "new Date()" not in js
        assert "toLocaleTimeString" not in js and "toLocaleDateString" not in js
        clock = _js_function("tickClock")
        assert "stackTimeReading(" in clock and "Date.now" not in clock

    def test_poll_stops_while_hidden_and_catches_up(self):
        js = (STATIC_DIR / "app.js").read_text()
        assert "document.addEventListener('visibilitychange'" in js
        assert "if (document.hidden)" in _js_function("schedulePoll")

    @pytest.mark.skipif(NODE is None, reason="node not installed")
    def test_app_js_parses(self):
        out = subprocess.run(
            [NODE, "--check", str(STATIC_DIR / "app.js")], capture_output=True, text=True
        )
        assert out.returncode == 0, out.stderr


# ── 4. Who may read the snapshot ─────────────────────────────────────────────


def _serve():
    server = web.serve(host="127.0.0.1", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(0.05)
    return server, port


def _get(port: int, path: str, headers: dict) -> tuple[int, dict, bytes]:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.putrequest("GET", path, skip_host=True)
    for k, v in headers.items():
        c.putheader(k, v)
    c.endheaders()
    r = c.getresponse()
    # /events never ends: read its first line only.
    body = r.fp.readline() if path == "/events" and r.status == 200 else r.read()
    hdrs = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, hdrs, body


@pytest.fixture
def served(root):
    server, port = _serve()
    yield port
    server.shutdown()


@pytest.mark.parametrize("path", ["/snapshot.json", "/events"])
class TestWhoMayRead:
    def test_foreign_origin_gets_no_cross_site_header(self, served, path):
        port = served
        status, hdrs, _ = _get(
            port, path, {"Host": f"127.0.0.1:{port}", "Origin": "http://evil.example"}
        )
        assert status == 200
        assert "access-control-allow-origin" not in hdrs

    def test_own_origin_gets_the_header(self, served, path):
        port = served
        own = f"http://127.0.0.1:{port}"
        status, hdrs, _ = _get(port, path, {"Host": f"127.0.0.1:{port}", "Origin": own})
        assert status == 200
        assert hdrs.get("access-control-allow-origin") == own

    def test_no_origin_and_local_host_works(self, served, path):
        port = served
        for host in (f"127.0.0.1:{port}", f"localhost:{port}"):
            status, hdrs, body = _get(port, path, {"Host": host})
            assert status == 200, host
            assert body
            assert "access-control-allow-origin" not in hdrs

    def test_foreign_host_is_refused(self, served, path):
        port = served
        status, hdrs, body = _get(port, path, {"Host": f"evil.example:{port}"})
        assert status == 403
        assert "access-control-allow-origin" not in hdrs
        assert b"host not allowlisted" in body
