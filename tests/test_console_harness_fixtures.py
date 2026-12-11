"""The console preview harness (tests/console_harness/) keeps to the console's
own contract, and keeps away from everything live.

1. Every made-up state has exactly the snapshot keys build_snapshot() returns,
   in the same order, with the same schema version: the preview cannot drift
   from what the real server sends.
2. The harness and its fixtures import nothing from sovereign_stack, so the
   harness cannot start a watcher, probe message stores, or spawn a terminal.
3. Served, the harness answers the page's routes with the made-up data and
   refuses every POST, /hq/start included.
4. No fixture string carries a home-folder path or a real host or account name.
"""

from __future__ import annotations

import ast
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from sovereign_stack import dashboard_web as web
from tests.console_harness import fixtures

HARNESS_DIR = Path(__file__).resolve().parent / "console_harness"


@pytest.mark.parametrize("state", fixtures.STATES)
def test_each_state_has_the_live_key_order(state):
    real_keys = list(web.build_snapshot())
    snap = fixtures.snapshot(state, now=1_800_000_000.0)
    assert list(snap) == real_keys
    assert tuple(real_keys) == fixtures.SNAPSHOT_KEYS
    assert snap["schema_version"] == web.SNAPSHOT_SCHEMA_VERSION


@pytest.mark.parametrize("state", fixtures.STATES)
def test_each_state_serialises_and_names_no_real_place(state):
    text = json.dumps(fixtures.snapshot(state, now=1_800_000_000.0))
    text += json.dumps(fixtures.hq_status(state, now=1_800_000_000.0))
    for forbidden in ("/Users/", "/home/", "templetwo", "tony", "anthony", ".sovereign"):
        assert forbidden not in text.lower(), forbidden


@pytest.mark.parametrize("state", fixtures.STATES)
def test_the_short_header_variant_keeps_the_contract(state):
    snap = fixtures.snapshot(state, now=1_800_000_000.0, header="short")
    assert list(snap) == list(fixtures.SNAPSHOT_KEYS)
    if snap["bridge_heartbeat"]:
        assert snap["bridge_heartbeat"]["version"] == "2.0.2"
    assert fixtures.hq_status(state, 1_800_000_000.0, header="short")["listening"] is True


def test_null_sections_are_null_in_the_unknown_state():
    snap = fixtures.snapshot("unknown", now=1_800_000_000.0)
    for key in ("spiral", "self_model", "guardian", "bridge_heartbeat", "running", "seats"):
        assert snap[key] is None
    assert snap["unacked_signals"]["measured"] is False
    assert "unavailable" in snap["stack_time"]


