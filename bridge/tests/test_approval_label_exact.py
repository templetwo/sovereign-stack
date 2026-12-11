"""The approval label names the Gemini door only for the Gemini door's own
address (round 1, F11; reader B notes point 8).

Before: any audience whose path ended /gemini/mcp, on any host, was labelled
"Gemini door". Now only the address the door itself stores as its audience
(GEMINI_BRIDGE_ISSUER + "/mcp", read the same way the door reads it) is. The
three Claude strings are held byte-identical by test_approval_label.py.
"""

from __future__ import annotations

import approval_gate as apg

OWN = "https://stack.templetwo.com/gemini/mcp"


def test_the_doors_own_address_is_the_gemini_door(monkeypatch):
    monkeypatch.delenv("GEMINI_BRIDGE_ISSUER", raising=False)
    assert apg.door_label(OWN) == "Gemini door"


def test_another_host_ending_gemini_mcp_keeps_the_claude_wording(monkeypatch):
    monkeypatch.delenv("GEMINI_BRIDGE_ISSUER", raising=False)
    for aud in (
        "https://x/foo/gemini/mcp",
        "https://evil.example/gemini/mcp",
        "https://stack.templetwo.com.evil.example/gemini/mcp",
        "http://stack.templetwo.com/gemini/mcp",
        "https://stack.templetwo.com/x/gemini/mcp",
        "https://stack.templetwo.com:8443/gemini/mcp",
        "https://STACK.templetwo.com/gemini/mcp",
    ):
        assert apg.door_label(aud) == "Claude connector", aud


def test_the_claude_push_for_a_look_alike_audience_is_the_claude_text(monkeypatch):
    monkeypatch.delenv("GEMINI_BRIDGE_ISSUER", raising=False)
    monkeypatch.setenv("ARRIVAL_DECIDE_SECRET", "s" * 32)
    req = {
        "approval_id": "aid-1",
        "code": "amber-ash",
        "client_id": "client-x",
        "redirect_uri": "https://claude.ai/api/mcp/auth_callback",
        "audience": "https://x/foo/gemini/mcp",
        "summary": "",
    }
    msg = apg.build_approval_ntfy_message(req, "https://example.test")
    assert msg["title"] == "Approve Claude connector · amber-ash · client client-x → claude.ai"


def test_a_configured_issuer_moves_the_address(monkeypatch):
    monkeypatch.setenv("GEMINI_BRIDGE_ISSUER", "https://other.example/gem")
    assert apg.door_label("https://other.example/gem/mcp") == "Gemini door"
    assert apg.door_label(OWN) == "Claude connector"
