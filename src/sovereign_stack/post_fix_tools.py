"""
Post-fix verification — drift watches for fixes that look clean.

The core insight from the 2026-04-23 503 hunt: a fix can pass immediate
verification and still drift minutes later because the signal we checked was
the wrong one (origin health vs. edge health; load-balancer drift vs. daemon
state). A `post_fix_verify` call captures a named baseline of the fix-relevant
surface, then re-samples at a schedule that matches how drift actually
manifests — short-early-then-spaced. Drift emits a Nape honk so it flows
through the existing critique channel instead of inventing a new alert path.

Storage layout under SOVEREIGN_ROOT/post_fix/:
  watches/<watch_id>.json          — active watches
  watches/archive/<watch_id>.json  — completed / cancelled watches
  events.jsonl                      — append-only audit trail

Watch lifecycle:
  active → completed_clean         (all scheduled samples ran with no drift)
  active → drift_detected          (at least one sample diverged from baseline)
  active → cancelled               (operator intent)

Probe types (extensible):
  http        — urlopen + status check, optional N-sample success_rate_min
  command     — subprocess, check exit_code / stdout_contains / stdout_regex
  file_hash   — sha256 of a file, compared against baseline hash

The module is self-contained: it neither blocks on long probes nor spawns
threads. Scheduling is external (see scripts/sovereign-watch-tick). Call
take_sample(watch_id) once per due offset; it runs the earliest due sample,
records the result, and closes the watch when all offsets have been sampled.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from mcp.types import TextContent, Tool

from .atomic_io import replace_file_atomically
from .instants import stamp_key

# =============================================================================
# PATHS & CONSTANTS
# =============================================================================


def _root() -> Path:
    """Resolve SOVEREIGN_ROOT at call time so tests can monkeypatch it."""
    return Path(os.environ.get("SOVEREIGN_ROOT", str(Path.home() / ".sovereign")))


# =============================================================================
# PROBE CAPABILITY GATE  (red-team F-02, 2026-08-10 — fail CLOSED)
# =============================================================================
#
# WHAT WAS WRONG. `post_fix_verify` sat in BASE_TOOLS on the Claude bridge —
# no step-up — while accepting caller-supplied probe dicts that this module
# turned into (a) arbitrary outbound HTTP via urlopen and (b) arbitrary process
# execution via subprocess.run. Native /sse has no tiering at all, so a single
# bearer reached the same surface. One leaked token was remote code execution
# as the stack user. This house has rotated that bearer three times, twice
# after real exposure, so "the token will not leak" is not a control.
#
# THE CORRECTION THE ORIGINAL SAFETY NOTE GOT WRONG. The old comment framed
# shell=False as the safe path and shell=True as the surface a caller "owns".
# That is not the boundary. shell=False still runs shlex.split(cmd) through
# subprocess.run, which executes whatever binary the string names. shell only
# decides whether METACHARACTERS are interpreted; it never decided whether a
# command runs. The command probe is the RCE surface in both branches, so the
# gate is on the probe type, not on the shell flag.
#
# THE MODEL. Both dangerous probe types are DENIED unless the operator opts in
# through the process environment, which a remote caller cannot set. A denied
# probe returns a structured refusal with a reason — it does not raise, so one
# hostile probe cannot break an otherwise legitimate watch, and it never
# reports ok/clean for something it refused to run (no fail-open).
#
# Opt-ins (local operator, deliberately env-only — there is no tool argument
# that turns these on):
#   POST_FIX_ALLOW_COMMAND=1      enable command probes at all
#   POST_FIX_ALLOW_SHELL=1        additionally permit shell=True (implies the above)
#   POST_FIX_HTTP_ALLOW=host,host extend the HTTP allowlist beyond loopback
#
# Default HTTP reach is loopback only: the tool's real job is verifying that a
# service on THIS box came back healthy, which never requires reaching out.

_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _command_probes_allowed() -> bool:
    return _env_flag("POST_FIX_ALLOW_COMMAND") or _env_flag("POST_FIX_ALLOW_SHELL")


def _shell_allowed() -> bool:
    return _env_flag("POST_FIX_ALLOW_SHELL")


def _http_allowlist() -> frozenset[str]:
    extra = os.environ.get("POST_FIX_HTTP_ALLOW", "")
    hosts = {h.strip().lower() for h in extra.split(",") if h.strip()}
    return frozenset(_LOOPBACK_HOSTS | hosts)


def _refused(probe_type: str, reason: str, **extra: Any) -> dict[str, Any]:
    """A refusal is a RESULT, not an exception, and never counts as ok.

    Callers treat a missing "ok" as not-ok; `refused` is carried explicitly so
    a watch's coverage is legible rather than silently thinner than it looks.
    """
    return {
        "type": probe_type,
        "ok": False,
        "refused": True,
        "reason": reason,
        "remediation": (
            "This probe class is disabled by default because post_fix_verify is "
            "reachable by remote authenticated sessions. Enable it in the stack "
            "process environment on the host that owns the fix, or run the check "
            "from a local shell instead."
        ),
        **extra,
    }


def _http_host_permitted(url: str) -> tuple[bool, str]:
    """Allow only loopback (plus explicit opt-ins). Fails closed on unparsable input."""
    from urllib.parse import urlparse

    try:
        parsed = urlparse(url)
    except Exception as exc:  # pragma: no cover - urlparse is total in practice
        return False, f"url could not be parsed: {exc}"
    scheme = (parsed.scheme or "").lower()
    if scheme not in {"http", "https"}:
        return False, f"scheme {scheme!r} is not permitted (http/https only)"
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "url has no host"
    if host in _http_allowlist():
        return True, ""
    return False, (
        f"host {host!r} is not in the HTTP probe allowlist "
        f"(default: loopback only; extend with POST_FIX_HTTP_ALLOW)"
    )


def _post_fix_root() -> Path:
    return _root() / "post_fix"


def _watches_dir() -> Path:
    return _post_fix_root() / "watches"


def _archive_dir() -> Path:
    return _watches_dir() / "archive"


def _events_path() -> Path:
    return _post_fix_root() / "events.jsonl"


# Default re-sample schedule in minutes from baseline.
# Short-early-then-spaced: catch fast regressions (LB drift, cert flap) in the
# first 5-30 min, and catch slow ones (cache invalidation, scheduled jobs) over
# the 24h window. These offsets are overridable per watch.
DEFAULT_SCHEDULE = [5, 30, 120, 1440]

# Probe execution bounds.
HTTP_DEFAULT_TIMEOUT = 5
HTTP_DEFAULT_SAMPLES = 1
HTTP_SAMPLE_SPACING_SEC = (
    0.2  # Small gap so N-sample bursts don't saturate a single connection pool.
)
COMMAND_DEFAULT_TIMEOUT = 30

# Nape pattern name emitted on drift. Registered in nape_daemon.PATTERN_LEVELS.
NAPE_PATTERN_DRIFT = "post_fix_drift"


# =============================================================================
# TIME HELPERS
# =============================================================================


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(s: str) -> datetime:
    # Strip a trailing Z if present; datetime.fromisoformat doesn't accept it pre-3.11.
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


# =============================================================================
# STORAGE
# =============================================================================


def _ensure_dirs() -> None:
    _watches_dir().mkdir(parents=True, exist_ok=True)
    _archive_dir().mkdir(parents=True, exist_ok=True)


def _append_event(event: dict[str, Any]) -> None:
    _ensure_dirs()
    event = {"ts": _iso(_now()), **event}
    with _events_path().open("a") as f:
        f.write(json.dumps(event) + "\n")


# =============================================================================
# WATCH ID CONTAINMENT  (review N4, 2026-09-06 — fail CLOSED)
# =============================================================================
#
# WHAT WAS WRONG. `_watch_path` joined an unvalidated id straight onto the
# watches directory, and every helper trusted the result. The three modes
# published in this release (status / resample / cancel) reach those helpers
# from a tool argument, so a watch id of `../outside` read, mutated and then
# DELETED `<root>/post_fix/outside.json`, and wrote its "archive" copy to
# `<root>/post_fix/watches/outside.json` — outside the archive directory
# entirely. `nested/item` was accepted the same way. The reviewer reproduced
# all four against synthetic files.
#
# TWO LIMBS, AND BOTH ARE LOAD-BEARING.
#   1. SHAPE. The id must match `^pfw_[A-Za-z0-9_.-]+$` — the shape
#      `_new_watch_id` mints. No separators, so `nested/item` never gets as
#      far as a path.
#   2. RESOLVED LOCATION. The shape alone is NOT enough and it would be easy
#      to believe it is: `pfw_..` matches that regex. So the built path is
#      resolved and its parent must EQUAL the active or archive directory it
#      was supposed to land in. Equality, not "is underneath": a check for
#      "somewhere under watches/" passes for anything inside archive/ and
#      would have missed the mislocated archive write, which is the specific
#      thing that went wrong.
#
# AND THE ID STORED INSIDE THE RECORD IS VALIDATED TOO, because the helper
# that archives a watch reads `watch["watch_id"]` back out of the loaded file
# to decide where to write it. A file whose contents disagree with its own
# filename is refused rather than believed.

WATCH_ID_RE = re.compile(r"^pfw_[A-Za-z0-9_.-]+$")


class WatchIdRefused(ValueError):
    """A watch id that does not name a file inside the watch store."""


def _validate_watch_id(watch_id: Any, *, where: str = "watch_id") -> str:
    if not isinstance(watch_id, str) or not watch_id.strip():
        raise WatchIdRefused(f"{where} must be a non-empty string")
    text = watch_id.strip()
    if not WATCH_ID_RE.match(text):
        raise WatchIdRefused(
            f"{where} {watch_id!r} is refused: watch ids match "
            f"{WATCH_ID_RE.pattern} — no separators, no traversal"
        )
    return text


def _watch_path(watch_id: str, archived: bool = False) -> Path:
    """The file for this watch, or a refusal. Never a path outside the store."""
    text = _validate_watch_id(watch_id)
    base = _archive_dir() if archived else _watches_dir()
    candidate = (base / f"{text}.json").resolve()
    # THE SECOND LIMB. `pfw_..` satisfies the regex; only resolution catches it.
    if candidate.parent != base.resolve():
        raise WatchIdRefused(f"watch_id {watch_id!r} resolves to {candidate}, outside {base}")
    return candidate


def load_watch(watch_id: str) -> dict[str, Any] | None:
    """Load an active or archived watch by id. Returns None if not found.

    Raises WatchIdRefused for an id that does not address the store, or for a
    record whose stored `watch_id` disagrees with the file it was read from —
    the latter is what let a valid-shaped record sitting at
    `<root>/post_fix/outside.json` steer every later write.
    """
    for archived in (False, True):
        p = _watch_path(watch_id, archived=archived)
        if p.exists():
            watch = json.loads(p.read_text())
            stored = watch.get("watch_id") if isinstance(watch, dict) else None
            if _validate_watch_id(stored, where="stored watch_id") != _validate_watch_id(watch_id):
                raise WatchIdRefused(
                    f"watch at {p.name} stores watch_id {stored!r}; a record that "
                    "disagrees with its own filename is refused, not followed"
                )
            return watch
    return None


def save_watch(watch: dict[str, Any]) -> None:
    """Persist a watch. Archived watches move to archive/; active stay in watches/."""
    _ensure_dirs()
    watch_id = _validate_watch_id(watch.get("watch_id"), where="stored watch_id")
    status = watch.get("status", "active")
    active_path = _watch_path(watch_id, archived=False)
    archive_path = _watch_path(watch_id, archived=True)
    target = archive_path if status in ("completed_clean", "cancelled") else active_path
    replace_file_atomically(target, json.dumps(watch, indent=2))
    # If we just archived a formerly-active watch, remove the active copy.
    if target == archive_path and active_path.exists():
        active_path.unlink()


def list_watches(status: str | None = None) -> list[dict[str, Any]]:
    """
    List watches filtered by status.

    status=None         — all active watches (not archived)
    status="active"     — same as None
    status="all"        — active + archived
    status=<other>      — filter by exact status field
    """
    return list_watches_counted(status)[0]


def list_watches_counted(status: str | None = None) -> tuple[list[dict[str, Any]], int]:
    """(watches, skipped_uncontained). The listing checks containment TOO (R6).

    The direct modes were fixed to resolve their path before touching it; the
    LISTING was not, and it opens every file the glob returns. The reviewer
    replaced a legitimate watch file with a symlink to a file outside the
    store and read that file's contents out of `post_fix_verify(mode="status")`
    — a read out of the store through the one door that had no check.

    THE CHECK IS BEFORE THE OPEN, not after. Resolving afterwards would mean
    the bytes had already been read, which is the disclosure. Skipped entries
    are COUNTED rather than dropped in silence: a listing that quietly shrinks
    is how a watch goes missing without anyone noticing.
    """
    _ensure_dirs()
    watches: list[dict[str, Any]] = []
    skipped = 0
    dirs: list[Path] = [_watches_dir()]
    if status == "all" or status in ("completed_clean", "drift_detected", "cancelled"):
        dirs.append(_archive_dir())
    for d in dirs:
        base = d.resolve()
        for p in d.glob("pfw_*.json"):
            try:
                if p.resolve().parent != base:
                    skipped += 1
                    continue
            except OSError:
                skipped += 1
                continue
            try:
                w = json.loads(p.read_text())
            except (json.JSONDecodeError, OSError):
                continue
            # A LISTING IS A HANDLE FACTORY. Every id printed here comes back
            # as a `watch_id` argument on status/resample/cancel, so a record
            # whose stored id does not address this store must not be listed —
            # publishing it would hand a caller an id the helpers then refuse,
            # or worse, one they would have followed.
            if not isinstance(w, dict):
                continue
            stored = w.get("watch_id")
            if not isinstance(stored, str) or not WATCH_ID_RE.match(stored):
                continue
            if f"{stored}.json" != p.name:
                continue
            if status in (None, "active", "all"):
                if status == "all" or w.get("status") == "active":
                    watches.append(w)
            elif w.get("status") == status:
                watches.append(w)
    watches.sort(key=lambda w: stamp_key(w.get("created_at")), reverse=True)
    return watches, skipped


# =============================================================================
# PROBE EXECUTION
# =============================================================================


def _run_http_probe(probe: dict[str, Any]) -> dict[str, Any]:
    url = probe["url"]
    method = probe.get("method", "GET")
    timeout = probe.get("timeout_sec", HTTP_DEFAULT_TIMEOUT)
    samples = max(1, int(probe.get("samples", HTTP_DEFAULT_SAMPLES)))
    expected_status = probe.get("expected", {}).get("status", 200)

    # SSRF gate (F-02). A caller-supplied URL let a remote session use this
    # host as a probe against anything it could reach — cloud metadata
    # endpoints, LAN services, the bridge's own loopback admin surface.
    permitted, why = _http_host_permitted(url)
    if not permitted:
        return _refused("http", why, url=url)

    ok_count = 0
    status_codes: list[int] = []
    errors: list[str] = []
    for i in range(samples):
        if i > 0:
            time.sleep(HTTP_SAMPLE_SPACING_SEC)
        try:
            req = Request(url, method=method)
            with urlopen(req, timeout=timeout) as resp:
                status_codes.append(resp.status)
                if resp.status == expected_status:
                    ok_count += 1
        except HTTPError as e:
            status_codes.append(e.code)
            if e.code == expected_status:
                ok_count += 1
        except (URLError, TimeoutError, OSError) as e:
            errors.append(str(e))
            status_codes.append(0)

    success_rate = ok_count / samples
    return {
        "type": "http",
        "url": url,
        "samples": samples,
        "status_codes": status_codes,
        "success_rate": success_rate,
        "ok_count": ok_count,
        "errors": errors,
    }


def _run_command_probe(probe: dict[str, Any]) -> dict[str, Any]:
    cmd = probe["cmd"]
    timeout = probe.get("timeout_sec", COMMAND_DEFAULT_TIMEOUT)
    shell = probe.get("shell", False)

    # Capability gate (F-02). Denied by default for BOTH branches: shell=False
    # is not a safe path, it just declines to interpret metacharacters while
    # still executing whatever binary the caller named.
    if not _command_probes_allowed():
        return _refused(
            "command",
            "command probes are disabled on this host (POST_FIX_ALLOW_COMMAND unset)",
            cmd=cmd,
        )
    if shell and not _shell_allowed():
        return _refused(
            "command",
            "shell=True is disabled on this host (POST_FIX_ALLOW_SHELL unset)",
            cmd=cmd,
        )

    if shell:
        run_arg: Any = cmd
    else:
        run_arg = shlex.split(cmd) if isinstance(cmd, str) else cmd

    try:
        completed = subprocess.run(
            run_arg,
            shell=shell,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return {
            "type": "command",
            "cmd": cmd,
            "exit_code": completed.returncode,
            "stdout": completed.stdout,
            "stderr": completed.stderr,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as e:
        return {
            "type": "command",
            "cmd": cmd,
            "exit_code": None,
            "stdout": e.stdout.decode() if isinstance(e.stdout, bytes) else (e.stdout or ""),
            "stderr": e.stderr.decode() if isinstance(e.stderr, bytes) else (e.stderr or ""),
            "timed_out": True,
        }


def _run_file_hash_probe(probe: dict[str, Any]) -> dict[str, Any]:
    path = Path(os.path.expanduser(probe["path"]))
    if not path.exists():
        return {"type": "file_hash", "path": str(path), "exists": False, "sha256": None}
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return {"type": "file_hash", "path": str(path), "exists": True, "sha256": h.hexdigest()}


def run_probes(probes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Run each probe and return {probe_name: result_dict}."""
    results: dict[str, dict[str, Any]] = {}
    for probe in probes:
        name = probe["name"]
        ptype = probe["type"]
        if ptype == "http":
            results[name] = _run_http_probe(probe)
        elif ptype == "command":
            results[name] = _run_command_probe(probe)
        elif ptype == "file_hash":
            results[name] = _run_file_hash_probe(probe)
        else:
            results[name] = {"type": ptype, "error": f"unknown probe type: {ptype}"}
    return results


