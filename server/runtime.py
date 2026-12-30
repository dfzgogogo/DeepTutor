"""Runtime bootstrap, path resolution, and shared MCP helpers."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MCPHandler = Callable[[dict[str, Any]], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class MCPToolSpec:
    """Declarative specification for one MCP tool exposed by the bridge."""

    name: str
    description: str
    input_schema: dict[str, Any]
    handler: MCPHandler


@dataclass
class SessionState:
    """Per-process convenience cursors so callers may omit active IDs.

    Every tool still accepts explicit IDs, which always override these cursors.
    """

    active_mastery_path_id: str = ""
    mastery_modes: dict[str, str] = field(default_factory=dict)
    mastery_quiz_requests: dict[tuple[str, str], dict[str, Any]] = field(
        default_factory=dict
    )
    mastery_grade_requests: dict[tuple[str, str], dict[str, Any]] = field(
        default_factory=dict
    )
    active_reading_material_id: str = ""
    active_solve_session_id: str = ""

    def get_mastery_mode(self, path_id: str) -> str:
        return self.mastery_modes.get(path_id, "outline")

    def set_mastery_mode(self, path_id: str, mode: str) -> None:
        self.mastery_modes[path_id] = mode


def ensure_deeptutor_importable() -> None:
    """Add the DeepTutor repository root to ``sys.path`` if needed."""
    env_root = os.environ.get("DEEPTUTOR_REPO_ROOT", "").strip()
    candidates: list[Path] = []
    if env_root:
        candidates.append(Path(env_root).expanduser().resolve())
    # When run inside a DeepTutor source checkout: plugins/<name>/server/runtime.py -> parents[3]
    resolved_parents = Path(__file__).resolve().parents
    if len(resolved_parents) > 3:
        candidates.append(resolved_parents[3])

    for candidate in candidates:
        if (candidate / "deeptutor" / "__init__.py").is_file():
            root_str = str(candidate)
            if root_str not in sys.path:
                sys.path.insert(0, root_str)
            break


def _is_unexpanded_placeholder(value: str) -> bool:
    stripped = value.strip()
    return not stripped or (stripped.startswith("${") and stripped.endswith("}"))


def resolve_runtime_home(home: str | None = None) -> Path:
    """Resolve ``DEEPTUTOR_HOME`` cleanly, ignoring unexpanded placeholders."""
    if home is not None and not _is_unexpanded_placeholder(str(home)):
        return Path(home).expanduser().resolve()

    env_home = os.environ.get("DEEPTUTOR_HOME", "")
    if not _is_unexpanded_placeholder(env_home):
        return Path(env_home).expanduser().resolve()

    return (Path.home() / ".deeptutor").resolve()


def bootstrap_runtime(home: str | None = None) -> Path:
    """Ensure DeepTutor is importable and bind runtime storage to *home*."""
    ensure_deeptutor_importable()
    resolved = resolve_runtime_home(home)
    (resolved / "data" / "user").mkdir(parents=True, exist_ok=True)
    os.environ["DEEPTUTOR_HOME"] = str(resolved)

    from deeptutor.services.path_service import PathService

    PathService.reset_instance()
    return resolved


def json_dump(data: Any) -> str:
    """Serialize tool output to compact UTF-8-friendly JSON."""
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def error_payload(message: str, **extra: Any) -> str:
    """Return a consistent structured error payload instead of crashing."""
    payload: dict[str, Any] = {"ok": False, "error": str(message)}
    payload.update(extra)
    return json_dump(payload)


def parse_tool_json(raw: str) -> Any:
    """Parse JSON returned by a reused DeepTutor tool, falling back to text."""
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return {"raw": raw}


def parse_int_arg(
    args: dict[str, Any],
    key: str,
    *,
    default: int | None = None,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    """Parse an integer tool argument safely, rejecting booleans and bad strings."""
    raw = args.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is None:
            raise ValueError(f"{key!r} must be an integer.")
        value = default
    elif isinstance(raw, bool):
        raise ValueError(f"{key!r} must be an integer; got boolean {raw!r}.")
    else:
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{key!r} must be an integer; got {raw!r}.") from exc
    if min_value is not None:
        value = max(min_value, value)
    if max_value is not None:
        value = min(max_value, value)
    return value


def parse_float_arg(
    args: dict[str, Any],
    key: str,
    *,
    default: float | None = None,
) -> float:
    """Parse a float tool argument safely, rejecting booleans and bad strings."""
    raw = args.get(key)
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        if default is None:
            raise ValueError(f"{key!r} must be a number.")
        return default
    if isinstance(raw, bool):
        raise ValueError(f"{key!r} must be a number; got boolean {raw!r}.")
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key!r} must be a number; got {raw!r}.") from exc


__all__ = [
    "MCPHandler",
    "MCPToolSpec",
    "SessionState",
    "bootstrap_runtime",
    "ensure_deeptutor_importable",
    "error_payload",
    "json_dump",
    "parse_float_arg",
    "parse_int_arg",
    "parse_tool_json",
    "resolve_runtime_home",
]
