"""The first summary must count all waiting work, including work outside its preview."""

from sovereign_stack.handoff import HandoffEngine
from sovereign_stack.memory import ExperientialMemory
from tests import _phase4_fixture as fx


def _arrive(root, reader="day-shift"):
    return fx.run_door(root, "arrive", {"source_instance": reader})


def test_waiting_includes_handoffs_beyond_first_batch(tmp_path):
    engine = HandoffEngine(str(tmp_path))
    for i in range(23):
        engine.write(f"Bind proof {i}", "printer", "proof-run", "binding")
    assert "Handoffs waiting: 23 " in _arrive(tmp_path)
    fx.run_door(tmp_path, "where_did_i_leave_off", {"source_instance": "day-shift"})
    assert "Handoffs waiting: 3 " in _arrive(tmp_path)
    assert "Handoffs waiting: 23 " in _arrive(tmp_path, "night-shift")


def test_short_question_counts_even_without_a_preview(tmp_path):
    memory = ExperientialMemory(root=str(tmp_path / "chronicle"))
    memory.record_open_thread("Ship now?", domain="delivery", source_instance="dispatcher")
    text = _arrive(tmp_path)
    assert "Open threads (1)" in text
    assert "get_open_threads" in text
    assert "Ship now?" not in text


def test_open_count_includes_work_beyond_the_preview_window(tmp_path):
    memory = ExperientialMemory(root=str(tmp_path / "chronicle"))
    for i in range(51):
        memory.record_open_thread(
            f"Can we ship print {i} on Monday?", domain="delivery", source_instance="dispatcher"
        )
    text = _arrive(tmp_path)
    assert "Open threads (51)" in text
    assert text.count("Can we ship print ") == 4


def test_unavailable_queues_are_distinct_from_empty_queues(tmp_path, monkeypatch):
    def unavailable(*args, **kwargs):
        raise OSError("test store unavailable")

    monkeypatch.setattr(ExperientialMemory, "get_open_threads", unavailable)
    monkeypatch.setattr(HandoffEngine, "unsigned_by", unavailable)
    text = _arrive(tmp_path)
    assert "Open threads: unavailable" in text
    assert "Handoffs waiting: unavailable" in text
    full = fx.run_door(tmp_path, "where_did_i_leave_off", {"source_instance": "day-shift"})
    assert "Handoffs unavailable" in full
    assert "No handoffs waiting" not in full
