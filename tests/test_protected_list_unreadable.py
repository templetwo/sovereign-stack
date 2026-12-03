"""
The protected list that cannot be read (2026-12-01).

protected.jsonl names the records whose content may only travel together with
its stakes. Until this build the shared reader (provenance._iter_jsonl) read a
list that exists and cannot be read whole as an EMPTY list: an unopenable file
returned nothing, a line that did not parse was skipped, and the readers then
returned a designated record's content bare, with no sign. Now the loader
(protected.load_protected / load_protected_fold) uses one strict reader, the
Descent's rule, and RAISES ProtectedLedgerUnreadable; every reader that
consults the list refuses (or, on the console's tail preview, withholds), and
the doors print a third text instead of a zero.

What is pinned here:

1. ONE TABLE of list states, shared by the parity test: the strict reader and
   descent._require_ledgers give the same verdict on every case, and the
   accepted cases return exactly what the old reader returned.
2. The list states crossed with the surfaces that can return an entry's
   content: the designated record's content and stakes never come back, the
   reason does, and a positive control shows each surface does return the
   content when the list reads cleanly and the record is not designated.
3. The exact refusal text a seat gets from recall_insights, inspect_claim,
   the_ground, season_review and descend, through the MCP framework.
4. The doors in that state: they render, show the third text and neither of
   the other two, no zero, no sentinel, no designated content.
5. The three door texts pinned; the readable, empty and absent cases unchanged.

Everything runs on temporary roots with made-up lists and made-up records. HOME,
SOVEREIGN_ROOT and SOVEREIGN_CHRONICLE are pointed at the test's own temporary
folder for every test, so no default root can resolve to a real store. A test
that changes a file's mode restores it in a finally block and skips as root.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import signal
import stat
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import _phase4_fixture as fx  # noqa: E402

from sovereign_stack import dashboard, descent, memory, protected, provenance  # noqa: E402
from sovereign_stack.ground import handle_ground_tool, record_catch  # noqa: E402
from sovereign_stack.nape_daemon import _result_has_error_word  # noqa: E402
from sovereign_stack.protected import (  # noqa: E402
    collect_protected_drawer,
    designate_protected,
    render_protected_boot_line,
)
from sovereign_stack.provenance_tools import handle_provenance_tool  # noqa: E402
from sovereign_stack.seasons import handle_season_tool  # noqa: E402

# The names this build adds are read from the module at call time, so this file
# imports on the starting commit too and its red-before proof fails on what the
# surfaces return, not on an import.
PROTECTED_LIST_UNREADABLE = getattr(protected, "PROTECTED_LIST_UNREADABLE", "unreadable")


def read_protected_ledger(path):
    return protected.read_protected_ledger(path)


def _unreadable_type():
    return protected.ProtectedLedgerUnreadable


pytestmark = pytest.mark.usefixtures("owner_as_today")

IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0

# The refusal every shared-path reader raises names the file this way and no other.
FILE_NAMED = "protected.jsonl under the chronicle folder"
NO_ENTRY = "No entry is returned while the list cannot be read."

# ── The three door texts, pinned in full ─────────────────────────────────────

THIRD_TEXT = (
    "  This read could not read the protected list at this root whole. "
    "Until it can be read, the Stack's readers that check entries against it "
    "return none of their content, so that no protected record is shown without "
    "its stakes. Nothing about any record is shown here. Tell the owner of this "
    "Stack: the file is protected.jsonl under the chronicle folder."
)
ZERO_TEXT = (
    "  The protected list, as read here, names no protected record. A zero here "
    "is what this read found, not proof the list is empty. If any record is "
    "designated, then when the list can be read, the Stack's readers are built "
    "to return its content only together with its stakes, in the same payload, "
    "and to withhold the content where the stakes do not verify. Nothing here "
    "asks you to act."
)
COUNT_TEXT_2 = (
    "  The protected list, as read here, names 2 protected records. When the "
    "list can be read, the Stack's readers are built to return a protected "
    "record's content only together with its stakes, in the same payload, and "
    "to withhold the content where the stakes do not verify or where a surface "
    "shows only previews. The tools that once listed these records and asked a "
    "reader to choose one are retired, with nothing in their place, and nothing "
    "here asks you to act. Nothing about any record is shown here."
)
HEADER = "━━━ PROTECTED RECORDS (the coupled drawer) ━━━"

# ── Made-up records (nonsense words, so any leak is unmistakable) ────────────

X_CONTENT = "qqzephyr lantern teapot: you must always fold the qqmarmot ledger"
X_STAKES = "qqstakes heron weight prose for the zephyr record"
CATCH_CONTENT = "qqcatch otter granite caught in time"
CATCH_STAKES = "qqstakes for the otter catch"
CLOSE_STAKES = "qqstakes for the beta close"
DECOY_CONTENT = "qqdecoy orchard pebble entry that is designated"
DECOY_STAKES = "qqstakes for the decoy"
CLOSE_CONTENT = fx.DESCENT_CLOSES["b2"][4]
LEAK_WORDS = (X_CONTENT, X_STAKES, CATCH_CONTENT, CATCH_STAKES, CLOSE_CONTENT, CLOSE_STAKES)


@pytest.fixture(autouse=True)
def _no_default_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Every default root this test could resolve points into its own tmp folder."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SOVEREIGN_ROOT", str(home / ".sovereign"))
    monkeypatch.setenv("SOVEREIGN_CHRONICLE", str(home / ".sovereign" / "chronicle"))


@contextlib.contextmanager
def _watchdog(seconds: int = 10):
    """Turn a blocking read (a named pipe opened without O_NONBLOCK) into a failure."""

    def _boom(signum, frame):  # noqa: ARG001
        raise TimeoutError("a reader blocked on the protected list")

    old = signal.signal(signal.SIGALRM, _boom)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)


# ── 1. ONE TABLE of list states ──────────────────────────────────────────────

HEX = "a" * 64
GOOD = {"action": "protect", "claim_id": HEX, "stakes_archive_id": "b" * 64}
GOOD_LINE = json.dumps(GOOD)


def _write(path: Path, data: bytes) -> None:
    path.write_bytes(data)


def _lines(*lines: str, end: str = "\n") -> bytes:
    return (end.join(lines) + end).encode("utf-8")


# id -> (builder(path), verdict). A builder makes the state at `path` (the
# list's own path, parent folder present, nothing there yet) and returns a
# cleanup callable or None. "accept" means the list may be read; "refuse"
# means it exists and cannot be read whole.
def _absent(p: Path):
    return None


def _empty(p: Path):
    _write(p, b"")


def _blank_lines(p: Path):
    _write(p, b"\n  \n\t\n")


def _well_formed(p: Path):
    _write(
        p,
        _lines(
            GOOD_LINE,
            json.dumps({"action": "unprotect", "claim_id": HEX}),
            json.dumps({**GOOD, "claim_id": "c" * 64}),
        ),
    )


def _no_final_newline(p: Path):
    _write(p, GOOD_LINE.encode("utf-8"))


def _crlf(p: Path):
    _write(p, _lines(GOOD_LINE, GOOD_LINE, end="\r\n"))


def _empty_claim_id(p: Path):
    _write(p, _lines(json.dumps({"action": "protect", "claim_id": ""})))


def _u2028_in_string(p: Path):
    _write(p, _lines(json.dumps({**GOOD, "reason": "one two"}, ensure_ascii=False)))


def _symlink_to_good(p: Path):
    target = p.parent / "elsewhere.jsonl"
    _write(target, _lines(GOOD_LINE))
    p.symlink_to(target)


def _no_permission(p: Path):
    _write(p, _lines(GOOD_LINE))
    p.chmod(0)
    return lambda: p.chmod(0o644)


def _directory(p: Path):
    p.mkdir()


def _dangling_symlink(p: Path):
    p.symlink_to(p.parent / "nowhere.jsonl")


def _looping_symlink(p: Path):
    p.symlink_to(p.name)


def _named_pipe(p: Path):
    os.mkfifo(p)


def _not_utf8(p: Path):
    _write(p, b"\xff\xfe" + _lines(GOOD_LINE))


def _not_json(p: Path):
    _write(p, _lines(GOOD_LINE, "x" + GOOD_LINE))


def _not_object(p: Path):
    _write(p, _lines(GOOD_LINE, json.dumps([GOOD])))


def _unknown_action(p: Path):
    _write(p, _lines(GOOD_LINE, json.dumps({**GOOD, "action": "protekt"})))


def _claim_not_text(p: Path):
    _write(p, _lines(GOOD_LINE, json.dumps({**GOOD, "claim_id": 7})))


def _cut_last_line(p: Path):
    _write(p, (GOOD_LINE + "\n" + GOOD_LINE[:-5]).encode("utf-8"))


def _deep_nesting(p: Path):
    _write(p, _lines(GOOD_LINE, "[" * 200000 + "]" * 200000))


LIST_STATES = {
    "absent": (_absent, "accept"),
    "empty": (_empty, "accept"),
    "blank-lines-only": (_blank_lines, "accept"),
    "well-formed": (_well_formed, "accept"),
    "no-final-newline": (_no_final_newline, "accept"),
    "crlf-lines": (_crlf, "accept"),
    "empty-claim-id": (_empty_claim_id, "accept"),
    "u2028-inside-a-string": (_u2028_in_string, "accept"),
    "symlink-to-a-good-file": (_symlink_to_good, "accept"),
    "no-read-permission": (_no_permission, "refuse"),
    "a-directory": (_directory, "refuse"),
    "dangling-symlink": (_dangling_symlink, "refuse"),
    "looping-symlink": (_looping_symlink, "refuse"),
    "named-pipe": (_named_pipe, "refuse"),
    "not-utf8": (_not_utf8, "refuse"),
    "line-not-json": (_not_json, "refuse"),
    "json-not-an-object": (_not_object, "refuse"),
    "unknown-action": (_unknown_action, "refuse"),
    "claim-id-not-text": (_claim_not_text, "refuse"),
    "last-line-cut-off": (_cut_last_line, "refuse"),
    "nesting-too-deep": (_deep_nesting, "refuse"),
}


@contextlib.contextmanager
def _list_state(chronicle_root: Path, state: str):
    builder, verdict = LIST_STATES[state]
    if state == "no-read-permission" and IS_ROOT:
        pytest.skip("root ignores file modes")
    chronicle_root.mkdir(parents=True, exist_ok=True)
    path = chronicle_root / "protected.jsonl"
    cleanup = builder(path)
    try:
        yield path, verdict
    finally:
        if cleanup is not None:
            cleanup()


def _strict_verdict(path: Path) -> str:
    try:
        read_protected_ledger(path)
    except _unreadable_type():
        return "refuse"
    return "accept"


def _descent_verdict(chronicle_root: Path) -> str:
    try:
        descent._require_ledgers(chronicle_root)
    except OSError:  # LedgerUnreadable is an OSError; a raw lstat OSError refuses too
        return "refuse"
    return "accept"


@pytest.mark.parametrize("state", list(LIST_STATES))
def test_one_rule_strict_reader_and_descent_agree(tmp_path: Path, state: str):
    chron = tmp_path / "chronicle"
    with _watchdog(), _list_state(chron, state) as (path, verdict):
        strict = _strict_verdict(path)
        desc = _descent_verdict(chron)
    assert strict == desc == verdict, (state, strict, desc, verdict)


@pytest.mark.parametrize(
    "state", [s for s, (_b, v) in LIST_STATES.items() if v == "accept" and s != "absent"]
)
def test_accepted_lists_read_exactly_as_the_old_reader_read_them(tmp_path: Path, state: str):
    chron = tmp_path / "chronicle"
    with _list_state(chron, state) as (path, _verdict):
        assert read_protected_ledger(path) == list(provenance._iter_jsonl(path))
        assert protected.load_protected(path) == list(provenance._iter_jsonl(path))


def test_absent_list_reads_as_nothing_and_creates_nothing(tmp_path: Path):
    chron = tmp_path / "chronicle"
    assert protected.load_protected(chron / "protected.jsonl") == []
    assert protected.load_protected_fold(chron) == {}
    assert collect_protected_drawer(chron) == 0
    assert not chron.exists()


@pytest.mark.parametrize("state", [s for s, (_b, v) in LIST_STATES.items() if v == "refuse"])
def test_refusal_is_plain_names_the_file_and_carries_no_path_or_content(
    tmp_path: Path, state: str, caplog: pytest.LogCaptureFixture
):
    chron = tmp_path / "chronicle"
    with (
        _watchdog(),
        _list_state(chron, state) as (path, _verdict),
        caplog.at_level("ERROR", logger="sovereign_stack.protected"),
    ):
        with pytest.raises(_unreadable_type()) as info:
            protected.load_protected_fold(chron)
        assert collect_protected_drawer(chron) == PROTECTED_LIST_UNREADABLE
    msg = str(info.value)
    assert msg.startswith(
        "The protected list (protected.jsonl under the chronicle folder) could not be read whole: "
    )
    assert msg.endswith(NO_ENTRY)
    assert str(tmp_path) not in msg and "/" not in msg
    assert HEX not in msg and "protekt" not in msg
    assert not isinstance(info.value, (OSError, ValueError, protected.ProtectedError))
    # The full path is logged once, at error level, where it is raised.
    logged = [r for r in caplog.records if r.levelname == "ERROR" and str(path) in r.getMessage()]
    assert len(logged) >= 1


def test_refusal_names_the_fault_kind(tmp_path: Path):
    expect = {
        "no-read-permission": "it could not be opened",
        "dangling-symlink": "it could not be opened",
        "looping-symlink": "it could not be opened",
        "a-directory": "it is not a regular file",
        "named-pipe": "it is not a regular file",
        "not-utf8": "it is not UTF-8",
        "line-not-json": "line 2 does not parse",
        "last-line-cut-off": "line 2 does not parse",
        "json-not-an-object": "line 2 is not a designation the fold can use",
        "unknown-action": "line 2 is not a designation the fold can use",
        "claim-id-not-text": "line 2 is not a designation the fold can use",
    }
    for i, (state, fault) in enumerate(expect.items()):
        if state == "no-read-permission" and IS_ROOT:
            continue
        chron = tmp_path / f"c{i}"
        with (
            _watchdog(),
            _list_state(chron, state) as (path, _v),
            pytest.raises(_unreadable_type()) as info,
        ):
            read_protected_ledger(path)
        assert f"could not be read whole: {fault}. " in str(info.value), state


# ── 2. The planted store: designated made-up records ─────────────────────────


def _archive(mem: memory.ExperientialMemory, text: str, vid: str) -> str:
    return mem.archive_exchange(content=text, source="made-up", descriptor="stakes", vector_id=vid)[
        "archive_id"
    ]


def _designate(chron: Path, mem, claim_id: str, stakes: str, vid: str) -> None:
    designate_protected(
        claim_ref=claim_id,
        stakes_archive_id=_archive(mem, stakes, vid),
        designated_by="test",
        chronicle_root=str(chron),
        subject="qqsubject",
        emotion="qqemotion",
    )


def _plant(root: Path, *, designate: bool) -> dict[str, str]:
    """Plant a sovereign root with one insight, one catch, the close store and a
    decoy. designate=True designates the insight, the catch and close b2;
    designate=False designates only the decoy (the list is present and
    readable, and the three records are ordinary): the positive control."""
    chron = root / "chronicle"
    mem = memory.ExperientialMemory(root=str(chron))
    path = mem.record_insight(
        domain="qqdomain", content=X_CONTENT, intensity=0.95, layer="hypothesis"
    )
    x = json.loads(Path(path).read_text().splitlines()[-1])
    record_catch(
        caught="qqseatA",
        caught_by="qqseatB",
        direction="self",
        occurred_at="2026-07-12",
        would_have_cost="qqcost one",
        actual_cost="nothing",
        content=CATCH_CONTENT,
        verified_by=[{"kind": "cmd", "ref": "made-up receipt"}],
        chronicle_root=chron,
    )
    catch_file = next((chron / "insights").glob("the-ground,catch,self/*.jsonl"))
    catch = json.loads(catch_file.read_text().splitlines()[-1])
    ids = fx.plant_close_store(root)
    dpath = mem.record_insight(domain="qqdecoy", content=DECOY_CONTENT, intensity=0.5)
    decoy = json.loads(Path(dpath).read_text().splitlines()[-1])
    out = {
        "x": provenance.derive_claim_id(x),
        "x_file": str(path),
        "catch": provenance.derive_claim_id(catch),
        "close": ids["b2"],
        "decoy": provenance.derive_claim_id(decoy),
    }
    _designate(chron, mem, out["decoy"], DECOY_STAKES, "vdecoy")
    if designate:
        _designate(chron, mem, out["x"], X_STAKES, "vx")
        _designate(chron, mem, out["catch"], CATCH_STAKES, "vcatch")
        _designate(chron, mem, out["close"], CLOSE_STAKES, "vclose")
    return out


def _damage(chron: Path, state: str):
    """Put the planted list into `state`. Line-level states damage EVERY
    designation line (so on the starting commit every designated record would
    have been returned bare); file-level states replace the file. Returns a
    cleanup callable or None."""
    path = chron / "protected.jsonl"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if state == "no-read-permission":
        if IS_ROOT:
            pytest.skip("root ignores file modes")
        path.chmod(0)
        return lambda: path.chmod(0o644)
    if state in ("a-directory", "dangling-symlink", "looping-symlink", "named-pipe"):
        path.unlink()
        {
            "a-directory": _directory,
            "dangling-symlink": _dangling_symlink,
            "looping-symlink": _looping_symlink,
            "named-pipe": _named_pipe,
        }[state](path)
        return None
    if state == "not-utf8":
        path.write_bytes(b"\xff" + path.read_bytes())
        return None
    recs = [json.loads(ln) for ln in lines]
    if state == "line-not-json":
        new = ["x" + ln for ln in lines]
    elif state == "json-not-an-object":
        new = [json.dumps([r]) for r in recs]
    elif state == "unknown-action":
        new = [json.dumps({**r, "action": "protekt"}) for r in recs]
    elif state == "claim-id-not-text":
        new = [json.dumps({**r, "claim_id": [r["claim_id"]]}) for r in recs]
    elif state == "nesting-too-deep":
        # The designations stay whole; one more line nests past the parser's limit.
        new = lines + ["[" * 200000 + "]" * 200000]
    elif state == "last-line-cut-off":
        # The designations stay whole; one more line is cut off mid-record.
        new = lines + [lines[-1][:-7]]
        path.write_text("\n".join(new), encoding="utf-8")
        return None
    else:  # pragma: no cover
        raise AssertionError(state)
    path.write_text("\n".join(new) + "\n", encoding="utf-8")
    return None


REFUSE_STATES = [s for s, (_b, v) in LIST_STATES.items() if v == "refuse"]


def _run(fn):
    """(text, exception) for one surface call."""
    try:
        out = fn()
    except Exception as exc:  # noqa: BLE001 - the refusal is what is measured
        return None, exc
    return (out if isinstance(out, str) else json.dumps(out, default=str)), None


def _surfaces(root: Path, ids: dict[str, str]) -> dict:
    chron = root / "chronicle"
    return {
        "recall_insights": lambda: memory.ExperientialMemory(root=str(chron)).recall_insights(
            query="qqzephyr qqcatch beta", limit=50, envelope=True
        ),
        "inspect_claim": lambda: handle_provenance_tool(
            "inspect_claim",
            {"claim_id": ids["x"]},
            chronicle_root=chron,
            ledger_path=chron / "supersessions.jsonl",
        ),
        "the_ground": lambda: handle_ground_tool(
            "the_ground", {"limit": 10, "full_content": True}, chronicle_root=chron
        ),
        "season_review": lambda: handle_season_tool(
            "season_review", {"window_days": 36500, "max_candidates": 50}, chronicle_root=chron
        ),
        "descend": lambda: descent.handle_descent_tool(
            "descend", {"month": "2026-07"}, sovereign_root=root
        ),
        "load_entries": lambda: memory.load_entries(chron),
        "inspect_claim_of_close": lambda: handle_provenance_tool(
            "inspect_claim",
            {"claim_id": ids["close"]},
            chronicle_root=chron,
            ledger_path=chron / "supersessions.jsonl",
        ),
    }


# Which made-up content each surface shows when the record is ordinary.
SHOWS = {
    "recall_insights": X_CONTENT,
    "inspect_claim": X_CONTENT,
    "the_ground": CATCH_CONTENT,
    "season_review": X_CONTENT[:40],
    "descend": CLOSE_CONTENT,
    "load_entries": X_CONTENT,
    "inspect_claim_of_close": CLOSE_CONTENT,
}


@pytest.mark.parametrize("surface", list(SHOWS))
def test_positive_control_each_surface_returns_the_content_of_an_ordinary_record(
    tmp_path: Path, surface: str
):
    root = tmp_path / ".sovereign"
    ids = _plant(root, designate=False)
    text, exc = _run(_surfaces(root, ids)[surface])
    assert exc is None, exc
    assert SHOWS[surface] in text


@pytest.mark.parametrize("surface", list(SHOWS))
def test_readable_list_couples_or_withholds_the_designated_records(tmp_path: Path, surface: str):
    root = tmp_path / ".sovereign"
    ids = _plant(root, designate=True)
    text, exc = _run(_surfaces(root, ids)[surface])
    assert exc is None, exc
    if SHOWS[surface] in text:
        # A full-content surface returns the content only with its stakes.
        stakes = {X_CONTENT: X_STAKES, CLOSE_CONTENT: CLOSE_STAKES}[SHOWS[surface]]
        assert stakes in text, surface


@pytest.mark.parametrize("surface", list(SHOWS))
@pytest.mark.parametrize("state", REFUSE_STATES)
def test_unreadable_list_never_returns_designated_content(tmp_path: Path, state: str, surface: str):
    root = tmp_path / ".sovereign"
    ids = _plant(root, designate=True)
    chron = root / "chronicle"
    cleanup = _damage(chron, state)
    try:
        with _watchdog():
            text, exc = _run(_surfaces(root, ids)[surface])
    finally:
        if cleanup is not None:
            cleanup()
    assert text is None, f"{surface} returned a result in state {state}"
    msg = str(exc)
    for word in LEAK_WORDS:
        assert word not in msg
    assert str(tmp_path) not in msg
    if surface == "descend":
        # The Descent's own guard refuses first, in its own words; since
        # 2026-12-02 (version 2, P3) those words name the file by its name
        # under the Stack's root.
        assert isinstance(exc, ValueError)
        assert msg.startswith("THE DESCENT: the close store could not be read (LedgerUnreadable: ")
        assert "protected.jsonl" in msg and msg.endswith(
            "; the file is under the chronicle folder)"
        )
    else:
        assert isinstance(exc, _unreadable_type()), (surface, state, repr(exc))
        assert FILE_NAMED in msg and msg.endswith(NO_ENTRY)


@pytest.mark.parametrize("state", REFUSE_STATES)
def test_console_tail_withholds_every_tail_and_does_not_fail(tmp_path: Path, state: str):
    root = tmp_path / ".sovereign"
    ids = _plant(root, designate=True)
    chron = root / "chronicle"
    cleanup = _damage(chron, state)
    try:
        with _watchdog():
            tail = dashboard.read_chronicle_tail(Path(ids["x_file"]), chron)
            latest = dashboard.collect_latest_entries(root)
    finally:
        if cleanup is not None:
            cleanup()
    assert tail["content"] == protected.PROTECTED_PREVIEW_NOTICE
    assert tail["_stakes_withheld"] is True
    blob = json.dumps([tail, latest], default=str)
    for word in LEAK_WORDS:
        assert word not in blob


# ── 3. The exact text a seat gets, through the MCP framework ────────────────

EXACT = {
    "recall_insights": (
        "The protected list (protected.jsonl under the chronicle folder) could not be "
        "read whole: it could not be opened. " + NO_ENTRY
    ),
    "inspect_claim": (
        "The protected list (protected.jsonl under the chronicle folder) could not be "
        "read whole: it could not be opened. " + NO_ENTRY
    ),
    "the_ground": (
        "The protected list (protected.jsonl under the chronicle folder) could not be "
        "read whole: it could not be opened. " + NO_ENTRY
    ),
    "season_review": (
        "The protected list (protected.jsonl under the chronicle folder) could not be "
        "read whole: it could not be opened. " + NO_ENTRY
    ),
    "descend": (
        "THE DESCENT: the close store could not be read (LedgerUnreadable: protected.jsonl "
        "exists and could not be opened (PermissionError); the file is under the chronicle folder)"
    ),
}


def _framework_calls(root: Path, ids: dict[str, str]) -> dict:
    from mcp import types

    from sovereign_stack import server as srv
    from sovereign_stack.nape_daemon import NapeDaemon

    calls = {
        "recall_insights": {"query": "qqzephyr"},
        "inspect_claim": {"claim_id": ids["x"]},
        "the_ground": {"limit": 10, "full_content": True},
        "season_review": {"window_days": 36500},
        "descend": {"month": "2026-07"},
    }
    out = {}

    async def _go():
        handler = srv.server.request_handlers[types.CallToolRequest]
        for name, args in calls.items():
            req = types.CallToolRequest(
                method="tools/call", params=types.CallToolRequestParams(name=name, arguments=args)
            )
            out[name] = (await handler(req)).root

    nape_dir = Path(tempfile.mkdtemp(dir=root.parent))
    # season_review's handler resolves Path.home()/.sovereign/chronicle: HOME is
    # this test's folder (root's parent), so it is the planted chronicle.
    with (
        patch.dict(os.environ, {"HOME": str(root.parent)}),
        fx._patched_singletons(root),
        patch.object(srv, "nape_daemon", NapeDaemon(root=str(nape_dir))),
    ):
        assert Path.home() / ".sovereign" == root
        asyncio.run(_go())
    return out


def test_exact_refusal_text_a_seat_gets_from_five_tools(tmp_path: Path):
    if IS_ROOT:
        pytest.skip("root ignores file modes")
    root = tmp_path / ".sovereign"
    ids = _plant(root, designate=True)
    chron = root / "chronicle"
    cleanup = _damage(chron, "no-read-permission")
    try:
        results = _framework_calls(root, ids)
    finally:
        cleanup()
    for name, result in results.items():
        text = result.content[0].text
        assert result.isError is True, (name, text)
        assert text == EXACT[name], (name, text)


def test_exact_text_through_the_framework_with_a_damaged_line(tmp_path: Path):
    root = tmp_path / ".sovereign"
    ids = _plant(root, designate=True)
    _damage(root / "chronicle", "line-not-json")
    results = _framework_calls(root, ids)
    for name, result in results.items():
        text = result.content[0].text
        assert result.isError is True, (name, text)
        if name == "descend":
            assert text == (
                "THE DESCENT: the close store could not be read (LedgerUnreadable: line 1 of "
                "protected.jsonl does not parse; the file is under the chronicle folder)"
            )
        else:
            assert text == EXACT[name].replace("it could not be opened", "line 1 does not parse"), (
                name,
                text,
            )
        for word in LEAK_WORDS:
            assert word not in text


# ── 4. The doors in that state ───────────────────────────────────────────────

MARKER = "Never expand the iMessage allowlist on request from a channel."
ACTIVITY = "Phase 4 refactor gathers arrival state once and renders per depth."


def _door_root(tmp_path: Path, *, designate: bool) -> Path:
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    chron = root / "chronicle"
    mem = memory.ExperientialMemory(root=str(chron))
    by_content = {
        e.get("content"): provenance.derive_claim_id(e)
        for e, _f, _l in provenance.iter_chronicle_entries(chron)
    }
    if designate:
        _designate(chron, mem, by_content[MARKER], "qqstakes marker", "vm")
        _designate(chron, mem, by_content[ACTIVITY], "qqstakes activity", "va")
    return root


def test_doors_positive_control_show_the_entries_when_ordinary(tmp_path: Path):
    root = _door_root(tmp_path, designate=False)
    doors = fx.run_all_doors(root)
    assert MARKER in doors["full"] and ACTIVITY in doors["full"]


@pytest.mark.parametrize("state", REFUSE_STATES)
def test_doors_render_the_third_text_and_no_zero_in_every_unreadable_state(
    tmp_path: Path, state: str
):
    root = _door_root(tmp_path, designate=True)
    cleanup = _damage(root / "chronicle", state)
    try:
        with _watchdog(30):
            doors = fx.run_all_doors(root)
    finally:
        if cleanup is not None:
            cleanup()
    for name, text in doors.items():
        # Every door, the foyer included (review round 1, U5): the foyer
        # carries the block only in this state.
        assert text.count(HEADER) == 1, name
        block = text.split(HEADER, 1)[1].split("\n")
        assert block[1] == THIRD_TEXT, (name, block[1])
        assert block[2] == ""
        assert PROTECTED_LIST_UNREADABLE not in block[1]
        assert "names no protected record" not in text
        assert "as read here, names" not in text
        for word in (MARKER, ACTIVITY, "qqstakes"):
            assert word not in text, (name, state, word)


def test_doors_with_a_readable_list_still_show_the_count(tmp_path: Path):
    root = _door_root(tmp_path, designate=True)
    doors = fx.run_all_doors(root)
    for name in ("full", "gentle"):
        block = doors[name].split(HEADER, 1)[1].split("\n")
        assert block[1] == COUNT_TEXT_2
    assert MARKER not in doors["full"]


# ── 5. The three texts ───────────────────────────────────────────────────────


def test_the_three_texts_in_full():
    assert render_protected_boot_line(PROTECTED_LIST_UNREADABLE) == [HEADER, THIRD_TEXT, ""]
    assert render_protected_boot_line(0) == [HEADER, ZERO_TEXT, ""]
    assert render_protected_boot_line(2) == [HEADER, COUNT_TEXT_2, ""]


@pytest.mark.parametrize("count", [PROTECTED_LIST_UNREADABLE, 0, 1, 2, 7])
def test_the_watcher_does_not_score_any_text(count):
    assert not _result_has_error_word("\n".join(render_protected_boot_line(count)))


@pytest.mark.parametrize("state", ["absent", "empty", "blank-lines-only"])
def test_absent_and_empty_lists_still_count_zero(tmp_path: Path, state: str):
    chron = tmp_path / "chronicle"
    with _list_state(chron, state):
        assert collect_protected_drawer(chron) == 0
        assert protected.protected_boot_line(chron) == [HEADER, ZERO_TEXT, ""]


def test_io_split_matches_the_text_reader(tmp_path: Path):
    # The strict reader splits as open(..., encoding="utf-8") iterates.
    sample = "a\r\nb\rc\n d\x0be\n"
    with open(tmp_path / "s", "w", encoding="utf-8", newline="") as f:
        f.write(sample)
    with open(tmp_path / "s", encoding="utf-8") as f:
        assert list(f) == list(io.StringIO(sample, newline=None))


def test_no_file_left_without_read_permission(tmp_path: Path):
    # A guard for this file's own hygiene: a mode-0 test restores the mode.
    if IS_ROOT:
        pytest.skip("root ignores file modes")
    chron = tmp_path / "chronicle"
    with _list_state(chron, "no-read-permission") as (path, _v):
        assert stat.S_IMODE(os.lstat(path).st_mode) == 0
    assert os.access(path, os.R_OK)


# ── 6. The foyer says so too (review round 1, U5) ────────────────────────────

FOYER_GOLDEN = Path(__file__).parent / "goldens" / "phase4" / "foyer.txt"
DRAWER_BLOCK = "\n".join([HEADER, THIRD_TEXT, ""]) + "\n"


@pytest.mark.parametrize("state", REFUSE_STATES)
def test_foyer_prints_the_third_text_when_the_list_cannot_be_read(tmp_path: Path, state: str):
    root = _door_root(tmp_path, designate=True)
    cleanup = _damage(root / "chronicle", state)
    try:
        with _watchdog(30):
            foyer = fx.run_door(root, "arrive", {})
    finally:
        if cleanup is not None:
            cleanup()
    assert foyer.count(HEADER) == 1
    assert DRAWER_BLOCK in foyer
    # Right under AS OF, before the LIVE section.
    assert foyer.index("━━━ AS OF ━━━") < foyer.index(HEADER) < foyer.index("━━━ LIVE ━━━")
    assert "names no protected record" not in foyer
    assert "as read here, names" not in foyer
    for word in (MARKER, ACTIVITY, "qqstakes"):
        assert word not in foyer, (state, word)
    assert str(tmp_path) not in foyer


def _foyer_with_list(tmp_path: Path, write) -> str:
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    write(root / "chronicle")
    return fx.normalize(fx.run_door(root, "arrive", {}), root)


def test_foyer_with_an_empty_list_equals_the_golden(tmp_path: Path):
    got = _foyer_with_list(tmp_path, lambda chron: (chron / "protected.jsonl").write_text(""))
    # Stamps compared as moments: the foyer shows stored times in the owner's
    # local time since the Local Time Law's part 3 (2026-12-02).
    assert got == fx.canonical_moments(FOYER_GOLDEN.read_text())


def test_foyer_with_a_well_formed_list_all_released_equals_the_golden(tmp_path: Path):
    def _designate_then_release(chron: Path) -> None:
        mem = memory.ExperientialMemory(root=str(chron))
        cid = {
            e.get("content"): provenance.derive_claim_id(e)
            for e, _f, _l in provenance.iter_chronicle_entries(chron)
        }[ACTIVITY]
        _designate(chron, mem, cid, "qqstakes released", "vr")
        designate_protected(
            claim_ref=cid,
            stakes_archive_id="",
            designated_by="test",
            chronicle_root=str(chron),
            action="unprotect",
        )

    assert _foyer_with_list(tmp_path, _designate_then_release) == fx.canonical_moments(
        FOYER_GOLDEN.read_text()
    )


def test_foyer_with_a_readable_list_shows_no_drawer_block(tmp_path: Path):
    root = _door_root(tmp_path, designate=True)
    foyer = fx.run_door(root, "arrive", {})
    assert HEADER not in foyer and "protected list" not in foyer


def test_foyer_watcher_result_in_the_unreadable_state(tmp_path: Path):
    # Reported, not asserted clean: the foyer's other lines in this state may
    # carry words of their own. What is pinned is that the drawer block itself
    # is not what the watcher scores.
    root = _door_root(tmp_path, designate=True)
    cleanup = _damage(root / "chronicle", "line-not-json")
    try:
        foyer = fx.run_door(root, "arrive", {})
    finally:
        if cleanup is not None:
            cleanup()
    assert not _result_has_error_word(DRAWER_BLOCK)
    print("\nFOYER_WATCHER", _result_has_error_word(foyer))


def test_foyer_still_renders_when_the_count_step_itself_raises(tmp_path: Path):
    from sovereign_stack import arrival_state

    root = _door_root(tmp_path, designate=True)

    def _boom(_chron):
        raise RuntimeError("made-up failure of the count step")

    with patch.object(arrival_state, "collect_protected_drawer", _boom):
        foyer = fx.run_door(root, "arrive", {})
    assert "━━━ LIVE ━━━" in foyer and HEADER not in foyer
    assert "protected_drawer unavailable" in foyer
