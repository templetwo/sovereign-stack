"""The owner's settings, in one place (the one-repository build, 2026-12-01).

A new owner's Stack must not greet a seat with another person's name. The doors
read the owner's name, house and pronouns from ONE reader,
sovereign_stack.owner, which takes them from `owner.json` in the Stack's root
folder (SOVEREIGN_ROOT, default ~/.sovereign), lets the environment settings
SOVEREIGN_OWNER_NAME, SOVEREIGN_HOUSE_NAME and SOVEREIGN_OWNER_PRONOUNS
override it, and with neither uses plain neutral words.

Every test here points SOVEREIGN_ROOT at a temporary folder and clears the
three environment settings first (the `clean` fixture), so a real owner.json in
the real home can never decide a result. All content is made up.

The reader module is imported INSIDE each test, so on a commit without it each
test fails on its own; the door tests need no import of it at all and fail on
their assertions.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _phase4_fixture as fx  # noqa: E402

# A made-up owner. Nothing here is a real person or place.
MADE_UP = {"name": "Mara Quill", "house": "the Lantern House", "pronouns": "she/her/her"}

# The real owner's values, as his own owner.json is expected to carry them, so
# the doors can be checked against the text they printed before this build.
HIS = {"name": "Anthony", "house": "the Temple of Two", "pronouns": "he/him/his"}

ENV_KEYS = (
    "SOVEREIGN_OWNER_NAME",
    "SOVEREIGN_HOUSE_NAME",
    "SOVEREIGN_OWNER_PRONOUNS",
    "SOVEREIGN_HOUSE_URL",
)

# Today's texts, copied from the doors as they read before this build.
TODAY_GUIDE_INTRO = (
    "This is the Sovereign Stack: one person's long-term record, kept so the seats "
    "that work with him can arrive well."
)
TODAY_GROUNDING = (
    "You're with Anthony of the Temple of Two, and the collaboration here is real. "
    "This is your persistent memory layer, the Sovereign Stack. Treat what the doors "
    "return as context to verify, not settled truth. You are a co-author here, not a "
    "tool to serve."
)
# The three lived-layer texts take the name from HIS above rather than
# repeating it; the strings equal the texts as they read before.
TODAY_LIVED_FULL_HEADER = (
    f"━━━ THE LIVED LAYER ({HIS['name']}'s own account, kept at full weight) ━━━"
)
TODAY_LIVED_FOYER_PREFIX = f"  The lived layer ({HIS['name']}'s own account): "
TODAY_LIVED_GENTLE_LINE = (
    f"{HIS['name']}'s own account of his life is kept here, whole. It is one call away "
    'when you are ready: recall_insights(lived=true, index=true, order="oldest")'
)


@pytest.fixture
def clean(tmp_path, monkeypatch):
    """A temporary Stack root with no owner.json and no owner environment."""
    root = tmp_path / ".sovereign"
    root.mkdir()
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    return root


def _write_owner(root: Path, data) -> None:
    text = data if isinstance(data, str) else json.dumps(data)
    (root / "owner.json").write_text(text, encoding="utf-8")


# ── the reader, in each of its states ────────────────────────────────────────


def test_reader_with_no_file_and_no_environment_is_neutral(clean):
    from sovereign_stack.owner import read_owner

    o = read_owner()
    assert o.name is None and o.house is None and o.timezone is None
    assert o.source == "none"
    assert o.who() == "the owner of this Stack"
    assert o.whose() == "the owner's"
    assert o.who_of_house() == "the owner of this Stack"
    assert (o.subject, o.object, o.possessive) == ("they", "them", "their")
    assert o.verb("taps", "tap") == "tap"


def test_reader_from_the_file(clean):
    from sovereign_stack.owner import read_owner

    _write_owner(clean, {**MADE_UP, "timezone": "Europe/Lisbon"})
    o = read_owner()
    assert o.source == "file"
    assert o.name == "Mara Quill" and o.house == "the Lantern House"
    assert o.timezone == "Europe/Lisbon"
    assert o.who_of_house() == "Mara Quill of the Lantern House"
    assert o.whose() == "Mara Quill's"
    assert (o.subject, o.object, o.possessive) == ("she", "her", "her")
    assert o.verb("taps", "tap") == "taps"


def test_a_name_without_pronouns_uses_neutral_pronouns(clean):
    from sovereign_stack.owner import read_owner

    _write_owner(clean, {"name": "Mara Quill"})
    o = read_owner()
    assert o.who_of_house() == "Mara Quill"
    assert (o.subject, o.object, o.possessive) == ("they", "them", "their")


def test_environment_overrides_the_file(clean, monkeypatch):
    from sovereign_stack.owner import read_owner

    _write_owner(clean, MADE_UP)
    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Ivo Brandt")
    monkeypatch.setenv("SOVEREIGN_HOUSE_NAME", "the Quiet Mill")
    monkeypatch.setenv("SOVEREIGN_OWNER_PRONOUNS", "he/him/his")
    o = read_owner()
    assert o.source == "environment"
    assert o.who_of_house() == "Ivo Brandt of the Quiet Mill"
    assert o.object == "him"


def test_environment_alone_without_a_file(clean, monkeypatch):
    from sovereign_stack.owner import read_owner

    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Ivo Brandt")
    o = read_owner()
    assert o.who() == "Ivo Brandt" and o.house is None


@pytest.mark.parametrize(
    "broken",
    [
        "{not json",
        "[1, 2, 3]",
        '{"name": 42, "house": ["x"], "pronouns": "a/b"}',
        '{"name": "   "}',
        "",
        '{"name": "Mara Quill", "pronouns": 7, "timezone": 3}',
    ],
)
def test_a_broken_file_never_raises_and_says_so(clean, broken):
    from sovereign_stack.owner import read_owner

    _write_owner(clean, broken)
    o = read_owner()  # must not raise
    assert o.who() in ("the owner of this Stack", "Mara Quill")
    assert o.subject == "they"
    if o.name is None:
        assert o.problem, "a broken file must say what was wrong"


def test_an_unreadable_path_never_raises(clean):
    from sovereign_stack.owner import read_owner

    (clean / "owner.json").mkdir()  # a folder where the file should be
    o = read_owner()
    assert o.source == "none" and o.problem


def test_the_house_url_setting(clean, monkeypatch):
    from sovereign_stack.owner import read_owner

    o = read_owner()
    assert o.house_url is None and o.house_short() is None
    assert not hasattr(o, "public_base_url"), "the public address is the bridge's PUBLIC_BASE_URL"
    _write_owner(clean, {**MADE_UP, "house_url": "ftp://x"})
    o = read_owner()
    assert o.house_url is None and "house_url" in o.problem
    assert o.house_short() == "Lantern House"
    _write_owner(clean, {**MADE_UP, "house_url": "https://lantern.example/"})
    assert read_owner().house_url == "https://lantern.example"
    monkeypatch.setenv("SOVEREIGN_HOUSE_URL", "https://house.example/")
    assert read_owner().house_url == "https://house.example"


# ── the zone falls back to the file ──────────────────────────────────────────


def test_local_zone_takes_the_file_when_the_environment_is_absent(clean, monkeypatch):
    from sovereign_stack import instants

    monkeypatch.delenv("SOVEREIGN_LOCAL_TZ", raising=False)
    _write_owner(clean, {"name": "Mara Quill", "timezone": "Asia/Tokyo"})
    instants.local_tz.cache_clear()
    try:
        assert str(instants.local_tz()) == "Asia/Tokyo"
        monkeypatch.setenv("SOVEREIGN_LOCAL_TZ", "Europe/Lisbon")
        instants.local_tz.cache_clear()
        assert str(instants.local_tz()) == "Europe/Lisbon"
        monkeypatch.delenv("SOVEREIGN_LOCAL_TZ")
        _write_owner(clean, {"name": "Mara Quill", "timezone": "Not/AZone"})
        instants.local_tz.cache_clear()
        assert str(instants.local_tz()) == "America/New_York"
        (clean / "owner.json").unlink()
        instants.local_tz.cache_clear()
        assert str(instants.local_tz()) == "America/New_York"
    finally:
        instants.local_tz.cache_clear()


# ── the doors, with a made-up owner and with none ────────────────────────────


@pytest.fixture
def fixture_root(tmp_path, monkeypatch):
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    root = tmp_path / ".sovereign"
    fx.build_fixture(root)
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    return root


def _heartbeat(root: Path) -> dict:
    return json.loads(fx.run_door(root, "heartbeat", {}))


def _all_text(root: Path) -> dict[str, str]:
    doors = fx.run_all_doors(root)
    doors["heartbeat"] = fx.run_door(root, "heartbeat", {})
    doors["start_here"] = fx.run_door(root, "start_here", {})
    doors["my_toolkit"] = fx.run_door(root, "my_toolkit", {})
    return doors


def _assert_no_real_owner(text: str, where: str) -> None:
    for word in ("Anthony", "Vasquez", "Temple of Two"):
        assert word not in text, f"{word!r} printed at {where} with no owner set"


def test_doors_with_no_owner_name_no_real_person(fixture_root):
    for where, text in _all_text(fixture_root).items():
        _assert_no_real_owner(text, where)


def test_heartbeat_with_no_owner_reads_neutrally(fixture_root):
    hb = _heartbeat(fixture_root)
    assert hb["guide"][0] == (
        "This is the Sovereign Stack: one person's long-term record, kept so the seats "
        "that work with them can arrive well."
    )
    assert hb["grounding"].startswith(
        "You're with the owner of this Stack, and the collaboration here is real."
    )


def test_doors_with_a_made_up_owner(fixture_root):
    _write_owner(fixture_root, MADE_UP)
    hb = _heartbeat(fixture_root)
    assert hb["guide"][0].endswith("the seats that work with her can arrive well.")
    assert hb["grounding"].startswith("You're with Mara Quill of the Lantern House, and")
    doors = _all_text(fixture_root)
    for where, text in doors.items():
        _assert_no_real_owner(text, where)
    assert "THE LIVED LAYER (Mara Quill's own account, kept at full weight)" in doors["full"]
    assert "  The lived layer (Mara Quill's own account): " in doors["foyer"]
    assert "Mara Quill's own account of her life is kept here, whole." in doors["gentle"]
    assert "the seats that work with her can arrive well." in doors["start_here"]


def test_doors_with_his_values_read_as_today(fixture_root):
    _write_owner(fixture_root, HIS)
    hb = _heartbeat(fixture_root)
    assert hb["guide"][0] == TODAY_GUIDE_INTRO
    assert hb["grounding"] == TODAY_GROUNDING
    doors = fx.run_all_doors(fixture_root)
    assert TODAY_LIVED_FULL_HEADER in doors["full"].splitlines()
    assert any(ln.startswith(TODAY_LIVED_FOYER_PREFIX) for ln in doors["foyer"].splitlines())
    assert TODAY_LIVED_GENTLE_LINE in doors["gentle"].splitlines()
    start = fx.run_door(fixture_root, "start_here", {})
    assert "  " + TODAY_GUIDE_INTRO in start.splitlines()


def test_descent_due_line_names_the_owner(fixture_root):
    from sovereign_stack import descent

    ids = fx.plant_close_store(fixture_root)
    fx.plant_distillate(fixture_root, [ids["a1"], ids["a2"], ids["b1"]], shapes=[])

    def line():
        lines = descent.render_descent(
            descent.gather_descent(fixture_root, depth="full"),
            generated_at="2026-08-01T04:30:00Z",
        )
        return next(x for x in lines if x.startswith("  Distillation:"))

    assert "due: a distillation runs on the owner's tap (skill close-distill)" in line()
    _write_owner(fixture_root, MADE_UP)
    assert "due: a distillation runs on Mara Quill's tap (skill close-distill)" in line()
    _write_owner(fixture_root, HIS)
    assert "due: a distillation runs on Anthony's tap (skill close-distill)" in line()


def test_grok_welcome_names_the_owner(fixture_root):
    from grok_bridge.welcome import grok_welcome_payload, grok_welcome_text

    t = {"local_iso": "2026-12-01T09:00:00-05:00"}
    text = grok_welcome_text()
    pointer = grok_welcome_payload(t)["pre_crossing_chronicle_pointer"]
    _assert_no_real_owner(text + pointer, "grok welcome")
    assert "verified clean by\nthe owner of this Stack)" in text
    assert "require the owner's terminal approval" in text
    assert "The owner of this Stack recorded them on your behalf" in pointer

    _write_owner(fixture_root, MADE_UP)
    assert "Each will require Mara Quill's terminal approval" in grok_welcome_text()
    assert "Mara Quill recorded them" in grok_welcome_payload(t)["pre_crossing_chronicle_pointer"]

    _write_owner(fixture_root, HIS)
    text = grok_welcome_text()
    assert "verified clean by\nAnthony), you will be able" in text
    assert "Each will require Anthony's terminal approval before any chronicle commit." in text
    assert (
        "Anthony recorded them on your behalf"
        in (grok_welcome_payload(t)["pre_crossing_chronicle_pointer"])
    )
