"""Fixes to the Gemini door after round 1 of the independent review (2026-12-07).

F1  the last look at the text that is about to leave (hold mode only);
F2  the name a caller may keep;
F3  no raw exception text to the caller, and an audit row for every call;
F4  list_bridge_proposals accepts only the queue's own status values;
F5  original_timestamp and _bridge_* keys refused by name;
F7  the MCP body cap's 413 says the size that reached it;
F10 the audit row holds no caller text.

In process, on a temporary root. Dummy records only: the designated bodies
below are made up here and planted with the Stack's own writers. The bridge
dispatch is replaced by a stub that returns a chosen payload and counts calls;
every HTTP fetch of schemas is made to fail, so the published list comes from
the in-process registry.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

import pytest

# Made-up bodies. The second has an accented character every few letters, so
# that ASCII escaping leaves no raw 40-character window of it (reader A, item 40).
BODY_ASCII = (
    "Gmtest canary zq-body: the river kept its own counsel all night long, and nobody asked it why."
)
BODY_ACCENTED = (
    "Gmtest canario zq: el río guardó su consejo, años después, la niña cantó; "
    "nadie preguntó por qué, ¿verdad?"
)
NOTE_ASCII = "gmtest note zq that is long enough to be searched for sure"
STAKES_TEXT = "Gmtest stakes prose zq: what this dummy record cost the dummy owner, told plainly."
ORDINARY = {
    "content": "ordinary gmtest text with accents: café, niño, über, señor; it comes back whole",
    "domain": "gmtest",
}


class _Unreachable:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *e):
        return False

    async def get(self, *a, **k):
        raise OSError("no network in the Gemini door tests")

    async def post(self, *a, **k):
        raise OSError("no network in the Gemini door tests")


def _context(root: Path, monkeypatch):
    import gemini_bridge
    from bridge_core import context as bc_context
    from bridge_core.context import BridgeContext, register_context

    q = root / "gemini_bridge"
    ctx = BridgeContext(
        substrate="gemini-google",
        pending_writes_dir=q / "pending_writes",
        audit_dir=q / "audit",
        sessions_dir=q / "sessions",
        ring_1_tools=gemini_bridge.RING_1_TOOLS,
        ring_2_tools=gemini_bridge.RING_2_TOOLS,
        commit_targets=gemini_bridge.COMMIT_TARGETS,
    )
    monkeypatch.setitem(bc_context._CONTEXTS, "gemini-google", ctx)
    register_context(ctx)
    return ctx


@pytest.fixture
def door(tmp_path, monkeypatch):
    """A door on a temporary root with nothing designated."""
    root = tmp_path / "root"
    (root / "chronicle").mkdir(parents=True)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    monkeypatch.delenv("SOVEREIGN_CHRONICLE", raising=False)
    monkeypatch.delenv("GEMINI_DOOR_PROTECTED_RECORDS", raising=False)

    from gemini_bridge import mcp_http
    from openai_bridge import tool_adapter as ota

    ctx = _context(root, monkeypatch)
    monkeypatch.setattr(ota.httpx, "AsyncClient", _Unreachable)
    ota.reset_ring1_cache()

    state = {"payload": {"ok": True, "result": {"stub": True}}, "calls": []}

    async def stub_bridge(name, arguments):
        state["calls"].append((name, dict(arguments)))
        return state["payload"]

    monkeypatch.setattr(mcp_http, "_bridge_call_tool", stub_bridge)
    yield {"root": root, "ctx": ctx, "state": state, "mcp_http": mcp_http}
    ota.reset_ring1_cache()


@pytest.fixture
def designated(door):
    """Two made-up records designated protected, with stakes archives, planted
    with the Stack's own writers on the temporary root."""
    from sovereign_stack import protected
    from sovereign_stack.memory import ExperientialMemory

    chron = door["root"] / "chronicle"
    mem = ExperientialMemory(root=str(chron))
    mem.record_insight(
        domain="gmtest,protectedcase",
        layer="ground_truth",
        intensity=0.9,
        emotion_note=NOTE_ASCII,
        content=BODY_ASCII,
    )
    mem.record_insight(
        domain="gmtest,protectedcase,two",
        layer="ground_truth",
        intensity=0.9,
        content=BODY_ACCENTED,
    )
    arch = mem.archive_exchange(
        content=STAKES_TEXT, source="gm-round1-fixture", descriptor="dummy stakes"
    )
    from sovereign_stack import provenance

    for body in (BODY_ASCII, BODY_ACCENTED):
        cid = next(
            provenance.derive_claim_id(e)
            for e, _f, _l in provenance.iter_chronicle_entries(chron)
            if e.get("content") == body
        )
        protected.designate_protected(
            claim_ref=cid,
            stakes_archive_id=arch["archive_id"],
            designated_by="gm-round1-tests",
            chronicle_root=chron,
            subject="gmsubject",
            emotion="gmemotion",
            reason="dummy-data door test",
            by="gemini-door-tests",
        )
    from sovereign_stack import protected_guard as guard

    index = guard.load_protected_index()
    assert len(index.claim_ids) == 2, "both dummies must be designated"
    searched = guard.load_protected_bodies(index) + guard.load_protected_stakes(index)
    assert BODY_ASCII in searched and BODY_ACCENTED in searched and STAKES_TEXT in searched
    return door


