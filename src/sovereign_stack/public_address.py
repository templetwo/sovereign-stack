"""The public address each sign-in door publishes, from the owner's settings.

Four doors let a cloud AI sign in: Claude (/claude), Gemini (/gemini), ChatGPT
(/openai) and Grok (/grok). Each tells the caller where to sign in and, for
Claude and Gemini, which address its passes are good for. That address is the
owner's own, taken in this order (2026-12-22):

  1. the door's own setting, exactly as written: CLAUDE_BRIDGE_ISSUER,
     GEMINI_BRIDGE_ISSUER, OPENAI_BRIDGE_ISSUER, GROK_BRIDGE_ISSUER;
  2. else PUBLIC_BASE_URL (the setting the bridge builds phone-approval links
     on), without a trailing slash, plus the door's path;
  3. else nothing: the door is NOT SET UP. It publishes no address and refuses
     sign-in with the sentence below. There is no built-in address to fall back
     to, so one owner's Stack can never send a caller to another owner's.

Settings come from the process environment only. A value that is empty or only
spaces counts as not set. Nothing here checks that an address is reachable.
"""

from __future__ import annotations

import os

PUBLIC_BASE_SETTING = "PUBLIC_BASE_URL"

# door name -> (the door's own setting, the door's path, the name people know)
_DOORS = {
    "claude": ("CLAUDE_BRIDGE_ISSUER", "/claude", "Claude"),
    "gemini": ("GEMINI_BRIDGE_ISSUER", "/gemini", "Gemini"),
    "openai": ("OPENAI_BRIDGE_ISSUER", "/openai", "ChatGPT"),
    "grok": ("GROK_BRIDGE_ISSUER", "/grok", "Grok"),
}


def public_base_url() -> str | None:
    """PUBLIC_BASE_URL without a trailing slash, or None when it is not set."""
    return (os.environ.get(PUBLIC_BASE_SETTING) or "").strip().rstrip("/") or None


def door_address(door: str) -> str | None:
    """The address this door publishes, or None when the door is not set up."""
    setting, path, _name = _DOORS[door]
    own = os.environ.get(setting) or ""
    if own.strip():
        return own  # as written, a trailing slash included
    base = public_base_url()
    return f"{base}{path}" if base else None


def door_not_set_up(door: str) -> dict:
    """The body a door that is not set up answers with (HTTP 503). It names the
    settings and no address."""
    setting, _path, name = _DOORS[door]
    return {
        "error": "door_not_set_up",
        "error_description": (
            f"The {name} door of this Stack is not set up: its owner has not set a "
            f"public address. The owner can set {PUBLIC_BASE_SETTING}, or {setting} "
            "for this door alone, in the environment the Stack is started with, and "
            "then restart the Stack."
        ),
    }
