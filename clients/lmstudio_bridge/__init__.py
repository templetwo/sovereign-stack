"""
Sovereign Stack, LM Studio door (/lmstudio/mcp).

A READ-ONLY door for LM Studio (and the local models it runs, which connect
over MCP). Built 2026-12-11 on the owner's
picks of that day: read-only, with guidance for small models on using it.

  - Read-only by construction: the tool list is the Gemini door's Ring 1 minus
    every read that measured as writing something (rings.py). There is no
    Ring 2, no queue, no proposal tool, nothing that lands anywhere.
  - Auth is one dedicated static key sent as `Authorization: Bearer <key>`
    (LM Studio's mcp.json supports a headers object). The door keeps only the
    key's SHA-256, in a file outside the repository, compared in constant
    time, read on every request. No file, an unreadable file or a malformed
    hash means the door refuses everything. Deleting the file revokes the key
    at once, with no restart (auth.py).
  - Protected records are ALWAYS held back here: there is no switch (the
    Gemini door's switch is deliberately not read), and the guard is the
    shared sovereign_stack.protected_guard (mcp_http.governed_read).
  - Every request, refused or served, writes one audit row with the peer
    address and the forwarded (tunnel) address, never a key or an argument.

This package imports the Gemini door's package for two things only: its ring
list (to derive from, not copy) and its pure helpers (the last look, the
frame check). If that package fails to import, this door is off too, which is
the safe direction (the SSE server catches the failure and mounts nothing).
"""

SUBSTRATE = "lmstudio"
