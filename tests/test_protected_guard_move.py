"""The protected-records guard moved from bridge/seat_identity.py to
sovereign_stack.protected_guard (2026-12-07, the Gemini door build).

What this file holds:
  * every name the guard section defined is importable from the new module;
  * bridge/seat_identity.py re-exports each one as the SAME object, so the
    bridge's call sites and its tests (which patch `si.TOOL_CLASSES` in place)
    reach the very objects the Gemini door uses;
  * the one edited function, chronicle_root(), resolves exactly as the seat
    path did (SOVEREIGN_CHRONICLE, then SOVEREIGN_ROOT/chronicle).

The behavioural proof is elsewhere and unchanged: bridge/tests/test_seat_protected.py
passes with its file untouched.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

MOVED = (
    "PROTECTED_ID_TOOLS",
    "_PROTECTED_ID_ARGS",
    "_CLAIM_FIELD_SEP",
    "_CLAIM_PREIMAGE_FIELDS",
    "ProtectedIndexUnreadable",
    "chronicle_root",
    "protected_index_path",
    "derive_claim_id",
    "ProtectedIndex",
    "load_protected_index",
    "_id_touches",
    "protected_call_refusal",
    "_is_protected_entry",
    "_FILTER_MAX_NODES",
    "filter_protected",
    "PROTECTED_BODY_GRAM",
    "PROTECTED_BODY_MIN_LENGTH",
    "PROTECTED_BODY_SCAN_MAX_BYTES",
    "PROTECTED_BODY_SCAN_MAX_FILES",
    "PROTECTED_BODIES_MAX_BYTES",
    "PROTECTED_TEXT_MAX_BYTES",
    "WITHHELD_MARK",
    "_METADATA_FIELDS",
    "_entry_bodies",
    "ProtectedBodiesUnavailable",
    "_iter_chronicle_files",
    "load_protected_bodies",
    "_grams",
    "_redact_string",
    "redact_protected_text",
    "TOOL_CLASS_STRUCTURED",
    "TOOL_CLASS_TEXT",
    "TOOL_CLASSES",
    "tool_class",
    "unclassified_refusal",
)


def _seat_identity():
    """Import bridge/seat_identity.py the way the bridge does (bridge/ on the path)."""
    bridge_dir = str(REPO / "bridge")
    added = bridge_dir not in sys.path
    if added:
        sys.path.insert(0, bridge_dir)
    try:
        import seat_identity

        return seat_identity
    finally:
        if added:
            sys.path.remove(bridge_dir)


def test_every_moved_name_is_in_the_shared_module():
    from sovereign_stack import protected_guard as pg

    missing = [n for n in MOVED if not hasattr(pg, n)]
    assert not missing, missing
    assert Path(pg.__file__).resolve().is_relative_to(REPO / "src"), pg.__file__


def test_seat_identity_re_exports_the_same_objects():
    from sovereign_stack import protected_guard as pg

    si = _seat_identity()
    assert Path(si.__file__).resolve().is_relative_to(REPO / "bridge"), si.__file__
    different = [n for n in MOVED if getattr(si, n, None) is not getattr(pg, n)]
    assert not different, different


def test_chronicle_root_precedence_is_the_seat_paths(monkeypatch, tmp_path):
    from sovereign_stack import protected_guard as pg

    monkeypatch.delenv("SOVEREIGN_CHRONICLE", raising=False)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(tmp_path / "root"))
    assert pg.chronicle_root() == tmp_path / "root" / "chronicle"
    monkeypatch.setenv("SOVEREIGN_CHRONICLE", str(tmp_path / "elsewhere"))
    assert pg.chronicle_root() == tmp_path / "elsewhere"
    assert pg.protected_index_path() == tmp_path / "elsewhere" / "protected.jsonl"


def test_the_section_is_gone_from_seat_identity_source():
    """No second copy left behind to drift: the literal tables live in ONE file."""
    import ast

    src = (REPO / "bridge" / "seat_identity.py").read_text()
    defs = {
        n.name
        for n in ast.walk(ast.parse(src))
        if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.col_offset == 0
    }
    # Only the fail-closed fallbacks (indented, under the except) may define these.
    assert not (defs & {"filter_protected", "load_protected_bodies", "redact_protected_text"})


def test_a_missing_stack_fails_closed_without_breaking_the_import(monkeypatch):
    """If sovereign_stack.protected_guard cannot be imported, seat_identity still
    imports (the bridge stays up) and every protected check refuses."""
    spec = importlib.util.spec_from_file_location(
        "seat_identity__no_guard", REPO / "bridge" / "seat_identity.py"
    )
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "seat_identity__no_guard", module)
    monkeypatch.setitem(sys.modules, "sovereign_stack.protected_guard", None)
    monkeypatch.syspath_prepend(str(REPO / "bridge"))
    spec.loader.exec_module(module)
    import pytest

    with pytest.raises(module.ProtectedIndexUnreadable):
        module.load_protected_index()
    assert module.tool_class("recall_insights") is None
    assert module.unclassified_refusal("recall_insights") is not None
