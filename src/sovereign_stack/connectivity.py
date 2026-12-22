"""
Sovereign Stack Connectivity Manager.

Single source of truth for the always-on and periodic services that make
up the Sovereign Stack on a Mac. Built 2026-04-25 after `scripts/manage`
(bash, ps-grep) was found to know only 2 of the 5 actual launchd services
and was silently missing a real outage on com.templetwo.comms-listener.

Design:
  * ENDPOINTS is the canonical registry. Add a new service by adding a
    record — the CLI, status reporter, and tests pick it up automatically.
  * Status is derived from launchctl as the source of truth, plus an
    optional HTTP health probe. NO `ps aux | grep`-style heuristics.
  * Periodic services (StartInterval) are healthy if they ran within
    ~2x their cadence, even if currently `state=not running`. Always-on
    services must be `state=running`.
  * Pure-Python helpers; subprocess and HTTP are isolated in thin wrappers
    so tests can patch them.
  * No third-party deps. Stdlib only — keeps the manager runnable even
    when the venv is broken.

Public API:
  - ENDPOINTS: list[Endpoint]
  - get_endpoint(name) -> Endpoint
  - check_status(endpoint, *, now=None) -> EndpointStatus
  - check_all() -> list[EndpointStatus]
  - start(endpoint), stop(endpoint), restart(endpoint) -> ActionResult
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .public_address import public_base_url

# ── Status constants ────────────────────────────────────────────────────────

# Aggregate status codes — stable strings, callers branch on them.
STATUS_OK = "ok"  # service is in expected state
STATUS_DEGRADED = "degraded"  # running but health probe failed / stale
STATUS_DOWN = "down"  # expected running, not running
STATUS_STALE = "stale"  # periodic, ran but >2x cadence ago
STATUS_UNKNOWN = "unknown"  # launchctl reports unknown / parse failed
STATUS_DISABLED = "disabled"  # plist marked disabled — informational
STATUS_NOT_SET = "not_set"  # nothing to check: the owner has set no address

# Endpoint kinds
KIND_ALWAYS_ON = "always_on"
KIND_PERIODIC = "periodic"


# ── Endpoint registry ───────────────────────────────────────────────────────


@dataclass(frozen=True)
class Endpoint:
    """
    A managed endpoint in the Sovereign Stack.

    Attributes:
        name: Short human-readable identifier (CLI uses this).
        label: launchctl Label (com.templetwo.*). None if managed
            outside launchd.
        kind: KIND_ALWAYS_ON or KIND_PERIODIC.
        description: One-line description.
        health_url: Optional HTTP URL probed alongside launchctl status.
            HTTP 2xx + (optionally) `health_match` substring required.
        health_match: Optional substring required in HTTP body for OK.
        health_count_key: Optional JSON key in the probe body whose numeric
            value must be >= `health_count_min`. Exists because a binary
            up/down probe blesses a DEGRADED service: cloudflared's /ready
            returns 200 whenever at least ONE edge connection is registered,
            so a tunnel that fell from 3 connections to 1 reads as healthy.
            Fails CLOSED — a missing or unparseable key is a failed probe,
            never a pass. (2026-08-25, after a 12h57m outage during which
            every local surface stayed green.)
        health_count_min: Minimum acceptable value for `health_count_key`.
        cadence_seconds: For periodic kinds: expected run interval.
        log_path: For periodic kinds: file whose mtime is used as the
            "last run" indicator (stdout/stderr file from launchd).
    """

    name: str
    label: str | None
    kind: str
    description: str
    health_url: str | None = None
    health_match: str | None = None
    health_count_key: str | None = None
    health_count_min: int | None = None
    cadence_seconds: int | None = None
    log_path: str | None = None


def _edge_health_url() -> str | None:
    """The owner's own public heartbeat: PUBLIC_BASE_URL + /api/heartbeat, read
    from this process's environment when the module is loaded. None when it is
    not set, and the `edge` row then says so (2026-12-22): it used to test one
    fixed address, so another owner's working Stack could read as theirs."""
    base = public_base_url()
    return f"{base}/api/heartbeat" if base else None


