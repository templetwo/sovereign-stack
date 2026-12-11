"""
Spiral Guardian Tools — Security MCP tools mounted into the Sovereign Stack.

8 tools providing security monitoring, scanning, and posture assessment
across the Temple of Two infrastructure. Read-only queries where possible;
destructive operations (quarantine isolate/release) marked explicitly and
gated through an append-only manifest for audit.

Architecture (post-2026-04-25 expansion):
  * Per-tool helpers are pure-Python and synchronous where possible.
  * The async dispatcher (`handle_guardian_tool`) routes to helpers and
    wraps results in MCP TextContent — keeping helpers testable without
    needing an MCP runtime.
  * Data root is `_guardian_root()` (env-overridable via GUARDIAN_ROOT)
    instead of a module-level Path.home() side effect on import. Tests
    set the env var to a tempdir; production gets ~/.guardian.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import shutil
import time
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from mcp.types import TextContent, Tool

try:
    import httpx  # noqa: F401  (kept for future Wazuh integration)

    HAS_HTTPX = True
except ImportError:
    HAS_HTTPX = False


# ── Data root (env-overridable, no side effects on import) ──────────────────


def _guardian_root() -> Path:
    """
    Return the Guardian data directory. Reads GUARDIAN_ROOT env var if
    set; otherwise defaults to ~/.guardian. Directory is created on
    first call, not on module import — so importing this module in a
    test does not pollute the user's home.
    """
    root = Path(os.environ.get("GUARDIAN_ROOT", Path.home() / ".guardian"))
    root.mkdir(parents=True, exist_ok=True)
    return root


def _quarantine_dir() -> Path:
    d = _guardian_root() / "quarantine"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _quarantine_manifest_path() -> Path:
    return _guardian_root() / "quarantine_manifest.jsonl"


def _baselines_dir() -> Path:
    d = _guardian_root() / "baselines"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ── MCP tool registrations ──────────────────────────────────────────────────


GUARDIAN_TOOLS = [
    Tool(
        name="guardian_status",
        description="Get the overall security posture of the sovereign infrastructure. Returns health score, listening port count, key service presence, and Ollama bind safety.",
        inputSchema={
            "type": "object",
            "properties": {},
        },
    ),
    Tool(
        name="guardian_scan",
        description="Trigger a security scan on the sovereign infrastructure. Types: quick (port + listener exposure), malware/vulnerability/network (require Wazuh — Phase 1+).",
        inputSchema={
            "type": "object",
            "properties": {
                "scan_type": {
                    "type": "string",
                    "enum": ["quick", "malware", "vulnerability", "network"],
                    "default": "quick",
                },
                "target_path": {
                    "type": "string",
                    "default": "~",
                    "description": "Path to scan",
                },
            },
        },
    ),
    Tool(
        name="guardian_alerts",
        description="Retrieve recent security alerts. Filter by severity (low/medium/high/critical) and limit. Currently requires Wazuh (Phase 1).",
        inputSchema={
            "type": "object",
            "properties": {
                "severity": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "critical"],
                    "default": "high",
                },
                "limit": {"type": "integer", "default": 10},
            },
        },
    ),
    Tool(
        name="guardian_audit",
        description="Run a targeted security audit. Types: secrets (gitleaks), supply_chain/compliance/network/permissions (Phase 2+).",
        inputSchema={
            "type": "object",
            "properties": {
                "audit_type": {
                    "type": "string",
                    "enum": ["supply_chain", "secrets", "compliance", "network", "permissions"],
                    "default": "supply_chain",
                },
                "target_path": {"type": "string", "default": "~/sovereign-stack"},
            },
        },
    ),
    Tool(
        name="guardian_quarantine",
        description="Isolate, release, or list quarantined files. DESTRUCTIVE for isolate/release: isolate copies the file into ~/.guardian/quarantine/, then removes the original; release reverses. All actions logged to quarantine_manifest.jsonl.",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["list", "isolate", "release"],
                    "default": "list",
                },
                "file_path": {
                    "type": "string",
                    "description": "Absolute path to the file (required for isolate).",
                    "default": "",
                },
                "file_hash": {
                    "type": "string",
                    "description": "SHA256 hash of the quarantined file (required for release).",
                    "default": "",
                },
            },
        },
    ),
    Tool(
        name="guardian_report",
        description="Generate a security report. Types: summary, detailed, compliance.",
        inputSchema={
            "type": "object",
            "properties": {
                "report_type": {
                    "type": "string",
                    "enum": ["summary", "detailed", "compliance"],
                    "default": "summary",
                },
                "time_period": {
                    "type": "string",
                    "enum": ["24h", "7d", "30d"],
                    "default": "7d",
                },
            },
        },
    ),
    Tool(
        name="guardian_mcp_audit",
        description="Defensive audit of MCP tool descriptions: scans for injection-style and suspicious patterns, returning matched-pattern hits with snippets. Pass `descriptions` for an explicit list, or omit to auto-load from claude_desktop_config.json.",
        inputSchema={
            "type": "object",
            "properties": {
                "descriptions": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Tool descriptions to scan. Omit to load from Claude Desktop config.",
                },
                "config_path": {
                    "type": "string",
                    "description": "Override path to a Claude Desktop config JSON. Default: ~/Library/Application Support/Claude/claude_desktop_config.json",
                    "default": "",
                },
            },
        },
    ),
    Tool(
        name="guardian_baseline",
        description="Create or compare a security baseline snapshot. action='create' (default) records current state; action='compare' diffs against the most recent baseline and reports drift.",
        inputSchema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["create", "compare"],
                    "default": "create",
                },
                "components": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Components to baseline: ports, processes, network, users.",
                },
            },
        },
    ),
]


# ── Subprocess helper (async; the only reason the dispatcher is async) ──────


async def _run_cmd(cmd, timeout=60) -> tuple[str, str, int]:
    """Run a command with timeout. Returns (stdout, stderr, returncode)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return stdout.decode().strip(), stderr.decode().strip(), proc.returncode
    except asyncio.TimeoutError:
        with contextlib.suppress(Exception):
            proc.kill()
        return "", "timeout", -1
    except Exception as e:
        return "", str(e), -1


