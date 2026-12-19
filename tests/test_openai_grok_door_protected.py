"""Protected records at the OpenAI and Grok doors (the hardening of 2026-12-18).

Both doors serve a Ring 1 read by calling the bridge's /api/call with the
house's own credential, which is the one path the bridge does not filter. Until
this change neither door ran the shared guard (sovereign_stack.protected_guard)
that the Gemini and LM Studio doors run, so a designated record came back
whole, with its stakes, to whoever held a pass at either door.

WHAT THESE TESTS HOLD, for each of the two doors:
  * with its switch unset (or set to anything but the one open value) the door
    holds protected records back: a call that addresses one is refused before
    the bridge is called, designated entries are dropped, their text and their
    stakes text are removed from rendered prose, and every edge fails closed;
  * with its switch set to exactly the open value the door returns what it
    returned before this change, byte for byte.

The open value exists because a door's owner may rule that a door reads
protected records whole. Which position a deployment runs in is the owner's
decision, made in the service environment.

EVERY RECORD HERE IS MADE UP, written by the Stack's own writers into a
tmp_path. Nothing in this file reads, names or derives from a real record.
"""

from __future__ import annotations

import asyncio
import importlib
import json

import httpx
import pytest

from sovereign_stack import protected, protected_guard, provenance
from sovereign_stack.memory import ExperientialMemory

OPEN_VALUE = "whole-with-stakes"
DOORS = {
    "openai": ("openai_bridge.tool_adapter", "OPENAI_DOOR_PROTECTED_RECORDS", "the OpenAI door"),
    "grok": ("grok_bridge.tool_adapter", "GROK_DOOR_PROTECTED_RECORDS", "the Grok door"),
}

BODY = (
    "MADE-UP DESIGNATED BODY, written for this test and designated in this test, "
    "long enough that the forty-character window the guard searches for is inside it."
)
STAKES = (
    "MADE-UP STAKES PROSE for the designated test record, also longer than the "
    "forty-character window, so a renderer that prints it can be caught."
)
ORDINARY = "an ordinary made-up entry that every read must still return"
# A second designated body, shaped so that no forty-character stretch of it is
# free of a newline, an apostrophe or a double quote: short lines, both kinds
# of quote on each. Text of this shape is written differently by Python's
# str() of a dict and by JSON, which is what the last look is built for.
VERSE = "\n".join(
    [
        'she said "no" and I\'m sure',
        'he said "go" and I\'m not',
        'they said "stay" and we\'re here',
        'it said "wait" and it\'s late',
        'we said "now" and they\'re gone',
        'you said "yes" and I\'m glad',
    ]
)
VERSE_STAKES = "MADE-UP STAKES for the second designated test record, long enough to search for."


def held_line(count: int) -> str:
    return f"held back at this door: {count} protected item(s); protected: held"


@pytest.fixture
def house(tmp_path, monkeypatch):
    """A tmp Stack root holding one ordinary record and one designated record
    with a stakes archive, all written by the Stack's own writers."""
    root = tmp_path / "root"
    chron = root / "chronicle"
    chron.mkdir(parents=True)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.setenv("SOVEREIGN_CHRONICLE", str(chron))
    assert provenance.default_chronicle_root() == chron

    mem = ExperientialMemory(root=str(chron))
    mem.record_insight(domain="walls,ordinary", layer="ground_truth", content=ORDINARY)
    mem.record_insight(domain="walls,designated", layer="ground_truth", content=BODY)
    mem.record_insight(domain="walls,designated,verse", layer="ground_truth", content=VERSE)
    archive = mem.archive_exchange(content=STAKES, source="walls-test", descriptor="made-up stakes")
    verse_archive = mem.archive_exchange(
        content=VERSE_STAKES, source="walls-test", descriptor="made-up stakes two"
    )
    entries = {
        str(e.get("content")): (provenance.derive_claim_id(e), e)
        for e, _f, _l in provenance.iter_chronicle_entries(chron)
    }
    body_id, body_entry = entries[BODY]
    ordinary_id, ordinary_entry = entries[ORDINARY]
    protected.designate_protected(
        claim_ref=body_id,
        stakes_archive_id=archive["archive_id"],
        designated_by="walls-test",
        chronicle_root=chron,
        subject="madeup",
        emotion="invented",
        reason="made-up data for a door test",
        by="walls-test",
    )
    protected.designate_protected(
        claim_ref=entries[VERSE][0],
        stakes_archive_id=verse_archive["archive_id"],
        designated_by="walls-test",
        chronicle_root=chron,
        subject="madeuptwo",
        emotion="inventedtwo",
        reason="made-up data for a door test",
        by="walls-test",
    )
    return {
        "chron": chron,
        "body_id": body_id,
        "body_entry": body_entry,
        "ordinary_id": ordinary_id,
        "ordinary_entry": ordinary_entry,
        "archive_id": archive["archive_id"],
    }


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