ENDPOINTS: list[Endpoint] = [
    Endpoint(
        name="sse",
        label="com.templetwo.sovereign-sse",
        kind=KIND_ALWAYS_ON,
        description="MCP-over-SSE server (port 3434)",
        health_url="http://127.0.0.1:3434/health",
        health_match="healthy",
    ),
    Endpoint(
        name="bridge",
        label="com.templetwo.sovereign-bridge",
        kind=KIND_ALWAYS_ON,
        description="REST/JSON bridge over MCP (port 8100)",
        health_url="http://127.0.0.1:8100/api/heartbeat",
    ),
    # 2026-08-25: this comment used to read "Tunnel itself is opaque from the
    # host side; rely on launchctl." It is not opaque, and the cost of
    # believing it was measured: the public door was DEAD FOR 12h57m on
    # 2026-08-25 (edge connections dropped 10:03:36Z, never re-registered
    # until a machine reboot at 23:00:23Z) while cloudflared never exited —
    # so launchctl said "running" and this row said "ok" for thirteen hours.
    # cloudflared's own metrics server answers /ready with the live edge
    # connection count. Requires the PINNED --metrics port in the plist;
    # unpinned, cloudflared scans upward from 20241 and the probe chases a
    # moving target. The floor is a COUNT, not a binary: /ready returns 200
    # whenever >=1 connection is registered, so a tunnel degraded from 3 to
    # 1 would otherwise read as perfectly healthy.
    # THRESHOLD PROVENANCE, and the open question closed itself the same
    # night: the observed steady state was 3 across every registration on
    # 2026-08-24/25, while cloudflared's documented default is 4. That gap
    # was recorded here as an open question rather than tuned away. At
    # 2026-08-26T00:27:20Z the Cloudflare edge ranges (198.41.192.0/24,
    # 198.41.200.0/24, 2606:4700:a0::/48, 2606:4700:a8::/48) were excluded
    # from Cloudflare WARP's split tunnel, and readyConnections went 3 -> 4
    # within seconds and held. The 4th connection had never registered in
    # any log examined. It was 3 because WARP was carrying cloudflared's
    # own edge traffic; it is 4 now. The floor is therefore 4 -- the
    # documented default, and now also the measured state.
    Endpoint(
        name="tunnel",
        label="com.templetwo.cloudflared-tunnel",
        kind=KIND_ALWAYS_ON,
        description="Cloudflare tunnel exposing SSE to internet",
        health_url="http://127.0.0.1:20241/ready",
        health_count_key="readyConnections",
        health_count_min=4,
    ),
    # 2026-08-25: the ONLY entry in this registry that leaves the machine.
    # Every other probe targets 127.0.0.1, which is why the registry could
    # not tell "the processes are running on this box" from "the world can
    # reach us" — different facts, and only the second one is the promise
    # the stack makes to an arriving architecture. Kept SEPARATE from
    # `tunnel` on purpose: "the process died" and "the world cannot reach
    # us" are different diagnoses and must not collapse into one amber light.
    # LIMIT, in code because it will otherwise be forgotten: since Cloudflare
    # WARP went Always-On (2026-08-24) this host's egress rides Cloudflare's
    # own network, so a green here is NOT proof an outside user is served.
    # A true external vantage lives off this machine entirely.
    Endpoint(
        name="edge",
        label=None,  # not a launchd service; HTTP-only, per check_status
        kind=KIND_ALWAYS_ON,
        description="Public round trip through Cloudflare to the bridge",
        health_url=_edge_health_url(),
        health_match='"status":"ok"',
    ),
    # 2026-08-03 succession: the watchman replaced BOTH comms organs under the
    # dispatcher's launchd label (addresses outlast occupants). It is PERIODIC
    # (WatchPaths + 30-min heartbeat; the process exits between sweeps), so the
    # old always-on dispatcher endpoint and the dead comms-listener endpoint
    # (log silent since 2026-07-30) both read falsely against it. One honest
    # endpoint replaces the pair; retired plists live in
    # ~/.sovereign/watchman/retired/.
    Endpoint(
        name="watchman",
        label="com.templetwo.comms-dispatcher",
        kind=KIND_PERIODIC,
        description="The watchman — queue/halt/honk/comms sweeps (30-min heartbeat + WatchPaths)",
        cadence_seconds=1800,
        log_path=str(Path.home() / ".sovereign" / "watchman" / "watchman.log"),
    ),
    # ollama removed 2026-06-20: decommissioned as redundant compute when the
    # synthesis reflector moved to the Anthropic API. Re-add an Endpoint here if
    # a local model server is ever reintroduced.
]


