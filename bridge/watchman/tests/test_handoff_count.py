"""The watchman counts handoffs by what the handoff store records today.

Since the signature ledger (2026-08-31) a reader SIGNS a handoff it receives
(signatures.jsonl), a pre-ledger consumption counts as that reader's
signature (consumed_by), and only a retirement (retirements.jsonl) clears a
handoff for everyone. Nothing sets consumed_at any more, so the watchman's old
count read every handoff since August as never received. It now counts the
handoffs nobody has received, and on a made-up store that number equals what
the store's own reader (sovereign_stack.handoff.HandoffEngine) says.

Everything here is a temporary folder with made-up handoffs and seats.
"""

import json
from pathlib import Path

import watchman_sweep
from conftest import write_handoff

from sovereign_stack.handoff import HandoffEngine


def _store_says(root) -> int:
    """The store's own reading: handoffs with no signer (ledger or legacy
    consumed_by, HandoffEngine.signers_of) that nobody retired."""
    eng = HandoffEngine(str(root))
    retired = eng.retired_ids()
    return sum(
        1
        for rec in eng.all(limit=10**9)
        if not eng.signers_of(rec["_path"]) and Path(rec["_path"]).name not in retired
    )


def _made_up_store(root):
    eng = HandoffEngine(str(root))
    h = root / "handoffs"
    for name in ("a.json", "b.json", "c.json", "d.json", "e.json", "f.json"):
        write_handoff(root, name)
    # Signed by one reader in the ledger, as boots do since August: received.
    eng.sign(str(h / "a.json"), "made-up-seat-one")
    # Signed by two readers: received, counted once.
    eng.sign(str(h / "b.json"), "made-up-seat-one")
    eng.sign(str(h / "b.json"), "made-up-seat-two")
    # Retired, never signed: cleared for everyone.
    eng.retire(str(h / "c.json"), "made-up-seat-one", "made-up reason")
    # Pre-ledger consumption (consumed_at and consumed_by set): received.
    write_handoff(root, "g.json", consumed_at="2026-07-01T00:00:00Z")
    # d, e, f: nobody has received them.
    (h / "poison.json").write_text("[1, 2]", encoding="utf-8")
    with open(h / "signatures.jsonl", "a", encoding="utf-8") as fh:
        fh.write("not json\n\n")
    return eng


def test_count_equals_the_store_s_own_reader(sov_root):
    _made_up_store(sov_root)
    surface, items, count = watchman_sweep.scan_handoffs(sov_root, {})
    assert surface["ok"] is True
    assert count == _store_says(sov_root) == 3
    assert "unreceived=3" in surface["note"] and "corrupt skipped=1" in surface["note"]


def test_signing_lowers_the_count_and_is_a_delta(sov_root):
    eng = _made_up_store(sov_root)
    _, items, first = watchman_sweep.scan_handoffs(sov_root, {})
    assert items == []  # no previous count: baseline, no delta
    eng.sign(str(sov_root / "handoffs" / "d.json"), "made-up-seat-three")
    _, items, second = watchman_sweep.scan_handoffs(
        sov_root, {watchman_sweep.HANDOFF_STATE_KEY: first}
    )
    assert second == first - 1 == _store_says(sov_root)
    (meta, _body) = items[0]
    assert meta["ref"] == "handoffs/unreceived-count"
    assert meta["detail"]["unreceived"] == second and meta["detail"]["previous"] == first
    assert meta["detail"]["newest_unreceived"] == ["e.json", "f.json"]


def test_a_non_dict_ledger_line_is_skipped_not_a_crash(sov_root):
    """The store's own reader would raise on a ledger line such as `42`
    (HandoffEngine._read_log keeps it and .get() trips); the watchman skips it
    and keeps counting, like the corrupt-file guard."""
    _made_up_store(sov_root)
    with open(sov_root / "handoffs" / "signatures.jsonl", "a", encoding="utf-8") as fh:
        fh.write("42\n[1]\n")
    surface, _items, count = watchman_sweep.scan_handoffs(sov_root, {})
    assert surface["ok"] is True and count == 3


def test_the_ledger_file_names_are_the_store_s_own():
    assert watchman_sweep.HANDOFF_SIGNATURES_LOG == HandoffEngine.SIGNATURES_LOG
    assert watchman_sweep.HANDOFF_RETIREMENTS_LOG == HandoffEngine.RETIREMENTS_LOG


def test_the_old_state_key_is_dropped_and_the_new_one_baselines_silently(
    sov_root, clean_fetchers, tmp_path
):
    """A state written before the change carries the dead count under the old
    key; the first sweep after must not report the change of meaning as a
    change of count, and the old key leaves the state."""
    from conftest import good_reply_for, make_fake_cosmic

    _made_up_store(sov_root)
    sdir = sov_root / "watchman"
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "state.json").write_text(
        json.dumps({"files": {}, "handoffs_unconsumed": 7, "heartbeat": {}, "sweeps": 4}),
        encoding="utf-8",
    )
    fake, _log = make_fake_cosmic(tmp_path, good_reply_for([]))
    watchman_sweep.run_sweep(sov_root, cosmic_bin=fake, **clean_fetchers)
    state = json.loads((sdir / "state.json").read_text())
    assert state[watchman_sweep.HANDOFF_STATE_KEY] == 3
    assert "handoffs_unconsumed" not in state
