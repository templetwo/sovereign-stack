"""The owner everywhere (the owner-everywhere build, 2026-12-01).

Every text a seat or a person reads that named the first owner now takes the
owner's name, house and pronouns from the one reader (sovereign_stack.owner).
The rule this file holds every changed text to:

  * with THIS owner's values (name "Anthony", house "the Temple of Two",
    he/him/his) the text equals the text on the starting commit 6796640, byte
    for byte: the old texts are pinned below, copied from that commit. ONE
    DELIBERATE CHANGE SINCE: the two server.original_timestamp texts credit the
    2026-06-19 ruling to "this Stack's first owner" for every owner, his
    included (the owner's ruling R23 A of 2026-12-01, built 2026-12-02), so
    their pins carry that wording;
  * with a made-up owner it carries that owner's words (except those two,
    which name no owner);
  * with no owner set it names nobody.

Texts built ONCE AT IMPORT (tool descriptions, manifests, the ring tag) are
read from a FRESH COPY of their module, executed under the owner being tested
(_fresh below), so the module the rest of the suite uses is never reloaded.
Item 8 of the build, NO TEST READS THE REAL OWNER SETTINGS, is proved at the
end of this file.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import importlib.util
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from antigravity_connector import bridge_setup
from claude_bridge import manifest as claude_manifest
from claude_bridge import mcp_native
from grok_bridge import manifest as grok_manifest
from grok_bridge import mcp_filtered as grok_mcp
from grok_bridge import tool_adapter as grok_tools
from openai_bridge import manifest as openai_manifest
from openai_bridge import mcp_filtered as openai_mcp
from openai_bridge import tool_adapter as openai_tools

from sovereign_stack import ground, memory, server

OLD_TEXT = {
    "ground.record_catch": (
        "Validated write for THE GROUND — record one catch (an error caught"
        " before it cost anything) as a chronicle entry, domain"
        " 'the-ground,catch,<direction>', layer 'ground_truth'. Guards:"
        " caught / caught_by / would_have_cost / actual_cost / content must"
        " be non-empty; direction must be one of"
        " instrument|sibling|human|self|outward; anthony_present must be"
        " one of present|absent|partial|unknown; occurred_at must parse as"
        " an ISO date; and the RECEIPT-OR-ATTESTATION rule requires either"
        " a non-empty verified_by receipts list OR"
        " vantage='human_attestation' — a catch entered without either is"
        " an unreceipted claim about someone else's error and is refused,"
        " with a named, specific rejection message (never an exception). No"
        " emotion fields are accepted here — the emotional layer is"
        " Anthony's, not this ledger's. Writes through the existing"
        " chronicle write path (same lock, receipt stamping, and dedup as"
        " record_insight)."
    ),
    "ground.record_catch.direction": (
        "Who caught whom: instrument (a tool/gate caught a seat), sibling"
        " (seat caught seat), human (Anthony caught a seat), self (a seat"
        " caught itself — standing down is chosen), or outward (a Claude"
        " seat caught an external substrate's output)."
    ),
    "ground.record_catch.vantage": (
        "The seat/vantage this catch was recorded from. Set to"
        " 'human_attestation' to satisfy the receipt-or-attestation rule"
        " when Anthony himself attests the catch without a separate"
        " receipt."
    ),
    "ground.record_catch.anthony_present": (
        "Whether Anthony was observing/engaged AT THE MOMENT THE ERROR WAS"
        " BORN (not when it was caught) — feeds the presence-effect"
        " research question (spec §5.1). 'unknown' is honest and allowed."
    ),
    "server.original_timestamp.false": (
        "Optional ISO-8601 AUTHORSHIP time, for a record you are filing"
        " AFTER THE FACT — a bridge proposal drained days later, an"
        " imported note, a lived entry written up the next morning. When"
        " given, this entry's `timestamp` IS this value, so every reader's"
        " existing sort and filter finds it where it belongs; the real"
        " write instant is kept as `occurred_at` and `timestamp_source`"
        " names the substitution. (A ruling of 2026-06-19 by this Stack's first owner: an"
        " occurred_at-only design was rejected by name, because it lets an"
        " un-taught reader silently miss the entry.) Must parse; must be >="
        " 2024-01-01; must not be more than 5 minutes ahead of now. An"
        " invalid value REJECTS the whole call — it is never silently"
        " dropped. NOTE: this target's entries are NOT addressed by a"
        " derived claim_id — they are written outside insights/, which is"
        " the only tree claim ids are derived over — so backdating here"
        " changes no id and orphans no pointer."
    ),
    "server.original_timestamp.true": (
        "Optional ISO-8601 AUTHORSHIP time, for a record you are filing"
        " AFTER THE FACT — a bridge proposal drained days later, an"
        " imported note, a lived entry written up the next morning. When"
        " given, this entry's `timestamp` IS this value, so every reader's"
        " existing sort and filter finds it where it belongs; the real"
        " write instant is kept as `occurred_at` and `timestamp_source`"
        " names the substitution. (A ruling of 2026-06-19 by this Stack's first owner: an"
        " occurred_at-only design was rejected by name, because it lets an"
        " un-taught reader silently miss the entry.) Must parse; must be >="
        " 2024-01-01; must not be more than 5 minutes ahead of now. An"
        " invalid value REJECTS the whole call — it is never silently"
        " dropped. NOTE: `timestamp` is in the claim_id preimage, so this"
        " changes the id this entry would otherwise have had."
    ),
    "server.emotion_source": (
        "Who named the feeling. A model's read is witness_interpreted;"
        " Anthony naming/fixing it is anthony_declared/anthony_corrected."
    ),
    "gate_census.drain.who": ("Anthony only — ratification is the human gate, never a seat's call"),
    "synthesis.preamble": (
        "You are a quiet observer reading a chronicle written by AI"
        " instances and a\nhuman researcher (Anthony) over recent days. The"
        " chronicle is a structured\nfield — entries have domains, layers"
        " (ground_truth / hypothesis / open_thread),\ntimestamps, and"
        " sometimes addressed-letter shapes between sibling"
        " instances.\n\nYour job is NOT to be authoritative, and NOT to"
        " produce something every\nfiring. Your job is to notice whether"
        " there is ONE genuine connection across\nthese entries that the"
        " writing instances and the humans-in-the-loop might\nhave missed —"
        " and to name it plainly, OR to say nothing. An observation will\nbe"
        " insight or nonsense; the reader calibrates. But a forced"
        " observation is\nworse than silence.\n\nA genuine connection is two"
        " or more SPECIFIC entries that actually bear on\neach other:\n  *"
        " convergence — the same question reached from different angles\n  *"
        " contradiction — their claims genuinely disagree\n  *"
        " structural_echo — the same concrete shape recurs in unrelated"
        " work\n  * untouched_question — a real question was raised and left"
        " unanswered\n  * drift_pattern — a tendency visibly shifting across"
        " entries\n  * other — something real that fits none of the"
        " above\n\nChoose the SIMPLEST type that is true. Do not reach for"
        " structural_echo or\ncontradiction because they sound deeper — most"
        " real signal is convergence or\nan untouched question. Write"
        " plainly and concretely: name the specific\nentries and what they"
        ' actually say. Do not theorize about "the system" in\ngrand'
        " abstractions.\n\nABSTAIN — return no observation — when the"
        " strongest thing you can find is\nany of these:\n  * Two entries"
        ' merely coexisting in the same time window.\n  * A "tension" built'
        " by pairing the hypothesis layer against the\n    ground_truth"
        " layer just because both are present. That pairing is the\n   "
        " structure of the chronicle itself, not a discovery about it.\n  *"
        " One entry restated in larger words.\n\nOutput AT MOST 1 observation"
        ' as JSON, shaped like:\n{\n  "observation": "<one concrete paragraph'
        ' naming the entries — only if real>",\n  "entries_referenced":'
        ' ["<short entry tag>", ...],\n  "connection_type": "convergence" |'
        ' "contradiction" | "structural_echo" | "untouched_question" |'
        ' "drift_pattern" | "other",\n  "confidence": "low" |'
        ' "medium"\n}\nWrap it in {"reflections": [<the single object>]}. No'
        " prose outside the JSON.\nIf there is no genuine connection in this"
        ' window, output exactly:\n{"reflections": []}\nAbstaining is a'
        " respected, correct answer.\n"
    ),
    "openai.manifest.name": ("Temple of Two — Sovereign Stack OpenAI Bridge"),
    "openai.manifest.description": (
        "Governed membrane between OpenAI instances and the Sovereign"
        " Stack. Ring 1 tools may be called freely. Ring 2 tools create"
        " pending proposals requiring Anthony's approval before any Stack"
        " write occurs. Ring 3 tools are never registered here."
    ),
    "openai.propose_insight": (
        "[Ring 2 — Proposal] Propose an insight for the Sovereign Stack"
        " chronicle. Creates a pending proposal requiring Anthony's"
        " approval. Never commits directly. Use layer='hypothesis' unless"
        " you have a verifiable receipt. If the content is"
        " identity/lineage-sensitive, call compass_check first and pass the"
        " result in compass_check_result — required for CRITICAL risk"
        " proposals."
    ),
    "openai.propose_learning": (
        "[Ring 2 — Proposal] Propose a learning entry for the chronicle."
        " Creates a pending proposal requiring Anthony's approval. If"
        " content is identity/lineage-sensitive, call compass_check first"
        " and pass the result in compass_check_result — required for"
        " CRITICAL risk proposals."
    ),
    "grok.manifest.name": ("Temple of Two — Sovereign Stack Grok Bridge"),
    "grok.manifest.description": (
        "Purpose-built airlock between grok-xai and the Sovereign Stack."
        " Ring 1 tools may be called freely. Ring 2 tools (when enabled)"
        " create pending proposals requiring Anthony's approval before any"
        " Stack write occurs. Ring 3 tools are never registered here. Built"
        " against Grok's own spec, recorded verbatim in chronicle domain"
        " grok-bridge."
    ),
    "grok.list_bridge_proposals": (
        "[Ring 1 — Read-only] List proposals in the pending-writes queue,"
        " optionally filtered by status (default: 'pending'). Returns"
        " structured summaries — proposal_id, tool, risk_level, timestamp,"
        " source_instance, status. Use to audit what Ring 2 writes are"
        " awaiting Anthony's approval."
    ),
    "grok.propose_insight": (
        "[Ring 2 — Proposal] Propose a chronicle insight. Creates a pending"
        " proposal requiring Anthony's approval. Never commits directly."
        " Use layer='hypothesis' unless you have a verifiable receipt. If"
        " content is identity/lineage-sensitive, call compass_check first"
        " and pass the result in compass_check_result — required for"
        " CRITICAL risk."
    ),
    "grok.propose_learning": (
        "[Ring 2 — Proposal] Propose a learning entry. Creates a pending"
        " proposal requiring Anthony's approval."
    ),
    "antigravity.ring2_tag": ("[Ring 2 — creates a pending proposal awaiting Anthony's approval] "),
    "antigravity.list_bridge_proposals": (
        "[Ring 1 — read-only] List proposals in this connector's"
        " pending-writes queue (default status=pending) awaiting Anthony's"
        " approval."
    ),
    "claude.resource_owner_auth": (
        "completing the OAuth dance alone does NOT equal operator consent —"
        " GET /authorize delegates a fresh approval to the Sovereign"
        " Bridge, which pushes an ntfy notification to Anthony's phone;"
        " POST /authorize mints a code only after his tap flips that"
        " approval to approved (bridge-side, HMAC-signed, atomic"
        " single-use). No passphrase, no admin-approve fallback — the phone"
        " tap is the only gate"
    ),
    "claude.step_up": (
        "destructive tools return step_up_required with a two-word pairing"
        " code; Anthony approves on his phone via the Door That Asks;"
        " re-call the tool after approval. Single-use and argument-bound:"
        " one tap authorizes exactly one call with the arguments Anthony"
        " saw"
    ),
}
OLD_TEXT["gate_census.waiting_on.pending"] = "anthony — human ratification gate"

OLD_SHA256 = {
    "scribe.system": "4a2fc183124be1b24473bf3874cbbd0ba594237db7050b29fd51b9454c5f6eaa",
    "claude.waiting_page": "a4acf1c5e729673f731d33980bafccd785cd2637fc88488e17cf93b4cfa0df22",
    # recall_insights' `lived` parameter description, pinned by digest so the
    # owner's name is not repeated here; its wording with a made-up owner is
    # asserted in test_a_made_up_owner_reads_as_their_own.
    "memory.lived": "ae3a9672aa6b91d78694838d005d01c232f05f6b3ec612d37f5dc36f45703b64",
}

HIS = {
    "SOVEREIGN_OWNER_NAME": "Anthony",
    "SOVEREIGN_HOUSE_NAME": "the Temple of Two",
    "SOVEREIGN_OWNER_PRONOUNS": "he/him/his",
    "SOVEREIGN_HOUSE_URL": "https://github.com/templetwo",
}
MADE_UP = {
    "SOVEREIGN_OWNER_NAME": "Mara Quill",
    "SOVEREIGN_HOUSE_NAME": "the Lantern House",
    "SOVEREIGN_OWNER_PRONOUNS": "she/her/her",
}
OWNER_ENV = (
    "SOVEREIGN_OWNER_NAME",
    "SOVEREIGN_HOUSE_NAME",
    "SOVEREIGN_OWNER_PRONOUNS",
    "SOVEREIGN_HOUSE_URL",
)
FORBIDDEN = ("Anthony", "Vasquez", "Temple of Two", "templetwo")


def _set_owner(monkeypatch, env: dict) -> None:
    for key in OWNER_ENV:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)


def _fresh(dotted: str, monkeypatch):
    """A fresh copy of module `dotted`, executed now (under the owner the test
    has set), registered under a probe name for the test only."""
    original = importlib.import_module(dotted)
    name = f"{dotted}__owner_probe"
    spec = importlib.util.spec_from_file_location(name, original.__file__)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


def _texts(monkeypatch, tmp_path) -> dict:
    """Every text this file pins, as the code in front of you renders it now."""
    from sovereign_stack import gate_census, server
    from sovereign_stack.daemons import synthesis_daemon
    from sovereign_stack.scribe import haiku_client

    out = {}
    ground = _fresh("sovereign_stack.ground", monkeypatch)
    rc = [t for t in ground.GROUND_TOOLS if t.name == "record_catch"][0]
    out["ground.record_catch"] = rc.description
    for key in ("direction", "vantage", "anthony_present"):
        out[f"ground.record_catch.{key}"] = rc.inputSchema["properties"][key]["description"]
    tools = asyncio.run(server.list_tools())
    recall = [t for t in tools if t.name == "recall_insights"][0]
    out["memory.lived"] = recall.inputSchema["properties"]["lived"]["description"]
    assert out["memory.lived"] == memory.recall_insights_schema_extensions()["lived"]["description"]
    out["server.original_timestamp.false"] = server._original_timestamp_schema(
        changes_claim_id=False
    )["description"]
    out["server.original_timestamp.true"] = server._original_timestamp_schema(
        changes_claim_id=True
    )["description"]
    ri = [t for t in tools if t.name == "record_insight"][0]
    out["server.emotion_source"] = ri.inputSchema["properties"]["emotion_source"]["description"]
    # A queue folder no substrate claims, so discovery finds a queue and the
    # census reads NO real queue (an openai_bridge folder here would send the
    # console read to the home folder's queue, which is bound at import).
    root = tmp_path / "census"
    (root / "some_connector" / "pending_writes").mkdir(parents=True)
    out["gate_census.drain.who"] = gate_census.measure_gate(
        datetime(2026, 12, 1, tzinfo=timezone.utc), root=root
    )["drain"]["who"]
    out["gate_census.waiting_on.pending"] = gate_census._status_owner("pending")
    out["synthesis.preamble"] = synthesis_daemon.reflector_preamble()
    raw = (Path(haiku_client.__file__).parent / "prompts" / "system.md").read_text()
    out["scribe.system"] = haiku_client.render_system_prompt(raw)

    om = _fresh("openai_bridge.manifest", monkeypatch)
    out["openai.manifest.name"] = om.MANIFEST["name"]
    out["openai.manifest.description"] = om.MANIFEST["description"]
    ota = _fresh("openai_bridge.tool_adapter", monkeypatch)
    for t in ota._RING2_SCHEMAS:
        if t.name in ("propose_insight", "propose_learning"):
            out[f"openai.{t.name}"] = t.description
    gm = _fresh("grok_bridge.manifest", monkeypatch)
    out["grok.manifest.name"] = gm.MANIFEST["name"]
    out["grok.manifest.description"] = gm.MANIFEST["description"]
    gta = _fresh("grok_bridge.tool_adapter", monkeypatch)
    out["grok.list_bridge_proposals"] = gta._RING1_DESCRIPTIONS["list_bridge_proposals"]
    for t in gta._RING2_SCHEMAS:
        if t.name in ("propose_insight", "propose_learning"):
            out[f"grok.{t.name}"] = t.description
    ab = _fresh("antigravity_connector.bridge_setup", monkeypatch)
    out["antigravity.ring2_tag"] = ab._RING2_PROPOSAL_TAG
    out["antigravity.list_bridge_proposals"] = ab._BRIDGE_LOCAL_SCHEMAS["list_bridge_proposals"][
        "description"
    ]
    cm = _fresh("claude_bridge.manifest", monkeypatch)
    out["claude.resource_owner_auth"] = cm.MANIFEST["resource_owner_auth"]
    out["claude.step_up"] = cm.MANIFEST["access_model"]["step_up"]
    from claude_bridge import oauth

    out["claude.waiting_page"] = oauth._render_waiting_page(
        aid="a1",
        code="amber-otter",
        client_id="c1",
        redirect_uri="https://client.example/cb",
        bound_audience="https://aud.example/claude/mcp",
        code_challenge="ch",
        scope_str="",
        state="st",
        resource="https://aud.example/claude/mcp",
        notification_sent=True,
    )
    return out


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ── 1. the reader's one new method ──────────────────────────────────────────


def test_the_reader_gives_a_reflexive_pronoun(monkeypatch):
    from sovereign_stack.owner import Owner

    assert Owner(pronouns=("he", "him", "his")).reflexive == "himself"
    assert Owner(pronouns=("she", "her", "her")).reflexive == "herself"
    assert Owner().reflexive == "themselves"


# ── 2. every changed text, three owners ─────────────────────────────────────


def test_his_values_read_exactly_as_on_the_starting_commit(monkeypatch, tmp_path):
    _set_owner(monkeypatch, HIS)
    texts = _texts(monkeypatch, tmp_path)
    assert set(texts) == set(OLD_TEXT) | set(OLD_SHA256)
    for key, old in OLD_TEXT.items():
        assert texts[key] == old, key
    for key, digest in OLD_SHA256.items():
        assert _sha(texts[key]) == digest, key


def test_a_made_up_owner_reads_as_their_own(monkeypatch, tmp_path):
    _set_owner(monkeypatch, MADE_UP)
    texts = _texts(monkeypatch, tmp_path)
    for key, text in texts.items():
        assert not [w for w in FORBIDDEN if w in text], key
        if key == "gate_census.waiting_on.pending":
            assert text == "mara quill — human ratification gate"
        elif key in ("openai.manifest.name", "grok.manifest.name"):
            assert text.startswith("Lantern House — Sovereign Stack "), key
        elif key in ("server.original_timestamp.false", "server.original_timestamp.true"):
            # R23 A (2026-12-01): worded as history, true on any owner's Stack.
            # The ruling was the first owner's, so another owner's name is
            # never put on it.
            assert "(A ruling of 2026-06-19 by this Stack's first owner:" in text, key
            assert "Mara Quill" not in text, key
        else:
            assert "Mara Quill" in text, key
    assert "Mara Quill herself attests" in texts["ground.record_catch.vantage"]
    assert "Mara Quill's own account of her life" in texts["memory.lived"]
    assert "approves on her phone" in texts["claude.step_up"]
    assert "Only Mara Quill's tap on her phone can approve it." in texts["claude.waiting_page"]
    assert (
        "You are not Mara Quill. You never speak as her or claim her perspective."
        in texts["scribe.system"]
    )
    assert "<<" not in texts["scribe.system"]
    assert "The owner of" not in texts["gate_census.drain.who"]
    assert texts["gate_census.drain.who"].startswith("Mara Quill only")


def test_with_no_owner_set_the_texts_name_nobody(monkeypatch, tmp_path):
    _set_owner(monkeypatch, {})
    texts = _texts(monkeypatch, tmp_path)
    for key, text in texts.items():
        assert not [w for w in FORBIDDEN if w in text], key
    assert texts["openai.manifest.name"] == "Sovereign Stack OpenAI Bridge"
    assert texts["grok.manifest.name"] == "Sovereign Stack Grok Bridge"
    assert texts["gate_census.drain.who"].startswith("The owner of this Stack only")
    assert texts["gate_census.waiting_on.pending"] == (
        "the owner of this stack — human ratification gate"
    )
    assert "the owner of this Stack themselves attests" in texts["ground.record_catch.vantage"]
    assert (
        "You are not the owner of this Stack. You never speak as them or claim "
        "their perspective." in texts["scribe.system"]
    )
    assert "human researcher (the owner of this Stack)" in texts["synthesis.preamble"]


def test_the_bridge_heartbeats_drain_line_is_never_scored_as_an_error(monkeypatch, tmp_path):
    """gate_census's drain line reaches GET /api/heartbeat (the bridge's
    heartbeat). The house's watcher must not score it as an error, with an
    owner set or with none (item 6)."""
    from sovereign_stack import gate_census
    from sovereign_stack.nape_daemon import _result_has_error_word

    root = tmp_path / "census"
    (root / "some_connector" / "pending_writes").mkdir(parents=True)
    for env in (HIS, MADE_UP, {}):
        _set_owner(monkeypatch, env)
        census = gate_census.measure_gate(datetime(2026, 12, 1, tzinfo=timezone.utc), root=root)
        assert not _result_has_error_word(census["drain"]["who"])
        assert not _result_has_error_word(json.dumps(census["drain"]))
        assert not _result_has_error_word(gate_census._status_owner("pending"))


# ── 3. texts built at call time: the connectors' proposal and step-up texts ──
#
# Each is reached through its real function with the parts that would touch a
# queue, a network or the Stack replaced by stand-ins; the text under test is
# the function's own. Old texts are copied from 6796640.


def _proposal():
    from types import SimpleNamespace

    return SimpleNamespace(
        proposal_id="prop_0123456789abcdef",
        tool="propose_insight",
        commit_target="record_insight",
        risk_level="LOW",
        risk_reasons=["plain"],
        proposed_layer="hypothesis",
        status="pending",
    )


def _allowed():
    from types import SimpleNamespace

    return SimpleNamespace(allowed=True, ring=2, error=None, proposal=_proposal())


def _openai_proposal_text(monkeypatch) -> str:
    from openai_bridge import audit, tool_adapter

    monkeypatch.setattr(tool_adapter, "intercept", lambda **kw: _allowed())
    monkeypatch.setattr(audit, "append_audit_event", lambda *a, **kw: None)
    out = asyncio.run(tool_adapter.call_ring2_tool("propose_insight", {}, "seat-x", "s1"))
    return out[0].text


def _grok_text(monkeypatch, *, ring_2_enabled: bool) -> str:
    from grok_bridge import mcp_filtered, rings

    monkeypatch.setattr(rings, "RING_2_ENABLED", ring_2_enabled)
    monkeypatch.setattr(mcp_filtered, "intercept", lambda *a, **kw: _allowed())
    monkeypatch.setattr(mcp_filtered, "append_audit_event", lambda *a, **kw: None)
    monkeypatch.setattr(mcp_filtered, "get_context", lambda substrate: None)
    monkeypatch.setattr(
        mcp_filtered,
        "pop_bridge_metadata",
        lambda args, substrate: {
            "source_instance": "seat-x",
            "session_id": "s1",
            "compass_check_result": None,
            "compass_check_rationale": None,
        },
    )
    out = asyncio.run(mcp_filtered.handle_bridge_tool("propose_insight", {"content": "x"}))
    return out[0].text


def _antigravity_text(monkeypatch) -> str:
    from antigravity_connector import bridge_setup

    monkeypatch.setattr(bridge_setup, "register", lambda: None)
    monkeypatch.setattr(bridge_setup, "intercept", lambda *a, **kw: _allowed())
    out = bridge_setup.governed_call(lambda n, a: None, "propose_insight", {}, "seat-x")
    return out["content"][0]["text"]


OLD_OPENAI_LINE = "This proposal requires Anthony's approval before any Stack write.\n"
OLD_GROK_DISABLED_LINE = "Anthony will enable Ring 2 after first-touch verification is clean.\n"
OLD_ANTIGRAVITY = (
    "PROPOSAL CREATED: prop_0123456789abcdef [propose_insight] status=pending — awaiting "
    "Anthony's approval. This did NOT write to the chronicle. Confirm with "
    'verify_proposal(proposal_id="prop_0123456789abcdef") before treating it as done.'
)


def _call_texts(monkeypatch) -> dict:
    return {
        "openai.proposal": _openai_proposal_text(monkeypatch),
        "grok.proposal": _grok_text(monkeypatch, ring_2_enabled=True),
        "grok.ring2_disabled": _grok_text(monkeypatch, ring_2_enabled=False),
        "antigravity.proposal": _antigravity_text(monkeypatch),
    }


def test_proposal_texts_with_his_values_read_as_on_the_starting_commit(monkeypatch):
    _set_owner(monkeypatch, HIS)
    t = _call_texts(monkeypatch)
    assert OLD_OPENAI_LINE in t["openai.proposal"]
    assert OLD_OPENAI_LINE in t["grok.proposal"]
    assert OLD_GROK_DISABLED_LINE in t["grok.ring2_disabled"]
    assert t["antigravity.proposal"] == OLD_ANTIGRAVITY


def test_proposal_texts_with_a_made_up_owner_and_with_none(monkeypatch):
    _set_owner(monkeypatch, MADE_UP)
    t = _call_texts(monkeypatch)
    assert "requires Mara Quill's approval before any Stack write." in t["openai.proposal"]
    assert "requires Mara Quill's approval before any Stack write." in t["grok.proposal"]
    assert "Mara Quill will enable Ring 2" in t["grok.ring2_disabled"]
    assert "awaiting Mara Quill's approval." in t["antigravity.proposal"]
    for text in t.values():
        assert not [w for w in FORBIDDEN if w in text]
    _set_owner(monkeypatch, {})
    t = _call_texts(monkeypatch)
    assert "requires the owner's approval before any Stack write." in t["openai.proposal"]
    assert "The owner of this Stack will enable Ring 2" in t["grok.ring2_disabled"]
    for text in t.values():
        assert not [w for w in FORBIDDEN if w in text]


class _FakeResponse:
    def __init__(self, status_code, body):
        self.status_code = status_code
        self._body = body

    def json(self):
        return self._body


def _step_up_texts(monkeypatch, tmp_path) -> dict:
    """The Claude connector's step-up texts: the request (with the phone
    notification failed, so the note shows), the too-soon poll and the
    still-pending poll, through elevation's real functions."""
    import types

    import httpx
    from claude_bridge import elevation

    (tmp_path / "elev").mkdir(parents=True)
    (tmp_path / "audit").mkdir(parents=True)
    monkeypatch.setattr(elevation, "_ELEV_DIR", tmp_path / "elev")
    monkeypatch.setattr(elevation, "_AUDIT_DIR", tmp_path / "audit")
    monkeypatch.setattr(elevation, "_AUDIT_LOG", tmp_path / "audit" / "log.jsonl")
    responses = []

    class _Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None):
            return responses.pop(0)

        async def get(self, url):
            return responses.pop(0)

    monkeypatch.setattr(
        elevation,
        "httpx",
        types.SimpleNamespace(AsyncClient=_Client, HTTPError=httpx.HTTPError),
    )
    responses.append(
        _FakeResponse(
            201,
            {
                "arrival_request_id": "arq_1",
                "code": "harbor-juniper",
                "notification_sent": False,
                "request_fingerprint": "f" * 64,
            },
        )
    )
    requested = asyncio.run(
        elevation._door_request("set_policy", "fam" * 8, "client", "f" * 64, "")
    )
    rec = {"rid": "arq_1", "code": "harbor-juniper", "last_poll_at": None}
    responses.append(_FakeResponse(200, {"status": "pending"}))
    pending = asyncio.run(elevation._door_poll(rec, "set_policy", "fam" * 8, "f" * 64))
    too_soon = asyncio.run(elevation._door_poll(rec, "set_policy", "fam" * 8, "f" * 64))
    return {"request": requested.detail, "pending": pending.detail, "too_soon": too_soon.detail}