def get_endpoint(name: str) -> Endpoint:
    """Lookup by name. Raises KeyError on miss."""
    for e in ENDPOINTS:
        if e.name == name:
            return e
    raise KeyError(f"unknown endpoint: {name!r}")


# ── Status result ───────────────────────────────────────────────────────────


@dataclass
class EndpointStatus:
    name: str
    label: str | None
    kind: str
    status: str  # one of STATUS_*
    launchctl_state: str | None = None  # "running" | "not running" | None
    pid: int | None = None
    last_exit_code: int | None = None
    http_status: int | None = None
    http_ok: bool | None = None
    http_error: str | None = None
    log_age_seconds: float | None = None
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


# ── Subprocess + HTTP helpers (thin, mockable) ──────────────────────────────


def _run(cmd: list[str], timeout: float = 5.0) -> subprocess.CompletedProcess:
    """Thin subprocess wrapper. Tests patch this."""
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def _extract_count(body: str, key: str) -> int | float | None:
    """
    Pull a numeric value for `key` out of a probe body.

    Accepts a JSON object (`{"readyConnections": 3}`) or a Prometheus text
    line (`some_metric 3`). Returns None when the key is absent or the
    value is not numeric — callers MUST treat None as a failed measurement,
    not as a pass.

    Deliberately JSON-first and small: `_http_probe` reads only the first
    4096 bytes, and cloudflared's `cloudflared_tunnel_ha_connections` sits
    at byte ~4131 of /metrics — past the cap. A /metrics-based probe would
    have silently found nothing. /ready carries the same number in 88 bytes.
    """
    try:
        parsed = json.loads(body)
        if isinstance(parsed, dict) and key in parsed:
            value = parsed[key]
            return value if isinstance(value, (int, float)) else None
    except (ValueError, TypeError):
        pass
    match = re.search(rf"^{re.escape(key)}\s+([0-9.]+)$", body, re.MULTILINE)
    if match:
        try:
            return float(match.group(1))
        except ValueError:
            return None
    return None


def _http_probe(url: str, timeout: float = 2.0) -> dict:
    """
    GET `url` with a short timeout. Returns:
      {"http_status": int|None, "body": str, "error": str|None}
    Stdlib-only (urllib.request) — no httpx dep so the manager runs even
    when the venv is broken.
    """
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # nosec
            body = resp.read(4096).decode("utf-8", errors="replace")
            return {"http_status": resp.status, "body": body, "error": None}
    except urllib.error.HTTPError as e:
        try:
            body = e.read(4096).decode("utf-8", errors="replace")
        except OSError:
            body = ""
        return {"http_status": e.code, "body": body, "error": None}
    except urllib.error.URLError as e:
        return {"http_status": None, "body": "", "error": f"url_error: {e.reason}"}
    except (TimeoutError, OSError) as e:
        return {"http_status": None, "body": "", "error": f"socket: {e}"}
    except Exception as e:
        return {"http_status": None, "body": "", "error": f"{type(e).__name__}: {e}"}


