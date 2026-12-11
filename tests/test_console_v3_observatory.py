"""Console V3 (the observatory), steps S2 and S3: the shell, the views, and the
rules the observatory keeps.

Browser behaviour (the terminal never remounted or resized by a view change,
the keyboard, focus mode, the layout round trip, nothing past the right edge
at four sizes and two header lengths) is checked in a headless browser by
tests/console_harness/shoot.mjs --tour; its receipts are in the build lane.
These tests pin what can be read from the files.
"""

from __future__ import annotations

import re

import pytest

from sovereign_stack.dashboard_web import STATIC_DIR

CSS = (STATIC_DIR / "observatory.css").read_text()
JS = (STATIC_DIR / "observatory.js").read_text()
APP = (STATIC_DIR / "app.js").read_text()
HTML = (STATIC_DIR / "index.html").read_text()


def _block(selector: str) -> str:
    start = CSS.index(selector + " {")
    return CSS[start : CSS.index("}", start)]


DARK = _block(':root[data-layout="observatory"]:not([data-theme="light"])')
LIGHT = _block(':root[data-layout="observatory"][data-theme="light"]')


def _hex(name: str, block: str = DARK) -> str:
    m = re.search(rf"--{name}:\s*(#[0-9a-fA-F]{{6}})\s*;", block)
    assert m, name
    return m.group(1).lower()


