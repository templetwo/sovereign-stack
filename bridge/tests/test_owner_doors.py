"""The owner's name at the bridge's two knocks (the one-repository build,
2026-12-01): GET /api/heartbeat and GET /api/discover take the owner's name,
house and pronouns from the Stack's one reader (sovereign_stack.owner), never
from text written into the bridge.

Hermetic like tests/test_runway_knock.py: the clock is held, the heartbeat's
measured subsystems are stubbed, the upstream tool call is a fake. Every test
points SOVEREIGN_ROOT at a temporary folder and clears the owner environment,
so a real owner.json can never decide a result. All content is made up, except
the owner's own values, used to show the text reads as it read before.
"""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import bridge  # noqa: E402
from test_stack_time_routes import HELD, _HeldDatetime  # noqa: E402

ENV_KEYS = ("SOVEREIGN_OWNER_NAME", "SOVEREIGN_HOUSE_NAME", "SOVEREIGN_OWNER_PRONOUNS")
MADE_UP = {"name": "Mara Quill", "house": "the Lantern House", "pronouns": "she/her/her"}
HIS = {"name": "Anthony", "house": "the Temple of Two", "pronouns": "he/him/his"}

# Today's texts, as the bridge printed them before this build.
TODAY_IF_NO_TOKEN = (
    "POST /api/arrival/request — consent-gated arrival: you get a human "
    "code, Anthony's phone gets the same code, he taps approve, your "
    "poll returns a short-lived scoped token. See /api/discover."
)
TODAY_NOTE_HEAD = (
    "The Door That Asks: you get a code, Anthony's phone gets the same code, he taps, "
    "your next poll of GET /api/arrival/poll/{arrival_request_id} returns a scoped "
    "session token exactly once. "
)
TODAY_MEANS = (
    "proposals you filed that Anthony has not ratified. They are preserved, "
    "not lost, and not rejected. Nothing you do makes them land faster — "
    "ratification is his gate."
)
TODAY_INTRO = (
    "This is the Sovereign Stack: one person's long-term record, kept so the seats "
    "that work with him can arrive well."
)


