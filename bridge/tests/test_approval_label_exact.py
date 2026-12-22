"""The approval label names the Gemini door only for the Gemini door's own
address (round 1, F11; reader B notes point 8).

Before: any audience whose path ended /gemini/mcp, on any host, was labelled
"Gemini door". Now only the address the door itself stores as its audience
(GEMINI_BRIDGE_ISSUER + "/mcp", read the same way the door reads it) is. The
three Claude strings are held byte-identical by test_approval_label.py.
"""

from __future__ import annotations

import approval_gate as apg

OWN = "https://stack.example/gemini/mcp"


def test_the_doors_own_address_is_the_gemini_door(monkeypatch):
    monkeypatch.setenv("GEMINI_BRIDGE_ISSUER", "https://stack.example/gemini")
    assert apg.door_label(OWN) == "Gemini door"


def test_another_host_ending_gemini_mcp_keeps_the_claude_wording(monkeypatch):
    monkeypatch.setenv("GEMINI_BRIDGE_ISSUER", "https://stack.example/gemini")
    for aud in (
        "https://x/foo/gemini/mcp",
        "https://evil.example/gemini/mcp",
        "https://stack.example.evil.example/gemini/mcp",
        "http://stack.example/gemini/mcp",
        "https://stack.example/x/gemini/mcp",
        "https://stack.example:8443/gemini/mcp",
        "https://STACK.example/gemini/mcp",
    ):
        assert apg.door_label(aud) == "Claude connector", aud


def test_the_claude_push_for_a_look_alike_audience_is_the_claude_text(monkeypatch):
    monkeypatch.setenv("GEMINI_BRIDGE_ISSUER", "https://stack.example/gemini")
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


def test_public_base_url_alone_gives_the_door_its_address(monkeypatch):
    """The door derives its address from PUBLIC_BASE_URL when its own setting is
    unset (2026-12-22), so the label must read it the same way."""
    monkeypatch.delenv("GEMINI_BRIDGE_ISSUER", raising=False)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://stack.example/")
    assert apg.door_label(OWN) == "Gemini door"


def test_with_no_address_set_nothing_is_labelled_the_gemini_door(monkeypatch):
    monkeypatch.delenv("GEMINI_BRIDGE_ISSUER", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    for aud in (OWN, "https://elsewhere.example/gemini/mcp", "None/mcp", "/mcp", "/", "", None):
        assert apg.door_label(aud) == "Claude connector", aud


def test_with_no_address_set_the_doors_address_is_none_at_all(monkeypatch):
    """Asked of the function itself: a built-in address of any kind fails here,
    also one that the label test above does not happen to ask about."""
    monkeypatch.delenv("GEMINI_BRIDGE_ISSUER", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    assert apg.gemini_door_audience() is None
    monkeypatch.setenv("GEMINI_BRIDGE_ISSUER", "")
    monkeypatch.setenv("PUBLIC_BASE_URL", " ")
    assert apg.gemini_door_audience() is None


def test_the_bridge_reads_the_gemini_doors_setting_from_its_credential_file():
    import bridge

    assert "GEMINI_BRIDGE_ISSUER" in bridge._GATE_ENV_KEYS