def _lum(hex_color: str) -> float:
    def ch(c: int) -> float:
        c = c / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (int(hex_color[i : i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def _ratio(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# Item D: the owner's ruling of 2026-12-08 (a design note of the
# build) that the observatory takes the Stack iPhone app's design language.
# The app's tokens, dark and light, from the iPhone app's design source, as the alignment note lists them.
# `fault` is the console's
# one addition (the app has no red): dark is the design's #F08189, light was
# chosen for 4.5:1 on every light surface.
APP_TOKENS = {
    "ground": ("#191b1b", "#fbfbf7"),
    "surface": ("#222525", "#f0f1eb"),
    "raised": ("#2b2e2e", "#e7e9e2"),
    "line": ("#353939", "#dddfd7"),
    "text": ("#f4f4ef", "#242a25"),
    "muted": ("#a4aaa6", "#666f66"),
    "faint": ("#797f7b", "#747d73"),
    "mint": ("#a5dfc3", "#257654"),
    "mint-bg": ("#243a31", "#e3efe6"),
    "gold": ("#e9bf77", "#8b611e"),
    "gold-bg": ("#3a3225", "#f5ecd9"),
    "blue": ("#a9c5e5", "#406c99"),
    "purple": ("#c7b8e8", "#7a5f9d"),
    "button": ("#f0f1eb", "#26382c"),
    "button-text": ("#202522", "#ffffff"),
    "fault": ("#f08189", "#b0303a"),
}


@pytest.mark.parametrize("name", sorted(APP_TOKENS))
def test_the_observatory_tokens_are_the_apps_in_both_themes(name):
    dark, light = APP_TOKENS[name]
    assert _hex(name, DARK) == dark
    assert _hex(name, LIGHT) == light


# Every text colour the observatory uses for small text, on the surfaces it
# sits on. 4.5:1 is WCAG AA for small text; the design and the note ask that
# contrast be computed, not assumed. Light leaves out the app's `raised`
# (muted and every tint fail there, 4.26 to 4.52): in light the rows inside a
# card are `ground` instead (`--row`), and `raised` is only a hover ground,
# where the text turns to `text`.
TEXT_TOKENS = ("text", "muted", "mint", "gold", "blue", "purple", "fault")
SURFACES = {"dark": ("ground", "surface", "raised"), "light": ("ground", "surface")}


@pytest.mark.parametrize("text", TEXT_TOKENS)
@pytest.mark.parametrize("theme", ["dark", "light"])
def test_observatory_text_meets_aa_contrast(text, theme):
    block = DARK if theme == "dark" else LIGHT
    for surface in SURFACES[theme]:
        ratio = _ratio(_hex(text, block), _hex(surface, block))
        assert ratio >= 4.5, f"{theme}: {text} on {surface}: {ratio:.2f}:1"


def test_the_rows_inside_a_card_pass_in_light():
    assert re.search(r"--row:\s*var\(--ground\)", LIGHT)
    assert re.search(r"--row:\s*var\(--raised\)", DARK)
    assert re.search(r"--bg-raised:\s*var\(--row\)", CSS)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_notices_and_the_main_button_meet_aa_contrast(theme):
    block = DARK if theme == "dark" else LIGHT
    pairs = [
        ("button-text", "button"),
        ("text", "gold-bg"),
        ("text", "mint-bg"),
        ("gold", "gold-bg"),
        ("fault", "gold-bg"),
    ]
    for fg, bg in pairs:
        assert _ratio(_hex(fg, block), _hex(bg, block)) >= 4.5, (theme, fg, bg)


def test_faint_is_never_a_text_colour():
    """The app's faint fails 4.5:1 on every surface in both themes (3.35 to
    4.23), so no observatory rule colours text with it, and the console's
    faint and ghost text tiers take muted."""
    for theme_block in (DARK, LIGHT):
        assert _ratio(_hex("faint", theme_block), _hex("ground", theme_block)) < 4.5
    assert not re.search(r"(^|[;{\s])color:\s*var\(--faint\)", CSS)
    for tier in ("text-faint", "text-ghost", "text-unknown"):
        assert re.search(rf"--{tier}:\s*var\(--muted\)", CSS), tier


def test_unknown_is_neutral_and_red_is_only_the_fault():
    assert re.search(r"--unknown:\s*var\(--muted\)", CSS)
    assert re.search(r"--down:\s*var\(--fault\)", CSS)
    # a missing source is not drawn as a fault in the observatory
    rule = CSS[CSS.index(':root[data-layout="observatory"] .panel-missing {') :]
    assert "color: var(--muted)" in rule[: rule.index("}")]
    # Review round 1, F3: every other absent, unknown, partial or unavailable
    # line that style.css or explorer.css draws in --down has an observatory
    # rule making it neutral (the real server's statuses behind each are named
    # in observatory.css §13). A missing rule turns this red.
    for selector in (
        ".oti-absent-title",  # open_threads_index status "absent"
        ".panel-spiral .spi-foot.is-missing",  # the bridge's counts unavailable
        ".panel-guardian .spi-foot.is-missing",  # expected listeners "absent"/"not_supplied"
        ".obs-reader .ex-partial",  # the reader's "partial read" coverage note
        ".seat-state",  # a registry setting, not health: one voice with the Mesh card
    ):
        assert _neutral_rule(selector), selector
    # F6: the self-model's BLIND SPOT is a category, not a fault: gold.
    assert _rule_colour(".m-blind_spot .mir-cat") == "var(--gold)"
    assert re.search(
        r':root\[data-layout="observatory"\] \.mir-entry\.m-blind_spot \{ border-left-color: var\(--gold\); \}',
        CSS,
    )
    # The two expected-listeners statuses that are a broken file stay a fault.
    assert _rule_colour(".panel-guardian .spi-foot.is-missing.obs-fault") == "var(--fault)"
    # explorer.js gives the partial line its own class; explorer.css has no
    # rule for it, so the /explorer page draws it as before (ex-error).
    assert 'el("p", "ex-error ex-partial", "partial read: " + p)' in EXPLORER_JS
    assert ".ex-partial" not in (STATIC_DIR / "explorer.css").read_text()


def _rule_colour(selector: str) -> str | None:
    """The colour an observatory rule for exactly this selector sets, or None."""
    m = re.search(
        r':root\[data-layout="observatory"\] '
        + re.escape(selector)
        + r"\s*\{[^}]*?(?<![-\w])color:\s*([^;]+);",
        CSS,
    )
    return m.group(1).strip() if m else None


def _neutral_rule(selector: str) -> bool:
    return _rule_colour(selector) in ("var(--muted)", "var(--unknown)", "var(--text)")


def test_system_font_and_no_font_files():
    assert "--obs-font-ui: system-ui, -apple-system" in CSS
    for needle in ("@font-face", "url(", "@import"):
        assert needle not in CSS, needle
    # the bundled monospace stays for times, ids and the terminal
    assert ".run-commit" in CSS and "#hq-term) {\n  font-family: var(--font-mono);" in CSS


def test_the_reading_view_is_called_chronicle():
    assert (
        'data-view="record"><span class="obs-nav-mark" aria-hidden="true">❦</span>Chronicle</button>'
        in HTML
    )
    assert 'id="obs-h-rec">Chronicle</h2>' in HTML
    assert ">Record<" not in HTML and ">RECORD<" not in HTML


def test_classic_never_draws_observatory_elements():
    assert ':root:not([data-layout="observatory"]) .obs-only { display: none !important; }' in CSS
    for el_id in ("obs-rail", "obs-views", "obs-right", "obs-urgent"):
        tag = re.search(rf'<[^>]*id="{el_id}"[^>]*>', HTML)
        assert tag and "obs-only" in tag.group(0), el_id


def _places() -> str:
    start = JS.index("const PLACES = [")
    return JS[start : JS.index("];", start)]


def test_the_observatory_never_moves_the_hq_panel():
    places = _places()
    for forbidden in ("hq-panel", "panel-hq", "hq-term", "col-center", "cockpit"):
        assert forbidden not in places, forbidden
    # And a guard refuses it even if a selector ever reached it.
    assert "holdsTheTerminal(node)" in JS
    # Review round 1 (J): the guard RUN, in Node on a fake page. With the real
    # PLACES, and with PLACES given selectors that reach the HQ panel, its
    # terminal and the Workroom column, observatory.js's own
    # moveIntoObservatory moves none of the three.
    src = JS[JS.index("  const PLACES = [") : JS.index("  function moveBackToClassic(")]
    real, reached = _run_node(
        _MOVE_DRIVER,
        src,
        [
            "",
            "['#hq-panel', 'obs-view-system'], ['#hq-term', 'obs-view-mesh'], "
            "['section.panel-hq', 'obs-right-body'], ['.col-center', 'obs-view-record'], ",
        ],
    )
    for r in (real, reached):
        assert r["panel_parent"] == ".col-center" and r["term_parent"] == "#hq-panel", r
        assert r["center_parent"] is None, r
    assert reached["places"] == real["places"] + 4


def test_every_rail_button_has_a_view_and_every_view_a_button():
    buttons = re.findall(r'class="obs-nav" data-view="([a-z]+)"', HTML)
    sections = re.findall(r'class="obs-view" data-view="([a-z]+)"', HTML)
    views = re.search(r"const VIEWS = \[([^\]]+)\]", JS).group(1)
    js_views = re.findall(r"'([a-z]+)'", views)
    assert buttons == js_views == ["overview", "mesh", "governance", "record", "system"]
    assert sections == js_views[1:]  # Overview is the Workroom column itself


def test_app_announces_each_poll_both_ways():
    assert "new CustomEvent('console:poll', { detail: { ok: true } })" in APP
    assert "new CustomEvent('console:poll', { detail: { ok: false } })" in APP


def test_the_observatory_fetches_nothing_and_stores_only_ss_keys():
    for needle in ("fetch(", "XMLHttpRequest", "EventSource", "WebSocket", "sendBeacon"):
        assert needle not in JS, needle
    keys = re.findall(r"_KEY = '([^']+)'", JS)
    assert keys and all(k.startswith("ss-") for k in keys), keys


def test_the_urgent_count_is_shown_only_when_measured():
    """Item B: open halts + open honk signals, a number only
    when both are measured; otherwise the word "unmeasured", never a zero.
    Title and accessible name say what it counts on both paths."""
    fn = JS[JS.index("function renderUrgent(") : JS.index("function govLineEl(")]
    assert "Number.isInteger(halts) && Number.isInteger(honks)" in fn
    assert "'urgent unmeasured'" in fn
    # title and aria-label are written on every path, not only the measured one
    assert (
        fn.count("box.title = title") == 1 and fn.count("box.setAttribute('aria-label', aria)") == 1
    )
    assert "title = `${URGENT_WHAT}" in fn and fn.count("title = `${URGENT_WHAT}") == 2
    assert "URGENT_WHAT = 'Urgent = open halts + open honk signals" in JS
    # the unmeasured path draws no number
    unmeasured = fn[fn.index("} else {") : fn.index("const sig")]
    assert "String(" not in unmeasured and "0" not in unmeasured
    # never the open-thread backlog
    assert "by_source" not in fn and "thread" not in fn


_URGENT_DRIVER = r"""
// With `node -e`, the arguments after `--` start at argv[1].
const [src, cases] = [process.argv[1], JSON.parse(process.argv[2])];
const vm = require('vm');
const out = [];
for (const c of cases) {
  const classes = new Set();
  const box = { hidden: true, dataset: {}, title: '', children: [], textContent: '',
    classList: { toggle: (k, on) => { if (on) classes.add(k); else classes.delete(k); } },
    setAttribute() {}, appendChild(n) { this.children.push(n); } };
  const ctx = {
    byId: (id) => (id === 'obs-urgent' ? box : null),
    document: { createElement: () => ({ textContent: '' }), createTextNode: (t) => ({ textContent: t }) },
  };
  vm.createContext(ctx);
  vm.runInContext(src + '\nthis.__r = renderUrgent;', ctx);
  ctx.__r({ halts_open: c.halts, honk_counts: { ledger_open: c.honks } }, true);
  out.push({ hot: classes.has('is-hot'), look: classes.has('is-look'), unmeasured: classes.has('is-unmeasured') });
}
process.stdout.write(JSON.stringify(out));
"""


def test_an_open_honk_alone_needs_a_look_and_an_open_halt_is_the_fault():
    """F3: the urgent pill is red only when an open halt is
    counted; open honk signals alone are gold (needs a look); unmeasured is
    neither. Runs observatory.js's own renderUrgent in Node."""
    import json
    import shutil
    import subprocess

    node = shutil.which("node") or (
        "/opt/homebrew/bin/node" if shutil.which("/opt/homebrew/bin/node") else None
    )
    if not node:
        pytest.skip("node is not installed; the browser tour checks the same rule")
    src = JS[
        JS.index("  const URGENT_WHAT = ") : JS.index("  // ── The right rail's governance summary")
    ]
    cases = [
        {"halts": 0, "honks": 0},
        {"halts": 0, "honks": 1},
        {"halts": 1, "honks": 0},
        {"halts": 1, "honks": 2},
        {"halts": None, "honks": 1},
    ]
    proc = subprocess.run(
        [node, "-e", _URGENT_DRIVER, "--", src, json.dumps(cases)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    none, honk_only, halt_only, both, unmeasured = json.loads(proc.stdout)
    assert none == {"hot": False, "look": False, "unmeasured": False}
    assert honk_only == {"hot": False, "look": True, "unmeasured": False}
    assert halt_only == {"hot": True, "look": False, "unmeasured": False}
    assert both == {"hot": True, "look": False, "unmeasured": False}
    assert unmeasured == {"hot": False, "look": False, "unmeasured": True}
    assert _rule_colour(".obs-urgent.is-look b") == "var(--gold)"
    assert _rule_colour(".obs-urgent.is-hot b") == "var(--down)"


def _keyframes(css: str) -> dict:
    """name -> body of every @keyframes block (one level of nested braces)."""
    out = {}
    for m in re.finditer(r"@keyframes\s+([\w-]+)\s*\{", css):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        out[m.group(1)] = css[m.end() : i - 1]
    return out


def test_motion_is_opacity_and_transform_only():
    """S6: every keyframe the observatory defines changes only opacity and
    transform, and every transition it sets names only opacity (or none)."""
    frames = _keyframes(CSS)
    assert set(frames) == {
        "obs-word-in",
        "obs-ring",
        "obs-enter-rise",
        "obs-enter-fade",
        "obs-view-in",
    }
    for name, body in frames.items():
        props = set(re.findall(r"([a-z-]+)\s*:", body))
        assert props <= {"opacity", "transform"}, (name, props)
    for value in re.findall(r"transition:\s*([^;}]+)", CSS):
        value = value.replace("!important", "").strip()
        assert value == "none" or value.startswith("opacity "), value
    assert "transition-property" not in CSS and "transition: all" not in CSS


def test_no_edge_and_no_decoration_moves():
    """No edge animates (the observatory draws none) and the classic loops
    are stopped here whatever the setting."""
    stop = CSS[CSS.index(':root[data-layout="observatory"] :is(.bg-grid') :]
    stop = stop[: stop.index("}")]
    for sel in (
        ".topo-edge",
        ".topo-halo",
        ".status-dot",
        ".ecg-group",
        ".clock-dot",
        ".act-pulse",
        ".bg-grid",
    ):
        assert sel in stop, sel
    assert "animation: none !important" in stop
    for m in re.finditer(r"([^{}]*)\{[^}]*animation:\s*obs-", CSS):
        assert "edge" not in m.group(1), m.group(1)


def test_reduced_wins_and_cues_are_measured_only():
    assert ':root[data-layout="observatory"][data-motion="reduced"] *' in CSS
    assert "@media (prefers-reduced-motion: reduce)" in CSS
    m = JS[JS.index("// ── MOTION (S6)") : JS.index("function onPoll(")]
    assert "matchMedia('(prefers-reduced-motion: reduce)')" in m
    assert "return osReduced && osReduced.matches ? 'reduced' : chosenMotion();" in m
    assert "const MOTION_KEY = 'ss-motion';" in m
    # the first poll, a hidden tab, a failed poll and a layout switch only record
    assert "cue.baseline = true" in m and "if (document.hidden) cue.baseline = true" in m
    assert "if (cue.baseline || cue.newestTs === null)" in m
    assert (
        "else cue.baseline = true;" in JS
        and "cue.baseline = true;  // a layout switch replays nothing" in JS
    )
    # every cap carries its reason
    for cap in ("const CUE_CAP = 6;", "const ENTER_CAP = 8;"):
        i = m.index(cap)
        assert "Reached:" in m[max(0, i - 700) : i], cap


def test_app_changes_for_motion_are_inert_in_classic():
    assert "if (ev.ts != null) row.dataset.ts = String(ev.ts);" in APP
    assert (
        "document.documentElement.getAttribute('data-layout') === 'observatory') { setter(target); return; }"
        in APP
    )
    # Review round 1 (J): the behaviour, not only the wording. app.js's own
    # animateCountUp, RUN in Node: classic counts up over animation frames as
    # before (nothing set at once, one frame asked for); the observatory sets
    # the value at once and asks for no frame.
    classic, observatory = _run_node(
        _COUNTUP_DRIVER, _fn_source("function animateCountUp("), ["classic", "observatory"]
    )
    assert classic == {"set_at_once": [], "frames_asked": 1}, classic
    assert observatory == {"set_at_once": [7], "frames_asked": 0}, observatory
    # The feed rows' data-ts is read by no classic rule or script: only the
    # observatory's change cues read it.
    style = (STATIC_DIR / "style.css").read_text()
    assert "data-ts" not in style
    assert APP.count("dataset.ts") == 1  # where it is set, nowhere read
    assert "row.dataset.ts" in JS


_COUNTUP_DRIVER = r"""
// With `node -e`, the arguments after `--` start at argv[1].
const [src, cases] = [process.argv[1], JSON.parse(process.argv[2])];
const vm = require('vm');
const out = [];
for (const layout of cases) {
  const set = [];
  let frames = 0;
  const ctx = {
    document: { documentElement: { getAttribute: (k) => (k === 'data-layout' ? layout : null) } },
    prefersReducedMotion: () => false,
    performance: { now: () => 0 },
    requestAnimationFrame: () => { frames += 1; return frames; },
  };
  vm.createContext(ctx);
  vm.runInContext(src + '\nthis.__c = animateCountUp;', ctx);
  ctx.__c((v) => set.push(v), 7);
  out.push({ set_at_once: set, frames_asked: frames });
}
process.stdout.write(JSON.stringify(out));
"""


_MOVE_DRIVER = r"""
// With `node -e`, the arguments after `--` start at argv[1].
const [src, cases] = [process.argv[1], JSON.parse(process.argv[2])];
const vm = require('vm');
const out = [];
for (const extra of cases) {
  // A small fake page: the HQ panel holds the terminal inside the Workroom
  // column; every PLACES selector resolves to a node of its own.
  const mkNode = (name) => ({ name, parent: null, kids: [],
    contains(o) { for (let n = o; n; n = n.parent) if (n === this) return true; return false; },
    before() {}, appendChild(k) { k.parent = this; this.kids.push(k); } });
  const nodes = new Map();
  const get = (k) => { if (!nodes.has(k)) nodes.set(k, mkNode(k)); return nodes.get(k); };
  const center = get('.col-center'), panel = get('#hq-panel'), term = get('#hq-term');
  center.appendChild(panel); panel.appendChild(term);
  get('section.panel-hq'); nodes.set('section.panel-hq', panel);
  const ctx = {
    document: { querySelector: (sel) => get(sel), createComment: () => ({ replaceWith() {} }) },
    byId: (id) => get('#' + id),
  };
  vm.createContext(ctx);
  vm.runInContext(src.replace('const PLACES = [', 'const PLACES = [' + extra) + '\nmoveIntoObservatory(); this.__p = PLACES;', ctx);
  out.push({ panel_parent: panel.parent && panel.parent.name, term_parent: term.parent && term.parent.name,
    center_parent: center.parent && center.parent.name, places: ctx.__p.length });
}
process.stdout.write(JSON.stringify(out));
"""


def _run_node(driver: str, src: str, cases: list) -> list:
    import json
    import shutil
    import subprocess

    node = shutil.which("node") or (
        "/opt/homebrew/bin/node" if shutil.which("/opt/homebrew/bin/node") else None
    )
    if not node:
        pytest.skip("node is not installed; the browser tour checks the same rule")
    proc = subprocess.run(
        [node, "-e", driver, "--", src, json.dumps(cases)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_every_panel_has_a_place_in_the_observatory():
    """S3: each classic panel is either in the Workroom column (HQ, ACTIVITY on
    Overview) or listed in PLACES for a view or the right rail. Visibility in a
    real browser is checked by the tour (every_panel_reachable)."""
    places = _places()
    placed = set(re.findall(r"'section\.(panel-[a-z]+)'", places))
    sections = re.findall(
        r'<section class="panel ([a-z-]+)[^"]*"[^>]*aria-labelledby="([a-z-]+)"', HTML
    )
    center = HTML[
        HTML.index('<div class="cockpit-col col-center"') : HTML.index("<!-- ── Column C")
    ]
    unplaced = []
    for cls, label in sections:
        if cls == "obs-gov-summary":
            continue  # the observatory's own panel, already in the right rail
        if cls in placed or f'aria-labelledby="{label}"' in center:
            continue
        unplaced.append(cls)
    assert len(sections) == 17, len(sections)
    assert not unplaced, unplaced
    assert "'#attention-strip', 'obs-right-body'" in places


def test_watchman_says_unknown_in_the_observatory_and_classic_is_unchanged():
    """Item A: the observatory never says a calm word about an
    unknown Watchman reading. It adds its own obs-only line and hides the
    classic one; app.js's renderWatchman is left exactly as it was."""
    fn = JS[
        JS.index("function renderWatchmanState(") : JS.index(
            "// ── NEEDS A LOOK in the observatory"
        )
    ]
    assert "status === 'unknown'" in fn and "sweeps.length" in fn
    assert "'obs-only obs-wm-state obs-wm-unknown'" in fn
    assert "state unknown" in fn
    # no string the observatory draws here carries a calm word
    literals = re.findall(r"'([^'\n]*)'", fn)
    assert not [x for x in literals if re.search(r"\b(quiet|ok|clear|healthy)\b", x, re.I)], (
        literals
    )
    assert ':root[data-layout="observatory"] #watchman-list .wm-empty { display: none; }' in CSS
    # classic keeps its own wording (the classic layout must not change)
    assert "'all quiet — no sweep data yet'" in APP


def test_an_unknown_word_on_the_gold_notice_is_not_muted():
    """muted on gold-bg is 4.44:1 in light, so the notice draws an unknown
    word in the neutral text colour instead."""
    assert _ratio(_hex("muted", LIGHT), _hex("gold-bg", LIGHT)) < 4.5
    assert ".obs-needs-look .att-seg.obs-unknown b { color: var(--text);" in CSS


def _mesh_js() -> str:
    return JS[JS.index("// ── MESH (S4)") : JS.index("function onPoll(")]


def test_the_mesh_draws_no_link_and_infers_nothing():
    """S4: nodes only for connectivity.endpoints and seats.seats; no line
    between any two (the payload measures none); no host, model, load or
    dependency drawn, each said to be not measured."""
    m = _mesh_js()
    for needle in ("createElementNS", "'line'", "'path'", "polyline", "svgEl", "'bridge'"):
        assert needle not in m, needle
    assert "conn.endpoints" in m and "seats.seats" in m
    assert "Not in the payload, so not measured" in m
    for word in ("'host'", "'model placement'", "'GPU and load'", "'dependencies'", "'last seen'"):
        assert word in m, word
    # a seat is a registry entry, never drawn as healthy
    assert "tone: 'obs-st-seat'" in m
    # the classic graph, whose hub is chosen by name, is not drawn here
    assert ':root[data-layout="observatory"] #topology { display: none; }' in CSS


def test_mesh_nodes_are_buttons_updated_in_place():
    m = _mesh_js()
    assert "mk('button', 'obs-mesh-node" in m and "btn.type = 'button'" in m
    assert "mesh.nodes.get(it.key)" in m  # keyed: built once, then updated
    assert (
        "replaceChildren"
        not in m[m.index("function renderBand(") : m.index("function bandMissing(")]
    )
    assert "aria-pressed" in m
    # ages from the payload, never the browser's clock
    assert "Date.now()" not in m and "new Date(" not in m


EXPLORER_JS = (STATIC_DIR / "explorer.js").read_text()
EXPLORER_HTML = (STATIC_DIR / "explorer.html").read_text()


def test_one_reader_two_places():
    """S5: explorer.js exposes one mount used by the /explorer page (its own
    markup, bare ids) and by the console's Chronicle view (built, obs- ids)."""
    assert (
        "window.ChronicleExplorer = Object.freeze({ mount: mount, build: build });" in EXPLORER_JS
    )
    # the page mounts itself only where its own parts are
    assert 'var page = document.getElementById("ex-filters");' in EXPLORER_JS
    assert 'if (page) mount(page.closest(".ex-shell") || document);' in EXPLORER_JS
    # the console mounts it in the observatory's Chronicle view only
    fn = JS[JS.index("function ensureReader(") : JS.index("function onPoll(")]
    assert "layout.current() !== 'observatory'" in fn
    assert "api.build(body, 'obs-')" in fn
    assert "api.mount(body, { prefix: 'obs-', sayOff: true, revealOnOpen: true })" in fn
    assert "if (view === 'record') ensureReader();" in JS


def test_the_console_loads_the_reader_from_static_only_when_needed():
    """The console page names no explorer file (with the switch off it carries
    no trace of the explorer: test_dashboard_explorer.py). observatory.js
    loads /static/explorer.js and .css the first time the Chronicle view
    opens; /static/ is served whatever the switch says, so the reader can say
    the explorer is off (/explorer/explorer.js would 404 then)."""
    assert "explorer" not in HTML.lower()
    fn = JS[JS.index("function loadReaderFiles(") : JS.index("function ensureReader(")]
    assert "js.src = '/static/explorer.js'" in fn and "css.href = '/static/explorer.css'" in fn
    assert "/explorer/explorer.js" not in JS


def test_switched_off_is_only_the_servers_own_answer():
    fn = EXPLORER_JS[EXPLORER_JS.index("function switchedOff(") :]
    fn = fn[: fn.index("}") + 1]
    assert 'res.status === 404 && res.body && res.body.error === "not enabled"' in fn
    # and only in the console: the /explorer page keeps its own error path
    assert EXPLORER_JS.count("opts.sayOff && switchedOff(res)") == 2


def test_the_explorer_page_and_its_policy_are_unchanged():
    from sovereign_stack import dashboard_explorer

    assert '<script src="/explorer/explorer.js"></script>' in EXPLORER_HTML
    assert EXPLORER_HTML.count("<script") == 1  # no inline script
    assert "script-src 'self'" in dashboard_explorer._PAGE_CSP
    assert "frame-ancestors 'none'" in dashboard_explorer._PAGE_CSP
    for needle in (
        "eval(",
        "new Function",
        "innerHTML",
        "outerHTML",
        "insertAdjacentHTML",
        ".write(",
    ):
        assert needle not in EXPLORER_JS, needle


def test_the_unknown_words_matched_still_exist_in_app_js():
    """The observatory marks NEEDS A LOOK segments and the HQ comms line as
    unknown by app.js's own wording. If that wording changes, the neutral tint
    would silently stop; this test turns red first."""
    m = re.search(r"const UNKNOWN_WORDS = new Set\(\[([^\]]+)\]\)", JS)
    words = re.findall(r"'([^']+)'", m.group(1))
    strip = APP[APP.index("function renderAttentionStrip(") :]
    strip = strip[: strip.index("\nfunction ")]
    for w in words:
        assert f"'{w}'" in strip, w
    comms = APP[APP.index("function renderHqComms(") :]
    comms = comms[: comms.index("\nfunction ")]
    assert "'comms unavailable'" in comms
    assert "textContent.startsWith('comms unavailable')" in JS


# ── S7: phone and tablet ──────────────────────────────────────────────────────
# The browser checks (first screen, 44 px targets, nothing cut, the terminal
# not drawn and not resized, the bar keyboard) are the capture tool's --narrow
# audit and --narrow-tour; their receipts are in the build lane.


def _narrow_block() -> str:
    start = CSS.index("@media (max-width: 900px) {", CSS.index("11. Phone and tablet (S7)"))
    end = CSS.index("\n}\n", start)
    return CSS[start:end]


def test_one_breakpoint_for_the_stylesheet_and_the_script():
    assert "window.matchMedia('(max-width: 900px)')" in JS
    assert "11. Phone and tablet (S7)" in CSS and "@media (max-width: 900px) {" in CSS


def test_the_tab_bar_has_the_rails_five_views_and_is_drawn_only_when_narrow():
    tabs = re.findall(r'class="obs-tab" data-view="([a-z]+)"', HTML)
    rail = re.findall(r'class="obs-nav" data-view="([a-z]+)"', HTML)
    assert tabs == rail == ["overview", "mesh", "governance", "record", "system"]
    tag = re.search(r'<nav[^>]*id="obs-tabbar"[^>]*>', HTML).group(0)
    assert "obs-only" in tag and 'aria-label="Console views"' in tag
    assert ':root[data-layout="observatory"] .obs-tabbar { display: none; }' in CSS
    narrow = _narrow_block()
    assert "position: fixed" in narrow and "min-height: 56px" in narrow
    # The reading view keeps the app's name in the bar too.
    assert '<span class="obs-tab-label">Chronicle</span>' in HTML
    # aria-current follows the view on both the rail and the bar.
    assert "document.querySelectorAll('.obs-nav[data-view], .obs-tab[data-view]')" in JS


def test_narrow_hides_the_terminal_and_shows_the_hq_status_line():
    narrow = _narrow_block()
    assert ':root[data-layout="observatory"] #hq-panel { display: none; }' in narrow
    tag = re.search(r'<div[^>]*id="obs-hq-line"[^>]*>', HTML).group(0)
    assert "obs-only" in tag
    # Not a section.panel: the panel count and the every-panel-reachable check
    # are about the console's own panels.
    assert 'class="panel' not in tag
    # The line mirrors the header's own two lines, as text, never as markup.
    mirror = JS[JS.index("function mirrorHqLine()") :]
    mirror = mirror[: mirror.index("\n  }\n")]
    assert "hqMain.textContent" in mirror and "hqSub.textContent" in mirror
    assert "innerHTML" not in mirror


def test_narrow_targets_are_44_px():
    narrow = CSS[CSS.index("@media (max-width: 900px) {", CSS.index("11. Phone and tablet (S7)")) :]
    for rule in (
        ".theme-toggle { width: 44px; height: 44px; }",
        ".chip { min-height: 44px; min-width: 44px; }",
        ".search-input { min-height: 44px; }",
        ".btn-ack { min-height: 44px; min-width: 44px; }",
        ".obs-reader .ex-first { min-height: 44px; }",
    ):
        assert rule in narrow, rule


def test_focus_mode_is_left_when_narrow_through_apps_own_function():
    assert "function leaveFocusWhenNarrow()" in JS
    assert "hqSetFocus(false)" in JS
    assert "NARROW.addEventListener('change', leaveFocusWhenNarrow)" in JS


def test_a_terminal_that_is_not_drawn_posts_no_size_in_the_observatory_only():
    body = APP[APP.index("function hqPostSize(force) {") :]
    body = body[: body.index("\n}\n")]
    guard = body.index("=== 'observatory'")
    # The guard comes before any post, and only the observatory takes it.
    assert guard < body.index("hqPostWithRetry('/hq/resize'")
    assert "if (!host || !host.clientWidth || !host.clientHeight) return false;" in body


# ── Review round 1 (F1 and the J item on text pins): app.js's own hqStart and
# hqPostSize, RUN in Node against a stub page, in both layouts, with the
# terminal's host drawn (800x300) and not drawn (0x0). Every request the two
# functions would send to the shared HQ session is recorded, so this checks
# what they DO, not how they are worded. The browser check of the same rule is
# the capture tool's narrow tour, step launcher_start_not_sent_when_not_drawn.

_HQ_DRIVER = r"""
// With `node -e`, the arguments after `--` start at argv[1].
const [src, cases] = [process.argv[1], JSON.parse(process.argv[2])];
const vm = require('vm');
(async () => {
  const out = [];
  for (const c of cases) {
    const sent = [], notes = [];
    const els = {
      'hq-term': { clientWidth: c.box ? 800 : 0, clientHeight: c.box ? 300 : 0 },
      'obs-hq-start-held': { hidden: true },
      'hq-start': { hidden: false },
    };
    const term = { cols: 80, rows: 24 };  // xterm's default: never fitted
    const ctx = {
      document: { documentElement: { getAttribute: (k) => (k === 'data-layout' ? c.layout : null) },
                  hasFocus: () => true },
      $: (id) => els[id] || null,
      hq: { term, fit: { fit() { if (c.box) { term.cols = 101; term.rows = 21; } } },
            running: c.running, lastPosted: null, forcedThisFrame: false },
      hqPostWithRetry: async (path, body) => { sent.push({ path, body: { ...body } });
        return { ok: false, status: 404, data: { error: 'refused (stub)' } }; },
      hqNote: (t) => notes.push(t),
      hqOpenStream: () => {},
      requestAnimationFrame: () => 0,
    };
    vm.createContext(ctx);
    vm.runInContext(src + '\nthis.__start = hqStart; this.__size = hqPostSize;', ctx);
    if (c.call === 'start') await ctx.__start();
    else ctx.__size(c.force);
    await new Promise((r) => setTimeout(r, 0));
    out.push({ sent, notes, held_shown: els['obs-hq-start-held'].hidden === false });
  }
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
"""


def _fn_source(name: str) -> str:
    start = APP.index(name)
    return APP[start : APP.index("\n}\n", start) + 2]


def _run_hq(cases: list[dict]) -> list[dict]:
    import json
    import shutil
    import subprocess

    node = shutil.which("node") or (
        "/opt/homebrew/bin/node" if shutil.which("/opt/homebrew/bin/node") else None
    )
    if not node:
        pytest.skip("node is not installed; the browser tour checks the same rule")
    src = _fn_source("function hqPostSize(force) {") + _fn_source("async function hqStart() {")
    proc = subprocess.run(
        [node, "-e", _HQ_DRIVER, "--", src, json.dumps(cases)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


def test_the_observatory_never_starts_hq_from_a_terminal_that_is_not_drawn():
    """F1: in the observatory, a start (the launcher's /?start=hq, or the Start
    button) from a terminal with no box sends NO /hq/start and shows the page's
    own line saying HQ was not started here; with a drawn terminal it sends one
    start, at the size just fitted. Classic is unchanged: it sends the start
    with whatever size its terminal holds, as it did before."""
    obs_hidden, obs_drawn, classic_hidden, classic_drawn = _run_hq(
        [
            {"call": "start", "layout": "observatory", "box": False, "running": False},
            {"call": "start", "layout": "observatory", "box": True, "running": False},
            {"call": "start", "layout": "classic", "box": False, "running": False},
            {"call": "start", "layout": "classic", "box": True, "running": False},
        ]
    )
    assert obs_hidden["sent"] == [], obs_hidden
    assert obs_hidden["held_shown"] is True
    assert obs_drawn["sent"] == [{"path": "/hq/start", "body": {"cols": 101, "rows": 21}}]
    assert obs_drawn["held_shown"] is False
    # classic: one start each, with the terminal's own size, no fit added
    for r in (classic_hidden, classic_drawn):
        assert r["sent"] == [{"path": "/hq/start", "body": {"cols": 80, "rows": 24}}], r
        assert r["held_shown"] is False


def test_a_terminal_that_is_not_drawn_sends_no_resize_in_the_observatory_run():
    """The resize half, run: forced or not, a hidden observatory terminal posts
    no /hq/resize; a drawn one does; classic posts as it always did."""
    cases = [
        {"call": "size", "layout": lay, "box": box, "running": True, "force": force}
        for lay in ("observatory", "classic")
        for box in (False, True)
        for force in (False, True)
    ]
    got = {
        (c["layout"], c["box"], c["force"]): r["sent"]
        for c, r in zip(cases, _run_hq(cases), strict=True)
    }
    for force in (False, True):
        assert got[("observatory", False, force)] == []
        assert [x["path"] for x in got[("observatory", True, force)]] == ["/hq/resize"]
        for box in (False, True):
            assert [x["path"] for x in got[("classic", box, force)]] == ["/hq/resize"]


def test_the_page_says_where_hq_is_started_when_the_terminal_is_not_drawn():
    tag = re.search(r'<p[^>]*id="obs-hq-start-held"[^>]*>([^<]*)</p>', HTML)
    assert tag and re.search(r"\shidden[\s>]", tag.group(0)), "hidden until a start is held"
    assert "not started" in tag.group(1) and "classic cockpit" in tag.group(1)
    line = HTML[HTML.index('id="obs-hq-line"') : HTML.index('id="obs-hq-line-main"')]
    assert "classic cockpit" in line and "wider than 900 px" in line


# ── Review round 1 follow-up (F5): xterm's input path, RUN in Node. Whatever
# xterm hands the page (keystrokes, pastes, its own automatic answers to the
# session's terminal queries) goes to /hq/input of the shared session. In the
# observatory a terminal never fitted to a drawn box sends nothing; once
# fitted it sends as classic does, also while a view hides it. Classic always
# sends. The browser check is the narrow tour's
# terminal_queries_not_answered_when_never_fitted step.

_ONDATA_DRIVER = r"""
// With `node -e`, the arguments after `--` start at argv[1].
const [src, cases] = [process.argv[1], JSON.parse(process.argv[2])];
const vm = require('vm');
const out = [];
for (const c of cases) {
  const flushed = [];
  const ctx = {
    document: { documentElement: { getAttribute: (k) => (k === 'data-layout' ? c.layout : null) } },
    hq: { running: true, pending: '', fittedDrawn: c.fitted },
    hqFlushInput: () => { flushed.push(ctx.hq.pending); ctx.hq.pending = ''; },
  };
  vm.createContext(ctx);
  vm.runInContext(src + '\nthis.__d = hqOnData;', ctx);
  ctx.__d('\x1b[1;1R');
  out.push({ sent: flushed });
}
process.stdout.write(JSON.stringify(out));
"""


def test_a_never_fitted_observatory_terminal_sends_no_input():
    cases = [
        {"layout": lay, "fitted": fitted}
        for lay in ("observatory", "classic")
        for fitted in (False, True)
    ]
    got = _run_node(_ONDATA_DRIVER, _fn_source("function hqOnData(data) {"), cases)
    by = {(c["layout"], c["fitted"]): r["sent"] for c, r in zip(cases, got, strict=True)}
    assert by[("observatory", False)] == []
    assert by[("observatory", True)] == ["\x1b[1;1R"]
    assert by[("classic", False)] == ["\x1b[1;1R"] and by[("classic", True)] == ["\x1b[1;1R"]
    # every fit on a drawn box marks the grid as measured
    assert "hq.term.onData(hqOnData);" in APP
    assert APP.count("hq.fittedDrawn = true") == 4