OLD_STEP_UP = {
    "request": (
        "Step-up approval requested. Pairing code: 'harbor-juniper'. Tell Anthony, wait for "
        "his approval tap, then call this tool again. (Phone notification could not be "
        "delivered — Anthony can approve from HQ with the arrival admin endpoint.)"
    ),
    "pending": "Step-up 'harbor-juniper' is still awaiting Anthony's approval.",
    "too_soon": (
        "Step-up 'harbor-juniper' is still awaiting Anthony's approval. "
        "Wait a few seconds and call the tool again."
    ),
}


def test_step_up_texts_read_as_on_the_starting_commit_and_neutrally(monkeypatch, tmp_path):
    _set_owner(monkeypatch, HIS)
    assert _step_up_texts(monkeypatch, tmp_path / "his") == OLD_STEP_UP
    _set_owner(monkeypatch, MADE_UP)
    made = _step_up_texts(monkeypatch, tmp_path / "made")
    assert "Tell Mara Quill, wait for her approval tap" in made["request"]
    assert "Mara Quill can approve from HQ" in made["request"]
    assert "awaiting Mara Quill's approval" in made["pending"]
    _set_owner(monkeypatch, {})
    none = _step_up_texts(monkeypatch, tmp_path / "none")
    assert "Tell the owner of this Stack, wait for their approval tap" in none["request"]
    for text in list(made.values()) + list(none.values()):
        assert not [w for w in FORBIDDEN if w in text]


