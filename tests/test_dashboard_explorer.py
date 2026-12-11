"""
The chronicle explorer of the console (version 2 plan, step 9; ruling R13 B).

What these tests hold the explorer to:
  1. Behind a switch, off by default: every explorer route answers "not
     enabled" and the index page does not draw the link.
  2. A lived entry (each trigger of lived.is_lived) sends no word of its
     content, and no other field than time, layer, "lived entry" and label,
     through any route: list, search (even for its own words), open.
  3. A protected record (coupled with verified stakes, and the withheld
     stand-in) sends neither its content nor its stakes.
  4. An ordinary entry opens whole, with its receipts' status; a long text is
     cut and says how to get the rest.
  5. A replaced entry shows its chain both ways, breadcrumb and ledger-only.
  6. A date filter on a local day compares moments.
  7. Host, Origin, peer, no-store; GET only.
  8. An unreadable protected list makes the explorer refuse, naming the file.

Every entry is made up. Every root is a temporary folder.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sovereign_stack import connectivity as conn
from sovereign_stack import dashboard, dashboard_explorer, instants
from sovereign_stack import dashboard_readers as readers
from sovereign_stack import dashboard_web as web
from sovereign_stack import stack_time as stack_time_mod
from sovereign_stack.memory import ExperientialMemory
from sovereign_stack.protected import PROTECTED_PREVIEW_NOTICE, designate_protected
from sovereign_stack.provenance import derive_claim_id
from sovereign_stack.provenance_tools import supersede_insight

# Made-up words that must never reach a browser.
LIVED_MARK = "quillbriarstone"
LIVED_SEAT_MARK = "seatmarrowfinch"
LIVED_NOTE_MARK = "notewhistlecove"
PROT_MARK = "fernlocketvane"
STAKES_MARK = "stakesemberhollow"

ORDINARY_TEXT = "first line of a made-up ordinary note\nsecond line about the poll loop"


def _triggers() -> dict[str, dict]:
    """Each trigger of lived.is_lived on its own; the label is ordinary unless
    the trigger IS the label."""
    return {
        "a": {"domain": "madeup,explorer-a", "lived": True},
        "b1": {"domain": "madeup,explorer-b1", "observed_emotion": ["calm"]},
        "b2": {"domain": "madeup,explorer-b2", "emotional_intensity": 0},
        "c": {"domain": "madeup,explorer-c", "vantage": "human_attestation"},
        "d": {"domain": "lived,madeup,explorer-d"},
        "e": {"domain": "madeup,grief,explorer-e"},
    }


@pytest.fixture(autouse=True)
def _isolated(monkeypatch):
    readers.reset_caches()
    monkeypatch.setattr(readers, "fetch_bridge_heartbeat", lambda: None)
    monkeypatch.setattr(readers, "read_guardian", lambda: None)
    monkeypatch.setattr(conn, "_launchctl_print_text", lambda label: None)
    monkeypatch.setattr(
        conn,
        "_http_probe",
        lambda url, timeout=2.0: {"http_status": None, "body": "", "error": "mocked"},
    )
    monkeypatch.setenv("SOVEREIGN_LOCAL_TZ", "America/New_York")
    monkeypatch.setenv("HQ_PUSH_DISABLED", "1")
    monkeypatch.delenv(dashboard_explorer.SWITCH_ENV, raising=False)
    instants.local_tz.cache_clear()
    yield
    instants.local_tz.cache_clear()
    readers.reset_caches()


@pytest.fixture
def root(monkeypatch, tmp_path):
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(web, "_GLOBAL_FEED", dashboard.ActivityFeed(maxlen=200))
    return tmp_path


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(dashboard_explorer.SWITCH_ENV, "on")


def _chron(root: Path) -> Path:
    return root / "chronicle"


def _write(root: Path, domain: str, records: list[dict], name: str = "s.jsonl") -> None:
    d = _chron(root) / "insights" / domain
    d.mkdir(parents=True, exist_ok=True)
    with open(d / name, "a", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")


def _entry(content: str, domain: str, ts: str, **extra) -> dict:
    rec = {
        "timestamp": ts,
        "domain": domain,
        "content": content,
        "intensity": 0.5,
        "layer": "hypothesis",
    }
    rec.update(extra)
    return rec


def _lived_entries(root: Path) -> list[dict]:
    out = []
    for i, (name, trig) in enumerate(_triggers().items()):
        rec = _entry(
            f"{LIVED_MARK} a made-up lived account ({name})",
            trig["domain"],
            f"2026-11-2{i}T15:00:00Z",
            layer="ground_truth",
            source_instance=f"{LIVED_SEAT_MARK}-{name}",
            emotion_note=LIVED_NOTE_MARK,
        )
        rec.update({k: v for k, v in trig.items() if k != "domain"})
        _write(root, trig["domain"], [rec])
        out.append(rec)
    return out


def _ordinary(root: Path) -> dict:
    rec = _entry(
        ORDINARY_TEXT,
        "madeup,console",
        "2026-11-29T12:00:00Z",
        source_instance="seat-ordinary",
        verified_by=[
            {
                "kind": "claim",
                "ref": "claim:abcd",
                "checked_at_write": "cites",
                "note": "made-up receipt",
            }
        ],
    )
    _write(root, "madeup,console", [rec])
    return rec


def _serve():
    server = web.serve(host="127.0.0.1", port=0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    time.sleep(0.05)
    return server, port


@pytest.fixture
def served(root):
    server, port = _serve()
    yield port
    server.shutdown()


def _req(port: int, path: str, headers: dict | None = None, method: str = "GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.putrequest(method, path, skip_host=True)
    hdrs = {"Host": f"127.0.0.1:{port}"}
    hdrs.update(headers or {})
    for k, v in hdrs.items():
        c.putheader(k, v)
    if method == "POST":
        c.putheader("Content-Length", "0")
    c.endheaders()
    r = c.getresponse()
    body = r.read()
    h = {k.lower(): v for k, v in r.getheaders()}
    c.close()
    return r.status, h, body


def _get_json(port: int, path: str, **kw):
    status, h, body = _req(port, path, **kw)
    return status, h, json.loads(body)


ROUTES = [
    "/explorer",
    "/explorer/",
    "/explorer/explorer.js",
    "/explorer/explorer.css",
    "/explorer/api/list",
    "/explorer/api/search?q=made",
    "/explorer/api/entry?id=" + "a" * 64,
    "/explorer/nothing-here",
]


# ── 1. The switch ────────────────────────────────────────────────────────────


class TestSwitch:
    @pytest.mark.parametrize("path", ROUTES)
    def test_off_every_route_answers_not_enabled(self, served, path):
        status, _h, body = _get_json(served, path)
        assert status == 404
        assert body["error"] == "not enabled"
        assert body["switch"] == dashboard_explorer.SWITCH_ENV

    def test_off_the_readers_static_files_still_load_for_console_v3(self, served):
        """Console V3 (S5): the observatory loads the reader from /static/, so
        that with the switch off it can say so. With the switch off the real
        console still serves both files, and the API still answers 404 "not
        enabled", which is the one answer the reader reads as "switched off"."""
        for name, kind in (("explorer.js", b"javascript"), ("explorer.css", b"text/css")):
            status, h, body = _req(served, "/static/" + name)
            assert status == 200, name
            assert kind in h["content-type"].encode() and body
        status, _h, body = _req(served, "/explorer/api/list")
        assert status == 404
        assert json.loads(body)["error"] == "not enabled"

    def test_off_index_is_the_console_page_byte_for_byte(self, served):
        """Switch off: / and /index.html are exactly the console's own file,
        with no trace of the explorer (not even a comment)."""
        page = (web.STATIC_DIR / "index.html").read_bytes()
        assert b"explorer" not in page.lower()
        for path in ("/", "/index.html"):
            status, _h, body = _req(served, path)
            assert status == 200
            assert body == page

    def test_on_index_is_the_off_page_plus_one_link(self, served, monkeypatch):
        """Switch on: the same page, byte for byte, plus the one link, with
        every panel of the console still there (the what-is-running,
        governance and seats panels among them)."""
        _s, _h, off = _req(served, "/")
        monkeypatch.setenv(dashboard_explorer.SWITCH_ENV, "on")
        for path in ("/", "/index.html"):
            status, h, on_body = _req(served, path)
            assert status == 200
            assert h["content-type"].startswith("text/html")
            assert on_body.count(dashboard_explorer.LINK) == 1
            assert on_body.replace(dashboard_explorer.LINK, b"", 1) == off
            assert len(on_body) == len(off) + len(dashboard_explorer.LINK)
        for panel in (
            b'id="running-body"',
            b'id="governance-body"',
            b'id="seats-body"',
            b'id="hq-banner"',
            b'id="aurora-toggle"',
        ):
            assert panel in on_body
        outside = re.sub(r"<!--.*?-->", "", on_body.decode(), flags=re.S)
        assert outside.count('href="/explorer"') == 1

    def test_missing_anchor_serves_the_page_unchanged(self):
        page = b"<html><body>no header toggle here</body></html>"
        assert dashboard_explorer.index_with_link(page) == page
        twice = dashboard_explorer.ANCHOR + b">a</button>" + dashboard_explorer.ANCHOR
        assert dashboard_explorer.index_with_link(twice) == twice
        assert dashboard_explorer.index_with_link(None) is None

    def test_other_values_leave_it_off(self, monkeypatch):
        for value in ("", "off", "yes", "true", "0", "ON", "On", " on ", "on ", " 1", "1\n"):
            monkeypatch.setenv(dashboard_explorer.SWITCH_ENV, value)
            assert dashboard_explorer.enabled() is False, repr(value)
        for value in ("on", "1"):
            monkeypatch.setenv(dashboard_explorer.SWITCH_ENV, value)
            assert dashboard_explorer.enabled() is True

    def test_on_page_and_assets_served_no_store(self, served, on):
        for path, ctype in (
            ("/explorer", "text/html"),
            ("/explorer/explorer.js", "javascript"),
            ("/explorer/explorer.css", "text/css"),
        ):
            status, h, _b = _req(served, path)
            assert status == 200, path
            assert ctype in h["content-type"]
            assert h["cache-control"] == "no-store"
        _s, h, _b = _req(served, "/explorer")
        assert "frame-ancestors 'none'" in h["content-security-policy"]


