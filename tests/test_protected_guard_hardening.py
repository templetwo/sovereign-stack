"""Guard hardening (2026-12-07, the rulings on the commit review of the guard move).

(a) filter_protected checked list items and the top-level payload, and walked
    INTO a dictionary value without checking it. inspect_claim returns its
    record under the key `entry`, so a designated record held as a
    dictionary value passed through. Now such a value is replaced by the same
    fixed stub the top-level branch returns, and counted.
(b) The text pass searched for the bodies of designated chronicle entries
    only. The stakes text lives in the archive and is attached at read time,
    so a renderer that put stakes into prose was invisible to it.
    load_protected_stakes() returns the stakes text of every designation, and
    refuses (ProtectedBodiesUnavailable) when one cannot be resolved,
    verified, or is too short to search for. The emotion note is already
    covered: _entry_bodies takes every string field not on the label list,
    and emotion_note is not on it.

Dummies and synthetic payloads only, written with the Stack's own writers on a
temporary root.
"""

from __future__ import annotations

import pytest

from sovereign_stack import protected_guard as pg

DESIGNATED = "ab" * 32
ORDINARY = "cd" * 32


def _index(*claims: str) -> pg.ProtectedIndex:
    return pg.ProtectedIndex(frozenset(claims), frozenset())


def _record(cid: str, content: str) -> dict:
    return {"claim_id": cid, "timestamp": "2026-12-07T10:00:00Z", "domain": "t", "content": content}


# ── (a) a designated record held as a dictionary value ──────────────────────


def test_a_designated_record_as_a_dict_value_at_depth_one_is_withheld_and_counted():
    payload = {"entry": _record(DESIGNATED, "DESIGNATED-BODY"), "lineage": []}
    out, n = pg.filter_protected(payload, _index(DESIGNATED))
    assert n == 1
    assert "DESIGNATED-BODY" not in repr(out)
    assert out["entry"]["withheld"] == "protected"
    assert out["lineage"] == []


def test_a_designated_record_as_a_dict_value_at_depth_three_is_withheld_and_counted():
    payload = {"a": {"b": {"c": _record(DESIGNATED, "DEEP-DESIGNATED-BODY")}}, "ok": 1}
    out, n = pg.filter_protected(payload, _index(DESIGNATED))
    assert n == 1
    assert "DEEP-DESIGNATED-BODY" not in repr(out)
    assert out["a"]["b"]["c"]["withheld"] == "protected"
    assert out["ok"] == 1


def test_a_value_marked_by_the_stack_as_coupled_is_withheld():
    payload = {"entry": {"content": "COUPLED-BODY", "_stakes": "STAKES-PROSE"}}
    out, n = pg.filter_protected(payload, _index(DESIGNATED))
    assert n == 1 and "COUPLED-BODY" not in repr(out) and "STAKES-PROSE" not in repr(out)


def test_an_ordinary_record_in_the_same_shape_is_returned():
    payload = {
        "entry": _record(ORDINARY, "ORDINARY-BODY"),
        "x": {"y": {"z": _record(ORDINARY, "O2")}},
    }
    out, n = pg.filter_protected(payload, _index(DESIGNATED))
    assert n == 0
    assert out == payload


# ── (b) the stakes text joins the text pass ─────────────────────────────────


@pytest.fixture
def designated_root(tmp_path, monkeypatch):
    """A temporary root with one designated record whose stakes are archived."""
    root = tmp_path / "root"
    chron = root / "chronicle"
    chron.mkdir(parents=True)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.delenv("SOVEREIGN_CHRONICLE", raising=False)
    from sovereign_stack import protected, provenance
    from sovereign_stack.memory import ExperientialMemory

    mem = ExperientialMemory(root=str(chron))
    body = "Designated hardening dummy record. CANARY-HARDEN-BODY-7f3a canary"
    mem.record_insight(
        domain="hardentest,protectedcase",
        layer="hypothesis",
        content=body,
        emotion_note="hardening note CANARY-HARDEN-NOTE-7f3a",
    )
    stakes = "Stakes prose for the hardening dummy. CANARY-HARDEN-STAKES-7f3a and more words here"
    arch = mem.archive_exchange(content=stakes, source="hardening-fixture", descriptor="dummy")
    cid = next(
        provenance.derive_claim_id(e)
        for e, _f, _l in provenance.iter_chronicle_entries(chron)
        if "CANARY-HARDEN-BODY" in str(e.get("content", ""))
    )
    protected.designate_protected(
        claim_ref=cid,
        stakes_archive_id=arch["archive_id"],
        designated_by="hardening test fixture (not a human designation)",
        chronicle_root=chron,
        subject="hardsubj",
        emotion="hardemo",
        reason="dummy",
        by="test",
    )
    return {"root": root, "chron": chron, "stakes": stakes, "archive": arch, "cid": cid}


def test_the_emotion_note_is_already_searched_for(designated_root):
    bodies = pg.load_protected_bodies(pg.load_protected_index())
    assert any("CANARY-HARDEN-NOTE-7f3a" in b for b in bodies)


def test_the_stakes_text_is_loaded_for_the_text_pass(designated_root):
    stakes = pg.load_protected_stakes(pg.load_protected_index())
    assert designated_root["stakes"] in stakes


def test_stakes_rendered_into_prose_are_redacted(designated_root):
    index = pg.load_protected_index()
    searched = pg.load_protected_bodies(index) + pg.load_protected_stakes(index)
    prose = (
        "Summary of recent activity: an ordinary line, then "
        + designated_root["stakes"][:120]
        + " and the end of an ordinary-looking response."
    )
    out, n = pg.redact_protected_text({"text": prose}, searched)
    assert n >= 1
    assert "CANARY-HARDEN-STAKES-7f3a" not in out["text"]
    assert "an ordinary line" in out["text"]


def test_an_unreadable_stakes_archive_refuses(designated_root):
    from pathlib import Path

    blob = Path(designated_root["archive"]["path"])
    blob.unlink()
    with pytest.raises(pg.ProtectedBodiesUnavailable):
        pg.load_protected_stakes(pg.load_protected_index())


def test_an_unresolvable_stakes_archive_id_refuses():
    index = pg.ProtectedIndex(frozenset({DESIGNATED}), frozenset({"e" * 64}))
    with pytest.raises(pg.ProtectedBodiesUnavailable):
        pg.load_protected_stakes(index)


def test_no_designation_means_no_stakes_and_no_scan():
    assert pg.load_protected_stakes(pg.ProtectedIndex(frozenset(), frozenset())) == ()
