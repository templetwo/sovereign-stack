"""One reader for the protected list: the signal ledger and target_risk.

Version 2 build-out, 2026-12-02 (the protected list, piece P2). Two readers
that decided "is this protected" by their own rule now go through the Stack's
shared strict reader (protected.load_protected). When the list cannot be read
whole, each refuses, and its refusal is the shared one, which names the file
only as protected.jsonl under the chronicle folder.

Everything here runs on a temporary root with made-up lists and made-up ids.
The bridge's seat guard, the third reader, is tested in the bridge suite
(bridge/tests/test_seat_protected.py, the "one reader" section).

WHAT IS RED ON THE STARTING COMMIT (12919c8), by reader:
- target_risk: a damaged designation line was SKIPPED, so the target it named
  read as not protected (status FOUND, not sensitive, nothing escalated, no
  error); a dangling symlink read as absent.
- signal ledger: a damaged line already withheld every concern, but its error
  was a code word ("protected_index_malformed:line 2") that did not name the
  file; a dangling symlink read as ABSENT (`Path.exists()` follows the link),
  so a designated row's concern was SHOWN.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from sovereign_stack import protected
from sovereign_stack import signal_ledger as sl

FILE_NAMED = "protected.jsonl under the chronicle folder"
NO_ENTRY = "No entry is returned while the list cannot be read."

DESIGNATED = "d" * 64  # made-up claim id, designated
OTHER = "e" * 64  # made-up claim id, designated on a good line
CONCERN = "made-up concern text that must not be shown"


def _good(cid: str) -> str:
    return json.dumps({"action": "protect", "claim_id": cid, "designated_by": "fixture"}) + "\n"


# One damaged line: the designation of DESIGNATED, cut off mid-object.
DAMAGED_LINE = '{"action": "protect", "claim_id": "' + DESIGNATED + '"\n'


def _write_list(root: Path, text: str) -> Path:
    chron = root / "chronicle"
    chron.mkdir(parents=True, exist_ok=True)
    path = chron / "protected.jsonl"
    path.write_text(text, encoding="utf-8")
    return path


def _dangle(root: Path) -> None:
    chron = root / "chronicle"
    chron.mkdir(parents=True, exist_ok=True)
    os.symlink(root / "nowhere" / "protected.jsonl", chron / "protected.jsonl")


def _assert_shared_refusal(text: str, root: Path) -> None:
    assert FILE_NAMED in text, text
    assert NO_ENTRY in text, text
    assert str(root) not in text, text  # no absolute path


# ── The signal ledger ────────────────────────────────────────────────────────


def _designated_row() -> dict:
    return {
        "signal_id": "a" * 64,
        "source": "honk",
        "kind": "honk",
        "opened_at": "2026-11-11T22:00:00Z",
        "owner": "fixture",
        "state": "open",
        "concern": CONCERN,
        "reason": None,
        "closed_by": None,
        "origin": {"source": "honk", "native_id": "h1", "claim_id": DESIGNATED},
    }


class TestSignalLedger:
    def test_one_damaged_line_withholds_everything_and_names_the_file(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        _write_list(root, _good(OTHER) + DAMAGED_LINE)
        out, withheld, _unprov, error = sl.withhold_protected_concerns([_designated_row()], root)
        assert CONCERN not in json.dumps(out)
        assert out[0]["concern"] == sl.WITHHELD_CONCERN
        assert withheld == 1
        assert error is not None
        _assert_shared_refusal(error, root)
        assert "line 2 does not parse" in error

    def test_a_dangling_symlink_is_unreadable_not_absent(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        _dangle(root)
        out, withheld, _unprov, error = sl.withhold_protected_concerns([_designated_row()], root)
        assert CONCERN not in json.dumps(out)
        assert withheld == 1
        assert error is not None
        _assert_shared_refusal(error, root)

    def test_the_read_bound_refuses_in_the_same_words(self, tmp_sovereign_root, monkeypatch):
        root = tmp_sovereign_root
        _write_list(root, _good(DESIGNATED))
        monkeypatch.setattr(protected, "PROTECTED_LIST_MAX_BYTES", 10)
        _out, _w, _u, error = sl.withhold_protected_concerns([_designated_row()], root)
        _assert_shared_refusal(error, root)
        assert "holds more than the read bound of 10 bytes" in error

    def test_a_blank_claim_id_still_refuses_in_the_same_words(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        _write_list(root, _good(DESIGNATED) + _good("   "))
        _out, _w, _u, error = sl.withhold_protected_concerns([_designated_row()], root)
        _assert_shared_refusal(error, root)
        assert "designation 2 has an empty claim id" in error

    def test_a_readable_list_behaves_as_before(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        _write_list(root, _good(DESIGNATED) + _good(OTHER))
        clean = dict(
            _designated_row(), origin={"source": "honk", "native_id": "h2", "claim_id": "f" * 64}
        )
        out, withheld, unprov, error = sl.withhold_protected_concerns(
            [_designated_row(), clean], root
        )
        assert error is None
        assert (withheld, unprov) == (1, 0)
        assert out[0]["concern"] == sl.WITHHELD_CONCERN
        assert out[1] == clean  # a cleared row is returned as it came

    def test_an_absent_list_withholds_nothing_that_is_cleared(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        out, withheld, _u, error = sl.withhold_protected_concerns([_designated_row()], root)
        assert error is None and withheld == 0
        assert out[0]["concern"] == CONCERN


# ── target_risk ──────────────────────────────────────────────────────────────


def _comms_store(root: Path) -> None:
    d = root / "comms"
    d.mkdir(parents=True, exist_ok=True)
    (d / "s.jsonl").write_text(json.dumps({"id": DESIGNATED}) + "\n", encoding="utf-8")


ARGS = {"message_id": DESIGNATED}


class TestTargetRisk:
    def test_one_damaged_line_refuses_and_names_the_file(self, tmp_path):
        from bridge_core.target_risk import referential_errors, target_escalation_reasons

        root = tmp_path / ".sovereign"
        _comms_store(root)
        _write_list(root, _good(OTHER) + DAMAGED_LINE)
        errors = referential_errors("comms_acknowledge", ARGS, root)
        assert len(errors) == 1
        _assert_shared_refusal(errors[0], root)
        assert "line 2 does not parse" in errors[0]
        reasons = target_escalation_reasons("comms_acknowledge", ARGS, root)
        assert len(reasons) == 1
        _assert_shared_refusal(reasons[0], root)

    def test_the_risk_classifier_escalates_with_the_shared_words(self, tmp_path):
        from bridge_core.risk import RiskLevel, risk_classify

        root = tmp_path / ".sovereign"
        _comms_store(root)
        _write_list(root, _good(OTHER) + DAMAGED_LINE)
        level, reasons = risk_classify("comms_acknowledge", dict(ARGS), root=root)
        assert level == RiskLevel.CRITICAL
        assert any(FILE_NAMED in r for r in reasons), reasons

    def test_a_dangling_symlink_refuses(self, tmp_path):
        from bridge_core.target_risk import referential_errors

        root = tmp_path / ".sovereign"
        _comms_store(root)
        _dangle(root)
        errors = referential_errors("comms_acknowledge", ARGS, root)
        assert len(errors) == 1
        _assert_shared_refusal(errors[0], root)

    def test_resolve_target_raises_the_shared_refusal(self, tmp_path):
        from bridge_core.target_risk import resolve_target

        from sovereign_stack.protected import ProtectedLedgerUnreadable

        root = tmp_path / ".sovereign"
        _comms_store(root)
        _write_list(root, DAMAGED_LINE)
        with pytest.raises(ProtectedLedgerUnreadable):
            resolve_target("comms_acknowledge", ARGS, root)

    def test_a_tool_with_no_target_never_reads_the_list(self, tmp_path):
        from bridge_core.target_risk import referential_errors, target_escalation_reasons

        root = tmp_path / ".sovereign"
        _write_list(root, DAMAGED_LINE)
        assert referential_errors("record_insight", {"content": "c"}, root) == []
        assert target_escalation_reasons("record_insight", {"content": "c"}, root) == []

    def test_a_readable_list_behaves_as_before(self, tmp_path):
        from bridge_core.target_risk import (
            TargetStatus,
            protected_ids,
            referential_errors,
            resolve_target,
            target_escalation_reasons,
        )

        root = tmp_path / ".sovereign"
        _comms_store(root)
        unprotect = json.dumps({"action": "unprotect", "claim_id": "c" * 64}) + "\n"
        archived = (
            json.dumps({"action": "protect", "claim_id": DESIGNATED, "stakes_archive_id": "b" * 64})
            + "\n"
        )
        _write_list(root, archived + unprotect)
        # Which ids count is unchanged: every record's claim id and archive id.
        assert protected_ids(root) == {DESIGNATED, "b" * 64, "c" * 64}
        res = resolve_target("comms_acknowledge", ARGS, root)
        assert res.status == TargetStatus.FOUND and res.sensitive is True
        assert referential_errors("comms_acknowledge", ARGS, root) == []
        assert target_escalation_reasons("comms_acknowledge", ARGS, root) == [
            "target is a DESIGNATED PROTECTED RECORD (by designation index)"
        ]


# ── The read bound and a list that cannot be looked at (HQ review, 2026-12-02)
#
# The bound is ONE value (protected.PROTECTED_LIST_MAX_BYTES) applied by the
# shared reader to the bytes it actually reads: at most bound + 1 are read, and
# more than the bound refuses. There is no stat before the read any more, so a
# failure to look at the file is the shared reader's own case: absent only when
# lstat finds no entry, any other failure refuses.


class TestTheReadBoundAndAFailedLook:
    def test_the_shared_reader_bounds_what_it_reads(self, tmp_path):
        root = tmp_path / ".sovereign"
        line = _good(DESIGNATED)
        path = _write_list(root, line)
        size = len(line.encode("utf-8"))
        # Exactly at the bound: read whole, accepted.
        assert protected.load_protected(path, max_bytes=size)[0]["claim_id"] == DESIGNATED
        # One byte under what is on disk: refused, and it says so.
        with pytest.raises(protected.ProtectedLedgerUnreadable) as info:
            protected.load_protected(path, max_bytes=size - 1)
        msg = str(info.value)
        assert f"holds more than the read bound of {size - 1} bytes" in msg
        _assert_shared_refusal(msg, root)
        # No bound given: unchanged, whole read.
        assert len(protected.load_protected(path)) == 1

    @pytest.mark.skipif(os.geteuid() == 0, reason="root searches a folder without permission")
    def test_a_failed_look_refuses_at_the_signal_ledger(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        _write_list(root, _good(DESIGNATED))
        chron = root / "chronicle"
        os.chmod(chron, 0o600)  # no search permission: lstat of the list fails
        try:
            out, withheld, _u, error = sl.withhold_protected_concerns([_designated_row()], root)
        finally:
            os.chmod(chron, 0o755)
        assert CONCERN not in json.dumps(out)
        assert withheld == 1
        _assert_shared_refusal(error, root)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root searches a folder without permission")
    def test_a_failed_look_refuses_at_target_risk(self, tmp_path):
        from bridge_core.target_risk import referential_errors

        root = tmp_path / ".sovereign"
        _comms_store(root)
        _write_list(root, _good(DESIGNATED))
        chron = root / "chronicle"
        os.chmod(chron, 0o600)
        try:
            errors = referential_errors("comms_acknowledge", ARGS, root)
        finally:
            os.chmod(chron, 0o755)
        assert len(errors) == 1
        _assert_shared_refusal(errors[0], root)


def test_a_size_seen_before_the_read_does_not_decide(tmp_sovereign_root, monkeypatch):
    """The bound holds on the bytes read, not on a size taken first. A list
    that grows past the bound after any earlier look (here: os.stat made to
    report one byte) still refuses. Red on the first P2 commit (5fd38e2), which
    checked os.stat's size and then read without a bound."""
    root = tmp_sovereign_root
    path = _write_list(root, _good(DESIGNATED) + _good(OTHER))
    real_stat = os.stat

    class _Small:
        st_size = 1

    def fake_stat(p, *a, **k):
        return _Small() if os.fspath(p) == os.fspath(path) else real_stat(p, *a, **k)

    monkeypatch.setattr(os, "stat", fake_stat)
    monkeypatch.setattr(protected, "PROTECTED_LIST_MAX_BYTES", 10)
    out, withheld, _u, error = sl.withhold_protected_concerns([_designated_row()], root)
    assert CONCERN not in json.dumps(out)
    _assert_shared_refusal(error, root)
    assert "holds more than the read bound of 10 bytes" in error
