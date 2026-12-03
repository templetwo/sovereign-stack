"""Shared bridge config — single source of truth for all sovereign-bridge tools."""
import os
from pathlib import Path

BRIDGE_URL = os.getenv("BRIDGE_URL", "http://127.0.0.1:8100")
BRIDGE_PORT = int(os.getenv("BRIDGE_PORT", "8100"))
BRIDGE_TOKEN = ""

# SOVEREIGN_BRIDGE_ENV_FILE — the same test seam bridge.py carries, kept in
# step so a suite that isolates one module does not silently read the real
# credential file through the other. Unset, this is the deployed path exactly.
TOKEN_FILE = Path(
    os.environ.get("SOVEREIGN_BRIDGE_ENV_FILE")
    or (Path.home() / ".config" / "sovereign-bridge.env")
)
if TOKEN_FILE.exists():
    for line in TOKEN_FILE.read_text().splitlines():
        if line.startswith("BRIDGE_TOKEN="):
            BRIDGE_TOKEN = line.split("=", 1)[1].strip().strip('"').strip("'")
            break

if not BRIDGE_TOKEN:
    BRIDGE_TOKEN = os.getenv("BRIDGE_TOKEN", "")

HEADERS = {"Authorization": f"Bearer {BRIDGE_TOKEN}", "Content-Type": "application/json"}

# The Stack's root: SOVEREIGN_ROOT when set and not empty, else ~/.sovereign
# (paths-follow-the-root build, 2026-12-02; the Stack's own rule, written out so
# this file imports with nothing but the standard library).
SOVEREIGN_DIR = Path(os.environ.get("SOVEREIGN_ROOT") or (Path.home() / ".sovereign"))
CHRONICLE_DIR = SOVEREIGN_DIR / "chronicle"
COMMS_DIR = SOVEREIGN_DIR / "comms"
COMMS_INBOX = SOVEREIGN_DIR / "comms_inbox.txt"
ACTION_QUEUE = SOVEREIGN_DIR / "action_queue"
ACTION_LOG = SOVEREIGN_DIR / "action_log.jsonl"