# ── 2. Lived entries send no words ───────────────────────────────────────────


def _all_bodies(port: int, ids: list[str]) -> list[bytes]:
    paths = [
        "/explorer/api/list",
        "/explorer/api/list?size=200",
        f"/explorer/api/search?q={LIVED_MARK}",
        f"/explorer/api/search?q={LIVED_MARK}+made",
        "/explorer/api/search?q=account",
        "/explorer/api/search?q=explorer-a+grief+lived",
        f"/explorer/api/list?seat={LIVED_SEAT_MARK}-a",
        "/explorer/api/list?domain=lived",
        "/explorer/api/list?domain=grief",
        "/explorer/api/list?layer=ground_truth",
        "/explorer/api/list?from=2026-11-01&to=2026-11-30",
    ] + [f"/explorer/api/entry?id={i}" for i in ids]
    out = []
    for p in paths:
        status, _h, body = _req(port, p)
        assert status in (200, 404), (p, status, body[:200])
        out.append(body)
    return out


class TestLived:
    def test_no_lived_word_in_any_response(self, root, served, on):
        lived = _lived_entries(root)
        _ordinary(root)
        ids = [derive_claim_id(r) for r in lived]
        for body in _all_bodies(served, ids):
            for mark in (LIVED_MARK, LIVED_SEAT_MARK, LIVED_NOTE_MARK):
                assert mark.encode() not in body

    def test_lived_rows_are_locators(self, root, served, on):
        _lived_entries(root)
        _ordinary(root)
        _s, _h, body = _get_json(served, "/explorer/api/list")
        lived_rows = [r for r in body["rows"] if r["kind"] == "lived"]
        assert len(lived_rows) == len(_triggers())
        for r in lived_rows:
            assert set(r) == {"kind", "time", "layer", "label", "notice"}
            assert r["notice"] == "lived entry"
            assert r["layer"] == "ground_truth"
            assert r["time"]["zone"] == "America/New_York"

    def test_opening_a_lived_entry_gives_its_locator(self, root, served, on):
        lived = _lived_entries(root)
        for rec in lived:
            status, _h, body = _get_json(served, f"/explorer/api/entry?id={derive_claim_id(rec)}")
            assert status == 200
            assert body["entry"]["kind"] == "lived"
            assert set(body["entry"]) == {"kind", "time", "layer", "label", "notice"}

    def test_search_matches_lived_only_on_label(self, root, served, on):
        _lived_entries(root)
        _ordinary(root)
        _s, _h, body = _get_json(served, f"/explorer/api/search?q={LIVED_MARK}")
        assert body["rows"] == []
        assert body["coverage"]["total_matched"] == 0
        _s, _h, body = _get_json(served, "/explorer/api/search?q=explorer-c")
        assert [r["kind"] for r in body["rows"]] == ["lived"]
        assert LIVED_MARK not in json.dumps(body)

    def test_seat_filter_never_matches_lived(self, root, served, on):
        _lived_entries(root)
        _ordinary(root)
        _s, _h, body = _get_json(served, f"/explorer/api/list?seat={LIVED_SEAT_MARK}-a")
        assert body["rows"] == []
        _s, _h, body = _get_json(served, "/explorer/api/list?seat=seat-ordinary")
        assert [r["kind"] for r in body["rows"]] == ["entry"]

    def test_query_is_not_echoed(self, root, served, on):
        _ordinary(root)
        _s, _h, raw = _req(served, "/explorer/api/search?q=zzqueryechozz")
        assert b"zzqueryechozz" not in raw


