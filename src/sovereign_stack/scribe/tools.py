"""Chronicle-read toolset for the Haiku scribe.

Per Anthony's directive 2026-05-19: the scribe gets tool access so it
can dig beyond its boot context. The iPhone-seat review (2026-05-19
06:41 UTC) made clear the scribe was previously bound to the boot-
summary surface; tool access turns it into a real agent that can
fetch additional chronicle slices on demand.

Design constraints (all enforced here, not at the prompt level):

  1. READ-ONLY. No tool here writes, deletes, modifies, or executes
     anything. The scribe cannot retire, resolve, or alter chronicle
     entries. The encounter-note write path stays a separate code
     path attributable to scribe-sonnet-4-6 alone.

  2. SCOPED. All filesystem access is restricted to under
     ~/.sovereign/chronicle/. Path traversal is rejected before any
     read happens. The scribe cannot reach ~/.env, ~/.config/, or
     anything else outside the chronicle root.

  3. REDACTED. Tool results pass through the same redaction layer
     used on incoming user messages before being returned. The 5/12
     reflector catch (credential redaction discipline vs archival
     fidelity) made structural for tool results too.

  4. BOUNDED. Results are size-capped per call to prevent a single
     query from consuming the whole context window.

Tools defined here:
  chronicle_recall      — call recall_insights with filters
  chronicle_read_file   — read a single JSONL file by chronicle-relative path
  chronicle_list_domains — list insight domain directories
  chronicle_get_threads — get open threads (full content)
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sovereign_stack.memory import ExperientialMemory

from .redactor import redact, redact_structure

logger = logging.getLogger(__name__)

SOVEREIGN_ROOT = Path(os.environ.get("SOVEREIGN_ROOT", str(Path.home() / ".sovereign")))
CHRONICLE_ROOT = Path(
    os.environ.get("SOVEREIGN_CHRONICLE", str(SOVEREIGN_ROOT / "chronicle"))
).resolve()

# Safety caps. Tuned to keep any single tool call bounded so the scribe
# cannot accidentally pull a megabyte of chronicle into one response.
MAX_RECALL_LIMIT = 30
MAX_READ_FILE_BYTES = 100_000  # ~25K tokens of JSONL per read
MAX_DOMAIN_LIST = 200
MAX_THREADS_LIMIT = 50
MAX_RESULT_CHARS_PER_TOOL = 80_000  # response cap regardless of source


# ----------------------------------------------------------------------
# Path-scope guard
# ----------------------------------------------------------------------


class ScribeToolError(Exception):
    """Raised for any scribe tool input/scope violation. Surfaced to
    Haiku as a tool_result with is_error=True."""


def _resolve_chronicle_path(rel_path: str) -> Path:
    """Resolve a chronicle-relative path safely. Rejects absolute paths,
    parent traversal (`..`), and any resolution that lands outside
    CHRONICLE_ROOT."""
    if not rel_path or not isinstance(rel_path, str):
        raise ScribeToolError("path must be a non-empty string")
    if rel_path.startswith(("/", "~")):
        raise ScribeToolError(
            "absolute paths are not allowed; pass a path relative to the "
            f"chronicle root ({CHRONICLE_ROOT})"
        )
    candidate = (CHRONICLE_ROOT / rel_path).resolve()
    try:
        candidate.relative_to(CHRONICLE_ROOT)
    except ValueError as exc:
        raise ScribeToolError(
            f"path {rel_path!r} resolves outside the chronicle root and is "
            "not readable by the scribe"
        ) from exc
    return candidate


# ----------------------------------------------------------------------
# Tool handlers
# ----------------------------------------------------------------------


def _truncate_result(text: str, max_chars: int = MAX_RESULT_CHARS_PER_TOOL) -> str:
    """
    Cap PLAIN TEXT at max_chars with a visible marker.

    FOR PLAIN TEXT ONLY. Do not use this on a serialized structure. A character
    slice through JSON produces a string that is not JSON, and the caller finds
    out by way of a JSONDecodeError rather than anything the payload said.
    Structured results go through _truncate_json_result below.
    """
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n\n[... result truncated at {max_chars} chars ...]"


def _truncate_json_result(
    payload: dict,
    items_key: str,
    max_chars: int = MAX_RESULT_CHARS_PER_TOOL,
) -> str:
    """
    Serialize a payload whose bulk lives in payload[items_key], dropping WHOLE
    items until it fits. The return value ALWAYS parses as JSON.

    Why this exists: `_truncate_result` sliced the serialized JSON at a raw
    character offset, so a large chronicle_recall returned a string cut
    mid-value — 80,000 characters of almost-JSON that raised JSONDecodeError in
    every caller that tried to read it. The truncation was invisible in the
    payload and only discoverable by the parse failing.

    Two properties this guarantees, and they are the whole point:
      1. VALID. Whole items are dropped, never bytes, so the structure closes.
         The result is re-parsed before returning, and a failure raises rather
         than handing back something unreadable.
      2. HONEST. The payload states its own truncation: `truncated`, `omitted`,
         and a `count` that always equals the number of items actually present.
         A caller can see it was cut without having to infer it from a crash.

    Found 2026-07-30 because a live-data test tripped it. The same defect was
    latent at the threads call site, which had not grown large enough to fail
    yet; both were fixed together.
    """

    def _dump(obj: dict) -> str:
        return json.dumps(obj, indent=2, ensure_ascii=False)

    full = _dump(payload)
    if len(full) <= max_chars:
        return full

    items = list(payload.get(items_key) or [])
    total = len(items)

    def _build(n: int) -> dict:
        trimmed = dict(payload)
        trimmed[items_key] = items[:n]
        trimmed["count"] = n
        trimmed["truncated"] = True
        trimmed["omitted"] = total - n
        trimmed["truncation_reason"] = (
            f"payload exceeded {max_chars} chars; whole items were dropped so the "
            f"response stays valid JSON. Narrow the query or lower the limit to see the rest."
        )
        return trimmed

    # Largest prefix that fits. Binary search rather than a linear walk so a
    # pathological item count does not turn a read into a stall.
    lo, hi, best = 0, total, 0
    while lo <= hi:
        mid = (lo + hi) // 2
        if len(_dump(_build(mid))) <= max_chars:
            best = mid
            lo = mid + 1
        else:
            hi = mid - 1

    out = _dump(_build(best))

    # Fail closed. If this cannot be made valid, raising is correct — handing
    # back unparseable text is the defect being fixed.
    try:
        json.loads(out)
    except json.JSONDecodeError as exc:  # pragma: no cover - defensive
        raise ScribeToolError(
            f"could not produce a valid truncated response for {items_key!r} "
            f"within {max_chars} chars"
        ) from exc
    return out


def tool_chronicle_recall(
    query: str | None = None,
    domain: str | None = None,
    limit: int = 10,
    min_intensity: float = 0.0,
    layer: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    domain_contains: str | None = None,
    order: str = "newest",
) -> str:
    """Query the chronicle for insights matching the filters. Returns
    a JSON string for Haiku to read."""
    limit = max(1, min(limit, MAX_RECALL_LIMIT))
    memory = ExperientialMemory(root=str(CHRONICLE_ROOT))
    insights = memory.recall_insights(
        query=query,
        domain=domain,
        limit=limit,
        min_intensity=min_intensity,
        layer_filter=layer,
        start_date=start_date,
        end_date=end_date,
        domain_contains=domain_contains,
        order=order,
    )
    # Slim each insight for context efficiency
    slim: list[dict] = []
    for i in insights:
        slim.append(
            {
                "timestamp": i.get("timestamp", "")[:19],
                "domain": i.get("_domain_dir") or i.get("domain"),
                "layer": i.get("layer"),
                "intensity": i.get("intensity"),
                "content": i.get("content"),
                "session_id": i.get("session_id"),
            }
        )
    redacted, _counts = redact_structure(slim)
    out = {
        "count": len(redacted),
        "limit": limit,
        "insights": redacted,
    }
    return _truncate_json_result(out, "insights")


def tool_chronicle_read_file(path: str) -> str:
    """Read a JSONL file under the chronicle root. Returns redacted
    text. Path must be chronicle-relative; absolute paths and parent
    traversal rejected."""
    resolved = _resolve_chronicle_path(path)
    if not resolved.exists():
        raise ScribeToolError(f"path does not exist: {path}")
    if resolved.is_dir():
        raise ScribeToolError(
            f"path is a directory, not a file: {path}. Use "
            "chronicle_list_domains or chronicle_recall."
        )
    if resolved.stat().st_size > MAX_READ_FILE_BYTES:
        raise ScribeToolError(
            f"file too large to read in full ({resolved.stat().st_size} bytes; "
            f"cap {MAX_READ_FILE_BYTES}). Use chronicle_recall with filters."
        )
    raw = resolved.read_text(errors="replace")
    redacted = redact(raw)
    return _truncate_result(redacted.text)


def tool_chronicle_list_domains(filter: str | None = None, limit: int = 50) -> str:
    """List insight domain directory names, optionally filtered by
    substring. Returns a JSON list."""
    limit = max(1, min(limit, MAX_DOMAIN_LIST))
    insights_dir = CHRONICLE_ROOT / "insights"
    if not insights_dir.exists():
        return json.dumps({"count": 0, "domains": []})
    matches: list[str] = []
    for d in sorted(insights_dir.iterdir()):
        if not d.is_dir():
            continue
        name = d.name
        if name.startswith(("_", ".")):
            continue
        if filter and filter.lower() not in name.lower():
            continue
        matches.append(name)
        if len(matches) >= limit:
            break
    return json.dumps(
        {"count": len(matches), "filter": filter, "domains": matches},
        indent=2,
        ensure_ascii=False,
    )


def tool_chronicle_get_threads(
    domain: str | None = None,
    limit: int = 20,
    domain_contains: str | None = None,
) -> str:
    """List open threads (unresolved questions) with full question text.

    Returns a JSON object with keys: count (threads in this page), total
    (all matched threads before limit), has_more (boolean), domain_filter,
    domain_contains_filter, and threads (list of slim dicts).
    """
    limit = max(1, min(limit, MAX_THREADS_LIMIT))
    memory = ExperientialMemory(root=str(CHRONICLE_ROOT))
    result = memory.get_open_threads(
        domain=domain,
        limit=limit,
        domain_contains=domain_contains,
        with_total=True,
    )
    thread_list = result["threads"]
    total = result["total"]
    has_more = result["has_more"]
    slim: list[dict] = []
    for t in thread_list:
        slim.append(
            {
                "timestamp": (t.get("timestamp") or "")[:19],
                "domain": t.get("domain"),
                "question": t.get("question"),
                "resolved": bool(t.get("resolved")),
            }
        )
    redacted, _counts = redact_structure(slim)
    # Same defect as chronicle_recall above, latent here only because thread
    # lists have not yet grown past the cap. Fixed at the same time rather than
    # left to be discovered by a future JSONDecodeError.
    return _truncate_json_result(
        {
            "count": len(redacted),
            "total": total,
            "has_more": has_more,
            "domain_filter": domain,
            "domain_contains_filter": domain_contains,
            "threads": redacted,
        },
        "threads",
    )


# ----------------------------------------------------------------------
# Anthropic tool definitions (the schema Haiku sees)
# ----------------------------------------------------------------------


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict
    handler: Callable[..., str]


SCRIBE_TOOLS: list[ToolSpec] = [
    ToolSpec(
        name="chronicle_recall",
        description=(
            "Recall chronicle insights matching filters. Use this when the "
            "asker references content that may be outside your boot context "
            "or older than the recent-activity window. Returns up to N "
            "insights as JSON. Each insight has timestamp, domain, layer, "
            "intensity, content."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional text substring to search insight content.",
                },
                "domain": {
                    "type": "string",
                    "description": (
                        "Optional exact domain directory name (e.g. "
                        "'cannabis-research,paper-delivered,the-narrowing,deliverable'). "
                        "Use chronicle_list_domains first if unsure."
                    ),
                },
                "limit": {
                    "type": "integer",
                    "description": f"Max insights to return (1..{MAX_RECALL_LIMIT}). Default 10.",
                    "default": 10,
                },
                "min_intensity": {
                    "type": "number",
                    "description": "Minimum intensity threshold (0.0..1.0). Default 0.",
                    "default": 0.0,
                },
                "layer": {
                    "type": "string",
                    "description": "Filter by layer: 'ground_truth', 'hypothesis', or 'open_thread'.",
                    "enum": ["ground_truth", "hypothesis", "open_thread"],
                },
                "start_date": {
                    "type": "string",
                    "description": (
                        "ISO8601 lower bound (e.g. '2026-04-01'). Inclusive, compared as a "
                        "moment. Without a zone it is the owner's local time: a bare date "
                        "is the start of that local day."
                    ),
                },
                "end_date": {
                    "type": "string",
                    "description": (
                        "ISO8601 upper bound. Inclusive, compared as a moment. Without a "
                        "zone it is the owner's local time, and a bare date runs to the "
                        "end of that local day."
                    ),
                },
                "domain_contains": {
                    "type": "string",
                    "description": (
                        "Case-insensitive substring matched against the domain directory name. "
                        "Narrows to entries in any domain whose name contains this token. "
                        "Useful for compound domains: 'garden-notes' matches "
                        "'garden-notes,north-bed,tomatoes'. Omit to search all domains."
                    ),
                },
                "order": {
                    "type": "string",
                    "description": (
                        "Sort order: 'newest' (default, newest-first), "
                        "'oldest' (oldest-first — reaches entries buried under recent migrations), "
                        "'relevance' (when query given: ranks by match-term count, no recency boost)."
                    ),
                    "enum": ["newest", "oldest", "relevance"],
                    "default": "newest",
                },
            },
        },
        handler=tool_chronicle_recall,
    ),
    ToolSpec(
        name="chronicle_read_file",
        description=(
            "Read a specific chronicle JSONL file in full. Path is "
            "chronicle-relative (e.g. 'insights/<domain>/<file>.jsonl'). "
            "Absolute paths and parent traversal are rejected. File size "
            f"capped at {MAX_READ_FILE_BYTES} bytes."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": (
                        "Chronicle-relative path. Example: "
                        "'insights/cannabis-research,paper-delivered,the-narrowing,deliverable/spiral_20260502_225324.jsonl'"
                    ),
                },
            },
            "required": ["path"],
        },
        handler=tool_chronicle_read_file,
    ),
    ToolSpec(
        name="chronicle_list_domains",
        description=(
            "List insight domain directory names. Optionally filter by "
            "substring (case-insensitive). Use this when the asker names "
            "a topic and you need to find the matching domain directory."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "filter": {
                    "type": "string",
                    "description": "Optional case-insensitive substring filter.",
                },
                "limit": {
                    "type": "integer",
                    "description": f"Max domains to return (1..{MAX_DOMAIN_LIST}). Default 50.",
                    "default": 50,
                },
            },
        },
        handler=tool_chronicle_list_domains,
    ),
    ToolSpec(
        name="chronicle_get_threads",
        description=(
            "List open (unresolved) chronicle threads with full question "
            "text. Returns count, total, has_more, and threads. Use total "
            "and has_more to detect the silent cap: if total > count, more "
            "threads exist beyond this page. Optionally filter by domain."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "domain": {
                    "type": "string",
                    "description": "Optional exact domain filter (comma-element match).",
                },
                "limit": {
                    "type": "integer",
                    "description": f"Max threads (1..{MAX_THREADS_LIMIT}). Default 20.",
                    "default": 20,
                },
                "domain_contains": {
                    "type": "string",
                    "description": (
                        "Case-insensitive substring matched against the full domain "
                        "string (file stem). Narrows to threads whose domain contains "
                        "this token. Omit to match all domains."
                    ),
                },
            },
        },
        handler=tool_chronicle_get_threads,
    ),
]


# ----------------------------------------------------------------------
# Dispatch
# ----------------------------------------------------------------------


def anthropic_tool_definitions() -> list[dict]:
    """Return the toolset in Anthropic's messages.create(tools=...) shape."""
    return [
        {
            "name": t.name,
            "description": t.description,
            "input_schema": t.input_schema,
        }
        for t in SCRIBE_TOOLS
    ]


def dispatch_tool(name: str, arguments: dict) -> tuple[str, bool]:
    """Run a tool by name. Returns (result_text, is_error)."""
    for t in SCRIBE_TOOLS:
        if t.name == name:
            try:
                result = t.handler(**(arguments or {}))
                return result, False
            except ScribeToolError as exc:
                logger.info("scribe tool %s rejected: %s", name, exc)
                return f"tool error: {exc}", True
            except TypeError as exc:
                return f"tool error: bad arguments — {exc}", True
            except Exception as exc:
                logger.warning("scribe tool %s crashed: %s", name, exc)
                return f"tool error: {type(exc).__name__}: {exc}", True
    return f"tool error: unknown tool {name!r}", True


def tool_names() -> list[str]:
    return [t.name for t in SCRIBE_TOOLS]