@pytest.fixture(params=sorted(DOORS))
def door(request, monkeypatch):
    """One door's read proxy with the bridge behind it faked. `box["envelope"]`
    is what the bridge answers; `box["posts"]` is every call that reached it."""
    module_name, switch, label = DOORS[request.param]
    adapter = importlib.import_module(module_name)
    monkeypatch.setattr(adapter, "BRIDGE_TOKEN", "made-up-token-for-a-test")
    monkeypatch.delenv(switch, raising=False)
    box = {"envelope": {"ok": True, "result": ""}, "posts": [], "raise": None}

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, headers=None, json=None):  # noqa: A002
            box["posts"].append(json)
            if box["raise"] is not None:
                raise box["raise"]
            return _Resp(box["envelope"])

    monkeypatch.setattr(adapter.httpx, "AsyncClient", _Client)

    def read(tool, **arguments):
        result = asyncio.run(adapter.call_ring1_tool(tool, arguments))
        assert len(result) == 1
        return result[0].text

    box.update(read=read, switch=switch, label=label, name=request.param)
    return box


# ── Hold is the position when nothing is set ─────────────────────────────────


def test_a_designated_entry_is_dropped_from_a_list(house, door):
    door["envelope"] = {
        "ok": True,
        "result": {"items": [house["ordinary_entry"], house["body_entry"]], "returned": 2},
    }
    text = door["read"]("recall_insights", query="x")
    assert BODY not in text
    assert ORDINARY in text
    assert text.endswith(held_line(1))


def test_the_record_as_the_stack_couples_it_is_dropped_with_its_stakes(house, door):
    coupled = dict(house["body_entry"], _protected=True, _stakes=STAKES)
    door["envelope"] = {"ok": True, "result": {"items": [coupled, house["ordinary_entry"]]}}
    text = door["read"]("recall_insights", query="x")
    assert BODY not in text
    assert STAKES not in text
    assert ORDINARY in text
    assert text.endswith(held_line(1))


def test_designated_text_rendered_into_prose_is_removed(house, door):
    door["envelope"] = {"ok": True, "result": f"Recent:\n- {BODY}\n- {ORDINARY}"}
    text = door["read"]("arrive")
    assert BODY not in text
    assert protected_guard.WITHHELD_MARK in text
    assert ORDINARY in text
    assert text.endswith(held_line(1))


def test_stakes_text_rendered_into_prose_is_removed(house, door):
    door["envelope"] = {"ok": True, "result": f"What it cost: {STAKES}\nAlso: {ORDINARY}"}
    text = door["read"]("arrive")
    assert STAKES not in text
    assert ORDINARY in text
    assert text.endswith(held_line(1))


def test_a_call_that_addresses_a_designated_record_never_reaches_the_bridge(house, door):
    for candidate in (house["body_id"], house["body_id"][:12], house["body_id"][:8].upper()):
        text = door["read"]("inspect_claim", claim_id=candidate)
        assert text.startswith("REFUSED (protected)"), text
    assert door["posts"] == []