# ── 3. Protected records ─────────────────────────────────────────────────────


def _protected_pair(root: Path) -> tuple[dict, dict]:
    mem = ExperientialMemory(root=str(_chron(root)))
    coupled_path = mem.record_insight(
        domain="madeup,keepsake",
        content=f"{PROT_MARK} coupled made-up record",
        intensity=0.9,
        layer="ground_truth",
    )
    withheld_path = mem.record_insight(
        domain="madeup,keepsake2",
        content=f"{PROT_MARK} withheld made-up record",
        intensity=0.9,
        layer="ground_truth",
    )
    coupled = json.loads(Path(coupled_path).read_text().splitlines()[-1])
    withheld = json.loads(Path(withheld_path).read_text().splitlines()[-1])
    archive = mem.archive_exchange(
        content=f"{STAKES_MARK} made-up stakes prose",
        source="human-relay",
        descriptor="made-up stakes",
        vector_id="protected_stakes",
    )["archive_id"]
    designate_protected(
        claim_ref=derive_claim_id(coupled),
        stakes_archive_id=archive,
        designated_by="made-up-owner",
        chronicle_root=str(_chron(root)),
        subject="madeup",
        emotion="test",
        reason="made-up designation",
    )
    with open(_chron(root) / "protected.jsonl", "a", encoding="utf-8") as f:
        f.write(
            json.dumps(
                {
                    "action": "protect",
                    "claim_id": derive_claim_id(withheld),
                    "stakes_archive_id": "0" * 64,
                }
            )
            + "\n"
        )
    return coupled, withheld


