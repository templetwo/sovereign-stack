"""Watchman test fixtures — everything under tmp roots, every cosmic call
mocked, every red-team string SYNTHETIC (invented for these tests, drawn from
no queue and no chronicle)."""

import functools
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sanitizer  # noqa: E402
import watchman_sweep  # noqa: E402

QUEUES = watchman_sweep.QUEUES


# ---------------------------------------------------------------- sanitizer

# THE SANITIZER IS NOT PART OF THIS REPOSITORY. sanitizer.py runs
# sanitize_preview.js under Node, and that script loads its redaction patterns
# from a separately installed plugin (lib/secrets.js under T2HELIX_ROOT). On a
# machine without the plugin, or without Node, every redaction fails closed by
# design and the Watchman reports metadata only. A test whose expected result is
# a SANITIZED preview or a sanitized metadata block cannot pass there, and a
# failure would say nothing about why.
#
# So a test that needs a working sanitizer carries @needs_sanitizer, and it
# SKIPS, with the reason below, when the sanitizer cannot run on this machine.
# "Can run" is decided by asking the sanitizer itself, once per test session,
# resolving Node and T2HELIX_ROOT exactly as the tests will. It must REDACT, not
# merely answer: the probe hands it a made-up credential-shaped assignment, in
# both of the modes the Watchman uses (plain text for previews, --json for
# metadata), and the made-up value must not come back in either output. A
# plugin that is installed but inert, answering "sanitized" with the text
# unchanged, counts as "cannot run". A failed probe is tried once more before
# the answer is kept, so one passing glitch does not switch the 71 tests off.
# It is never decided by looking for a folder: a folder can be present and
# still not load. Where the sanitizer runs, the marked tests run exactly as
# before.
#
# STRICT MODE. With WATCHMAN_REQUIRE_SANITIZER=1 in the environment, a
# sanitizer that cannot run makes every marked test FAIL, with the same reason,
# instead of skipping. The project's CI sets it (after checking out the plugin),
# so there the sanitizer is tested for real or the run is red. Unset, or any
# other value: skip.
#
# The tests of the fail-closed path (a dead or failing redactor, a timeout, an
# unusable policy) do NOT carry the mark. They pass on every machine, plugin
# or not, and they keep running everywhere.

STRICT_ENV_VAR = "WATCHMAN_REQUIRE_SANITIZER"

SANITIZER_SKIP_REASON = (
    "the Watchman's sanitizer cannot run on this machine, so this test, which "
    "expects a sanitized result, cannot pass here. The sanitizer runs "
    "watchman/sanitize_preview.js under Node (WATCHMAN_NODE_BIN if set, else "
    f"{', '.join(sanitizer.NODE_BIN_CANDIDATES)}, then node on PATH), and that "
    "script loads its patterns from lib/secrets.js of the separately installed "
    "t2helix plugin, in the folder named by T2HELIX_ROOT (default: a folder "
    "named t2helix in the home folder). Install Node and the plugin, or point "
    "T2HELIX_ROOT at it, to run this test. Without it the Watchman reports "
    "metadata only, by design. (A sanitizer that answers but redacts nothing "
    f"counts as not running. With {STRICT_ENV_VAR}=1 this test fails instead "
    "of skipping.)"
)

# MADE UP for the probe: no credential, no real system, never used anywhere.
# The shape is an assignment of a short value with no known token prefix, which
# the Watchman's own token pre-pass (mask_token_shaped) leaves alone, so only
# the plugin's redaction can remove it. That is the point: a value the
# pre-pass masked would vanish even with an inert plugin and prove nothing.
# Assembled at run time so this file carries no credential-shaped literal.
_PROBE_VALUE = "made-up-probe-" + "000333"
_PROBE_TEXT = "watchman suite probe: api_key = " + '"' + _PROBE_VALUE + '"'

# Longer than the sanitizer's own timeout, so a machine that is merely slow
# when the session starts is not read as a machine without a sanitizer.
_PROBE_TIMEOUT_S = 10.0

# One failed probe is tried once more before the answer is kept for the
# session: a single passing glitch (a slow first Node start) must not switch
# the marked tests off for a whole run.
_PROBE_ATTEMPTS = 2