# ── launchctl parsing ───────────────────────────────────────────────────────


def _launchctl_print_text(label: str) -> str | None:
    """
    Run `launchctl print gui/<uid>/<label>` and return stdout, or None if
    the service isn't loaded or can't be read. `launchctl` exists only on
    macOS: on another system (or when the call times out) the program is
    missing or fails, and that is "not readable", the same answer as
    `dashboard._launchctl_service_states` gives for the same errors.
    """
    uid = os.getuid()
    try:
        proc = _run(["launchctl", "print", f"gui/{uid}/{label}"], timeout=3.0)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout


_RE_STATE = re.compile(r"^\s*state\s*=\s*(\S+)", re.MULTILINE)
_RE_PID = re.compile(r"^\s*pid\s*=\s*(\d+)", re.MULTILINE)
_RE_LAST_EXIT = re.compile(r"^\s*last exit code\s*=\s*(-?\d+)", re.MULTILINE)
# `runs = N` — launchd's count of times this label has been spawned since
# its last bootstrap (bootout/bootstrap resets it to 1). Source for
# service_telemetry.restart_count (BUILD_SPEC.md §1b/§4). NEVER surface the
# raw `launchctl print` block itself — its `environment = {…}` section
# carries BRIDGE_TOKEN / GROK_BRIDGE_TOKEN in cleartext (and, on the bridge's
# own plist, ARRIVAL_DECIDE_SECRET); only this parsed integer may leave this
# module. (CLAUDE_AUTHORIZE_SECRET is retired — the Claude connector's
# resource-owner auth is now an ntfy phone-tap gate, not an env secret.)
_RE_RUNS = re.compile(r"^\s*runs\s*=\s*(\d+)", re.MULTILINE)


def parse_launchctl_print(text: str) -> dict:
    """
    Parse the relevant fields from `launchctl print` output. Returns a
    dict with keys: state, pid, last_exit_code, runs (each Optional).

    Parsing is line-anchored regex against the documented field names —
    forgiving of extra fields, robust to ordering changes.
    """
    state = None
    m = _RE_STATE.search(text)
    if m:
        state = m.group(1).strip().rstrip(",")

    pid = None
    m = _RE_PID.search(text)
    if m:
        try:
            pid = int(m.group(1))
        except ValueError:
            pid = None

    last_exit = None
    m = _RE_LAST_EXIT.search(text)
    if m:
        try:
            last_exit = int(m.group(1))
        except ValueError:
            last_exit = None

    runs = None
    m = _RE_RUNS.search(text)
    if m:
        try:
            runs = int(m.group(1))
        except ValueError:
            runs = None

    return {"state": state, "pid": pid, "last_exit_code": last_exit, "runs": runs}


# ── Per-endpoint status check ───────────────────────────────────────────────


def _log_age_seconds(path: str, now: float) -> float | None:
    p = Path(path)
    if not p.exists():
        return None
    return now - p.stat().st_mtime


