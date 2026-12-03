"""The bridge suite carries the same touch guard as the Stack suite (H2).

bridge/conftest.py points HOME at a folder made for the run before `bridge`,
`session_tokens` or a connector is imported, and installs the audit hook that
fails any test reading or writing under the live root. The probe reads a
made-up name that does not exist; nothing here writes.
"""

from __future__ import annotations

import os
import pwd
from pathlib import Path

import pytest

from sovereign_stack import live_store_guard as lsg

REAL_LIVE = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".sovereign"
PROBE = REAL_LIVE / "__touch_guard_probe_made_up_name_never_exists__"


def test_a_read_under_the_live_root_is_refused_naming_test_and_path(request):
    with pytest.raises(lsg.LiveStoreTouched) as e:
        PROBE.read_text()
    assert request.node.nodeid in str(e.value) and str(PROBE) in str(e.value)
    assert lsg.take_touches()  # consumed: the refusal above is the proof


def test_the_import_time_paths_are_off_the_live_store():
    """Paths bound at import that no fixture rebinds (the ones conftest's
    _no_live_stores rebinds per test would prove nothing here)."""
    from claude_bridge import elevation
    from grok_bridge import GROK_CONTEXT as grok_ctx

    import bridge

    live = str(REAL_LIVE.resolve())
    for value in (bridge.SIGNAL_DIR, elevation._CLAUDE_DIR, grok_ctx.audit_dir):
        assert not str(Path(value).resolve()).startswith(live), value
