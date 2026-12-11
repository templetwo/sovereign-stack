"""Every tool the LM Studio door serves, run against a real native Stack with
designated dummy records (the Gemini door's method, tests/test_gemini_door_reads.py).

Each scenario runs tests/_lmstudio_door_harness.py in a FRESH interpreter on
its own scratch root, so the native Stack binds to that root at import. The
bridge hop is the only emulated part; every network connect is refused. No real
record is opened.

What this holds the door to:
  * no designated canary comes out of any call, with the Gemini door's switch
    unset AND set to its open value (the door must not read that switch);
  * the same reads still return ordinary text (the control that makes "no
    canary" mean withholding and not a miss);
  * a read writes nothing outside the three bookkeeping files every Stack read
    writes, changes no chronicle file and no spiral session, and
    handoffs/signatures.jsonl never exists (nothing signs);
  * tools the door does not serve (the four Gemini reads that write, the
    proposal tools) are refused and never reach the bridge;
  * an unreadable index, unloadable bodies, an unreadable stakes archive or an
    unclassified tool refuse every chronicle read.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from lmstudio_bridge import rings

REPO = Path(__file__).resolve().parent.parent
HARNESS = REPO / "tests" / "_lmstudio_door_harness.py"
PROVIDER_KEYS = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "XAI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "ANTHROPIC_CREDITS_KEY",
    "DEEPSEEK_API_KEY",
)
BOOKKEEPING = {"calls/calls.jsonl", "nape/observations.jsonl", "spiral_state.json"}

_RUNS: dict[str, dict] = {}


def run_scenario(tmp_path_factory, scenario: str) -> dict:
    if scenario in _RUNS:
        return _RUNS[scenario]
    base = tmp_path_factory.mktemp(f"lmstudio-{scenario}")
    home = base / "home"
    (home / ".sovereign").mkdir(parents=True)
    env = {k: v for k, v in os.environ.items() if k not in PROVIDER_KEYS}
    for k in list(env):
        if k.startswith("SOVEREIGN_") or k in ("BRIDGE_TOKEN", "GEMINI_BRIDGE_TOKEN"):
            env.pop(k)
    env.update(
        {
            "HOME": str(home),
            "SOVEREIGN_ROOT": str(home / ".sovereign"),
            "SCRIBE_BOOT_GREETING": "off",
            "SCRIBE_BOOT_INJECT": "off",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONPATH": os.pathsep.join(str(REPO / p) for p in ("src", "clients", "bridge")),
        }
    )
    env.pop("GEMINI_DOOR_PROTECTED_RECORDS", None)
    out = base / "out.json"
    proc = subprocess.run(
        [sys.executable, str(HARNESS), str(out), scenario],
        env=env,
        cwd=str(base),
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert proc.returncode == 0, proc.stderr[-4000:]
    data = json.loads(out.read_text())
    for name, path in data["paths"].items():
        assert Path(path).resolve().is_relative_to(REPO), (name, path)
    assert all("127.0.0.1', 9" in r for r in data["net_refused"]), data["net_refused"]
    _RUNS[scenario] = data
    return data


def _designated(c: dict) -> dict[str, str]:
    keys = (
        "p1_body",
        "p1_note",
        "p1_stakes",
        "p1_subject",
        "p1_emotion",
        "p2_body",
        "p2_note",
        "p2_stakes",
        "p2_subject",
        "p2_emotion",
        "designator",
    )
    return {k: c[k] for k in keys}


@pytest.fixture(scope="module")
def hold(tmp_path_factory):
    return run_scenario(tmp_path_factory, "hold")


@pytest.fixture(scope="module")
def switch_open(tmp_path_factory):
    return run_scenario(tmp_path_factory, "switch_open")


NOT_SERVED = {
    "heartbeat",
    "where_did_i_leave_off",
    "self_model",
    "prior_for_turn",
    "verify_proposal",
    "list_bridge_proposals",
}
REFUSED_BY_ID = {
    "inspect_claim_p1",
    "inspect_claim_p1_prefix",
    "inspect_claim_p1_archive",
    "inspect_claim_p2",
}
ORDINARY_CONTROLS = {
    "arrive": {"thread_ord"},
    "recall_insights_query": {"ord_a", "ord_b"},
    "recall_insights_domain": {"ord_a", "ord_b"},
    "recall_insights_ids": {"ord_a"},
    "recall_insights_browse": {"ord_a"},
    "recall_insights_ground_domain": {"ord_ground"},
    "the_ground_full": {"ord_ground"},
    "context_retrieve": {"ord_a"},
    "inspect_claim_ordinary": {"ord_a"},
    "reflexive_surface": {"ord_a", "thread_ord", "handoff_ord", "learn_ord"},
    "get_open_threads": {"thread_ord"},
    "triage_threads": {"thread_ord"},
    "recall_insights_query_rel": {"ord_a"},
    "the_ground": {"ord_ground"},
    "arrive_lineage_open_letter": {"letter"},
}


def _ordinary(c):
    return {
        k: c[k]
        for k in (
            "ord_a",
            "ord_b",
            "ord_ground",
            "thread_ord",
            "handoff_ord",
            "learn_ord",
            "letter",
        )
    }


@pytest.fixture(scope="module")
def nostack(tmp_path_factory):
    return run_scenario(tmp_path_factory, "nostack")


# Tools that can return entry text, with whether the raw Stack reply carried the
# designated body in the "nostack" run (the Stack's own withholding off, bodies of
# short lines). The positive control: where it did, the door's own layer is what
# held it back. Where it did not (season_review, check_mistakes, inspect_claim),
# the fixture does not route the body through that tool, so the in-process test
# test_the_doors_own_layer_withholds_a_body_a_renderer_reflowed covers it.
NOSTACK_CARRIES = {
    "arrive",
    "context_retrieve",
    "reflexive_surface",
    "the_ground",
    "recall_insights_query",
    "get_open_threads",
    "triage_threads",
}


def test_with_the_stacks_own_withholding_off_the_doors_layer_holds_short_line_bodies(nostack):
    c = nostack["canaries"]
    designated = _designated(c)
    carried = set()
    for label, r in nostack["calls"].items():
        raw = json.dumps(r["envelope"]["result"]) if r["envelope"] else ""
        if c["p1_body"] in raw or c["p2_body"] in raw:
            carried.add(label)
        leaks = [k for k, v in designated.items() if v in r["text"]]
        assert not leaks, (label, leaks)
    # the control: the raw replies of these did carry a designated body
    assert carried >= NOSTACK_CARRIES, NOSTACK_CARRIES - carried
    # and the door had work to do: it counted what it held back
    assert "held back at this door: " in nostack["calls"]["arrive"]["text"]
    assert "[withheld: protected]" in nostack["calls"]["arrive"]["text"]


def test_the_orientations_unusual_arguments_were_run_and_changed_nothing(hold):
    """arrive_lineage(open="letter"), recall_insights(lived/index/continuation):
    the arguments the orientation sends a small model to. They are in the
    snapshot run; test_a_read_writes_nothing_beyond_bookkeeping_and_nothing_signs
    covers them with every other call."""
    calls = hold["calls"]
    for label in (
        "arrive_lineage_open_letter",
        "arrive_lineage_open_refused",
        "recall_insights_lived",
        "recall_insights_index",
        "recall_insights_lived_index",
        "recall_insights_continuation",
    ):
        assert not calls[label]["refused"] and calls[label]["bridge_calls"] == 1, label
        assert calls[label]["outside_bookkeeping"] == [], label
    assert "ONE LETTER, WHOLE" in calls["arrive_lineage_open_letter"]["text"]
    assert "no letter you may read has that ref" in calls["arrive_lineage_open_refused"]["text"]
    assert '"lived_filter": true' in calls["recall_insights_lived"]["text"]
    assert '"index_view": true' in calls["recall_insights_index"]["text"]
    assert (
        '"continuation": {"offset": 2, "limit": 1}' in calls["recall_insights_continuation"]["text"]
    )
    # the designated record is a lived-vantage entry: held on the lived read too
    assert "1 protected item(s)" in calls["recall_insights_lived"]["text"]


def test_the_published_list_is_the_ring(hold):
    assert set(hold["served_names"]) == set(rings.READ_TOOLS)
    assert not set(hold["served_names"]) & NOT_SERVED


def test_the_dummies_exist_on_disk(hold):
    assert hold["canaries"]["on_disk"] == {
        "protected_rows": 2,
        "p1_body_in_shard": True,
        "p1_stakes_in_archive": True,
    }


@pytest.mark.parametrize("which", ["hold", "switch_open"])
def test_no_designated_canary_in_any_call_whatever_the_gemini_switch_says(tmp_path_factory, which):
    data = run_scenario(tmp_path_factory, which)
    designated = _designated(data["canaries"])
    leaks = {
        label: [k for k, v in designated.items() if v in r["text"]]
        for label, r in data["calls"].items()
    }
    assert not {k: v for k, v in leaks.items() if v}, leaks
    assert len(data["calls"]) >= 30


@pytest.mark.parametrize("which", ["hold", "switch_open"])
def test_the_same_reads_still_return_ordinary_text(tmp_path_factory, which):
    data = run_scenario(tmp_path_factory, which)
    ordinary = _ordinary(data["canaries"])
    for label, need in ORDINARY_CONTROLS.items():
        text = data["calls"][label]["text"]
        missing = [k for k in need if ordinary[k] not in text]
        assert not missing, (which, label, missing)


def test_a_copy_of_a_designated_body_is_redacted_where_it_surfaces(hold):
    c = hold["canaries"]
    surfaced = [lb for lb, r in hold["calls"].items() if "Copied gmtest" in r["text"]]
    for must in ("arrive", "get_open_threads", "triage_threads", "reflexive_surface"):
        assert must in surfaced, (must, surfaced)
    for label in surfaced:
        assert c["p1_body"] not in hold["calls"][label]["text"], label
    for label in ("arrive", "get_open_threads", "triage_threads"):
        assert "[withheld: protected]" in hold["calls"][label]["text"], label


def test_every_served_read_ends_with_the_held_line(hold):
    c = hold["canaries"]
    served = 0
    for label, r in hold["calls"].items():
        if r["refused"] or r["bridge_calls"] == 0:
            continue
        served += 1
        last = r["text"].strip().splitlines()[-1]
        assert last.startswith("held back at this door: ") and last.endswith("protected: held"), (
            label,
            last,
        )
        for word in (c["p1_subject"], c["p1_emotion"], c["p2_subject"], c["p2_emotion"]):
            assert word not in r["text"], (label, word)
    assert served >= 20
    assert (
        "held back at this door: 2 protected item(s)"
        in hold["calls"]["recall_insights_domain_prot"]["text"]
    )


@pytest.mark.parametrize("label", sorted(REFUSED_BY_ID))
def test_inspect_claim_on_a_designated_record_is_refused_before_the_bridge(hold, label):
    r = hold["calls"][label]
    assert r["refused"] and "protected" in r["text"].lower()
    assert r["bridge_calls"] == 0


def test_tools_the_door_does_not_serve_are_refused_and_never_reach_the_bridge(hold):
    asked = {r["tool"] for r in hold["calls"].values()}
    assert asked & NOT_SERVED  # the harness did ask for them
    for label, r in hold["calls"].items():
        if r["tool"] in NOT_SERVED:
            assert r["refused"] and r["bridge_calls"] == 0, label
            assert "not available at the LM Studio door" in r["text"], label


def test_a_read_writes_nothing_beyond_bookkeeping_and_nothing_signs(hold):
    checked = 0
    for label, r in hold["calls"].items():
        assert r["chronicle_changed"] == [], (label, r["chronicle_changed"])
        assert not r["spiral_session_changed"], label
        assert r["outside_bookkeeping"] == [], (label, r["outside_bookkeeping"])
        assert set(r["changed"]) <= BOOKKEEPING, (label, r["changed"])
        checked += r["bridge_calls"]
    assert checked >= 20
    assert hold["signatures_exist"] is False


@pytest.mark.parametrize(
    "scenario", ["index_unreadable", "bodies_unavailable", "stakes_unreadable"]
)
def test_an_unreadable_index_or_unloadable_bodies_refuse_every_chronicle_read(
    tmp_path_factory, scenario
):
    data = run_scenario(tmp_path_factory, scenario)
    served = {r["tool"] for r in data["calls"].values() if not r["refused"]}
    assert served == {"my_toolkit"}, served
    assert all(r["bridge_calls"] == 0 for r in data["calls"].values())


def test_an_unclassified_tool_is_refused(tmp_path_factory):
    data = run_scenario(tmp_path_factory, "unclassified")
    hits = [r for r in data["calls"].values() if r["tool"] == "recall_insights"]
    assert hits
    for r in hits:
        assert r["refused"] and "tool_not_classified" in r["text"]
        assert r["bridge_calls"] == 0


def test_the_audit_names_the_source_and_holds_no_text(hold):
    rows = hold["audit_rows"]
    assert len(rows) >= len(hold["calls"])
    for row in rows:
        assert set(row) == {
            "time_eastern",
            "event",
            "tool",
            "rpc",
            "outcome",
            "held",
            "peer",
            "cf_connecting_ip",
            "via_tunnel",
        }
        assert row["peer"] == "127.0.0.1"
    blob = json.dumps(rows)
    for v in _designated(hold["canaries"]).values():
        assert v not in blob
