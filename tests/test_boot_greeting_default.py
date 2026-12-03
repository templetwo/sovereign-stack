"""The boot greeting is OFF unless asked for (patch 2.0.1, ruled 2026-12-02).

The full door's greeting calls a paid outside service when a key is present.
Before 2.0.1 an unset SCRIBE_BOOT_GREETING meant ON. Now only "on", "1",
"true" and "yes" (any case) turn it on; everything else, unset and empty
included, is off.

Every test here replaces the greeting path and the model client with stubs
that FAIL THE TEST if they are reached when they must not be, and record the
call (without calling anything outside) when they may be. Nothing here builds
a real client or reaches the network; the suite's own guard
(conftest._scribe_never_bills_or_writes_live) stays in force underneath.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from sovereign_stack import server
from sovereign_stack.scribe import bridge_integration as bi
from sovereign_stack.scribe import haiku_client as hc

ON_SPELLINGS = ("on", "1", "true", "yes", "ON", "On", "TRUE", "True", "YES", "Yes")
OFF_SPELLINGS = ("off", "0", "", "bananas", "OFF", "false", "no", " on", "on ", "y", "enabled")


@pytest.fixture
def stubs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict:
    """The door on a fresh root, with every greeting-side callable stubbed.

    `may_greet` decides what a reached stub does: False fails the test at
    once; True records the call and returns as a degraded greeting would
    (no session), so nothing outside is ever called either way."""
    root = tmp_path / ".sovereign"
    for sub in ("chronicle/insights", "chronicle/open_threads", "handoffs"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(server, "DEFAULT_ROOT", str(root))
    monkeypatch.setattr(
        "sovereign_stack.scribe.resident.ensure_resident_scribe", lambda *a, **k: None
    )
    box = {"may_greet": False, "reached": []}

    def _reached(name):
        box["reached"].append(name)
        if not box["may_greet"]:
            pytest.fail(f"the greeting path was reached ({name}) with the greeting off")

    async def spawn_and_greet(*_a, **_k):
        _reached("boot_spawn_and_greet_async")

    def greet(*_a, **_k):
        _reached("greet_session")

    def spawn(*_a, **_k):
        _reached("boot_spawn")
        raise AssertionError("boot_spawn is never called directly by the door")

    def client(*_a, **_k):
        _reached("get_client")

    class NoClient:
        def __init__(self, *_a, **_k):
            _reached("HaikuClient")
            raise AssertionError("an outside client was built")

    monkeypatch.setattr(bi, "boot_spawn_and_greet_async", spawn_and_greet)
    monkeypatch.setattr(bi, "greet_session", greet)
    monkeypatch.setattr(bi, "boot_spawn", spawn)
    monkeypatch.setattr(bi, "get_client", client)
    monkeypatch.setattr(hc, "HaikuClient", NoClient)
    return box


def _door() -> str:
    async def _run():
        result = await server._dispatch_tool(
            "where_did_i_leave_off", {"source_instance": "claude-test-greeting", "consume": False}
        )
        return result[0].text

    return asyncio.run(_run())


def test_unset_means_off_and_the_door_never_reaches_the_greeting(stubs, monkeypatch):
    monkeypatch.delenv("SCRIBE_BOOT_GREETING", raising=False)
    assert bi.boot_greeting_enabled() is False
    text = _door()
    assert stubs["reached"] == []
    assert "SCRIBE — OPTIONAL" not in text
    assert "scribe_handle" not in text


@pytest.mark.parametrize("value", ON_SPELLINGS)
def test_each_on_spelling_turns_it_on(stubs, monkeypatch, value):
    monkeypatch.setenv("SCRIBE_BOOT_GREETING", value)
    assert bi.boot_greeting_enabled() is True
    stubs["may_greet"] = True
    _door()
    assert stubs["reached"] == ["boot_spawn_and_greet_async"]


@pytest.mark.parametrize("value", OFF_SPELLINGS)
def test_every_other_value_is_off(stubs, monkeypatch, value):
    monkeypatch.setenv("SCRIBE_BOOT_GREETING", value)
    assert bi.boot_greeting_enabled() is False
    text = _door()
    assert stubs["reached"] == []
    assert "SCRIBE — OPTIONAL" not in text


def test_the_inject_flag_keeps_its_own_default():
    """Only the greeting's default moved; SCRIBE_BOOT_INJECT is untouched."""
    import os

    assert "SCRIBE_BOOT_INJECT" not in os.environ
    assert bi.boot_inject_enabled() is True
