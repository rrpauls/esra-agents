"""Dependency-free canonical version and distribution contracts."""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
JSON_VERSIONS = {
    "plugin.json": "version",
    ".codex-plugin/plugin.json": "version",
    ".claude-plugin/plugin.json": "version",
    "package.json": "version",
    "openclaw.plugin.json": "version",
    "esra-conformance.json": "implementation_version",
}


def version(root: Path = ROOT) -> str:
    value = (root / "VERSION").read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", value):
        raise ValueError("VERSION must be a semantic release version")
    return value


def contract(root: Path = ROOT) -> dict:
    return json.loads((root / "distributions/targets.json").read_text(encoding="utf-8"))


def validate_versions(root: Path = ROOT) -> list[str]:
    expected = version(root)
    errors = []
    for path, field in JSON_VERSIONS.items():
        if json.loads((root / path).read_text())[field] != expected:
            errors.append(f"{path}: version disagrees with VERSION ({expected})")
    for path in ("plugin.yaml", "adapters/hermes/plugin/plugin.yaml"):
        values = re.findall(r"^version: (.+)$", (root / path).read_text(), re.M)
        if values != [expected]:
            errors.append(f"{path}: version disagrees with VERSION")
    marketplace = json.loads((root / ".claude-plugin/marketplace.json").read_text())
    if marketplace["metadata"]["version"] != expected or any(
        p.get("version") != expected for p in marketplace["plugins"]
    ):
        errors.append("Claude marketplace version drift")
    return errors


def matrix(data: dict | None = None) -> str:
    data = data or contract()
    lines = ["<!-- Generated from distributions/targets.json; do not edit. -->",
             "| Host / surface | Install modes (preferred first) | Stable / edge updates | Hooks | Runtime | Verification |",
             "|---|---|---|---|---|---|"]
    for target in data["targets"]:
        modes = [target["preferred_installation_mode"]] + [
            m for m in target["installation_modes"] if m != target["preferred_installation_mode"]]
        lines.append(f'| {target["host"]} / {target["surface"]} | {", ".join(modes)} | '
                     f'{target["stable_update_mode"]} / {target["edge_update_mode"]} | '
                     f'{target["hook_capability"]} | {target["runtime_capability"]} | '
                     f'{target["verification_status"]} |')
    return "\n".join(lines) + "\n"


FORBIDDEN_HOOK_SUBSTRINGS = ("prompt_text", "transcript_path", "tool_input", "tool_output", "$prompt")
ANTIGRAVITY_FLAT_EVENTS = frozenset({"SessionStart", "PreInvocation", "PostInvocation", "Stop"})
ANTIGRAVITY_GROUPED_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
ANTIGRAVITY_HOOK_EVENTS = ANTIGRAVITY_FLAT_EVENTS | ANTIGRAVITY_GROUPED_EVENTS
MINIMAX_HOOK_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"})
OPENAI_HOOK_EVENTS = frozenset({"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"})


