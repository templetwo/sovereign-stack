"""The watchman's directive names the owner from the owner's settings (R25 A).

The directive used to carry the first owner's name in two places (the phone
line and the escalation ceiling). Since 2026-12-02 those two places are filled
in when the watchman loads the file, from the Stack's one owner reader
(sovereign_stack.owner, through spool_writer._owner_words). The line that
records the owner's original assignment of the post stays as written: it is
history, not an address.

Every owner here is made up; the bridge conftest keeps the real settings out.
"""

import json

import watchman_sweep

HISTORY_MARK = "assigned to cosmic-cli/Grok"


def _raw():
    return watchman_sweep.DIRECTIVE_PATH.read_text(encoding="utf-8")


def _history_line(text):
    lines = [ln for ln in text.splitlines() if HISTORY_MARK in ln]
    assert len(lines) == 1, lines
    return lines[0]


def _loaded():
    prompt = watchman_sweep.build_prompt({"items": []})
    head, sep, _ = prompt.partition("\n\n## DELTA DIGEST (input)")
    assert sep, "build_prompt no longer appends the digest heading"
    return head


def test_made_up_owner_is_named_in_both_places(monkeypatch):
    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
    monkeypatch.setenv("SOVEREIGN_OWNER_PRONOUNS", "she/her/her")
    text = _loaded()
    assert "You never text Mara Quill. Her phone is an HQ-and-her channel only." in " ".join(
        text.split()
    )
    assert "no direct channel to Mara Quill." in " ".join(text.split())


def test_no_owner_set_names_nobody():
    text = " ".join(_loaded().split())
    assert "You never text the owner of this Stack. Their phone is an HQ-and-them channel" in text
    assert "no direct channel to the owner of this Stack." in text


def test_the_history_line_is_unchanged_and_no_marker_survives(monkeypatch):
    raw_history = _history_line(_raw())
    assert _history_line(_loaded()) == raw_history
    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
    loaded = _loaded()
    assert _history_line(loaded) == raw_history
    assert "<<" not in loaded and ">>" not in loaded


def test_the_file_itself_names_the_owner_only_in_the_history_line():
    """The two addresses are markers in the file; only the history line is
    left as the original words."""
    raw = _raw()
    history = _history_line(raw)
    rest = raw.replace(history, "")
    assert raw.count("<<OWNER_WHO>>") == 2
    # Whatever the history line names, the rest of the file names no one by
    # that word: take the word before "assigned" as the name it records.
    recorded = history.split(HISTORY_MARK)[0].split()[-1]
    assert recorded not in rest
    # The digest still follows the directive, unchanged in form.
    prompt = watchman_sweep.build_prompt({"k": 1})
    assert prompt.endswith("```json\n" + json.dumps({"k": 1}, indent=2) + "\n```\n")
