"""An absent protected-designation list announces itself (finalize_read, stage B).

load_protected_fold returns the same ``{}`` for a list that exists and is empty
and for a list that does not exist at the root the read was given, which is
what a caller pointed at the wrong folder sees. Before this fix the protected
step was skipped silently in both cases, so a wrong root gave zero protection
with zero signal. These tests pin the four states:

  - list absent + entries    -> one warning for the read, and every returned
    entry is a COPY carrying ``_protected_fold_state: "ledger-absent"``;
    the store on disk is unchanged byte for byte;
  - list present but empty   -> no warning, no key (unchanged);
  - list present, designates -> the protected step runs exactly as before;
  - list absent + no entries -> no warning (unchanged).

And item 2: the derived key never reaches disk and never enters a claim id.

All content below is made up and neutral; every root is a temporary path.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

import pytest

from sovereign_stack import protected as protected_module
from sovereign_stack import provenance
from sovereign_stack.memory import ExperientialMemory, finalize_read, load_entries
from sovereign_stack.protected import designate_protected
from sovereign_stack.provenance import derive_claim_id

KEY = "_protected_fold_state"
WARN_TEXT = "protected list absent"

DESIGNATED_CONTENT = "a made-up record used only to exercise the designation path"
STAKES_PROSE = "made-up stakes text for a test fixture; it describes nothing real"
ORDINARY_CONTENT = "an ordinary made-up claim that is never designated"
SECOND_CONTENT = "a second ordinary made-up claim"


@pytest.fixture
def mem(tmp_path: Path) -> ExperientialMemory:
    return ExperientialMemory(root=str(tmp_path / "chronicle"))


def _last_line(path: str) -> dict:
    return json.loads(Path(path).read_text().splitlines()[-1])


def _seed_ordinary(mem: ExperientialMemory, content: str = ORDINARY_CONTENT) -> dict:
    return _last_line(
        mem.record_insight(domain="ordinary", content=content, intensity=0.6, layer="hypothesis")
    )


def _seed_and_designate(mem: ExperientialMemory) -> dict:
    rec = _last_line(
        mem.record_insight(
            domain="designated", content=DESIGNATED_CONTENT, intensity=0.9, layer="ground_truth"
        )
    )
    archive = mem.archive_exchange(
        content=STAKES_PROSE,
        source="test-fixture",
        descriptor="stakes",
        vector_id="protected_stakes",
    )
    designate_protected(
        claim_ref=derive_claim_id(rec),
        stakes_archive_id=archive["archive_id"],
        designated_by="test-human",
        chronicle_root=str(mem.root),
        subject="alpha",
        emotion="beta",
    )
    return rec


def _store_digest(root: Path) -> dict[str, str]:
    """sha256 of every file under insights/ (the store a read must not change)."""
    out = {}
    for p in sorted((root / "insights").rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _warnings(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if WARN_TEXT in r.getMessage()]


# ── State 1: list absent + entries ────────────────────────────────────────────


class TestAbsentListAnnounces:
    def test_one_warning_and_every_entry_carries_the_key(self, mem, caplog):
        a = _seed_ordinary(mem)
        b = _seed_ordinary(mem, SECOND_CONTENT)
        assert not (Path(mem.root) / "protected.jsonl").exists()
        with caplog.at_level(logging.WARNING, logger="sovereign_stack.memory"):
            out = finalize_read([a, b], mem.root)
        assert len(out) == 2
        assert all(e.get(KEY) == "ledger-absent" for e in out)
        warns = _warnings(caplog)
        assert len(warns) == 1, "exactly one warning per read"
        msg = warns[0].getMessage()
        assert str(Path(mem.root)) in msg and "2 entries" in msg
        assert "wrong place" in msg

    def test_store_on_disk_is_unchanged(self, mem):
        a = _seed_ordinary(mem)
        _seed_ordinary(mem, SECOND_CONTENT)
        root = Path(mem.root)
        before = _store_digest(root)
        finalize_read([a], root)
        load_entries(root)
        mem.recall_insights(limit=50)
        assert _store_digest(root) == before
        assert not (root / "protected.jsonl").exists(), "a read never creates the list"

    def test_copies_never_mutate_the_caller_entries(self, mem):
        a = _seed_ordinary(mem)
        snapshot = dict(a)
        out = finalize_read([a], mem.root)
        assert KEY not in a and a == snapshot
        assert out[0] is not a
        assert {k: v for k, v in out[0].items() if k != KEY} == a

    def test_recall_insights_and_load_entries_carry_it(self, mem):
        _seed_ordinary(mem)
        assert all(e.get(KEY) == "ledger-absent" for e in mem.recall_insights(limit=50))
        assert all(e.get(KEY) == "ledger-absent" for e in load_entries(mem.root))

    def test_a_sentinel_passed_in_is_left_untouched(self, mem):
        a = _seed_ordinary(mem)
        sentinel = protected_module.ProtectedStakesUnavailable.from_entry(
            a, derive_claim_id(a), "missing"
        )
        out = finalize_read([sentinel, a], mem.root)
        assert out[0] is sentinel
        assert isinstance(out[0], protected_module.ProtectedStakesUnavailable)
        assert KEY not in out[0]
        assert out[1].get(KEY) == "ledger-absent"


# ── State 2: list present but empty ───────────────────────────────────────────


class TestPresentEmptyListIsSilent:
    def test_no_warning_no_key(self, mem, caplog):
        a = _seed_ordinary(mem)
        (Path(mem.root) / "protected.jsonl").touch()
        with caplog.at_level(logging.WARNING, logger="sovereign_stack.memory"):
            out = finalize_read([a], mem.root)
        assert out == [a]
        assert out[0] is a, "present-but-empty passes the same objects through"
        assert KEY not in out[0]
        assert not _warnings(caplog)


# ── State 3: list present and designating ─────────────────────────────────────


class TestDesignatingListUnchanged:
    def test_protected_step_runs_as_before(self, mem, caplog):
        rec = _seed_and_designate(mem)
        plain = _seed_ordinary(mem)
        with caplog.at_level(logging.WARNING, logger="sovereign_stack.memory"):
            out = finalize_read([rec, plain], mem.root)
        coupled, bare = out
        assert coupled.get("_protected") is True
        assert coupled.get("_stakes_verdict") == "verified"
        assert coupled.get("_stakes") == STAKES_PROSE
        assert KEY not in coupled
        assert bare is plain and KEY not in bare
        assert not _warnings(caplog)

    def test_list_that_unprotects_everything_is_present_and_silent(self, mem, caplog):
        # An all-unprotect list folds to {} but EXISTS: the empty-drawer state.
        rec = _seed_and_designate(mem)
        protected_module.append_protected(
            Path(mem.root) / "protected.jsonl",
            {"action": "unprotect", "claim_id": derive_claim_id(rec), "designated_by": "t"},
        )
        assert protected_module.load_protected_fold(mem.root) == {}
        with caplog.at_level(logging.WARNING, logger="sovereign_stack.memory"):
            out = finalize_read([rec], mem.root)
        assert KEY not in out[0]
        assert not _warnings(caplog)


# ── State 4: list absent + no entries ─────────────────────────────────────────


class TestAbsentListNoEntriesIsSilent:
    def test_empty_read_stays_silent(self, mem, caplog):
        with caplog.at_level(logging.WARNING, logger="sovereign_stack.memory"):
            out = finalize_read([], mem.root)
        assert out == []
        assert not _warnings(caplog)


# ── Item 2: the key never persists and never changes an id ────────────────────


class TestKeyNeverPersistsOrShiftsIds:
    def test_claim_id_is_unchanged_by_the_key(self, mem):
        a = _seed_ordinary(mem)
        (out,) = finalize_read([a], mem.root)
        assert out[KEY] == "ledger-absent"
        assert derive_claim_id(out) == derive_claim_id(a)
        (with_id,) = provenance.annotate_claim_ids([out])
        assert with_id["claim_id"] == derive_claim_id(a)

    def test_recall_with_ids_matches_raw_ids(self, mem):
        a = _seed_ordinary(mem)
        items = mem.recall_insights(limit=50, with_ids=True)
        assert [i["claim_id"] for i in items] == [derive_claim_id(a)]
        assert items[0][KEY] == "ledger-absent"

    def test_writes_after_reads_never_carry_the_key(self, mem):
        a = _seed_ordinary(mem)
        mem.recall_insights(limit=50)
        load_entries(mem.root)
        # A supersession write resolves its predecessor from raw lines and
        # builds the ledger record from (domain, timestamp, content) only.
        mem.record_insight(
            domain="ordinary",
            content="a made-up successor claim",
            intensity=0.6,
            layer="hypothesis",
            supersedes=[derive_claim_id(a)],
            carry_forward_summary="made-up carry-forward text",
        )
        root = Path(mem.root)
        for p in root.rglob("*"):
            if p.is_file():
                assert KEY.encode() not in p.read_bytes(), f"key reached disk in {p.name}"

    def test_whole_file_rewrite_paths_never_write_the_key(self, mem, tmp_path, monkeypatch):
        # metabolism's archive and retire passes SELECT through load_entries
        # (which now stamps the key on a root with no list) and then rewrite
        # live shards from raw lines. Run both on such a root and check disk.
        import asyncio

        from sovereign_stack import metabolism

        root = Path(mem.root)
        mem.record_insight(
            domain="dom-a", content="STRESS TEST made-up artifact entry", layer="hypothesis"
        )
        mem.record_insight(domain="dom-a", content="made-up obsolete claim", layer="hypothesis")
        mem.record_insight(domain="dom-b", content="made-up kept claim", layer="hypothesis")
        assert not (root / "protected.jsonl").exists()

        result = metabolism._archive_test_artifacts_impl(root)
        assert result["archived"] == 1

        monkeypatch.setattr(metabolism, "CHRONICLE_DIR", root)
        monkeypatch.setattr(metabolism, "METABOLISM_LOG", tmp_path / "metabolism_log.jsonl")
        args = {
            "domain": "",
            "content_fragment": "made-up obsolete claim",
            "reason": "test",
            "replaced_by": "made-up successor",
        }
        text = asyncio.run(metabolism.handle_metabolism_tool("retire_hypothesis", args))[0].text
        assert "retired" in text.lower()

        for p in root.rglob("*"):
            if p.is_file():
                assert KEY.encode() not in p.read_bytes(), f"key reached disk in {p.name}"
