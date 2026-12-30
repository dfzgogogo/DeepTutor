"""Bridge for DeepTutor's Immersive Reading engine (6 tools).

Reuses :class:`deeptutor.reading.store.ReadingStore` and
:mod:`deeptutor.reading.service` directly with zero LLM API calls.
"""

from __future__ import annotations

import asyncio
import re
import uuid
from pathlib import Path
from typing import Any

from .runtime import MCPToolSpec, SessionState, error_payload, json_dump

_ANNOTATION_COLORS = ("yellow", "green", "blue", "pink", "purple")
_MAX_HEURISTIC_HEADINGS = 40

_GENERIC_TITLES = frozenset(
    {
        "title",
        "untitled",
        "untitled document",
        "document",
        "document1",
        "microsoft word",
        "标题",
        "无标题",
        "文档",
        "新建文档",
        "未命名",
    }
)
_ARTIFACT_TITLE_SUFFIXES = (
    ".qxp",
    ".qxd",
    ".docx",
    ".doc",
    ".indd",
    ".pptx",
    ".xlsx",
    ".pdf",
)

_STANDALONE_HEADINGS = frozenset(
    {
        # English
        "abstract",
        "introduction",
        "background",
        "related work",
        "methodology",
        "methods",
        "method",
        "system design",
        "architecture",
        "implementation",
        "experiments",
        "experimental setup",
        "evaluation",
        "results",
        "results and discussion",
        "discussion",
        "analysis",
        "limitations",
        "future work",
        "conclusion",
        "conclusions",
        "acknowledgment",
        "acknowledgments",
        "acknowledgement",
        "acknowledgements",
        "references",
        "bibliography",
        "appendix",
        # Chinese
        "摘要",
        "引言",
        "绪论",
        "背景",
        "相关工作",
        "研究方法",
        "方法",
        "实验",
        "实验结果",
        "结果与分析",
        "结果与讨论",
        "讨论",
        "分析",
        "结论",
        "总结",
        "结语",
        "展望",
        "致谢",
        "参考文献",
        "附录",
    }
)
_NUMBERED_HEADING_RE = re.compile(
    r"^(\d+(?:\.\d+){0,3})[\s\u3000、.．]+(.+)$"
)
_CAPTION_PREFIX_RE = re.compile(
    r"^(?:fig(?:ure)?\.?|table|eq(?:uation)?\.?|图|表|式)\s*\d", re.IGNORECASE
)
_HAS_TEXT_RE = re.compile(r"[A-Za-z\u4e00-\u9fff]{2,}")
_DOT_LEADER_RE = re.compile(r"[.·…]{3,}")
_BAD_HEADING_END_CHARS = ("。", ";", "；", ",", "，")
_BAD_HEADING_START_CHARS = ("=", "<", ">", "+", "-", "/", "%", "(", "（", "[", "【")


def _clean_title(title: str | None, filename: str | None) -> str:
    raw = (title or "").strip()
    lower = raw.lower()
    is_generic = (
        not raw
        or lower in _GENERIC_TITLES
        or lower.startswith("microsoft word")
        or lower.endswith(_ARTIFACT_TITLE_SUFFIXES)
    )
    if is_generic and filename:
        stem = Path(filename).stem
        cleaned = re.sub(r"_+", " ", stem).strip()
        if cleaned:
            return cleaned
    return raw


def _clean_read_text(text: str) -> str:
    """Conservatively clean PDF whitespace fragmentation while preserving readability."""
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse space-only blank lines (common `\n \n` fragmentation in justified CJK+EN PDFs).
    cleaned = re.sub(r"\n[ \t]+\n", "\n", cleaned)
    # Strip trailing spaces/tabs on each line.
    cleaned = re.sub(r"[ \t]+$", "", cleaned, flags=re.MULTILINE)
    # Collapse excessive blank lines while keeping single paragraph breaks intact.
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned


def _extract_heuristic_headings(
    store: Any, manifest: Any, *, max_entries: int = _MAX_HEURISTIC_HEADINGS
) -> list[tuple[int, int, str]]:
    """Scan extracted unit texts for clear section headings as an outline fallback."""
    entries: list[tuple[int, int, str]] = []
    seen_titles: set[str] = set()

    for locator, text in store.iter_units(manifest.material_id):
        if not text:
            continue
        for raw_line in text.splitlines():
            line = re.sub(r"[ \t\u3000]+", " ", raw_line).strip()
            if not line or len(line) < 2 or len(line) > 80:
                continue
            if _CAPTION_PREFIX_RE.match(line) or _DOT_LEADER_RE.search(line):
                continue

            # Standalone English/Chinese heading
            normalized_standalone = re.sub(r"\s+", "", line.rstrip(":：")).lower()
            if (
                normalized_standalone in _STANDALONE_HEADINGS
                or line.rstrip(":：").lower() in _STANDALONE_HEADINGS
            ):
                title = line.rstrip(":：").strip()
                key = f"{locator}:{title.lower()}"
                if key not in seen_titles:
                    seen_titles.add(key)
                    entries.append((locator, 1, title))
                if len(entries) >= max_entries:
                    return entries
                continue

            # Numbered heading (e.g., `1 引言`, `2.2 面式测量`, `2.2.1 ...`)
            match = _NUMBERED_HEADING_RE.match(line)
            if not match:
                continue
            num_part, heading_body = match.group(1), match.group(2).strip()
            if "." not in num_part:
                top_num = int(num_part)
                if top_num <= 0 or top_num > 30:
                    continue
            if (
                len(heading_body) < 2
                or len(heading_body) > 60
                or heading_body.startswith(_BAD_HEADING_START_CHARS)
                or heading_body.endswith(_BAD_HEADING_END_CHARS)
                or not _HAS_TEXT_RE.search(heading_body)
            ):
                continue

            level = min(num_part.count(".") + 1, 4)
            title = f"{num_part} {heading_body}"
            key = f"{locator}:{title.lower()}"
            if key not in seen_titles:
                seen_titles.add(key)
                entries.append((locator, level, title))
            if len(entries) >= max_entries:
                return entries

    return entries


def _resolve_outline(store: Any, manifest: Any) -> tuple[str, str]:
    """Return ``(outline_text, source)`` with heuristic fallback when empty."""
    from deeptutor.reading.service import render_outline

    outline = render_outline(store, manifest.material_id)
    if "(no outline available" not in outline:
        return outline, "embedded"

    headings = _extract_heuristic_headings(store, manifest)
    if not headings:
        return outline, "none"

    label = manifest.unit
    title = _clean_title(manifest.title, manifest.filename)
    header = (
        f"{manifest.filename} — {manifest.unit_count} {label}s"
        f"{f', titled “{title}”' if title else ''}"
    )
    lines = [header, ""]
    for locator, level, heading in headings:
        indent = "  " * max(0, level - 1)
        lines.append(f"{indent}{label} {locator}: {heading}")
    return "\n".join(lines), "heuristic_headings"


def _resolve_material_id(args: dict[str, Any], state: SessionState) -> str:
    return str(
        args.get("material_id") or state.active_reading_material_id or ""
    ).strip()


def _manifest_dict(manifest: Any) -> dict[str, Any]:
    return {
        "material_id": manifest.material_id,
        "title": _clean_title(manifest.title, manifest.filename),
        "filename": manifest.filename,
        "unit": manifest.unit,
        "unit_count": manifest.unit_count,
        "char_count": manifest.char_count,
        "revision": manifest.revision,
    }


def _annotation_dict(ann: Any) -> dict[str, Any]:
    return {
        "annotation_id": ann.annotation_id,
        "locator": ann.locator,
        "material_revision": ann.material_revision,
        "color": ann.color,
        "quote": ann.quote,
        "note": ann.note,
    }


