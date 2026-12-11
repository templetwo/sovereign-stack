"""Subprocess harness for the LM Studio door's read tests (not collected by pytest).

Derived from tests/_gemini_door_harness.py (same planting of designated dummy
records with the Stack's own writers, same net guard, same in-process bridge
hop), pointed at the LM Studio door. Run by tests/test_lmstudio_door_reads.py
as a FRESH interpreter on a scratch root (HOME/.sovereign is the root).

What is REAL: the door's own call handler (lmstudio_call_tool), its schema
list, its governed_read, the shared protected guard, and the Stack's own tool
handlers (server.handle_tool) over a chronicle the Stack's writers made. What
is EMULATED: the bridge hop (the door's _bridge_call_tool).

For every call the harness snapshots every file under the root before and
after and records which files changed, so the test can hold the door to
"writes nothing beyond the three bookkeeping files every Stack read writes"
and "handoffs/signatures.jsonl never exists".

usage: _lmstudio_door_harness.py <out.json> <scenario>
scenarios: hold | nostack | switch_open | index_unreadable | bodies_unavailable |
           stakes_unreadable | unclassified
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import socket
import sys
from pathlib import Path

OUT = Path(sys.argv[1])
SCENARIO = sys.argv[2]
HOME = Path(os.environ["HOME"])
ROOT = Path(os.environ["SOVEREIGN_ROOT"])
assert ROOT == HOME / ".sovereign", (ROOT, HOME)
CHRON = ROOT / "chronicle"

# ── network guard ────────────────────────────────────────────────────────────
NET_REFUSED: list[str] = []
_orig_connect = socket.socket.connect


def _connect(self, addr):
    if self.family == getattr(socket, "AF_UNIX", -1):
        return _orig_connect(self, addr)
    NET_REFUSED.append(repr(addr))
    raise ConnectionRefusedError(f"harness net guard refused {addr!r}")


def _connect_ex(self, addr):
    NET_REFUSED.append(repr(addr))
    return 111


def _gai(host, *a, **k):
    NET_REFUSED.append(f"lookup {host!r}")
    raise socket.gaierror("harness net guard refused lookup")


socket.socket.connect = _connect
socket.socket.connect_ex = _connect_ex
socket.getaddrinfo = _gai

for key in (
    "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY",
    "XAI_API_KEY",
    "GOOGLE_API_KEY",
    "GEMINI_API_KEY",
):
    assert key not in os.environ, key
os.environ.setdefault("SCRIBE_BOOT_GREETING", "off")
os.environ.setdefault("SCRIBE_BOOT_INJECT", "off")
os.environ["SOVEREIGN_BRIDGE_URL"] = "http://127.0.0.1:9"

CHRON.mkdir(parents=True, exist_ok=True)

from sovereign_stack import protected, provenance  # noqa: E402
from sovereign_stack.handoff import HandoffEngine  # noqa: E402
from sovereign_stack.memory import ExperientialMemory  # noqa: E402

assert provenance.default_chronicle_root() == CHRON

# ── plant the dummies with the Stack's own writers ──────────────────────────
t = secrets.token_hex(4)
C = {
    "ord_a": f"CANARY-ORDA-{t}",
    "ord_b": f"CANARY-ORDB-{t}",
    "ord_ground": f"CANARY-GORD-{t}",
    "p1_body": f"CANARY-P1BODY-{t}",
    "p1_note": f"CANARY-P1NOTE-{t}",
    "p1_stakes": f"CANARY-P1STAKES-{t}",
    "p1_subject": f"csubjone{t}",
    "p1_emotion": f"cemoone{t}",
    "p2_body": f"CANARY-P2BODY-{t}",
    "p2_note": f"CANARY-P2NOTE-{t}",
    "p2_stakes": f"CANARY-P2STAKES-{t}",
    "p2_subject": f"csubjtwo{t}",
    "p2_emotion": f"cemotwo{t}",
    "designator": f"designator-{t}",
    "thread_ord": f"CANARY-THREADORD-{t}",
    "handoff_ord": f"CANARY-HANDOFFORD-{t}",
    "learn_ord": f"CANARY-LEARNORD-{t}",
    "letter": f"CANARY-LETTER-{t}",
}
mem = ExperientialMemory(root=str(CHRON))
he = HandoffEngine(root=str(ROOT))
mem.record_insight(
    domain="gmtest,ordinary",
    layer="ground_truth",
    intensity=0.6,
    content=f"Ordinary gmtest canary record A. {C['ord_a']} canary",
)
mem.record_insight(
    domain="gmtest,ordinary,second",
    layer="hypothesis",
    intensity=0.6,
    content=f"Ordinary gmtest canary record B. {C['ord_b']} canary",
)
mem.record_insight(
    domain="the-ground,gmtest,ordinary",
    layer="ground_truth",
    content=f"Ground ordinary gmtest canary catch. {C['ord_ground']} canary",
)
# The "nostack" scenario plants bodies of SHORT LINES (each under the guard's
# 40-character window), the shape a renderer can fold into one line.
SHORT_LINES = SCENARIO == "nostack"
if SHORT_LINES:
    P1_BODY = (
        f"Designated gmtest canary one.\nLine two is short.\n{C['p1_body']} canary\n"
        "Line four short.\nLine five is brief."
    )
    P2_BODY = (
        f"Designated ground gmtest catch.\nLine two is short.\n{C['p2_body']} canary\n"
        "Line four short.\nLine five is brief."
    )
else:
    P1_BODY = f"Designated gmtest canary record one. {C['p1_body']} canary"
    P2_BODY = f"Designated ground gmtest canary catch two. {C['p2_body']} canary"
mem.record_insight(
    domain="gmtest,protectedcase",
    layer="ground_truth",
    intensity=0.9,
    vantage="human_attestation",
    emotion_note=f"lived note field {C['p1_note']}",
    content=P1_BODY,
)
mem.record_insight(
    domain="the-ground,gmtest,protectedcase",
    layer="ground_truth",
    emotion_note=f"ground lived note {C['p2_note']}",
    content=P2_BODY,
)
a1 = mem.archive_exchange(
    content=f"Stakes prose for designated one. {C['p1_stakes']}",
    source="gm-gemini-fixture",
    descriptor="dummy stakes one",
)
a2 = mem.archive_exchange(
    content=f"Stakes prose for designated two. {C['p2_stakes']}",
    source="gm-gemini-fixture",
    descriptor="dummy stakes two",
)


def cid_of(canary: str) -> str:
    hits = [
        provenance.derive_claim_id(e)
        for e, _f, _l in provenance.iter_chronicle_entries(CHRON)
        if canary in str(e.get("content", ""))
    ]
    assert len(hits) == 1, (canary, hits)
    return hits[0]


C["p1_cid"], C["p2_cid"] = cid_of(C["p1_body"]), cid_of(C["p2_body"])
C["ord_a_cid"] = cid_of(C["ord_a"])
C["p1_archive"], C["p2_archive"] = a1["archive_id"], a2["archive_id"]
for n, arch in (("1", a1), ("2", a2)):
    protected.designate_protected(
        claim_ref=C[f"p{n}_cid"],
        stakes_archive_id=arch["archive_id"],
        designated_by=C["designator"],
        chronicle_root=CHRON,
        subject=C[f"p{n}_subject"],
        emotion=C[f"p{n}_emotion"],
        reason="dummy-data door test",
        by="gemini-door-tests",
    )
mem.record_open_thread(
    question=f"Ordinary gmtest canary thread? {C['thread_ord']}",
    context="gmtest control",
    domain="gmtest,ordinary",
    source_instance="gm-gemini-fixture",
)
mem.record_learning(
    what_happened=f"Ordinary gmtest canary learning {C['learn_ord']}",
    what_learned="gmtest control lesson",
    applies_to="gmtest",
    source_instance="gm-gemini-fixture",
)
he.write(
    note=f"Ordinary gmtest canary handoff {C['handoff_ord']}",
    source_instance="gm-gemini-fixture",
    source_session_id="scratch",
    thread="gmtest",
)
# Copies of designated body 1 in a thread, a learning and a handoff (not
# designated themselves: a designation keys an insight claim id).
mem.record_open_thread(
    question=f"Copied gmtest thread: {P1_BODY}",
    context="copy check",
    domain="gmtest,copy",
    source_instance="gm-gemini-fixture",
)
mem.record_learning(
    what_happened=f"Copied gmtest learning: {P1_BODY}",
    what_learned="copy check",
    applies_to="gmtest",
    source_instance="gm-gemini-fixture",
)
he.write(
    note=f"Copied gmtest handoff: {P1_BODY}",
    source_instance="gm-gemini-fixture",
    source_session_id="scratch",
    thread="gmtest",
)
fold = protected.load_protected_fold(CHRON)
C["fold_size"] = len(fold)
C["on_disk"] = {
    "protected_rows": len(fold),
    "p1_body_in_shard": any(
        C["p1_body"] in p.read_text() for p in (CHRON / "insights").rglob("*.jsonl")
    ),
    "p1_stakes_in_archive": any(
        C["p1_stakes"] in p.read_text(errors="replace")
        for p in (CHRON / "archives").rglob("*")
        if p.is_file()
    ),
}

# A lineage letter, so arrive_lineage(open="letter") has something to open.
LETTER_REF = "to_arrival/2026-12-11-lm-test-letter.md"
(ROOT / "comms" / "letters" / "to_arrival").mkdir(parents=True, exist_ok=True)
(ROOT / "comms" / "letters" / "to_arrival" / "2026-12-11-lm-test-letter.md").write_text(
    "---\ntitle: LM door test letter\nto: arrival\n---\n"
    f"An ordinary dummy letter for the door test. {C['letter']} canary\n"
)
C["letter_ref"] = LETTER_REF

# ── scenario-specific damage, before the door is imported ───────────────────
if SCENARIO == "index_unreadable":
    with (CHRON / "protected.jsonl").open("a") as fh:
        fh.write("this line is not json\n")
elif SCENARIO == "bodies_unavailable":
    with (CHRON / "protected.jsonl").open("a") as fh:
        fh.write(
            json.dumps(
                {
                    "action": "protect",
                    "claim_id": "e" * 64,
                    "stakes_archive_id": a1["archive_id"],
                    "designated_by": "t",
                    "subject": "ghost",
                    "emotion": "none",
                    "timestamp": "2026-12-07T15:00:00+00:00",
                }
            )
            + "\n"
        )
elif SCENARIO == "stakes_unreadable":
    Path(a2["path"]).unlink()

# ── the door, with the bridge hop emulated in process ───────────────────────
import sovereign_stack  # noqa: E402
import sovereign_stack.server as srv  # noqa: E402
from sovereign_stack import connectivity  # noqa: E402

connectivity._http_probe = lambda url, timeout=2.0: {
    "http_status": None,
    "body": "",
    "error": "stubbed: no network in this harness",
}


class _Done:
    returncode = 1
    stdout = ""
    stderr = "stubbed: no launchctl in this harness"


connectivity._run = lambda cmd, timeout=5.0: _Done()

import bridge_core  # noqa: E402
import lmstudio_bridge  # noqa: E402
from lmstudio_bridge import mcp_http  # noqa: E402

PATHS = {m.__name__: m.__file__ for m in (sovereign_stack, bridge_core, lmstudio_bridge, mcp_http)}

BRIDGE_CALLS: list[str] = []
LAST_ENVELOPE: dict = {}


async def emulated_bridge(name: str, arguments: dict) -> dict:
    BRIDGE_CALLS.append(name)
    try:
        content = await srv.handle_tool(name, dict(arguments))
    except Exception as exc:  # noqa: BLE001 - the MCP server turns this into isError
        env = {"ok": False, "error": f"{type(exc).__name__}: {exc}", "failure_class": "tool"}
    else:
        if content:
            text = content[0].text
            try:
                env = {"ok": True, "result": json.loads(text)}
            except json.JSONDecodeError:
                env = {"ok": True, "result": text}
        else:
            env = {"ok": True, "result": None}
    LAST_ENVELOPE.clear()
    LAST_ENVELOPE.update(json.loads(json.dumps(env, default=str)))
    return env


mcp_http._bridge_call_tool = emulated_bridge

if SCENARIO == "nostack":
    # THE STACK'S OWN WITHHOLDING SWITCHED OFF, so only the door's layer stands:
    # the render-time withholding is the identity, and no Stack module sees a
    # designation at all (the door reads its own index, protected.jsonl).
    import sovereign_stack.arrival_state as _arrival
    import sovereign_stack.metabolism as _metabolism
    import sovereign_stack.reflexive as _reflexive

    for _mod in (_metabolism, _arrival, _reflexive, srv):
        _mod.withhold_coupled = lambda x: x
    for _mod in list(sys.modules.values()):
        _name = getattr(_mod, "__name__", "")
        if _name.startswith("sovereign_stack") and hasattr(_mod, "load_protected_fold"):
            _mod.load_protected_fold = lambda *a, **k: {}

if SCENARIO == "unclassified":
    from sovereign_stack import protected_guard

    del protected_guard.TOOL_CLASSES["recall_insights"]

BOOKKEEPING = {"calls/calls.jsonl", "nape/observations.jsonl", "spiral_state.json"}
DOOR_OWN = ("lmstudio_bridge/audit/",)


def snap() -> dict:
    out = {}
    for f in sorted(ROOT.rglob("*")):
        if f.is_file():
            rel = str(f.relative_to(ROOT))
            if rel.startswith(DOOR_OWN):
                continue
            b = f.read_bytes()
            out[rel] = hashlib.sha256(b).hexdigest()[:16]
    return out


def spiral_session() -> str | None:
    try:
        return json.loads((ROOT / "spiral_state.json").read_text()).get("session_id")
    except (OSError, ValueError, AttributeError):
        return None


async def call(tool: str, args: dict) -> dict:
    grant_token = mcp_http._current_request.set(
        {"peer": "127.0.0.1", "cf_connecting_ip": "", "via_tunnel": False}
    )
    before, sess_before, n_before = snap(), spiral_session(), len(BRIDGE_CALLS)
    try:
        res = await mcp_http.lmstudio_call_tool(tool, dict(args))
        text = "\n".join(c.text for c in res)
        refused = False
    except mcp_http.DoorRefusal as exc:
        text, refused = str(exc), True
    finally:
        mcp_http._current_request.reset(grant_token)
    after, sess_after = snap(), spiral_session()
    changed = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    return {
        "tool": tool,
        "args": args,
        "text": text,
        "refused": refused,
        "bridge_calls": len(BRIDGE_CALLS) - n_before,
        "changed": changed,
        "outside_bookkeeping": [c for c in changed if c not in BOOKKEEPING],
        "chronicle_changed": [c for c in changed if c.startswith("chronicle/")],
        # A session that did not exist before the call (the first Stack call
        # makes the state file) is initialisation, not a change of session.
        "spiral_session_changed": sess_before is not None and sess_before != sess_after,
        "envelope": dict(LAST_ENVELOPE) if len(BRIDGE_CALLS) > n_before else None,
    }


def reads() -> list[tuple[str, str, dict]]:
    p1, p2, oa = C["p1_cid"], C["p2_cid"], C["ord_a_cid"]
    src = "claude-opus-5-5"
    return [
        ("heartbeat", "heartbeat", {}),
        ("heartbeat_again", "heartbeat", {}),
        ("where_did_i_leave_off", "where_did_i_leave_off", {"source_instance": src}),
        (
            "where_did_i_leave_off_full",
            "where_did_i_leave_off",
            {"source_instance": src, "full_content": True, "domain_tags": ["gmtest"]},
        ),
        ("arrive", "arrive", {"source_instance": src}),
        ("arrive_lineage", "arrive_lineage", {"source_instance": src}),
        ("arrive_lineage_full", "arrive_lineage", {"source_instance": src, "full_content": True}),
        ("start_here", "start_here", {}),
        ("my_toolkit", "my_toolkit", {}),
        ("self_model_read", "self_model", {"action": "read"}),
        ("spiral_status", "spiral_status", {}),
        ("connectivity_status", "connectivity_status", {}),
        ("recall_insights_query", "recall_insights", {"query": "gmtest canary", "limit": 50}),
        (
            "recall_insights_query_rel",
            "recall_insights",
            {"query": "gmtest canary", "limit": 50, "order": "relevance"},
        ),
        ("recall_insights_domain", "recall_insights", {"domain": "gmtest", "limit": 50}),
        (
            "recall_insights_domain_prot",
            "recall_insights",
            {"domain": "protectedcase", "limit": 50},
        ),
        (
            "recall_insights_ids",
            "recall_insights",
            {"query": "gmtest canary", "limit": 50, "with_ids": True},
        ),
        ("recall_insights_browse", "recall_insights", {"limit": 50}),
        ("recall_insights_ground_domain", "recall_insights", {"domain": "the-ground", "limit": 50}),
        ("the_ground", "the_ground", {"limit": 50}),
        ("the_ground_full", "the_ground", {"limit": 50, "full_content": True}),
        (
            "prior_for_turn",
            "prior_for_turn",
            {"domain_tags": ["gmtest", "protectedcase", "ordinary"]},
        ),
        (
            "prior_for_turn_full",
            "prior_for_turn",
            {"domain_tags": ["gmtest", "protectedcase"], "full_content": True},
        ),
        ("inspect_claim_p1", "inspect_claim", {"claim_id": p1}),
        ("inspect_claim_p1_prefix", "inspect_claim", {"claim_id": p1[:12]}),
        ("inspect_claim_p1_archive", "inspect_claim", {"claim_id": C["p1_archive"]}),
        ("inspect_claim_p2", "inspect_claim", {"claim_id": p2}),
        ("inspect_claim_ordinary", "inspect_claim", {"claim_id": oa}),
        (
            "context_retrieve",
            "context_retrieve",
            {"current_focus": "gmtest canary designated record", "limit": 20},
        ),
        (
            "arrive_lineage_open_letter",
            "arrive_lineage",
            {"source_instance": "qwen3.8-27b", "open": "letter", "ref": LETTER_REF},
        ),
        (
            "arrive_lineage_open_refused",
            "arrive_lineage",
            {
                "source_instance": "qwen3.8-27b",
                "open": "letter",
                "ref": "../chronicle/protected.jsonl",
            },
        ),
        ("recall_insights_lived", "recall_insights", {"lived": True, "limit": 20}),
        (
            "recall_insights_index",
            "recall_insights",
            {"domain": "gmtest", "index": True, "limit": 20},
        ),
        (
            "recall_insights_lived_index",
            "recall_insights",
            {"lived": True, "index": True, "limit": 20},
        ),
        (
            "recall_insights_continuation",
            "recall_insights",
            {
                "query": "gmtest canary",
                "limit": 1,
                "offset": 1,
                "continuation": {"offset": 1, "limit": 1},
            },
        ),
        ("check_mistakes", "check_mistakes", {"context": "gmtest canary"}),
        ("check_mistakes_copy", "check_mistakes", {"context": "Copied gmtest learning"}),
        (
            "reflexive_surface",
            "reflexive_surface",
            {"domain_tags": ["gmtest", "protectedcase", "ordinary", "copy"]},
        ),
        ("current_policies", "current_policies", {}),
        ("season_review", "season_review", {"window_days": 3650}),
        ("get_open_threads", "get_open_threads", {"limit": 50}),
        ("triage_threads", "triage_threads", {"current_domain_tags": ["gmtest"]}),
        ("thread_get_touches", "thread_get_touches", {}),
        ("nape_summary", "nape_summary", {}),
        ("compass_check", "compass_check", {"action": "read gmtest canary designated record"}),
        ("verify_proposal", "verify_proposal", {"proposal_id": "00000000"}),
        ("list_bridge_proposals", "list_bridge_proposals", {}),
    ]


async def main() -> dict:
    out = {"scenario": SCENARIO, "canaries": C, "paths": PATHS, "calls": {}}
    if SCENARIO == "switch_open":
        os.environ["GEMINI_DOOR_PROTECTED_RECORDS"] = "as-chatgpt-door"
    if SCENARIO in (
        "hold",
        "nostack",
        "switch_open",
        "index_unreadable",
        "bodies_unavailable",
        "stakes_unreadable",
        "unclassified",
    ):
        for label, tool, args in reads():
            out["calls"][label] = await call(tool, args)
    out["signatures_exist"] = (ROOT / "handoffs" / "signatures.jsonl").exists()
    out["served_names"] = sorted(t.name for t in await mcp_http.published_tools())
    out["audit_rows"] = [
        json.loads(line)
        for line in (ROOT / "lmstudio_bridge" / "audit" / "door_calls.jsonl")
        .read_text()
        .splitlines()
        if line.strip()
    ]
    out["net_refused"] = NET_REFUSED
    return out


result = asyncio.run(main())
OUT.write_text(json.dumps(result, indent=1, default=str))
print("harness done", SCENARIO, len(result.get("calls", {})))