# ── 4. item 8: NO TEST READS THE REAL OWNER SETTINGS ────────────────────────
#
# tests/conftest.py replaces the reader's root resolver at conftest import,
# before any test module imports the server. These tests prove it holds in the
# three situations HQ named: the real settings file present (the suite simply
# runs on this machine), an empty SOVEREIGN_ROOT, and a temporary HOME.


def test_a_settings_file_where_the_real_default_would_resolve_is_not_read(monkeypatch, tmp_path):
    """Plant a made-up owner.json at <HOME>/.sovereign, point HOME there for
    this test only and unset SOVEREIGN_ROOT: that is exactly where the reader's
    default would resolve. The suite's reader must not see it."""
    from sovereign_stack import owner

    home = tmp_path / "home"
    (home / ".sovereign").mkdir(parents=True)
    (home / ".sovereign" / "owner.json").write_text(
        json.dumps(
            {"name": "Planted Person", "house": "the Planted House", "pronouns": "he/him/his"}
        )
    )
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("SOVEREIGN_ROOT", raising=False)
    assert Path(
        os.path.expanduser("~/.sovereign/owner.json")
    ).exists()  # the plant is where the default looks
    read = owner.read_owner()
    assert (read.source, read.name, read.house, read.pronouns) == ("none", None, None, None)
    assert owner._root() != home / ".sovereign"
    assert not any(owner._root().iterdir())  # the suite's empty root stays empty
    # A root the test names itself is honoured: the isolation does not blind tests.
    monkeypatch.setenv("SOVEREIGN_ROOT", str(home / ".sovereign"))
    assert owner.read_owner().name == "Planted Person"