@pytest.mark.parametrize("name", ["fixtures.py", "serve.py"])
def test_the_harness_imports_nothing_from_the_stack(name):
    tree = ast.parse((HARNESS_DIR / name).read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert not any(m.startswith("sovereign_stack") for m in imported), imported


@pytest.fixture
def served():
    from tests.console_harness import serve

    server = serve.build(0, "healthy", True, True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    yield f"http://127.0.0.1:{port}"
    serve.STOPPING.set()
    server.shutdown()
    server.server_close()
    serve.STOPPING.clear()


def _get(url):
    with urllib.request.urlopen(url, timeout=5) as r:
        return r.status, r.read()


def test_served_snapshot_and_refused_posts(served):
    status, body = _get(served + "/snapshot.json")
    assert status == 200 and list(json.loads(body)) == list(fixtures.SNAPSHOT_KEYS)
    status, body = _get(served + "/")
    assert status == 200 and b"/explorer" in body  # the explorer link, as with the switch on
    for path in ("/hq/start", "/hq/input", "/hq/drop", "/actions/ack", "/actions/restart"):
        req = urllib.request.Request(served + path, data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(req, timeout=5)
        assert exc.value.code == 404
    # /hq/resize alone is a counted no-op (200), as the real server answers it.
    req = urllib.request.Request(served + "/hq/resize", data=b"{}", method="POST")
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 200 and b"nothing was resized" in r.read()


def test_state_switch_and_unreachable(served):
    _get(served + "/__harness/state?set=unreachable")
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(served + "/snapshot.json", timeout=5)
    assert exc.value.code == 503
    _get(served + "/__harness/state?set=down")
    _status, body = _get(served + "/snapshot.json")
    assert json.loads(body)["connectivity"]["overall"] == "down"


def test_explorer_switch_answers_as_the_real_one(served):
    """/__harness/explorer?set=off: every /explorer route answers 404 "not
    enabled" (dashboard_explorer.handle's own answer) and the console page
    loses its link; set=on brings both back."""
    _get(served + "/__harness/explorer?set=off")
    try:
        for path in ("/explorer", "/explorer/api/list", "/explorer/api/entry?id=00"):
            with pytest.raises(urllib.error.HTTPError) as exc:
                urllib.request.urlopen(served + path, timeout=5)
            assert exc.value.code == 404
            assert json.loads(exc.value.read())["error"] == "not enabled"
        _status, body = _get(served + "/")
        assert b"/explorer" not in body
    finally:
        _get(served + "/__harness/explorer?set=on")
    status, _body = _get(served + "/explorer/api/list")
    assert status == 200


def test_the_preview_index_links_only_to_this_harness(served):
    """Console V3 S8: /__harness/ is a page of links for a person to click
    through. Every link stays on this harness, and the page names that the data
    is made up."""
    status, body = _get(served + "/__harness/")
    text = body.decode()
    assert status == 200 and "DEMO" in text
    hrefs = re.findall(r'href="([^"]+)"', text)
    assert hrefs and all(h.startswith("/") and not h.startswith("//") for h in hrefs), hrefs
    assert "http" not in text.replace(served, "")
    for state in ("healthy", "stale", "down", "unknown", "empty", "unreachable"):
        assert f"state={state}" in text
    for setting in (
        "layout=classic",
        "layout=observatory",
        "theme=light",
        "motion=reduced",
        "view=record",
        "size=390x844",
    ):
        assert setting in text, setting


def test_go_sets_the_harness_and_writes_only_checked_ss_values(served):
    status, body = _get(
        served
        + "/__harness/go?state=down&header=short&layout=observatory&theme=light&motion=calm&view=mesh"
    )
    text = body.decode()
    assert status == 200
    assert json.loads(_get(served + "/__harness/state")[1])["state"] == "down"
    assert json.loads(_get(served + "/__harness/header")[1])["header"] == "short"
    store = json.loads(re.search(r"var s=(\{[^}]*\})", text).group(1))
    assert store == {"ss-theme": "light", "ss-motion": "calm", "ss-view": "mesh"}
    assert 'location.replace("/?layout=observatory")' in text
    _get(served + "/__harness/go?state=healthy&header=long")


@pytest.mark.parametrize(
    "query",
    [
        "state=nope",
        "theme=%3Cscript%3E",
        "layout=observatory&x=1",
        "size=1x1",
        "view=hq",
        "motion=fast",
    ],
)
def test_go_refuses_any_value_outside_its_list(served, query):
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(served + "/__harness/go?" + query, timeout=5)
    assert exc.value.code == 400
    assert json.loads(_get(served + "/__harness/state")[1])["state"] == "healthy"


def test_the_frame_page_holds_the_console_at_a_listed_size(served):
    status, body = _get(served + "/__harness/frame?size=390x844&layout=observatory")
    text = body.decode()
    assert status == 200
    assert 'src="/?layout=observatory"' in text and 'width="390"' in text and 'height="844"' in text
    with pytest.raises(urllib.error.HTTPError) as exc:
        urllib.request.urlopen(served + "/__harness/frame?size=200x200", timeout=5)
    assert exc.value.code == 400


def test_the_snapshot_hq_panel_follows_the_hq_switch(served):
    """F7 (2026-12-09): with the HQ switch off the made-up snapshot says HQ is
    not running, as /hq/status does (it used to say running)."""
    _get(served + "/__harness/hq?running=0")
    _status, body = _get(served + "/snapshot.json")
    assert json.loads(body)["hq_panel"]["running"] is False
    _status, body = _get(served + "/hq/status")
    assert json.loads(body)["running"] is False
    _get(served + "/__harness/hq?running=1")
    _status, body = _get(served + "/snapshot.json")
    assert json.loads(body)["hq_panel"]["running"] is True


def test_the_feed_sends_only_its_fixed_queries(served):
    """F5 (2026-12-09): /__harness/hq-feed takes only its named queries."""
    status, body = _get(served + "/__harness/hq-feed?q=cpr,da")
    assert status == 200 and json.loads(body)["queued"] == ["cpr", "da"]
    for bad in ("", "?q=", "?q=rm", "?q=cpr,%1b"):
        with pytest.raises(urllib.error.HTTPError) as exc:
            urllib.request.urlopen(served + "/__harness/hq-feed" + bad, timeout=5)
        assert exc.value.code == 400
