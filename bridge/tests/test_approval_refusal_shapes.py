"""The bridge's refusals of an approval request keep the shapes the Claude and
Gemini doors read to tell the owner which setting is missing (2026-12-22,
clients/bridge_core/approval_refusal.py). If one changes, the owner's log line
would go back to naming nothing, so each is held here against the real bridge.
"""

from __future__ import annotations

import json

import bridge
import pytest
from bridge_core.approval_refusal import why_refused
from fastapi import HTTPException


def test_no_public_address():
    refusal = bridge._no_public_base_response()
    assert "PUBLIC_BASE_URL is not set" in why_refused(
        refusal.status_code, json.loads(refusal.body)
    )


def test_no_approval_secret(monkeypatch):
    monkeypatch.setenv("ARRIVAL_GATE_ENABLED", "true")
    monkeypatch.delenv("ARRIVAL_DECIDE_SECRET", raising=False)
    with pytest.raises(HTTPException) as refusal:
        bridge._gate_or_404()
    said = why_refused(refusal.value.status_code, {"detail": refusal.value.detail})
    assert "ARRIVAL_DECIDE_SECRET is not set" in said


def test_the_bridge_was_started_without_its_key(monkeypatch):
    monkeypatch.setattr(bridge, "BEARER_TOKEN", "")
    with pytest.raises(HTTPException) as refusal:
        bridge.check_auth(None)
    said = why_refused(refusal.value.status_code, {"detail": refusal.value.detail})
    assert said == "BRIDGE_TOKEN is not set in the bridge's environment or its credential file"