def _call(mcp_http, name, args, family="fam-r1"):
    async def run():
        tok = mcp_http._current_grant.set({"family_id": family, "client_id": "c"})
        try:
            res = await mcp_http.gemini_call_tool(name, dict(args))
            return False, "\n".join(c.text for c in res)
        except mcp_http.DoorRefusal as exc:
            return True, str(exc)
        finally:
            mcp_http._current_grant.reset(tok)

    return asyncio.run(run())


def _audit_rows(root: Path) -> list[dict]:
    path = root / "gemini_bridge" / "audit" / "door_calls.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _no_trace_of(text: str, *bodies: str) -> None:
    folded = text.casefold()
    for body in bodies:
        for form in (body, json.dumps(body)[1:-1], json.dumps(json.dumps(body)[1:-1])[1:-1]):
            for i in range(0, max(1, len(form) - 24), 8):
                assert form[i : i + 24].casefold() not in folded, (form[i : i + 24], text[:300])


HELD_LINE_PREFIX = "held back at this door: "


# ── F1: the last look ───────────────────────────────────────────────────────


def test_f1_control_a_raw_copy_is_redacted_by_the_guard_and_counted(designated):
    """Positive control: the designation resolves, and the guard's own text
    pass sees an ordinary raw copy (so a green F1 below is not a dead fixture)."""
    m, st = designated["mcp_http"], designated["state"]
    st["payload"] = {"ok": True, "result": {"text": f"copy: {BODY_ASCII}", "o": ORDINARY}}
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert not refused, text
    assert BODY_ASCII not in text and "[withheld: protected]" in text
    assert ORDINARY["content"] in text
    last = text.rsplit("\n", 1)[-1]
    assert last.startswith(HELD_LINE_PREFIX) and not last.startswith(HELD_LINE_PREFIX + "0 ")


def test_f1_a_body_used_as_a_dictionary_key_is_withheld_whole(designated):
    m, st = designated["mcp_http"], designated["state"]
    st["payload"] = {"ok": True, "result": {BODY_ASCII: 1, "o": ORDINARY}}
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused, text
    assert text.startswith(m.DOOR_FIXED_REFUSAL)
    assert ORDINARY["content"] not in text  # the WHOLE response is withheld
    _no_trace_of(text, BODY_ASCII)
    assert text.rsplit("\n", 1)[-1].startswith(HELD_LINE_PREFIX + "1 ")
    rows = _audit_rows(designated["root"])
    assert [r["outcome"] for r in rows] == ["withheld_last_look"]
    assert rows[0]["held"] == 1 and rows[0]["tool"] == "recall_insights"
    assert len(st["calls"]) == 1  # the read was dispatched; only its answer was withheld


def test_f1_a_sixty_character_slice_used_as_a_key_is_withheld_whole(designated):
    m, st = designated["mcp_http"], designated["state"]
    st["payload"] = {"ok": True, "result": {"groups": {BODY_ASCII[:60]: ["x"]}}}
    refused, text = _call(m, "get_open_threads", {})
    assert refused, text
    _no_trace_of(text, BODY_ASCII[:60])