class TestProtected:
    def test_no_protected_word_in_any_response(self, root, served, on):
        coupled, withheld = _protected_pair(root)
        _ordinary(root)
        ids = [derive_claim_id(coupled), derive_claim_id(withheld)]
        paths = [
            "/explorer/api/list",
            f"/explorer/api/search?q={PROT_MARK}",
            f"/explorer/api/search?q={STAKES_MARK}",
            "/explorer/api/search?q=keepsake",
            "/explorer/api/list?domain=keepsake",
        ] + [f"/explorer/api/entry?id={i}" for i in ids]
        for p in paths:
            status, _h, body = _req(served, p)
            assert status in (200, 404), p
            assert PROT_MARK.encode() not in body, p
            assert STAKES_MARK.encode() not in body, p

    def test_read_path_really_couples_the_stakes(self, root):
        """The dangerous case is live in these fixtures: the read path hands the
        explorer one coupled copy carrying the stakes and one withheld stand-in.
        The tests above prove neither reaches a response."""
        _protected_pair(root)
        items = dashboard_explorer._recall(order="newest")["items"]
        coupled = [i for i in items if "_stakes" in i]
        assert len(coupled) == 1 and STAKES_MARK in coupled[0]["_stakes"]
        assert PROT_MARK in coupled[0]["content"]
        assert len([i for i in items if i.get("_stakes_withheld")]) == 1

    def test_protected_rows_carry_the_notice(self, root, served, on):
        _protected_pair(root)
        _s, _h, body = _get_json(served, "/explorer/api/list")
        prot = [r for r in body["rows"] if r["kind"] == "protected"]
        assert len(prot) == 2
        for r in prot:
            assert r["notice"] == PROTECTED_PREVIEW_NOTICE
            assert set(r) == {"kind", "time", "label", "notice"}

    @pytest.mark.parametrize(
        "path",
        ["/explorer/api/list", "/explorer/api/search?q=made", "/explorer/api/entry?id=" + "a" * 64],
    )
    def test_unreadable_list_refuses_naming_the_file(self, root, served, on, path):
        _ordinary(root)
        (_chron(root) / "protected.jsonl").write_text("not a designation\n", encoding="utf-8")
        status, _h, body = _get_json(served, path)
        assert status == 503
        assert body["file"] == "protected.jsonl"
        assert "protected.jsonl" in body["error"]
        assert "made-up ordinary" not in json.dumps(body)


# ── 4. Ordinary entries open whole ───────────────────────────────────────────


class TestOpen:
    def test_ordinary_opens_whole_with_receipts(self, root, served, on):
        rec = _ordinary(root)
        cid = derive_claim_id(rec)
        _s, _h, body = _get_json(served, "/explorer/api/list")
        row = next(r for r in body["rows"] if r["kind"] == "entry")
        assert row["id"] == cid
        assert row["first_line"] == "first line of a made-up ordinary note"
        assert row["first_line_cut"] is True
        assert row["seat"] == "seat-ordinary"
        assert row["redacted"] is False
        status, _h, body = _get_json(served, f"/explorer/api/entry?id={cid}")
        assert status == 200
        e = body["entry"]
        assert e["content"] == ORDINARY_TEXT
        assert e["cut"] is None
        assert e["redacted"] is False
        assert e["receipts"] == [
            {"kind": "claim", "ref": "claim:abcd", "status": "cites", "note": "made-up receipt"}
        ]
        assert e["time"]["local"] == "2026-11-29T07:00:00-05:00"

    def test_long_text_is_cut_and_says_how(self, root, served, on, monkeypatch):
        monkeypatch.setattr(dashboard_explorer, "TEXT_PART_CHARS", 10)
        rec = _entry("abcdefghijKLMNOPQRSTuvw", "madeup,long", "2026-11-29T12:00:00Z")
        _write(root, "madeup,long", [rec])
        cid = derive_claim_id(rec)
        _s, _h, body = _get_json(served, f"/explorer/api/entry?id={cid}")
        assert body["entry"]["content"] == "abcdefghij"
        cut = body["entry"]["cut"]
        assert cut["total_chars"] == 23 and cut["next_from"] == 10
        assert "from=" in cut["how"]
        _s, _h, body = _get_json(served, f"/explorer/api/entry?id={cid}&from=20")
        assert body["entry"]["content"] == "uvw"
        assert body["entry"]["cut"]["next_from"] is None

    def test_unknown_and_malformed_ids(self, root, served, on):
        _ordinary(root)
        status, _h, _b = _get_json(served, "/explorer/api/entry?id=" + "b" * 64)
        assert status == 404
        status, _h, _b = _get_json(served, "/explorer/api/entry?id=abc")
        assert status == 400


