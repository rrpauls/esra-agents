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
    "antigravity": (("PLUGIN_DATA",), None, (".gemini", "antigravity", "esra")),
    "minimax": (("MINIMAX_HOOKS_DATA", "PLUGIN_DATA"), None, (".minimax", "esra")),
    "opencode": (("OPENCODE_PLUGIN_DATA",), "OPENCODE_CONFIG_HOME", (".config", "opencode", "esra")),
    "cline": (("CLINE_HOOKS_DATA",), "CLINE_DIR", (".cline", "esra")),
}

EVENTS = {
    "session_start": ("SessionStart", "on_session_start", "session.execution.started", "session.created", "TaskStart", "agent_start", "taskStart", "TaskResume", "agent_resume", "taskResume"),
    "user_prompt": ("UserPromptSubmit", "PreInvocation", "before_prompt_build", "pre_llm_call", "session.prompt", "prompt_submit", "userPromptSubmit"),
    "pre_tool": ("PreToolUse", "pre_tool_call", "before_tool_call", "tool.execute.before", "tool_call", "preToolUse"),
    "post_tool": ("PostToolUse", "PostToolUseFailure", "post_tool_call", "after_tool_call", "transform_tool_result", "tool.execute.after", "tool_result", "postToolUse"),
    "post_invocation": ("PostInvocation", "post_llm_call"),
    "pre_stop": ("Stop", "PreStop", "pre_verify"),
    "session_end": ("SessionEnd", "on_session_end", "session.execution.succeeded", "session.execution.failed", "session.idle", "TaskComplete", "agent_end", "taskComplete", "TaskError", "agent_error", "TaskCancel", "agent_abort", "taskCancel", "SessionShutdown", "session_shutdown"),
    "skill_lifecycle": ("on_skill_lifecycle",),
}
EVENT_NAMES = {
    name.casefold(): event for event, names in EVENTS.items() for name in (event, *names)
}


def effective_host(host: str) -> str:
    return "grok" if host == "claude" and os.environ.get("GROK_PLUGIN_ROOT") else host


def _host_home(variable: str, default: str) -> Path:
    value = os.environ.get(variable)
    return Path(value).expanduser() if value else Path.home() / default


def _opencode_root() -> Path:
    configured = os.environ.get("OPENCODE_CONFIG_HOME")
    if configured:
        return Path(configured).expanduser()
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg).expanduser() / "opencode"
    return Path.home() / ".config" / "opencode"


def _cline_root() -> Path:
    configured = os.environ.get("CLINE_DIR")
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".cline"


def resolve_data_dir(host: str, override: str | None = None) -> Path:
    variables, home_variable, default = HOSTS[host]
    raw = override or next((os.environ[key] for key in ("ESRA_DATA_DIR", *variables) if os.environ.get(key)), None)
    if raw:
        path = Path(raw).expanduser()
    elif host == "opencode":
        path = _opencode_root() / "esra"
    elif host == "cline":
        path = _cline_root() / "esra"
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
    if host == "opencode":
        return _opencode_root() / "esra-controller"
    if host == "cline":
        return _cline_root() / "esra-controller"
    root = _host_home(home_variable, default[0]) if home_variable else data_dir.parent
    return root / "esra-controller"


