"""The phone push and the decide page name the door being approved (a build ruling
of 2026-12-07). For the Claude connector the three strings are
byte-identical to version 2.0.3; for the Gemini door's audience they name it."""

from __future__ import annotations

import approval_gate as apg
import pytest

CLAUDE_AUD = "https://stack.example/claude/mcp"
GEMINI_AUD = "https://stack.example/gemini/mcp"


@pytest.fixture(autouse=True)
def _the_doors_address(monkeypatch):
    monkeypatch.setenv("GEMINI_BRIDGE_ISSUER", "https://stack.example/gemini")


def _req(audience, summary=""):
    return {"approval_id": "aid-1", "code": "amber-ash", "client_id": "client-x",
            "redirect_uri": "https://claude.ai/api/mcp/auth_callback", "audience": audience,
            "summary": summary}


def _confirm(audience) -> str:
    return apg.CONFIRM_PAGE.format(aid="a", action="approve", exp=1, sig="s", code="amber-ash",
                                   client_id="client-x", redirect_uri="r", audience=audience,
                                   label="Approve", door_label=apg.door_label(audience))


def test_claude_texts_are_byte_identical_to_before(monkeypatch):
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", "s" * 32)
    for aud in (CLAUDE_AUD, "", None, "not a url"):
        msg = apg.build_approval_ntfy_message(_req(aud), "https://example.test")
        assert msg["title"] == "Approve Claude connector · amber-ash · client client-x → claude.ai"
        assert msg["message"].startswith("Claude connector authorize request\n")
        assert "<h2>Approve Claude connector</h2>" in _confirm(aud)


def test_gemini_audience_names_the_gemini_door(monkeypatch):
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", "s" * 32)
    msg = apg.build_approval_ntfy_message(_req(GEMINI_AUD), "https://example.test")
    assert msg["title"].startswith("Approve Gemini door · amber-ash · client client-x")
    assert msg["message"].startswith("Gemini door authorize request\n")
    assert "<h2>Approve Gemini door</h2>" in _confirm(GEMINI_AUD)
    # A caller's own summary still wins, as before.
    msg = apg.build_approval_ntfy_message(_req(GEMINI_AUD, "Approve Gemini door · client c"), "https://e")
    assert msg["message"].startswith("Approve Gemini door · client c\n")


def test_only_the_gemini_mcp_path_changes_the_label():
    assert apg.door_label("https://stack.example/gemini/mcp/") == "Gemini door"
    for aud in ("https://stack.example/gemini", "https://x/gemini/mcpx", "https://x/claude/mcp"):
        assert apg.door_label(aud) == "Claude connector"