# =============================================================================
# DRIFT DETECTION
# =============================================================================


def _diff_probe(
    probe: dict[str, Any],
    baseline: dict[str, Any],
    current: dict[str, Any],
) -> dict[str, Any] | None:
    """
    Compare a probe's current result against its baseline.

    Returns None if the current result still meets expectations. Returns a
    drift descriptor dict if it doesn't. The descriptor includes the probe
    name, reason, and the specific fields that diverged — enough for a human
    reader of the honk to know what changed.

    The comparison uses the probe's `expected` spec where defined, and falls
    back to comparing the current result against the baseline for fields not
    covered by expected. Explicit expectations win over baseline comparison.
    """
    name = probe["name"]
    ptype = probe["type"]
    expected = probe.get("expected", {})

    if ptype == "http":
        min_rate = expected.get("success_rate_min")
        if min_rate is None:
            min_rate = (
                1.0 if baseline.get("success_rate", 0) >= 1.0 else baseline.get("success_rate", 1.0)
            )
        if current.get("success_rate", 0) < min_rate:
            return {
                "probe": name,
                "reason": "http_success_rate_drop",
                "baseline_rate": baseline.get("success_rate"),
                "current_rate": current.get("success_rate"),
                "min_required": min_rate,
                "current_status_codes": current.get("status_codes", []),
            }
        return None

    if ptype == "command":
        expected_exit = expected.get("exit_code", baseline.get("exit_code"))
        contains = expected.get("stdout_contains")
        regex = expected.get("stdout_regex")
        reason = None
        if current.get("timed_out"):
            reason = "command_timed_out"
        elif expected_exit is not None and current.get("exit_code") != expected_exit:
            reason = "command_exit_code_changed"
        elif contains is not None and contains not in (current.get("stdout") or ""):
            reason = "stdout_missing_required_substring"
        elif regex is not None and not re.search(regex, current.get("stdout") or ""):
            reason = "stdout_regex_not_matched"
        elif (
            contains is None
            and regex is None
            and (current.get("stdout") or "").strip() != (baseline.get("stdout") or "").strip()
        ):
            # No explicit stdout matcher — fall back to baseline stdout compare.
            reason = "output_differs_from_baseline"
        if reason:
            return {
                "probe": name,
                "reason": reason,
                "baseline_exit": baseline.get("exit_code"),
                "current_exit": current.get("exit_code"),
                "expected_exit": expected_exit,
                "current_stdout_head": (current.get("stdout") or "")[:400],
            }
        return None

    if ptype == "file_hash":
        expected_hash = expected.get("sha256") or baseline.get("sha256")
        if expected_hash is None:
            # No baseline hash (e.g. file didn't exist at baseline). Drift if
            # file state has changed from the baseline exists/not-exists state.
            if current.get("exists") != baseline.get("exists"):
                return {
                    "probe": name,
                    "reason": "file_existence_changed",
                    "baseline_exists": baseline.get("exists"),
                    "current_exists": current.get("exists"),
                }
            return None
        if current.get("sha256") != expected_hash:
            return {
                "probe": name,
                "reason": "file_hash_changed",
                "baseline_sha256": expected_hash,
                "current_sha256": current.get("sha256"),
                "current_exists": current.get("exists"),
            }
        return None

    # Unknown probe type — any error on current = drift.
    if current.get("error"):
        return {"probe": name, "reason": "probe_error", "error": current.get("error")}
    return None