# ── 5. The chain ─────────────────────────────────────────────────────────────


class TestChain:
    def test_breadcrumb_and_ledger_links_both_ways(self, root, served, on):
        mem = ExperientialMemory(root=str(_chron(root)))
        a = mem.record_insight(
            domain="madeup,chain", content="made-up claim A", return_claim_id=True
        )
        b = mem.record_insight(
            domain="madeup,chain",
            content="made-up claim B replaces A",
            supersedes=[a.claim_id],
            carry_forward_summary="A taught x",
            return_claim_id=True,
        )
        c = mem.record_insight(
            domain="madeup,chain2", content="made-up claim C", return_claim_id=True
        )
        d = mem.record_insight(
            domain="madeup,chain2", content="made-up claim D", return_claim_id=True
        )
        supersede_insight(
            c.claim_id,
            d.claim_id,
            carry_forward_summary="C taught y",
            by="made-up-seat",
            chronicle_root=str(_chron(root)),
        )
        _s, _h, body = _get_json(served, f"/explorer/api/entry?id={a.claim_id}")
        ch = body["entry"]["chain"]
        assert body["entry"]["replaced"] is True
        assert ch["replaced_by"]["id"] == b.claim_id
        assert ch["carry_forward"] == "A taught x"
        _s, _h, body = _get_json(served, f"/explorer/api/entry?id={b.claim_id}")
        assert [x["id"] for x in body["entry"]["chain"]["replaced"]] == [a.claim_id]
        assert body["entry"]["chain"]["replaced_by"] is None
        _s, _h, body = _get_json(served, f"/explorer/api/entry?id={d.claim_id}")
        assert [x["id"] for x in body["entry"]["chain"]["replaced"]] == [c.claim_id]
        _s, _h, body = _get_json(served, "/explorer/api/list?domain=chain")
        by_id = {r["id"]: r for r in body["rows"]}
        assert by_id[a.claim_id]["replaced"] is True
        assert by_id[b.claim_id]["replaced"] is False

    def test_summary_withheld_when_successor_is_lived(self, root, served, on):
        mem = ExperientialMemory(root=str(_chron(root)))
        a = mem.record_insight(
            domain="madeup,chain3", content="made-up ordinary A", return_claim_id=True
        )
        mem.record_insight(
            domain="lived,madeup",
            content=f"{LIVED_MARK} lived successor",
            supersedes=[a.claim_id],
            carry_forward_summary=f"{LIVED_MARK} summary",
            return_claim_id=True,
        )
        status, _h, raw = _req(served, f"/explorer/api/entry?id={a.claim_id}")
        assert status == 200
        assert LIVED_MARK.encode() not in raw
        body = json.loads(raw)
        assert body["entry"]["chain"]["replaced_by"]["kind"] == "lived"
        assert body["entry"]["chain"]["carry_forward"].startswith("withheld")


# ── 6. Dates are moments ─────────────────────────────────────────────────────


class TestDates:
    def test_local_day_includes_utc_stamp_inside_and_excludes_outside(self, root, served, on):
        inside = _entry("made-up inside", "madeup,dates", "2026-12-02T03:00:00Z")
        after = _entry("made-up after", "madeup,dates", "2026-12-02T06:00:00Z")
        before = _entry("made-up before", "madeup,dates", "2026-12-01T03:00:00Z")
        _write(root, "madeup,dates", [inside, after, before])
        _s, _h, body = _get_json(served, "/explorer/api/list?from=2026-12-01&to=2026-12-01")
        assert [r["id"] for r in body["rows"]] == [derive_claim_id(inside)]
        assert body["rows"][0]["time"]["local"] == "2026-12-01T22:00:00-05:00"

    def test_unreadable_date_is_refused(self, root, served, on):
        _ordinary(root)
        status, _h, body = _get_json(served, "/explorer/api/list?from=not-a-date")
        assert status == 400


