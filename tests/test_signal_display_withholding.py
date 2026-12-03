"""The signals list must not carry a withheld concern in another field.

Lane 2026-11-11 (door-and-signals-fix), commit 1. Measured that night:
``withhold_protected_concerns`` replaced ``concern`` and left every other field
of the returned row alone, so the withheld text was still on the wire:

- guardian rows: ``origin.native_id`` IS the issue text (scan_guardian passes
  one value to both);
- halt and decision rows: ``origin.native_id`` is the file name, which is the
  concern, and ``origin.path`` is ``<dir>/<file name>``;
- proposal rows: the concern is the proposal's ``tool``, and the pending-write
  file name the writers mint is ``<timestamp>_<tool>_<id8>.json``
  (clients/bridge_core/pending_writes.py), so ``origin.path`` carries it;
- ``reason`` (free text written by whoever closed the signal) was never
  withheld at all.

Most tests here build synthetic rows under a temporary root and go through the
real scan and the real ``signals_summary`` handler. Which of them are red on
the unchanged code (278d42b), and why, is stated in each test's own docstring.
What is true, measured by a reviewer on the unchanged code: most fail on the
withheld text still being on the wire, but these are red ONLY because the new
envelope key or parameter does not exist yet (a KeyError or TypeError), which
proves the name is new and not that the withholding is wrong:
``TestProposalRowCarriesNoWithheldTool::test_a_clean_provenanced_proposal_shows_everything``,
``TestHonkNativeIdSurvivesAnOrdinaryWithhold::test_withheld_honk_keeps_its_honk_id``,
the two ``withheld_reasons`` checks in ``TestReasonFollowsTheConcernRule``, and
``TestTheFunctionContract::test_the_counts_are_reported_separately``. Others
pass on the unchanged code on purpose: preservation tests (a clean row passes
whole) and the two pins of behaviour this lane did not change (a designated
row's null concern shows the marker; the origin match ignores case).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from sovereign_stack import signal_ledger as sl


def _guardian(root: Path, issues: list[str]) -> None:
    (root / "guardian").mkdir(parents=True, exist_ok=True)
    (root / "guardian" / "status.json").write_text(json.dumps({"issues": issues}), encoding="utf-8")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _list(root: Path, source: str, state: str = "open") -> dict:
    out = json.loads(
        sl.handle_signal_tool(
            "signals_summary", {"mode": "list", "source": source, "state": state}, root=root
        )
    )
    assert out["ok"] is True, out
    return out


def _only_row(out: dict) -> dict:
    assert out["count"] == 1, out
    return out["signals"][0]


def _queue_fields_intact(row: dict, source: str) -> None:
    """THE QUEUE STAYS ADDRESSABLE: these fields are never touched."""
    assert row["signal_id"] and len(row["signal_id"]) == 64
    assert row["source"] == source
    assert row["kind"]
    assert row["opened_at"]
    assert row["owner"]
    assert row["state"]
    assert row["origin"]["source"] == source


# ── guardian ──────────────────────────────────────────────────────────────


class TestGuardianRowCarriesNoWithheldIssue:
    ISSUE = "Port 8100 is listening on all interfaces (fixture issue text)"

    def test_native_id_does_not_repeat_the_withheld_issue(self, tmp_sovereign_root):
        """RED on the unchanged code: the guardian row has no claim id, so its
        concern is withheld as unevaluated, and origin.native_id held the very
        same issue text."""
        root = tmp_sovereign_root
        _guardian(root, [self.ISSUE])
        out = _list(root, "guardian")
        row = _only_row(out)
        assert row["concern"] == sl.WITHHELD_UNEVALUATED
        assert self.ISSUE not in json.dumps(out), "the withheld issue is still on the wire"
        assert row["origin"]["native_id"] == sl.WITHHELD_ORIGIN_FIELD
        # The guardian path names the reader, not the issue, so it passes.
        assert row["origin"]["path"] == "guardian:dashboard_readers.read_guardian"
        assert out["withheld_origin_fields"] == 1
        _queue_fields_intact(row, "guardian")

    def test_whitespace_and_truncation_do_not_defeat_the_match(self, tmp_sovereign_root):
        """The concern is whitespace-collapsed and cut at 400 characters
        (_text_or_none); the native id is only stripped (_native_id_text). A
        literal comparison of the two misses a double-spaced issue and a long
        one, so the match is made on collapsed whitespace."""
        root = tmp_sovereign_root
        spaced = "Firewall  stealth\tmode is OFF (fixture)"
        long_issue = "Long fixture issue " + ("word " * 120)
        _guardian(root, [spaced, long_issue])
        out = _list(root, "guardian")
        assert out["count"] == 2
        text = json.dumps(out)
        assert "stealth" not in text
        assert "Long fixture issue" not in text
        for row in out["signals"]:
            assert row["origin"]["native_id"] == sl.WITHHELD_ORIGIN_FIELD, row


# ── halt and decision ────────────────────────────────────────────────────


class TestHaltRowCarriesNoWithheldFileName:
    NAME = "halt_fixture_secret_subject.md"

    def test_native_id_and_path_do_not_repeat_the_withheld_name(self, tmp_sovereign_root):
        """RED on the unchanged code: concern, origin.native_id and the tail of
        origin.path were all the same file name."""
        root = tmp_sovereign_root
        _guardian(root, [])
        (root / "daemons" / "halts").mkdir(parents=True, exist_ok=True)
        (root / "daemons" / "halts" / self.NAME).write_text("halt\n", encoding="utf-8")
        out = _list(root, "halt")
        row = _only_row(out)
        assert row["concern"] == sl.WITHHELD_UNEVALUATED
        assert "secret_subject" not in json.dumps(out)
        assert row["origin"]["native_id"] == sl.WITHHELD_ORIGIN_FIELD
        assert row["origin"]["path"] == sl.WITHHELD_ORIGIN_FIELD
        assert out["withheld_origin_fields"] == 2
        _queue_fields_intact(row, "halt")


class TestDecisionRowCarriesNoWithheldFileName:
    NAME = "metabolize_fixture_secret_subject.md"

    def test_native_id_and_path_do_not_repeat_the_withheld_name(self, tmp_sovereign_root):
        """RED on the unchanged code, the same shape as halts."""
        root = tmp_sovereign_root
        _guardian(root, [])
        (root / "decisions").mkdir(parents=True, exist_ok=True)
        (root / "decisions" / self.NAME).write_text("decision\n", encoding="utf-8")
        out = _list(root, "decision")
        row = _only_row(out)
        assert row["concern"] == sl.WITHHELD_UNEVALUATED
        assert "secret_subject" not in json.dumps(out)
        assert row["origin"]["native_id"] == sl.WITHHELD_ORIGIN_FIELD
        assert row["origin"]["path"] == sl.WITHHELD_ORIGIN_FIELD
        _queue_fields_intact(row, "decision")


# ── proposal ──────────────────────────────────────────────────────────────


class TestProposalRowCarriesNoWithheldTool:
    TOOL = "fixture_secret_tool"
    PROPOSAL_ID = "p-0123456789abcdef"

    def _proposal(self, root: Path, claim_id: str | None = None) -> None:
        d = root / "openai_bridge" / "pending_writes"
        d.mkdir(parents=True, exist_ok=True)
        # The file name the writers mint: <timestamp>_<tool>_<id8>.json
        # (clients/bridge_core/pending_writes.py and openai_bridge's twin).
        name = f"2026-11-11T22-00-00_{self.TOOL}_{self.PROPOSAL_ID[:8]}.json"
        rec = {
            "proposal_id": self.PROPOSAL_ID,
            "tool": self.TOOL,
            "status": "pending",
            "timestamp": "2026-11-11T22:00:00Z",
        }
        if claim_id:
            rec["claim_id"] = claim_id
        (d / name).write_text(json.dumps(rec), encoding="utf-8")

    def test_path_does_not_repeat_the_withheld_tool(self, tmp_sovereign_root):
        """RED on the unchanged code: origin.path held the file name, and the
        file name holds the tool, which is the concern."""
        root = tmp_sovereign_root
        _guardian(root, [])
        self._proposal(root)
        out = _list(root, "proposal")
        row = _only_row(out)
        assert row["concern"] == sl.WITHHELD_UNEVALUATED
        assert self.TOOL not in json.dumps(out)
        assert row["origin"]["path"] == sl.WITHHELD_ORIGIN_FIELD
        # The native id is "<substrate>:<proposal_id>" and does not carry the
        # tool, so it passes through unchanged.
        assert row["origin"]["native_id"] == f"openai_bridge:{self.PROPOSAL_ID}"
        _queue_fields_intact(row, "proposal")

    def test_a_clean_provenanced_proposal_shows_everything(self, tmp_sovereign_root):
        """The rule bites only where the concern is withheld: a row whose
        provenance was evaluated and is clean shows concern and path."""
        root = tmp_sovereign_root
        _guardian(root, [])
        self._proposal(root, claim_id="c" * 64)
        out = _list(root, "proposal")
        row = _only_row(out)
        assert row["concern"] == self.TOOL
        assert self.TOOL in row["origin"]["path"]
        assert out["withheld_origin_fields"] == 0


# ── honk: the field nape_ack reads must survive an ordinary withhold ─────


class TestHonkNativeIdSurvivesAnOrdinaryWithhold:
    def test_withheld_honk_keeps_its_honk_id(self, tmp_sovereign_root):
        """nape_ack's schema tells a seat to take honk_id from origin.native_id
        on the listed honk row (server.py, nape_ack). A honk id does not carry
        its observation, so an ordinary withheld honk keeps it."""
        root = tmp_sovereign_root
        _guardian(root, [])
        _write_jsonl(
            root / "nape" / "honks.jsonl",
            [
                {
                    "honk_id": "honk-fixture-0001",
                    "timestamp": "2026-11-11T22:00:00Z",
                    "pattern": "fixture",
                    "observation": "an observation with no claim id",
                }
            ],
        )
        out = _list(root, "honk")
        row = _only_row(out)
        assert row["concern"] == sl.WITHHELD_UNEVALUATED
        assert row["origin"]["native_id"] == "honk-fixture-0001"
        assert row["origin"]["path"] == "nape/honks.jsonl"
        assert out["withheld_origin_fields"] == 0


# ── reason ────────────────────────────────────────────────────────────────


def _honk(root: Path, honk_id: str, observation: str | None, claim_id: str | None) -> str:
    rec: dict = {"honk_id": honk_id, "timestamp": "2026-11-11T22:00:00Z", "pattern": "fixture"}
    if observation is not None:
        rec["observation"] = observation
    if claim_id:
        rec["claim_id"] = claim_id
    path = root / "nape" / "honks.jsonl"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(existing + json.dumps(rec) + "\n", encoding="utf-8")
    return sl.signal_id_for("honk", honk_id)


class TestReasonFollowsTheConcernRule:
    REASON = "closed because of the fixture secret reason text"

    def _closed_halt(self, root: Path) -> None:
        _guardian(root, [])
        (root / "daemons" / "halts").mkdir(parents=True, exist_ok=True)
        (root / "daemons" / "halts" / "plain.md").write_text("halt\n", encoding="utf-8")
        _list(root, "halt")  # the read ingests it
        sid = sl.signal_id_for("halt", "plain.md")
        sl.ack_signal(sid, "seat:fixture-closer", "acted", self.REASON, root=root)

    def test_reason_on_an_unprovenanced_row_is_withheld(self, tmp_sovereign_root):
        """RED on the unchanged code: reason was never withheld."""
        root = tmp_sovereign_root
        self._closed_halt(root)
        out = _list(root, "halt", state="acted")
        row = _only_row(out)
        assert row["reason"] == sl.WITHHELD_UNEVALUATED
        assert "secret reason" not in json.dumps(out)
        assert out["withheld_reasons"] == 1
        # who closed it, and that it is closed, stay visible
        assert row["closed_by"] == "seat:fixture-closer"
        assert row["state"] == "acted"

    def test_reason_is_withheld_when_the_concern_was_null(self, tmp_sovereign_root):
        """RED on the unchanged code. A row with no concern and no claim id
        was returned untouched, reason and all."""
        root = tmp_sovereign_root
        _guardian(root, [])
        sid = _honk(root, "honk-no-observation", None, None)
        _list(root, "honk")
        sl.ack_signal(sid, "seat:fixture-closer", "acted", self.REASON, root=root)
        out = _list(root, "honk", state="acted")
        row = _only_row(out)
        assert row["concern"] is None
        assert row["reason"] == sl.WITHHELD_UNEVALUATED
        assert "secret reason" not in json.dumps(out)
        assert out["withheld_reasons"] == 1
        assert out["unprovenanced_concerns"] == 0

    def test_reason_on_a_designated_row_is_withheld_as_protected(self, tmp_sovereign_root):
        """RED on the unchanged code: the designated row's concern was
        withheld and its reason was not."""
        from sovereign_stack import protected, provenance
        from sovereign_stack.memory import ExperientialMemory

        root = tmp_sovereign_root
        _guardian(root, [])
        mem = ExperientialMemory(root=str(root / "chronicle"))
        path = mem.record_insight(
            domain="fixture", content="synthetic designated body", intensity=0.5
        )
        cid = provenance.derive_claim_id(json.loads(Path(path).read_text().splitlines()[-1]))
        archive = mem.archive_exchange(
            content="synthetic stakes",
            source="fixture",
            descriptor="fixture stakes",
            vector_id="protected_stakes",
        )
        protected.designate_protected(
            claim_ref=cid,
            stakes_archive_id=archive["archive_id"],
            designated_by="fixture-human",
            chronicle_root=mem.root,
            subject="fixture",
            emotion="neutral",
        )
        sid = _honk(root, "honk-designated", "about the designated body", cid)
        _list(root, "honk")
        sl.ack_signal(sid, "seat:fixture-closer", "acted", self.REASON, root=root)
        out = _list(root, "honk", state="acted")
        row = _only_row(out)
        assert row["concern"] == sl.WITHHELD_CONCERN
        assert row["reason"] == sl.WITHHELD_CONCERN
        assert "secret reason" not in json.dumps(out)
        assert out["withheld_reasons"] == 1

    def test_reason_on_a_clean_provenanced_row_is_shown(self, tmp_sovereign_root):
        """The gate, not a blanket: evaluated and clean shows the reason."""
        root = tmp_sovereign_root
        _guardian(root, [])
        sid = _honk(root, "honk-clean", "an ordinary concern", "c" * 64)
        _list(root, "honk")
        sl.ack_signal(sid, "seat:fixture-closer", "acted", self.REASON, root=root)
        out = _list(root, "honk", state="acted")
        row = _only_row(out)
        assert row["concern"] == "an ordinary concern"
        assert row["reason"] == self.REASON
        assert out["withheld_reasons"] == 0

    def test_null_reason_stays_null(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        _guardian(root, [])
        (root / "daemons" / "halts").mkdir(parents=True, exist_ok=True)
        (root / "daemons" / "halts" / "open.md").write_text("halt\n", encoding="utf-8")
        out = _list(root, "halt")
        row = _only_row(out)
        assert row["reason"] is None
        assert out["withheld_reasons"] == 0


# ── the function itself: synthetic rows, no scan ─────────────────────────


def _row(**over) -> dict:
    base = {
        "signal_id": "a" * 64,
        "source": "guardian",
        "kind": "issue",
        "opened_at": "2026-11-11T22:00:00Z",
        "owner": "watch-2/3",
        "state": "acted",
        "concern": "Fixture  issue text",
        "reason": "fixture reason",
        "closed_by": "seat:x",
        "origin": {"source": "guardian", "native_id": "Fixture  issue text"},
    }
    base.update(over)
    return base


class TestTheFunctionContract:
    def test_never_mutates_input_rows_or_their_origin(self, tmp_sovereign_root):
        rows = [
            _row(),
            _row(
                signal_id="b" * 64,
                origin={"source": "halt", "native_id": "x.md", "path": "daemons/halts/x.md"},
                concern="x.md",
            ),
        ]
        before = copy.deepcopy(rows)
        sl.withhold_protected_concerns(rows, tmp_sovereign_root)
        assert rows == before

    def test_never_mutates_on_the_error_branch(self, tmp_sovereign_root):
        root = tmp_sovereign_root
        (root / "chronicle").mkdir(parents=True, exist_ok=True)
        (root / "chronicle" / "protected.jsonl").write_text("{not json\n", encoding="utf-8")
        rows = [_row()]
        before = copy.deepcopy(rows)
        out, _w, _u, error = sl.withhold_protected_concerns(rows, root)
        assert rows == before
        # One reader (2026-12-02): the shared refusal, naming the file.
        assert (
            error
            and "protected.jsonl under the chronicle folder" in error
            and "line 1 does not parse" in error
        )
        assert out[0]["concern"] == sl.WITHHELD_CONCERN
        assert out[0]["reason"] == sl.WITHHELD_CONCERN
        assert out[0]["origin"]["native_id"] == sl.WITHHELD_ORIGIN_FIELD
        assert "Fixture" not in json.dumps(out)

    def test_the_counts_are_reported_separately(self, tmp_sovereign_root):
        counts: dict = {}
        _out, withheld, unprovenanced, error = sl.withhold_protected_concerns(
            [_row()], tmp_sovereign_root, field_counts=counts
        )
        assert error is None
        assert (withheld, unprovenanced) == (0, 1)
        assert counts == {"withheld_reasons": 1, "withheld_origin_fields": 1}

    def test_origin_source_and_claim_id_stay(self, tmp_sovereign_root):
        row = _row(
            origin={"source": "guardian", "native_id": "Fixture  issue text", "claim_id": "c" * 64}
        )
        # claim "c"*64 is not designated, so this row is clean and passes whole
        out, *_ = sl.withhold_protected_concerns([row], tmp_sovereign_root)
        assert out[0] == row


class TestTwoBehavioursThePassOneTestsLeftUnpinned:
    """Round 2, R2-3 (stack-B's mutations ``designated_null_stays_null`` and
    ``no_casefold`` both survived the first suite). Both pin behaviour that
    already existed, so they are green on the unchanged code and proven by
    mutation instead (see the round 2 log folder)."""

    def test_a_designated_row_with_a_null_concern_shows_the_marker_and_is_counted(
        self, tmp_sovereign_root, monkeypatch
    ):
        """A designated row's concern is the protected marker and is counted in
        ``withheld`` even when it was null, so the row cannot read as 'nothing
        here'."""
        claim = "c" * 64
        monkeypatch.setattr(sl, "_protected_fold", lambda root=None: ({claim: {}}, None))
        row = _row(concern=None, reason=None, origin={"source": "honk", "claim_id": claim})
        out, withheld, unprovenanced, error = sl.withhold_protected_concerns(
            [row], tmp_sovereign_root
        )
        assert error is None
        assert out[0]["concern"] == sl.WITHHELD_CONCERN
        assert out[0]["reason"] is None
        assert (withheld, unprovenanced) == (1, 0)

    def test_the_origin_match_ignores_case(self, tmp_sovereign_root):
        """``_collapsed`` casefolds, and only ever in the direction that fails
        closed: an origin field that repeats the concern in another case is
        still withheld, for both native_id and path."""
        row = _row(
            concern="Fixture Issue Text",
            origin={
                "source": "halt",
                "native_id": "FIXTURE ISSUE TEXT",
                "path": "daemons/halts/fixture issue text.md",
            },
        )
        out, *_ = sl.withhold_protected_concerns([row], tmp_sovereign_root)
        assert out[0]["origin"]["native_id"] == sl.WITHHELD_ORIGIN_FIELD
        assert out[0]["origin"]["path"] == sl.WITHHELD_ORIGIN_FIELD
        assert out[0]["origin"]["source"] == "halt"