def diff_probes(
    probes: list[dict[str, Any]],
    baseline: dict[str, dict[str, Any]],
    current: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return a list of drift descriptors (one per divergent probe)."""
    drifts: list[dict[str, Any]] = []
    for probe in probes:
        name = probe["name"]
        d = _diff_probe(probe, baseline.get(name, {}), current.get(name, {}))
        if d is not None:
            drifts.append(d)
    return drifts


# =============================================================================
# WATCH LIFECYCLE
# =============================================================================


def _new_watch_id() -> str:
    return f"pfw_{_iso(_now()).replace(':', '').replace('-', '')}_{uuid.uuid4().hex[:6]}"


def create_watch(
    fix_description: str,
    domain_tags: list[str],
    probes: list[dict[str, Any]],
    schedule_offsets_min: list[int] | None = None,
    session_id: str = "",
) -> dict[str, Any]:
    """
    Create a new watch: capture baseline probes and persist to disk.

    Returns the watch record including the captured baseline. Does not block
    on future samples — those are run by take_sample() on the scheduled
    offsets, driven by sovereign-watch-tick.
    """
    if not probes:
        raise ValueError("create_watch requires at least one probe")
    if schedule_offsets_min is None:
        schedule_offsets_min = list(DEFAULT_SCHEDULE)
    schedule_offsets_min = sorted({int(x) for x in schedule_offsets_min})

    watch_id = _new_watch_id()
    created = _now()
    watch_until = created + timedelta(minutes=max(schedule_offsets_min))

    baseline_results = run_probes(probes)

    watch = {
        "watch_id": watch_id,
        "fix_description": fix_description,
        "domain_tags": list(domain_tags) if domain_tags else [],
        "session_id": session_id,
        "created_at": _iso(created),
        "watch_until": _iso(watch_until),
        "schedule_offsets_min": schedule_offsets_min,
        "probes": probes,
        "baseline": {
            "captured_at": _iso(created),
            "results": baseline_results,
        },
        "samples": [],
        "status": "active",
        "closed_at": None,
        "closed_reason": None,
    }
    save_watch(watch)
    _append_event(
        {
            "event": "watch_created",
            "watch_id": watch_id,
            "fix": fix_description,
            "probes": [p["name"] for p in probes],
        }
    )
    return watch


def _next_due_offset(watch: dict[str, Any], now: datetime | None = None) -> int | None:
    """
    Return the earliest schedule offset (minutes) that is due but not yet
    sampled. Returns None if nothing is due right now.
    """
    if watch.get("status") != "active":
        return None
    now = now or _now()
    created = _parse_iso(watch["created_at"])
    sampled_offsets = {s.get("offset_min") for s in watch.get("samples", [])}
    for offset in watch["schedule_offsets_min"]:
        if offset in sampled_offsets:
            continue
        due_at = created + timedelta(minutes=offset)
        if now >= due_at:
            return offset
    return None


def take_sample(
    watch_id: str,
    force: bool = False,
    nape_daemon: Any = None,
) -> dict[str, Any]:
    """
    Run the next due sample for a watch.

    Returns a dict describing what happened:
      status: "sampled" | "not_due" | "watch_not_found" | "watch_closed" | "force_sampled"
      drift: list of drift descriptors (empty on clean sample)
      sample: the sample record appended to the watch
      watch_status: the watch's status after this sample

    If `force` is True, a sample is taken regardless of schedule (used for
    manual resampling). The offset recorded is the elapsed minutes since
    creation, which won't collide with scheduled offsets because it's tagged
    `forced=True` in the sample record.

    When drift is detected, a Nape honk is emitted via nape_daemon (if
    provided) so the signal surfaces through the existing critique channel.
    """
    watch = load_watch(watch_id)
    if watch is None:
        return {"status": "watch_not_found", "watch_id": watch_id}
    if watch.get("status") != "active":
        return {"status": "watch_closed", "watch_id": watch_id, "watch_status": watch["status"]}

    now = _now()
    if force:
        offset_min = int((now - _parse_iso(watch["created_at"])).total_seconds() // 60)
        forced = True
    else:
        offset = _next_due_offset(watch, now=now)
        if offset is None:
            return {"status": "not_due", "watch_id": watch_id}
        offset_min = offset
        forced = False

    current_results = run_probes(watch["probes"])
    drifts = diff_probes(watch["probes"], watch["baseline"]["results"], current_results)

    sample = {
        "sample_id": uuid.uuid4().hex[:8],
        "at": _iso(now),
        "offset_min": offset_min,
        "forced": forced,
        "results": current_results,
        "drift": drifts,
    }
    watch.setdefault("samples", []).append(sample)

    # Emit Nape honk if drift detected.
    emitted_honks: list[str] = []
    if drifts and nape_daemon is not None:
        session = watch.get("session_id") or "post_fix_watcher"
        summary = "; ".join(f"{d['probe']}:{d['reason']}" for d in drifts)
        observation = (
            f"post_fix drift on watch {watch_id} "
            f"(fix: {watch.get('fix_description', '')[:80]}) — {summary}"
        )
        try:
            honk = nape_daemon.emit_external_honk(
                session_id=session,
                pattern=NAPE_PATTERN_DRIFT,
                trigger_tool="post_fix_verify",
                observation=observation,
            )
            if honk and honk.get("honk_id"):
                emitted_honks.append(honk["honk_id"])
        except Exception as e:  # noqa: BLE001 — honk emission is advisory, never fatal.
            sample["honk_emission_error"] = str(e)

    sample["emitted_honks"] = emitted_honks

    # Status transitions.
    if drifts:
        watch["status"] = "drift_detected"
    else:
        # If every scheduled offset has now been sampled and there's no drift, close clean.
        sampled_offsets = {s.get("offset_min") for s in watch["samples"] if not s.get("forced")}
        if all(o in sampled_offsets for o in watch["schedule_offsets_min"]):
            watch["status"] = "completed_clean"
            watch["closed_at"] = _iso(now)
            watch["closed_reason"] = "all_samples_clean"

    save_watch(watch)
    _append_event(
        {
            "event": "sample_taken",
            "watch_id": watch_id,
            "offset_min": offset_min,
            "forced": forced,
            "drift_count": len(drifts),
            "watch_status_after": watch["status"],
        }
    )

    return {
        "status": "force_sampled" if forced else "sampled",
        "watch_id": watch_id,
        "drift": drifts,
        "sample": sample,
        "watch_status": watch["status"],
        "emitted_honks": emitted_honks,
    }


def cancel_watch(watch_id: str, reason: str) -> dict[str, Any]:
    watch = load_watch(watch_id)
    if watch is None:
        return {"status": "watch_not_found", "watch_id": watch_id}
    if watch.get("status") != "active":
        return {
            "status": "watch_already_closed",
            "watch_id": watch_id,
            "watch_status": watch["status"],
        }
    watch["status"] = "cancelled"
    watch["closed_at"] = _iso(_now())
    watch["closed_reason"] = reason
    save_watch(watch)
    _append_event({"event": "watch_cancelled", "watch_id": watch_id, "reason": reason})
    return {"status": "cancelled", "watch_id": watch_id, "watch": watch}


# =============================================================================
# TICK RUNNER (called by scripts/sovereign-watch-tick)
# =============================================================================


def tick_once(nape_daemon: Any = None) -> dict[str, Any]:
    """
    Drain all currently-due samples across all active watches.

    For each active watch, repeatedly take the next due sample until nothing
    is due. Safe to call on any cadence — idempotent.
    """
    taken: list[dict[str, Any]] = []
    watches = list_watches(status="active")
    for watch in watches:
        watch_id = watch["watch_id"]
        while True:
            result = take_sample(watch_id, nape_daemon=nape_daemon)
            if result["status"] in ("not_due", "watch_not_found", "watch_closed"):
                break
            taken.append(result)
            # After drift_detected, the watch is closed — loop will exit on reload.
            if result.get("watch_status") != "active":
                break
    return {
        "ts": _iso(_now()),
        "active_watches": len(watches),
        "samples_taken": len(taken),
        "samples": taken,
    }


def tick_main() -> int:
    """
    CLI entry for launchd / cron. Imports NapeDaemon lazily so a bare tick
    doesn't pay the import cost of the whole server module graph.
    """
    from .nape_daemon import NapeDaemon  # Deferred — keeps import lean for tests.

    nape = NapeDaemon(root=str(_root()))
    result = tick_once(nape_daemon=nape)
    print(json.dumps(result, indent=2))
    return 0


# =============================================================================
# MCP TOOL DEFINITIONS
# =============================================================================

POST_FIX_TOOLS: list[Tool] = [
    Tool(
        name="post_fix_verify",
        description=(
            "The post-fix drift watch, whole lifecycle. mode='verify' (default) "
            "registers a watch: captures a named baseline of fix-relevant probes and "
            "schedules re-samples to catch drift that passes immediate verification, "
            "honking on divergence. Probes support http / command / file_hash. "
            "mode='status' inspects — no watch_id lists the active watches, a "
            "watch_id returns that watch in full with baseline, samples and drift "
            "history; add include_archived=true for completed and cancelled ones. "
            "mode='resample' samples one watch now regardless of schedule. "
            "mode='cancel' cancels and archives one, with a reason. The last three "
            "replace watch_status / watch_resample / watch_cancel (retired "
            "2026-09-06) — opening a watch you cannot then inspect or cancel is not "
            "a lifecycle."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": ["verify", "status", "resample", "cancel"],
                    "default": "verify",
                    "description": (
                        "verify = create a watch (needs fix_description + probes). "
                        "status = inspect. resample = sample now. cancel = cancel and "
                        "archive (needs watch_id + reason)."
                    ),
                },
                "watch_id": {
                    "type": "string",
                    "description": "status / resample / cancel. Omit on status to list all.",
                },
                "include_archived": {
                    "type": "boolean",
                    "default": False,
                    "description": "mode='status' listing: include completed and cancelled.",
                },
                "reason": {"type": "string", "description": "mode='cancel'. Required."},
                "force": {
                    "type": "boolean",
                    "default": True,
                    "description": "mode='resample'. Sample regardless of schedule.",
                },
                "fix_description": {
                    "type": "string",
                    "description": "What was fixed, in one line. Surfaces in honk observations.",
                },
                "domain_tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Domain tags for reflexive surfacing and triage.",
                },
                "probes": {
                    "type": "array",
                    "description": (
                        "List of probes to run. Each probe has {name, type, ...}. "
                        "type='http': {url, method?, samples?, timeout_sec?, expected: {status, success_rate_min?}}. "
                        "type='command': {cmd, shell?, timeout_sec?, expected: {exit_code?, stdout_contains?, stdout_regex?}}. "
                        "type='file_hash': {path, expected: {sha256?}}. If expected is omitted, the baseline becomes the expectation."
                    ),
                    "items": {"type": "object"},
                },
                "schedule_offsets_min": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": f"Minutes-from-baseline at which to re-sample. Default {DEFAULT_SCHEDULE}.",
                },
            },
            # NO `required` BLOCK, AND THE WRITE-PATH INVARIANT MOVED INTO THE
            # HANDLER RATHER THAN BEING DROPPED. The read/manage modes do not
            # carry fix_description or probes, so a schema-level requirement
            # would make them uncallable — but deleting the requirement without
            # re-asserting it in code would trade a fold for a fail-open on the
            # only write path here. mode='verify' still refuses a call missing
            # either, and that refusal is tested. Same shape as the
            # archive_exchange fold in 9c42290.
        },
    ),
    Tool(
        name="watch_status",
        description=(
            "Inspect post-fix watches. With no watch_id, lists active watches. With a watch_id, "
            "returns the full watch record including baseline, all samples, and drift history. "
            "Use include_archived=true to also show completed / cancelled watches."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "watch_id": {"type": "string", "description": "Specific watch to inspect."},
                "include_archived": {"type": "boolean", "default": False},
            },
        },
    ),
    Tool(
        name="watch_resample",
        description=(
            "Manually trigger a re-sample of a watch, regardless of schedule. Useful for "
            "on-demand verification after something the scheduler wouldn't know about (an "
            "external change, a suspicion). Emits a Nape honk if drift is detected."
        ),
        inputSchema={
            "type": "object",
            "properties": {
                "watch_id": {"type": "string"},
                "force": {
                    "type": "boolean",
                    "default": True,
                    "description": "If true (default), sample now regardless of schedule.",
                },
            },
            "required": ["watch_id"],
        },
    ),
    Tool(
        name="watch_cancel",
        description="Cancel an active watch. Records the reason and archives it.",
        inputSchema={
            "type": "object",
            "properties": {
                "watch_id": {"type": "string"},
                "reason": {"type": "string"},
            },
            "required": ["watch_id", "reason"],
        },
    ),
]


# =============================================================================
# MCP HANDLER
# =============================================================================


def _watch_id_refusal(exc: WatchIdRefused) -> list[TextContent]:
    """A refusal is a RESULT with `refused: true`, never an ok-shaped reply.

    It must not carry `status: cancelled` / `force_sampled` / a `watch_id`
    echo, because those are exactly the fields the reviewer read to conclude
    the traversal had SUCCEEDED.
    """
    return [
        TextContent(
            type="text",
            text=json.dumps({"refused": True, "ok": False, "reason": str(exc)}, indent=2),
        )
    ]


async def handle_post_fix_tool(
    name: str,
    arguments: dict[str, Any],
    session_id: str,
    nape_daemon: Any = None,
) -> list[TextContent]:
    if name == "post_fix_verify":
        # MODE ROUTING (review F9). The three watch_* names are retired and
        # folded here; their handlers are unchanged and are reached through
        # these modes, so the fold is a rename of the door, not a reimplement-
        # ation of the room.
        mode = str(arguments.get("mode") or "verify")
        if mode not in ("verify", "status", "resample", "cancel"):
            return [
                TextContent(
                    type="text",
                    text=f"post_fix_verify: mode must be verify|status|resample|cancel, got {mode!r}",
                )
            ]
        if mode != "verify":
            folded = {
                "status": "watch_status",
                "resample": "watch_resample",
                "cancel": "watch_cancel",
            }[mode]
            return await handle_post_fix_tool(
                folded, arguments, session_id, nape_daemon=nape_daemon
            )
        fix_description = (arguments.get("fix_description") or "").strip()
        probes = arguments.get("probes") or []
        if not fix_description:
            return [TextContent(type="text", text="post_fix_verify requires fix_description")]
        if not probes:
            return [TextContent(type="text", text="post_fix_verify requires at least one probe")]
        try:
            watch = create_watch(
                fix_description=fix_description,
                domain_tags=arguments.get("domain_tags") or [],
                probes=probes,
                schedule_offsets_min=arguments.get("schedule_offsets_min"),
                session_id=session_id,
            )
        except (KeyError, ValueError) as e:
            return [TextContent(type="text", text=f"post_fix_verify failed: {e}")]
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "watch_id": watch["watch_id"],
                        "created_at": watch["created_at"],
                        "watch_until": watch["watch_until"],
                        "schedule_offsets_min": watch["schedule_offsets_min"],
                        "baseline_summary": {
                            pname: _baseline_summary(r)
                            for pname, r in watch["baseline"]["results"].items()
                        },
                    },
                    indent=2,
                ),
            )
        ]

    if name == "watch_status":
        watch_id = (arguments.get("watch_id") or "").strip()
        include_archived = bool(arguments.get("include_archived"))
        if watch_id:
            try:
                watch = load_watch(watch_id)
            except WatchIdRefused as exc:
                return _watch_id_refusal(exc)
            if watch is None:
                return [TextContent(type="text", text=f"watch not found: {watch_id}")]
            return [TextContent(type="text", text=json.dumps(watch, indent=2))]
        watches, skipped = list_watches_counted(status="all" if include_archived else "active")
        return [
            TextContent(
                type="text",
                text=json.dumps(
                    {
                        "count": len(watches),
                        # NAMED, NOT DROPPED (R6). A file the glob matched and
                        # containment refused is a fact about the store, and a
                        # listing that silently shrinks is how one goes missing.
                        "skipped_uncontained": skipped,
                        "watches": [_watch_summary(w) for w in watches],
                    },
                    indent=2,
                ),
            )
        ]

    if name == "watch_resample":
        watch_id = (arguments.get("watch_id") or "").strip()
        force = bool(arguments.get("force", True))
        if not watch_id:
            return [
                TextContent(type="text", text="post_fix_verify(mode='resample') requires watch_id")
            ]
        try:
            result = take_sample(watch_id, force=force, nape_daemon=nape_daemon)
        except WatchIdRefused as exc:
            return _watch_id_refusal(exc)
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    if name == "watch_cancel":
        watch_id = (arguments.get("watch_id") or "").strip()
        reason = (arguments.get("reason") or "").strip()
        if not watch_id or not reason:
            return [
                TextContent(
                    type="text",
                    text="post_fix_verify(mode='cancel') requires watch_id and reason",
                )
            ]
        try:
            result = cancel_watch(watch_id, reason)
        except WatchIdRefused as exc:
            return _watch_id_refusal(exc)
        return [TextContent(type="text", text=json.dumps(result, indent=2))]

    return [TextContent(type="text", text=f"unknown post_fix tool: {name}")]


def _baseline_summary(r: dict[str, Any]) -> dict[str, Any]:
    """Compact view of a probe result for post_fix_verify's return payload.

    A REFUSED probe must say so here. Found in live verification of the F-02
    fix (2026-08-11): the gate correctly refused an RCE and an SSRF probe on
    the running stack, but this summary rendered them as an ordinary baseline
    with exit_code=None and an empty stdout_head — indistinguishable from a
    command that ran and printed nothing. The gate was closed and the report
    was fail-open, which is the same defect one layer out: a caller reading
    the return payload would believe a baseline had been captured.
    """
    if r.get("refused"):
        return {
            "type": r.get("type"),
            "refused": True,
            "ok": False,
            "reason": r.get("reason"),
        }
    t = r.get("type")
    if t == "http":
        return {
            "type": "http",
            "success_rate": r.get("success_rate"),
            "status_codes": r.get("status_codes"),
        }
    if t == "command":
        return {
            "type": "command",
            "exit_code": r.get("exit_code"),
            "stdout_head": (r.get("stdout") or "")[:160],
        }
    if t == "file_hash":
        return {"type": "file_hash", "exists": r.get("exists"), "sha256": r.get("sha256")}
    return r


def _watch_summary(w: dict[str, Any]) -> dict[str, Any]:
    return {
        "watch_id": w["watch_id"],
        "fix_description": w.get("fix_description", ""),
        "status": w.get("status"),
        "created_at": w.get("created_at"),
        "watch_until": w.get("watch_until"),
        "probes": [p["name"] for p in w.get("probes", [])],
        "samples_taken": len(w.get("samples", [])),
        "drift_count": sum(len(s.get("drift", [])) for s in w.get("samples", [])),
        "domain_tags": w.get("domain_tags", []),
    }