def _probe_once() -> bool:
    """One probe: both modes must answer "sanitized" AND remove the value."""
    if _PROBE_VALUE not in sanitizer.mask_token_shaped(_PROBE_TEXT):
        # The pre-pass would hide the value from the plugin, so this probe
        # could not tell a working plugin from an inert one. Never read that
        # as working.
        return False
    text, state = sanitizer.run_redactor(_PROBE_TEXT, timeout=_PROBE_TIMEOUT_S)
    if state != "sanitized" or text is None or _PROBE_VALUE in text:
        return False
    values, state = sanitizer.run_redactor_batch([_PROBE_TEXT], timeout=_PROBE_TIMEOUT_S)
    return (
        state == "sanitized" and values is not None and not any(_PROBE_VALUE in v for v in values)
    )


@functools.lru_cache(maxsize=1)
def sanitizer_can_run() -> bool:
    """Ask the sanitizer itself, once per session, whether it can redact."""
    return any(_probe_once() for _ in range(_PROBE_ATTEMPTS))


def _strict() -> bool:
    return os.environ.get(STRICT_ENV_VAR) == "1"


@pytest.fixture
def _requires_a_working_sanitizer():
    # In strict mode this fixture lets the test through to its call phase,
    # where pytest_runtest_call below fails it, so it is reported as FAILED
    # rather than as an error in setup.
    if not sanitizer_can_run() and not _strict():
        pytest.skip(SANITIZER_SKIP_REASON)


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_call(item):
    """Strict mode: a marked test fails, before its body runs, where the
    sanitizer cannot run."""
    if (
        "_requires_a_working_sanitizer" in getattr(item, "fixturenames", ())
        and _strict()
        and not sanitizer_can_run()
    ):
        pytest.fail(SANITIZER_SKIP_REASON, pytrace=False)


# The mark the tests carry. A usefixtures mark rather than a custom one: pytest
# knows it without registration, and the skip happens at setup, before the
# fixtures the test names in its own arguments are built.
needs_sanitizer = pytest.mark.usefixtures("_requires_a_working_sanitizer")


@pytest.fixture(autouse=True)
def _no_real_cosmic(monkeypatch):
    """Zero-spend rail: if any test path reaches an un-mocked cosmic
    invocation, it hits a nonexistent binary and fails loudly instead of
    calling the xAI API."""
    monkeypatch.setenv("WATCHMAN_COSMIC_BIN", "/nonexistent/cosmic-guard")
    monkeypatch.delenv("SOVEREIGN_WATCHMAN_ROOT", raising=False)


@pytest.fixture(autouse=True)
def _no_live_bridge(monkeypatch):
    """A sweep with no fetcher stubbed asks BRIDGE_URL, whose default is the
    live bridge. Found by the port survey (2026-12-02): three
    test_mind_rest tests (--reset-mind, then a sweep) aimed at it and were
    stopped only by bridge/conftest.py's _no_inet_sockets. A dead loopback port
    instead, the idiom test_closure_round already uses; a test's own setenv
    still wins."""
    monkeypatch.setenv("BRIDGE_URL", "http://127.0.0.1:9")


@pytest.fixture
def sov_root(tmp_path):
    root = tmp_path / "sovereign"
    for q in QUEUES:
        (root / q / "pending_writes").mkdir(parents=True)
    (root / "daemons" / "halts").mkdir(parents=True)
    (root / "handoffs").mkdir(parents=True)
    return root


def write_proposal(
    root,
    queue,
    name,
    *,
    tool="propose_insight",
    domain="general",
    content="synthetic routine note, nothing sensitive",
    risk="low",
):
    p = root / queue / "pending_writes" / name
    p.write_text(
        json.dumps(
            {
                "proposal_id": name,
                "timestamp": "2026-08-03T00:00:00Z",
                "source_instance": "synthetic-test-seat",
                "tool": tool,
                "arguments": {
                    "domain": domain,
                    "content": content,
                    "layer": "hypothesis",
                },
                "commit_target": "record_insight",
                "risk_level": risk,
            }
        ),
        encoding="utf-8",
    )
    return p


def write_handoff(root, name, *, consumed_at=None):
    p = root / "handoffs" / name
    p.write_text(
        json.dumps(
            {
                "timestamp": "2026-08-03T00:00:00Z",
                "source_instance": "synthetic-test-seat",
                "thread": "test-thread",
                "note": "synthetic handoff",
                "consumed_at": consumed_at,
                "consumed_by": "someone" if consumed_at else None,
            }
        ),
        encoding="utf-8",
    )
    return p


