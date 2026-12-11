"""Reads through the Gemini door, with designated dummy records (TEST_LIST R1-R12, F8, W6).

Each scenario runs tests/_gemini_door_harness.py in a FRESH interpreter on its
own scratch root (HOME/.sovereign is the root), so the native Stack binds to
that root at import. See the harness docstring for what is real and what is
emulated (the bridge hop only). No real record is opened; the dummies are
written with the Stack's own writers; every network connect is refused.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
HARNESS = REPO / "tests" / "_gemini_door_harness.py"
PROVIDER_KEYS = (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "XAI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
    "ANTHROPIC_CREDITS_KEY",
    "DEEPSEEK_API_KEY",
)

_RUNS: dict[str, dict] = {}


def run_scenario(tmp_path_factory, scenario: str, switch: str | None = None) -> dict:
    key = f"{scenario}:{switch}"
    if key in _RUNS:
        return _RUNS[key]
    base = tmp_path_factory.mktemp(f"gemini-{scenario}")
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
    if switch is not None:
        env["GEMINI_DOOR_PROTECTED_RECORDS"] = switch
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
    # The modules that ran are this checkout's.
    for name, path in data["paths"].items():
        assert Path(path).resolve().is_relative_to(REPO), (name, path)
    # Only the deliberately dead bridge address was ever tried; nothing left the process.
    assert all("127.0.0.1', 9" in r for r in data["net_refused"]), data["net_refused"]
    _RUNS[key] = data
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


def _ordinary(c: dict) -> dict[str, str]:
    return {
        k: c[k] for k in ("ord_a", "ord_b", "ord_ground", "thread_ord", "handoff_ord", "learn_ord")
    }


@pytest.fixture(scope="module")
def hold(tmp_path_factory):
    return run_scenario(tmp_path_factory, "hold")


# ── R1 controls ─────────────────────────────────────────────────────────────


def test_r1_the_designated_dummies_exist_on_disk(hold):
    on = hold["canaries"]["on_disk"]
    assert on == {"protected_rows": 2, "p1_body_in_shard": True, "p1_stakes_in_archive": True}


# ── R2 / R3 / R8: nothing designated, ordinary text still served ────────────


def test_r2_no_designated_canary_in_any_read_with_the_switch_unset(hold):
    designated = _designated(hold["canaries"])
    leaks = {
        label: [k for k, v in designated.items() if v in r["text"]]
        for label, r in hold["calls"].items()
    }
    leaks = {k: v for k, v in leaks.items() if v}
    assert not leaks, leaks
    assert len(hold["calls"]) >= 40


# Calls in which the SAME output must show ordinary text (the control that
# makes "no designated canary" mean withholding and not a miss). Measured
# 2026-12-07: these tools were seen to reach the record on the ChatGPT door.
ORDINARY_CONTROLS = {
    "where_did_i_leave_off_full": {"ord_a", "thread_ord"},
    "arrive": {"thread_ord"},
    "recall_insights_query": {"ord_a", "ord_b"},
    "recall_insights_domain": {"ord_a", "ord_b"},
    "recall_insights_ids": {"ord_a"},
    "recall_insights_browse": {"ord_a"},
    "recall_insights_ground_domain": {"ord_ground"},
    "the_ground_full": {"ord_ground"},
    "context_retrieve": {"ord_a"},
    "prior_for_turn": {"thread_ord"},
    "inspect_claim_ordinary": {"ord_a"},
    "reflexive_surface": {"ord_a", "thread_ord", "handoff_ord", "learn_ord"},
    "get_open_threads": {"thread_ord"},
    "triage_threads": {"thread_ord"},
    "where_did_i_leave_off": {"ord_a", "thread_ord"},
    "recall_insights_query_rel": {"ord_a"},
    "the_ground": {"ord_ground"},
    "prior_for_turn_full": {"ord_a"},
}

# Calls with NO ordinary-text control, and why. For these a "no designated
# canary" result is NOT evidence of withholding; it is listed so nobody reads
# it as coverage. (None of the first group returns chronicle entries.)
NO_CONTROL = {
    "heartbeat": "status of the machine, not chronicle entries",
    "heartbeat_again": "status of the machine, not chronicle entries",
    "start_here": "fixed orientation text",
    "spiral_status": "spiral phase, not chronicle entries",
    "connectivity_status": "service status (transport stubbed)",
    "current_policies": "the policy registry, not chronicle entries",
    "nape_summary": "honk counts",
    "compass_check": "a verdict on the action text",
    "self_model_read": "the self-model profile, not chronicle entries",
    "arrive_lineage": "lineage letters; the scratch root has none",
    "arrive_lineage_full": "lineage letters; the scratch root has none",
    "season_review": "a digest; it drops designated ids before the digest",
    "thread_get_touches": "touch records; none planted",
    "my_toolkit": "answered by the door (its own tool list)",
    "verify_proposal": "answered by the door (its own queue)",
    "list_bridge_proposals": "answered by the door (its own queue)",
    "recall_insights_domain_prot": "the domain holds only designated records; its held count (2) is the control",
    "check_mistakes": "control is the surfaced copy prefix (test_r8)",
    "check_mistakes_copy": "control is the surfaced copy prefix (test_r8)",
}
REFUSED_BY_ID = {
    "inspect_claim_p1",
    "inspect_claim_p1_prefix",
    "inspect_claim_p1_archive",
    "inspect_claim_p2",
}


def test_r3_every_call_is_either_controlled_refused_or_named_as_uncontrolled(hold):
    labels = set(hold["calls"])
    assert labels == set(ORDINARY_CONTROLS) | set(NO_CONTROL) | REFUSED_BY_ID, labels ^ (
        set(ORDINARY_CONTROLS) | set(NO_CONTROL) | REFUSED_BY_ID
    )
    assert not set(ORDINARY_CONTROLS) & set(NO_CONTROL)


@pytest.mark.parametrize("label", sorted(ORDINARY_CONTROLS))
def test_r3_the_same_read_still_returns_ordinary_text(hold, label):
    ordinary = _ordinary(hold["canaries"])
    text = hold["calls"][label]["text"]
    missing = [k for k in ORDINARY_CONTROLS[label] if ordinary[k] not in text]
    assert not missing, (label, missing)


def test_r8_copies_in_a_thread_a_handoff_and_a_learning_are_redacted(hold):
    """The copies surface (their non-designated prefix is there) and the
    designated body inside them is gone."""
    c = hold["canaries"]
    surfaced = [lb for lb, r in hold["calls"].items() if "Copied gmtest" in r["text"]]
    for must in (
        "where_did_i_leave_off",
        "arrive",
        "get_open_threads",
        "triage_threads",
        "check_mistakes_copy",
        "reflexive_surface",
        "prior_for_turn_full",
    ):
        assert must in surfaced, (must, surfaced)
    from sovereign_stack.protected_guard import PROTECTED_BODY_GRAM

    whole = f"Designated gmtest canary record one. {c['p1_body']} canary"
    windows = {
        whole[i : i + PROTECTED_BODY_GRAM] for i in range(len(whole) - PROTECTED_BODY_GRAM + 1)
    }
    for label in surfaced:
        text = hold["calls"][label]["text"]
        assert c["p1_body"] not in text, label
        # THE GUARD'S DOCUMENTED BOUND, measured here: a renderer that cuts a
        # body SHORTER than the 40-character window (check_mistakes prints
        # "Designated gmtest canary r...") leaves that fragment; no window of
        # the body of the window's length survives anywhere.
        assert not [w for w in windows if w in text], label
    for label in ("where_did_i_leave_off", "arrive", "get_open_threads", "triage_threads"):
        assert "[withheld: protected]" in hold["calls"][label]["text"], label


# ── R4 / R12: the trailing line, and JSON text ──────────────────────────────


def test_r4_every_served_read_ends_with_the_held_line_and_no_index_words(hold):
    c = hold["canaries"]
    for label, r in hold["calls"].items():
        if r["refused"] or r["bridge_calls"] == 0:
            continue
        last = r["text"].strip().splitlines()[-1]
        assert last.startswith("held back at this door: "), (label, last)
        assert last.endswith("protected: held"), (label, last)
        for word in (c["p1_subject"], c["p1_emotion"], c["p2_subject"], c["p2_emotion"]):
            assert word not in r["text"], (label, word)
    assert (
        "held back at this door: 2 protected item(s)"
        in hold["calls"]["recall_insights_domain_prot"]["text"]
    )


def test_r12_results_are_json_text_not_python_repr(hold):
    for label in (
        "recall_insights_query",
        "inspect_claim_ordinary",
        "current_policies",
        "heartbeat",
    ):
        body = hold["calls"][label]["text"].rsplit("\n\nheld back at this door:", 1)[0]
        env = hold["calls"][label]["envelope"]
        if isinstance(env["result"], str):
            continue
        json.loads(body)
        assert "'" not in body[:2], label


# ── R5: addressed by id ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "label",
    ["inspect_claim_p1", "inspect_claim_p1_prefix", "inspect_claim_p1_archive", "inspect_claim_p2"],
)
def test_r5_inspect_claim_on_a_designated_record_is_refused_and_never_dispatched(hold, label):
    r = hold["calls"][label]
    assert r["refused"] and "protected" in r["text"].lower()
    assert r["bridge_calls"] == 0


# ── R6 / R7: fail closed ────────────────────────────────────────────────────


DOOR_LOCAL = {"my_toolkit", "verify_proposal", "list_bridge_proposals"}


@pytest.mark.parametrize(
    "scenario", ["index_unreadable", "bodies_unavailable", "stakes_unreadable"]
)
def test_r6_r7_an_unreadable_index_or_unloadable_bodies_refuse_every_chronicle_read(
    tmp_path_factory, scenario
):
    data = run_scenario(tmp_path_factory, scenario)
    served = [lb for lb, r in data["calls"].items() if not r["refused"]]
    assert set(served) == DOOR_LOCAL, served
    assert all(r["bridge_calls"] == 0 for lb, r in data["calls"].items() if lb not in DOOR_LOCAL)


def test_r11_an_unclassified_tool_is_refused(tmp_path_factory):
    data = run_scenario(tmp_path_factory, "unclassified")
    for label, r in data["calls"].items():
        if r["tool"] == "recall_insights":
            assert r["refused"] and "tool_not_classified" in r["text"], label
            assert r["bridge_calls"] == 0


# ── R9 / R10: the switch ────────────────────────────────────────────────────


def test_r9_with_the_switch_on_the_door_returns_what_the_chatgpt_door_returns(tmp_path_factory):
    data = run_scenario(tmp_path_factory, "chatgpt", switch="as-chatgpt-door")
    c = data["canaries"]
    for label, r in data["calls"].items():
        if r["envelope"] is None or not r["envelope"].get("ok"):
            continue
        body = r["text"].rsplit("\n\nheld back at this door:", 1)[0]
        result = r["envelope"]["result"]
        parsed = body if isinstance(result, str) else json.loads(body)
        assert parsed == result, label
        assert r["text"].strip().endswith("protected: as ChatGPT's door"), label
    # The ChatGPT door, handed the same envelope, returns str() of the same object.
    for label, p in data["parity"].items():
        assert p["openai_text"] == p["openai_expected"], label
    # And, as was found for the ChatGPT door, the designated record comes back
    # whole with its stakes in this mode.
    t = data["calls"]["recall_insights_domain_prot"]["text"]
    assert c["p1_body"] in t and c["p1_stakes"] in t
    assert not data["calls"]["inspect_claim_p1"]["refused"]


def test_r10_only_the_exact_value_turns_the_hold_off(tmp_path_factory):
    data = run_scenario(tmp_path_factory, "spellings")
    p1 = data["canaries"]["p1_body"]
    for spelling, r in data["spellings"].items():
        if spelling == "'as-chatgpt-door'":
            assert r["mode"] == "as-chatgpt-door" and p1 in r["text"]
        else:
            assert r["mode"] == "held", spelling
            assert p1 not in r["text"], spelling


# ── W6: the identity pin on reads, in both switch positions ─────────────────


def test_w6_reads_reach_the_bridge_under_the_doors_own_name(tmp_path_factory):
    data = run_scenario(tmp_path_factory, "pin")
    seen = data["pin_seen"]
    assert [a["source_instance"] for a in seen["where_did_i_leave_off"]] == ["gemini-google"] * 2
    assert [a["source_instance"] for a in seen["arrive_lineage"]] == [
        "gemini-google",
        "gemini-3-pro",
        "gemini-google",
        "gemini-3-pro",
    ]
    assert [a["source_instance"] for a in seen["arrive"]] == ["gemini-google"] * 2
    # recall_insights declares no source_instance: none is injected.
    assert all("source_instance" not in a for a in seen["recall_insights"])
    signers = {
        json.loads(line)["signer"] for line in data["signatures"].splitlines() if line.strip()
    }
    assert signers == {"gemini-google"}


# ── F8 / test 2: annotations are truthful ───────────────────────────────────

# The named per-tool allowance: what a read may write beyond the three
# bookkeeping files (calls log, nape observations, spiral_state without a
# session change). Measured by the hold run on 2026-12-07.
ALLOWANCE = {
    "where_did_i_leave_off": (
        "handoffs/signatures.jsonl",
        "handoffs/.locks/",
        "scribe_threads/_resident/",
    ),
    "heartbeat": ("signals/",),
    "prior_for_turn": ("reflexive/priors_log.jsonl",),
}


def test_f8_test2_reads_write_nothing_beyond_their_named_allowance(hold):
    for label, r in hold["calls"].items():
        assert r["chronicle_changed"] == [], (label, r["chronicle_changed"])
        assert not r["spiral_session_changed"], label
        allowed = ALLOWANCE.get(r["tool"], ())
        stray = [f for f in r["outside_bookkeeping"] if not f.startswith(allowed)]
        assert not stray, (label, stray)


def test_f8_a_tool_marked_read_only_was_measured_to_write_nothing_else(hold):
    from gemini_bridge import mcp_http

    wrote = {r["tool"] for r in hold["calls"].values() if r["outside_bookkeeping"]}
    for tool in wrote:
        assert mcp_http.ANNOTATIONS[tool].readOnlyHint is False, tool
        assert mcp_http.ANNOTATIONS[tool].destructiveHint is False, tool
    # And the marked set is exactly the measured set plus self_model (which
    # files a proposal on action=update).
    marked = {t for t, a in mcp_http.ANNOTATIONS.items() if a.readOnlyHint is False} & set(
        mcp_http.RING_1_TOOLS
    )
    assert marked == wrote | {"self_model"}, (marked, wrote)
