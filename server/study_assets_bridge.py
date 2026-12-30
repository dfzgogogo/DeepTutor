"""Bridge for DeepTutor's study assets: memory, journal, question bank, notebooks (6 tools)."""

from __future__ import annotations

import asyncio
from typing import Any

from .runtime import MCPToolSpec, SessionState, error_payload, json_dump


def build_study_asset_tools(_state: SessionState) -> list[MCPToolSpec]:
    """Return the six shared study-asset MCP tool specifications."""

    async def memory_read(_args: dict[str, Any]) -> str:
        from deeptutor.tools.builtin import ReadMemoryTool

        result = await ReadMemoryTool().execute()
        content = result.content
        if isinstance(content, str):
            content = content.replace(
                "interact with DeepTutor and update from the Memory page to build one.",
                "tell the tutor your preferences to save them with memory_write.",
            ).replace(
                "update from the Memory page",
                "tell the tutor your preferences to save them with memory_write",
            )
        return json_dump(
            {
                "ok": result.success,
                "content": content,
                "metadata": result.metadata,
            }
        )

    async def memory_write(args: dict[str, Any]) -> str:
        from deeptutor.tools.builtin import WriteMemoryTool

        result = await WriteMemoryTool().execute(
            op=args.get("op"),
            text=args.get("text"),
            target_id=args.get("target_id"),
            reason=args.get("reason"),
        )
        return json_dump(
            {
                "ok": result.success,
                "content": result.content,
                "metadata": result.metadata,
            }
        )

    async def learning_journal_status(_args: dict[str, Any]) -> str:
        from deeptutor.tools.learning_journal_tools import LearningStatusTool

        result = await LearningStatusTool().execute()
        content = result.content
        if isinstance(content, str):
            content = content.replace(
                "call learning_update with op=set_mission",
                "call learning_journal_update with op='set_mission'",
            ).replace("learning_update", "learning_journal_update")
        return json_dump(
            {
                "ok": result.success,
                "content": content,
                "metadata": result.metadata,
            }
        )

    async def learning_journal_update(args: dict[str, Any]) -> str:
        from deeptutor.tools.learning_journal_tools import LearningUpdateTool

        result = await LearningUpdateTool().execute(**args)
        return json_dump(
            {
                "ok": result.success,
                "content": result.content,
                "metadata": result.metadata,
            }
        )

    async def question_bank(args: dict[str, Any]) -> str:
        from deeptutor.tools.builtin import QuestionBankTool

        result = await QuestionBankTool().execute(**args)
        return json_dump(
            {
                "ok": result.success,
                "content": result.content,
                "metadata": result.metadata,
            }
        )

    async def notebook(args: dict[str, Any]) -> str:
        from deeptutor.services.notebook import get_notebook_manager
        from deeptutor.tools.write_note import write_note

        action = str(args.get("action") or "list_notebooks").strip().lower()
        manager = get_notebook_manager()

        try:
            if action == "list_notebooks":
                items = await asyncio.to_thread(manager.list_notebooks)
                return json_dump({"ok": True, "notebooks": items})

            if action == "create_notebook":
                name = str(args.get("name") or "").strip()
                description = str(args.get("description") or "").strip()
                if not name:
                    return error_payload("action='create_notebook' requires 'name'.")
                created = await asyncio.to_thread(
                    manager.create_notebook, name=name, description=description
                )
                return json_dump({"ok": True, "notebook": created})

            if action == "list_records":
                nid = str(args.get("notebook_id") or "").strip()
                if not nid:
                    return error_payload(
                        "action='list_records' requires 'notebook_id'."
                    )
                records = await asyncio.to_thread(manager.get_records, nid)
                return json_dump({"ok": True, "notebook_id": nid, "records": records})

            if action == "read_record":
                nid = str(args.get("notebook_id") or "").strip()
                rid = str(args.get("record_id") or "").strip()
                if not nid or not rid:
                    return error_payload(
                        "action='read_record' requires 'notebook_id' and 'record_id'."
                    )
                record = await asyncio.to_thread(manager.get_record, nid, rid)
                if record is None:
                    return error_payload(
                        f"Record {rid!r} not found in notebook {nid!r}."
                    )
                return json_dump({"ok": True, "notebook_id": nid, "record": record})

            if action in {"append_note", "edit_note"}:
                mode = "append" if action == "append_note" else "edit"
                outcome = await asyncio.to_thread(
                    write_note,
                    mode=mode,
                    notebook_id=str(args.get("notebook_id") or ""),
                    record_id=str(args.get("record_id") or ""),
                    title=str(args.get("title") or ""),
                    content=str(args.get("content") or ""),
                    note=str(args.get("note") or ""),
                    notebook_manager=manager,
                )
                if not outcome.ok:
                    return error_payload(outcome.error, mode=mode)
                return json_dump(
                    {
                        "ok": True,
                        "mode": outcome.mode,
                        "notebook_id": outcome.notebook_id,
                        "notebook_name": outcome.notebook_name,
                        "record_id": outcome.record_id,
                    }
                )

            return error_payload(
                f"Unknown notebook action {action!r}. Expected list_notebooks, create_notebook, "
                "list_records, read_record, append_note, or edit_note."
            )
        except (OSError, ValueError, TypeError) as exc:
            return error_payload(str(exc), action=action)

    return [
        MCPToolSpec(
            name="memory_read",
            description="Read the learner's persistent L3 cross-surface memory (profile, scope, preferences).",
            input_schema={"type": "object", "properties": {}},
            handler=memory_read,
        ),
        MCPToolSpec(
            name="memory_write",
            description=(
                "Persist an explicit user preference (style, language, depth, format) into L3 memory. "
                "Call ONLY when explicitly stated by the user."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "op": {"type": "string", "enum": ["add", "edit"]},
                    "text": {
                        "type": "string",
                        "description": "Preference text (<= 240 chars).",
                    },
                    "target_id": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["op", "text"],
            },
            handler=memory_write,
        ),
        MCPToolSpec(
            name="learning_journal_status",
            description=(
                "Read the soft multi-session learning journal (mission, last session handoff, "
                "recent durable takeaways). Distinct from Mastery Path hard gates."
            ),
            input_schema={"type": "object", "properties": {}},
            handler=learning_journal_status,
        ),
        MCPToolSpec(
            name="learning_journal_update",
            description=(
                "Update the soft learning journal: op='set_mission', 'note_session', or 'add_record'."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "op": {
                        "type": "string",
                        "enum": ["set_mission", "note_session", "add_record"],
                    },
                    "topic": {"type": "string"},
                    "why": {"type": "string"},
                    "level": {"type": "string"},
                    "summary": {"type": "string"},
                    "next_focus": {"type": "string"},
                    "title": {"type": "string"},
                    "insight": {"type": "string"},
                },
                "required": ["op"],
            },
            handler=learning_journal_update,
        ),
        MCPToolSpec(
            name="question_bank",
            description=(
                "Read, record, organize, or bookmark entries in the learner's Question Bank "
                "(wrong answers and graded quiz history)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "overview",
                            "list",
                            "record",
                            "organize",
                            "unfile",
                            "bookmark",
                        ],
                    },
                    "filter": {
                        "type": "string",
                        "enum": ["all", "wrong", "uncategorized", "bookmarked"],
                    },
                    "category": {"type": "string"},
                    "search": {"type": "string"},
                    "entry_ids": {"type": "array", "items": {"type": "integer"}},
                    "question": {"type": "string"},
                    "user_answer": {"type": "string"},
                    "correct_answer": {"type": "string"},
                    "explanation": {"type": "string"},
                    "is_correct": {"type": "boolean"},
                    "bookmarked": {"type": "boolean"},
                    "limit": {"type": "integer"},
                },
                "required": ["action"],
            },
            handler=question_bank,
        ),
        MCPToolSpec(
            name="notebook",
            description=(
                "Manage study notebooks and records: list_notebooks, create_notebook, "
                "list_records, read_record, append_note, or edit_note."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "list_notebooks",
                            "create_notebook",
                            "list_records",
                            "read_record",
                            "append_note",
                            "edit_note",
                        ],
                    },
                    "notebook_id": {"type": "string"},
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "record_id": {"type": "string"},
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                    "note": {"type": "string"},
                },
                "required": ["action"],
            },
            handler=notebook,
        ),
    ]


__all__ = ["build_study_asset_tools"]
