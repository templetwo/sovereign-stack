"""The guard's text layer reads every run of whitespace as one space, on both
sides, and redacts the hit at its span in the ORIGINAL text (round 1 of the
LM Studio door, 2026-12-11). The shared guard serves the Gemini door too.
"""

from __future__ import annotations

import pytest

from sovereign_stack import protected_guard as guard

BODY = "Designated line one.\nLine two is short.\nCANARY-WS-12345 canary\nLine four short."
MARK = guard.WITHHELD_MARK


def redact(text, bodies=(BODY,)):
    out, n = guard.redact_protected_text(text, tuple(bodies))
    return out, n


@pytest.mark.parametrize(
    "reshaped",
    [
        BODY.replace("\n", " "),
        BODY.replace("\n", "  \t "),
        BODY.replace("\n", "\r\n"),
        BODY.replace("\n", "\n    "),
        BODY.replace("\n", " "),
        BODY.replace("\n", "\n\n\n"),
    ],
)
def test_a_reflowed_body_is_redacted_whole_and_nothing_around_it(reshaped):
    out, n = redact(f"before {reshaped} after")
    assert n == 1
    assert out == f"before {MARK} after"


def test_the_raw_body_is_still_redacted_as_before():
    out, n = redact(f"x {BODY} y")
    assert (out, n) == (f"x {MARK} y", 1)


def test_a_window_of_a_reflowed_long_body_is_redacted():
    long_body = "\n".join(f"Line number {i} of a long dummy body" for i in range(12))
    flat = long_body.replace("\n", " ")
    text = "head " + flat[60:140].strip() + " tail"
    out, n = redact(text, (long_body,))
    assert n == 1 and "Line number" not in out.replace(MARK, "")
    # a window ends where the body's text does, a space included: the space
    # before "tail" is part of the matched span
    assert out.startswith("head " + MARK) and out.endswith("tail")


def test_ordinary_text_is_untouched_and_unmatched_whitespace_survives():
    text = "An ordinary   reply\nwith\tmixed whitespace and the word canary."
    assert redact(text) == (text, 0)


def test_a_body_that_collapses_below_the_minimum_is_matched_raw_only():
    body = "a\n\n\n\n\n\n\n\nb"  # 10 raw characters, "a b" collapsed
    out, n = redact("an a b here", (body,))
    assert (out, n) == ("an a b here", 0)
    out, n = redact(f"raw {body} raw", (body,))
    assert n == 1


def test_spans_in_a_text_with_many_runs_map_back_exactly():
    reshaped = BODY.replace("\n", "   \n\t")
    text = "a   b\n\nc " + reshaped + "\n\n\nz   z"
    out, n = redact(text)
    assert n == 1
    assert out == "a   b\n\nc " + MARK + "\n\n\nz   z"


def test_two_hits_are_two_marks():
    out, n = redact(f"{BODY.replace(chr(10), ' ')} and again {BODY.replace(chr(10), chr(9))}")
    assert n == 2 and out.count(MARK) == 2