# ── 7. Who may read, and GET only ────────────────────────────────────────────


class TestWhoMayRead:
    def test_foreign_host_refused(self, root, served, on):
        _ordinary(root)
        for p in ("/explorer", "/explorer/api/list"):
            status, h, body = _req(served, p, headers={"Host": f"evil.example:{served}"})
            assert status == 403
            assert b"host not allowlisted" in body
            assert "access-control-allow-origin" not in h

    def test_foreign_origin_gets_no_cross_site_header(self, root, served, on):
        _ordinary(root)
        status, h, _b = _req(
            served, "/explorer/api/list", headers={"Origin": "http://evil.example"}
        )
        assert status == 200
        assert "access-control-allow-origin" not in h
        assert h["cache-control"] == "no-store"

    def test_own_origin_gets_the_header(self, root, served, on):
        own = f"http://127.0.0.1:{served}"
        status, h, _b = _req(served, "/explorer/api/list", headers={"Origin": own})
        assert status == 200
        assert h["access-control-allow-origin"] == own

    def test_non_loopback_bind_refused(self, root, on, monkeypatch):
        monkeypatch.setattr(
            web, "_studio_only_reason", lambda b, p: "panel is Studio-only: peer is not loopback"
        )
        server, port = _serve()
        try:
            status, _h, body = _get_json(port, "/explorer/api/list")
        finally:
            server.shutdown()
        assert status == 403
        assert body["error"] == "explorer is Studio-only: peer is not loopback"

    def test_post_is_not_served(self, root, served, on):
        _ordinary(root)
        before = sorted(p.name for p in (_chron(root)).rglob("*"))
        status, _h, _b = _req(served, "/explorer/api/list", method="POST")
        assert status == 404
        assert sorted(p.name for p in (_chron(root)).rglob("*")) == before


# ── 8. Read-only, and nothing in the snapshot ────────────────────────────────


class TestReadOnly:
    def test_absent_chronicle_creates_nothing(self, root, served, on):
        status, _h, body = _get_json(served, "/explorer/api/list")
        assert status == 200
        assert body["rows"] == []
        assert "no chronicle at this root" in body["coverage"]["notes"]
        assert not _chron(root).exists()

    def test_reader_makes_no_folder(self, tmp_path):
        dashboard_explorer._ReadOnlyChronicle(tmp_path / "chronicle")
        assert not (tmp_path / "chronicle").exists()

    def test_snapshot_carries_nothing_of_the_explorer(self, root, on):
        _ordinary(root)
        snap = web.build_snapshot()
        assert not [k for k in snap if "explorer" in k.lower()]
        assert "/explorer" not in json.dumps(snap)

    def test_page_script_builds_no_html_from_text(self):
        js = (Path(web.__file__).parent / "dashboard_web_static" / "explorer.js").read_text()
        assert "innerHTML" not in js
        assert "insertAdjacentHTML" not in js


# ── 9. An error sends no text from inside the read ───────────────────────────


class TestErrors:
    @pytest.mark.parametrize(
        "path",
        [
            "/explorer/api/list",
            "/explorer/api/search?q=made",
            "/explorer/api/entry?id=" + "a" * 64,
        ],
    )
    def test_a_read_error_sends_only_its_type(self, root, served, on, monkeypatch, path):
        _ordinary(root)

        def boom(self, **kwargs):
            raise ValueError("zzerrormarkzz text from inside the read")

        monkeypatch.setattr(dashboard_explorer._ReadOnlyChronicle, "recall_insights", boom)
        status, _h, raw = _req(served, path)
        assert status == 500
        assert b"zzerrormarkzz" not in raw

    def test_unreadable_date_names_only_the_parameter(self, root, served, on):
        _ordinary(root)
        status, _h, raw = _req(served, "/explorer/api/list?to=zzdatemarkzz")
        assert status == 400
        assert b"zzdatemarkzz" not in raw
        assert b"to is not" in raw


# ── 10. One text filter for every string sent; the mark comes from what is sent


HOLD = "zzholdzz"


def _hold(text: str) -> str:
    """A stand-in for the one text filter: it holds back the made-up marker."""
    return text.replace(HOLD, "<held>")


