"""
The lived layer: one rule, one filter, one index view, three door pointers,
and a marker header that tells the truth (2026-11-30).

Every store here is a temporary root holding made-up entries. Lived entries
carry distinctive words (the label tag "zebra-orchard", the phrase
"quillfeather lantern") so their ABSENCE from the doors' new text can be
asserted without colliding with the doors' own words.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import _phase4_fixture as fx  # noqa: E402

from sovereign_stack import lived as lived_mod  # noqa: E402
from sovereign_stack.lived import (  # noqa: E402
    FOYER_INDEX_CALL,
    GENTLE_HEADER,
    INDEX_CALL,
    READ_CALL,
    index_row,
    is_lived,
    project_index,
)
from sovereign_stack.witness import format_sentinels  # noqa: E402

# The doors read the owner's name from the owner reader since 2026-12-01;
# these tests pin the text as it read before, so they set the owner's own
# values (tests/conftest.py, owner_as_today).
pytestmark = pytest.mark.usefixtures("owner_as_today")

DISTINCT = ("zebra-orchard", "quillfeather", "lantern")
_BASE = datetime(2026, 1, 1, 9, 0, 0, tzinfo=timezone.utc)


def _ts(day: int, minute: int = 0) -> str:
    return (_BASE + timedelta(days=day, minutes=minute)).isoformat()


def _write(root: Path, entries: list[dict]) -> None:
    """Append entries to <root>/chronicle/insights/<domain-dir>/lived-test.jsonl."""
    for e in entries:
        d = root / "chronicle" / "insights" / e.get("_dir", e["domain"])
        d.mkdir(parents=True, exist_ok=True)
        row = {k: v for k, v in e.items() if k != "_dir"}
        with open(d / "lived-test.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")


def _lived(day: int, n: int = 0, **extra) -> dict:
    e = {
        "timestamp": _ts(day, n),
        "domain": "lived,zebra-orchard",
        "content": f"quillfeather lantern day {day} item {n}",
        "intensity": 0.5,
        "layer": "ground_truth",
    }
    e.update(extra)
    return e


def _plain(day: int, n: int = 0, **extra) -> dict:
    e = {
        "timestamp": _ts(day, n),
        "domain": "work",
        "content": f"ordinary work note {day}-{n}",
        "intensity": 0.5,
        "layer": "hypothesis",
    }
    e.update(extra)
    return e


def _protect(root: Path, entry: dict) -> None:
    """Designate ``entry`` protected with a stakes pointer that does not
    resolve, so the read path returns the stakes-unavailable stand-in (a
    truthy _protected AND _stakes_withheld, with the entry's own timestamp
    kept as a locator: exactly the thing that must never date the block)."""
    from sovereign_stack.protected import append_protected, build_protected_record
    from sovereign_stack.provenance import derive_claim_id

    row = {k: v for k, v in entry.items() if k != "_dir"}
    rec = build_protected_record(
        claim_id=derive_claim_id(row),
        stakes_archive_id="f" * 64,
        designated_by="test-human",
        subject="fixture",
        emotion="calm",
        entry_timestamp=row["timestamp"],
    )
    append_protected(root / "chronicle" / "protected.jsonl", rec)


def _recall(root: Path, **args) -> dict:
    return json.loads(fx.run_door(root, "recall_insights", args))


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    r = tmp_path / ".sovereign"
    fx.build_fixture(r)  # its one sentinel and its activity entry are not lived
    return r


# ── 1. The rule ──────────────────────────────────────────────────────────────


class TestRule:
    @pytest.mark.parametrize(
        "entry",
        [
            {"lived": True},  # (a)
            {"observed_emotion": ["grief"]},  # (b) list
            {"observed_emotion": "joy"},  # (b) string
            {"emotional_intensity": 0},  # (b) zero included
            {"emotional_intensity": 0.7},  # (b) float
            {"vantage": "human_observation"},  # (c)
            {"vantage": "human_attestation"},  # (c)
            {"vantage": "witnessed_account"},  # (c)
            {"domain": "lived"},  # (d)
            {"domain": "lived, zebra-orchard"},  # (d) trimmed
            {"domain": "work,grief"},  # (e)
            {"domain": "in-memoriam"},  # (e)
            {"domain": "a, lived-milestone ,b"},  # (e) trimmed
        ],
    )
    def test_each_rule_alone_selects(self, entry):
        assert is_lived(entry) is True

    @pytest.mark.parametrize(
        "entry",
        [
            {"lived": 1},  # (a) type: 1 is not True
            {"lived": "true"},  # (a) type: a string is not True
            {"lived": False},
            {"observed_emotion": []},  # (b) empty list
            {"observed_emotion": ""},  # (b) empty string
            {"observed_emotion": 3},  # (b) not a list or string
            {"emotional_intensity": True},  # (b) a bool is not a number here
            {"emotional_intensity": "0.5"},  # (b) a numeric string is not a number
            {"emotional_intensity": None},
            {"vantage": "seat-tag"},  # (c) not a lived vantage
            {"vantage": ["human_observation"]},  # (c) not a string
            {"domain": "memory"},  # the tag memory alone does not
            {"domain": "work,lived"},  # lived in a later position alone does not
            {"domain": "Lived"},  # exact, no case change
            {"domain": "GRIEF"},  # exact, no case change
            {"domain": "grieving"},  # whole tags only
            {"domain": ""},
            {"domain": ",,"},
            {},  # no label
            {"domain": None},  # a non-string label
            {"domain": ["lived"]},  # a non-string label
            {"domain": 7},
        ],
    )
    def test_cases_that_do_not_select(self, entry):
        assert is_lived(entry) is False

    @pytest.mark.parametrize("arg", [None, "lived", ["lived"], 3, object()])
    def test_non_dict_never_raises_never_matches(self, arg):
        assert is_lived(arg) is False


# ── 2. The filter ────────────────────────────────────────────────────────────


class TestFilter:
    def _store(self, root: Path) -> None:
        _write(
            root,
            [
                _lived(1),
                _lived(2),
                {**_plain(3), "vantage": "human_attestation", "_dir": "work"},
                {**_plain(4, domain="family,grief"), "_dir": "family,grief"},
                _plain(5),
                _plain(6),
                {**_plain(7), "domain": "work,lived", "_dir": "work,lived"},  # not lived
                {**_plain(8), "domain": "memory", "_dir": "memory"},  # not lived
            ],
        )

    def test_returns_only_lived_and_counts_the_filtered_set(self, root):
        self._store(root)
        out = _recall(root, lived=True, limit=2, order="oldest")
        assert out["lived_filter"] is True
        assert out["total_matched"] == 4
        assert out["returned"] == 2
        assert out["truncated"] is True
        assert out["continuation"] == {"offset": 2, "limit": 2}
        assert all(is_lived(i) for i in out["items"])
        rest = _recall(root, lived=True, limit=2, order="oldest", offset=2)
        assert rest["total_matched"] == 4 and rest["truncated"] is False
        assert rest["continuation"] is None

    def test_combines_with_domain_and_dates(self, root):
        self._store(root)
        by_domain = _recall(root, lived=True, domain="lived")
        assert by_domain["total_matched"] == 2
        by_dates = _recall(
            root, lived=True, start_date=_ts(2)[:10], end_date=_ts(4)[:10], order="oldest"
        )
        assert [i["timestamp"][:10] for i in by_dates["items"]] == [
            _ts(2)[:10],
            _ts(3)[:10],
            _ts(4)[:10],
        ]

    def test_lived_filter_is_always_a_boolean(self, root):
        self._store(root)
        assert _recall(root)["lived_filter"] is False
        assert _recall(root, lived=False)["lived_filter"] is False
        assert _recall(root, lived=True)["lived_filter"] is True

    @pytest.mark.parametrize("bad", [1, "true", None, 0, [True]])
    def test_non_boolean_is_refused_on_direct_dispatch(self, root, bad):
        with pytest.raises(ValueError) as exc:
            fx.run_door(root, "recall_insights", {"lived": bad})
        assert "lived must be a boolean" in str(exc.value)

    def test_paging_the_read_call_walks_every_lived_entry_once_in_time_order(self, root):
        # 64 lived entries (every rule represented) with distinct timestamps,
        # mixed among 40 others. This holds for a store nobody writes to during
        # the walk: a write between pages could shift an offset.
        entries = []
        for i in range(64):
            kind = i % 5
            if kind == 0:
                e = _lived(10 + i)
            elif kind == 1:
                e = {**_plain(10 + i), "lived": True, "_dir": "work"}
            elif kind == 2:
                e = {**_plain(10 + i), "observed_emotion": ["calm"], "_dir": "work"}
            elif kind == 3:
                e = {**_plain(10 + i), "vantage": "witnessed_account", "_dir": "work"}
            else:
                e = {**_plain(10 + i), "domain": "x,in-memoriam", "_dir": "x,in-memoriam"}
            entries.append(e)
        for i in range(40):
            entries.append(_plain(10 + i, 30))
        _write(root, entries)
        seen = []
        offset = 0
        while True:
            page = _recall(root, lived=True, order="oldest", limit=25, offset=offset)
            assert page["total_matched"] == 64
            seen.extend(page["items"])
            if not page["continuation"]:
                break
            offset = page["continuation"]["offset"]
        stamps = [i["timestamp"] for i in seen]
        assert len(seen) == 64
        assert len({i["claim_id"] for i in seen}) == 64
        assert stamps == sorted(stamps)
        assert len(set(stamps)) == 64


# ── 3. The index view ────────────────────────────────────────────────────────


class TestIndex:
    def test_rows_have_exactly_the_keys_and_first_words_as_stored(self, root):
        content = "quillfeather lantern\nline two\twith a tab and  a double space " + "x" * 80
        _write(root, [_lived(1, content=content, intensity=0.95)])
        out = _recall(root, lived=True, index=True)
        assert out["index_view"] is True
        (row,) = out["items"]
        assert set(row) == {"timestamp", "domain", "claim_id", "intensity", "first_words"}
        assert row["first_words"] == content[:100]
        assert len(row["first_words"]) == 100
        assert row["intensity"] == 0.95
        assert row["domain"] == "lived,zebra-orchard"

    def test_index_view_is_always_a_boolean(self, root):
        assert _recall(root)["index_view"] is False
        assert _recall(root, index=False)["index_view"] is False
        assert _recall(root, index=True)["index_view"] is True

    @pytest.mark.parametrize("bad", [1, "yes", None])
    def test_non_boolean_index_is_refused(self, root, bad):
        with pytest.raises(ValueError) as exc:
            fx.run_door(root, "recall_insights", {"index": bad})
        assert "index must be a boolean" in str(exc.value)

    def test_superseded_by_carried_only_when_present_including_a_retirement(self, root):
        from sovereign_stack.provenance import (
            append_supersession,
            build_supersession_record,
            derive_claim_id,
        )

        retired, kept = _lived(1), _lived(2)
        _write(root, [retired, kept])
        rec = build_supersession_record(
            action="retire",
            superseded_id=derive_claim_id(retired),
            reason="fixture",
            by="test",
            predecessor=retired,
        )
        append_supersession(root / "chronicle" / "supersessions.jsonl", rec)
        out = _recall(root, lived=True, index=True, order="oldest")
        first, second = out["items"]
        assert "_superseded_by" in first and first["_superseded_by"] is None
        assert "_superseded_by" not in second

    def test_with_ids_false_still_puts_the_derived_claim_id_on_every_row(self, root):
        # Round 1 (F1, HQ's ruling): every index row carries claim_id. With
        # with_ids=false the item has none, so it is derived from the FULL item
        # before projecting. The expected id is computed here from the entry
        # as written to the store, not from anything the projection produced.
        from sovereign_stack.provenance import derive_claim_id

        entries = [
            _lived(1),
            _lived(2, content="quillfeather lantern\twith\n  odd space"),
            _lived(3),
        ]
        _write(root, entries)
        out = _recall(root, lived=True, index=True, order="oldest", with_ids=False)
        assert len(out["items"]) == 3
        for row, e in zip(out["items"], entries, strict=True):
            assert set(row) == {"timestamp", "domain", "claim_id", "intensity", "first_words"}
            expected = derive_claim_id(
                {"timestamp": e["timestamp"], "domain": e["domain"], "content": e["content"]}
            )
            assert row["claim_id"] == expected
        # The non-index call with with_ids=false carries no id (unchanged).
        plain = _recall(root, lived=True, order="oldest", with_ids=False)
        assert all("claim_id" not in it for it in plain["items"])

    def test_with_ids_true_keeps_the_items_own_claim_id(self, root):
        from sovereign_stack.provenance import derive_claim_id

        e = _lived(1)
        _write(root, [e])
        (row,) = _recall(root, lived=True, index=True)["items"]
        assert row["claim_id"] == derive_claim_id(
            {"timestamp": e["timestamp"], "domain": e["domain"], "content": e["content"]}
        )
        # An item that already carries a claim_id keeps it (never re-derived).
        assert index_row({"claim_id": "c" * 64, "content": "x"})["claim_id"] == "c" * 64

    def test_with_ids_false_protected_item_is_identical_to_the_non_index_call(self, root):
        e = _lived(1)
        _write(root, [e, _lived(2)])
        _protect(root, e)
        plain = _recall(root, lived=True, order="oldest", with_ids=False)
        idx = _recall(root, lived=True, index=True, order="oldest", with_ids=False)
        assert plain["items"][0]["_protected"] is True
        assert idx["items"][0] == plain["items"][0]
        assert "claim_id" in idx["items"][1]

    def test_protected_stand_in_is_identical_to_the_non_index_call(self, root):
        e = _lived(1)
        _write(root, [e, _lived(2)])
        _protect(root, e)
        plain = _recall(root, lived=True, order="oldest")
        idx = _recall(root, lived=True, index=True, order="oldest")
        assert plain["items"][0]["_protected"] is True
        assert "_stakes_withheld" in plain["items"][0]
        assert idx["items"][0] == plain["items"][0]
        assert set(idx["items"][1]) == {
            "timestamp",
            "domain",
            "claim_id",
            "intensity",
            "first_words",
        }

    @pytest.mark.parametrize(
        "item",
        [
            {"_protected": True, "_stakes": "s", "content": "c", "timestamp": "t"},
            {"_protected": True, "content": "c"},
            {"_stakes_withheld": True, "content": "c"},  # the key alone
            {"_stakes_withheld": False, "content": "c"},  # presence, not truth
            {"_stakes": None, "content": "c"},  # presence, not truth
        ],
    )
    def test_any_protected_mark_is_never_projected(self, item):
        (out,) = project_index([item])
        assert out is item

    def test_non_string_content_gives_empty_first_words(self):
        # Through the projection helper directly: a non-string content cannot
        # be stored and read back through the claim-id derivation reliably.
        for content in (None, 42, ["a"], {"k": "v"}):
            assert (
                index_row({"timestamp": "t", "domain": "d", "content": content})["first_words"]
                == ""
            )
        assert index_row({"timestamp": "t"})["first_words"] == ""

    def test_index_combines_with_lived(self, root):
        _write(root, [_lived(1), _plain(2), _lived(3)])
        out = _recall(root, lived=True, index=True, order="oldest")
        assert out["total_matched"] == 2
        assert [r["first_words"] for r in out["items"]] == [
            "quillfeather lantern day 1 item 0",
            "quillfeather lantern day 3 item 0",
        ]


# ── 4. The doors ─────────────────────────────────────────────────────────────


def _full(root: Path) -> str:
    return fx.run_door(
        root,
        "where_did_i_leave_off",
        {"consume": False, "source_instance": "lived-reader", "full_content": False},
    )


def _foyer(root: Path) -> str:
    return fx.run_door(root, "arrive", {})


def _gentle(root: Path) -> str:
    return fx.run_door(root, "arrive_lineage", {"source_instance": "lived-reader"})


def _block(text: str) -> list[str]:
    lines = text.splitlines()
    i = lines.index(lived_mod.FULL_HEADER)
    return lines[i : i + 4]


def _foyer_line(text: str) -> str:
    (line,) = [ln for ln in text.splitlines() if ln.startswith(lived_mod.FOYER_PREFIX)]
    return line


def _assert_no_entry_words(lines) -> None:
    joined = "\n".join(lines) if isinstance(lines, list) else lines
    for w in DISTINCT:
        assert w not in joined


@pytest.fixture
def made_up_owner(owner_as_today, monkeypatch):
    """The door tests below are about counts, dates and the exact calls, not
    about whose name is printed, so they run with the made-up owner the suite
    uses elsewhere (tests/test_owner.py). It is set after owner_as_today, so it
    wins. Nothing here is a real person or place. The doors with the real
    owner's values are checked in tests/test_owner.py."""
    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
    monkeypatch.setenv("SOVEREIGN_HOUSE_NAME", "the Lantern House")
    monkeypatch.setenv("SOVEREIGN_OWNER_PRONOUNS", "she/her/her")