@pytest.fixture(autouse=True)
def _held(monkeypatch, tmp_path):
    from sovereign_stack import instants
    from sovereign_stack import stack_time as stack_clock

    root = tmp_path / ".sovereign"
    root.mkdir()
    monkeypatch.setenv("SOVEREIGN_ROOT", str(root))
    for k in ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.delenv(instants.LOCAL_TZ_ENV, raising=False)
    instants.local_tz.cache_clear()
    monkeypatch.setattr(bridge, "datetime", _HeldDatetime)
    monkeypatch.setattr(stack_clock, "read_clock", lambda: HELD)

    async def inventory():
        return {"count": 3, "names": ["arrive", "start_here", "my_toolkit"]}

    async def signals():
        return {"stubbed": True}

    monkeypatch.setattr(bridge, "get_tool_inventory", inventory)
    monkeypatch.setattr(bridge, "_measure_aperture", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(bridge, "_measure_gate", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(bridge, "_measure_attribution", lambda now: {"status": "stubbed"})
    monkeypatch.setattr(bridge, "_measure_signals", signals)
    monkeypatch.setattr(bridge, "CLOCK_PROBE", {})
    yield root
    instants.local_tz.cache_clear()


def _write_owner(root: Path, data: dict) -> None:
    (root / "owner.json").write_text(json.dumps(data), encoding="utf-8")


def _knocks():
    client = TestClient(bridge.app)
    hb = client.get("/api/heartbeat").json()
    disc = client.get("/api/discover").json()
    return hb, disc


def _gate_means():
    gate = {"substrates": {"grok": {"status": "measured", "by_status": {"pending": 2}}}}
    caller = {"identified": True, "substrate": "grok"}
    return bridge._gate_guidance(caller, gate)["means"]


def test_with_no_owner_no_real_name_and_neutral_words(_held):
    hb, disc = _knocks()
    text = json.dumps(hb) + json.dumps(disc) + _gate_means()
    assert "Anthony" not in text
    assert hb["guide"][0].endswith("the seats that work with them can arrive well.")
    assert hb["next"]["if_no_token"] == (
        "POST /api/arrival/request — consent-gated arrival: you get a human "
        "code, the owner's phone gets the same code, they tap approve, your "
        "poll returns a short-lived scoped token. See /api/discover."
    )
    note = disc["endpoints"]["arrival_request"]["note"]
    assert note.startswith(
        "The Door That Asks: you get a code, the owner's phone gets the same code, they tap, "
    )
    assert "of their decision:" in note
    assert _gate_means().startswith(
        "proposals you filed that the owner of this Stack has not ratified."
    )
    assert _gate_means().endswith("ratification is their gate.")


def test_with_a_made_up_owner(_held):
    _write_owner(_held, MADE_UP)
    hb, disc = _knocks()
    assert "Anthony" not in json.dumps(hb) + json.dumps(disc)
    assert hb["guide"][0].endswith("the seats that work with her can arrive well.")
    assert "Mara Quill's phone gets the same code, she taps approve" in hb["next"]["if_no_token"]
    note = disc["endpoints"]["arrival_request"]["note"]
    assert "Mara Quill's phone gets the same code, she taps, " in note
    assert "of her decision:" in note
    assert _gate_means().startswith("proposals you filed that Mara Quill has not ratified.")
    assert _gate_means().endswith("ratification is her gate.")
    assert "Phone gate: Mara Quill's one tap approves" in (
        disc["endpoints"]["arrival_request"]["body"]["owner_pubkey"]
    )


def test_with_his_values_the_knocks_read_as_today(_held):
    _write_owner(_held, HIS)
    hb, disc = _knocks()
    assert hb["guide"][0] == TODAY_INTRO
    assert disc["guide"][0] == TODAY_INTRO
    assert hb["next"]["if_no_token"] == TODAY_IF_NO_TOKEN
    note = disc["endpoints"]["arrival_request"]["note"]
    assert note.startswith(TODAY_NOTE_HEAD)
    assert "of his decision: an approval not polled in that time expires" in note
    assert _gate_means() == TODAY_MEANS
    assert disc["endpoints"]["arrival_request"]["body"]["owner_pubkey"].endswith(
        "is not. Phone gate: Anthony's one tap approves the pass and this key together."
    )


def test_the_environment_overrides_the_file(_held, monkeypatch):
    _write_owner(_held, HIS)
    monkeypatch.setenv("SOVEREIGN_OWNER_NAME", "Mara Quill")
    monkeypatch.setenv("SOVEREIGN_OWNER_PRONOUNS", "she/her/her")
    hb, _ = _knocks()
    assert "Mara Quill's phone gets the same code, she taps approve" in hb["next"]["if_no_token"]


# ── /api/discover's lineage and base_url (review fix J5, 2026-12-01) ─────────
# lineage comes from the owner's settings (house, house_url); base_url from
# the bridge's own PUBLIC_BASE_URL, never from the request.

TODAY_LINEAGE = (
    "See https://github.com/templetwo for the broader Temple of Two work, or POST "
    "/api/call tool=recall_insights with query='lineage' for project-internal history."
)
HIS_OWNER_JSON = {**HIS, "house_url": "https://github.com/templetwo"}
HIS_PUBLIC_BASE_URL = "https://stack.templetwo.com"


@pytest.fixture
def no_public_address(monkeypatch):
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.delenv("SOVEREIGN_HOUSE_URL", raising=False)


def test_discover_with_no_owner_names_no_house_and_no_address_of_his(_held, no_public_address):
    _, disc = _knocks()
    text = json.dumps(disc)
    for word in ("Temple of Two", "templetwo", "thetempleoftwo", "Anthony"):
        assert word not in text, f"{word!r} in /api/discover with no owner set"
    assert disc["lineage"] == (
        "POST /api/call tool=recall_insights with query='lineage' for project-internal history."
    )
    assert disc["base_url"] is None
    assert "PUBLIC_BASE_URL" in disc["base_url_note"]


def test_discover_never_echoes_the_request_host(_held, no_public_address):
    client = TestClient(bridge.app)
    for headers in (
        {"Host": "evil-host.example"},
        {"Host": "evil-host.example", "X-Forwarded-Host": "evil-fwd.example"},
    ):
        text = client.get("/api/discover", headers=headers).text
        assert "evil-host" not in text and "evil-fwd" not in text
        hb = client.get("/api/heartbeat", headers=headers).text
        assert "evil-host" not in hb and "evil-fwd" not in hb


def test_discover_with_a_made_up_owner_and_address(_held, no_public_address, monkeypatch):
    _write_owner(_held, {**MADE_UP, "house_url": "https://lantern.example/work"})
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://stack.lantern.example/")
    _, disc = _knocks()
    assert disc["base_url"] == "https://stack.lantern.example"
    assert "base_url_note" not in disc
    assert disc["lineage"] == (
        "See https://lantern.example/work for the broader Lantern House work, or POST "
        "/api/call tool=recall_insights with query='lineage' for project-internal history."
    )
    assert "templetwo" not in json.dumps(disc)


def test_discover_with_his_values_reads_as_today(_held, no_public_address, monkeypatch):
    _write_owner(_held, HIS_OWNER_JSON)
    monkeypatch.setenv("PUBLIC_BASE_URL", HIS_PUBLIC_BASE_URL)
    _, disc = _knocks()
    assert disc["lineage"] == TODAY_LINEAGE
    assert disc["base_url"] == "https://stack.templetwo.com"
    assert "base_url_note" not in disc


def test_house_url_has_an_environment_override(_held, no_public_address, monkeypatch):
    monkeypatch.setenv("SOVEREIGN_HOUSE_NAME", "the Quiet Mill")
    monkeypatch.setenv("SOVEREIGN_HOUSE_URL", "https://mill.example")
    _, disc = _knocks()
    assert disc["lineage"].startswith("See https://mill.example for the broader Quiet Mill work,")