class TestOneFilter:
    def _fixture(self, root: Path) -> tuple[dict, dict]:
        mem = ExperientialMemory(root=str(_chron(root)))
        pred = mem.record_insight(
            domain=f"madeup,{HOLD}-predlabel", content="made-up predecessor", return_claim_id=True
        )
        rec = _entry(
            f"{HOLD} content line\nand a second line",
            f"madeup,{HOLD}-label",
            "2026-11-29T12:00:00Z",
            layer=f"{HOLD}-layer",
            source_instance=f"{HOLD}-seat",
            vantage=f"{HOLD}-vantage",
            supersedes=[pred.claim_id],
            carry_forward_summary=f"{HOLD}-summary",
            verified_by=[
                {
                    "kind": f"{HOLD}-kind",
                    "ref": f"{HOLD}-ref",
                    "note": f"{HOLD}-note",
                    "checked_at_write": f"{HOLD}-status",
                }
            ],
        )
        _write(root, f"madeup,{HOLD}-label", [rec])
        odd = _entry("made-up odd stamp", "madeup,oddstamp", f"{HOLD}-not-a-time")
        _write(root, "madeup,oddstamp", [odd])
        _write(
            root,
            f"lived,{HOLD}-lived",
            [_entry("made-up lived", f"lived,{HOLD}-lived", "2026-11-28T12:00:00Z")],
        )
        return rec, odd

    def test_every_sent_string_passes_the_filter(self, root, served, on, monkeypatch):
        monkeypatch.setattr(dashboard_explorer, "_redact", _hold, raising=False)
        rec, odd = self._fixture(root)
        paths = [
            "/explorer/api/list",
            "/explorer/api/search?q=made",
            f"/explorer/api/search?q={HOLD}",
            f"/explorer/api/list?domain={HOLD}-label",
            f"/explorer/api/entry?id={derive_claim_id(rec)}",
            f"/explorer/api/entry?id={derive_claim_id(odd)}",
        ]
        for p in paths:
            status, _h, raw = _req(served, p)
            assert status == 200, (p, raw[:200])
            assert HOLD.encode() not in raw, p

    def test_mark_is_set_when_any_sent_string_differs(self, root, served, on, monkeypatch):
        monkeypatch.setattr(dashboard_explorer, "_redact", _hold, raising=False)
        rec, odd = self._fixture(root)
        _s, _h, body = _get_json(served, f"/explorer/api/entry?id={derive_claim_id(rec)}")
        assert body["entry"]["redacted"] is True
        assert body["entry"]["vantage"] == "<held>-vantage"
        assert body["entry"]["receipts"][0]["status"] == "<held>-status"
        # Only the unreadable stamp's stored text differs here, and it still marks.
        _s, _h, body = _get_json(served, f"/explorer/api/entry?id={derive_claim_id(odd)}")
        assert body["entry"]["time"]["stored"] == "<held>-not-a-time"
        assert body["entry"]["redacted"] is True
        _s, _h, body = _get_json(served, "/explorer/api/list?domain=oddstamp")
        assert body["rows"][0]["redacted"] is True
        # A row whose strings are all unchanged is not marked.
        _ordinary(root)
        _s, _h, body = _get_json(served, "/explorer/api/list?domain=console")
        assert body["rows"][0]["redacted"] is False


# ── 11. The real filter, by key not by shape (review round 1, EX10) ──────────


class TestRealFilter:
    """Two strings the console's real filter replaces, built here from pieces
    so that no credential-shaped literal is written anywhere: a bearer-shaped
    string, and a 64-hex string (a sha256 of made-up bytes). Each sits in every
    string field a response carries for an ordinary entry. Neither may be sent
    as stored, and the mark must say so; the entry's own id still opens it."""

    def test_real_filter_holds_both_in_every_field(self, root, served, on):
        bearer = "Bear" + "er " + "Qx7" * 12
        hexed = hashlib.sha256(b"made-up").hexdigest()
        both = f"{bearer} and {hexed}"
        rec = _entry(
            f"made-up text {both}",
            "madeup,realfilter",
            "2026-11-29T12:00:00Z",
            source_instance=hexed,
            vantage=hexed,
            verified_by=[{"kind": hexed, "ref": hexed, "note": both, "checked_at_write": hexed}],
        )
        _write(root, "madeup,realfilter", [rec])
        cid = derive_claim_id(rec)
        assert dashboard_explorer._redact is dashboard.redact_log_line
        status, _h, raw = _req(served, f"/explorer/api/entry?id={cid}")
        assert status == 200
        assert bearer.encode() not in raw and hexed.encode() not in raw
        body = json.loads(raw)
        assert body["entry"]["id"] == cid
        assert body["entry"]["redacted"] is True
        _s, _h, raw = _req(served, "/explorer/api/list?domain=realfilter")
        assert bearer.encode() not in raw and hexed.encode() not in raw
        row = json.loads(raw)["rows"][0]
        assert row["id"] == cid and row["redacted"] is True


# ── 12. A search cannot test a guessed word against hidden content (EX2, EX3) ─


HIDDEN = "zzhiddenword"
NOWHERE = "zznowhereword"
ORACLE_TS = "2026-11-20T15:00:00Z"
ORACLE_DAY = "2026-11-20"