def normalize_hook_event(host: str, payload: dict, event_override: str | None = None) -> dict:
    """Return canonical routing and the tactical inputs allowed into memory."""
    if host not in HOSTS:
        raise ValueError("unknown hook host")
    native = (
        event_override
        or payload.get("hook_event_name")
        or payload.get("hookEventName")
        or payload.get("hookName")
        or payload.get("event")
    )
    folded = native.casefold() if isinstance(native, str) else ""
    event = EVENT_NAMES.get(folded)
    workspaces = payload.get("workspacePaths") or payload.get("workspaceRoots")
    workspace_info = payload.get("workspaceInfo") if isinstance(payload.get("workspaceInfo"), dict) else {}
    workspace = (
        payload.get("cwd")
        or (workspaces[0] if isinstance(workspaces, list) and workspaces else None)
        or workspace_info.get("rootPath")
    )
    tool_call = payload.get("toolCall") or payload.get("tool_call")
    tool_call = tool_call if isinstance(tool_call, dict) else {}
    tool_result_meta = payload.get("tool_result") if isinstance(payload.get("tool_result"), dict) else {}
    pre_tool_use = payload.get("preToolUse") if isinstance(payload.get("preToolUse"), dict) else {}
    post_tool_use = payload.get("postToolUse") if isinstance(payload.get("postToolUse"), dict) else {}
    tool_id = (
        payload.get("tool_use_id")
        or payload.get("toolUseId")
        or payload.get("toolCallId")
        or payload.get("tool_call_id")
        or payload.get("callID")
        or (payload.get("id") if event in {"pre_tool", "post_tool"} else None)
        or tool_call.get("id")
        or tool_result_meta.get("id")
    )
    tool_result = None
    for key in ("tool_response", "toolResult", "tool_result", "postToolUse", "tool_output", "result"):
        if key in payload:
            tool_result = payload[key]
            break
    turn_id = payload.get("turn_id") or payload.get("turnId")
    if turn_id is None:
        if "stepIdx" in payload:
            turn_id = payload["stepIdx"]
        elif "invocationNum" in payload:
            turn_id = payload["invocationNum"]
        elif "iteration" in payload:
            turn_id = payload["iteration"]
    passthrough = {
        key: payload[key] for key in (
            "error_class", "error_digest", "scope", "changed_scopes", "edited", "ui_surface",
            "progress", "evidence_digest", "check_passed", "anomaly_signal", "excerpts",
            "stop_hook_active",
        ) if key in payload
    }
    if "changed_scopes" not in passthrough and isinstance(payload.get("changed_paths"), list):
        passthrough["changed_scopes"] = payload["changed_paths"]
    if "stop_hook_active" not in passthrough:
        if "continuationActive" in payload:
            passthrough["stop_hook_active"] = payload["continuationActive"] is True
        elif type(payload.get("attempt")) is int:
            passthrough["stop_hook_active"] = payload["attempt"] > 0
    status = payload.get("status")
    status_failed = isinstance(status, str) and status.casefold() in {"error", "failed", "blocked"}
    raw_error = payload.get("error")
    if isinstance(raw_error, dict):
        raw_error = raw_error.get("message") or raw_error.get("name") or raw_error.get("_tag")
    return {
        "event": event,
        "native_event": native if event else None,
        "session_id": (
            payload.get("session_id")
            or payload.get("sessionId")
            or payload.get("sessionID")
            or payload.get("conversationId")
            or payload.get("taskId")
        ),
        "root_task_id": (
            payload.get("root_task_id")
            or payload.get("rootTaskId")
            or payload.get("rootConversationId")
            or (payload.get("sessionContext", {}).get("rootSessionId")
                if isinstance(payload.get("sessionContext"), dict) else None)
            or (payload.get("parent_session_id") or None)
        ),
        "turn_id": turn_id,
        "event_id": payload.get("event_id") or payload.get("eventId") or (
            tool_id if event in {"pre_tool", "post_tool"} else None
        ),
        "workspace": workspace,
        "correlation_id": payload.get("correlation_id") or payload.get("correlationId"),
        "esra_generated": payload.get("esra_generated") is True,
        "tool_name": (
            payload.get("tool_name")
            or payload.get("toolName")
            or payload.get("tool")
            or tool_call.get("name")
            or tool_result_meta.get("name")
            or pre_tool_use.get("toolName")
            or post_tool_use.get("toolName")
        ),
        "tool_input": (
            payload.get("tool_input")
            or payload.get("toolInput")
            or payload.get("args")
            or (payload.get("input") if isinstance(payload.get("input"), dict) else None)
            or tool_call.get("args")
            or (tool_call.get("input") if isinstance(tool_call.get("input"), dict) else None)
            or (tool_result_meta.get("input") if isinstance(tool_result_meta.get("input"), dict) else None)
            or (pre_tool_use.get("parameters") if isinstance(pre_tool_use.get("parameters"), dict) else None)
            or (post_tool_use.get("parameters") if isinstance(post_tool_use.get("parameters"), dict) else None)
        ),
        "tool_result": tool_result,
        "failed": (
            folded in {"posttoolusefailure", "session.execution.failed", "taskerror", "agent_error"}
            or payload.get("failed") is True
            or status_failed
            or post_tool_use.get("success") is False
        ),
        "error": raw_error or payload.get("error_message"),
        **passthrough,
    }
