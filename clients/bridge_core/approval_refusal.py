"""Why a phone approval could not be started, in words for the owner's log.

The Claude and Gemini doors ask the bridge to put a sign-in in front of the
owner. Several different causes used to leave the same log line, "returned
HTTP 503" (2026-12-22). This names the setting behind each one.

FOR THE LOG ONLY. A caller from outside is shown one general sentence whatever
the cause. The text is always one written here, never a copy of what the bridge
sent, and no value of any setting is in it.
"""

from __future__ import annotations

STACK_KEY_MISSING = (
    "BRIDGE_TOKEN is not set in the environment this Stack was started with, so the "
    "bridge cannot be asked for a phone approval"
)
BRIDGE_NOT_ANSWERING = "the bridge did not answer; check that it is running"

_WHERE = "in the bridge's environment or its credential file"


def why_refused(status_code: int, body: object) -> str:
    """The likely cause of a non-2xx answer from the bridge's approval routes."""
    said = body if isinstance(body, dict) else {}
    if said.get("failure_class") == "no_public_address":
        return f"PUBLIC_BASE_URL is not set {_WHERE}, so no approval link can be built"
    if status_code == 404:
        return (
            f"phone approval is switched off at the bridge: ARRIVAL_DECIDE_SECRET is not set "
            f"{_WHERE}, or ARRIVAL_GATE_ENABLED is false there"
        )
    if status_code in (401, 403):
        return (
            "the bridge did not accept this Stack's BRIDGE_TOKEN: it must be the same value "
            "the bridge was started with, at least 32 characters long"
        )
    if status_code == 503 and str(said.get("detail", "")).startswith("Bridge token not configured"):
        return f"BRIDGE_TOKEN is not set {_WHERE}"
    if status_code == 429:
        return "the bridge's own limit on approval requests or notifications was reached"
    return "the bridge gave no reason this door knows"
