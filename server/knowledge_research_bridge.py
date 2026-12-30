"""Bridge for DeepTutor knowledge bases and primary-source research (5 tools).

Reuses :class:`deeptutor.knowledge.manager.KnowledgeBaseManager`,
:mod:`deeptutor.knowledge.manifest`, :func:`deeptutor.tools.rag_tool.rag_search`,
and :mod:`deeptutor.tools.research_tools`. When optional RAG dependencies or
vector indices are unavailable, ``kb_search`` falls back cleanly to
deterministic full-text excerpt search across readable KB files.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import Any

from .runtime import (
    MCPToolSpec,
    SessionState,
    error_payload,
    json_dump,
    parse_tool_json,
)

_TEXT_SUFFIXES = {
    ".md",
    ".markdown",
    ".txt",
    ".rst",
    ".csv",
    ".json",
    ".yaml",
    ".yml",
    ".py",
    ".tex",
}
_MAX_FALLBACK_FILE_BYTES = 1_000_000


def _tokenize(text: str) -> list[str]:
    lowered = text.lower()
    words = re.findall(r"[a-z0-9_]+", lowered)
    cjk_runs = re.findall(r"[\u3400-\u9fff]{2,}", text)
    tokens: list[str] = list(words)
    for run in cjk_runs:
        tokens.append(run)
        if len(run) > 2:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    return [t for t in dict.fromkeys(tokens) if len(t) >= 2]


def _local_text_search(
    root: Path,
    query: str,
    *,
    top_k: int = 6,
    source_path: str = "",
) -> list[dict[str, Any]]:
    from deeptutor.knowledge.manifest import iter_kb_documents

    tokens = _tokenize(query)
    query_lower = query.lower().strip()
    candidates = [
        p for p in iter_kb_documents(root) if p.suffix.lower() in _TEXT_SUFFIXES
    ]
    if source_path:
        norm_filter = source_path.strip().replace("\\", "/")
        candidates = [
            p
            for p in candidates
            if p.relative_to(root).as_posix() == norm_filter or p.name == norm_filter
        ]

    hits: list[dict[str, Any]] = []
    for path in candidates:
        try:
            if path.stat().st_size > _MAX_FALLBACK_FILE_BYTES:
                continue
            content = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if not content.strip():
            continue

        rel = path.relative_to(root).as_posix()
        paragraphs = [
            blk.strip() for blk in re.split(r"\n\s*\n", content) if blk.strip()
        ]
        for para in paragraphs:
            lower = para.lower()
            score = 0
            if query_lower and query_lower in lower:
                score += 10
            for tok in tokens:
                if tok in lower:
                    score += 2 if tok in query_lower else 1
            if score > 0:
                excerpt = para if len(para) <= 600 else para[:597].rstrip() + "..."
                hits.append(
                    {
                        "source": rel,
                        "citation": f"[{rel}]",
                        "score": score,
                        "excerpt": excerpt,
                    }
                )

    hits.sort(key=lambda item: (-item["score"], item["source"]))
    return hits[:top_k]


def _kb_root_and_manager() -> tuple[Path, Any]:
    from deeptutor.knowledge.manager import KnowledgeBaseManager
    from deeptutor.services.path_service import get_path_service

    kb_root = get_path_service().get_knowledge_bases_root()
    kb_root.mkdir(parents=True, exist_ok=True)
    return kb_root, KnowledgeBaseManager(base_dir=str(kb_root))


def _load_kb_entry(
    kb_root: Path, kb_name: str, manager: Any
) -> tuple[Path, dict[str, Any]]:
    from deeptutor.services.rag.kb_paths import resolve_kb_dir

    config = getattr(manager, "config", {}) or {}
    kbs_map = config.get("knowledge_bases", {}) if isinstance(config, dict) else {}
    entry = kbs_map.get(kb_name, {}) if isinstance(kbs_map, dict) else {}
    if not isinstance(entry, dict):
        entry = {}
    return resolve_kb_dir(kb_root, kb_name), entry


def build_knowledge_research_tools(_state: SessionState) -> list[MCPToolSpec]:
    """Return the five Knowledge Base & Research MCP tool specifications."""

    async def kb_list(_args: dict[str, Any]) -> str:
        from deeptutor.knowledge.manifest import build_manifest

        def _scan() -> list[dict[str, Any]]:
            kb_root, manager = _kb_root_and_manager()
            names = list(manager.list_knowledge_bases())
            seen = set(names)
            for child in sorted(kb_root.iterdir()):
                if (
                    child.is_dir()
                    and not child.name.startswith(("__", "."))
                    and child.name not in seen
                    and (child / "raw").is_dir()
                ):
                    names.append(child.name)
                    seen.add(child.name)
            rows: list[dict[str, Any]] = []
            for name in names:
                kb_dir, entry = _load_kb_entry(kb_root, name, manager)
                manifest = build_manifest(
                    name=name, kb_dir=kb_dir, entry=entry, limit=10
                )
                rows.append(
                    {
                        "name": name,
                        "total_documents": manifest.total,
                        "provider": manifest.provider,
                        "status": manifest.status,
                        "unavailable": manifest.unavailable,
                    }
                )
            return rows

        try:
            kbs = await asyncio.to_thread(_scan)
            return json_dump({"ok": True, "count": len(kbs), "knowledge_bases": kbs})
        except (OSError, ValueError, RuntimeError) as exc:
            return error_payload(str(exc))

    async def kb_files(args: dict[str, Any]) -> str:
        from deeptutor.knowledge.manifest import build_manifest, render_manifest_report

        kb_name = str(args.get("kb_name") or "").strip()
        pattern = str(args.get("pattern") or "").strip()
        limit = max(1, min(int(args.get("limit") or 200), 1000))
        if not kb_name:
            return error_payload("kb_files requires 'kb_name'.")

        def _inspect() -> dict[str, Any]:
            kb_root, manager = _kb_root_and_manager()
            kb_dir, entry = _load_kb_entry(kb_root, kb_name, manager)
            manifest = build_manifest(
                name=kb_name, kb_dir=kb_dir, entry=entry, limit=limit, pattern=pattern
            )
            return {
                "ok": True,
                "kb_name": manifest.name,
                "total": manifest.total,
                "matched": manifest.matched,
                "documents": [
                    {"name": d.name, "size": d.size} for d in manifest.documents
                ],
                "unavailable": manifest.unavailable,
                "report": render_manifest_report(manifest, language="en"),
            }

        try:
            payload = await asyncio.to_thread(_inspect)
            return json_dump(payload)
        except (OSError, ValueError, RuntimeError) as exc:
            return error_payload(str(exc), kb_name=kb_name)

    async def kb_search(args: dict[str, Any]) -> str:
        from deeptutor.knowledge.manifest import document_root
        from deeptutor.tools.rag_tool import rag_search

        kb_name = str(args.get("kb_name") or "").strip()
        query = str(args.get("query") or "").strip()
        source_path = str(args.get("source_path") or "").strip()
        top_k = max(1, min(int(args.get("top_k") or 6), 20))
        if not kb_name or not query:
            return error_payload("kb_search requires 'kb_name' and non-empty 'query'.")

        kb_root, manager = _kb_root_and_manager()
        kb_dir, entry = _load_kb_entry(kb_root, kb_name, manager)
        if not kb_dir.exists():
            return error_payload(
                f"Knowledge base {kb_name!r} does not exist.", kb_name=kb_name
            )

        fallback_reason = ""
        try:
            rag_result = await rag_search(
                query=query,
                kb_name=kb_name,
                kb_base_dir=str(kb_root),
            )
            rag_error = (
                rag_result.get("error_type") or rag_result.get("error")
                if isinstance(rag_result, dict)
                else None
            )
            if not rag_error:
                return json_dump(
                    {
                        "ok": True,
                        "backend": "rag",
                        "kb_name": kb_name,
                        "query": query,
                        "result": rag_result,
                    }
                )
            fallback_reason = str(rag_error)
        except Exception as exc:  # noqa: BLE001 - graceful fallback when RAG deps/index absent
            fallback_reason = f"{type(exc).__name__}: {exc}"

        doc_root = document_root(kb_dir, entry)
        if doc_root is None or not doc_root.is_dir():
            return error_payload(
                f"RAG unavailable ({fallback_reason}) and no local document root found for {kb_name!r}.",
                kb_name=kb_name,
            )

        hits = await asyncio.to_thread(
            _local_text_search, doc_root, query, top_k=top_k, source_path=source_path
        )
        return json_dump(
            {
                "ok": True,
                "backend": "local_text_fallback",
                "fallback_reason": fallback_reason,
                "kb_name": kb_name,
                "query": query,
                "hits": hits,
            }
        )

    async def paper_search(args: dict[str, Any]) -> str:
        from deeptutor.tools.research_tools import ResearchLiteratureTool

        query = str(args.get("query") or "").strip()
        followups = args.get("followups") or []
        max_results = max(1, min(int(args.get("max_results") or 10), 25))
        if not query:
            return error_payload("paper_search requires a non-empty 'query'.")
        if not isinstance(followups, list):
            return error_payload("followups must be an array of query strings.")

        try:
            result = await ResearchLiteratureTool().execute(
                topic=query, followups=[str(q) for q in followups[:3]]
            )
            if not result.success:
                return error_payload(result.content, query=query)
            parsed = parse_tool_json(result.content)
            if isinstance(parsed, dict) and isinstance(parsed.get("papers"), list):
                parsed["papers"] = parsed["papers"][:max_results]
                parsed["ok"] = True
                return json_dump(parsed)
            return json_dump({"ok": True, "query": query, "result": parsed})
        except Exception as exc:  # noqa: BLE001
            return error_payload(f"arXiv literature search failed: {exc}", query=query)

    async def research_primary_source(args: dict[str, Any]) -> str:
        from deeptutor.tools.research_tools import PreprintTool, ResearchAuditTool

        mode = str(args.get("mode") or "preprint").strip().lower()
        try:
            if mode == "preprint":
                paper = str(args.get("paper") or "").strip()
                if not paper:
                    return error_payload(
                        "mode='preprint' requires 'paper' (arXiv ID or URL)."
                    )
                result = await PreprintTool().execute(
                    paper=paper,
                    action=str(args.get("action") or "read"),
                    pages=args.get("pages"),
                )
            elif mode == "audit":
                paper = str(args.get("paper") or "").strip()
                repo_url = str(
                    args.get("repo_url") or args.get("repository") or ""
                ).strip()
                if not paper or not repo_url:
                    return error_payload(
                        "mode='audit' requires both 'paper' and 'repo_url'."
                    )
                files = [str(args["path"])] if args.get("path") else args.get("files")
                result = await ResearchAuditTool().execute(
                    paper=paper,
                    repository=repo_url,
                    ref=str(args.get("ref") or "HEAD"),
                    files=files,
                    pages=args.get("pages"),
                )
            else:
                return error_payload("mode must be 'preprint' or 'audit'.")

            if not result.success:
                return error_payload(result.content, mode=mode)
            parsed = parse_tool_json(result.content)
            if isinstance(parsed, dict):
                parsed["ok"] = True
                return json_dump(parsed)
            return json_dump({"ok": True, "mode": mode, "result": parsed})
        except Exception as exc:  # noqa: BLE001
            return error_payload(str(exc), mode=mode)

    return [
        MCPToolSpec(
            name="kb_list",
            description="List DeepTutor knowledge bases under DEEPTUTOR_HOME with document counts.",
            input_schema={"type": "object", "properties": {}},
            handler=kb_list,
        ),
        MCPToolSpec(
            name="kb_files",
            description="List documents stored in a DeepTutor knowledge base (with optional glob/substring filter).",
            input_schema={
                "type": "object",
                "properties": {
                    "kb_name": {"type": "string"},
                    "pattern": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["kb_name"],
            },
            handler=kb_files,
        ),
        MCPToolSpec(
            name="kb_search",
            description=(
                "Search a DeepTutor knowledge base. Uses configured RAG index when available, "
                "falling back cleanly to deterministic full-text excerpt search across local documents."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "kb_name": {"type": "string"},
                    "query": {"type": "string"},
                    "top_k": {"type": "integer"},
                    "source_path": {"type": "string"},
                },
                "required": ["kb_name", "query"],
            },
            handler=kb_search,
        ),
        MCPToolSpec(
            name="paper_search",
            description=(
                "Search arXiv primary-source preprints via DeepTutor's ResearchLiteratureTool "
                "(supports up to 3 evidence-driven follow-up queries)."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer"},
                    "followups": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["query"],
            },
            handler=paper_search,
        ),
        MCPToolSpec(
            name="research_primary_source",
            description=(
                "Inspect primary research sources safely without executing code: mode='preprint' "
                "reads versioned arXiv papers; mode='audit' compares a paper against pinned GitHub files."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["preprint", "audit"]},
                    "paper": {"type": "string"},
                    "pages": {"type": "array", "items": {"type": "integer"}},
                    "action": {
                        "type": "string",
                        "enum": ["read", "figures", "discussion"],
                    },
                    "repo_url": {"type": "string"},
                    "path": {"type": "string"},
                    "files": {"type": "array", "items": {"type": "string"}},
                    "ref": {"type": "string"},
                },
                "required": ["mode"],
            },
            handler=research_primary_source,
        ),
    ]


__all__ = ["build_knowledge_research_tools"]
