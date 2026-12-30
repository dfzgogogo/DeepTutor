"""Bridge for DeepTutor knowledge bases, embedding config, and research (8 tools).

Reuses :class:`deeptutor.knowledge.manager.KnowledgeBaseManager`,
:mod:`deeptutor.knowledge.manifest`, :mod:`deeptutor.knowledge.initializer`,
:mod:`deeptutor.knowledge.add_documents`,
:mod:`deeptutor.services.config`, :mod:`deeptutor.services.embedding.config`,
:func:`deeptutor.tools.rag_tool.rag_search`, and
:mod:`deeptutor.tools.research_tools`.

Secrets are never persisted in plaintext: ``embedding_config`` stores only an
environment variable name (``api_key_env``, e.g. ``GEMINI_API_KEY``) and
resolves it in memory via ``embedding_config_scope`` at runtime.
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import os
import re
import shutil
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from .runtime import (
    MCPToolSpec,
    SessionState,
    error_payload,
    json_dump,
    parse_float_arg,
    parse_int_arg,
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
_INGESTABLE_SUFFIXES = _TEXT_SUFFIXES | {
    ".pdf",
    ".docx",
    ".pptx",
    ".xlsx",
    ".epub",
    ".html",
    ".htm",
}
_MAX_FALLBACK_FILE_BYTES = 1_000_000
_MAX_FALLBACK_TEXT_CHARS = 1_000_000

_PROVIDER_DEFAULTS: dict[str, dict[str, Any]] = {
    "gemini": {
        "model": "gemini-embedding-001",
        "dimension": 768,
        "api_key_env": "GEMINI_API_KEY",
        "batch_size": 10,
        "batch_delay": 0.6,
        "requires_key": True,
    },
    "ollama": {
        "model": "nomic-embed-text",
        "dimension": 0,
        "api_key_env": "",
        "base_url": "http://localhost:11434",
        "batch_size": 16,
        "batch_delay": 0.0,
        "requires_key": False,
    },
    "openai": {
        "model": "text-embedding-3-small",
        "dimension": 1536,
        "api_key_env": "OPENAI_API_KEY",
        "batch_size": 16,
        "batch_delay": 0.0,
        "requires_key": True,
    },
    "openai_compatible": {
        "model": "",
        "dimension": 0,
        "api_key_env": "EMBEDDING_API_KEY",
        "batch_size": 10,
        "batch_delay": 0.0,
        "requires_key": True,
    },
    "aliyun": {
        "model": "text-embedding-v3",
        "dimension": 1024,
        "api_key_env": "DASHSCOPE_API_KEY",
        "batch_size": 10,
        "batch_delay": 0.0,
        "requires_key": True,
    },
    "cohere": {
        "model": "embed-multilingual-v3.0",
        "dimension": 1024,
        "api_key_env": "COHERE_API_KEY",
        "batch_size": 16,
        "batch_delay": 0.0,
        "requires_key": True,
    },
    "jina": {
        "model": "jina-embeddings-v3",
        "dimension": 1024,
        "api_key_env": "JINA_API_KEY",
        "batch_size": 16,
        "batch_delay": 0.0,
        "requires_key": True,
    },
}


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


def _pdf_extractor_available() -> bool:
    return (
        importlib.util.find_spec("fitz") is not None
        or importlib.util.find_spec("pypdf") is not None
    )


def _extract_pdf_pages(
    path: Path, max_chars: int = _MAX_FALLBACK_TEXT_CHARS
) -> list[tuple[int, str]] | None:
    """Extract (1-indexed page number, text) pairs from a PDF, capped by text size."""
    try:
        try:
            import fitz  # type: ignore[import-untyped]
        except ImportError:
            fitz = None

        if fitz is not None:
            pages: list[tuple[int, str]] = []
            total_chars = 0
            with fitz.open(path) as doc:
                for page_idx, page in enumerate(doc, start=1):
                    text = page.get_text("text") or ""
                    if text.strip():
                        remaining = max_chars - total_chars
                        if remaining <= 0:
                            break
                        if len(text) > remaining:
                            text = text[:remaining]
                        pages.append((page_idx, text))
                        total_chars += len(text)
            return pages

        from pypdf import PdfReader  # type: ignore[import-untyped]

        reader = PdfReader(str(path))
        pages = []
        total_chars = 0
        for page_idx, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            if text.strip():
                remaining = max_chars - total_chars
                if remaining <= 0:
                    break
                if len(text) > remaining:
                    text = text[:remaining]
                pages.append((page_idx, text))
                total_chars += len(text)
        return pages
    except Exception:  # noqa: BLE001 - corrupt/encrypted/missing PDF extractor
        return None


def _find_match_offset(token: str, text_lower: str) -> int | None:
    if not token:
        return None
    if token.isascii():
        left = r"\b" if re.match(r"^\w", token) else ""
        right = r"\b" if re.search(r"\w$", token) else ""
        match = re.search(f"{left}{re.escape(token)}{right}", text_lower)
        return match.start() if match else None
    idx = text_lower.find(token)
    return idx if idx >= 0 else None


def _score_paragraph(para: str, query_lower: str, tokens: list[str]) -> int:
    lower = para.lower()
    score = 0
    if query_lower and _find_match_offset(query_lower, lower) is not None:
        score += 10
    for tok in tokens:
        if _find_match_offset(tok, lower) is not None:
            score += 2 if tok in query_lower else 1
    return score


def _make_excerpt(
    para: str, query_lower: str, tokens: list[str], max_len: int = 600
) -> str:
    if len(para) <= max_len:
        return para
    lower = para.lower()
    pos = _find_match_offset(query_lower, lower) if query_lower else None
    if pos is None:
        offsets = [
            off
            for tok in tokens
            if (off := _find_match_offset(tok, lower)) is not None
        ]
        pos = min(offsets) if offsets else 0
    start = max(0, pos - max_len // 2)
    end = min(len(para), start + max_len)
    if end == len(para):
        start = max(0, end - max_len)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(para) else ""
    trim_left = len(prefix)
    trim_right = len(suffix)
    inner = para[start + trim_left : end - trim_right]
    return f"{prefix}{inner}{suffix}"


def _local_text_search(
    root: Path,
    query: str,
    *,
    top_k: int = 6,
    source_path: str = "",
) -> dict[str, Any]:
    from deeptutor.knowledge.manifest import iter_kb_documents

    tokens = _tokenize(query)
    query_lower = query.lower().strip()
    all_docs = list(iter_kb_documents(root))
    if source_path:
        norm_filter = source_path.strip().replace("\\", "/")
        all_docs = [
            p
            for p in all_docs
            if p.relative_to(root).as_posix() == norm_filter or p.name == norm_filter
        ]

    hits: list[dict[str, Any]] = []
    skipped_non_text_files: list[str] = []

    for path in all_docs:
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()

        if suffix in _TEXT_SUFFIXES:
            try:
                if path.stat().st_size > _MAX_FALLBACK_FILE_BYTES:
                    skipped_non_text_files.append(rel)
                    continue
                content = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                skipped_non_text_files.append(rel)
                continue
            if not content.strip():
                continue

            paragraphs = [
                blk.strip() for blk in re.split(r"\n\s*\n", content) if blk.strip()
            ]
            for para in paragraphs:
                score = _score_paragraph(para, query_lower, tokens)
                if score > 0:
                    excerpt = _make_excerpt(para, query_lower, tokens)
                    hits.append(
                        {
                            "source": rel,
                            "citation": f"[{rel}]",
                            "score": score,
                            "excerpt": excerpt,
                        }
                    )
        elif suffix == ".pdf":
            pages = _extract_pdf_pages(path, max_chars=_MAX_FALLBACK_TEXT_CHARS)
            if not pages:
                skipped_non_text_files.append(rel)
                continue
            for page_num, page_text in pages:
                paragraphs = [
                    blk.strip()
                    for blk in re.split(r"\n\s*\n", page_text)
                    if blk.strip()
                ]
                for para in paragraphs:
                    score = _score_paragraph(para, query_lower, tokens)
                    if score > 0:
                        excerpt = _make_excerpt(para, query_lower, tokens)
                        hits.append(
                            {
                                "source": rel,
                                "page": page_num,
                                "citation": f"[{rel} p.{page_num}]",
                                "score": score,
                                "excerpt": excerpt,
                            }
                        )
        else:
            skipped_non_text_files.append(rel)

    hits.sort(key=lambda item: (-item["score"], item["source"]))
    warning = ""
    if skipped_non_text_files:
        preview = ", ".join(skipped_non_text_files[:5])
        extra = (
            f" (+{len(skipped_non_text_files) - 5} more)"
            if len(skipped_non_text_files) > 5
            else ""
        )
        warning = (
            f"{len(skipped_non_text_files)} file(s) could not be searched in local fallback "
            f"mode (unsupported, oversized, or unreadable): {preview}{extra}. "
            "Use reading_open/reading_search or read_file for those files."
        )
    return {
        "hits": hits[:top_k],
        "skipped_non_text_files": skipped_non_text_files,
        "warning": warning,
    }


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


def _active_embedding_metadata() -> dict[str, Any]:
    """Read active embedding settings without leaking any secret value."""
    from deeptutor.services.config import get_model_catalog_service

    catalog = get_model_catalog_service().load()
    emb = (catalog.get("services") or {}).get("embedding") or {}
    active_pid = emb.get("active_profile_id")
    active_mid = emb.get("active_model_id")
    profiles = emb.get("profiles") or []
    profile = next((p for p in profiles if p.get("id") == active_pid), None)
    models = (profile or {}).get("models") or []
    model = next((m for m in models if m.get("id") == active_mid), None)

    if not profile or not model:
        return {
            "configured": False,
            "provider": "",
            "model": "",
            "dimension": 0,
            "base_url": "",
            "api_key_env": "",
            "api_key_present": False,
            "ready_for_rag": False,
        }

    provider = str(profile.get("binding") or "").strip().lower()
    api_key_env = str(profile.get("api_key_env") or "").strip()
    inline_key = str(profile.get("api_key") or "").strip()
    env_key = os.environ.get(api_key_env, "").strip() if api_key_env else ""
    requires_key = _PROVIDER_DEFAULTS.get(provider, {}).get("requires_key", True)
    key_present = bool(env_key or inline_key)

    return {
        "configured": True,
        "profile_id": active_pid,
        "model_id": active_mid,
        "provider": provider,
        "model": str(model.get("model") or ""),
        "dimension": int(model.get("dimension") or 0),
        "base_url": str(profile.get("base_url") or ""),
        "api_key_env": api_key_env,
        "api_key_present": key_present,
        "requires_api_key": requires_key,
        "batch_size": profile.get("batch_size"),
        "batch_delay": profile.get("batch_delay"),
        "ready_for_rag": (not requires_key) or key_present,
    }


def _runtime_embedding_context() -> tuple[Any, dict[str, Any]]:
    """Build an ``embedding_config_scope`` with env-resolved API key in memory."""
    from copy import deepcopy

    from deeptutor.services.config import get_model_catalog_service
    from deeptutor.services.embedding.config import (
        embedding_config_scope,
        get_embedding_config,
    )

    meta = _active_embedding_metadata()
    if not meta["configured"] or not meta["ready_for_rag"]:
        return nullcontext(), meta

    catalog = deepcopy(get_model_catalog_service().load())
    api_key_env = meta.get("api_key_env") or ""
    env_key = os.environ.get(api_key_env, "").strip() if api_key_env else ""
    if env_key:
        emb = (catalog.get("services") or {}).get("embedding") or {}
        active_pid = emb.get("active_profile_id")
        for profile in emb.get("profiles") or []:
            if (
                profile.get("id") == active_pid
                and not str(profile.get("api_key") or "").strip()
            ):
                profile["api_key"] = env_key
                break

    cfg = get_embedding_config(catalog=catalog)
    return embedding_config_scope(cfg), meta


def _collect_source_files(raw_paths: Any) -> list[Path]:
    if isinstance(raw_paths, str):
        raw_paths = [raw_paths]
    if not isinstance(raw_paths, list) or not raw_paths:
        raise ValueError(
            "source_paths must be a non-empty list of file or directory paths."
        )

    collected: list[Path] = []
    seen: set[Path] = set()
    for raw in raw_paths:
        candidate = Path(str(raw or "").strip()).expanduser().resolve()
        if not candidate.exists():
            raise ValueError(f"Path not found: {candidate}")
        if candidate.is_file():
            if candidate not in seen:
                collected.append(candidate)
                seen.add(candidate)
        elif candidate.is_dir():
            for child in sorted(candidate.rglob("*")):
                if any(
                    part.startswith(".") or part == "__pycache__"
                    for part in child.parts
                ):
                    continue
                if child.is_file() and child.suffix.lower() in _INGESTABLE_SUFFIXES:
                    resolved = child.resolve()
                    if resolved not in seen:
                        collected.append(resolved)
                        seen.add(resolved)
    if not collected:
        raise ValueError("No supported document files found in source_paths.")
    return collected


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _existing_raw_hashes(kb_dir: Path) -> dict[str, str]:
    raw_dir = kb_dir / "raw"
    hashes: dict[str, str] = {}
    if not raw_dir.is_dir():
        return hashes
    for existing in raw_dir.iterdir():
        if existing.is_file():
            try:
                hashes[_sha256_file(existing)] = existing.name
            except OSError:
                continue
    return hashes


def _copy_raw_files(kb_dir: Path, files: list[Path]) -> tuple[list[str], list[str]]:
    raw_dir = kb_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    existing_hashes = _existing_raw_hashes(kb_dir)
    copied: list[str] = []
    skipped_duplicates: list[str] = []
    for src in files:
        src_hash = _sha256_file(src)
        if src_hash in existing_hashes:
            skipped_duplicates.append(src.name)
            continue
        dest = raw_dir / src.name
        if dest.exists() and dest.resolve() != src.resolve():
            stem, suffix = src.stem, src.suffix
            idx = 1
            while (raw_dir / f"{stem}_{idx}{suffix}").exists():
                idx += 1
            dest = raw_dir / f"{stem}_{idx}{suffix}"
        if not dest.exists() or dest.resolve() != src.resolve():
            shutil.copy2(src, dest)
        existing_hashes[src_hash] = dest.name
        copied.append(dest.name)
    return copied, skipped_duplicates


def build_knowledge_research_tools(_state: SessionState) -> list[MCPToolSpec]:
    """Return the eight Knowledge Base, Embedding, & Research MCP tool specs."""

    async def embedding_config(args: dict[str, Any]) -> str:
        from deeptutor.services.config import get_model_catalog_service

        action = str(args.get("action") or "status").strip().lower()

        if action == "status":
            meta = await asyncio.to_thread(_active_embedding_metadata)
            return json_dump({"ok": True, "embedding": meta})

        if action == "clear":

            def _clear() -> dict[str, Any]:
                svc = get_model_catalog_service()
                catalog = svc.load()
                emb = catalog.setdefault("services", {}).setdefault("embedding", {})
                emb["profiles"] = [
                    p
                    for p in (emb.get("profiles") or [])
                    if not str(p.get("id") or "").startswith("agy_")
                ]
                emb["active_profile_id"] = None
                emb["active_model_id"] = None
                svc.save(catalog)
                return _active_embedding_metadata()

            meta = await asyncio.to_thread(_clear)
            return json_dump({"ok": True, "action": "cleared", "embedding": meta})

        if action == "configure":
            provider = str(args.get("provider") or "gemini").strip().lower()
            defaults = _PROVIDER_DEFAULTS.get(
                provider, _PROVIDER_DEFAULTS["openai_compatible"]
            )
            model_name = str(args.get("model") or defaults["model"]).strip()
            if not model_name:
                return error_payload(
                    f"Provider {provider!r} requires an explicit 'model' name."
                )

            try:
                dimension = parse_int_arg(
                    args, "dimension", default=int(defaults["dimension"])
                )
                batch_size = parse_int_arg(
                    args, "batch_size", default=int(defaults["batch_size"])
                )
                batch_delay = parse_float_arg(
                    args, "batch_delay", default=float(defaults["batch_delay"])
                )
            except ValueError as exc:
                return error_payload(str(exc), provider=provider)
            base_url = str(
                args.get("base_url") or defaults.get("base_url") or ""
            ).strip()
            api_key_env = (
                str(args["api_key_env"]).strip()
                if "api_key_env" in args and args["api_key_env"] is not None
                else str(defaults["api_key_env"])
            )

            def _save() -> dict[str, Any]:
                svc = get_model_catalog_service()
                catalog = svc.load()
                emb = catalog.setdefault("services", {}).setdefault("embedding", {})
                profiles = list(emb.get("profiles") or [])
                profile_id = f"agy_{provider}_embedding"
                model_id = (
                    f"agy_{provider}_{re.sub(r'[^a-zA-Z0-9._-]+', '_', model_name)}"
                )

                new_profile: dict[str, Any] = {
                    "id": profile_id,
                    "name": f"Antigravity {provider.capitalize()} Embedding",
                    "binding": provider,
                    "base_url": base_url,
                    # Never persist raw secrets to disk; resolve api_key_env at runtime.
                    "api_key": "",
                    "api_key_env": api_key_env,
                    "batch_size": batch_size,
                    "batch_delay": batch_delay,
                    "models": [
                        {
                            "id": model_id,
                            "name": model_name,
                            "model": model_name,
                            "dimension": dimension,
                            "send_dimensions": dimension > 0,
                        }
                    ],
                }
                profiles = [p for p in profiles if p.get("id") != profile_id]
                profiles.append(new_profile)
                emb["profiles"] = profiles
                emb["active_profile_id"] = profile_id
                emb["active_model_id"] = model_id
                svc.save(catalog)
                return _active_embedding_metadata()

            try:
                meta = await asyncio.to_thread(_save)
                hint = ""
                if meta.get("requires_api_key") and not meta.get("api_key_present"):
                    env_name = meta.get("api_key_env") or "GEMINI_API_KEY"
                    hint = (
                        f"Set environment variable {env_name} (in mcp_config.json env or your shell) "
                        "to enable vector RAG indexing and search."
                    )
                return json_dump(
                    {
                        "ok": True,
                        "action": "configured",
                        "embedding": meta,
                        "hint": hint,
                    }
                )
            except (OSError, ValueError, RuntimeError) as exc:
                return error_payload(str(exc), provider=provider)

        return error_payload("action must be 'status', 'configure', or 'clear'.")

    async def kb_create(args: dict[str, Any]) -> str:
        from deeptutor.knowledge.initializer import (
            initialize_knowledge_base,
            validate_knowledge_base_name,
        )

        kb_name = str(args.get("kb_name") or "").strip()
        mode = str(args.get("mode") or "auto").strip().lower()
        rag_provider = str(args.get("rag_provider") or "").strip() or None
        if not kb_name:
            return error_payload("kb_create requires 'kb_name'.")
        if mode not in {"auto", "rag", "raw_only"}:
            return error_payload("mode must be 'auto', 'rag', or 'raw_only'.")

        try:
            validate_knowledge_base_name(kb_name)
            files = _collect_source_files(args.get("source_paths"))
        except ValueError as exc:
            return error_payload(str(exc), kb_name=kb_name)

        try:
            kb_root, _manager = _kb_root_and_manager()
        except Exception as exc:  # noqa: BLE001 - catalog corruption or IO error
            return error_payload(str(exc), kb_name=kb_name)
        kb_dir = kb_root / kb_name
        ctx, emb_meta = _runtime_embedding_context()

        if mode == "rag" and not emb_meta.get("ready_for_rag"):
            return error_payload(
                "Vector RAG requested but no ready embedding model is configured. "
                "Call embedding_config(action='configure', provider='gemini') and set GEMINI_API_KEY.",
                kb_name=kb_name,
                embedding=emb_meta,
            )

        if mode != "raw_only" and emb_meta.get("ready_for_rag"):
            try:
                with ctx:
                    ok = await initialize_knowledge_base(
                        kb_name=kb_name,
                        source_files=[str(f) for f in files],
                        base_dir=str(kb_root),
                        rag_provider=rag_provider,
                    )
                if ok:
                    return json_dump(
                        {
                            "ok": True,
                            "kb_name": kb_name,
                            "backend": "rag",
                            "document_count": len(files),
                            "files": [f.name for f in files],
                            "embedding": {
                                "provider": emb_meta.get("provider"),
                                "model": emb_meta.get("model"),
                                "dimension": emb_meta.get("dimension"),
                            },
                        }
                    )
            except Exception as exc:  # noqa: BLE001
                if mode == "rag":
                    return error_payload(
                        f"RAG initialization failed: {exc}", kb_name=kb_name
                    )
                copied, skipped_duplicates = await asyncio.to_thread(
                    _copy_raw_files, kb_dir, files
                )
                return json_dump(
                    {
                        "ok": True,
                        "kb_name": kb_name,
                        "backend": "raw_only",
                        "fallback_reason": f"{type(exc).__name__}: {exc}",
                        "document_count": len(copied),
                        "files": copied,
                        "skipped_duplicates": skipped_duplicates,
                    }
                )

        copied, skipped_duplicates = await asyncio.to_thread(
            _copy_raw_files, kb_dir, files
        )
        pdf_note = (
            "text files and PDFs"
            if _pdf_extractor_available()
            else "plain-text files only (install pymupdf or pypdf for PDF search)"
        )
        return json_dump(
            {
                "ok": True,
                "kb_name": kb_name,
                "backend": "raw_only",
                "document_count": len(copied),
                "files": copied,
                "skipped_duplicates": skipped_duplicates,
                "hint": (
                    f"Created lightweight KB (kb_search fallback supports {pdf_note}). "
                    "Configure Gemini or Ollama via embedding_config to upgrade to vector/hybrid RAG."
                ),
            }
        )

    async def kb_add_documents(args: dict[str, Any]) -> str:
        from deeptutor.knowledge.add_documents import add_documents

        kb_name = str(args.get("kb_name") or "").strip()
        if not kb_name:
            return error_payload("kb_add_documents requires 'kb_name'.")
        try:
            files = _collect_source_files(args.get("source_paths"))
        except ValueError as exc:
            return error_payload(str(exc), kb_name=kb_name)

        try:
            kb_root, manager = _kb_root_and_manager()
            kb_dir, _entry = _load_kb_entry(kb_root, kb_name, manager)
        except Exception as exc:  # noqa: BLE001 - catalog corruption or IO error
            return error_payload(str(exc), kb_name=kb_name)
        if not kb_dir.exists():
            return error_payload(
                f"Knowledge base {kb_name!r} does not exist. Call kb_create first.",
                kb_name=kb_name,
            )

        ctx, emb_meta = _runtime_embedding_context()
        if emb_meta.get("ready_for_rag") and (kb_dir / "metadata.json").is_file():
            existing_hashes = await asyncio.to_thread(_existing_raw_hashes, kb_dir)
            unique_files: list[Path] = []
            skipped_duplicates: list[str] = []
            for src in files:
                src_hash = await asyncio.to_thread(_sha256_file, src)
                if src_hash in existing_hashes:
                    skipped_duplicates.append(src.name)
                else:
                    existing_hashes[src_hash] = src.name
                    unique_files.append(src)
            if not unique_files:
                return json_dump(
                    {
                        "ok": True,
                        "kb_name": kb_name,
                        "backend": "rag",
                        "added_count": 0,
                        "files": [],
                        "skipped_duplicates": skipped_duplicates,
                    }
                )
            try:
                with ctx:
                    added_count = await add_documents(
                        kb_name=kb_name,
                        source_files=[str(f) for f in unique_files],
                        base_dir=str(kb_root),
                    )
                return json_dump(
                    {
                        "ok": True,
                        "kb_name": kb_name,
                        "backend": "rag",
                        "added_count": added_count,
                        "files": [f.name for f in unique_files],
                        "skipped_duplicates": skipped_duplicates,
                    }
                )
            except Exception as exc:  # noqa: BLE001
                copied, copy_skipped = await asyncio.to_thread(
                    _copy_raw_files, kb_dir, unique_files
                )
                return json_dump(
                    {
                        "ok": True,
                        "kb_name": kb_name,
                        "backend": "raw_only",
                        "fallback_reason": f"{type(exc).__name__}: {exc}",
                        "added_count": len(copied),
                        "files": copied,
                        "skipped_duplicates": skipped_duplicates + copy_skipped,
                    }
                )

        copied, skipped_duplicates = await asyncio.to_thread(
            _copy_raw_files, kb_dir, files
        )
        return json_dump(
            {
                "ok": True,
                "kb_name": kb_name,
                "backend": "raw_only",
                "added_count": len(copied),
                "files": copied,
                "skipped_duplicates": skipped_duplicates,
            }
        )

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
        except Exception as exc:  # noqa: BLE001 - catalog corruption or IO error
            return error_payload(str(exc))

    async def kb_files(args: dict[str, Any]) -> str:
        from deeptutor.knowledge.manifest import build_manifest, render_manifest_report

        kb_name = str(args.get("kb_name") or "").strip()
        pattern = str(args.get("pattern") or "").strip()
        try:
            limit = parse_int_arg(args, "limit", default=200, min_value=1, max_value=1000)
        except ValueError as exc:
            return error_payload(str(exc), kb_name=kb_name)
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
        except Exception as exc:  # noqa: BLE001 - catalog corruption or IO error
            return error_payload(str(exc), kb_name=kb_name)

    async def kb_search(args: dict[str, Any]) -> str:
        from deeptutor.knowledge.manifest import document_root

        kb_name = str(args.get("kb_name") or "").strip()
        query = str(args.get("query") or "").strip()
        source_path = str(args.get("source_path") or "").strip()
        try:
            top_k = parse_int_arg(args, "top_k", default=6, min_value=1, max_value=20)
        except ValueError as exc:
            return error_payload(str(exc), kb_name=kb_name)
        if not kb_name or not query:
            return error_payload("kb_search requires 'kb_name' and non-empty 'query'.")

        try:
            kb_root, manager = _kb_root_and_manager()
            kb_dir, entry = _load_kb_entry(kb_root, kb_name, manager)
        except Exception as exc:  # noqa: BLE001 - catalog corruption or IO error
            return error_payload(str(exc), kb_name=kb_name)
        if not kb_dir.exists():
            return error_payload(
                f"Knowledge base {kb_name!r} does not exist.", kb_name=kb_name
            )

        fallback_reason = ""
        ctx, emb_meta = _runtime_embedding_context()
        if not emb_meta.get("ready_for_rag"):
            fallback_reason = "Embedding model is not configured or API key is missing."
        elif not (kb_dir / "metadata.json").is_file():
            fallback_reason = (
                f"RAG index not found for {kb_name!r} (metadata.json missing)."
            )
        else:
            from deeptutor.tools.rag_tool import rag_search

            try:
                with ctx:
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

        local_result = await asyncio.to_thread(
            _local_text_search, doc_root, query, top_k=top_k, source_path=source_path
        )
        payload: dict[str, Any] = {
            "ok": True,
            "backend": "local_text_fallback",
            "fallback_reason": fallback_reason,
            "kb_name": kb_name,
            "query": query,
            "hits": local_result["hits"],
            "skipped_non_text_files": local_result["skipped_non_text_files"],
        }
        if local_result["warning"]:
            payload["warning"] = local_result["warning"]
        return json_dump(payload)

    async def paper_search(args: dict[str, Any]) -> str:
        from deeptutor.tools.research_tools import ResearchLiteratureTool

        query = str(args.get("query") or "").strip()
        followups = args.get("followups") or []
        try:
            max_results = parse_int_arg(
                args, "max_results", default=10, min_value=1, max_value=25
            )
        except ValueError as exc:
            return error_payload(str(exc), query=query)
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
            if isinstance(parsed, dict):
                if (
                    isinstance(parsed.get("next_step"), str)
                    and "with preprint" in parsed["next_step"]
                ):
                    parsed["next_step"] = parsed["next_step"].replace(
                        "with preprint",
                        "with research_primary_source(mode='preprint')",
                    )
                if isinstance(parsed.get("papers"), list):
                    parsed["papers"] = parsed["papers"][:max_results]
                    if isinstance(parsed.get("comparative_matrix"), list):
                        parsed["comparative_matrix"] = parsed["comparative_matrix"][
                            :max_results
                        ]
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
            default_msg = (
                "timed out fetching or parsing source"
                if isinstance(exc, (TimeoutError, asyncio.TimeoutError))
                else "unexpected error fetching or parsing source"
            )
            return error_payload(
                f"{type(exc).__name__}: {str(exc).strip() or default_msg}", mode=mode
            )

    return [
        MCPToolSpec(
            name="embedding_config",
            description=(
                "Inspect, configure, or clear DeepTutor's active Embedding model for vector/hybrid "
                "RAG (e.g. Google AI Studio Free Tier 'gemini' + 'gemini-embedding-001' at 768 dims, "
                "local 'ollama' + 'nomic-embed-text', or 'openai'). Stores only api_key_env, never raw keys."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["status", "configure", "clear"],
                    },
                    "provider": {
                        "type": "string",
                        "enum": sorted(_PROVIDER_DEFAULTS),
                        "description": "Embedding provider (default 'gemini').",
                    },
                    "model": {
                        "type": "string",
                        "description": "Model name, e.g. 'gemini-embedding-001', 'gemini-embedding-2', 'nomic-embed-text'.",
                    },
                    "dimension": {
                        "type": "integer",
                        "description": "Output vector dimension (default 768 for Gemini to keep FAISS compact; 0 = provider default).",
                    },
                    "base_url": {
                        "type": "string",
                        "description": "Optional custom endpoint (auto-resolved for Gemini/Ollama/OpenAI).",
                    },
                    "api_key_env": {
                        "type": "string",
                        "description": "Environment variable holding the API key (default 'GEMINI_API_KEY' for gemini, '' for ollama).",
                    },
                    "batch_size": {"type": "integer"},
                    "batch_delay": {
                        "type": "number",
                        "description": "Seconds between embedding batches (default 0.6 for Gemini free tier pacing).",
                    },
                },
                "required": ["action"],
            },
            handler=embedding_config,
        ),
        MCPToolSpec(
            name="kb_create",
            description=(
                "Create a DeepTutor knowledge base from local files or directories. Builds a "
                "vector/hybrid RAG index (FAISS + BM25) when an embedding model is ready, or "
                "stages a lightweight full-text KB immediately if no embedding model is configured."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "kb_name": {"type": "string"},
                    "source_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Local file and/or directory paths to ingest.",
                    },
                    "mode": {
                        "type": "string",
                        "enum": ["auto", "rag", "raw_only"],
                        "description": "'auto' uses RAG if embedding is ready else raw_only; 'rag' requires embedding; 'raw_only' skips indexing.",
                    },
                    "rag_provider": {"type": "string"},
                },
                "required": ["kb_name", "source_paths"],
            },
            handler=kb_create,
        ),
        MCPToolSpec(
            name="kb_add_documents",
            description="Incrementally add local files or directories to an existing DeepTutor knowledge base.",
            input_schema={
                "type": "object",
                "properties": {
                    "kb_name": {"type": "string"},
                    "source_paths": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                },
                "required": ["kb_name", "source_paths"],
            },
            handler=kb_add_documents,
        ),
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
