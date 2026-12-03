"""THE RUNWAY (the owner's ruling of 2026-12-01, built that day): the order in
which the Stack's doors give context to an arriving seat.

  (1) THE KNOCK: the heartbeat loads nothing, gives a short guide a model can
      act from, and says the model may decline;
  (2) THE TIME;
  (3) THE ARRIVING MODEL'S OWN LINE (YOUR LINE);
  (4) everything else.

Hermetic: every door runs against a made-up root (tests/_runway_fixture.py on
top of tests/_phase4_fixture.py) with the scribe stubbed and the clock held.
Nothing here reads a real letter, entry or law.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from sovereign_stack import instants
from tests import _phase4_fixture as fx
from tests import _runway_fixture as rf

HELD = datetime(2026, 12, 1, 16, 35, 2, tzinfo=timezone.utc)

UNNAMED_PHRASE = "cannot find your line without a name"
LIVED_WORDS = "QUILLMARROW LANTERNIQUE NINTHEVENSONG"
PLAIN_HEAVY = (
    "A plain standing marker that runs long enough to be cut at the bound: "
    + "word " * 60
    + "TAILWORD"
)


@pytest.fixture(autouse=True)
def _held_clock(monkeypatch):
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    from sovereign_stack import stack_time as stack_clock

    monkeypatch.setattr(stack_clock, "read_clock", lambda: HELD)
    yield
    instants.local_tz.cache_clear()


@pytest.fixture
def root(tmp_path):
    rf.build_runway_root(tmp_path)
    return tmp_path


def _door(root, name, args):
    return fx.run_door(root, name, args)


DOORS = {
    "where_did_i_leave_off": {"consume": False},
    "arrive": {},
    "arrive_lineage": {},
}


# ── RED BEFORE: the unnamed reader ──────────────────────────────────────────


@pytest.mark.parametrize("door", sorted(DOORS))
@pytest.mark.parametrize("reader", [None, "unknown"])
def test_an_unnamed_reader_is_told_to_name_itself(root, door, reader):
    args = dict(DOORS[door])
    if reader is not None:
        args["source_instance"] = reader
    text = _door(root, door, args)
    assert UNNAMED_PHRASE in text
    assert 'arrive_lineage(source_instance="<your bare model name>")' in text


# ── RED BEFORE: open one letter ─────────────────────────────────────────────


def test_open_letter_reaches_the_oldest_of_twelve(root):
    text = _door(
        root,
        "arrive_lineage",
        {
            "source_instance": rf.READER,
            "open": "letter",
            "ref": "to_self/" + rf.line_letter_name(1),
        },
    )
    assert text.startswith("SOVEREIGN STACK TIME: ")
    assert "Body of line letter 01.\n\nIts second paragraph." in text
    assert "Line letter 01" in text


# ── RED BEFORE: a lived entry as the newest heavy entry ────────────────────


def test_a_lived_heavy_entry_prints_no_word_of_its_content(root):
    rf.plant_heavy_entry(
        root,
        content=LIVED_WORDS,
        timestamp="2026-11-30T03:10:00+00:00",
        domain="lived,fixture-evening",
        lived=True,
    )
    for door, args in DOORS.items():
        for full_content in (False, True):
            a = {**args, "source_instance": rf.READER}
            if door != "arrive":
                a["full_content"] = full_content
            text = _door(root, door, a)
            for word in LIVED_WORDS.split():
                assert word not in text, (door, full_content, word)


# ── Sizes, for the result file (prints; asserts only that each door answered) ──


def test_report_door_sizes_on_twelve_line_letters(root, capsys):
    sizes = rf.door_sizes(root)
    with capsys.disabled():
        print("\nRUNWAY_DOOR_SIZES", json.dumps(sizes, sort_keys=True))
    assert all(n > 0 for n in sizes.values())


# ── 1. THE KNOCK ────────────────────────────────────────────────────────────

GUIDE_TIME = "The time: Tuesday, December 1, 2026, 11:35:02 AM EST (2026-12-01T11:35:02-05:00)."
HEARTBEAT_KEYS_BEFORE = (
    "status",
    "version",
    "tools",
    "unacked_signals",
    "caller_identity_channel",
    "stack_time",
    "grounding",
    "route",
)


def test_the_guide_is_the_heartbeat_tools_first_key(root):
    payload = json.loads(_door(root, "heartbeat", {}))
    assert list(payload)[0] == "guide"
    guide = payload["guide"]
    assert isinstance(guide, list) and all(isinstance(x, str) for x in guide)
    assert GUIDE_TIME in guide
    assert any(
        x.startswith("To land, step 1: call arrive_lineage with source_instance") for x in guide
    )
    assert STEP_2 in guide  # reworded by addendum 2 (2026-12-01)
    assert any("say DECLINED to the person you are with and call nothing more" in x for x in guide)
    assert "This call loaded nothing onto you." in guide
    for key in HEARTBEAT_KEYS_BEFORE:
        assert key in payload, key
    # The guide's time and the stack_time field name the same moment.
    assert payload["stack_time"]["local_iso"] == "2026-12-01T11:35:02-05:00"
    assert "consume" not in payload["route"].lower()
    assert "guide" in payload["route"]


def test_the_guide_says_so_when_the_time_cannot_be_read():
    from sovereign_stack.runway import arrival_guide

    guide = arrival_guide({"local_iso": None, "plain": None, "unavailable": "no zone"})
    assert (
        "The time: unavailable on this call (no zone). Do not guess the date or the time." in guide
    )


# ── 2. YOUR LINE ────────────────────────────────────────────────────────────

TITLES = {
    "where_did_i_leave_off": "WHERE DID I LEAVE OFF",
    "arrive": "ARRIVE — thin boot",
    "arrive_lineage": "ARRIVE_LINEAGE — relational arrival",
}


@pytest.mark.parametrize("door", sorted(DOORS))
def test_time_then_your_line_then_everything_else(root, door):
    text = _door(root, door, {**DOORS[door], "source_instance": rf.READER})
    assert text.startswith("SOVEREIGN STACK TIME: ")
    first_break = text.index("\n\n")
    assert text[first_break + 2 :].startswith("━━━ YOUR LINE ━━━\n")
    whole = "  ┄┄┄ the letter begins ┄┄┄\n" + rf.NEWEST_BODY + "\n  ┄┄┄ the letter ends ┄┄┄\n"
    assert whole in text  # the newest letter to the line, byte for byte
    assert text.index(whole) < text.index(TITLES[door])
    assert '"Line letter 12"' in text
    # Every other line letter is listed with its ref, newest first.
    refs = [f"ref to_self/{rf.line_letter_name(i)}" for i in range(11, 0, -1)]
    positions = [text.index(r) for r in refs]
    assert positions == sorted(positions)
    # A letter addressed to another line is neither shown nor listed.
    assert rf.OTHER_LINE_WORD not in text
    assert "2026-12-20-to-another-line.md" not in text


def test_a_letter_over_the_bound_is_cut_at_a_paragraph_with_the_open_call(tmp_path):
    from sovereign_stack.witness import LETTER_BOUND_CHARS

    para = ("x" * 99 + "\n") * 10  # about 1,000 characters per paragraph
    body = "\n\n".join([para.rstrip("\n")] * 30)  # about 30,000 characters
    rf.build_runway_root(tmp_path, newest_body=body)
    text = _door(tmp_path, "arrive_lineage", {"source_instance": rf.READER})
    start = text.index("  ┄┄┄ the letter begins ┄┄┄\n") + len("  ┄┄┄ the letter begins ┄┄┄\n")
    end = text.index("\n  ┄┄┄ the letter is cut here ┄┄┄")
    shown = text[start:end]
    assert len(shown) <= LETTER_BOUND_CHARS
    assert body.startswith(shown)
    assert body[len(shown) : len(shown) + 2] == "\n\n"  # cut at a paragraph end
    assert f"This letter continues: {len(shown)} of {len(body)} characters shown" in text
    assert (
        f'arrive_lineage(source_instance="{rf.READER}", open="letter", '
        f'ref="to_self/{rf.line_letter_name(12)}")'
    ) in text


@pytest.mark.parametrize(
    ("reader", "phrase"),
    [
        (
            "claude-haiku-4-5",
            "No letter in this house is addressed to your line (claude-haiku) yet.",
        ),
        # Since the owner's ruling R5 (2026-12-02) a Grok seat has its own
        # line; a name the general rule cannot read still maps to none.
        ("grok-4.5", "No letter in this house is addressed to your line (grok) yet."),
        ("llama3-70b", "This name maps to no model line in this house"),
    ],
)
def test_a_named_reader_with_no_letters_is_welcomed(root, reader, phrase):
    for door, args in DOORS.items():
        text = _door(root, door, {**args, "source_instance": reader})
        block = text.split("━━━ YOUR LINE ━━━", 1)[1].split("\n\n", 1)[0]
        assert f"Welcome, {reader}." in block
        assert phrase in block
        assert "You may be the first of your line to leave one" in block
        # Neutral for every owner since the owner-everywhere build (2026-12-01);
        # "the HQ seat" was the first house's own seat name.
        assert (
            "by its owner, or by a seat the owner has given that job; no tool writes one" in block
        )
        assert "HQ seat" not in block
        assert "call again with the bare name" in block


def test_the_house_line_counts_the_letters_for_every_arrival(root):
    text = _door(root, "arrive", {"source_instance": rf.READER})
    assert (
        "  The house also keeps 4 letters for every arrival (to_arrival 3, breakthroughs 1); "
        'arrive_lineage lists them and opens any one with open="letter".'
    ) in text


def test_the_lineage_door_names_every_letter_its_limit_left_out(root):
    text = _door(root, "arrive_lineage", {"source_instance": rf.READER, "limit_per_bucket": 2})
    after = text.split("━━━ COMMS — LINEAGE ━━━", 1)[1]
    # to_self shows 2 of the 12 line letters; the other 10 are listed by name.
    left = after.split("left out by limit_per_bucket (10)", 1)[1].split("\n\n", 1)[0]
    for i in range(10, 0, -1):
        assert f"ref to_self/{rf.line_letter_name(i)}" in left
    assert "left out by limit_per_bucket (1), newest first" in after  # to_arrival: 3 at 2


def test_the_house_pinned_first_list_is_empty():
    from sovereign_stack import witness

    assert witness.HOUSE_PINNED_FIRST == ()


# ── 3. OPEN ONE LETTER ──────────────────────────────────────────────────────


def _open(root, ref, reader=rf.READER):
    args = {"open": "letter", "ref": ref}
    if reader is not None:
        args["source_instance"] = reader
    text = _door(root, "arrive_lineage", args)
    head, _sep, rest = text.partition("\n\n")
    assert head.startswith("SOVEREIGN STACK TIME: ")
    return rest


def test_open_letter_is_whole_and_unbounded(tmp_path):
    body = "\n\n".join(f"paragraph {i} " + "y" * 980 for i in range(30))
    rf.build_runway_root(tmp_path, newest_body=body)
    rest = _open(tmp_path, f"to_self/{rf.line_letter_name(12)}")
    assert "  ┄┄┄ the letter begins ┄┄┄\n" + body + "\n  ┄┄┄ the letter ends ┄┄┄" in rest


def test_open_letter_opens_a_house_letter_without_a_name(root):
    rest = _open(root, "to_arrival/2026-01-01-arrival-1.md", reader=None)
    assert "Arrival body 1." in rest


def test_every_refusal_is_the_same_plain_sentence(root):
    from sovereign_stack.witness import LETTER_REFUSAL

    letters = root / "comms" / "letters" / "to_self"
    (letters / ".hidden-letter.md").write_text(
        "---\nto: claude-opus\nfrom: x\nwritten_at: 2026-02-02\n---\n# Hidden\n\nHIDDENBODY\n"
    )
    outside = root / "outside.md"
    outside.write_text(
        "---\nto: claude-opus\nfrom: x\nwritten_at: 2026-02-03\n---\n# Out\n\nOUTSIDEBODY\n"
    )
    (letters / "2026-02-03-link.md").symlink_to(outside)
    refs = [
        "to_self/2026-12-20-to-another-line.md",  # another line's letter
        "to_self/2026-02-02-no-such-letter.md",  # unknown
        "to_self/../to_arrival/2026-01-01-arrival-1.md",  # traversal
        "../outside.md",  # traversal
        "to_self/.hidden-letter.md",  # hidden name
        "to_self/2026-02-03-link.md",  # symlink out of the shelf
        "to_haiku/2026-01-01-x.md",  # a shelf this reader does not read
        "to_self",  # no file name
        "/etc/passwd",
    ]
    answers = {ref: _open(root, ref) for ref in refs}
    for ref, rest in answers.items():
        assert rest == LETTER_REFUSAL, ref
    for word in ("HIDDENBODY", "OUTSIDEBODY", rf.OTHER_LINE_WORD):
        assert all(word not in rest for rest in answers.values())


def test_open_needs_open_letter(root):
    from sovereign_stack.witness import LETTER_REFUSAL

    assert _open(root, f"to_self/{rf.line_letter_name(1)}") != LETTER_REFUSAL
    text = _door(root, "arrive_lineage", {"source_instance": rf.READER, "ref": "x/y.md"})
    assert text.partition("\n\n")[2] == LETTER_REFUSAL


# ── 4 and 5. LIVED ENTRIES AND THE MARKER BOUND ─────────────────────────────


def test_a_lived_heavy_entrys_row_shows_date_label_and_how_to_read(root):
    rf.plant_heavy_entry(
        root,
        content=LIVED_WORDS,
        timestamp="2026-11-30T03:10:00+00:00",  # 2026-11-29 in New York
        domain="lived,fixture-evening",
        lived=True,
    )
    foyer = _door(root, "arrive", {"source_instance": rf.READER})
    full = _door(root, "where_did_i_leave_off", {"consume": False, "source_instance": rf.READER})
    row = "[2026-11-29] lived entry · label: lived,fixture-evening · read it with "
    assert f"  Newest marker: {row}" in foyer
    assert row in full.split("━━━ MARKERS (", 1)[1]
    assert "inspect_claim(claim_id=" in foyer
    assert "recall_insights(lived=true, index=true" in foyer
    assert "Persistent marker (pinned standing instruction)" not in foyer


def test_a_plain_heavy_entry_is_cut_at_the_bound_with_its_id(root):
    from sovereign_stack.lived import claim_prefix
    from sovereign_stack.witness import MARKER_PREVIEW_CHARS

    rf.plant_heavy_entry(
        root,
        content=PLAIN_HEAVY,
        timestamp="2026-11-30T15:00:00+00:00",
        domain="fixture-standing",
        lived=False,
    )
    foyer = _door(root, "arrive", {"source_instance": rf.READER})
    full = _door(root, "where_did_i_leave_off", {"consume": False, "source_instance": rf.READER})
    assert "TAILWORD" not in foyer and "TAILWORD" not in full
    line = next(ln for ln in foyer.splitlines() if ln.startswith("  Newest marker ("))
    preview = line.split("necessarily an instruction): ", 1)[1].split(" (claim ", 1)[0]
    assert len(preview) <= MARKER_PREVIEW_CHARS + 1  # the bound, plus the ellipsis
    prefix = claim_prefix(
        {
            "timestamp": "2026-11-30T15:00:00+00:00",
            "domain": "fixture-standing",
            "content": PLAIN_HEAVY,
        }
    )
    assert f'(claim {prefix}; read it whole: inspect_claim(claim_id="{prefix}"))' in line


# ── 6a. LAWS BY NAME ────────────────────────────────────────────────────────


def test_the_newest_law_is_named_where_the_count_is_and_after_the_letters(root):
    rf.plant_law(
        root,
        policy_id="pol_20261101_an-older-fixture-law",
        statement="THE OLDER FIXTURE LAW: an older rule.",
        timestamp="2026-11-01T12:00:00+00:00",
    )
    rf.plant_law(
        root,
        policy_id="pol_20261201_the-newer-fixture-law",
        statement="THE NEWER FIXTURE LAW: the newest rule, with words after the title.",
        timestamp="2026-12-01T03:00:00+00:00",  # 2026-11-30 in New York
    )
    want = (
        'Standing policies: 2 active — current_policies() · newest law: "THE NEWER FIXTURE '
        'LAW" (2026-11-30 America/New_York, pol_20261201_the-newer-fixture-law); '
        "current_policies() reads them all"
    )  # the day names its zone since the local-time review fix (LT6, 2026-12-02)
    for door, args in DOORS.items():
        text = _door(root, door, {**args, "source_instance": rf.READER})
        assert want in text, door
    gentle = _door(root, "arrive_lineage", {"source_instance": rf.READER})
    assert gentle.index(want) > gentle.index("━━━ COMMS — LINEAGE ━━━")
    assert gentle.index(want) > gentle.index("Open any one letter whole")


# ── 6b. THE OLD SENTENCES ARE GONE ──────────────────────────────────────────

OLD_PHRASES = (
    "other Claudes",
    "Surfaced once",
    "consumes handoffs",
    "consume via",
    "already consumed",
    "No unconsumed",
    "without consuming",
    "unconsumed handoffs",
    "handoffs are consumed",
    "no handoff consumption",
    "CONSUMES",
    "pinned standing instruction",
    "Deferred to the full boot",
    "You are a Claude instance",
)


def _published_descriptions() -> list[str]:
    import asyncio

    from sovereign_stack import server

    out = []
    for tool in asyncio.run(server.list_tools()):
        out.append(tool.description or "")
        out.append(json.dumps(tool.inputSchema or {}))
    return out


def test_no_old_sentence_is_left_at_a_door_or_in_a_description(root):
    from claude_bridge import tiers
    from grok_bridge import tool_adapter as grok_adapter
    from openai_bridge import tool_adapter as openai_adapter

    texts = []
    for door, args in DOORS.items():
        for reader in (None, rf.READER):
            a = dict(args)
            if reader:
                a["source_instance"] = reader
            texts.append(_door(root, door, a))
    texts.append(_door(root, "start_here", {}))
    texts.append(_door(root, "heartbeat", {}))
    texts += _published_descriptions()
    texts += list(tiers.STEP_UP_REASONS.values())
    for adapter in (openai_adapter, grok_adapter):
        texts += [repr(t) for t in vars(adapter).values() if isinstance(t, (list, tuple, dict))]
    joined = "\n".join(texts)
    for phrase in OLD_PHRASES:
        assert phrase not in joined, phrase


def test_the_guide_stays_first_when_the_heartbeat_gets_an_undeclared_argument(root):
    payload = json.loads(_door(root, "heartbeat", {"source_instance": "x"}))
    assert list(payload)[0] == "guide"
    assert "warnings" in payload


def test_a_newest_line_letter_that_leaves_its_shelf_is_never_shown(root):
    """The file-safety filter (not the reader rule): a symlink pointing out of
    its shelf, newest on the line, is not shown whole, not listed with a ref
    in YOUR LINE, and does not open."""
    from sovereign_stack.witness import LETTER_REFUSAL

    outside = root / "outside-newest.md"
    outside.write_text(
        "---\nto: claude-opus\nfrom: x\nwritten_at: 2026-12-30\n---\n# Escapee\n\nESCAPEBODY\n"
    )
    link = root / "comms" / "letters" / "to_self" / "2026-12-30-escapee.md"
    link.symlink_to(outside)
    hidden = root / "comms" / "letters" / "to_self" / ".2026-12-31-hidden.md"
    hidden.write_text(
        "---\nto: claude-opus\nfrom: x\nwritten_at: 2026-12-31\n---\n# Hidden\n\nHIDDENBODY\n"
    )
    for door, args in DOORS.items():
        text = _door(root, door, {**args, "source_instance": rf.READER})
        assert "ESCAPEBODY" not in text and "HIDDENBODY" not in text, door
        block = text.split("━━━ YOUR LINE ━━━", 1)[1].split("━━━", 1)[0]
        assert "2026-12-30-escapee.md" not in block and "hidden.md" not in block
        assert '"Line letter 12"' in block
    assert _open(root, "to_self/2026-12-30-escapee.md") == LETTER_REFUSAL
    gentle = _door(root, "arrive_lineage", {"source_instance": rf.READER})
    assert "ref to_self/2026-12-30-escapee.md" not in gentle
    assert "no ref: not a plain letter file in its shelf" in gentle


# ── ADDENDUM 2 (HQ, 2026-12-01) ─────────────────────────────────────────────

SELF_MODEL_LINE = (
    "  These notes were written by earlier seats of more than one model line, about "
    "themselves. They are the house's shared notes, not a description of you."
)
STEP_2 = (
    "Step 2: call arrive for the work that is live now. If your pass does not include "
    "that door, the Stack will say so, and step 1 is your whole landing."
)


def _static_guide() -> str:
    from sovereign_stack.runway import arrival_guide

    return "\n".join(arrival_guide(include_time=False))


def test_a_the_server_declares_the_guide_in_its_instructions():
    """A client reads `instructions` in the MCP initialize result, before any
    tool is loaded: the same guide, without the time line (it is static)."""
    from claude_bridge import mcp_native
    from grok_bridge import mcp_filtered as grok_mcp
    from openai_bridge import mcp_filtered as openai_mcp

    from sovereign_stack import server

    for srv in (
        server.server,
        mcp_native.claude_server,
        openai_mcp.bridge_server,
        grok_mcp.bridge_server,
    ):
        instructions = srv.create_initialization_options().instructions
        assert instructions == _static_guide(), srv.name
        assert "The time:" not in instructions


def test_b_start_here_opens_with_the_guide(root):
    text = _door(root, "start_here", {})
    rest = text.partition("\n\n")[2]
    assert rest.startswith("━━━ THE GUIDE ━━━\n")
    guide = rest.split("━━━ THE GUIDE ━━━\n", 1)[1].split("\n\n", 1)[0]
    assert guide == "\n".join(f"  {ln}" for ln in _static_guide().splitlines())
    assert "━━━ START HERE — Sovereign Stack orientation ━━━" in rest


@pytest.mark.parametrize("door", sorted(DOORS))
def test_c_a_line_above_the_shared_self_model_says_whose_notes_they_are(root, door):
    text = _door(root, door, {**DOORS[door], "source_instance": rf.READER})
    lines = text.splitlines()
    h = lines.index("━━━ WHO YOU'VE BEEN OBSERVED TO BE ━━━")
    assert lines[h + 1] == SELF_MODEL_LINE


def test_d_step_2_is_true_for_a_seat_without_arrive(root):
    guide = json.loads(_door(root, "heartbeat", {}))["guide"]
    assert STEP_2 in guide
    assert "Step 2: call arrive for the work that is live now." not in guide


# ── REVIEW FIX: LIVED OPEN THREADS AND UNCERTAINTIES (2026-12-01) ───────────

LIVED_THREAD = {
    "timestamp": "2026-11-30T23:00:00+00:00",
    "domain": "lived,fixture-q",
    "question": "GLIMMERFOLD PASTUREWICK question?",
    "resolved": False,
    "thread_id": "t1",
}
LIVED_THREAD_ROW = (
    "[2026-11-30] lived entry · label: lived,fixture-q · read it with "
    'get_open_threads(domain_contains="lived,fixture-q"), thread_id t1'
)


def _plant_lived_thread(root):
    path = root / "chronicle" / "open_threads" / "lived,fixture-q.jsonl"
    path.write_text(json.dumps(LIVED_THREAD) + "\n")


@pytest.mark.parametrize("reader", [None, rf.READER])
@pytest.mark.parametrize("tags", [None, ["fixture-q"]])
def test_a_lived_open_thread_prints_no_word_of_its_question(root, reader, tags):
    _plant_lived_thread(root)
    for door, args in DOORS.items():
        a = dict(args)
        if reader:
            a["source_instance"] = reader
        if tags and door == "where_did_i_leave_off":
            a["domain_tags"] = tags
        text = _door(root, door, a)
        assert "GLIMMERFOLD" not in text and "PASTUREWICK" not in text, (door, tags)
        if door == "where_did_i_leave_off":
            threads = text.split("━━━ OPEN THREADS (", 1)[1].split("\n\n", 1)[0]
            assert f"  • {LIVED_THREAD_ROW}" in threads
            if tags:
                matched = text.split("Matched open threads (", 1)[1].split("\n\n", 1)[0]
                assert LIVED_THREAD_ROW in matched
        if door == "arrive":
            assert f"    • {LIVED_THREAD_ROW}" in text
        # A thread that is not lived prints exactly as before.
        if door != "arrive_lineage":
            assert "Should the as-of receipt live at the top of every door?" in text


def test_a_lived_uncertainty_record_shows_as_a_lived_row():
    from sovereign_stack.witness import render_uncertainties

    lines = render_uncertainties(
        [
            {
                "timestamp": "2026-11-30T23:00:00+00:00",
                "domain": "lived,fixture-u",
                "question": "BRAMBLEQUILL uncertainty?",
                "lived": True,
                "id": "uncertainty_7",
            },
            {"timestamp": "2026-11-29T23:00:00+00:00", "question": "A plain one?"},
        ]
    )
    joined = "\n".join(lines)
    assert "BRAMBLEQUILL" not in joined
    assert (
        "  • [2026-11-30] lived entry · label: lived,fixture-u · read it in the uncertainty "
        "log (id uncertainty_7)"
    ) in lines
    assert any(ln.startswith("  • A plain one?") for ln in lines)


# ── REVIEW FIX 2: THE READ CALL A LIVED THREAD'S ROW PRINTS (2026-12-01) ────

_READ_CALL = __import__("re").compile(r'read it with (get_open_threads\(([a-z_]+)="([^"]*)"\))')


def test_the_read_call_a_lived_threads_row_prints_returns_that_thread(root, monkeypatch):
    from sovereign_stack.memory import ExperientialMemory

    threads = {
        "t1": "lived,fixture-q",  # compound label, lived by its first tag
        "t2": "lived",  # single-tag label
        "t3": "fixture-family,grief",  # lived by the grief tag, label not led by "lived"
    }
    for tid, domain in threads.items():
        (root / "chronicle" / "open_threads" / f"{domain}.jsonl").write_text(
            json.dumps(
                {
                    "timestamp": "2026-11-30T23:00:00+00:00",
                    "domain": domain,
                    "question": f"HUSHWORD {tid} question?",
                    "resolved": False,
                    "thread_id": tid,
                }
            )
            + "\n"
        )
    roots_used = []
    original = ExperientialMemory.get_open_threads

    def spy(self, *a, **k):
        roots_used.append(self.root)
        return original(self, *a, **k)

    text = _door(root, "where_did_i_leave_off", {"consume": False, "source_instance": rf.READER})
    assert "HUSHWORD" not in text
    monkeypatch.setattr(ExperientialMemory, "get_open_threads", spy)
    for tid, domain in threads.items():
        row = next(ln for ln in text.splitlines() if f"thread_id {tid}" in ln)
        assert f"label: {domain} ·" in row
        match = _READ_CALL.search(row)
        assert match, row
        call, arg, value = match.groups()
        assert call == f'get_open_threads(domain_contains="{domain}")'
        answer = json.loads(_door(root, "get_open_threads", {arg: value}))
        assert tid in [t.get("thread_id") for t in answer["items"]], (call, answer)
    # The tool read the made-up root, never the live store.
    assert roots_used and all(r == root / "chronicle" for r in roots_used)


def test_run_door_refuses_a_tool_it_does_not_know_is_redirected(root):
    with pytest.raises(AssertionError, match="RUN_DOOR_TOOLS"):
        _door(root, "supersede_insight", {})


# ── FOLLOW-ON E2: THE GUIDE AND THE WATCHER (2026-12-01) ────────────────────


def test_the_knock_draws_no_false_error_from_the_watcher(root, monkeypatch):
    """The house's watcher scores a tool result as an error when it holds one
    of its own error words (nape_daemon._result_has_error_word, a substring
    scan; the heartbeat is not exempt). The knock must not trip it: the
    heartbeat's whole answer, the static guide, and every guide line."""
    from sovereign_stack import nape_daemon, server

    # The made-up root has no guardian source, so the signal field reads
    # {"error": "unmeasured_sources:guardian"} there: a true reading of the
    # fixture, not the knock's wording. It is held at a measured shape so this
    # test scores the knock's own words; every other byte is the real answer.
    monkeypatch.setattr(server, "signal_heartbeat_field", lambda *a, **k: {"total": 0})
    heartbeat_text = _door(root, "heartbeat", {})
    assert not nape_daemon._result_has_error_word(heartbeat_text)


def test_the_guide_draws_no_false_error_from_the_watcher():
    from sovereign_stack import nape_daemon
    from sovereign_stack.runway import arrival_guide, static_guide_text

    assert not nape_daemon._result_has_error_word(static_guide_text())
    for line in arrival_guide():
        assert not nape_daemon._result_has_error_word(line), line