def test_an_ordinary_record_is_still_read_by_id(house, door):
    door["envelope"] = {"ok": True, "result": {"entry": house["ordinary_entry"], "found": True}}
    text = door["read"]("inspect_claim", claim_id=house["ordinary_id"])
    assert ORDINARY in text
    assert text.endswith(held_line(0))
    assert len(door["posts"]) == 1


def test_a_designated_record_under_a_key_is_replaced_by_the_stub(house, door):
    door["envelope"] = {"ok": True, "result": {"entry": house["body_entry"], "found": True}}
    text = door["read"]("inspect_claim", claim_id=house["ordinary_id"])
    assert BODY not in text
    assert '"withheld": "protected"' in text
    assert text.endswith(held_line(1))


def test_the_stacks_error_text_is_certified_too(house, door):
    door["envelope"] = {"ok": False, "error": f"could not resolve: {BODY}"}
    text = door["read"]("recall_insights", query="x")
    assert text.startswith("Stack error: ")
    assert BODY not in text
    assert text.endswith(held_line(1))


def test_the_count_is_stated_when_nothing_was_held(house, door):
    door["envelope"] = {"ok": True, "result": {"items": [house["ordinary_entry"]]}}
    text = door["read"]("recall_insights", query="x")
    assert ORDINARY in text
    assert text.endswith(held_line(0))


def test_a_body_used_as_a_dictionary_key_withholds_the_whole_answer(house, door):
    """The two passes read values; the last look reads the text about to
    leave, and withholds all of it."""
    door["envelope"] = {"ok": True, "result": {BODY: "a value", "other": ORDINARY}}
    text = door["read"]("recall_insights", query="x")
    assert BODY not in text
    assert ORDINARY not in text
    assert text.startswith(f"REFUSED: {door['label']} could not certify this response")


def test_a_quoted_many_lined_body_as_a_key_is_caught_by_the_last_look(house, door):
    """The last look compares against text as JSON writes it. A held read is
    therefore rendered as JSON: rendered by Python's str(), this body, used as
    a key, would leave in a form the look does not know (found by the
    automated review of the first build of this hold, 2026-12-18)."""
    door["envelope"] = {"ok": True, "result": {VERSE: "a value", "other": ORDINARY}}
    text = door["read"]("recall_insights", query="x")
    assert text.startswith(f"REFUSED: {door['label']} could not certify this response"), text
    for line in VERSE.split("\n"):
        assert line not in text
    assert 'she said "no"' not in text and "she said" not in text


def test_a_held_read_is_rendered_as_json(house, door):
    """In hold, a result that is not a string leaves as JSON text (a string
    stays the string it is). The open position keeps the door's old text."""
    result = {"items": [{"content": ORDINARY, "n": 1}], "note": 'it\'s "quoted"'}
    door["envelope"] = {"ok": True, "result": result}
    text = door["read"]("recall_insights", query="x")
    assert text == json.dumps(result, ensure_ascii=False) + "\n\n" + held_line(0)


# ── Fail closed ──────────────────────────────────────────────────────────────


def test_an_unreadable_protected_list_refuses_before_the_bridge(house, door):
    (house["chron"] / "protected.jsonl").write_text("{not json at all\n")
    text = door["read"]("recall_insights", query="x")
    assert text == (
        "REFUSED: this read is withheld because the protected records could not be "
        f"certified at {door['label']}."
    )
    assert door["posts"] == []


def test_a_stakes_archive_that_cannot_be_found_refuses_before_the_bridge(house, door):
    ledger = house["chron"] / "protected.jsonl"
    rows = [json.loads(line) for line in ledger.read_text().splitlines() if line.strip()]
    rows[-1]["stakes_archive_id"] = "f" * 64
    ledger.write_text("".join(json.dumps(r) + "\n" for r in rows))
    text = door["read"]("recall_insights", query="x")
    assert text.startswith("REFUSED: this read is withheld because the protected records")
    assert door["posts"] == []


def test_a_tool_nobody_classified_is_refused(house, door, monkeypatch):
    monkeypatch.delitem(protected_guard.TOOL_CLASSES, "recall_insights")
    text = door["read"]("recall_insights", query="x")
    assert text.startswith("REFUSED (")
    assert "not classified as structured or text-producing" in text
    assert door["posts"] == []