def test_f1_a_record_inside_an_ascii_escaped_json_string_is_withheld_whole(designated):
    """Reader A's second shape: json.dumps (ASCII escaping) of a record whose body
    has an accent every few letters, carried inside a string. The door's own
    serialization escapes it once more."""
    m, st = designated["mcp_http"], designated["state"]
    inner = json.dumps({"timestamp": "t", "domain": "gmtest", "content": BODY_ACCENTED})
    assert "\\u00ed" in inner
    st["payload"] = {"ok": True, "result": {"text": inner, "o": ORDINARY}}
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused, text
    assert "u00ed" not in text and "río" not in text
    assert ORDINARY["content"] not in text


def test_f1_a_record_inside_an_unescaped_json_string_is_withheld_or_redacted(designated):
    m, st = designated["mcp_http"], designated["state"]
    inner = json.dumps({"content": BODY_ACCENTED}, ensure_ascii=False)
    st["payload"] = {"ok": True, "result": {"text": inner}}
    _refused, text = _call(m, "recall_insights", {"query": "x"})
    _no_trace_of(text, BODY_ACCENTED)


def test_f1_a_copy_with_its_case_changed_is_withheld_whole(designated):
    m, st = designated["mcp_http"], designated["state"]
    for changed in (BODY_ASCII.upper(), BODY_ACCENTED.upper(), STAKES_TEXT.swapcase()):
        st["payload"] = {"ok": True, "result": {"t": changed, "o": ORDINARY}}
        refused, text = _call(m, "recall_insights", {"query": "x"})
        assert refused, (changed[:30], text[:200])
        assert ORDINARY["content"] not in text


def test_f1_an_upper_cased_escaped_copy_is_withheld_whole(designated):
    m, st = designated["mcp_http"], designated["state"]
    inner = json.dumps({"content": BODY_ACCENTED.upper()})
    st["payload"] = {"ok": True, "result": {"text": inner}}
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused, text[:300]


def test_f1_the_error_path_gets_the_last_look_too(designated):
    m, st = designated["mcp_http"], designated["state"]
    st["payload"] = {"ok": False, "error": {"detail": BODY_ASCII.upper()}}
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused, text
    assert BODY_ASCII.upper() not in text
    assert _audit_rows(designated["root"])[-1]["outcome"] == "withheld_last_look"


def test_f1_control_an_ordinary_response_with_accents_passes_untouched(designated):
    """Control (green before and after): nothing protected in it, so the last
    look lets it go byte for byte as the door serialized it."""
    m, st = designated["mcp_http"], designated["state"]
    result = {"note": "café ordinary, niño über señor", "o": ORDINARY, "n": [1, None, True]}
    st["payload"] = {"ok": True, "result": result}
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert not refused, text
    expected = json.dumps(result, ensure_ascii=False)
    assert text == f"{expected}\n\nheld back at this door: 0 protected item(s); protected: held"


def test_f1_control_the_open_switch_skips_the_last_look(designated, monkeypatch):
    """Control (green before and after): with the switch at the open value the
    door holds nothing back, so the key comes through as it does at ChatGPT's door."""
    m, st = designated["mcp_http"], designated["state"]
    monkeypatch.setenv("GEMINI_DOOR_PROTECTED_RECORDS", "as-chatgpt-door")
    st["payload"] = {"ok": True, "result": {BODY_ASCII: 1}}
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert not refused, text
    assert BODY_ASCII in text
    assert text.endswith("protected: as ChatGPT's door")


def test_f1_the_limits_of_the_last_look_are_written_beside_it():
    import inspect

    from gemini_bridge import mcp_http

    src = inspect.getsource(mcp_http)
    i = src.index("def _last_look_finds_protected")
    beside = src[max(0, i - 2500) : i + 2500]
    assert "DOES NOT CATCH" in beside
    assert "shorter than" in beside and "entity" in beside


# ── F2: the name a caller may keep ──────────────────────────────────────────