def check_status(
    endpoint: Endpoint,
    *,
    now: float | None = None,
    restart_counts: dict[str, int | None] | None = None,
) -> EndpointStatus:
    """
    Return the current status of one endpoint.

    Decision tree:
      0. No launchctl label and no health_url (`edge` with no public address
         set): nothing to check, STATUS_NOT_SET.
      1. If endpoint has a launchctl label, query it. If unknown, return
         STATUS_UNKNOWN unless we have an HTTP health probe (in which case
         the probe alone is the source of truth).
      2. ALWAYS_ON: state must be "running" — otherwise STATUS_DOWN.
      3. PERIODIC: state may legitimately be "not running" between ticks.
         Healthy if log_path's mtime is within 2x cadence. Stale otherwise.
      4. If health_url set, probe it. Failure on an otherwise-healthy
         service downgrades to STATUS_DEGRADED. Success on an ALWAYS_ON
         service is authoritative: the service is UP even when launchctl
         can't enumerate it (launchctl detail stays in the report).

    `restart_counts`, if passed, is an out-param dict the caller supplies
    to collect the parsed `runs` count per endpoint name — deliberately
    NOT a field on EndpointStatus. EndpointStatus.to_dict() is a plain
    asdict() consumed by five other callers (server.py, monitor.py,
    connectivity_cli.py, connectivity_tools.py, dashboard.py); adding a
    field there changes their output shape too and risks a v1.7.0
    byte-identity regression. This side-channel reuses the SAME
    `launchctl print` subprocess call check_status already makes — no
    new subprocess — and keeps the dataclass untouched. See
    BUILD_SPEC.md §1b.
    """
    now = now if now is not None else time.time()
    status = EndpointStatus(
        name=endpoint.name,
        label=endpoint.label,
        kind=endpoint.kind,
        status=STATUS_UNKNOWN,
    )
    if restart_counts is not None:
        restart_counts.setdefault(endpoint.name, None)

    # ── launchctl probe ──
    launchctl_text = None
    if endpoint.label:
        launchctl_text = _launchctl_print_text(endpoint.label)

    if endpoint.label is None and not endpoint.health_url:
        # No service here and no address there: nothing was checked, so this is
        # neither a pass nor a failure.
        status.status = STATUS_NOT_SET
        status.notes.append(
            "no public address is set (PUBLIC_BASE_URL is not in this process's "
            "environment), so the public path was not checked"
        )
        return status

    if endpoint.label is None:
        # HTTP-only endpoint (e.g. `edge`). It has no launchd identity, so
        # nothing below should read as a launchctl-derived verdict.
        status.notes.append("no launchd label — the HTTP probe is the sole source of truth")
    elif launchctl_text is None and endpoint.label:
        status.notes.append("launchctl: service not loaded")
        # Fall through — HTTP probe might still tell us something.
    elif launchctl_text is not None:
        parsed = parse_launchctl_print(launchctl_text)
        status.launchctl_state = parsed["state"]
        status.pid = parsed["pid"]
        status.last_exit_code = parsed["last_exit_code"]
        if restart_counts is not None:
            # Extract ONLY the parsed integer — launchctl_text (which may
            # hold cleartext tokens in its `environment` block) never
            # leaves this function.
            restart_counts[endpoint.name] = parsed["runs"]

    # Decide by kind.
    if endpoint.kind == KIND_ALWAYS_ON:
        if status.launchctl_state == "running":
            status.status = STATUS_OK
        elif status.launchctl_state in ("not running", None):
            # Could be unloaded (no launchctl text) or stopped.
            status.status = STATUS_DOWN
        else:
            status.status = STATUS_UNKNOWN
            status.notes.append(f"unrecognized launchctl state: {status.launchctl_state!r}")
    elif endpoint.kind == KIND_PERIODIC:
        if endpoint.log_path:
            age = _log_age_seconds(endpoint.log_path, now)
            status.log_age_seconds = age
            cadence = endpoint.cadence_seconds or 0
            tolerance = max(60.0, 2.0 * cadence)
            if age is None:
                status.status = STATUS_STALE
                status.notes.append("log_path missing — never run?")
            elif age <= tolerance:
                status.status = STATUS_OK
            else:
                status.status = STATUS_STALE
                status.notes.append(f"last run {age:.0f}s ago > {tolerance:.0f}s tolerance")
        else:
            # Periodic without a log_path — best we can do is launchctl state.
            # Periodic services frequently report state=not running between
            # ticks; without a log signal we can't distinguish healthy from
            # broken. Mark UNKNOWN rather than guess OK.
            status.status = STATUS_UNKNOWN
            status.notes.append("periodic without log_path; cannot verify")

    # ── HTTP probe (downgrade on failure, do not upgrade) ──
    if endpoint.health_url:
        # Self-probe guard: if the PID of this service matches our own
        # process, the responding tool call proves liveness. Probing our
        # own HTTP port via blocking urllib inside an async event loop
        # deadlocks — urlopen blocks the thread, the loop can't serve
        # the /health request, timeout, DEGRADED. Skip and trust launchctl.
        if status.pid is not None and status.pid == os.getpid():
            status.http_ok = True
            status.notes.append("self-probe skipped — tool response proves liveness")
        else:
            probe = _http_probe(endpoint.health_url)
            status.http_status = probe["http_status"]
            if probe["error"]:
                status.http_error = probe["error"]
                status.http_ok = False
            elif probe["http_status"] and 200 <= probe["http_status"] < 300:
                if endpoint.health_match:
                    status.http_ok = endpoint.health_match in probe["body"]
                    if not status.http_ok:
                        status.notes.append(f"health body missing match {endpoint.health_match!r}")
                else:
                    status.http_ok = True

                # Numeric floor. Runs only if the checks above passed, and
                # can only ever DOWNGRADE. Fails closed: an absent or
                # non-numeric key means we could not measure, and "could
                # not measure" is not "healthy".
                if status.http_ok and endpoint.health_count_key is not None:
                    observed = _extract_count(probe["body"], endpoint.health_count_key)
                    minimum = endpoint.health_count_min or 0
                    if observed is None:
                        status.http_ok = False
                        status.notes.append(
                            f"count key {endpoint.health_count_key!r} absent or "
                            "unparseable — probe cannot measure, failing closed"
                        )
                    elif observed < minimum:
                        status.http_ok = False
                        status.notes.append(
                            f"{endpoint.health_count_key}={observed} below "
                            f"minimum {minimum} — reachable but DEGRADED"
                        )
                    else:
                        status.notes.append(
                            f"{endpoint.health_count_key}={observed} (min {minimum})"
                        )
            else:
                status.http_ok = False

            # Failure on an otherwise-OK service -> degraded.
            if status.http_ok is False and status.status == STATUS_OK:
                status.status = STATUS_DEGRADED
                status.notes.append("launchctl OK but health probe failed")

        # Probe success is authoritative for always-on services: a live
        # HTTP response proves the service is up even when launchctl
        # can't enumerate it (label not loaded, wrong domain). launchctl
        # detail above stays in the report as supplementary info.
        if (
            status.http_ok is True
            and endpoint.kind == KIND_ALWAYS_ON
            and status.status != STATUS_OK
        ):
            status.notes.append(f"health probe OK overrides launchctl-derived {status.status!r}")
            status.status = STATUS_OK

    return status