def validate_antigravity_hooks(label: str, text: str) -> list[str]:
    errors: list[str] = []
    lowered = text.lower()
    for forbidden in FORBIDDEN_HOOK_SUBSTRINGS:
        if forbidden in lowered:
            errors.append(f"{label} mentions forbidden lifecycle content: {forbidden}")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return errors + [f"{label}: invalid JSON: {exc}"]
    if not isinstance(data, dict) or not data:
        return errors + [f"{label}: hook manifest must be a non-empty JSON object"]
    for block_name, block in data.items():
        if not isinstance(block, dict) or not block:
            errors.append(f"{label}: hook block '{block_name}' must be a non-empty object")
            continue
        events = [k for k in block if k != "enabled"]
        unexpected = sorted(set(events) - ANTIGRAVITY_HOOK_EVENTS)
        if unexpected:
            errors.append(f"{label}: unsupported Antigravity events in '{block_name}': {', '.join(unexpected)}")
        for event_name in events:
            if event_name not in ANTIGRAVITY_HOOK_EVENTS:
                continue
            entries = block[event_name]
            if not isinstance(entries, list) or not entries:
                errors.append(f"{label}: {block_name}.{event_name} must define a non-empty list")
                continue
            if event_name in ANTIGRAVITY_FLAT_EVENTS:
                handlers = entries
            else:
                handlers = []
                for group in entries:
                    if not isinstance(group, dict) or not isinstance(group.get("hooks"), list) or not group["hooks"]:
                        errors.append(f"{label}: {block_name}.{event_name} group must define matcher and non-empty hooks")
                        continue
                    handlers.extend(group["hooks"])
            for handler in handlers:
                if not isinstance(handler, dict) or handler.get("type", "command") != "command":
                    errors.append(f"{label}: {block_name}.{event_name} handler must have type=command")
                    continue
                if not isinstance(handler.get("command"), str) or not handler["command"].strip():
                    errors.append(f"{label}: {block_name}.{event_name} handler missing command")
                timeout = handler.get("timeout", 8)
                if type(timeout) is not int or not 1 <= timeout <= 30:
                    errors.append(f"{label}: {block_name}.{event_name} handler timeout must be integer 1..30")
    return errors


def validate_openai_hooks(label: str, text: str) -> list[str]:
    errors: list[str] = []
    lowered = text.lower()
    for forbidden in FORBIDDEN_HOOK_SUBSTRINGS:
        if forbidden in lowered:
            errors.append(f"{label} mentions forbidden lifecycle content: {forbidden}")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return errors + [f"{label}: invalid JSON: {exc}"]
    if not isinstance(data, dict):
        return errors + [f"{label}: hook manifest must be a JSON object"]
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not hooks:
        return errors + [f"{label}: hooks must be a non-empty object"]
    unexpected = sorted(set(hooks) - OPENAI_HOOK_EVENTS)
    if unexpected:
        errors.append(f"{label}: unsupported Codex hook events: {', '.join(unexpected)}")
    for event_name, groups in hooks.items():
        if not isinstance(groups, list) or not groups:
            errors.append(f"{label}: {event_name} must define a non-empty group list")
            continue
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list) or not handlers:
                errors.append(f"{label}: {event_name} group must define a non-empty hooks list")
                continue
            for handler in handlers:
                if not isinstance(handler, dict) or handler.get("type") != "command":
                    errors.append(f"{label}: {event_name} handler must have type=command")
                    continue
                if not isinstance(handler.get("command"), str) or not handler["command"].strip():
                    errors.append(f"{label}: {event_name} handler missing command")
                timeout = handler.get("timeout")
                max_timeout = 3 if event_name == "SessionEnd" else 10
                if type(timeout) is not int or not 1 <= timeout <= max_timeout:
                    errors.append(f"{label}: {event_name} handler timeout must be integer 1..{max_timeout}")
    return errors


def validate_minimax_hooks(label: str, text: str) -> list[str]:
    errors: list[str] = []
    lowered = text.lower()
    for forbidden in FORBIDDEN_HOOK_SUBSTRINGS:
        if forbidden in lowered:
            errors.append(f"{label} mentions forbidden lifecycle content: {forbidden}")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return errors + [f"{label}: invalid JSON: {exc}"]
    if not isinstance(data, dict):
        return errors + [f"{label}: hook manifest must be a JSON object"]
    if data.get("enabled") is not True:
        errors.append(f"{label}: top-level enabled must be true")
    hooks = data.get("hooks")
    if not isinstance(hooks, dict) or not hooks:
        return errors + [f"{label}: hooks must be a non-empty object"]
    if "PostToolUseFailure" in hooks:
        errors.append(f"{label}: PostToolUseFailure is unsupported by mcode")
    unexpected = sorted(set(hooks) - MINIMAX_HOOK_EVENTS)
    if unexpected:
        errors.append(f"{label}: unsupported mcode hook events: {', '.join(unexpected)}")
    for event_name, groups in hooks.items():
        if not isinstance(groups, list) or not groups:
            errors.append(f"{label}: {event_name} must define a non-empty group list")
            continue
        for group in groups:
            handlers = group.get("hooks") if isinstance(group, dict) else None
            if not isinstance(handlers, list) or not handlers:
                errors.append(f"{label}: {event_name} group must define a non-empty hooks list")
                continue
            for handler in handlers:
                if not isinstance(handler, dict) or handler.get("type") != "command":
                    errors.append(f"{label}: {event_name} handler must have type=command")
                    continue
                if not isinstance(handler.get("command"), str) or not handler["command"].strip():
                    errors.append(f"{label}: {event_name} handler missing command")
                timeout = handler.get("timeout")
                if type(timeout) is not int or not 1 <= timeout <= 10:
                    errors.append(f"{label}: {event_name} handler timeout must be integer 1..10")
    return errors