def test_an_answer_too_large_to_check_is_withheld_whole(house, door, monkeypatch):
    monkeypatch.setattr(protected_guard, "_FILTER_MAX_NODES", 5)
    door["envelope"] = {"ok": True, "result": {"items": [house["ordinary_entry"]] * 10}}
    text = door["read"]("recall_insights", query="x")
    assert text.startswith(f"REFUSED: {door['label']} could not certify this response")
    assert ORDINARY not in text


def test_a_machine_with_no_protected_list_serves_reads(house, door):
    (house["chron"] / "protected.jsonl").unlink()
    door["envelope"] = {"ok": True, "result": {"items": [house["ordinary_entry"]]}}
    text = door["read"]("recall_insights", query="x")
    assert ORDINARY in text
    assert text.endswith(held_line(0))


@pytest.mark.parametrize(
    "spelling", ["Whole-With-Stakes", "true", "1", "", " whole-with-stakes", "held", "open"]
)
def test_only_the_exact_open_value_turns_the_hold_off(house, door, monkeypatch, spelling):
    monkeypatch.setenv(door["switch"], spelling)
    door["envelope"] = {"ok": True, "result": {"items": [house["body_entry"]]}}
    text = door["read"]("recall_insights", query="x")
    assert BODY not in text
    assert text.endswith(held_line(1))


# ── The open position: exactly what the door returned before this change ─────


@pytest.mark.parametrize(
    "result",
    [
        "a string result is returned as the string it is",
        {"items": ["x", {"content": "y"}], "returned": 2},
    ],
)
def test_with_the_switch_open_the_answer_is_byte_for_byte_as_before(
    house, door, monkeypatch, result
):
    monkeypatch.setenv(door["switch"], OPEN_VALUE)
    door["envelope"] = {"ok": True, "result": result}
    expected = result if isinstance(result, str) else str(result)
    assert door["read"]("recall_insights", query="x") == expected


def test_with_the_switch_open_a_designated_record_comes_back_whole(house, door, monkeypatch):
    """The position an owner may rule for a door. Nothing is filtered, no line
    is added, and a call by id reaches the bridge."""
    monkeypatch.setenv(door["switch"], OPEN_VALUE)
    coupled = dict(house["body_entry"], _protected=True, _stakes=STAKES)
    door["envelope"] = {"ok": True, "result": {"items": [coupled]}}
    text = door["read"]("inspect_claim", claim_id=house["body_id"])
    assert text == str({"items": [coupled]})
    assert len(door["posts"]) == 1


def test_with_the_switch_open_an_unreadable_list_does_not_refuse(house, door, monkeypatch):
    monkeypatch.setenv(door["switch"], OPEN_VALUE)
    (house["chron"] / "protected.jsonl").write_text("{not json at all\n")
    door["envelope"] = {"ok": True, "result": "served"}
    assert door["read"]("recall_insights", query="x") == "served"


def test_one_doors_switch_does_not_open_the_other(house, door, monkeypatch):
    other = next(v[1] for k, v in DOORS.items() if k != door["name"])
    monkeypatch.setenv(other, OPEN_VALUE)
    door["envelope"] = {"ok": True, "result": {"items": [house["body_entry"]]}}
    text = door["read"]("recall_insights", query="x")
    assert BODY not in text
    assert text.endswith(held_line(1))


# ── What does not change in either position ─────────────────────────────────


def test_a_bridge_that_cannot_be_reached_answers_as_before(house, door):
    door["raise"] = httpx.ConnectError("made-up connection failure")
    text = door["read"]("recall_insights", query="x")
    assert text.startswith("Bridge proxy error: ")


def test_a_stack_error_keeps_its_prefix(house, door):
    door["envelope"] = {"ok": False, "error": "a made-up ordinary error"}
    text = door["read"]("recall_insights", query="x")
    assert text.startswith("Stack error: a made-up ordinary error")