@pytest.mark.usefixtures("made_up_owner")
class TestDoors:
    def test_full_block_and_foyer_line_carry_n_dates_and_exact_calls(self, root):
        _write(root, [_lived(4), _lived(40), _plain(41), _lived(70)])
        block = _block(_full(root))
        assert block == [
            "━━━ THE LIVED LAYER (Mara Quill's own account, kept at full weight) ━━━",
            f"  3 entries, {_ts(4)[:10]} to {_ts(70)[:10]}.",
            "  The index, date and first words of each:  "
            'recall_insights(lived=true, index=true, order="oldest", limit=100, offset=0)',
            "  To read them whole, in order:             "
            'recall_insights(lived=true, order="oldest", limit=25, offset=0)',
        ]
        _assert_no_entry_words(block)
        line = _foyer_line(_foyer(root))
        assert line == (
            f"  The lived layer (Mara Quill's own account): 3 entries, {_ts(4)[:10]} to "
            f'{_ts(70)[:10]}. Index: recall_insights(lived=true, index=true, order="oldest", '
            "limit=100)"
        )
        _assert_no_entry_words(line)

    def test_call_constants_are_the_exact_strings(self):
        assert INDEX_CALL == (
            'recall_insights(lived=true, index=true, order="oldest", limit=100, offset=0)'
        )
        assert READ_CALL == 'recall_insights(lived=true, order="oldest", limit=25, offset=0)'
        assert FOYER_INDEX_CALL == (
            'recall_insights(lived=true, index=true, order="oldest", limit=100)'
        )
        assert lived_mod.GENTLE_LINE == (
            "Mara Quill's own account of her life is kept here, whole. It is one call away "
            'when you are ready: recall_insights(lived=true, index=true, order="oldest")'
        )

    def test_singular(self, root):
        _write(root, [_lived(9)])
        assert _block(_full(root))[1] == f"  1 entry, {_ts(9)[:10]}."
        assert f"1 entry, {_ts(9)[:10]}. Index: " in _foyer_line(_foyer(root))

    def test_zero_still_prints_both_calls(self, root):
        block = _block(_full(root))
        assert block[1] == "  0 entries so far."
        assert INDEX_CALL in block[2] and READ_CALL in block[3]
        assert _foyer_line(_foyer(root)) == (
            "  The lived layer (Mara Quill's own account): 0 entries so far. Index: "
            + FOYER_INDEX_CALL
        )

    def test_count_that_cannot_be_read_renders_in_place_never_zero(self, root):
        _write(root, [_lived(1)])
        with mock.patch.object(lived_mod, "gather_lived", side_effect=RuntimeError("boom")):
            full = _full(root)
            foyer = _foyer(root)
        block = _block(full)
        assert block[1] == "  The lived layer could not be counted at this door (see AS OF)."
        assert INDEX_CALL in block[2] and READ_CALL in block[3]
        assert "lived_layer unavailable" in full  # AS OF names it
        assert _foyer_line(foyer) == (
            "  The lived layer (Mara Quill's own account): count unavailable this call "
            "(see AS OF). Index: " + FOYER_INDEX_CALL
        )
        assert "lived_layer unavailable" in foyer
        assert "0 entries" not in full and "0 entries" not in foyer

    def test_gentle_door_prints_the_fixed_line_and_never_recalls(self, root):
        from sovereign_stack.memory import ExperientialMemory

        _write(root, [_lived(1)])
        with mock.patch.object(
            ExperientialMemory, "recall_insights", side_effect=AssertionError("gentle recalled")
        ) as spy:
            text = _gentle(root)
        assert spy.call_count == 0  # not called at all, not merely swallowed
        assert "Freshness: incomplete" not in text
        assert lived_mod.GENTLE_LINE in text.splitlines()
        assert "lived_layer" not in text
        assert "1 entry" not in text
        _assert_no_entry_words(text)

    def test_gentle_line_sits_next_to_the_descent_calm_line(self, root):
        from sovereign_stack.descent import CALM_LINE

        fx.plant_close_store(root)
        lines = _gentle(root).splitlines()
        # Round 1 (F5): its own soft heading, the line, a blank, the same
        # shape as THE DESCENT's calm form directly above it.
        c = lines.index(CALM_LINE)
        assert lines[c + 1 : c + 5] == ["", GENTLE_HEADER, lived_mod.GENTLE_LINE, ""]

    def test_gentle_heading_has_no_count_no_dates(self, root):
        _write(root, [_lived(1), _lived(2)])
        lines = _gentle(root).splitlines()
        assert GENTLE_HEADER == "━━━ THE LIVED LAYER ━━━"
        i = lines.index(GENTLE_HEADER)
        assert lines[i : i + 3] == [GENTLE_HEADER, lived_mod.GENTLE_LINE, ""]
        import re

        assert not re.search(r"\d", GENTLE_HEADER)
        assert lived_mod.FULL_HEADER not in lines

    def test_protected_entries_never_date_the_block_even_past_a_full_page(self, root):
        # 60 lived entries: the 26 oldest and the 26 newest are protected, so
        # the first 25 read from EITHER end are all protected (and the 26th
        # too). Only entries 27..34 (1-based) may date the block.
        entries = [_lived(i) for i in range(60)]
        _write(root, entries)
        for e in entries[:26] + entries[34:]:
            _protect(root, e)
        block = _block(_full(root))
        assert block[1] == f"  60 entries, {_ts(26)[:10]} to {_ts(33)[:10]}."
        assert f"60 entries, {_ts(26)[:10]} to {_ts(33)[:10]}." in _foyer_line(_foyer(root))

    def test_every_lived_entry_protected_prints_no_dates(self, root):
        entries = [_lived(1), _lived(2), _lived(3)]
        _write(root, entries)
        for e in entries:
            _protect(root, e)
        block = _block(_full(root))
        assert block[1] == "  3 entries; dates not shown (every entry is protected)."
        assert INDEX_CALL in block[2] and READ_CALL in block[3]
        assert "3 entries; dates not shown (every entry is protected). Index: " in _foyer_line(
            _foyer(root)
        )

    def test_one_protected_entry_alone(self, root):
        e = _lived(1)
        _write(root, [e])
        _protect(root, e)
        assert _block(_full(root))[1] == "  1 entry; date not shown (it is protected)."
        assert "1 entry; date not shown (it is protected). Index: " in _foyer_line(_foyer(root))

    # ── Round 1, F3: an entry with no usable timestamp never supplies a date ──

    def test_undated_entries_are_skipped_and_still_counted(self, root):
        no_key = {k: v for k, v in _lived(0).items() if k != "timestamp"}
        empty = _lived(0, 1, timestamp="")
        short = _lived(0, 2, timestamp="2026-1")
        _write(root, [no_key, empty, short, _lived(5), _lived(9)])
        block = _block(_full(root))
        assert block[1] == f"  5 entries, {_ts(5)[:10]} to {_ts(9)[:10]}."
        assert f"5 entries, {_ts(5)[:10]} to {_ts(9)[:10]}. Index: " in _foyer_line(_foyer(root))

    def test_no_entry_can_supply_a_date(self, root):
        no_key = {k: v for k, v in _lived(0).items() if k != "timestamp"}
        _write(root, [no_key, _lived(0, 1, timestamp="")])
        assert _block(_full(root))[1] == "  2 entries; dates not shown."
        assert "2 entries; dates not shown. Index: " in _foyer_line(_foyer(root))

    def test_one_undated_entry_alone(self, root):
        _write(root, [_lived(0, timestamp="")])
        assert _block(_full(root))[1] == "  1 entry; date not shown."
        assert "1 entry; date not shown. Index: " in _foyer_line(_foyer(root))

    def test_non_string_timestamps_never_date_the_block(self):
        # Through gather_lived with a canned reader: the library's own sort
        # cannot order a non-string timestamp beside string ones, so a real
        # store cannot hold this case for the door to read.
        class Reader:
            def __init__(self, items):
                self.items = items
                self.calls = 0

            def recall_insights(self, *, lived, order, limit, offset, envelope):
                self.calls += 1
                seq = self.items if order == "oldest" else list(reversed(self.items))
                return {"items": seq[offset : offset + limit], "total_matched": len(seq)}

        items = [{"timestamp": 20260101}, {"timestamp": None}, {"timestamp": ["x"]}]
        out = lived_mod.gather_lived(Reader(items))
        assert out["oldest"] is None and out["newest"] is None
        assert out["all_protected"] is False
        assert lived_mod._span(out) == "3 entries; dates not shown."
        dated = items + [{"timestamp": _ts(3)}, {"timestamp": 7}]
        out = lived_mod.gather_lived(Reader(dated))
        assert (out["oldest"], out["newest"]) == (_ts(3)[:10], _ts(3)[:10])
        # Protected and undated together, nothing usable: not every entry is
        # protected, so the undated wording.
        mixed = [{"timestamp": _ts(1), "_protected": True}, {"timestamp": ""}]
        assert lived_mod._span(lived_mod.gather_lived(Reader(mixed))) == (
            "2 entries; dates not shown."
        )
        # Every entry protected: the original wording stands.
        allp = [{"timestamp": _ts(1), "_protected": True}]
        assert lived_mod._span(lived_mod.gather_lived(Reader(allp))) == (
            "1 entry; date not shown (it is protected)."
        )

    # ── Round 1, F2: at most four store scans at the full door and the foyer ──

    def test_full_and_foyer_make_at_most_four_store_scans(self, root):
        from sovereign_stack.memory import ExperientialMemory

        # Unprotected, dated lived entries at both ends, plain ones between.
        _write(root, [_lived(1), _plain(2), _plain(3), _lived(4), _lived(8)])
        # The first full door of a process also starts the resident scribe, which
        # reads the store twice more. That predates this build and is not the
        # door's own gather, so one warm-up call is made before the spy is armed.
        # Without it this test passed only when an earlier test had already
        # started the scribe (found by the reviewer's re-run at 92fbf0c).
        _full(root)
        real = ExperientialMemory.recall_insights
        counts = {}
        for door, run in (("full", _full), ("foyer", _foyer)):
            with mock.patch.object(
                ExperientialMemory, "recall_insights", autospec=True, side_effect=real
            ) as spy:
                text = run(root)
            counts[door] = spy.call_count
            # The dated line really rendered (an empty layer would pass at 3).
            assert f"3 entries, {_ts(1)[:10]} to {_ts(8)[:10]}." in text
            assert spy.call_count <= 4, (door, spy.call_count)
        with mock.patch.object(
            ExperientialMemory, "recall_insights", autospec=True, side_effect=real
        ) as spy:
            _gentle(root)
        counts["gentle"] = spy.call_count
        assert counts["gentle"] == 0
        print("store scans per door:", counts)

    def test_block_sits_directly_after_the_marker_rows(self, root):
        _write(root, [_lived(1)])
        lines = _full(root).splitlines()
        i = lines.index(lived_mod.FULL_HEADER)
        assert lines[i - 1] == ""
        assert any(ln.startswith("━━━ MARKERS (") for ln in lines[i - 4 : i])

    def test_nothing_is_removed_lived_markers_still_show(self, root):
        # His rulings are lived entries; an arriving seat must keep seeing them
        # in the marker rows. Since the runway (2026-12-01, his ruling that
        # day) the row shows the entry's date and label and how to read it,
        # never its words: the row stays, the content does not print.
        _write(root, [_lived(500, intensity=0.97, content="quillfeather lantern ruling")])
        text = _full(root)
        lines = text.splitlines()
        h = next(i for i, ln in enumerate(lines) if ln.startswith("━━━ MARKERS ("))
        assert "lived entry · label: " in lines[h + 1]
        assert "quillfeather" not in text