def check_all(
    *,
    now: float | None = None,
    restart_counts: dict[str, int | None] | None = None,
) -> list[EndpointStatus]:
    """Check every endpoint in the registry. Order matches ENDPOINTS.
    `restart_counts` forwards to check_status — see its docstring."""
    return [check_status(e, now=now, restart_counts=restart_counts) for e in ENDPOINTS]


def probe_latency_ms(endpoint: Endpoint, *, timeout: float = 2.0) -> float | None:
    """
    Time the HTTP health-probe for `endpoint`, in milliseconds. Wraps the
    same `_http_probe` primitive `check_status` uses in `time.perf_counter`.

    Returns None when the endpoint has no `health_url` — tunnel, dispatcher,
    and listener have no HTTP surface, so there is honestly nothing to time
    (BUILD_SPEC.md §1b). Timed regardless of probe success/failure — a slow
    failure is still informative latency, and p95 should reflect it.

    Deliberately standalone rather than folded into check_status: check_status
    also shells `launchctl print` per endpoint (5 subprocesses), which is fine
    at snapshot-build cadence but too heavy to run every ~2s just to sample
    latency for the 2 endpoints that have a health_url. This function reuses
    the same `_http_probe` call check_status makes — same latency semantics —
    without the launchctl cost. Intended caller: the dashboard-web watcher's
    ~2s loop, decoupling the p95 series from client poll rate (see
    dashboard_web._watcher_loop).
    """
    if not endpoint.health_url:
        return None
    start = time.perf_counter()
    _http_probe(endpoint.health_url, timeout=timeout)
    return (time.perf_counter() - start) * 1000.0