class TestTheAckResponseCarriesTheNewCounts:
    def test_ack_envelope_has_both_new_counts(self, tmp_sovereign_root):
        """R1's rule, both counts on both surfaces, extends to the new ones."""
        from sovereign_stack import dispatch_context as dc

        root = tmp_sovereign_root
        _guardian(root, ["Fixture ack-path issue"])
        _list(root, "guardian")
        sid = sl.signal_id_for("guardian", "Fixture ack-path issue")
        token = dc.set_caller_seat("seat:watch-2-3")
        try:
            out = json.loads(
                sl.handle_signal_tool(
                    "signal_ack",
                    {"signal_id": sid, "state": "acted", "reason": "fixture ack reason"},
                    root=root,
                )
            )
        finally:
            dc.reset_caller_seat(token)
        assert out["ok"] is True
        assert "ack-path issue" not in json.dumps(out)
        assert "fixture ack reason" not in json.dumps(out)
        assert out["withheld_reasons"] == 1
        assert out["withheld_origin_fields"] == 1
        # The ledger keeps the true record; only the response is gated.
        assert sl.load_latest(root)[sid]["reason"] == "fixture ack reason"


# ── a failed scan publishes its class name, never its message ─────────────


class TestAFailedScanPublishesNoExceptionText:
    """Round 2, R2-2. ``scan_all`` stamped ``failed:<Class>: <message>`` into
    ``source_status``, and an OSError from ``_iso_from_mtime`` carries the file
    path, which for halt and decision sources IS the withheld concern.
    ``source_status`` is part of the summary the unauthenticated
    ``/api/heartbeat`` carries. The full text belongs in the local diagnostics
    log (``_log_diagnostic``), which no tool or heartbeat field returns."""

    NAME = "halt_fixture_withheld_subject.md"

    def _halt_with_failing_stat(self, root: Path, monkeypatch) -> None:
        _guardian(root, [])
        halts = root / "daemons" / "halts"
        halts.mkdir(parents=True, exist_ok=True)
        (halts / self.NAME).write_text("halt\n", encoding="utf-8")

        def failing_stat(path):
            # What Path.stat() raises: the message names the file.
            raise FileNotFoundError(2, "No such file or directory", str(path))

        monkeypatch.setattr(sl, "_iso_from_mtime", failing_stat)

    def test_source_status_carries_the_class_name_only(self, tmp_sovereign_root, monkeypatch):
        """RED on the unchanged code: the status read
        ``failed:FileNotFoundError: [Errno 2] No such file or directory: '<path>'``."""
        root = tmp_sovereign_root
        self._halt_with_failing_stat(root, monkeypatch)
        result = sl.scan_all(root, guardian_provider=lambda: {"issues": []})
        assert result["source_status"]["halt"] == "failed:FileNotFoundError"
        assert "withheld_subject" not in json.dumps(result)

    def test_the_heartbeat_field_and_the_summary_carry_no_path(
        self, tmp_sovereign_root, monkeypatch
    ):
        root = tmp_sovereign_root
        self._halt_with_failing_stat(root, monkeypatch)
        field = sl.heartbeat_field(root, scan=True)
        assert field["source_status"]["halt"] == "failed:FileNotFoundError"
        assert "withheld_subject" not in json.dumps(field)
        summary = sl.handle_signal_tool("signals_summary", {"mode": "summary"}, root=root)
        assert "withheld_subject" not in summary
        assert "failed:FileNotFoundError" in summary

    def test_the_full_text_is_kept_in_the_local_log(self, tmp_sovereign_root, monkeypatch):
        root = tmp_sovereign_root
        self._halt_with_failing_stat(root, monkeypatch)
        sl.scan_all(root, guardian_provider=lambda: {"issues": []})
        assert "withheld_subject" in sl.diagnostics_path(root).read_text()

    def test_a_whole_scan_failure_publishes_the_class_name_only(
        self, tmp_sovereign_root, monkeypatch
    ):
        """``ensure_scanned`` returned ``<Class>: <message>`` and
        ``heartbeat_field`` published it as ``scan_failed:<that>``."""
        root = tmp_sovereign_root
        _guardian(root, [])

        def boom(*a, **kw):
            raise OSError(f"cannot open {root}/daemons/halts/{self.NAME}")

        monkeypatch.setattr(sl, "scan_all", boom)
        field = sl.heartbeat_field(root, scan=True)
        assert field["error"] == "scan_failed:OSError"
        assert "withheld_subject" not in json.dumps(field)
        assert "withheld_subject" in sl.diagnostics_path(root).read_text()