# ── 5. The marker header ─────────────────────────────────────────────────────


def _sentinel(content: str, day: int = 1, **extra) -> dict:
    return {"timestamp": _ts(day), "domain": "rules", "content": content, **extra}


class TestMarkerHeader:
    def test_k_less_than_n(self):
        lines = format_sentinels([_sentinel(f"m{i}") for i in range(7)], limit=5, total=40)
        assert lines[0] == (
            "━━━ MARKERS (the 5 newest of 40 entries at intensity ≥ 0.9; "
            "the rest are not shown here) ━━━"
        )

    def test_k_equals_n(self):
        lines = format_sentinels([_sentinel("a"), _sentinel("b")], limit=5, total=2)
        assert lines[0] == "━━━ MARKERS (all 2 entries at intensity ≥ 0.9) ━━━"

    def test_n_unknown(self):
        lines = format_sentinels([_sentinel("a")])
        assert lines[0] == (
            "━━━ MARKERS (the newest entries at intensity ≥ 0.9; not the whole set) ━━━"
        )

    def test_superseded_rows_count_in_n_not_k(self):
        entries = [_sentinel("old", _superseded_by="a" * 64), _sentinel("new")]
        lines = format_sentinels(entries, limit=5, total=2)
        # K = 1 rendered row, N = 2 (the superseded one counts): the singular
        # form from round 1 (F4).
        assert lines[0] == (
            "━━━ MARKERS (the newest of 2 entries at intensity ≥ 0.9; "
            "the rest are not shown here) ━━━"
        )

    def test_singular_k1_n1(self):
        lines = format_sentinels([_sentinel("a")], limit=5, total=1)
        assert lines[0] == "━━━ MARKERS (the 1 entry at intensity ≥ 0.9) ━━━"

    def test_singular_k1_n_larger(self):
        lines = format_sentinels([_sentinel("a")], limit=1, total=12)
        assert lines[0] == (
            "━━━ MARKERS (the newest of 12 entries at intensity ≥ 0.9; "
            "the rest are not shown here) ━━━"
        )
        assert "all 1 entries" not in "\n".join(lines)

    def test_old_words_are_gone(self):
        for total in (None, 1, 9):
            text = "\n".join(format_sentinels([_sentinel("a")], total=total))
            assert "do not fade" not in text
            assert "PERSISTENT MARKERS" not in text

    def test_full_door_states_k_and_n_from_the_pool_read(self, root):
        # 7 more entries at >= 0.9 beside the fixture's one: 8 in all, 5 rows.
        _write(root, [{**_plain(100 + i), "intensity": 0.92} for i in range(7)])
        lines = _full(root).splitlines()
        assert (
            "━━━ MARKERS (the 5 newest of 8 entries at intensity ≥ 0.9; "
            "the rest are not shown here) ━━━"
        ) in lines
        assert not [ln for ln in lines if "do not fade" in ln]

    def test_foyer_pinned_marker_line_is_reworded_and_bounded(self, root):
        # Out of scope by the note of 2026-11-30; reworded by the runway
        # (2026-12-01): the newest heavy entry is the newest marker, not
        # necessarily an instruction, and it is bounded like the full door's.
        assert "Persistent marker (pinned standing instruction): " not in _foyer(root)
        assert "  Newest marker (the newest entry at intensity ≥ 0.9; a marker, not " in (
            _foyer(root)
        )
