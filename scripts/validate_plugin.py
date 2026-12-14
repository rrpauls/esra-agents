#!/usr/bin/env python3
"""Validate portable, Codex, Claude, and Hermes adapter contracts."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    from .distribution_contract import (
        FORBIDDEN_HOOK_SUBSTRINGS,
        validate_antigravity_hooks,
        validate_contract,
        validate_minimax_hooks,
        validate_openai_hooks,
        validate_versions,
        version,
    )
    from .sync_manifests import validate_marketplaces
except ImportError:
    from distribution_contract import (
        FORBIDDEN_HOOK_SUBSTRINGS,
        validate_antigravity_hooks,
        validate_contract,
        validate_minimax_hooks,
        validate_openai_hooks,
        validate_versions,
        version,
    )
    from sync_manifests import validate_marketplaces


def read(relative: str) -> dict:
    return json.loads((ROOT / relative).read_text(encoding="utf-8"))


def validate() -> list[str]:
    errors: list[str] = validate_versions() + validate_contract() + validate_marketplaces()
    portable = read("plugin.json")
    codex = read(".codex-plugin/plugin.json")
    claude = read(".claude-plugin/plugin.json")
    conformance = read("esra-conformance.json")
    versions = {portable.get("version"), codex.get("version"), claude.get("version"), conformance.get("implementation_version")}
    if versions != {version()}:
        errors.append(f"version drift across manifests: {sorted(str(value) for value in versions)}")
    if portable.get("$schema") != "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json":
        errors.append("plugin.json does not target Agent Plugins 1.0.0")
    if portable.get("name") != "esra-agents" or codex.get("name") != "esra-agents" or claude.get("name") != "esra-agents":
        errors.append("all plugin manifests must use the esra-agents name")
    if codex.get("skills") != "./skills/":
        errors.append("Codex compatibility manifest must expose ./skills/")
    extension = portable.get("extensions", {}).get("com.openai", {})
    hook_path = str(extension.get("hooks", "")).removeprefix("./")
    if not hook_path or not (ROOT / hook_path).is_file():
        errors.append("OpenAI extension hook path is unresolved")
    for relative in ("adapters/openai/hooks.json", "hooks/hooks.json"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        json.loads(text)
        for forbidden in FORBIDDEN_HOOK_SUBSTRINGS:
            if forbidden in text.lower():
                errors.append(f"{relative} mentions forbidden lifecycle content: {forbidden}")
    for relative in ("adapters/openai/hooks.json", "adapters/openai/hooks.tactical.json"):
        errors.extend(validate_openai_hooks(relative, (ROOT / relative).read_text(encoding="utf-8")))
    openai_adapter = read("adapters/openai/adapter.json")
    if openai_adapter.get("host") != "openai" or openai_adapter.get("native_lifecycle_hook") is not True:
        errors.append("OpenAI Codex adapter must declare host=openai and native_lifecycle_hook=true")
    if type(openai_adapter.get("max_session_end_timeout_sec")) is not int or openai_adapter["max_session_end_timeout_sec"] > 3:
        errors.append("OpenAI Codex adapter must declare max_session_end_timeout_sec <= 3")
    openai_joker_example = read("adapters/openai/joker-config.example.json")
    if openai_joker_example.get("allow_network_joker") is not False or openai_joker_example.get("max_joker_calls") != 2:
        errors.append("OpenAI Codex joker-config.example.json must default allow_network_joker=false and max_joker_calls=2")
    for relative in ("adapters/minimax-code/hooks.json", "adapters/minimax-code/hooks.tactical.json"):
        errors.extend(validate_minimax_hooks(relative, (ROOT / relative).read_text(encoding="utf-8")))
    minimax_adapter = read("adapters/minimax-code/adapter.json")
    if minimax_adapter.get("host") != "minimax" or minimax_adapter.get("native_lifecycle_hook") is not True:
        errors.append("MiniMax Code adapter must declare host=minimax and native_lifecycle_hook=true")
    if type(minimax_adapter.get("max_hook_timeout_sec")) is not int or minimax_adapter["max_hook_timeout_sec"] > 10:
        errors.append("MiniMax Code adapter must declare max_hook_timeout_sec <= 10")
    joker_example = read("adapters/minimax-code/joker-config.example.json")
    if joker_example.get("allow_network_joker") is not False or joker_example.get("max_joker_calls") != 2:
        errors.append("MiniMax Code joker-config.example.json must default allow_network_joker=false and max_joker_calls=2")
    hermes = read("adapters/hermes/adapter.json")
    if hermes.get("host") != "hermes" or hermes.get("native_lifecycle_hook") is not True:
        errors.append("Hermes adapter must declare host=hermes and native_lifecycle_hook=true")
    hermes_joker_example = read("adapters/hermes/joker-config.example.json")
    if hermes_joker_example.get("allow_network_joker") is not False or hermes_joker_example.get("max_joker_calls") != 2:
        errors.append("Hermes joker-config.example.json must default allow_network_joker=false and max_joker_calls=2")
    openclaw = read("openclaw.plugin.json")
    package = read("package.json")
    if openclaw.get("id") != "esra-agents" or openclaw.get("version") != version():
        errors.append("OpenClaw manifest must identify esra-agents at the canonical version")
    if package.get("openclaw", {}).get("extensions") != ["./adapters/openclaw/src/index.ts"]:
        errors.append("package.json must expose the native OpenClaw entry")
    for relative in ("hooks.json", "adapters/antigravity/hooks.json", "adapters/antigravity/hooks.tactical.json"):
        errors.extend(validate_antigravity_hooks(relative, (ROOT / relative).read_text(encoding="utf-8")))
    agy_adapter = read("adapters/antigravity/adapter.json")
    if agy_adapter.get("host") != "antigravity" or agy_adapter.get("native_lifecycle_hook") is not True:
        errors.append("Antigravity adapter must declare host=antigravity and native_lifecycle_hook=true")
    agy_joker_example = read("adapters/antigravity/joker-config.example.json")
    if agy_joker_example.get("allow_network_joker") is not False or agy_joker_example.get("max_joker_calls") != 2:
        errors.append("Antigravity joker-config.example.json must default allow_network_joker=false and max_joker_calls=2")
    opencode_adapter = read("adapters/opencode/adapter.json")
    if opencode_adapter.get("host") != "opencode" or opencode_adapter.get("native_lifecycle_hook") is not True:
        errors.append("OpenCode adapter must declare host=opencode and native_lifecycle_hook=true")
    opencode_joker_example = read("adapters/opencode/joker-config.example.json")
    if opencode_joker_example.get("allow_network_joker") is not False or opencode_joker_example.get("max_joker_calls") != 2:
        errors.append("OpenCode joker-config.example.json must default allow_network_joker=false and max_joker_calls=2")
    if not (ROOT / "adapters/opencode/plugin.js").is_file():
        errors.append("missing OpenCode plugin entrypoint: adapters/opencode/plugin.js")
    cline_adapter = read("adapters/cline/adapter.json")
    if cline_adapter.get("host") != "cline" or cline_adapter.get("native_lifecycle_hook") is not True:
        errors.append("Cline adapter must declare host=cline and native_lifecycle_hook=true")
    cline_joker_example = read("adapters/cline/joker-config.example.json")
    if cline_joker_example.get("allow_network_joker") is not False or cline_joker_example.get("max_joker_calls") != 2:
        errors.append("Cline joker-config.example.json must default allow_network_joker=false and max_joker_calls=2")
    if not (ROOT / "adapters/cline/install.sh").is_file():
        errors.append("missing Cline installer: adapters/cline/install.sh")
    # Root-level hook and manifest files are the single canonical source for Antigravity and Claude Code.
    for path, label in (("hooks.json", "Antigravity"), ("hooks/hooks.json", "Claude Code"), (".claude-plugin/plugin.json", "Claude Code")):
        if not (ROOT / path).is_file():
            errors.append(f"missing {label} root hook/manifest: {path}")
    return errors


def main() -> int:
    try:
        errors = validate()
    except (OSError, json.JSONDecodeError) as exc:
        errors = [str(exc)]
    for error in errors:
        print(f"ERROR: {error}")
    if errors:
        return 1
    print("Validated canonical versions, surface contracts, manifests and hook resources")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