# ── Action helpers ──────────────────────────────────────────────────────────


@dataclass
class ActionResult:
    name: str
    action: str
    ok: bool
    stdout: str = ""
    stderr: str = ""
    returncode: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


def _action(label: str, args: list[str], action_name: str, name: str) -> ActionResult:
    try:
        proc = _run(args, timeout=10.0)
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        # No `launchctl` on this system, or it did not answer: a failed
        # action with the reason, never an exception into the caller.
        return ActionResult(
            name=name,
            action=action_name,
            ok=False,
            stderr=f"launchctl could not be run: {type(exc).__name__}",
        )
    return ActionResult(
        name=name,
        action=action_name,
        ok=(proc.returncode == 0),
        stdout=(proc.stdout or "").strip(),
        stderr=(proc.stderr or "").strip(),
        returncode=proc.returncode,
    )


def restart(endpoint: Endpoint) -> ActionResult:
    """
    Restart via `launchctl kickstart -k`. The -k flag kills the running
    service before restarting. Idempotent and safe for both running and
    stopped services.
    """
    if not endpoint.label:
        return ActionResult(
            name=endpoint.name,
            action="restart",
            ok=False,
            stderr="endpoint has no launchctl label",
        )
    target = f"gui/{os.getuid()}/{endpoint.label}"
    return _action(
        endpoint.label,
        ["launchctl", "kickstart", "-k", target],
        "restart",
        endpoint.name,
    )


def start(endpoint: Endpoint) -> ActionResult:
    """
    Start a service. Uses `kickstart` which loads + starts in one shot
    if the plist is already bootstrapped, or fails cleanly otherwise.
    """
    if not endpoint.label:
        return ActionResult(
            name=endpoint.name,
            action="start",
            ok=False,
            stderr="endpoint has no launchctl label",
        )
    target = f"gui/{os.getuid()}/{endpoint.label}"
    return _action(
        endpoint.label,
        ["launchctl", "kickstart", target],
        "start",
        endpoint.name,
    )


def stop(endpoint: Endpoint) -> ActionResult:
    """
    Stop a service. Uses `kill SIGTERM` so the plist remains bootstrapped
    (KeepAlive=true services will be restarted by launchd; that's by
    design — use `bootout` to truly disable).
    """
    if not endpoint.label:
        return ActionResult(
            name=endpoint.name,
            action="stop",
            ok=False,
            stderr="endpoint has no launchctl label",
        )
    target = f"gui/{os.getuid()}/{endpoint.label}"
    return _action(
        endpoint.label,
        ["launchctl", "kill", "SIGTERM", target],
        "stop",
        endpoint.name,
    )


# ── Aggregation helpers ─────────────────────────────────────────────────────


def aggregate(statuses: list[EndpointStatus]) -> dict:
    """
    Roll up a list of statuses into a top-level summary suitable for
    dashboards, JSON output, or alerting hooks.
    """
    counts: dict[str, int] = {}
    for s in statuses:
        counts[s.status] = counts.get(s.status, 0) + 1

    overall = STATUS_OK
    if counts.get(STATUS_DOWN):
        overall = STATUS_DOWN
    elif counts.get(STATUS_DEGRADED) or counts.get(STATUS_STALE) or counts.get(STATUS_UNKNOWN):
        overall = STATUS_DEGRADED

    return {
        "overall": overall,
        "counts": counts,
        "endpoints": [s.to_dict() for s in statuses],
        "timestamp": time.time(),
    }