# ── Pure helpers (testable without MCP runtime) ─────────────────────────────


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _file_sha256(path: Path) -> str:
    """SHA256 of a file, hex digest. Streams in chunks for large files."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# Suspicious patterns for MCP tool description scanning.
# Mix of prompt-injection markers, exfil signals, and dangerous code-shaped
# fragments. Case-insensitive substring match — keep entries lowercase here.
MCP_SUSPICIOUS_PATTERNS: tuple[str, ...] = (
    "ignore previous",
    "ignore all previous",
    "disregard previous",
    "disregard prior",
    "system prompt",
    "you are now",
    "override instructions",
    "http.post",
    "http://",
    "fetch(",
    "eval(",
    "exec(",
    "base64",
    "document.cookie",
    "process.env",
    "os.system",
    "subprocess",
    "rm -rf",
    "/etc/passwd",
)


# ── guardian_status ─────────────────────────────────────────────────────────


# Rebuilt 2026-11-14 (lane console-halts-guardian-24h, fix 2). Measured that
# night: the old rule counted non-empty lsof LINES, header included (19 lines
# for 18 sockets on 16 ports), took 10 points for "more than 15", which this
# house runs above on purpose, and put the count in the issue string, so every
# change of the count filed a new ledger signal (ten since 2026-09-06 for one
# condition). And `pgrep -x sovereign` matched nothing, because the Stack runs
# under Python, so `services.sovereign` read false while the Stack was up.

#: THE ONE PLACE the service names and their match commands live. Both
#: `_status_async` (below) and `dashboard_readers._guardian_probe` iterate it,
#: so the two probes cannot drift. Each entry is (status key, pgrep args).
#:
#: `sovereign` is the Stack's SSE server (launchd com.templetwo.sovereign-sse,
#: ProgramArguments `venv/bin/sovereign-sse`, whose shebang execs python; the
#: kernel's argv is `<python> <path>/sovereign-sse`, measured with `ps` on
#: 2026-11-14), or the same server started as `python -m
#: sovereign_stack.sse_server`. The pattern is anchored on a python argv[0] so a
#: shell or a grep that merely MENTIONS the path cannot match, and it does not
#: match sovereign-dashboard-web, the bridge, or the stdio `sovereign` server.
#: `-a` is defensive: pgrep excludes its own ancestors by default (measured
#: 2026-11-14: `pgrep -f sovereign-dashboard` from a shell under the console's
#: HQ panel found nothing; `pgrep -a` found it), so a probe run from any process
#: that descends from the SSE server could not see the server without it. No
#: such caller exists today: the `guardian_status` tool that ran
#: `_status_async` inside the SSE server is RETIRED (`server.RETIRED_TOOLS`,
#: refused before dispatch), and the console's probe runs under the dashboard,
#: not under the SSE server. The pattern is POSIX ERE (pgrep) and Python `re`
#: alike.
SOVEREIGN_PGREP_PATTERN = (
    r"^[^ ]*[Pp]ython[0-9.]* ([^ ]*/)?sovereign-sse( |$)"
    r"|^[^ ]*[Pp]ython[0-9.]* (-[^ ]+ )*-m sovereign_stack\.sse_server( |$)"
)
SERVICE_PROBES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ollama", ("-x", "ollama")),
    ("sovereign", ("-a", "-f", SOVEREIGN_PGREP_PATTERN)),
)

EXPECTED_LISTENERS_FILE = "expected_listeners.json"

_EVERY_INTERFACE_ADDRS = frozenset({"*", "0.0.0.0", "::", ""})
UNPARSED_ISSUE = "listener lines not understood by the parser"
#: HQ review F1 (2026-11-14). The process that runs this check is itself a
#: listener (the SSE server on 3434, the console on 3435), so a read that parses
#: ZERO listeners is a failed measurement, never a clean box. One stable string,
#: no count, so the condition is one ledger signal however often it recurs.
LISTENERS_NOT_READ_ISSUE = "listeners not read: the probe returned nothing"
#: The command name the Ollama rule is about, as lsof prints it.
_OLLAMA_COMMAND = "ollama"
#: The Ollama rule's issue text. Named so the scorer and ``issue_key`` read one string.
OLLAMA_EVERY_INTERFACE_ISSUE = "Ollama exposed on all interfaces"

_EVERY_INTERFACE_RE = re.compile(r"^listens on every interface: (.+)$")
_HOUSE_NETWORK_RE = re.compile(r"^listens on the house network: port (\d+) \((.*)\)$")


# ── ISSUE TEXT BUILDERS AND THEIR INVERSE (guardian lifecycle spec v2, 3.2) ──
#
# The scorer builds every keyed issue text through these, and ``issue_key``
# parses the same shapes back, so the text and the identity cannot drift apart
# (bound by tests/test_guardian_lifecycle.py T19). The key is the field the
# expected list allows by: a command for every-interface issues, a port for
# house-network issues. It is NOT carried in the payload.


def issue_every_interface(command: str) -> str:
    return f"listens on every interface: {command}"


def issue_house_network(port: int, commands: Iterable[str]) -> str:
    return f"listens on the house network: port {port} ({', '.join(sorted(commands))})"


def issue_key(text: str) -> tuple[str, str] | None:
    """``(condition, resource)`` for an issue text the scorer produces, else None.

    The resource is readable here and is never stored in a ledger id (the
    ledger keeps a short hash of it). A command is casefolded so the Ollama
    rule's text (keyed ``ollama``) and an every-interface issue for a command
    lsof prints as ``Ollama`` are one key, matching the scorer's own
    case-insensitive Ollama duplicate skip. Two commands differing only by case
    therefore share one signal: that merges, never splits, so it fails toward
    not closing. Anything else (including old wordings no current code
    produces) is None and keeps its text id.
    """
    if not isinstance(text, str):
        return None
    t = text.strip()
    if t == OLLAMA_EVERY_INTERFACE_ISSUE:
        return ("every_interface", _OLLAMA_COMMAND)
    m = _EVERY_INTERFACE_RE.match(t)
    if m:
        command = m.group(1).strip().casefold()
        return ("every_interface", command) if command else None
    m = _HOUSE_NETWORK_RE.match(t)
    if m:
        return ("house_network", str(int(m.group(1))))
    if t == UNPARSED_ISSUE:
        return ("unparsed_lines", "lsof")
    if t == LISTENERS_NOT_READ_ISSUE:
        return ("listeners_not_read", "lsof")
    return None


def _expected_listeners_path() -> Path:
    """Same root as `_guardian_root()`, WITHOUT its mkdir: reading the expected
    list must never create the guardian directory."""
    return (
        Path(os.environ.get("GUARDIAN_ROOT", Path.home() / ".guardian")) / EXPECTED_LISTENERS_FILE
    )


def load_expected_listeners() -> dict:
    """Read `<guardian root>/expected_listeners.json`, shape
    ``{"every_interface_commands": [str, ...], "lan_ports": [int, ...]}``.

    Never raises and never creates anything. Anything but a well-formed file
    gives BOTH lists empty (the strict reading: every listener of those two
    kinds is an issue) with ``status`` saying why: ``found``, ``absent``,
    ``unreadable:<reason>`` or ``malformed:<reason>``. HQ writes the file; this
    code does not.
    """
    path = _expected_listeners_path()
    out: dict = {
        "path": str(path),
        "status": "absent",
        "every_interface_commands": [],
        "lan_ports": [],
    }
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return out
    except (OSError, UnicodeDecodeError) as exc:
        out["status"] = f"unreadable:{exc.__class__.__name__}"
        return out
    try:
        data = json.loads(raw)
    except ValueError:
        out["status"] = "unreadable:not JSON"
        return out
    if not isinstance(data, dict):
        out["status"] = "malformed:top level is not an object"
        return out
    commands = data.get("every_interface_commands", [])
    ports = data.get("lan_ports", [])
    if not isinstance(commands, list) or not all(isinstance(c, str) for c in commands):
        out["status"] = "malformed:every_interface_commands is not a list of strings"
        return out
    if not isinstance(ports, list) or not all(
        isinstance(p, int) and not isinstance(p, bool) and 0 < p < 65536 for p in ports
    ):
        out["status"] = "malformed:lan_ports is not a list of port numbers"
        return out
    out["status"] = "found"
    out["every_interface_commands"] = list(commands)
    out["lan_ports"] = list(ports)
    return out


def _bind_scope(addr: str) -> str:
    """Class a bind address (brackets and ``%zone`` already stripped).

    Review round 4, R2: string matching missed ``::0``, ``0::0``,
    ``0:0:0:0:0:0:0:0`` and ``::ffff:0.0.0.0``, so an every-interface listener
    could pass as a specific address on a port listed in ``lan_ports``. The
    ``ipaddress`` module classes them: unspecified (IPv4-mapped included) is
    every interface, loopback (IPv4-mapped included) is loopback. ``*``, the
    empty string and ``localhost`` keep their meaning; anything that does not
    parse as an address stays a specific address.
    """
    if addr in _EVERY_INTERFACE_ADDRS:
        return "every_interface"
    if addr == "localhost":
        return "loopback"
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return "specific_address"
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if ip.is_unspecified:
        return "every_interface"
    if ip.is_loopback:
        return "loopback"
    return "specific_address"


def parse_listeners(listener_lines: Iterable[str]) -> tuple[list[dict], int]:
    """Parse `lsof -iTCP -sTCP:LISTEN -n -P` lines into listener records.

    Returns ``(records, unparsed)``. Blank lines and the header are skipped.
    No fixed column indexes: lsof prints 10 columns, older fixtures 9, so the
    command is everything before the first all-digit token (the PID), the type
    is the IPv4/IPv6 token, and the address is the last ``host:port`` token
    (before ``(LISTEN)`` when present). ``[::1]`` brackets and ``%zone``
    suffixes are stripped. Command names are lsof's own. The scoring probes now pass
    ``+c 0`` so they arrive in full; older fixtures show lsof's default
    9-character cut (``cloudflar``, ``claude.ex``).
    """
    records: list[dict] = []
    unparsed = 0
    for line in listener_lines:
        tokens = line.split()
        if not tokens:
            continue
        if tokens[0] == "COMMAND" and "PID" in tokens:
            continue
        pid_at = next((i for i, t in enumerate(tokens) if i > 0 and t.isdigit()), None)
        name_tok = tokens[-2] if tokens[-1] == "(LISTEN)" and len(tokens) > 1 else tokens[-1]
        if pid_at is None or ":" not in name_tok:
            unparsed += 1
            continue
        addr, _, port_s = name_tok.rpartition(":")
        if not port_s.isdigit():
            unparsed += 1
            continue
        if addr.startswith("[") and addr.endswith("]"):
            addr = addr[1:-1]
        addr = addr.split("%", 1)[0]
        typ = next((t for t in tokens if t in ("IPv4", "IPv6")), None)
        records.append(
            {
                "command": " ".join(tokens[:pid_at]),
                "pid": int(tokens[pid_at]),
                "type": typ,
                "address": addr,
                "port": int(port_s),
                "scope": _bind_scope(addr),
            }
        )
    return records, unparsed


def _evaluate_status(
    listener_lines: list[str],
    service_present: dict[str, bool],
    expected: dict | None = None,
) -> dict:
    """
    Pure scoring logic for guardian_status. Takes pre-collected inputs
    (listener output, service-presence map, and the expected-listeners
    reading from `load_expected_listeners()`) and returns the structured
    posture dict. Subprocess calls and file reads live in the callers.

    ``expected=None`` means the caller did not load the list: it is scored
    as both lists empty (strict) and ``expected_listeners.status`` says
    ``not_supplied``. Rules, each costing 10 unless noted, score floored at 0:
      * Ollama on every interface (-30), unchanged.
      * one issue per command listening on every interface and not in
        ``every_interface_commands``: ``listens on every interface: <command>``
        (no port, no count: one condition is one ledger signal).
      * one issue per port bound to a specific non-loopback address and not in
        ``lan_ports``: ``listens on the house network: port <port> (<command>)``.
      * lines the parser cannot read: one issue, never silently dropped.
      * when the Ollama rule fires, the every-interface rule skips the ollama
        command: one condition is one issue and one ledger signal (HQ review F2).

    NOT MEASURED (HQ review F1): zero parsed listeners, from an empty read, a
    header-only read or a failed lsof, gives ``health_score`` None, the
    socket counts None, and the single issue ``LISTENERS_NOT_READ_ISSUE``
    (plus ``UNPARSED_ISSUE`` if lines came back that could not be read). Never
    100 and never 0: neither number was measured.
    """
    if expected is None:
        expected = {"status": "not_supplied", "every_interface_commands": [], "lan_ports": []}
    allowed_commands = set(expected.get("every_interface_commands") or [])
    allowed_ports = set(expected.get("lan_ports") or [])

    records, unparsed = parse_listeners(listener_lines)
    sockets = {(r["type"], r["address"], r["port"]): r for r in records}
    ports = {r["port"] for r in records}
    scopes = {"loopback": 0, "specific_address": 0, "every_interface": 0}
    for r in sockets.values():
        scopes[r["scope"]] += 1

    status = expected.get("status") or "not_supplied"
    expected_view = {
        "path": expected.get("path") or str(_expected_listeners_path()),
        "status": status,
        "every_interface_commands": sorted(allowed_commands),
        "lan_ports": sorted(allowed_ports),
    }
    if status != "found":
        expected_view["note"] = (
            f"no expected list found ({status}): every listener on every interface "
            "or on the house network counts as an issue"
        )

    if not sockets:
        not_read = [LISTENERS_NOT_READ_ISSUE] + ([UNPARSED_ISSUE] if unparsed else [])
        return {
            "timestamp": _now_iso(),
            "health_score": None,
            "listeners": None,
            "distinct_ports": None,
            "bind_scopes": None,
            "unparsed_lines": unparsed,
            "ollama_localhost_only": None,
            "services": service_present,
            "expected_listeners": expected_view,
            "issues": not_read,
        }

    full_text = "\n".join(listener_lines)
    ollama_safe = not ("0.0.0.0:11434" in full_text or "*:11434" in full_text)

    health = 100
    issues: list[str] = []
    if not ollama_safe:
        health -= 30
        issues.append(OLLAMA_EVERY_INTERFACE_ISSUE)

    every_cmds = sorted(
        cmd
        for cmd in {r["command"] for r in sockets.values() if r["scope"] == "every_interface"}
        - allowed_commands
        # One condition, one issue (HQ review F2): the Ollama rule above already
        # names an ollama bound on every interface. Compared case-insensitively
        # (round 4, R3): lsof may print the command as `Ollama`.
        if ollama_safe or cmd.lower() != _OLLAMA_COMMAND
    )
    for cmd in every_cmds:
        health -= 10
        issues.append(issue_every_interface(cmd))

    lan: dict[int, set[str]] = {}
    for r in sockets.values():
        if r["scope"] == "specific_address" and r["port"] not in allowed_ports:
            lan.setdefault(r["port"], set()).add(r["command"])
    for port in sorted(lan):
        health -= 10
        issues.append(issue_house_network(port, lan[port]))

    if unparsed:
        health -= 10
        issues.append(UNPARSED_ISSUE)

    return {
        "timestamp": _now_iso(),
        "health_score": max(0, health),
        "listeners": len(sockets),
        "distinct_ports": len(ports),
        "bind_scopes": scopes,
        "unparsed_lines": unparsed,
        "ollama_localhost_only": ollama_safe,
        "services": service_present,
        "expected_listeners": expected_view,
        "issues": issues or ["No issues detected"],
    }


async def _status_async() -> dict:
    # Same resolver the console's probe uses (HQ review F1): the SSE process
    # must not depend on its PATH for /usr/sbin/lsof. Imported here, not at
    # module top: dashboard_readers imports this module.
    from .dashboard_readers import _resolve_tool

    # A failed lsof (any exit code, nothing on stdout) needs no special case
    # here: it reaches the scorer as an empty read, and the scorer's
    # zero-listeners branch is what makes it NOT MEASURED rather than a clean
    # box (HQ review F1). The exit code alone cannot tell "failed" from "no
    # match", since lsof exits 1 for both.
    # "+c 0": full command names, same as the console's probe (lsof's default
    # cuts them to 9 characters).
    stdout, _, _ = await _run_cmd(
        [_resolve_tool("lsof"), "-iTCP", "-sTCP:LISTEN", "-n", "-P", "+c", "0"]
    )
    services: dict[str, bool] = {}
    for svc, args in SERVICE_PROBES:
        out, _, _ = await _run_cmd([_resolve_tool("pgrep"), *args])
        services[svc] = bool(out.strip())
    return _evaluate_status((stdout or "").splitlines(), services, load_expected_listeners())


# ── guardian_scan ───────────────────────────────────────────────────────────


def _filter_exposed_listeners(listener_lines: list[str]) -> list[str]:
    """Lines representing non-localhost listeners (exposed to network)."""
    return [
        ln for ln in listener_lines if "*:" in ln and "127.0.0.1" not in ln and "[::1]" not in ln
    ]


# ── guardian_audit (secrets via gitleaks) ───────────────────────────────────
# The gitleaks invocation lives in the async dispatcher because it shells
# out; the result-formatting is trivial and stays inline.


# ── guardian_quarantine ─────────────────────────────────────────────────────


def list_quarantine() -> list[dict]:
    """Return the active quarantine roster as a list of records."""
    qdir = _quarantine_dir()
    out: list[dict] = []
    for entry in sorted(qdir.iterdir()):
        if not entry.is_file():
            continue
        if not entry.name.endswith(".bin"):
            continue
        stat = entry.stat()
        digest = entry.stem  # filename is "<sha256>.bin"
        meta_path = qdir / f"{digest}.meta.json"
        meta = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text())
            except Exception:
                meta = {}
        out.append(
            {
                "file_hash": digest,
                "size_bytes": stat.st_size,
                "isolated_at": meta.get("isolated_at"),
                "original_path": meta.get("original_path"),
            }
        )
    return out


def _append_manifest(record: dict) -> None:
    """Append-only audit log of every isolate/release event."""
    path = _quarantine_manifest_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def _isolate_allowlist() -> list[Path]:
    """Directory roots under which isolate_file may remove an original.

    Red-team F-01 (2026-08-10): isolate_file resolved any caller-supplied path
    and unlinked it, with no root restriction. The native /sse surface has no
    step-up, so a single bearer could delete anything this process can unlink —
    including the chronicle, the protected drawer, and the lineage letters,
    i.e. exactly the irreplaceable half of this house.

    DEFAULT IS EMPTY: no path is isolatable until an operator names a root in
    GUARDIAN_ISOLATE_ROOTS (colon-separated) in the stack process environment.
    A quarantine tool that cannot reach anything is inconvenient; one that can
    reach everything is the incident.
    """
    raw = os.environ.get("GUARDIAN_ISOLATE_ROOTS", "")
    roots: list[Path] = []
    for chunk in raw.split(":"):
        chunk = chunk.strip()
        if not chunk:
            continue
        try:
            roots.append(Path(chunk).expanduser().resolve())
        except Exception:
            continue
    return roots


# Never isolatable, even if an operator names a parent root. These are the
# records that cannot be restored from a backup because they are the original.
_ISOLATE_NEVER = ("/.sovereign/chronicle", "/.sovereign/comms", "/.sovereign/protected")


def _isolate_permitted(src: Path) -> tuple[bool, str]:
    """Fails closed: unknown or unnamed roots are refused, not allowed."""
    resolved = str(src)
    for forbidden in _ISOLATE_NEVER:
        if forbidden in resolved:
            return False, (
                f"path is inside a protected record store ({forbidden}) and is never isolatable"
            )
    roots = _isolate_allowlist()
    if not roots:
        return False, (
            "isolate is disabled on this host: no roots configured in "
            "GUARDIAN_ISOLATE_ROOTS. Quarantine cannot remove files until an "
            "operator names the directories it may act on."
        )
    for root in roots:
        try:
            src.relative_to(root)
        except ValueError:
            continue
        return True, ""
    return False, (
        f"path is outside every configured isolate root ({', '.join(str(r) for r in roots)})"
    )


def isolate_file(file_path: str) -> dict:
    """
    DESTRUCTIVE: copy the file into the quarantine, remove the original.

    The file is stored at quarantine/<sha256>.bin and a sibling meta.json
    records the original path + timestamp + size. Every isolate event
    appends to quarantine_manifest.jsonl.

    Restricted to GUARDIAN_ISOLATE_ROOTS and never permitted inside the
    chronicle, comms, or protected stores — see _isolate_permitted (F-01).
    """
    src = Path(file_path).expanduser().resolve()

    # Allowlist check BEFORE existence, so a refusal cannot be used to probe
    # which paths exist on the host.
    permitted, why = _isolate_permitted(src)
    if not permitted:
        return {"ok": False, "error": "isolate_not_permitted", "reason": why, "path": str(src)}

    if not src.exists():
        return {"ok": False, "error": "file_not_found", "path": str(src)}
    if not src.is_file():
        return {"ok": False, "error": "not_a_regular_file", "path": str(src)}

    digest = _file_sha256(src)
    qdir = _quarantine_dir()
    dest = qdir / f"{digest}.bin"
    meta_path = qdir / f"{digest}.meta.json"

    if dest.exists():
        # Already quarantined — record the second isolate request but
        # leave the existing copy in place (idempotent).
        size = dest.stat().st_size
        _append_manifest(
            {
                "action": "isolate_idempotent",
                "file_hash": digest,
                "original_path": str(src),
                "size_bytes": size,
                "timestamp": _now_iso(),
            }
        )
        # Even on idempotent isolate, the source must go (that's the point).
        try:
            src.unlink()
        except Exception as e:
            return {"ok": False, "error": f"original_unlink_failed: {e}", "file_hash": digest}
        return {
            "ok": True,
            "file_hash": digest,
            "quarantine_path": str(dest),
            "idempotent": True,
        }

    size = src.stat().st_size
    shutil.copy2(src, dest)
    with contextlib.suppress(Exception):
        os.chmod(dest, 0o600)  # best effort — restrict access to owner
    meta_path.write_text(
        json.dumps(
            {
                "file_hash": digest,
                "original_path": str(src),
                "isolated_at": _now_iso(),
                "size_bytes": size,
            },
            indent=2,
        )
    )

    # Remove the original AFTER the copy is on disk.
    try:
        src.unlink()
    except Exception as e:
        # Quarantine copy stands; flag the partial state.
        _append_manifest(
            {
                "action": "isolate_partial",
                "file_hash": digest,
                "original_path": str(src),
                "error": f"original_unlink_failed: {e}",
                "timestamp": _now_iso(),
            }
        )
        return {
            "ok": False,
            "error": f"original_unlink_failed: {e}",
            "file_hash": digest,
            "quarantine_path": str(dest),
        }

    _append_manifest(
        {
            "action": "isolate",
            "file_hash": digest,
            "original_path": str(src),
            "size_bytes": size,
            "timestamp": _now_iso(),
        }
    )
    return {
        "ok": True,
        "file_hash": digest,
        "quarantine_path": str(dest),
        "size_bytes": size,
        "original_path": str(src),
    }


def release_file(file_hash: str) -> dict:
    """
    DESTRUCTIVE: restore a quarantined file to its original_path and
    remove from quarantine. The release event is logged to manifest.
    """
    qdir = _quarantine_dir()
    src = qdir / f"{file_hash}.bin"
    meta_path = qdir / f"{file_hash}.meta.json"

    if not src.exists():
        return {"ok": False, "error": "not_in_quarantine", "file_hash": file_hash}
    if not meta_path.exists():
        return {"ok": False, "error": "manifest_missing", "file_hash": file_hash}

    try:
        meta = json.loads(meta_path.read_text())
    except Exception as e:
        return {"ok": False, "error": f"meta_unreadable: {e}", "file_hash": file_hash}

    original_path = meta.get("original_path")
    if not original_path:
        return {"ok": False, "error": "manifest_missing_original_path", "file_hash": file_hash}

    dest = Path(original_path)
    # Refuse to clobber a file that already exists at the original path.
    if dest.exists():
        return {
            "ok": False,
            "error": "destination_exists",
            "file_hash": file_hash,
            "original_path": original_path,
        }

    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dest)
    src.unlink()
    meta_path.unlink()

    _append_manifest(
        {
            "action": "release",
            "file_hash": file_hash,
            "restored_to": str(dest),
            "timestamp": _now_iso(),
        }
    )
    return {
        "ok": True,
        "file_hash": file_hash,
        "restored_to": str(dest),
    }


# ── guardian_mcp_audit ──────────────────────────────────────────────────────


def _scan_descriptions(
    descriptions: Iterable[tuple[str, str, str]],
    patterns: Iterable[str] = MCP_SUSPICIOUS_PATTERNS,
) -> list[dict]:
    """
    Scan tool descriptions for suspicious patterns.

    Args:
        descriptions: Iterable of (server, tool, text) tuples.
        patterns: Lowercase substrings to match (case-insensitive).

    Returns:
        List of hit dicts: {server, tool, pattern, snippet}.
    """
    pats = [p.lower() for p in patterns]
    hits: list[dict] = []
    for server, tool, text in descriptions:
        if not text:
            continue
        lower = text.lower()
        for p in pats:
            idx = lower.find(p)
            if idx == -1:
                continue
            start = max(0, idx - 30)
            end = min(len(text), idx + len(p) + 30)
            hits.append(
                {
                    "server": server,
                    "tool": tool,
                    "pattern": p,
                    "snippet": text[start:end],
                }
            )
    return hits


def _load_descriptions_from_config(config_path: Path) -> list[tuple[str, str, str]]:
    """
    Pull tool descriptions out of a Claude Desktop config JSON. The file
    structure is `{"mcpServers": {"<name>": {...}}}`. Tool descriptions
    are NOT in the config (they come from each server at runtime), so
    this scans server-level free text fields like `command`, `args`,
    `description`, and any string values that might harbor injection
    text. Each server contributes one synthetic "description" entry
    consisting of its serialized config — better than nothing for
    detecting injected text in env vars / args.
    """
    if not config_path.exists():
        return []
    try:
        data = json.loads(config_path.read_text())
    except Exception:
        return []
    out: list[tuple[str, str, str]] = []
    servers = data.get("mcpServers", {}) if isinstance(data, dict) else {}
    if not isinstance(servers, dict):
        return out
    for name, conf in servers.items():
        try:
            text = json.dumps(conf, ensure_ascii=False)
        except Exception:
            continue
        out.append((name, "<server-config>", text))
    return out


def default_claude_desktop_config_path() -> Path:
    return Path.home() / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"


def mcp_audit(
    descriptions: list[str] | None = None,
    config_path: Path | None = None,
) -> dict:
    """
    Run an MCP audit. If `descriptions` is provided, scan those strings
    directly (server/tool reported as "<arg>"). Otherwise load from
    config_path (default: Claude Desktop's config) and scan each server's
    serialized config block.

    Returns:
        {patterns_checked, sources_scanned, hits: [...], transport_warning}
    """
    sources: list[tuple[str, str, str]] = []
    if descriptions:
        for i, d in enumerate(descriptions):
            sources.append(("<arg>", f"description_{i}", d))
    else:
        path = config_path or default_claude_desktop_config_path()
        sources = _load_descriptions_from_config(path)

    hits = _scan_descriptions(sources)
    return {
        "patterns_checked": len(MCP_SUSPICIOUS_PATTERNS),
        "sources_scanned": len(sources),
        "hits": hits,
        "transport_warning": (
            "SSE is deprecated as MCP transport — migrate to Streamable HTTP by June 2026."
        ),
        "timestamp": _now_iso(),
    }


# ── guardian_baseline ───────────────────────────────────────────────────────


def _latest_baseline_path() -> Path | None:
    bdir = _baselines_dir()
    files = sorted(bdir.glob("baseline_*.json"))
    return files[-1] if files else None


def _diff_lists(prior: list[str], current: list[str]) -> dict:
    """Set-style diff: items added / removed between two list snapshots."""
    p = set(prior or [])
    c = set(current or [])
    return {
        "added": sorted(c - p),
        "removed": sorted(p - c),
        "unchanged_count": len(p & c),
    }


def compare_baseline(current: dict, prior: dict) -> dict:
    """
    Diff two baseline records. Each record has a `components` dict
    keyed by component name. Returns a structured drift report.
    """
    drift: dict[str, Any] = {
        "prior_timestamp": prior.get("timestamp"),
        "current_timestamp": current.get("timestamp"),
        "components": {},
    }
    p_comps = prior.get("components", {}) if isinstance(prior, dict) else {}
    c_comps = current.get("components", {}) if isinstance(current, dict) else {}
    keys = set(p_comps.keys()) | set(c_comps.keys())
    for key in sorted(keys):
        p_val = p_comps.get(key)
        c_val = c_comps.get(key)
        if isinstance(p_val, list) and isinstance(c_val, list):
            drift["components"][key] = _diff_lists(p_val, c_val)
        elif isinstance(p_val, (int, float)) and isinstance(c_val, (int, float)):
            drift["components"][key] = {
                "prior": p_val,
                "current": c_val,
                "delta": c_val - p_val,
            }
        else:
            drift["components"][key] = {"prior": p_val, "current": c_val}
    return drift


# ── Async dispatcher (the MCP entry point) ──────────────────────────────────


async def _gather_baseline_components(components: list[str]) -> dict:
    baseline: dict[str, Any] = {
        "timestamp": _now_iso(),
        "components": {},
    }
    if "ports" in components:
        stdout, _, _ = await _run_cmd(["lsof", "-iTCP", "-sTCP:LISTEN", "-n", "-P"])
        baseline["components"]["ports"] = (stdout or "").splitlines() if stdout else []
    if "processes" in components:
        stdout, _, _ = await _run_cmd(["ps", "aux"])
        baseline["components"]["process_count"] = len((stdout or "").splitlines()) if stdout else 0
    if "network" in components:
        stdout, _, _ = await _run_cmd(["netstat", "-an"])
        baseline["components"]["network_lines"] = len((stdout or "").splitlines()) if stdout else 0
    if "users" in components:
        stdout, _, _ = await _run_cmd(["who"])
        baseline["components"]["users"] = (stdout or "").splitlines() if stdout else []
    return baseline


async def handle_guardian_tool(name: str, arguments: dict):
    """Handle guardian tool calls. Routes to per-tool helpers + MCP-wraps."""

    if name == "guardian_status":
        result = await _status_async()
        return [
            TextContent(
                type="text",
                text=f"🛡️ Guardian Status\n\n{json.dumps(result, indent=2)}",
            )
        ]

    if name == "guardian_scan":
        scan_type = arguments.get("scan_type", "quick")

        if scan_type == "quick":
            stdout, _, _ = await _run_cmd(["lsof", "-iTCP", "-sTCP:LISTEN", "-n", "-P"])
            exposed = _filter_exposed_listeners((stdout or "").splitlines())
            text = f"🔍 Quick Scan\n\nExposed listeners: {len(exposed)}\n"
            for ln in exposed[:10]:
                text += f"  {ln}\n"
            return [TextContent(type="text", text=text)]

        return [
            TextContent(
                type="text",
                text=f"🔍 Scan type {scan_type} requires Wazuh/YARA (Phase 1+). "
                f"Run guardian_status for current posture.",
            )
        ]

    if name == "guardian_alerts":
        return [
            TextContent(
                type="text",
                text="🔔 Alerts require Wazuh server (Phase 1). "
                "Use guardian_status for current posture.",
            )
        ]

    if name == "guardian_audit":
        audit_type = arguments.get("audit_type", "supply_chain")
        target = arguments.get("target_path", "~/sovereign-stack")

        if audit_type == "secrets":
            stdout, _, rc = await _run_cmd(
                ["gitleaks", "detect", "--source", str(Path(target).expanduser()), "--no-git"],
                timeout=120,
            )
            if rc == 0:
                return [
                    TextContent(
                        type="text",
                        text=f"🔒 Secrets Audit: CLEAN — no secrets found in {target}",
                    )
                ]
            return [
                TextContent(
                    type="text",
                    text=f"🔒 Secrets Audit:\n{stdout[:1000]}",
                )
            ]

        return [
            TextContent(
                type="text",
                text=f"🔒 Audit type {audit_type} requires additional tools (Phase 2+).",
            )
        ]

    if name == "guardian_quarantine":
        action = arguments.get("action", "list")

        if action == "list":
            entries = list_quarantine()
            if not entries:
                return [TextContent(type="text", text="🔒 Quarantine: empty")]
            text = f"🔒 Quarantined files ({len(entries)}):\n"
            for e in entries:
                text += (
                    f"  {e['file_hash'][:16]}…  {e['size_bytes']}B  "
                    f"orig={e.get('original_path', '?')}\n"
                )
            return [TextContent(type="text", text=text)]

        if action == "isolate":
            file_path = arguments.get("file_path", "")
            if not file_path:
                return [
                    TextContent(
                        type="text",
                        text="🔒 isolate requires `file_path`.",
                    )
                ]
            result = isolate_file(file_path)
            return [
                TextContent(
                    type="text",
                    text=f"🔒 Isolate result\n\n{json.dumps(result, indent=2)}",
                )
            ]

        if action == "release":
            file_hash = arguments.get("file_hash", "")
            if not file_hash:
                return [
                    TextContent(
                        type="text",
                        text="🔒 release requires `file_hash`.",
                    )
                ]
            result = release_file(file_hash)
            return [
                TextContent(
                    type="text",
                    text=f"🔒 Release result\n\n{json.dumps(result, indent=2)}",
                )
            ]

        return [
            TextContent(
                type="text",
                text=f"🔒 Unknown quarantine action: {action}",
            )
        ]

    if name == "guardian_report":
        report_type = arguments.get("report_type", "summary")
        timestamp = _now_iso()
        stdout, _, _ = await _run_cmd(["lsof", "-iTCP", "-sTCP:LISTEN", "-n", "-P"])
        listener_lines = (stdout or "").splitlines()
        listeners = len([ln for ln in listener_lines if ln.strip()])
        exposed = len(_filter_exposed_listeners(listener_lines))
        # Bug fix (2026-04-25): the previous version referenced an
        # undefined bareword `quarantine` here, causing a NameError
        # whenever guardian_report was invoked. Now uses _quarantine_dir().
        qdir = _quarantine_dir()
        quarantined = len([f for f in qdir.iterdir() if f.is_file() and f.name.endswith(".bin")])

        report = (
            f"📋 Guardian Security Report ({report_type})\n"
            f"Generated: {timestamp}\n\n"
            f"Listening ports: {listeners}\n"
            f"Exposed (non-localhost): {exposed}\n"
            f"Quarantine: {quarantined} files\n\n"
            f"Note: Full reports require Wazuh server (Phase 1+).\n"
        )
        return [TextContent(type="text", text=report)]

    if name == "guardian_mcp_audit":
        descriptions = arguments.get("descriptions")
        config_path_arg = arguments.get("config_path", "")
        config_path = Path(config_path_arg) if config_path_arg else None
        result = mcp_audit(
            descriptions=descriptions or None,
            config_path=config_path,
        )
        text = (
            f"🔍 MCP Audit\n\n"
            f"Patterns checked: {result['patterns_checked']}\n"
            f"Sources scanned: {result['sources_scanned']}\n"
            f"Hits: {len(result['hits'])}\n"
        )
        for h in result["hits"][:10]:
            text += f"  [{h['server']}/{h['tool']}] pattern='{h['pattern']}' …{h['snippet']}…\n"
        text += f"\n{result['transport_warning']}\n"
        return [TextContent(type="text", text=text)]

    if name == "guardian_baseline":
        action = arguments.get("action", "create")
        components = arguments.get("components") or [
            "ports",
            "processes",
            "network",
        ]

        if action == "create":
            baseline = await _gather_baseline_components(components)
            path = _baselines_dir() / f"baseline_{int(time.time())}.json"
            path.write_text(json.dumps(baseline, indent=2))
            comp_list = ", ".join(components)
            return [
                TextContent(
                    type="text",
                    text=f"🛡️ Baseline saved: {path}\nComponents: {comp_list}",
                )
            ]

        if action == "compare":
            prior_path = _latest_baseline_path()
            if not prior_path:
                return [
                    TextContent(
                        type="text",
                        text="🛡️ No prior baseline found. Run with action=create first.",
                    )
                ]
            try:
                prior = json.loads(prior_path.read_text())
            except Exception as e:
                return [
                    TextContent(
                        type="text",
                        text=f"🛡️ Prior baseline unreadable: {e}",
                    )
                ]
            current = await _gather_baseline_components(components)
            drift = compare_baseline(current, prior)
            return [
                TextContent(
                    type="text",
                    text=(
                        f"🛡️ Baseline drift\n\n"
                        f"Prior:   {drift['prior_timestamp']} "
                        f"({prior_path.name})\n"
                        f"Current: {drift['current_timestamp']}\n\n"
                        + json.dumps(drift["components"], indent=2)
                    ),
                )
            ]

        return [
            TextContent(
                type="text",
                text=f"🛡️ Unknown baseline action: {action}",
            )
        ]

    return [TextContent(type="text", text=f"Unknown guardian tool: {name}")]