def _oracle_root(root: Path, case: str) -> str:
    """Write one case; return the label tag a label filter uses."""
    _ordinary(root)
    if case.startswith("lived"):
        _write(
            root,
            "lived,madeup,oracle",
            [_entry(f"{HIDDEN} a made-up lived account", "lived,madeup,oracle", ORACLE_TS)],
        )
        if case == "lived-list-present":
            with open(_chron(root) / "protected.jsonl", "w", encoding="utf-8") as f:
                f.write(
                    json.dumps(
                        {"action": "protect", "claim_id": "0" * 64, "stakes_archive_id": "1" * 64}
                    )
                    + "\n"
                )
        return "oracle"
    mem = ExperientialMemory(root=str(_chron(root)))
    path = mem.record_insight(
        domain="madeup,oracleprot",
        content=f"{HIDDEN} a made-up protected record",
        intensity=0.9,
        layer="ground_truth",
        original_timestamp=ORACLE_TS,
    )
    prot = json.loads(Path(path).read_text().splitlines()[-1])
    archive = mem.archive_exchange(
        content="made-up stakes",
        source="human-relay",
        descriptor="made-up",
        vector_id="protected_stakes",
    )["archive_id"]
    designate_protected(
        claim_ref=derive_claim_id(prot),
        stakes_archive_id=archive,
        designated_by="made-up-owner",
        chronicle_root=str(_chron(root)),
        subject="madeup",
        emotion="test",
        reason="made-up designation",
    )
    return "oracleprot"


class TestNoWordOracle:
    @pytest.mark.parametrize("case", ["lived-list-absent", "lived-list-present", "protected"])
    @pytest.mark.parametrize("filt", ["none", "label", "date", "label+date"])
    def test_hidden_word_reads_like_no_word(self, root, served, on, monkeypatch, case, filt):
        fixed = datetime(2026, 12, 2, 17, 0, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(stack_time_mod, "read_clock", lambda: fixed)
        tag = _oracle_root(root, case)
        extra = ""
        if "label" in filt:
            extra += f"&domain={tag}"
        if "date" in filt:
            extra += f"&from={ORACLE_DAY}&to={ORACLE_DAY}"
        s1, _h, hidden = _req(served, f"/explorer/api/search?q={HIDDEN}{extra}")
        s2, _h, nowhere = _req(served, f"/explorer/api/search?q={NOWHERE}{extra}")
        assert s1 == s2 == 200
        assert json.loads(hidden)["rows"] == []
        assert hidden == nowhere


# ── 13. On top of the console's own sections (the dashboard build) ──────────


def _first_event(port: int) -> bytes:
    """The first data line of /events (the stream never ends)."""
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    c.putrequest("GET", "/events", skip_host=True)
    c.putheader("Host", f"127.0.0.1:{port}")
    c.endheaders()
    r = c.getresponse()
    assert r.status == 200
    line = b""
    while not line.startswith(b"data:"):
        line = r.fp.readline()
    c.close()
    return line


class TestBesideTheConsole:
    def test_snapshot_keys_are_the_same_with_the_switch_on(self, root, monkeypatch):
        _ordinary(root)
        off = list(web.build_snapshot())
        monkeypatch.setenv(dashboard_explorer.SWITCH_ENV, "on")
        on = list(web.build_snapshot())
        assert on == off
        assert not [k for k in on if "explorer" in k.lower()]

    def test_events_carry_nothing_of_the_explorer(self, root, served, on):
        _ordinary(root)
        line = _first_event(served)
        assert b"/explorer" not in line
        assert b'"explorer' not in line.lower()

    def test_explorer_answers_carry_no_console_section(self, root, served, on):
        rec = _ordinary(root)
        console_keys = {
            "schema_version",
            "running",
            "governance",
            "seats",
            "stack_time",
            "services",
            "latest",
            "feed",
            "hq_panel",
        }
        for path, keys in (
            ("/explorer/api/list", {"as_of", "order", "rows", "coverage"}),
            ("/explorer/api/search?q=made", {"as_of", "order", "rows", "coverage"}),
            (
                f"/explorer/api/entry?id={derive_claim_id(rec)}",
                {"as_of", "entry", "partial_reasons", "notes"},
            ),
        ):
            status, _h, body = _get_json(served, path)
            assert status == 200, path
            assert set(body) == keys, path
            assert not console_keys & set(body), path

    def test_host_and_origin_guards_agree(self, root, served, on):
        _ordinary(root)
        own = f"http://127.0.0.1:{served}"
        for path in ("/snapshot.json", "/explorer/api/list"):
            status, h, body = _req(served, path, headers={"Host": f"evil.example:{served}"})
            assert status == 403, path
            assert b"host not allowlisted" in body
            assert "access-control-allow-origin" not in h
            status, h, _b = _req(served, path, headers={"Origin": own})
            assert status == 200, path
            assert h["access-control-allow-origin"] == own
            status, h, _b = _req(served, path, headers={"Origin": "http://evil.example"})
            assert status == 200, path
            assert "access-control-allow-origin" not in h
