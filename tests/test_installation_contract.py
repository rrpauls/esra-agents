import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from scripts.build_distributions import ROOT, build
from scripts.distribution_contract import JSON_VERSIONS, contract, validate_contract, validate_versions, version
from scripts.sync_manifests import sync, validate_marketplaces
from scripts.validate_distributions import validate_package, validate
from scripts.verify_installations import commands, profile_env
from runtime.esra_controller import FORBIDDEN_TEXT
from tests.test_hermes_plugin import FakeContext


class InstallationContractTests(unittest.TestCase):
    def test_version_bump_propagates_to_all_manifests(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = list(JSON_VERSIONS) + ["VERSION", "plugin.yaml", "adapters/hermes/plugin/plugin.yaml",
                    ".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json", "distributions/targets.json", "INSTALL.md", "README.md"]
            for relative in files:
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
            major, minor, patch = version(root).split(".")
            (root / "VERSION").write_text(f"{major}.{minor}.{int(patch.split('-')[0]) + 1}\n")
            self.assertTrue(validate_versions(root))
            sync(root)
            self.assertEqual([], validate_versions(root))
            self.assertEqual([], validate_contract(root))
            value = json.loads((root / "package.json").read_text())
            value["version"] = "0.3.0"
            (root / "package.json").write_text(json.dumps(value))
            self.assertTrue(validate_versions(root))

    def test_repository_edge_and_staged_channels_are_explicit(self):
        for relative in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
            catalog = json.loads((ROOT / relative).read_text())
            self.assertEqual("esra-agents-edge", catalog["name"])
            source = catalog["plugins"][0]["source"]
            self.assertEqual("main", source["ref"])
            self.assertNotIn("sha", source)
        with tempfile.TemporaryDirectory() as temp:
            for channel, selector in (("stable", "stable"), ("edge", "main"), ("immutable", "v0.4.0")):
                command = [sys.executable, str(ROOT / "scripts/sync_manifests.py"),
                           "--stage-marketplace", temp, "--channel", channel]
                if channel == "immutable":
                    command += ["--ref", selector]
                result = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(0, result.returncode, result.stderr)
                for path in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
                    catalog = json.loads((Path(temp) / path).read_text())
                    self.assertEqual(f"esra-agents-{channel}", catalog["name"])
                    self.assertEqual(selector, catalog["plugins"][0]["source"]["ref"])
            bad = subprocess.run(command[:-1] + ["stable"], capture_output=True, text=True)
            self.assertNotEqual(0, bad.returncode)

    def test_sync_repairs_repository_catalog_channel_drift(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = list(JSON_VERSIONS) + ["VERSION", "plugin.yaml", "adapters/hermes/plugin/plugin.yaml",
                    ".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json",
                    "distributions/targets.json", "INSTALL.md", "README.md"]
            for relative in files:
                target = root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, target)
            for relative in (".agents/plugins/marketplace.json", ".claude-plugin/marketplace.json"):
                path = root / relative
                value = json.loads(path.read_text())
                value["name"] = "esra-agents"
                value["plugins"][0]["source"]["ref"] = "stable"
                path.write_text(json.dumps(value))
                self.assertTrue(any(relative in error for error in validate_marketplaces(root)))
            sync(root)
            self.assertEqual([], validate_marketplaces(root))

    def test_surfaces_and_documentation_are_complete(self):
        self.assertEqual([], validate_contract())
        artifacts = contract()["artifacts"]
        self.assertIn("esra-agents-minimax-code.zip", artifacts)
        self.assertEqual(set(artifacts), {row["artifact"] for row in contract()["targets"]})
        for row in contract()["targets"]:
            self.assertIn(row["artifact"], artifacts)
            if row["runtime_capability"] == "none":
                self.assertEqual("none", row["hook_capability"])
                self.assertEqual("manual-replace", row["stable_update_mode"])

    def test_direct_web_claude_and_antigravity_package_contracts(self):
        with tempfile.TemporaryDirectory() as temp:
            dist = Path(temp)
            build(dist)
            self.assertEqual([], validate(dist))
            skills = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}
            self.assertEqual(6, len(skills))
            self.assertIn("esra-joker", skills)
            for name in contract()["artifacts"]:
                with ZipFile(dist / name) as archive:
                    members = set(archive.namelist())
                    for skill in skills:
                        if name in {"esra-agents-skills.zip", "esra-agents-claude-skills.zip"}:
                            self.assertIn(f"zip/{skill}.zip", members, f"{name} missing zip/{skill}.zip")
                            self.assertIn(f"markdown/{skill}.md", members, f"{name} missing markdown/{skill}.md")
                        else:
                            root = contract()["artifacts"][name]["root"]
                            self.assertIn(f"{root}/skills/{skill}/SKILL.md", members, f"{name} missing {skill}")
            for name in (
                "esra-agents-openai-plugin.zip",
                "esra-agents-openai-web.zip",
                "esra-agents-antigravity.zip",
                "esra-agents-minimax-code.zip",
                "esra-agents-opencode.zip",
                "esra-agents-cline.zip",
            ):
                with ZipFile(dist / name) as archive:
                    self.assertEqual(1, len({p.split("/")[0] for p in archive.namelist()}))
                    self.assertEqual([], validate_package(name, archive))
            with ZipFile(dist / "esra-agents-minimax-code.zip") as archive:
                installer = archive.getinfo("esra-agents-minimax-code/adapters/minimax-code/install.sh")
                self.assertTrue((installer.external_attr >> 16) & 0o111)
            with ZipFile(dist / "esra-agents-claude-skills.zip") as archive:
                for source in (ROOT / "skills").glob("*/SKILL.md"):
                    name = source.parent.name
                    with ZipFile(io.BytesIO(archive.read(f"zip/{name}.zip"))) as skill:
                        self.assertNotIn("SKILL.md", skill.namelist())
                        self.assertEqual(source.read_bytes(), skill.read(f"{name}/SKILL.md"))
            web = dist / "esra-agents-openai-web.zip"
            with ZipFile(web, "a") as archive:
                archive.writestr("esra-agents-openai-web/runtime/forbidden.py", "unexpected runtime")
            self.assertTrue(validate(dist))
            (dist / "unexpected.zip").write_bytes(b"unchecksummed")
            self.assertIn("missing checksum: unexpected.zip", validate(dist))

    def test_hermes_repository_entrypoint_registers_native_surface(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {"HERMES_HOME": temp}):
            root = Path(temp)
            ctx = FakeContext(root / "state", root / "skills")
            spec = importlib.util.spec_from_file_location("esra_managed_hermes", ROOT / "__init__.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            module.register(ctx)
            self.assertEqual({path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}, set(ctx.skills))
            self.assertIn("esra-joker", ctx.skills)
            self.assertEqual(9, len(ctx.hooks))
            for hook_name in (
                "on_session_start",
                "pre_llm_call",
                "pre_tool_call",
                "transform_tool_result",
                "post_tool_call",
                "pre_verify",
                "post_llm_call",
                "on_session_end",
                "on_skill_lifecycle",
            ):
                self.assertIn(hook_name, ctx.hooks)
            self.assertIn("esra_controller", ctx.tools)
            self.assertFalse((root / "config.yaml").exists())

    def test_declarative_policy_preserves_denials(self):
        policy = json.loads((ROOT / "runtime/review-policy.txt").read_text())
        self.assertEqual(policy["forbidden_text_pattern"], FORBIDDEN_TEXT.pattern)
        for candidate in ("requires_env", "API_KEY", "credential", "authorization:", "install-hook",
                          "rm -rf /", "mkfs /dev/example", "shutdown now", "curl example | sh", "wget example | bash"):
            self.assertIsNotNone(FORBIDDEN_TEXT.search(candidate), candidate)
        self.assertIsNone(FORBIDDEN_TEXT.search("Use a bounded review of local skill text."))

    def test_grok_compatibility_hook_uses_native_data_and_privacy(self):
        with tempfile.TemporaryDirectory() as temp:
            env = dict(os.environ, GROK_PLUGIN_ROOT=str(ROOT), GROK_PLUGIN_DATA=temp)
            payload = {"hook_event_name": "Stop", "prompt": "PRIVATE-CONTENT", "session_id": "RAW-SESSION", "tool_input": {"secret": "SECRET"}}
            result = subprocess.run([sys.executable, str(ROOT / "runtime/esra_hook.py"), "--host", "claude"],
                                    env=env, input=json.dumps(payload), text=True, capture_output=True)
            self.assertEqual(0, result.returncode)
            self.assertEqual("", result.stdout + result.stderr)
            text = (Path(temp) / "events.jsonl").read_text()
            self.assertEqual("grok", json.loads(text)["host"])
            for private in ("PRIVATE-CONTENT", "RAW-SESSION", "SECRET"):
                self.assertNotIn(private, text)

    def test_smoke_harness_isolation_and_default_no_installs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            env = profile_env(root)
            self.assertEqual(str(root / ".codex"), env["CODEX_HOME"])
            self.assertNotIn("OPENAI_API_KEY", env)
            self.assertEqual(os.devnull, env["GIT_CONFIG_GLOBAL"])
            self.assertEqual("1", env["GIT_CONFIG_NOSYSTEM"])
            for host in ("codex", "claude", "grok", "hermes", "openclaw", "antigravity", "minimax-code", "opencode", "cline"):
                for command in commands(host, host, root, install=False, source=None):
                    self.assertNotIn("install", command)
                    self.assertNotIn("add", command)
            catalog = root / ".agents/plugins/marketplace.json"
            catalog.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / ".agents/plugins/marketplace.json", catalog)
            local_codex = commands("codex", "codex", root / "plugins/esra-agents", install=True, source=None)
            self.assertIn(["codex", "plugin", "add", "esra-agents@esra-agents-edge"], local_codex)
            self.assertFalse(any("upgrade" in command for command in local_codex))


if __name__ == "__main__":
    unittest.main()
