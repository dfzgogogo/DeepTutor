"""Bridge for DeepTutor's Deep Solve session spine (3 tools).

Reuses :mod:`deeptutor.capabilities.solve.tools` and
:mod:`deeptutor.capabilities.solve.session` directly without any LLM call.
"""

from __future__ import annotations

import uuid
from typing import Any

from .runtime import (
    MCPToolSpec,
    SessionState,
    error_payload,
    json_dump,
    parse_tool_json,
)


def build_solve_tools(state: SessionState) -> list[MCPToolSpec]:
    """Return the three Deep Solve MCP tool specifications."""

    async def solve_plan(args: dict[str, Any]) -> str:
        from deeptutor.capabilities.solve.session import get_session
        from deeptutor.capabilities.solve.tools import SolvePlanTool

        analysis = str(args.get("analysis") or "").strip()
        steps = args.get("steps")
        if not isinstance(steps, list) or not steps:
            return error_payload("solve_plan requires a non-empty 'steps' array.")

        explicit_sid = str(args.get("session_id") or "").strip()
        reset = bool(args.get("reset", False))

        if explicit_sid:
            sid = explicit_sid
        elif reset or not state.active_solve_session_id:
            sid = f"solve_{uuid.uuid4().hex[:8]}"
        else:
            existing = get_session(state.active_solve_session_id)
            if existing.all_done():
                sid = f"solve_{uuid.uuid4().hex[:8]}"
            else:
                sid = state.active_solve_session_id

        if reset and explicit_sid:
            existing = get_session(sid)
            existing.analysis = ""
            existing.steps = []
            existing.replans = 0

        state.active_solve_session_id = sid
        result = await SolvePlanTool().execute(
            _solve_session_id=sid,
            analysis=analysis,
            steps=steps,
        )
        payload = parse_tool_json(result.content)
        if isinstance(payload, dict):
            payload["ok"] = result.success
            payload["session_id"] = sid
            payload["progress"] = get_session(sid).progress_text()
            return json_dump(payload)
        return json_dump({"ok": result.success, "session_id": sid, "result": payload})

    async def solve_finish_step(args: dict[str, Any]) -> str:
        from deeptutor.capabilities.solve.session import _SESSIONS, get_session
        from deeptutor.capabilities.solve.tools import SolveFinishStepTool

        sid = str(args.get("session_id") or state.active_solve_session_id or "").strip()
        if not sid:
            return error_payload("No active solve session. Call solve_plan first.")
        if sid not in _SESSIONS:
            return error_payload(
                f"Unknown solve session {sid!r}. Call solve_plan first.",
                session_id=sid,
            )

        step_id = str(args.get("step_id") or "").strip()
        summary = str(args.get("summary") or "").strip()
        if not step_id:
            return error_payload("solve_finish_step requires 'step_id' (e.g. 'S1').")

        result = await SolveFinishStepTool().execute(
            _solve_session_id=sid,
            step_id=step_id,
            summary=summary,
        )
        if not result.success:
            return error_payload(result.content, session_id=sid)

        payload = parse_tool_json(result.content)
        if isinstance(payload, dict):
            payload["ok"] = True
            payload["session_id"] = sid
            payload["progress"] = get_session(sid).progress_text()
            return json_dump(payload)
        return json_dump({"ok": True, "session_id": sid, "result": payload})

    async def solve_replan(args: dict[str, Any]) -> str:
        from deeptutor.capabilities.solve.session import _SESSIONS, get_session
        from deeptutor.capabilities.solve.tools import SolveReplanTool

        sid = str(args.get("session_id") or state.active_solve_session_id or "").strip()
        if not sid:
            return error_payload("No active solve session. Call solve_plan first.")
        if sid not in _SESSIONS:
            return error_payload(
                f"Unknown solve session {sid!r}. Call solve_plan first.",
                session_id=sid,
            )

        reason = str(args.get("reason") or "").strip()
        steps = args.get("steps")
        if not isinstance(steps, list) or not steps:
            return error_payload("solve_replan requires a non-empty 'steps' array.")

        result = await SolveReplanTool().execute(
            _solve_session_id=sid,
            reason=reason,
            steps=steps,
        )
        payload = parse_tool_json(result.content)
        if isinstance(payload, dict):
            payload["ok"] = result.success
            payload["session_id"] = sid
            payload["progress"] = get_session(sid).progress_text()
            return json_dump(payload)
        if not result.success:
            return error_payload(result.content, session_id=sid)
        return json_dump({"ok": True, "session_id": sid, "result": payload})

    step_items_schema = {
        "type": "array",
        "items": {
            "type": "object",
            "properties": {"goal": {"type": "string"}},
            "required": ["goal"],
        },
        "description": "Ordered list of concise imperative step goals (typically 2-6 steps).",
    }

    return [
        MCPToolSpec(
            name="solve_plan",
            description=(
                "Create the structured plan for a Deep Solve problem before doing any computation. "
                "Automatically opens a fresh session if reset=true or the prior plan is finished."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "analysis": {
                        "type": "string",
                        "description": "Brief 1-2 sentence analysis of the problem and strategy.",
                    },
                    "steps": step_items_schema,
                    "session_id": {
                        "type": "string",
                        "description": "Optional explicit solve session id.",
                    },
                    "reset": {
                        "type": "boolean",
                        "description": "Start a brand-new plan even if an active session exists.",
                    },
                },
                "required": ["analysis", "steps"],
            },
            handler=solve_plan,
        ),
        MCPToolSpec(
            name="solve_finish_step",
            description=(
                "Mark a planned solve step done with a concise result summary and advance to "
                "the next step. Returns the updated plan progress."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "step_id": {
                        "type": "string",
                        "description": "Step identifier from solve_plan (e.g. 'S1').",
                    },
                    "summary": {
                        "type": "string",
                        "description": "Concise conclusion or verified intermediate value.",
                    },
                    "session_id": {
                        "type": "string",
                        "description": "Optional solve session id (defaults to active session).",
                    },
                },
                "required": ["step_id", "summary"],
            },
            handler=solve_finish_step,
        ),
        MCPToolSpec(
            name="solve_replan",
            description=(
                "Replace the current solve plan when an approach fails or stalls. "
                "Enforces DeepTutor's replan budget (default max 2 replans per session)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "reason": {
                        "type": "string",
                        "description": "Why the previous plan failed and what changes.",
                    },
                    "steps": step_items_schema,
                    "session_id": {
                        "type": "string",
                        "description": "Optional solve session id (defaults to active session).",
                    },
                },
                "required": ["reason", "steps"],
            },
            handler=solve_replan,
        ),
    ]


__all__ = ["build_solve_tools"]