def build_reading_tools(state: SessionState) -> list[MCPToolSpec]:
    """Return the six Immersive Reading MCP tool specifications."""

    async def reading_open(args: dict[str, Any]) -> str:
        from deeptutor.reading.models import ReadingError
        from deeptutor.reading.store import ReadingStore

        store = ReadingStore()
        file_path = str(args.get("file_path") or "").strip()
        filename = str(args.get("filename") or "").strip() or None
        material_id = str(args.get("material_id") or "").strip()

        try:
            if file_path:
                target = Path(file_path).expanduser()
                if not target.is_file():
                    return error_payload(f"File not found: {target}")
                manifest = await asyncio.to_thread(
                    store.ingest, target, filename=filename
                )
                state.active_reading_material_id = manifest.material_id
                outline, outline_source = await asyncio.to_thread(
                    _resolve_outline, store, manifest
                )
                return json_dump(
                    {
                        "ok": True,
                        "action": "ingested",
                        "material": _manifest_dict(manifest),
                        "outline": outline,
                        "outline_source": outline_source,
                    }
                )

            if material_id:
                manifest = await asyncio.to_thread(store.manifest, material_id)
                state.active_reading_material_id = manifest.material_id
                outline, outline_source = await asyncio.to_thread(
                    _resolve_outline, store, manifest
                )
                return json_dump(
                    {
                        "ok": True,
                        "action": "switched",
                        "material": _manifest_dict(manifest),
                        "outline": outline,
                        "outline_source": outline_source,
                    }
                )

            materials = await asyncio.to_thread(store.list_materials)
            return json_dump(
                {
                    "ok": True,
                    "action": "list",
                    "active_material_id": state.active_reading_material_id,
                    "materials": [_manifest_dict(m) for m in materials],
                }
            )
        except (ReadingError, OSError, ValueError) as exc:
            return error_payload(str(exc))

    async def reading_outline(args: dict[str, Any]) -> str:
        from deeptutor.reading.models import ReadingError
        from deeptutor.reading.store import ReadingStore

        mid = _resolve_material_id(args, state)
        if not mid:
            return error_payload("No active reading material. Call reading_open first.")
        store = ReadingStore()
        try:
            manifest = await asyncio.to_thread(store.manifest, mid)
            outline, source = await asyncio.to_thread(_resolve_outline, store, manifest)
            return json_dump(
                {
                    "ok": True,
                    "material": _manifest_dict(manifest),
                    "outline": outline,
                    "source": source,
                }
            )
        except (ReadingError, OSError, ValueError) as exc:
            return error_payload(str(exc), material_id=mid)

    async def reading_search(args: dict[str, Any]) -> str:
        from deeptutor.reading.models import ReadingError
        from deeptutor.reading.service import search_material
        from deeptutor.reading.store import ReadingStore

        mid = _resolve_material_id(args, state)
        if not mid:
            return error_payload("No active reading material. Call reading_open first.")
        query = str(args.get("query") or "").strip()
        if not query:
            return error_payload("reading_search requires a non-empty 'query'.")
        limit = max(1, min(int(args.get("limit") or 8), 20))

        store = ReadingStore()
        try:
            manifest = await asyncio.to_thread(store.manifest, mid)
            all_limit = max(limit, manifest.unit_count)
            result = await asyncio.to_thread(
                search_material, store, mid, query, limit=all_limit
            )
            total_hits = len(result.hits)
            truncated = total_hits > limit
            hits = [
                {
                    "locator": hit.locator,
                    "citation": f"[p.{hit.locator}]",
                    "snippet": hit.snippet,
                    "score": getattr(hit, "score", None),
                }
                for hit in result.hits[:limit]
            ]
            return json_dump(
                {
                    "ok": True,
                    "material_id": mid,
                    "unit": manifest.unit,
                    "mode": result.mode,
                    "query": query,
                    "total_hits": total_hits,
                    "truncated": truncated,
                    "hits": hits,
                }
            )
        except (ReadingError, OSError, ValueError) as exc:
            return error_payload(str(exc), material_id=mid)

    async def reading_read(args: dict[str, Any]) -> str:
        from deeptutor.reading.models import ReadingError
        from deeptutor.reading.service import render_units
        from deeptutor.reading.store import MAX_READ_CHARS, ReadingStore

        mid = _resolve_material_id(args, state)
        if not mid:
            return error_payload("No active reading material. Call reading_open first.")
        locators = args.get("locators")
        if locators is None or str(locators).strip() == "":
            return error_payload(
                "reading_read requires 'locators' (e.g. '1', '2-4', or '1,5')."
            )
        max_chars = int(args.get("max_chars") or MAX_READ_CHARS)
        max_chars = max(500, min(max_chars, MAX_READ_CHARS))

        store = ReadingStore()
        try:
            rendered = await asyncio.to_thread(
                render_units, store, mid, locators, max_chars=max_chars
            )
            return json_dump(
                {
                    "ok": True,
                    "material_id": mid,
                    "unit": rendered.unit,
                    "locators": list(rendered.locators),
                    "truncated": rendered.truncated,
                    "content": _clean_read_text(rendered.text),
                }
            )
        except (ReadingError, OSError, ValueError) as exc:
            return error_payload(str(exc), material_id=mid)

    async def reading_verify_quote(args: dict[str, Any]) -> str:
        from deeptutor.reading.models import ReadingError
        from deeptutor.reading.service import verify_quote
        from deeptutor.reading.store import ReadingStore

        mid = _resolve_material_id(args, state)
        if not mid:
            return error_payload("No active reading material. Call reading_open first.")
        quote = str(args.get("quote") or "").strip()
        if not quote:
            return error_payload("reading_verify_quote requires a non-empty 'quote'.")
        try:
            locator = int(args.get("locator"))
        except (TypeError, ValueError):
            return error_payload("reading_verify_quote requires an integer 'locator'.")

        store = ReadingStore()
        try:
            check = await asyncio.to_thread(verify_quote, store, mid, locator, quote)
            return json_dump(
                {
                    "ok": True,
                    "material_id": mid,
                    "verified": check.verified,
                    "locator": check.locator,
                    "found_locator": check.found_locator,
                    "moved": check.moved,
                    "quote": check.quote,
                }
            )
        except (ReadingError, OSError, ValueError) as exc:
            return error_payload(str(exc), material_id=mid)

    async def reading_annotate(args: dict[str, Any]) -> str:
        from deeptutor.reading.models import Annotation, ReadingError
        from deeptutor.reading.service import verify_quote
        from deeptutor.reading.store import ReadingStore

        mid = _resolve_material_id(args, state)
        if not mid:
            return error_payload("No active reading material. Call reading_open first.")
        action = str(args.get("action") or "list").strip().lower()
        store = ReadingStore()

        try:
            if action == "list":
                rows = await asyncio.to_thread(store.annotations, mid)
                return json_dump(
                    {
                        "ok": True,
                        "material_id": mid,
                        "count": len(rows),
                        "annotations": [_annotation_dict(a) for a in rows],
                    }
                )

            if action == "delete":
                ann_id = str(args.get("annotation_id") or "").strip()
                if not ann_id:
                    return error_payload("action='delete' requires 'annotation_id'.")
                deleted = await asyncio.to_thread(store.delete_annotation, mid, ann_id)
                return json_dump(
                    {
                        "ok": deleted,
                        "material_id": mid,
                        "annotation_id": ann_id,
                        "deleted": deleted,
                    }
                )

            if action == "add":
                quote = str(args.get("quote") or "").strip()
                note = str(args.get("note") or "").strip()
                color = str(args.get("color") or "yellow").strip().lower()
                if color not in _ANNOTATION_COLORS:
                    color = "yellow"
                try:
                    locator = int(args.get("locator"))
                except (TypeError, ValueError):
                    return error_payload("action='add' requires an integer 'locator'.")
                if not quote:
                    return error_payload("action='add' requires a verbatim 'quote'.")

                manifest = await asyncio.to_thread(store.manifest, mid)
                check = await asyncio.to_thread(
                    verify_quote, store, mid, locator, quote
                )
                if not check.verified:
                    return error_payload(
                        "Quote does not appear verbatim in the material; annotation refused.",
                        material_id=mid,
                        locator=locator,
                        verified=False,
                    )
                target_locator = check.found_locator or locator
                annotation = Annotation(
                    annotation_id=f"ann_{uuid.uuid4().hex[:10]}",
                    locator=target_locator,
                    material_revision=manifest.revision,
                    color=color,
                    quote=check.quote,
                    note=note,
                )
                saved = await asyncio.to_thread(store.save_annotation, mid, annotation)
                return json_dump(
                    {
                        "ok": True,
                        "material_id": mid,
                        "moved": check.moved,
                        "annotation": _annotation_dict(saved),
                    }
                )

            return error_payload(
                f"Unknown action {action!r}. Expected 'add', 'list', or 'delete'."
            )
        except (ReadingError, OSError, ValueError) as exc:
            return error_payload(str(exc), material_id=mid)

    return [
        MCPToolSpec(
            name="reading_open",
            description=(
                "Ingest a local document (Markdown, PDF, TXT, DOCX, EPUB) into DeepTutor's "
                "ReadingStore, switch to an existing material_id, or list ingested materials."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {
                        "type": "string",
                        "description": "Path to a local document file to ingest and open.",
                    },
                    "filename": {
                        "type": "string",
                        "description": "Optional display filename override when ingesting.",
                    },
                    "material_id": {
                        "type": "string",
                        "description": "Existing material id to activate instead of ingesting.",
                    },
                },
            },
            handler=reading_open,
        ),
        MCPToolSpec(
            name="reading_outline",
            description="Return the structured outline and locator map of the active reading material.",
            input_schema={
                "type": "object",
                "properties": {
                    "material_id": {
                        "type": "string",
                        "description": "Optional material id (defaults to active material).",
                    }
                },
            },
            handler=reading_outline,
        ),
        MCPToolSpec(
            name="reading_search",
            description=(
                "Search full text of the active reading material and return locator-addressed "
                "snippets ([p.N]). Always follow up with reading_read before quoting."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Phrase or keywords to search.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum hits to return (default 8, max 20).",
                    },
                    "material_id": {"type": "string"},
                },
                "required": ["query"],
            },
            handler=reading_search,
        ),
        MCPToolSpec(
            name="reading_read",
            description=(
                "Read verbatim text for specified locators (e.g. '1', '2-4', '3,7,9') from "
                "the active reading material."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "locators": {
                        "type": "string",
                        "description": "Locator spec such as '3', '2-5', or '1,4,8'.",
                    },
                    "max_chars": {"type": "integer"},
                    "material_id": {"type": "string"},
                },
                "required": ["locators"],
            },
            handler=reading_read,
        ),
        MCPToolSpec(
            name="reading_verify_quote",
            description=(
                "Verify that a quoted passage appears verbatim at the claimed locator (or locate "
                "its true locator if moved). Prevents hallucinated citations."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "locator": {"type": "integer"},
                    "quote": {"type": "string"},
                    "material_id": {"type": "string"},
                },
                "required": ["locator", "quote"],
            },
            handler=reading_verify_quote,
        ),
        MCPToolSpec(
            name="reading_annotate",
            description=(
                "Manage persistent verified annotations on the active reading material "
                "(action='add'|'list'|'delete'). Quotes are verified before saving."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["add", "list", "delete"],
                    },
                    "locator": {"type": "integer"},
                    "quote": {"type": "string"},
                    "note": {"type": "string"},
                    "color": {
                        "type": "string",
                        "enum": list(_ANNOTATION_COLORS),
                    },
                    "annotation_id": {"type": "string"},
                    "material_id": {"type": "string"},
                },
                "required": ["action"],
            },
            handler=reading_annotate,
        ),
    ]


__all__ = ["build_reading_tools"]
