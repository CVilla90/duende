"""Tool registry.

Exactly six tools in Phase 1 (see ARCHITECTURE.md §4). Each tool:
- declares an OpenAI-style function schema (what the model sees),
- validates its own args and raises ToolError with a model-facing message,
- returns a string; the registry caps it (head+tail elision) before it enters
  the conversation so no single result can torch the context window.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from ..config import Config


class ToolError(Exception):
    """Model-facing tool failure: message goes back into the conversation."""


@dataclass
class ToolDef:
    name: str
    description: str
    parameters: dict[str, Any]          # JSON schema for "parameters"
    func: Callable[..., str]            # func(cfg, **args) -> str
    # Returns a human-readable action description if this call needs user
    # permission, else None. cli.py decides how to ask.
    permission: Callable[[Config, dict[str, Any]], str | None] = (
        lambda cfg, args: None
    )
    # True = func accepts a _progress(line) kwarg and streams live output
    # through it (long-running tools; the UI shows a "still working" line).
    wants_progress: bool = False

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


_REGISTRY: dict[str, ToolDef] = {}


def register(tool: ToolDef) -> None:
    _REGISTRY[tool.name] = tool


def get_tools() -> list[ToolDef]:
    return list(_REGISTRY.values())


def get_schemas() -> list[dict[str, Any]]:
    return [t.schema() for t in _REGISTRY.values()]


def validate_args(tool: ToolDef, args: dict[str, Any]) -> None:
    """Cheap structural validation: required keys + unknown keys.

    Deliberately shallow — deep validation belongs to each tool, which can
    produce a far more helpful model-facing error than a schema walker.
    """
    props = tool.parameters.get("properties", {})
    required = tool.parameters.get("required", [])
    missing = [k for k in required if k not in args]
    unknown = [k for k in args if k not in props]
    problems = []
    if missing:
        problems.append(f"missing required argument(s): {', '.join(missing)}")
    if unknown:
        problems.append(
            f"unknown argument(s): {', '.join(unknown)} "
            f"(valid: {', '.join(props)})"
        )
    if problems:
        raise ToolError(f"Invalid call to {tool.name}: " + "; ".join(problems))


def truncate(text: str, cap: int) -> str:
    if len(text) <= cap:
        return text
    head, tail = cap * 2 // 3, cap // 3
    elided = len(text) - head - tail
    return (
        text[:head]
        + f"\n... [{elided} chars elided by harness — narrow your request] ...\n"
        + text[-tail:]
    )


def execute(
    tool: ToolDef,
    cfg: Config,
    args: dict[str, Any],
    progress: Callable[[str], None] | None = None,
) -> str:
    validate_args(tool, args)
    if tool.wants_progress:
        result = tool.func(cfg, _progress=progress, **args)
    else:
        result = tool.func(cfg, **args)
    return truncate(result if result else "(no output)", cfg.tool_output_cap)


# Importing the modules registers their tools (order = order shown to model).
from . import fs, search, shell, wait, skills, vision  # noqa: E402,F401
