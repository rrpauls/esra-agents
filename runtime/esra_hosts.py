"""Host state paths and lifecycle event vocabulary shared by ESRA hooks."""

from __future__ import annotations

import os
from pathlib import Path

try:
    from .esra_paths import secure_dir
except ImportError:
    from esra_paths import secure_dir


# Direct data variables, optional host-home variable, default home-relative path.
HOSTS = {
    "openai": (("PLUGIN_DATA",), "CODEX_HOME", (".codex", "esra")),
    "claude": (("CLAUDE_PLUGIN_DATA",), None, (".claude", "esra")),
    "grok": (("GROK_PLUGIN_DATA",), None, (".grok", "esra")),
    "hermes": ((), "HERMES_HOME", (".hermes", "esra", "data")),
    "openclaw": ((), "OPENCLAW_STATE_DIR", (".openclaw", "esra")),
    "antigravity": ((), None, (".gemini", "antigravity", "esra")),
    "minimax": (("MINIMAX_HOOKS_DATA", "PLUGIN_DATA"), None, (".minimax", "esra")),
}

EVENTS = {
    "session_start": ("SessionStart", "on_session_start"),
    "user_prompt": ("UserPromptSubmit", "PreInvocation", "before_prompt_build"),
    "pre_tool": ("PreToolUse", "pre_tool_call", "before_tool_call"),
    "post_tool": ("PostToolUse", "PostToolUseFailure", "post_tool_call", "after_tool_call"),
    "pre_stop": ("Stop", "PreStop"),
    "session_end": ("SessionEnd", "on_session_end"),
}
EVENT_NAMES = {
    name.casefold(): event for event, names in EVENTS.items() for name in (event, *names)
}


def effective_host(host: str) -> str:
    return "grok" if host == "claude" and os.environ.get("GROK_PLUGIN_ROOT") else host


def _host_home(variable: str, default: str) -> Path:
    value = os.environ.get(variable)
    return Path(value).expanduser() if value else Path.home() / default


def resolve_data_dir(host: str, override: str | None = None) -> Path:
    variables, home_variable, default = HOSTS[host]
    raw = override or next((os.environ[key] for key in ("ESRA_DATA_DIR", *variables) if os.environ.get(key)), None)
    if raw:
        path = Path(raw).expanduser()
    elif home_variable:
        path = _host_home(home_variable, default[0]).joinpath(*default[1:])
    else:
        path = Path.home().joinpath(*default)
    if path.is_symlink():
        raise ValueError(f"refusing symlinked data directory: {path}")
    return secure_dir(path)


def resolve_controller_dir(host: str, data_dir: Path) -> Path:
    """Resolve the installed Controller location without creating it."""
    _, home_variable, default = HOSTS[host]
    root = _host_home(home_variable, default[0]) if home_variable else data_dir.parent
    return root / "esra-controller"


def normalize_hook_event(host: str, payload: dict, event_override: str | None = None) -> dict:
    """Return canonical routing and the tactical inputs allowed into memory."""
    if host not in HOSTS:
        raise ValueError("unknown hook host")
    native = event_override or payload.get("hook_event_name") or payload.get("hookEventName") or payload.get("event")
    folded = native.casefold() if isinstance(native, str) else ""
    event = EVENT_NAMES.get(folded)
    workspaces = payload.get("workspacePaths")
    workspace = payload.get("cwd") or (workspaces[0] if isinstance(workspaces, list) and workspaces else None)
    tool_id = payload.get("tool_use_id") or payload.get("toolUseId") or payload.get("toolCallId")
    return {
        "event": event,
        "native_event": native if event else None,
        "session_id": payload.get("session_id") or payload.get("sessionId") or payload.get("conversationId"),
        "root_task_id": payload.get("root_task_id") or payload.get("rootTaskId"),
        "turn_id": payload.get("turn_id") or payload.get("turnId") or payload.get("stepIdx"),
        "event_id": payload.get("event_id") or payload.get("eventId") or (
            tool_id if event in {"pre_tool", "post_tool"} else None
        ),
        "workspace": workspace,
        "correlation_id": payload.get("correlation_id") or payload.get("correlationId"),
        "esra_generated": payload.get("esra_generated") is True,
        "tool_name": payload.get("tool_name") or payload.get("toolName"),
        "tool_input": payload.get("tool_input") or payload.get("toolInput"),
        "tool_result": payload.get("tool_response", payload.get("toolResult", payload.get("tool_output"))),
        "failed": folded == "posttoolusefailure" or payload.get("failed") is True,
        "error": payload.get("error"),
        **{key: payload[key] for key in (
            "error_class", "error_digest", "scope", "changed_scopes", "edited", "ui_surface",
            "progress", "evidence_digest", "check_passed", "anomaly_signal", "excerpts",
            "stop_hook_active",
        ) if key in payload},
    }
