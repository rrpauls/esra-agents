#!/usr/bin/env python3
"""Opt-in tactical challenges driven by bounded, privacy-safe observations."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from pathlib import Path, PurePosixPath

try:
    from .esra_controller import Controller, HASH64, digest, safe_relative
    from .esra_hosts import HOSTS, effective_host, normalize_hook_event, resolve_controller_dir, resolve_data_dir
    from .esra_joker_sidecar import request_verdict
    from .esra_joker_state import JokerState, locked, read_private_json
    from .esra_paths import refuse_symlink
except ImportError:
    from esra_controller import Controller, HASH64, digest, safe_relative
    from esra_hosts import HOSTS, effective_host, normalize_hook_event, resolve_controller_dir, resolve_data_dir
    from esra_joker_sidecar import request_verdict
    from esra_joker_state import JokerState, locked, read_private_json
    from esra_paths import refuse_symlink

MAX_JOKER_CALLS = 2
MAX_SCOPES = 128
DEFAULT_SCOPE_THRESHOLD = 4
UI_SUFFIXES = {".css", ".scss", ".sass", ".html", ".jsx", ".tsx", ".svelte", ".vue", ".swift", ".xaml"}
EDIT_TOOLS = {
    "edit", "edit_file", "write", "write_file", "multiedit", "apply_patch", "patch",
    "replace", "writefile", "replace_file_content", "editor", "write_to_file",
    "replace_in_file", "apply_diff",
}
READ_TOOLS = {
    "read", "grep", "glob", "search", "search_files", "read_file", "read_terminal",
    "skill_view", "skills_list", "view_file", "grep_search", "web_search", "web_extract",
    "websearch", "webfetch", "read_files", "search_codebase", "fetch_web_content",
    "list_files", "list_code_definition_names", "web_fetch", "skills", "use_skill",
}
EXPLORE_TOOLS = READ_TOOLS | {
    "ls", "find", "find_by_name", "list_dir", "bash", "run_code", "run_command",
    "terminal", "shell", "execute", "run_commands", "execute_command",
}
VOLATILE_RESULT_KEYS = frozenset({
    "timing", "task_id", "child_tool_call_id", "parent_tool_call_id",
    "rawOutputPath", "fullOutputPath", "commandTimerStartedAt", "commandDeadlineAt",
})
CLINE_VOLATILE_KEYS = frozenset({
    "id", "durationMs", "executionTimeMs", "startedAt", "endedAt",
    "timestamp", "tool_call_id", "call_id", "toolCallId",
})
ERROR_CLASSES = {"assertion", "build", "check", "compile", "io", "lint", "runtime", "test", "timeout", "type", "validation"}
ANOMALIES = {"artifact-mismatch", "environment-mismatch", "geometry-mismatch", "state-mismatch", "unexpected-output"}
FRAMES = {
    1: "R1 Local. Which component behavior could explain the observation?",
    2: "R2 Structural. Which module seam, state flow, or interaction contract could explain it?",
    3: "R3 Meta. Which premise, environment, artifact, or test could invalidate the current approach?",
}


def _hash(value: object) -> str | None:
    return value if isinstance(value, str) and HASH64.fullmatch(value) else None


def _identity(event: dict) -> str | None:
    for key in ("root_task_id", "session_id"):
        value = event.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def _recursive(event: dict) -> bool:
    correlation = event.get("correlation_id")
    return (event.get("esra_generated") is True or os.environ.get("ESRA_ORIGIN") == "esra"
            or isinstance(correlation, str) and correlation.startswith("esra:"))


def _new_state(host: str, key: str) -> dict:
    return {
        "schema_version": 1, "session_hash": key, "host": host, "mode": "tactical", "updated_at": "",
        "round": 0, "exclusion_register": [], "anomaly_signals": [], "recent_error_digests": [],
        "recent_edit_digests": [], "steps_without_delta": 0, "joker_calls_used": 0, "ui_touched": False,
        "exclusion_basis": {}, "event_digests": [], "investigation_digests": [], "changed_scope_digests": [],
        "consecutive_failures": 0, "last_failure": None, "failed_check": None,
        "edits_during_failure": 0, "challenged_rounds": [],
        "primed": False, "audit_used": False, "terminal": False, "last_verdict": None,
        "pending_injections": [],
    }


def _ring(items: list, item: object, size: int) -> None:
    items.append(item)
    del items[:-size]


def _scope(value: object, workspace: object) -> tuple[str, bool] | None:
    if not isinstance(value, str) or not value:
        return None
    # Paths identify scopes only. Joker never opens a touched file.
    if value.startswith("/") and isinstance(workspace, str):
        prefix = workspace.rstrip("/") + "/"
        if value.startswith(prefix):
            value = value[len(prefix):]
    if value.startswith("/"):
        value = "/" + safe_relative(value[1:])
    else:
        value = safe_relative(value.removeprefix("./"))
    return digest(value), PurePosixPath(value).suffix.lower() in UI_SUFFIXES


def _error_class(value: object) -> str:
    return value if isinstance(value, str) and value in ERROR_CLASSES else "other"


def _int_value(value: object) -> int | None:
    return value if type(value) is int else None


def _parse_json_dict(raw: object) -> dict:
    if not isinstance(raw, str):
        return {}
    stripped = raw.strip()
    if not stripped:
        return {}
    candidates = [stripped]
    first_newline = stripped.find("\n")
    if first_newline != -1:
        candidates.append(stripped[:first_newline].strip())
    last_newline = stripped.rfind("\n{")
    if last_newline != -1:
        candidates.append(stripped[last_newline + 1:])
    for candidate in candidates:
        if candidate.startswith("{") and candidate.endswith("}"):
            try:
                parsed = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                return parsed
    return {}


def _content_text(result_fields: dict) -> str:
    content = result_fields.get("content")
    if not isinstance(content, list):
        return ""
    parts = [item["text"] for item in content
             if isinstance(item, dict) and item.get("type") == "text" and isinstance(item.get("text"), str)]
    return "\n".join(parts)


def _strip_volatile(value: object, extra_keys: frozenset[str] = frozenset()) -> object:
    skip = VOLATILE_RESULT_KEYS | extra_keys if extra_keys else VOLATILE_RESULT_KEYS
    if isinstance(value, dict):
        return {k: _strip_volatile(v, extra_keys) for k, v in value.items() if k not in skip}
    if isinstance(value, list):
        return [_strip_volatile(item, extra_keys) for item in value]
    return value


def _cline_explore_payload(result_fields: dict, raw_result: object, inputs: dict) -> object | None:
    scope_meta = {
        key: inputs[key]
        for key in ("paths", "path", "file_path", "filePath", "query", "command", "url")
        if key in inputs and inputs[key] not in (None, "", [])
    }
    if result_fields:
        content = result_fields.get("output") if "output" in result_fields else result_fields.get("result")
        stripped = _strip_volatile(content, CLINE_VOLATILE_KEYS)
    elif isinstance(raw_result, str):
        stripped = raw_result.strip()
    else:
        return None
    if stripped in (None, "", [], {}):
        return None
    return {"content": stripped, **({"input": scope_meta} if scope_meta else {})}


AGY_CMD_EXIT_RE = re.compile(r"^Command exited with code (\d+)\.")
CLINE_CMD_EXIT_RE = re.compile(r"^\[Command exited with code (-?\d+)\]$", re.M)
CODEX_READ_COMMANDS = frozenset({"cat", "head", "tail", "ls", "find", "rg", "grep", "pwd", "wc", "which"})
CODEX_PATCH_PATH_RE = re.compile(r"^\*\*\*\s+(?:Add File|Update File|Delete File|Move to):\s+(.+?)\s*$", re.M)
CODEX_EXIT_RE = re.compile(r"(?m)^Exit code:\s*(\d+)\b")
CODEX_BASH_FAIL_RE = re.compile(
    r"(?:^Exit code:\s*[1-9]\d*\b|Command exited with code [1-9]\d*\b|"
    r"Traceback \(most recent call last\):|\nFAILED \(|\nFAIL:\s|"
    r"^(?:FAIL:\s|AssertionError:|SyntaxError:|ImportError:|ModuleNotFoundError:|"
    r"npm ERR!|error\[E\d+\]:|--- FAIL:\s))",
    re.M,
)


def _is_read_only_shell(command: object) -> bool:
    if not isinstance(command, str) or not command.strip():
        return False
    segments = re.split(r"\s*(?:&&|\|\||;|\|)\s*", command.strip())
    saw_segment = False
    for segment in segments:
        if not segment:
            continue
        saw_segment = True
        try:
            tokens = shlex.split(segment)
        except ValueError:
            tokens = segment.split()
        if not tokens:
            continue
        cmd = Path(tokens[0]).name
        if cmd in CODEX_READ_COMMANDS:
            continue
        if cmd == "git" and len(tokens) > 1 and tokens[1] in {"status", "diff", "log", "show"}:
            continue
        if cmd == "sed" and "-n" in tokens[1:]:
            continue
        return False
    return saw_segment


def _apply_patch_scopes(inputs: dict, workspace: object) -> list[tuple[str, bool]]:
    command = inputs.get("command") or inputs.get("patch")
    if not isinstance(command, str) or ("*** Begin Patch" not in command and not CODEX_PATCH_PATH_RE.search(command)):
        return []
    scopes: list[tuple[str, bool]] = []
    for raw_path in CODEX_PATCH_PATH_RE.findall(command)[:MAX_SCOPES]:
        parsed = _scope(raw_path.strip(), workspace)
        if parsed and parsed not in scopes:
            scopes.append(parsed)
    return scopes


def _extract_result_signals(tool: str, result: object, event: dict, state: dict) -> dict:
    """Extract failure, error digest input, PTC wrapper state, and exploration output."""
    host = state.get("host")
    is_mcode_exec = host == "minimax" and tool in {"bash", "run_code"}
    is_run_code = host == "minimax" and tool == "run_code"
    is_codex_bash = host == "openai" and tool == "bash"
    is_codex_patch = host == "openai" and tool == "apply_patch"
    is_agy_cmd = host == "antigravity" and tool == "run_command"
    is_hermes_exec = host == "hermes" and tool == "terminal"
    is_hermes_edit = host == "hermes" and tool in {"write_file", "patch"}
    is_opencode_exec = host == "opencode" and tool in {"shell", "execute"}
    is_cline_exec = host == "cline" and tool in {"run_commands", "execute_command"}
    tool_inputs = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
    is_cline_view = host == "cline" and tool == "editor" and tool_inputs.get("command") == "view"
    raw_text = result if ((is_mcode_exec or is_codex_bash or is_codex_patch or is_agy_cmd or is_hermes_exec or is_hermes_edit) and isinstance(result, str)) else ""
    result_fields = result if isinstance(result, dict) else (_parse_json_dict(raw_text) if (is_run_code or is_hermes_exec or is_hermes_edit) else {})
    content_text = _content_text(result_fields) if (is_mcode_exec or is_opencode_exec) else ""
    oc_out_dict = result_fields.get("output") if (is_opencode_exec and isinstance(result_fields.get("output"), dict)) else {}
    oc_meta_dict = result_fields.get("metadata") if (is_opencode_exec and isinstance(result_fields.get("metadata"), dict)) else {}
    cline_output = result_fields.get("output") if host == "cline" else None
    cline_list_failed = False
    cline_list_errors: list[str] = []
    cline_list_texts: list[str] = []
    cline_cmd_code: int | None = None
    if host == "cline" and isinstance(cline_output, list):
        for item in cline_output:
            if not isinstance(item, dict):
                continue
            item_err = item.get("error")
            item_res = item.get("result")
            if isinstance(item_res, str) and item_res.strip():
                cline_list_texts.append(item_res.strip())
            if item.get("success") is False or (isinstance(item_err, str) and item_err.strip()):
                cline_list_failed = True
                err_piece = item_err if (isinstance(item_err, str) and item_err.strip()) else item_res
                if isinstance(err_piece, str) and err_piece.strip():
                    cline_list_errors.append(err_piece.strip())
                if is_cline_exec and cline_cmd_code is None:
                    if isinstance(item_err, str) and (m := re.search(r"Command exited with code (-?\d+)", item_err)):
                        cline_cmd_code = int(m.group(1))
                    elif isinstance(item_res, str) and (m := CLINE_CMD_EXIT_RE.search(item_res)):
                        cline_cmd_code = int(m.group(1))
    cline_list_error_text = "\n".join(cline_list_errors) if cline_list_errors else None
    cline_list_text = "\n".join(cline_list_texts)
    cline_dict_error = (
        cline_output.get("error")
        if (host == "cline" and isinstance(cline_output, dict) and isinstance(cline_output.get("error"), str)
            and cline_output.get("error", "").strip())
        else None
    )
    if is_cline_exec and cline_cmd_code is None:
        legacy_res = result_fields.get("result") if isinstance(result_fields.get("result"), str) else (cline_output if isinstance(cline_output, str) else "")
        if legacy_res and (m := CLINE_CMD_EXIT_RE.search(legacy_res)):
            cline_cmd_code = int(m.group(1))
    # Only run_code wraps a JSON {out, code} return envelope; bash stdout is arbitrary command output.
    embedded = _parse_json_dict(content_text) if is_run_code else {}
    details = result_fields.get("details") if (is_mcode_exec and isinstance(result_fields.get("details"), dict)) else {}
    execution = details.get("execution") if isinstance(details.get("execution"), dict) else {}
    proc_out = details.get("processOutput") if isinstance(details.get("processOutput"), dict) else {}
    ptc = details.get("ptc") if (is_run_code and isinstance(details.get("ptc"), dict)) else {}
    retained_facts = ptc.get("retained_facts") if isinstance(ptc.get("retained_facts"), list) else []

    child_calls = ptc.get("child_calls") if isinstance(ptc.get("child_calls"), list) else []
    child_ids = [item.get("child_tool_call_id") for item in child_calls
                 if isinstance(item, dict) and isinstance(item.get("child_tool_call_id"), str)]
    observed_children = {
        cid for cid in child_ids if digest(("post_tool", cid)) in state["event_digests"]
    }
    all_children_observed = bool(child_ids) and len(observed_children) == len(child_ids)

    observed_child_fail_codes: set[int] = set()
    unobserved_child_fail_codes: list[int] = []
    for fact in retained_facts:
        if isinstance(fact, dict) and fact.get("kind") == "bash_exit":
            fact_code = _int_value(fact.get("exit_code"))
            if fact_code is not None and fact_code != 0:
                cid = fact.get("child_tool_call_id")
                if isinstance(cid, str) and cid in observed_children:
                    observed_child_fail_codes.add(fact_code)
                else:
                    unobserved_child_fail_codes.append(fact_code)

    codex_patch_code: int | None = None
    if is_codex_patch and raw_text:
        if m := CODEX_EXIT_RE.search(raw_text):
            codex_patch_code = int(m.group(1))

    agy_cmd_code: int | None = None
    if is_agy_cmd and raw_text:
        if m := AGY_CMD_EXIT_RE.match(raw_text):
            agy_cmd_code = int(m.group(1))

    codex_bash_failed = False
    if is_codex_bash and raw_text:
        inputs = event.get("tool_input") if isinstance(event.get("tool_input"), dict) else {}
        if not _is_read_only_shell(inputs.get("command")) and CODEX_BASH_FAIL_RE.search(raw_text):
            codex_bash_failed = True

    if is_run_code:
        outer_code_candidates = (
            _int_value(result_fields.get("exit_code")),
            _int_value(result_fields.get("exitCode")),
            _int_value(result_fields.get("code")),
            _int_value(embedded.get("code")),
            _int_value(embedded.get("exit_code")),
            _int_value(embedded.get("exitCode")),
            _int_value(execution.get("exitCode")),
            _int_value(execution.get("exit_code")),
            _int_value(proc_out.get("exitCode")),
            _int_value(proc_out.get("exit_code")),
        )
    elif is_mcode_exec:
        outer_code_candidates = (
            _int_value(result_fields.get("exit_code")),
            _int_value(result_fields.get("exitCode")),
            _int_value(execution.get("exitCode")),
            _int_value(execution.get("exit_code")),
            _int_value(proc_out.get("exitCode")),
            _int_value(proc_out.get("exit_code")),
        )
    elif is_opencode_exec:
        outer_code_candidates = (
            _int_value(oc_out_dict.get("exitCode")),
            _int_value(oc_out_dict.get("exit_code")),
            _int_value(oc_meta_dict.get("exit")),
            _int_value(oc_meta_dict.get("exitCode")),
            _int_value(result_fields.get("exit_code")),
        )
    elif is_cline_exec:
        outer_code_candidates = (_int_value(result_fields.get("exit_code")), cline_cmd_code)
    else:
        outer_code_candidates = (_int_value(result_fields.get("exit_code")), codex_patch_code, agy_cmd_code)
    outer_exit_code = next((code for code in outer_code_candidates if code is not None), None)
    if unobserved_child_fail_codes and (outer_exit_code is None or outer_exit_code == 0):
        exit_code: int | None = unobserved_child_fail_codes[0]
    elif outer_exit_code is not None:
        exit_code = outer_exit_code
    elif observed_child_fail_codes:
        exit_code = next(iter(observed_child_fail_codes))
    else:
        exit_code = None

    error_hash = _hash(event.get("error_digest"))
    check = event.get("check_passed")
    raw_field_error = result_fields.get("error")
    if host == "cline" and raw_field_error == "[object Object]":
        raw_field_error = None
    explicit_error = (
        event.get("error")
        or cline_list_error_text
        or cline_dict_error
        or raw_field_error
        or (embedded.get("error") if is_run_code else None)
    )
    error_text = next(
        (text for text in (
            event.get("error"),
            cline_list_error_text,
            cline_dict_error,
            raw_field_error,
            embedded.get("error") if is_run_code else None,
            result_fields.get("stderr") if is_mcode_exec else None,
            proc_out.get("stderr") if is_mcode_exec else None,
            result_fields.get("out") if is_run_code else None,
            embedded.get("out") if is_run_code else None,
            execution.get("message") if is_mcode_exec else None,
        ) if isinstance(text, str) and text.strip()),
        None,
    )
    failed = bool(
        event.get("failed")
        or explicit_error
        or error_hash is not None
        or check is False
        or result_fields.get("is_error") is True
        or result_fields.get("isError") is True
        or (is_mcode_exec and (details.get("is_error") is True or details.get("isError") is True
                               or execution.get("status") == "failed" or details.get("status") == "failed"))
        or result_fields.get("success") is False
        or cline_list_failed
        or codex_bash_failed
        or (exit_code is not None and exit_code != 0)
    )
    if failed and not error_text:
        if is_mcode_exec:
            fallback_text = proc_out.get("stdout") or content_text or raw_text
            if isinstance(fallback_text, str) and fallback_text.strip():
                error_text = fallback_text
        elif is_hermes_exec:
            fallback_text = result_fields.get("output") or raw_text
            if isinstance(fallback_text, str) and fallback_text.strip():
                error_text = fallback_text
        elif is_opencode_exec:
            fallback_text = oc_out_dict.get("output") or result_fields.get("output") or content_text
            if isinstance(fallback_text, str) and fallback_text.strip():
                error_text = fallback_text
        elif is_cline_exec:
            fallback_text = cline_list_text or (cline_output if isinstance(cline_output, str) else None) or result_fields.get("result")
            if isinstance(fallback_text, str) and fallback_text.strip():
                error_text = fallback_text
        elif (is_codex_bash or is_codex_patch or is_agy_cmd) and raw_text.strip():
            error_text = re.sub(r"\bin \d+(?:\.\d+)?m?s\b", "in <time>", raw_text)

    # Only suppress a run_code wrapper when every child call was already observed
    # and the wrapper introduces no independent failure or unobserved child exit.
    independent_wrapper_failure = bool(
        event.get("failed")
        or explicit_error
        or error_hash is not None
        or check is False
        or result_fields.get("is_error") is True
        or result_fields.get("isError") is True
        or details.get("is_error") is True
        or details.get("isError") is True
        or execution.get("status") == "failed"
        or details.get("status") == "failed"
        or result_fields.get("success") is False
        or bool(unobserved_child_fail_codes)
        or (outer_exit_code is not None and outer_exit_code != 0 and outer_exit_code not in observed_child_fail_codes)
    )
    ptc_echo_only = (
        event["event"] == "post_tool"
        and is_run_code
        and all_children_observed
        and not unobserved_child_fail_codes
        and not independent_wrapper_failure
    )

    explore_payload: object = None
    if host == "cline" and (tool in READ_TOOLS or is_cline_view) and not failed and result:
        explore_payload = _cline_explore_payload(result_fields, result, tool_inputs)
    elif tool in READ_TOOLS and not failed and result:
        explore_payload = result
    elif tool in {"ls", "find", "find_by_name", "list_dir"} and not failed and result:
        explore_payload = result
    elif is_agy_cmd and not failed and isinstance(result, str):
        stripped = result.strip()
        if stripped and stripped != "Command exited with code 0.\n\nNo output from the command.":
            explore_payload = result
    elif is_codex_bash and not failed and isinstance(result, (str, dict)):
        if isinstance(result, str):
            if result.strip():
                explore_payload = result
        elif result:
            explore_payload = result
    elif is_hermes_exec and not failed and result:
        candidate = result_fields.get("output") if isinstance(result_fields, dict) and "output" in result_fields else raw_text
        if isinstance(candidate, str) and candidate.strip():
            explore_payload = candidate
    elif is_opencode_exec and not failed and result:
        candidate = oc_out_dict.get("output") if oc_out_dict else (
            result_fields.get("output") if isinstance(result_fields.get("output"), str) else content_text
        )
        if isinstance(candidate, str) and candidate.strip():
            explore_payload = candidate
    elif is_cline_exec and not failed and result:
        candidate = cline_list_text or (cline_output if isinstance(cline_output, str) else None) or result_fields.get("result")
        if isinstance(candidate, str) and candidate.strip():
            explore_payload = candidate
    elif is_mcode_exec and not failed and result and not all_children_observed:
        # Hash deterministic output only so timestamps/task IDs do not mask no-delta loops.
        candidate = (embedded or (result_fields.get("out") if is_run_code else None)
                     or proc_out.get("stdout") or content_text or _strip_volatile(result))
        if isinstance(candidate, dict):
            text_val = candidate.get("out") if set(candidate) <= {"out", "code"} else None
            if isinstance(text_val, str) and not text_val.strip():
                candidate = None
        elif isinstance(candidate, str) and (not candidate.strip() or candidate.strip() == "(no output)"):
            candidate = None
        if candidate:
            explore_payload = candidate

    return {
        "result_fields": result_fields,
        "failed": failed,
        "exit_code": exit_code,
        "error_text": error_text,
        "error_hash": error_hash,
        "ptc_echo_only": ptc_echo_only,
        "explore_payload": explore_payload,
    }


def _observe(state: dict, event: dict) -> dict:
    """Consume one tool or audit observation and return its applicable evidence."""
    tool = event.get("tool_name")
    tool = tool.lower() if isinstance(tool, str) else ""
    inputs = event.get("tool_input")
    inputs = inputs if isinstance(inputs, dict) else {}
    target = (
        event.get("scope")
        or inputs.get("file_path")
        or inputs.get("path")
        or inputs.get("filePath")
        or inputs.get("Path")
    )
    patch_scopes = _apply_patch_scopes(inputs, event.get("workspace")) if tool in {"apply_patch", "patch"} else []
    scope = _scope(target, event.get("workspace")) or (patch_scopes[0] if patch_scopes else None)
    scope_hash = scope[0] if scope else None
    edit = event.get("edited") is True or (
        tool in EDIT_TOOLS
        and not (state.get("host") == "cline" and tool == "editor" and inputs.get("command") == "view")
    )
    result = event.get("tool_result")
    check = event.get("check_passed")
    error_class = _error_class(event.get("error_class"))
    signals = _extract_result_signals(tool, result, event, state)
    if signals["ptc_echo_only"]:
        return {"scope_hash": scope_hash, "edit": edit, "error_class": error_class, "eligible": {}, "progress": False}

    result_fields = signals["result_fields"]
    failed = signals["failed"]
    exit_code = signals["exit_code"]
    error = signals["error_text"]
    error_hash = signals["error_hash"]
    if failed and not error_hash:
        normalized = " ".join(error[:2048].casefold().split()) if isinstance(error, str) else ""
        error_hash = digest((error_class, tool, normalized or exit_code))
    previous_error = state["last_failure"]

    evidence = _hash(event.get("evidence_digest"))
    signal = event.get("anomaly_signal")
    if isinstance(signal, dict):
        evidence = _hash(signal.get("evidence_digest")) or evidence
        signal = signal.get("signal_code")
    fresh_anomaly = False
    if isinstance(signal, str) and signal in ANOMALIES and (anomaly_evidence := evidence or error_hash):
        record = {"signal_code": signal, "scope_hash": scope_hash, "round": state["round"],
                  "evidence_digest": anomaly_evidence}
        if not any(all(row[key] == record[key] for key in ("signal_code", "scope_hash", "evidence_digest"))
                   for row in state["anomaly_signals"]):
            fresh_anomaly = True
            _ring(state["anomaly_signals"], record, 8)

    if error_hash or fresh_anomaly or check is True:
        for zone in state["exclusion_register"]:
            if scope_hash and zone["scope_hash"] != scope_hash:
                continue
            basis = state["exclusion_basis"][zone["zone_id"]]
            if fresh_anomaly or check is True or error_hash != basis:
                zone["active"] = False

    post_tool = event["event"] == "post_tool"
    if post_tool or error_hash:
        state["consecutive_failures"] = (
            min(5, state["consecutive_failures"] + 1) if error_hash == previous_error else 1
        ) if error_hash else 0
    if error_hash:
        state["last_failure"] = error_hash
        _ring(state["recent_error_digests"], error_hash, 5)
        if error_hash != previous_error:
            state["edits_during_failure"] = 0
    if check is False:
        state["failed_check"] = error_hash
    if check is True:
        state["failed_check"] = state["last_failure"] = None
        state["consecutive_failures"] = 0
        state["edits_during_failure"] = 0

    changed = event.get("changed_scopes")
    changed = [_scope(item, event.get("workspace")) for item in changed[:MAX_SCOPES]] if isinstance(changed, list) else []
    if post_tool and edit and scope:
        _ring(state["recent_edit_digests"], scope_hash, 6)
        if state["last_failure"]:
            state["edits_during_failure"] = min(3, state["edits_during_failure"] + 1)
        if not failed and result_fields.get("changed") is not False and event.get("progress") is not False:
            changed.append(scope)
            for extra in patch_scopes[1:]:
                if extra not in changed:
                    changed.append(extra)
    for hashed, is_ui in filter(None, changed):
        if hashed not in state["changed_scope_digests"]:
            _ring(state["changed_scope_digests"], hashed, MAX_SCOPES)
        state["ui_touched"] |= is_ui
    state["ui_touched"] |= event.get("ui_surface") is True

    explore_payload = signals["explore_payload"]
    if explore_payload is not None and not evidence:
        bounded = json.dumps(explore_payload, sort_keys=True, ensure_ascii=True)[:8192]
        evidence = digest((tool, scope_hash, bounded))
    new_investigation = evidence and evidence not in state["investigation_digests"]
    if new_investigation:
        _ring(state["investigation_digests"], evidence, 32)
    progress = (check is True or event.get("progress") is True or fresh_anomaly
                or new_investigation or any(changed) or bool(error_hash and error_hash != previous_error))
    if progress:
        state["steps_without_delta"] = 0
    elif post_tool:
        state["steps_without_delta"] = min(3, state["steps_without_delta"] + 1)

    edits = state["recent_edit_digests"]
    # Returning after a scope switch (A-B-A) is a signal. A-A-A can be
    # incremental work; actual failures and no-delta have separate triggers.
    oscillating = (
        post_tool and edit and scope_hash and state["edits_during_failure"] >= 3
        and len(edits) >= 3 and edits[-1] == edits[-3] != edits[-2]
    )
    eligible = {}
    if state["consecutive_failures"] >= 2 and error_hash:
        eligible[error_hash] = "repeat-failure"
    if oscillating:
        eligible[digest(("oscillating-edit", edits[-3:], state["last_failure"]))] = "oscillating-edit"
    if state["steps_without_delta"] >= 3 and post_tool:
        eligible[digest(("no-delta", state["last_failure"], edits[-3:]))] = "no-delta"
    return {"scope_hash": scope_hash, "edit": edit, "error_class": error_class, "eligible": eligible,
            "progress": bool(progress)}


def _decision(kind: str, level: int, verdict: str, evidence: str | None = None) -> dict:
    return {
        "kind": kind, "verdict": verdict, "round": level, "evidence_ref": evidence,
        "blind_spot_question": (
            f"Inhale + Capture by pausing edits and ranking up to three hypotheses. {FRAMES[level]} "
            "Exhale with one cheap falsifiable check."
        ),
        "new_exclusion_zone": None,
    }


def _challenge(state: dict, kind: str, eligible: dict, observation: dict, event: dict, config: dict) -> dict:
    # Depth is determined by the live exclusions and prior level, independently
    # of whether the other budget slot was a neutral audit.
    active = [zone for zone in state["exclusion_register"] if zone["active"]]
    if kind == "stall_breaker":
        level = 2 if active or (state["round"] == 1 and not state["exclusion_register"]) else 1
    else:
        level = max(1, state["round"])
    evidence = next(iter(eligible), None)
    decision = _decision(kind, level, "MISS" if evidence else "PASS", evidence)
    response = request_verdict(config, decision, eligible, event)
    if response:
        verdict, reference = response.get("verdict"), _hash(response.get("evidence_ref"))
        if verdict == "MISS":
            if reference in eligible:
                decision.update(verdict="MISS", evidence_ref=reference)
            else:
                decision.update(verdict="INCONCLUSIVE", evidence_ref=None)
        elif verdict == "INCONCLUSIVE" or (verdict == "PASS" and not eligible):
            decision.update(verdict=verdict, evidence_ref=None)

    state["round"] = level
    scope_hash = observation["scope_hash"]
    if kind == "stall_breaker" and decision["verdict"] == "MISS" and level not in state["challenged_rounds"]:
        state["challenged_rounds"].append(level)
    if kind == "stall_breaker" and decision["verdict"] == "MISS" and scope_hash:
        basis = state["last_failure"] or decision["evidence_ref"]
        zone_id = f"r{level}-{digest((scope_hash, basis))}"
        if zone_id not in state["exclusion_basis"]:
            zone = {"zone_id": zone_id, "scope_hash": scope_hash, "round": level,
                    "reason_code": eligible[decision["evidence_ref"]], "active": True}
            state["exclusion_register"].append(zone)
            state["exclusion_basis"][zone_id] = basis
            decision["new_exclusion_zone"] = zone
    if state["joker_calls_used"] == MAX_JOKER_CALLS and decision["verdict"] == "MISS":
        decision = _escalate(state, decision)
    if kind == "stall_breaker" and decision["verdict"] in {"MISS", "ESCALATE"}:
        state["steps_without_delta"] = 0
    state["last_verdict"] = decision["verdict"]
    return decision


def _escalate(state: dict, decision: dict) -> dict:
    state["terminal"] = True
    state["round"] = 3
    return {
        **_decision(decision["kind"], 3, "ESCALATE", decision["evidence_ref"]),
        "new_exclusion_zone": decision["new_exclusion_zone"],
        "exclusion_packet": {
            "closed_zones": state["exclusion_register"], "anomaly_signals": state["anomaly_signals"],
            "error_digests": state["recent_error_digests"],
            "rounds_exhausted": sorted(state["challenged_rounds"]),
        },
    }


def _lock_nudge(state: dict, observation: dict) -> dict:
    zone = next((row for row in reversed(state["exclusion_register"])
                 if row["active"] and row["scope_hash"] == observation["scope_hash"]), None)
    if not zone or not observation["edit"]:
        return {}
    decision = _decision("lock_nudge", min(3, zone["round"] + 1), "MISS", state["exclusion_basis"][zone["zone_id"]])
    return {**decision, "locked_zone": zone["zone_id"]}


def _minimax_fallback_config(base: Path) -> Path | None:
    hooks_dir = os.environ.get("MINIMAX_HOOKS_DIR")
    if hooks_dir:
        candidate = Path(hooks_dir).expanduser() / "esra" / "joker-config.json"
        return candidate if candidate.parent != base else None
    default_root = Path.home() / ".minimax"
    try:
        resolved_base = Path(os.path.abspath(base))
        resolved_root = Path(os.path.abspath(default_root))
        if resolved_base.is_relative_to(resolved_root) and resolved_base != resolved_root / "esra":
            return default_root / "esra" / "joker-config.json"
    except (OSError, ValueError):
        return None
    return None


def _config(base: Path, override: Path | None, host: str = "") -> dict:
    primary = override or base / "joker-config.json"
    try:
        value = read_private_json(primary, None)
        if value is None and override is None and host == "minimax":
            fallback = _minimax_fallback_config(base)
            if fallback is not None:
                value = read_private_json(fallback, None)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _bridge(base: Path, override: Path | None, host: str, state: dict, decision: dict, observation: dict) -> None:
    if decision["kind"] != "stall_breaker" and decision["verdict"] != "ESCALATE":
        return
    directory = (override or resolve_controller_dir(host, base)).expanduser()
    try:
        refuse_symlink(directory)
        if override is None and not directory.is_dir():
            return
        with locked(directory / ".joker-ingest.lock"):
            controller = Controller(directory)
            controller.ingest({
                "agent_id": f"{host}-joker", "host": host,
                "event_type": "tactical_escalate" if decision["verdict"] == "ESCALATE" else "tactical_stall",
                "outcome": "failure", "error_class": observation["error_class"],
                "failure_fingerprint": state["last_failure"] or next(iter(observation["eligible"]), None),
                "evidence_digest": decision["evidence_ref"] or next(iter(observation["eligible"]), None),
            })
    except (OSError, ValueError, KeyError, TypeError):
        # The durable tactical transition survives an unavailable Controller.
        pass


def process_hook(host: str, payload: dict, base: Path, *, mode: str = "observational",
                 event_override: str | None = None, config_path: Path | None = None,
                 controller_state_dir: Path | None = None, manual: bool = False) -> dict:
    event = normalize_hook_event(host, payload, event_override)
    if _recursive(event):
        return {"ignored": True, "reason": "recursion-suppressed"}
    if mode == "observational":
        try:
            from .esra_runtime import record_lifecycle
        except ImportError:
            from esra_runtime import record_lifecycle
        record_lifecycle(payload, host, base, event_override)
        return {}
    if mode != "tactical":
        raise ValueError("unknown Joker lifecycle profile")
    identity = _identity(event)
    name = event["event"]
    allowed_events = {"session_start", "pre_tool", "post_tool", "pre_stop"}
    if host in {"antigravity", "hermes", "opencode"}:
        allowed_events.add("user_prompt")
    if not identity or name not in allowed_events:
        return {}
    key = digest((host, identity))
    store = JokerState(base, host)
    if name == "session_start":
        store.prune()
    with store.lock(key):
        state = store.read(key) or _new_state(host, key)
        state.setdefault("pending_injections", [])
        if type(state["joker_calls_used"]) is not int or not 0 <= state["joker_calls_used"] <= MAX_JOKER_CALLS:
            raise ValueError("invalid Joker budget")
        supplied = event["event_id"]
        if isinstance(supplied, str) and supplied:
            delivery = digest((name, supplied))
            if delivery in state["event_digests"]:
                return {}
            _ring(state["event_digests"], delivery, 128)
        if name == "session_start":
            if state["primed"]:
                return {}
            state["primed"] = True
            store.save(key, state)
            return {"kind": "prime"}
        if host in {"antigravity", "hermes", "opencode"} and name == "user_prompt":
            pending = [msg for msg in state["pending_injections"] if isinstance(msg, str) and msg.strip()]
            if not pending:
                return {}
            state["pending_injections"] = []
            store.save(key, state)
            return {"kind": "deliver_notices", "messages": pending}

        observation = _observe(state, event)
        eligible = observation["eligible"]
        decision: dict = {}
        if not state["terminal"]:
            config = _config(base, config_path, host) if name == "pre_stop" or eligible or manual else {}
            threshold = config.get("changed_scope_threshold", DEFAULT_SCOPE_THRESHOLD)
            if type(threshold) is not int or not 1 <= threshold <= MAX_SCOPES:
                threshold = DEFAULT_SCOPE_THRESHOLD
            audit = name == "pre_stop" and not state["audit_used"] and (
                manual or state["ui_touched"] or len(state["changed_scope_digests"]) >= threshold
            )
            if audit and state["failed_check"]:
                eligible = {state["failed_check"]: "failed-verification"}
            forced_stall = manual and name == "post_tool" and state["last_failure"]
            if forced_stall:
                eligible = {state["last_failure"]: "reported-failure"}
            reactive = name in {"post_tool", "pre_tool"} and bool(eligible)
            if name == "pre_tool" and state["joker_calls_used"] < MAX_JOKER_CALLS:
                decision = _lock_nudge(state, observation)
            if not decision and (audit or reactive) and state["joker_calls_used"] < MAX_JOKER_CALLS:
                state["audit_used"] |= audit
                state["joker_calls_used"] += 1
                if config.get("allow_network_joker") is True:
                    # Preserve the reservation if a host interrupts the HTTP call.
                    store.save(key, state)
                kind = "pre_done_audit" if audit else "stall_breaker"
                decision = _challenge(state, kind, eligible, observation, event, config)
            elif not decision and (audit or reactive) and eligible:
                kind = "pre_done_audit" if audit else "stall_breaker"
                decision = _escalate(state, _decision(kind, 3, "ESCALATE", next(iter(eligible))))
                if kind == "stall_breaker":
                    state["steps_without_delta"] = 0
                state["last_verdict"] = decision["verdict"]
        oc_result = event.get("tool_result")
        oc_inline = isinstance(oc_result, dict) and isinstance(oc_result.get("content"), list)
        should_queue = (
            (host == "antigravity" and name in {"pre_tool", "post_tool"})
            or (host == "hermes" and (name == "pre_tool" or (name == "post_tool" and event.get("native_event") != "transform_tool_result")))
            or (host == "opencode" and (name == "pre_tool" or (name == "post_tool" and not oc_inline)))
        )
        if should_queue and decision.get("verdict") in {"MISS", "ESCALATE"}:
            queued = _decision_message(decision)
            if queued not in state["pending_injections"]:
                _ring(state["pending_injections"], queued, 4)
        store.save(key, state)
        if decision and decision["kind"] != "lock_nudge":
            _bridge(base, controller_state_dir, host, state, decision, observation)
    if decision and name == "pre_stop" and event.get("stop_hook_active") is True:
        decision["stop_hook_active"] = True
    return decision


def _decision_message(decision: dict) -> str:
    question = decision["blind_spot_question"]
    if decision.get("verdict") == "ESCALATE":
        question = f"Joker budget exhausted. {question}"
    if decision.get("kind") == "lock_nudge":
        zone = decision["locked_zone"][:19]
        return f"Joker exclusion {zone} is active. {question}"
    return question


def format_host_output(host: str, event: str | None, decision: dict) -> dict:
    if host not in {"minimax", "openai", "antigravity", "hermes", "opencode", "cline"} or not decision or decision.get("mode") == "observational":
        return {}
    if host == "cline":
        if decision.get("verdict") not in {"MISS", "ESCALATE"}:
            return {}
        question = _decision_message(decision)
        if event in {"pre_tool", "post_tool"}:
            return {"cancel": False, "contextModification": question}
        return {}
    if host == "opencode":
        if event == "user_prompt" and decision.get("kind") == "deliver_notices":
            messages = [m for m in decision.get("messages", []) if isinstance(m, str) and m.strip()]
            return {"prompt_append": "\n\n".join(messages)} if messages else {}
        if decision.get("verdict") not in {"MISS", "ESCALATE"}:
            return {}
        question = _decision_message(decision)
        if event == "post_tool":
            return {"append_text": question}
        return {}
    if host == "hermes":
        if event == "user_prompt" and decision.get("kind") == "deliver_notices":
            messages = [m for m in decision.get("messages", []) if isinstance(m, str) and m.strip()]
            return {"context": "\n\n".join(messages)} if messages else {}
        if decision.get("verdict") not in {"MISS", "ESCALATE"}:
            return {}
        question = _decision_message(decision)
        if event == "post_tool":
            return {"append_text": question}
        if event == "pre_stop" and not decision.get("stop_hook_active"):
            return {"action": "continue", "message": question}
        return {}
    if host == "antigravity":
        if event == "session_start" and decision.get("kind") == "prime":
            return {"injectSteps": [{"systemMessage": {"systemMessage": (
                "Joker may challenge a proven stall or risky completion. The worker keeps execution ownership."
            )}}]}
        if event == "user_prompt" and decision.get("kind") == "deliver_notices":
            messages = [m for m in decision.get("messages", []) if isinstance(m, str) and m.strip()]
            if not messages:
                return {}
            return {
                "injectSteps": [{"systemMessage": {"systemMessage": msg}} for msg in messages],
                "terminationBehavior": "",
            }
        if event == "pre_stop" and decision.get("verdict") in {"MISS", "ESCALATE"}:
            if not decision.get("stop_hook_active"):
                return {"decision": "continue", "reason": _decision_message(decision)}
            return {}
        return {}
    if event == "session_start" and decision.get("kind") == "prime":
        message = "Joker may challenge a proven stall or risky completion. The worker keeps execution ownership."
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": message}}
    if decision.get("verdict") not in {"MISS", "ESCALATE"}:
        return {}
    question = _decision_message(decision)
    if event == "pre_tool" and decision.get("kind") == "lock_nudge":
        if host == "openai":
            return {
                "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": question},
                "systemMessage": question,
            }
        return {"systemMessage": question}
    if event == "post_tool":
        return {"hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": question}}
    if event == "pre_tool":
        if host == "openai":
            return {
                "hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": question},
                "systemMessage": question,
            }
        return {"systemMessage": question}
    if event == "pre_stop":
        if host == "openai" and not decision.get("stop_hook_active"):
            return {"decision": "block", "reason": question, "systemMessage": question}
        return {"systemMessage": question}
    return {}


def _inspect(base: Path, host: str, session: str | None, reset: bool) -> dict | list:
    store = JokerState(base, host)
    store.prune()
    if session is not None:
        keys = [digest((host, session))]
    else:
        keys = sorted(path.stem for path in store.root.glob("*.json") if HASH64.fullmatch(path.stem))
    states = []
    for key in keys:
        with store.lock(key):
            if session is None:
                candidate = read_private_json(store.path(key))
                if not isinstance(candidate, dict) or candidate.get("host") != host:
                    continue
            state = store.read(key)
            if state is not None:
                states.append(state)
                if reset:
                    store.path(key).unlink()
    if reset:
        return {"reset": len(states)}
    return (states[0] if states else {}) if session is not None else states


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("hook", "challenge", "status", "reset"):
        command = commands.add_parser(name)
        command.add_argument("--host", required=True, choices=HOSTS)
        command.add_argument("--data-dir")
        if name in {"hook", "challenge"}:
            command.add_argument("--config", type=Path)
        if name != "hook":
            command.add_argument("--session", required=name == "challenge")
        if name == "hook":
            command.add_argument("--event")
            command.add_argument("--mode", choices=("observational", "tactical"), default="observational")
            command.add_argument("--controller-state-dir", type=Path)
        if name == "challenge":
            command.add_argument("--error-class")
            command.add_argument("--scope")
            command.add_argument("--ui-surface", action="store_true")
    args = parser.parse_args(argv)
    host = effective_host(args.host)
    try:
        if args.command == "hook":
            raw = sys.stdin.read(1024 * 1024 + 1)
            if len(raw) > 1024 * 1024:
                if host == "antigravity" and args.mode == "tactical":
                    print("{}")
                return 0
            payload = json.loads(raw) if raw.strip() else {}
            if not isinstance(payload, dict):
                if host == "antigravity" and args.mode == "tactical":
                    print("{}")
                return 0
            base = resolve_data_dir(host, args.data_dir)
            decision = process_hook(host, payload, base, mode=args.mode, event_override=args.event,
                                    config_path=args.config, controller_state_dir=args.controller_state_dir)
            event = normalize_hook_event(host, payload, args.event)["event"]
            output = format_host_output(host, event, decision) if args.mode == "tactical" else {}
            if output or (host == "antigravity" and args.mode == "tactical"):
                print(json.dumps(output, sort_keys=True))
            return 0
        base = resolve_data_dir(host, args.data_dir)
        if args.command == "challenge":
            payload = {"session_id": args.session, "scope": args.scope, "ui_surface": args.ui_surface,
                       "event": "post_tool" if args.error_class else "pre_stop",
                       "failed": bool(args.error_class), "error_class": args.error_class}
            output = process_hook(host, payload, base, mode="tactical", manual=True, config_path=args.config)
        else:
            output = _inspect(base, host, args.session, reset=args.command == "reset")
        print(json.dumps(output, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        if args.command == "hook":
            if host == "antigravity" and args.mode == "tactical":
                print("{}")
            return 0
        print("Joker could not access valid local state.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
