"""The coverage line must describe the handoffs actually shown on this read."""

from sovereign_stack.handoff import HandoffEngine
from tests import _phase4_fixture as fx


def _read(root, reader, **options):
    body = fx.run_door(root, "where_did_i_leave_off", {"source_instance": reader, **options})
    summary = next(line for line in body.splitlines() if line.strip().startswith("handoffs "))
    return summary, body


def _write(root, thread, count):
    engine = HandoffEngine(str(root))
    for i in range(count):
        engine.write(
            note=f"Print docket {thread}-{i:02d}",
            source_instance="press-writer",
            source_session_id="print-run",
            thread=thread,
        )


def test_one_delivery_is_distinct_from_the_remaining_queue(tmp_path):
    _write(tmp_path, "proof", 1)
    for reader, consume, remaining in [
        ("bindery", False, 1),
        ("bindery", True, 0),
        ("evening-shift", True, 0),
    ]:
        header, body = _read(tmp_path, reader, consume=consume)
        assert body.count("Print docket ") == 1
        assert "1 of 1 unsigned by this reader" in header
        assert f"{remaining} unsigned now across all threads" in header

    header, body = _read(tmp_path, "bindery")
    assert "0 of 0 unsigned by this reader" in header
    assert "Print docket " not in body


def test_capped_handoff_count_matches_each_delivery(tmp_path):
    _write(tmp_path, "proof", 23)
    first, body = _read(tmp_path, "bindery")
    assert body.count("Print docket ") == 20
    assert "20 of 23 unsigned by this reader" in first
    assert "3 unsigned now across all threads" in first

    second, body = _read(tmp_path, "bindery")
    assert body.count("Print docket ") == 3
    assert "3 of 3 unsigned by this reader" in second
    assert "0 unsigned now across all threads" in second


def test_thread_filter_preserves_overall_queue(tmp_path):
    _write(tmp_path, "proof", 1)
    _write(tmp_path, "layout", 3)
    header, body = _read(tmp_path, "bindery", thread="proof")
    assert body.count("Print docket ") == 1
    assert "1 of 1 unsigned by this reader in the selected thread" in header
    assert "3 unsigned now across all threads" in header
