"""
The door's key: one static key for this door only, kept as a SHA-256.

WHERE THE HASH LIVES. A file, read on EVERY request (so deleting or replacing
it revokes the key at once, with no restart):
  1. the path in LMSTUDIO_DOOR_KEY_FILE, if set; else
  2. <SOVEREIGN_ROOT>/lmstudio_bridge/door_key.sha256 (SOVEREIGN_ROOT unset
     means ~/.sovereign).
The file holds the 64 hex characters of sha256(key), one line. It should be
mode 0600. The key itself is never stored by the door; the owner keeps it
(it also sits in LM Studio's mcp.json, in plain text, on the machine that
calls this door).

FAILS CLOSED. No file, an empty or unreadable file, anything that is not 64
hex characters, an empty presented key: refused. The master BRIDGE_TOKEN
presented here is just a wrong key and is refused.

CONSTANT TIME. The presented key is hashed first and the two fixed-length
digests are compared with hmac.compare_digest, so neither the key's length
nor any prefix of it shows in the timing.

NOTHING HERE LOGS A KEY, A PRESENTED VALUE OR A HASH.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from pathlib import Path

KEY_FILE_ENV = "LMSTUDIO_DOOR_KEY_FILE"
KEY_PREFIX = "lmsd_"

_HEX64 = re.compile(r"[0-9a-f]{64}")

# Why the outcomes are words and not text: they go in the audit row.
OK = "ok"
NO_KEY_CONFIGURED = "refused_no_key_configured"
BAD_KEY = "refused_bad_key"
NO_KEY_PRESENTED = "refused_no_key_presented"


def key_file_path() -> Path:
    override = os.environ.get(KEY_FILE_ENV)
    if override:
        return Path(override)
    root = os.environ.get("SOVEREIGN_ROOT") or str(Path.home() / ".sovereign")
    return Path(root) / "lmstudio_bridge" / "door_key.sha256"


def digest_of(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def configured_digest() -> str | None:
    """The stored digest, or None if there is none that can be trusted."""
    try:
        text = key_file_path().read_text(encoding="ascii").strip().lower()
    except (OSError, UnicodeDecodeError):
        return None
    return text if _HEX64.fullmatch(text) else None


def check(presented: str) -> str:
    """OK, or the word for why not. Never raises."""
    try:
        stored = configured_digest()
        if stored is None:
            return NO_KEY_CONFIGURED
        if not presented:
            return NO_KEY_PRESENTED
        ok = hmac.compare_digest(digest_of(presented).encode("ascii"), stored.encode("ascii"))
        return OK if ok else BAD_KEY
    except Exception:  # noqa: BLE001 - anything unexpected refuses
        return NO_KEY_CONFIGURED


def mint() -> tuple[str, str]:
    """(key, digest) for a new key. The caller shows the key once and stores
    only the digest."""
    key = KEY_PREFIX + secrets.token_urlsafe(32)
    return key, digest_of(key)
