"""
The owner's inbox lists pending proposals newest first by the MOMENT of their
timestamp (Local Time Law, part 3; 2026-12-02). Proposals are now stamped in
the owner's local time with its offset, beside older ones stamped in UTC; the
old text sort put a newer local-time proposal below an older UTC one.

Made-up rows only: the queue reader and the item builder are replaced, so
nothing on disk is read or written.
"""

from __future__ import annotations

import owner_gate

ROWS = [
    # 23:00 UTC on 12-02: the OLDER moment, the LATER text.
    {"id": "older-utc", "status": "pending", "timestamp": "2026-12-02T23:00:00+00:00"},
    # 01:00 UTC on 12-03: the NEWER moment, the EARLIER text.
    {"id": "newer-local", "status": "pending", "timestamp": "2026-12-02T20:00:00.500000-05:00"},
    # 02:00 UTC on 12-03, spelt Z.
    {"id": "newest-z", "status": "pending", "timestamp": "2026-12-03T02:00:00Z"},
    # A naive proposal stamp is UTC (the proposal writer's convention): 22:00 UTC on 12-02.
    {"id": "oldest-naive", "status": "pending", "timestamp": "2026-12-02T22:00:00"},
]


class _FakeOps:
    def list(self, status):
        return ROWS


def test_inbox_is_newest_first_by_moment(monkeypatch):
    monkeypatch.setattr(owner_gate, "_ops", lambda name: _FakeOps())
    monkeypatch.setattr(owner_gate, "_not_decidable_names", list)
    monkeypatch.setattr(
        owner_gate,
        "_item_from",
        lambda name, ops, row, with_commit_check=False: {
            "status": "pending",
            "item_id": f"{name}:{row['id']}",
            "created_at": row["timestamp"],
        },
    )
    out = owner_gate.inbox(limit=50)
    ids = [it["item_id"].split(":", 1)[1] for it in out["items"]]
    per_substrate = ["newest-z", "newer-local", "older-utc", "oldest-naive"]
    # Two decidable substrates read the same made-up rows; each pair of equal
    # moments ties and keeps the text order, so every moment appears twice in a row.
    assert ids == [x for x in per_substrate for _ in (0, 1)]