@pytest.mark.parametrize(
    "value",
    [
        "gemini\n",
        "gemini-claude-opus-5-5",
        "gemini-hq",
        "gemini-claude4",
        "gemini-gpt4o",
        "gemini-openai",
        "gemini-chatgpt",
        "gemini-grok",
        "gemini-xai",
        "gemini-house",
        "gemini-codex",
        "gemini-anthropic",
        "gemini-3-pro\n",
    ],
)
def test_f2_a_name_carrying_another_lines_word_becomes_the_doors_own(value):
    from gemini_bridge import SUBSTRATE, mcp_http

    assert mcp_http.pin_identity(value) == SUBSTRATE


@pytest.mark.parametrize(
    "value", ["gemini-3-pro", "gemini-2.5-flash", "gemini-exp-1206", "gemini", "gemini-google"]
)
def test_f2_a_gemini_name_is_kept(value):
    from gemini_bridge import mcp_http

    assert mcp_http.pin_identity(value) == value


def test_f2_the_pin_reaches_the_proposal_queue(door):
    m = door["mcp_http"]
    refused, text = _call(
        m, "handoff", {"note": "a dummy handoff note", "source_instance": "gemini-claude-opus-5-5"}
    )
    assert not refused, text
    assert "source_instance: gemini-google" in text
    [f] = list((door["root"] / "gemini_bridge" / "pending_writes").glob("*.json"))
    assert "claude" not in json.loads(f.read_text())["source_instance"]


# ── F3: no raw exception text, and an audit row for every call ──────────────


def test_f3_an_unexpected_exception_before_dispatch_gives_the_fixed_refusal(
    designated, monkeypatch
):
    m, st = designated["mcp_http"], designated["state"]
    secret_path = "/Users/someone/.sovereign/chronicle/insights/private-shard.jsonl"

    def boom(index):
        raise PermissionError(f"[Errno 13] Permission denied: '{secret_path}'")

    monkeypatch.setattr(m.guard, "load_protected_bodies", boom)
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused
    assert text == m.DOOR_FIXED_REFUSAL
    assert "Users" not in text and "Permission" not in text and "Errno" not in text
    assert st["calls"] == []  # nothing served
    rows = _audit_rows(designated["root"])
    assert len(rows) == 1
    assert rows[0]["outcome"] == "failed" and rows[0]["tool"] == "recall_insights"


def test_f3_an_unexpected_exception_in_a_proposal_gives_the_fixed_refusal(door, monkeypatch):
    m = door["mcp_http"]

    def boom(*a, **k):
        raise RuntimeError("internal detail /private/var/thing")

    monkeypatch.setattr(m, "intercept", boom)
    refused, text = _call(m, "propose_insight", {"domain": "gmtest", "content": "a dummy"})
    assert refused and text == m.DOOR_FIXED_REFUSAL
    rows = [r for r in _audit_rows(door["root"]) if r["event"] == "call"]
    assert [r["outcome"] for r in rows] == ["failed"]


def test_f3_a_failure_while_filtering_names_no_exception_type(designated, monkeypatch):
    m = designated["mcp_http"]

    def boom(payload, index):
        raise KeyError("some/internal/key")

    monkeypatch.setattr(m.guard, "filter_protected", boom)
    refused, text = _call(m, "recall_insights", {"query": "x"})
    assert refused and text == m.DOOR_FIXED_REFUSAL
    assert "KeyError" not in text and "internal" not in text
    assert len(_audit_rows(designated["root"])) == 1


# ── F4: list_bridge_proposals status ────────────────────────────────────────


@pytest.mark.parametrize(
    "status",
    ["pending", "approved", "committed", "commit_failed", "rejected", "needs_revision"],
)
def test_f4_the_queues_own_status_values_are_accepted(door, status):
    refused, text = _call(door["mcp_http"], "list_bridge_proposals", {"status": status})
    assert not refused, text
    assert json.loads(text)["status"] == status


