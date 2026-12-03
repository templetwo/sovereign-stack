"""Subprocess runner for tests/test_protected_coupling_readers.py (not a test module).

Builds a SCRATCH Sovereign root (HOME/.sovereign, so server.py AND metabolism.py,
which resolves ~/.sovereign from HOME, agree) holding dummy canary records, then
calls each reader through server.handle_tool and prints {tool: text} as JSON.

Refuses to run unless HOME, SOVEREIGN_ROOT and every resolved chronicle path sit
inside the scratch base. argv: <scratch_base> <mode>; mode is one of
  normal   - protected record designated, stakes intact
  none     - same records, NOTHING designated (the byte-identity control)
  unlink   - designated, stakes blob deleted     (fail-closed case)
  tamper   - designated, stakes blob overwritten (fail-closed case)
  noindex  - designated, archive index deleted   (fail-closed case)
"""

import asyncio
import json
import os
import sys
from pathlib import Path

base = Path(sys.argv[1]).resolve()
mode = sys.argv[2]
home = base / "home"
root = home / ".sovereign"
chron = root / "chronicle"
assert Path(os.environ["HOME"]).resolve() == home, os.environ["HOME"]
assert Path(os.environ["SOVEREIGN_ROOT"]).resolve() == root
assert "SOVEREIGN_CHRONICLE" not in os.environ

from sovereign_stack import protected, provenance  # noqa: E402
from sovereign_stack.memory import ExperientialMemory  # noqa: E402

assert str(provenance.default_chronicle_root().resolve()).startswith(str(base))

mem = ExperientialMemory(root=str(chron))
assert str(Path(mem.root).resolve()).startswith(str(base))


def rec(domain, content, **kw):
    p = mem.record_insight(
        domain=domain, content=content, layer="ground_truth", intensity=0.95, **kw
    )
    return json.loads(Path(p).read_text().splitlines()[-1])


rec("canarytest,ordinary", "Ordinary canary record ORDCANARY1 for the readers")
prot = rec("canarytest,protectedcase", "Protected canary record PROTCANARY1 for the readers")
arch = mem.archive_exchange(content="Stakes prose STAKESCANARY1", source="fixture", descriptor="s")
if mode != "none":
    protected.designate_protected(
        claim_ref=provenance.derive_claim_id(prot),
        stakes_archive_id=arch["archive_id"],
        designated_by="fixture",
        chronicle_root=str(chron),
        subject="canary",
        emotion="test",
    )
if mode == "unlink":
    for r in mem._read_archive_index():
        Path(r["path"]).unlink()
elif mode == "tamper":
    for r in mem._read_archive_index():
        Path(r["path"]).write_text("tampered")
elif mode == "noindex":
    (chron / "archives" / "index.jsonl").unlink()

from sovereign_stack import server  # noqa: E402

TAGS = ["canarytest", "protectedcase", "ordinary"]
CALLS = [
    ("context_retrieve", {"current_focus": "canary record readers", "limit": 20}),
    (
        "where_did_i_leave_off",
        {"source_instance": "fixture", "domain_tags": TAGS, "full_content": True},
    ),
    ("arrive", {"source_instance": "fixture"}),
    ("spiral_inherit", {"full_content": True}),
    ("prior_for_turn", {"domain_tags": TAGS, "k": 3, "full_content": True}),
    ("get_inheritable_context", {}),
    ("reflexive_surface", {"domain_tags": TAGS}),
    ("get_open_threads", {"limit": 50}),
    ("triage_threads", {"current_domain_tags": ["canarytest"]}),
]


async def go():
    out = {}
    for name, args in CALLS:
        try:
            # A reader retired from the published surface (get_inheritable_context,
            # 2026-12-02) keeps its body, and the coupling invariant still holds
            # for that body: it is reached the way the 2026-09-06 retirement's
            # own tests reach a retained body, through _dispatch_registered_tool.
            if name in server.RETIRED_TOOLS:
                res = await server._dispatch_registered_tool(name, args)
            else:
                res = await server.handle_tool(name, args)
            out[name] = "\n".join(getattr(x, "text", str(x)) for x in res)
        except Exception as exc:  # recorded, never swallowed silently
            out[name] = "EXC " + repr(exc)
    return out


print("RESULT_JSON=" + json.dumps(asyncio.run(go())))
