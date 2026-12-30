#!/usr/bin/env python3
"""Stdio MCP server exposing DeepTutor's deterministic engines to Antigravity.

Registers 32 tools across 5 bridge modules (solve, mastery, reading, study
assets, knowledge & research) while keeping stdout strictly reserved for
JSON-RPC frames. Logs go exclusively to stderr.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from pathlib import Path
from typing import Any

# Support direct script execution: `python3 plugins/antigravity-deeptutor/server/deeptutor_mcp_server.py`
if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from server.knowledge_research_bridge import build_knowledge_research_tools
    from server.mastery_bridge import build_mastery_tools
    from server.reading_bridge import build_reading_tools
    from server.runtime import (
        MCPToolSpec,
        SessionState,
        bootstrap_runtime,
        error_payload,
    )
    from server.solve_bridge import build_solve_tools
    from server.study_assets_bridge import build_study_asset_tools
else:
    from .knowledge_research_bridge import build_knowledge_research_tools
    from .mastery_bridge import build_mastery_tools
    from .reading_bridge import build_reading_tools
    from .runtime import MCPToolSpec, SessionState, bootstrap_runtime, error_payload
    from .solve_bridge import build_solve_tools
    from .study_assets_bridge import build_study_asset_tools

logger = logging.getLogger("antigravity_deeptutor_mcp")


def build_tool_registry(state: SessionState | None = None) -> dict[str, MCPToolSpec]:
    """Assemble all 32 MCP tool specifications keyed by tool name."""
    active_state = state or SessionState()
    specs: list[MCPToolSpec] = [
        *build_solve_tools(active_state),
        *build_mastery_tools(active_state),
        *build_reading_tools(active_state),
        *build_study_asset_tools(active_state),
        *build_knowledge_research_tools(active_state),
    ]
    return {spec.name: spec for spec in specs}


def create_server(home: str | None = None) -> Any:
    """Bootstrap DeepTutor runtime and return a configured MCP ``Server``."""
    from mcp import types
    from mcp.server import Server

    resolved_home = bootstrap_runtime(home)
    logger.info(
        "DeepTutor MCP runtime initialized with DEEPTUTOR_HOME=%s", resolved_home
    )

    registry = build_tool_registry()
    server = Server("deeptutor")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(
                name=spec.name,
                description=spec.description,
                inputSchema=spec.input_schema,
            )
            for spec in registry.values()
        ]

    @server.call_tool()
    async def call_tool(
        name: str, arguments: dict[str, Any] | None
    ) -> list[types.TextContent]:
        spec = registry.get(name)
        if spec is None:
            return [
                types.TextContent(
                    type="text", text=error_payload(f"Unknown tool: {name}")
                )
            ]
        try:
            payload = await spec.handler(dict(arguments or {}))
        except Exception as exc:
            logger.exception("Tool %s raised an unexpected error", name)
            payload = error_payload(f"{type(exc).__name__}: {exc}", tool=name)
        return [types.TextContent(type="text", text=payload)]

    return server


async def _serve_stdio(home: str | None) -> None:
    from mcp.server.stdio import stdio_server

    server = create_server(home=home)
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="DeepTutor stdio MCP server for Antigravity."
    )
    parser.add_argument(
        "--home",
        default=None,
        help="Optional DEEPTUTOR_HOME override (defaults to env or ~/.deeptutor).",
    )
    parser.add_argument(
        "--list-tools",
        action="store_true",
        help="Print all registered MCP tool names and exit.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(levelname)s %(name)s: %(message)s",
    )

    if args.list_tools:
        bootstrap_runtime(args.home)
        registry = build_tool_registry()
        for name in registry:
            print(name)
        return 0

    try:
        asyncio.run(_serve_stdio(args.home))
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