def validate_contract(root: Path = ROOT) -> list[str]:
    data = contract(root)
    errors = []
    modes = {"automatic", "automatic-opt-in", "manual-native", "manual-replace", "pinned", "unsupported"}
    required = {"id", "host", "surface", "artifact", "installation_modes", "preferred_installation_mode",
                "stable_update_mode", "edge_update_mode", "immutable_install_mode", "hook_capability",
                "runtime_capability", "required_manifest", "external_publication_requirement",
                "verification_status", "sources", "immutable_update_mode", "archive_update_mode"}
    ids = set()
    for target in data["targets"]:
        label = target.get("id", "unknown")
        if required - target.keys():
            errors.append(f"{label}: missing capability fields")
            continue
        if label in ids:
            errors.append(f"duplicate target: {label}")
        ids.add(label)
        if target["artifact"] not in data["artifacts"]:
            errors.append(f"{label}: unknown artifact")
        if target["preferred_installation_mode"] not in target["installation_modes"]:
            errors.append(f"{label}: preferred mode not supported")
        if any(target[k] not in modes for k in ("stable_update_mode", "edge_update_mode")):
            errors.append(f"{label}: invalid update mode")
        if target["hook_capability"] not in {"native", "runtime-dependent", "none"}:
            errors.append(f"{label}: invalid hook capability")
        if target["runtime_capability"] not in {"local", "environment-dependent", "none"}:
            errors.append(f"{label}: invalid runtime capability")
        if target["immutable_update_mode"] != "pinned" or target["archive_update_mode"] != "manual-replace":
            errors.append(f"{label}: immutable/archive updates must not track moving sources")
        if target["runtime_capability"] == "none" and target["hook_capability"] != "none":
            errors.append(f"{label}: hooks require an execution runtime")
        if target["immutable_install_mode"] not in {"exact-commit", "tag-or-sha", "checksummed-release"}:
            errors.append(f"{label}: invalid immutable selector")
        if not target["sources"]:
            errors.append(f"{label}: missing verification sources")
    if data["channels"] != {"stable": "stable", "edge": "main", "immutable": "tag-or-sha"}:
        errors.append("invalid source channels")
    for document in ("INSTALL.md", "README.md"):
        text = (root / document).read_text()
        expected = "<!-- distribution-matrix:start -->\n" + matrix(data) + "<!-- distribution-matrix:end -->"
        if expected not in text:
            errors.append(f"{document}: generated capability matrix is stale")
    for name, artifact in data["artifacts"].items():
        from runtime.esra_controller import safe_relative
        try:
            safe_relative(name)
            if not name.endswith(".zip"):
                errors.append(f"{name}: artifact must be a ZIP")
            if artifact["root"]:
                safe_relative(artifact["root"])
            for required_file in artifact["required_files"]:
                safe_relative(required_file)
        except (ValueError, KeyError) as exc:
            errors.append(f"{name}: invalid artifact contract: {exc}")
    return errors
