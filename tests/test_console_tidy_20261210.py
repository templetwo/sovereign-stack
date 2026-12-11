"""Console tidy-up after the V3 go-live (the owner's pick of 2026-12-10).

Items: V3 label, the explorer's time line, the two "proposals" wordings, the
guardian's full command names, the periodic-job feed collapse, and the right
column's edge. Item 5 (latency colours) changed nothing, so it has no test.
"""

from __future__ import annotations

import subprocess

from sovereign_stack import dashboard
from sovereign_stack import dashboard_readers as R
from sovereign_stack import guardian_tools as gt
from sovereign_stack.dashboard_web import STATIC_DIR

APP = (STATIC_DIR / "app.js").read_text()
OBS_JS = (STATIC_DIR / "observatory.js").read_text()
CSS = (STATIC_DIR / "observatory.css").read_text()
HTML = (STATIC_DIR / "index.html").read_text()
EXPLORER_JS = (STATIC_DIR / "explorer.js").read_text()
EXPLORER_HTML = (STATIC_DIR / "explorer.html").read_text()


# 1. version label
def test_header_says_v3():
    assert "OPERATIONS CONSOLE · V3" in HTML
    assert "OPERATIONS CONSOLE · V2" not in HTML


# 2. the explorer time line is labelled as the read time, not a clock
def test_explorer_time_line_says_it_is_when_results_were_read():
    assert "Results read at Stack time: " in EXPLORER_JS
    assert 'box.textContent = "Stack time: "' not in EXPLORER_JS
    assert "Results read at Stack time" in EXPLORER_HTML


# 3. proposals: two different things, two different words
def test_proposal_labels_cannot_read_as_a_mismatch():
    assert "proposal alerts (unacknowledged signals)" in APP
    assert "PROPOSALS SITTING IN QUEUES" in APP
    assert "proposals in queues" in APP
    assert "proposals sitting in queues" in OBS_JS
    assert "proposals waiting" not in OBS_JS
    assert "PROPOSALS WAITING" not in APP


# 4. guardian full names
def test_guardian_probe_asks_lsof_for_full_names(monkeypatch):
    monkeypatch.setattr(R, "_refuse_external_probe", lambda *_a, **_k: None)
    seen = []

    class _Result:
        stdout = ""
        returncode = 0

    monkeypatch.setattr(R.subprocess, "run", lambda argv, **_k: seen.append(argv) or _Result())
    R._guardian_probe()
    lsof = seen[0]
    assert lsof[-2:] == ["+c", "0"], lsof


_HDR = "COMMAND PID USER FD TYPE DEVICE SIZE/OFF NODE NAME"


def test_full_names_parse_and_the_expected_list_still_matches():
    lines = [
        _HDR,
        "ExampleVPNExtension 560 someuser 10u IPv6 0x1 0t0 TCP *:60000 (LISTEN)",
        "rapportd 600 someuser 4u IPv4 0x2 0t0 TCP *:49152 (LISTEN)",
        "example_game 700 someuser 9u IPv4 0x3 0t0 TCP *:27036 (LISTEN)",
    ]
    expected = {"every_interface_commands": ["rapportd", "example_game"], "lan_ports": []}
    status = gt._evaluate_status(lines, {}, expected)
    assert status["issues"] == ["listens on every interface: ExampleVPNExtension"]
    assert gt.issue_key(status["issues"][0]) == ("every_interface", "examplevpnextension")


def test_status_probe_for_sse_also_uses_full_names():
    import inspect

    assert '"+c", "0"' in inspect.getsource(gt._status_async)


# 6. feed: periodic jobs
_RUN, _IDLE = "running", "not running"


def _ev(label, prev, now):
    return dashboard.service_transition_events(label, prev, now)


def test_periodic_clean_swing_is_collapsed():
    lab = "com.templetwo.comms-dispatcher"
    assert _ev(lab, {"state": _IDLE}, {"state": _RUN, "pid": 5}) == []
    assert _ev(lab, {"state": _RUN, "pid": 5}, {"state": _IDLE, "last_exit_code": 0}) == []


def test_periodic_failure_still_shows():
    lab = "com.templetwo.comms-dispatcher"
    out = _ev(lab, {"state": _RUN, "pid": 5}, {"state": _IDLE, "last_exit_code": 2})
    assert out == [(dashboard.CAT_ERROR, "comms-dispatcher ended with exit code 2")]
    # a run that started and failed between two polls: state unchanged, code new
    out = _ev(lab, {"state": _IDLE, "last_exit_code": 0}, {"state": _IDLE, "last_exit_code": 1})
    assert len(out) == 1 and "exit code 1" in out[0][1]
    # the same failure seen again is not repeated every poll
    assert (
        _ev(lab, {"state": _IDLE, "last_exit_code": 1}, {"state": _IDLE, "last_exit_code": 1}) == []
    )


def test_periodic_label_vanishing_is_still_news():
    lab = "com.templetwo.comms-dispatcher"
    out = _ev(lab, {"state": _IDLE}, {"state": None})
    assert out and "→" in out[0][1]


def test_always_on_services_show_every_change():
    lab = "com.templetwo.sovereign-sse"
    assert _ev(lab, {"state": _RUN, "pid": 1}, {"state": _IDLE})[0][0] == dashboard.CAT_DEPLOY
    assert "restarted" in _ev(lab, {"state": _RUN, "pid": 1}, {"state": _RUN, "pid": 2})[0][1]
    assert _ev(lab, {"state": _RUN, "pid": 1}, {"state": _RUN, "pid": 1}) == []


def test_launchctl_reads_whole_state_and_exit_code(monkeypatch):
    class _P:
        returncode = 0
        stdout = "  state = not running\n  last exit code = 3\n"

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _P())
    info = dashboard._launchctl_service_states(["x.y"])["x.y"]
    assert info["state"] == "not running" and info["last_exit_code"] == 3 and info["pid"] is None


# 7. the two scrolling columns each keep room for the scrollbar
def _rule(selector):
    """The one top-level rule body for a selector; fails if there is not exactly one."""
    head = ':root[data-layout="observatory"] ' + selector + " {"
    assert CSS.count("\n" + head) == 1, f"{selector}: expected exactly one rule"
    start = CSS.index("\n" + head) + len(head) + 1
    return CSS[start : CSS.index("}", start)]


def test_each_scrolling_column_has_one_rule_with_gutter_and_padding():
    for sel in (".obs-views", ".obs-right"):
        body = _rule(sel)
        assert "scrollbar-gutter: stable" in body, sel
        assert "padding-right: var(--obs-scroll-pad)" in body, sel
    assert "--obs-scroll-pad" in CSS


def test_narrow_band_gives_the_room_back():
    i = CSS.index("@media (max-width: 1019px)")
    assert "padding-right: 0" in CSS[i:]