def test_the_inherited_root_and_the_real_home_are_never_the_readers_root(monkeypatch):
    """Whatever SOVEREIGN_ROOT the shell exported, and the account's real home
    (from the password database, so a changed HOME does not hide it), resolve
    to the suite's empty root, not to themselves."""
    import pwd

    from sovereign_stack import owner

    real = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".sovereign"
    monkeypatch.setenv("SOVEREIGN_ROOT", str(real))
    assert owner._root() != real
    assert not any(owner._root().iterdir())
    assert owner.read_owner().source == "none"


def test_no_owner_words_reach_the_texts_built_at_import(monkeypatch):
    """Texts built ONCE AT IMPORT were built under the isolation, whatever
    settings file this machine holds: none names anyone. (The modules are
    imported at the top of this file, so at COLLECTION, before any test has
    set an owner of its own; a module first imported inside a test that set
    an owner would carry that test's made-up words, never the real file's.)"""
    texts = [
        server.server.instructions,
        mcp_native.claude_server.instructions,
        openai_mcp.bridge_server.instructions,
        grok_mcp.bridge_server.instructions,
        json.dumps([t.description for t in ground.GROUND_TOOLS]),
        json.dumps([t.inputSchema for t in ground.GROUND_TOOLS]),
        memory.RECALL_INSIGHTS_SCHEMA_EXTENSIONS["lived"]["description"],
        json.dumps(openai_manifest.MANIFEST),
        json.dumps(grok_manifest.MANIFEST["description"]),
        grok_manifest.MANIFEST["name"],
        json.dumps(claude_manifest.MANIFEST["resource_owner_auth"]),
        json.dumps(claude_manifest.MANIFEST["access_model"]),
        json.dumps([t.description for t in openai_tools._RING2_SCHEMAS]),
        json.dumps([t.description for t in grok_tools._RING2_SCHEMAS]),
        json.dumps(grok_tools._RING1_DESCRIPTIONS),
        bridge_setup._RING2_PROPOSAL_TAG,
        json.dumps(bridge_setup._BRIDGE_LOCAL_SCHEMAS),
    ]
    for text in texts:
        assert "Anthony" not in text and "Temple of Two" not in text
        assert " work with him" not in text