@pytest.mark.parametrize("status", ["PENDING", "pending ", "../x", "anything", "pending\n", "*"])
def test_f4_any_other_status_is_refused_before_the_queue_is_read(door, monkeypatch, status):
    m = door["mcp_http"]
    seen = []
    monkeypatch.setattr(m, "list_pending_writes", lambda *a, **k: seen.append(1) or [])
    refused, text = _call(m, "list_bridge_proposals", {"status": status})
    assert refused, text
    assert seen == []
    assert text == m.LIST_STATUS_REFUSAL  # fixed text: the caller's value is not echoed
    assert not (door["root"] / "gemini_bridge" / "pending_writes").exists()
    assert _audit_rows(door["root"])[-1]["outcome"] == "refused_status"


def test_f4_no_status_still_means_pending(door):
    refused, text = _call(door["mcp_http"], "list_bridge_proposals", {})
    assert not refused and json.loads(text)["status"] == "pending"


# ── F5: reserved keys refused by name ───────────────────────────────────────


@pytest.mark.parametrize(
    "key", ["original_timestamp", "_bridge_source_instance", "_bridge_anything"]
)
def test_f5_reserved_keys_are_refused_even_when_a_schema_declares_them(door, monkeypatch, key):
    m = door["mcp_http"]
    real = m._published_schemas

    async def declaring():
        schemas = await real()
        out = dict(schemas)
        for name in ("propose_insight", "recall_insights"):
            s = json.loads(json.dumps(out[name]))
            s.setdefault("properties", {})[key] = {"type": "string"}
            out[name] = s
        return out

    monkeypatch.setattr(m, "_published_schemas", declaring)
    for name, args in (
        ("propose_insight", {"domain": "gmtest", "content": "a dummy"}),
        ("recall_insights", {"query": "x"}),
    ):
        refused, text = _call(m, name, {**args, key: "2020-01-01T00:00:00Z"})
        assert refused, (name, text)
        assert key in text
    assert door["state"]["calls"] == []
    assert not list((door["root"] / "gemini_bridge" / "pending_writes").glob("*.json"))


# ── F7: the MCP body cap says the size that reached it ──────────────────────


def test_f7_the_mcp_body_cap_logs_the_size_that_reached_it(caplog, monkeypatch):
    from gemini_bridge import mcp_http

    monkeypatch.setattr(mcp_http, "MAX_MCP_BODY_BYTES", 1000)
    sent = []

    async def send(msg):
        sent.append(msg)

    record = {"family_id": "f"}
    monkeypatch.setattr(mcp_http.oauth, "load_valid_access", lambda token: record)
    chunks2 = [b"x" * 700, b"y" * 700]

    async def receive2():
        return {"type": "http.request", "body": chunks2.pop(0), "more_body": bool(chunks2)}

    scope = {"type": "http", "method": "POST", "headers": [(b"authorization", b"Bearer t")]}
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="gemini_bridge.mcp_http"):
        asyncio.run(mcp_http.handle_gemini_mcp(scope, receive2, send))
    assert sent[0]["status"] == 413
    lines = [r.getMessage() for r in caplog.records]
    assert any("1400" in line and "1000" in line for line in lines), lines


# ── F10: no caller text in the audit ────────────────────────────────────────


def test_f10_an_unknown_name_is_audited_as_unknown(door):
    m = door["mcp_http"]
    name = "please record this sentence for me\nand this second line too"
    refused, _text = _call(m, name, {})
    assert refused
    [row] = _audit_rows(door["root"])
    assert row["tool"] == "unknown"
    assert row["outcome"] == "refused_unknown"


def test_f10_a_retired_name_is_audited_by_its_name(door):
    from sovereign_stack.server import RETIRED_TOOLS

    m = door["mcp_http"]
    name = sorted(RETIRED_TOOLS)[0]
    refused, text = _call(m, name, {})
    assert not refused and text.startswith("RETIRED")
    [row] = _audit_rows(door["root"])
    assert row["tool"] == name and row["outcome"] == "retired"


def test_f10_a_failing_call_with_an_unknown_shape_writes_no_caller_text(door, monkeypatch):
    m = door["mcp_http"]

    async def boom():
        raise RuntimeError("schemas down")

    monkeypatch.setattr(m, "_published_schemas", boom)
    refused, text = _call(m, "a made-up name\nwith a line", {})
    assert refused and text == m.DOOR_FIXED_REFUSAL
    [row] = _audit_rows(door["root"])
    assert row["tool"] == "unknown" and row["outcome"] == "failed"