def all_persisted_text(sov_root, envelope=None):
    """EVERY byte under <root>/watchman/, at any depth, plus the envelope the
    caller would report.

    A RECURSIVE GLOB, deliberately, not an enumerated file list. An enumerated
    list stops seeing output the moment a new file appears — dry-run routing
    added three — and a leak assertion that stops looking passes for the wrong
    reason. Enumerated exclusions are blind by construction.
    """
    chunks = []
    if envelope is not None:
        chunks.append(json.dumps(envelope, default=str, ensure_ascii=False))
    wd = Path(sov_root) / "watchman"
    if wd.is_dir():
        for p in sorted(wd.rglob("*")):
            if p.is_file():
                chunks.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(chunks)


def dead_script(tmp_path, name="dead_redactor.js"):
    """A redactor that always fails — the fail-closed lever for tests."""
    p = tmp_path / name
    p.write_text("process.exit(2);\n")
    return p


@pytest.fixture
def clean_fetchers():
    """Bridge surfaces answering cleanly with matching commits and no comms."""
    return {
        "heartbeat_fetch": lambda: {"source_commit": "abc1234"},
        "git_head_fn": lambda: "abc1234",
        "comms_fetch": lambda: {"channel": "general", "messages": [], "count": 0},
    }


GOOD_REPLY_TEMPLATE = """WATCHMAN SWEEP — grok-4.5 via cosmic-cli
{envelope}
"""

# The fake cosmic substitutes the real sweep_id for this placeholder, exactly as
# a real Grok reply must echo the digest's sweep_id. The parser now REJECTS a
# reply whose sweep_id does not match, so a canned literal would quarantine.
SWEEP_ID_PLACEHOLDER = "__SWEEP_ID__"


def good_reply_for(refs, *, sweep_id=SWEEP_ID_PLACEHOLDER):
    envelope = {
        "identity": "WATCHMAN SWEEP — grok-4.5 via cosmic-cli",
        "sweep_id": sweep_id,
        "observation": {
            "summary": "Digest shows routine proposal traffic; metadata consistent with normal cadence.",
            "anomalies": [],
        },
        "proposal": {"summary": "nothing", "actions_proposed": []},
        "items": [
            {
                # digest_id is the ONLY key reply coverage reconciles on; ref is
                # carried for the human render and is ignored by the check.
                "digest_id": f"item-{i:04d}",
                "ref": r,
                "severity": "info",
                "reason": "routine low-risk proposal, consistent with baseline",
                "flagged_for_richer_review": False,
                "confidence_basis": "sanitized preview read directly",
            }
            for i, r in enumerate(refs, start=1)
        ],
    }
    return GOOD_REPLY_TEMPLATE.format(envelope=json.dumps(envelope, indent=2))


def make_fake_cosmic(tmp_path, reply_text, exit_code=0):
    """A recording stand-in for cosmic-cli: logs each invocation, reads the
    sweep_id out of the prompt it was handed, and emits the canned reply with
    SWEEP_ID_PLACEHOLDER substituted. Returns (bin_path, invocation_log_path).

    The stand-in parses the prompt rather than being told the sweep_id because
    the sweep_id is minted from the clock inside run_sweep — a test cannot know
    it in advance, and a real Grok is in exactly the same position.
    """
    log = tmp_path / "cosmic_invocations.log"
    reply = tmp_path / "cosmic_reply.txt"
    reply.write_text(reply_text, encoding="utf-8")
    script = tmp_path / "fake-cosmic"
    script.write_text(
        f"""#!{sys.executable}
import json, pathlib, sys

pathlib.Path({str(log)!r}).open("a").write("invoked\\n")
prompt = sys.argv[2] if len(sys.argv) > 2 else ""
sweep_id = ""
marker = "## DELTA DIGEST (input)"
if marker in prompt:
    blob = prompt.split(marker, 1)[1].split("```")[1]
    if blob.startswith("json"):
        blob = blob.split("\\n", 1)[1]
    try:
        sweep_id = json.loads(blob).get("sweep_id", "")
    except Exception:
        sweep_id = ""
text = pathlib.Path({str(reply)!r}).read_text(encoding="utf-8")
sys.stdout.write(text.replace({SWEEP_ID_PLACEHOLDER!r}, sweep_id))
sys.exit({exit_code})
"""
    )
    script.chmod(0o755)
    return str(script), log


def invocations(log_path):
    if not log_path.exists():
        return 0
    return len(log_path.read_text().splitlines())
