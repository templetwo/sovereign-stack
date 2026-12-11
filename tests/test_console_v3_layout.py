"""Console V3 (the observatory), step S1: the layout switch.

The classic cockpit was the default through the build: one constant in
layout.js decides it, and the last commit of the build (S9) flipped that one
line to the observatory. Either way, `?layout=classic` and a remembered 'classic' choice still give the
classic layout. These tests pin all of that, plus the rules the console's
static files already keep (no external reference, the explorer's link anchor
present exactly once).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from sovereign_stack import dashboard_explorer
from sovereign_stack.dashboard_web import STATIC_DIR

LAYOUT_JS = STATIC_DIR / "layout.js"
OBS_JS = STATIC_DIR / "observatory.js"
OBS_CSS = STATIC_DIR / "observatory.css"
NEW_FILES = (LAYOUT_JS, OBS_JS, OBS_CSS)
DEFAULT_LINE = re.compile(r"^const CONSOLE_LAYOUT_DEFAULT = '([a-z]+)';$", re.M)


def _html() -> str:
    return (STATIC_DIR / "index.html").read_text()


def test_the_default_is_one_constant_and_it_is_the_observatory():
    # S9, the flip (the owner's pick of 2026-12-08: the new look becomes the
    # default once checked). The classic layout stays one address or one
    # remembered choice away; test_layout_choice_in_both_default_positions
    # pins that for this default.
    found = DEFAULT_LINE.findall(LAYOUT_JS.read_text())
    assert found == ["observatory"], found


def test_layout_js_runs_in_head_before_the_styles():
    html = _html()
    head = html[: html.index("</head>")]
    assert '<script src="/static/layout.js"></script>' in head
    assert head.index("/static/layout.js") < head.index('href="/static/style.css"')
    assert '<link rel="stylesheet" href="/static/observatory.css">' in head
    body = html[html.index("<body>") :]
    assert body.index("/static/app.js") < body.index("/static/observatory.js")


def test_the_explorer_link_anchor_is_present_exactly_once():
    html = _html().encode()
    assert html.count(dashboard_explorer.ANCHOR) == 1
    linked = dashboard_explorer.index_with_link(html)
    assert linked.count(b'href="/explorer"') == 1


def test_the_classic_switch_sits_inside_the_footer_span():
    html = _html()
    footer = html[html.index('<footer class="footer">') : html.index("</footer>")]
    assert 'id="layout-switch"' in footer and 'data-layout-set="observatory"' in footer
    # Still exactly two flex items in the footer: the switch is inside the second span.
    assert footer.count("<span") == 2


@pytest.mark.parametrize("path", NEW_FILES, ids=lambda p: p.name)
def test_new_files_reach_nothing_outside_the_console(path):
    text = path.read_text()
    for needle in (
        "http://",
        "https://",
        "@import",
        "url(",
        "fetch(",
        "XMLHttpRequest",
        "WebSocket",
    ):
        assert needle not in text, f"{path.name}: {needle}"


@pytest.mark.parametrize("path", (LAYOUT_JS, OBS_JS), ids=lambda p: p.name)
def test_new_scripts_store_only_ss_keys(path):
    text = path.read_text()
    keys = re.findall(r"localStorage\.(?:getItem|setItem)\(\s*([A-Za-z_'\"-]+)", text)
    const_keys = re.findall(r"[A-Z_]*KEY\s*=\s*'([^']+)'", text)
    # Every key is passed by a named constant (KEY, VIEW_KEY, ...), never a literal.
    assert keys and all(re.fullmatch(r"[A-Z_]*KEY", k) for k in keys), keys
    assert all(k.startswith("ss-") for k in const_keys), const_keys


_NODE_DRIVER = r"""
// With `node -e`, the arguments after `--` start at argv[1].
const src = process.argv[1];
const cases = JSON.parse(process.argv[2]);
const out = [];
for (const c of cases) {
  const store = new Map(c.stored ? [['ss-layout', c.stored]] : []);
  const attrs = {};
  const events = [];
  const g = {
    window: { location: { search: c.search || '' } },
    document: {
      documentElement: { setAttribute: (k, v) => { attrs[k] = v; }, getAttribute: (k) => attrs[k] },
      dispatchEvent: (e) => { events.push(e.type); },
    },
    localStorage: c.blocked ? {
      getItem: () => { throw new Error('blocked'); }, setItem: () => { throw new Error('blocked'); },
    } : { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => store.set(k, v) },
    URLSearchParams, CustomEvent: class { constructor(t) { this.type = t; } },
  };
  new Function('window', 'document', 'localStorage', 'URLSearchParams', 'CustomEvent', src)(
    g.window, g.document, g.localStorage, g.URLSearchParams, g.CustomEvent);
  const api = g.window.consoleLayout;
  const first = attrs['data-layout'];
  let switched = null;
  if (c.setTo) switched = api.set(c.setTo);
  out.push({ first, now: attrs['data-layout'], stored: store.get('ss-layout') || null, switched, events,
    launched: api.startedByLauncher });
}
console.log(JSON.stringify(out));
"""

_CASES = [
    {},  # nothing asked, nothing remembered: the default
    {"stored": "classic"},
    {"stored": "observatory"},
    {"search": "?layout=classic", "stored": "observatory"},  # the address wins and is remembered
    {"search": "?layout=observatory"},
    {"search": "?layout=bogus", "stored": "classic"},  # an unknown value is ignored
    {"stored": "bogus"},
    {"blocked": True},  # storage blocked: the default, and no error
    {"setTo": "observatory"},
    {"stored": "observatory", "setTo": "observatory"},  # already there: no event
    {"search": "?start=hq"},  # the launcher's address
    {"search": "?layout=observatory&start=hq"},
    {"search": "?start=other"},
]


def _run_layout(default: str) -> list[dict]:
    node = shutil.which("node") or (
        "/opt/homebrew/bin/node" if shutil.which("/opt/homebrew/bin/node") else None
    )
    if not node:
        pytest.skip("node is not installed; the layout logic is checked in a browser instead")
    src = LAYOUT_JS.read_text()
    src = DEFAULT_LINE.sub(f"const CONSOLE_LAYOUT_DEFAULT = '{default}';", src, count=1)
    proc = subprocess.run(
        [node, "-e", _NODE_DRIVER, "--", src, json.dumps(_CASES)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.parametrize("default", ["classic", "observatory"])
def test_layout_choice_in_both_default_positions(default):
    """Now (default classic) and after the flip (default observatory), the
    classic layout stays one address or one remembered choice away."""
    r = _run_layout(default)
    assert r[0]["first"] == default
    assert r[1]["first"] == "classic"
    assert r[2]["first"] == "observatory"
    assert r[3]["first"] == "classic" and r[3]["stored"] == "classic"
    assert r[4]["first"] == "observatory" and r[4]["stored"] == "observatory"
    assert r[5]["first"] == "classic"
    assert r[6]["first"] == default
    assert r[7]["first"] == default
    if default == "classic":
        assert r[8]["switched"] is True and r[8]["now"] == "observatory"
        assert r[8]["stored"] == "observatory" and r[8]["events"] == ["console:layout"]
    assert r[9]["switched"] is False and r[9]["events"] == []


def test_the_launchers_address_is_read_in_head():
    """Item C: `/?start=hq` is read by layout.js, before
    app.js consumes it, so the observatory can open on Overview."""
    r = _run_layout("classic")
    assert [x["launched"] for x in r[:10]] == [False] * 10
    assert r[10]["launched"] is True and r[10]["first"] == "classic"
    assert r[11]["launched"] is True and r[11]["first"] == "observatory"
    assert r[12]["launched"] is False


def test_a_launcher_load_opens_on_overview_without_forgetting_the_view():
    js = (LAYOUT_JS.parent / "observatory.js").read_text()
    fn = js[js.index("function openingView(") : js.index("function apply(")]
    assert "layout.startedByLauncher === true" in fn and "return 'overview'" in fn
    # the opening is applied with keep: the remembered view is not overwritten
    assert "setView(openingView(), { keep: true })" in js
