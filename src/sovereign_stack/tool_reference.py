"""Static MCP discovery for readers who cannot run the server."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def public_tools() -> list[dict]:
    """Read the published registry without loading a contributor's owner settings.

    Some schema descriptions include the owner's name. A fresh interpreter
    also isolates settings bound at import time, without changing the caller.
    """
    with tempfile.TemporaryDirectory() as home:
        env = {k: v for k, v in os.environ.items() if not k.startswith("SOVEREIGN_")}
        env.update(HOME=home, SOVEREIGN_ROOT=str(Path(home) / ".sovereign"))
        raw = subprocess.check_output(
            [sys.executable, "-m", "sovereign_stack.tool_reference"],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            timeout=60,
        )
    return json.loads(raw)


def render_reference(tools: list[dict]) -> dict[str, str]:
    """Render the MCP tools/list result and its compact argument guide together."""
    tools = sorted(tools, key=lambda t: t["name"])
    lines = [
        "# Sovereign Stack — Temple of Two",
        "",
        "This guide lists the inputs declared by the published MCP tools.",
        "Check [the full schemas](../mcp-tools.json) for types, defaults and conditions.",
        "For a connected server, ask for `tools/list` to see what it offers you.",
        "",
        "See [the manifest](../stack_manifest.json) for the version and tool count.",
        "Regenerate this guide with `python -m sovereign_stack.manifest --write`.",
        "",
        "| Tool | Required inputs | Other inputs |",
        "| --- | --- | --- |",
    ]

    def inputs(names):
        return ", ".join(f"`{name}`" for name in sorted(names)) or "—"

    for tool in tools:
        schema = tool["inputSchema"]
        required = set(schema.get("required", []))
        other = set(schema.get("properties", {})) - required
        lines.append(f"| `{tool['name']}` | {inputs(required)} | {inputs(other)} |")

    return {
        "mcp-tools.json": json.dumps({"tools": tools}, indent=2, ensure_ascii=False) + "\n",
        "docs/TOOL_REFERENCE.md": "\n".join(lines) + "\n",
    }


if __name__ == "__main__":
    from sovereign_stack.server import list_tools

    tools = asyncio.run(list_tools())
    print(json.dumps([t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in tools]))
