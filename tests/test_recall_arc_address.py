"""recall_arc sends its token only to an address the owner has named (2026-12-22).

The module reads its settings when loaded, so each case loads a fresh copy. The
one network call it makes (curl, through subprocess.run) is stubbed.
"""

from __future__ import annotations

import runpy
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

SOURCE = Path(__file__).resolve().parent.parent / "src" / "sovereign_stack" / "recall_arc.py"


@pytest.fixture
def calls(monkeypatch):
    made = []

    def run(cmd, **_kw):
        made.append(cmd)
        return SimpleNamespace(stdout='{"ok": true, "result": "answered"}')

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setenv("STACK_TOKEN", "x")
    return made


@pytest.mark.parametrize("setting", (None, "", "  "))
def test_with_no_address_it_refuses_and_sends_nothing(calls, monkeypatch, setting):
    if setting is None:
        monkeypatch.delenv("STACK_URL", raising=False)
    else:
        monkeypatch.setenv("STACK_URL", setting)
    stack_call = runpy.run_path(str(SOURCE))["stack_call"]
    refusal = None
    try:
        stack_call("recall_insights", {})
    except RuntimeError as exc:
        refusal = str(exc)
    assert calls == []
    assert refusal is not None and "STACK_URL env var not set" in refusal


def test_the_owners_address_is_the_one_called(calls, monkeypatch):
    monkeypatch.setenv("STACK_URL", "http://127.0.0.1:8100/api/call")
    stack_call = runpy.run_path(str(SOURCE))["stack_call"]
    assert stack_call("recall_insights", {}) == "answered"
    [cmd] = calls
    assert [part for part in cmd if "://" in part] == ["http://127.0.0.1:8100/api/call"]
