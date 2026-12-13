import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from runtime.esra_controller import digest
from scripts.distribution_contract import validate_antigravity_hooks

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "adapters/antigravity"
SKILLS = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}


def _stripped_agy_env(home: Path, config_home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "AGY_CONFIG_HOME": str(config_home),
    }


def _run_hook(command: str, payload: dict, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["/bin/sh", "-c", command],
        cwd=cwd,
        env=env,
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
    )


def _command_for(hooks_doc: dict, event_name: str, block_name: str = "esra-lifecycle") -> str:
    entry = hooks_doc[block_name][event_name][0]
    return entry["hooks"][0]["command"] if "hooks" in entry else entry["command"]


class AntigravityAdapterTests(unittest.TestCase):
    def test_adapter_metadata_and_hook_contracts(self):
        for path in (ROOT / "hooks.json", ADAPTER / "hooks.json", ADAPTER / "hooks.tactical.json"):
            text = path.read_text(encoding="utf-8")
            self.assertEqual([], validate_antigravity_hooks(str(path), text))
            parsed = json.loads(text)
            self.assertEqual(
                {"SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "PostInvocation", "Stop"},
                set(parsed["esra-lifecycle"]),
            )
        self.assertIn("esra_hook.py", (ADAPTER / "hooks.json").read_text())
        self.assertIn("esra_joker.py", (ADAPTER / "hooks.tactical.json").read_text())

        adapter = json.loads((ADAPTER / "adapter.json").read_text())
        self.assertEqual("antigravity", adapter["host"])
        self.assertTrue(adapter["native_lifecycle_hook"])
        self.assertEqual(["PreToolUse", "PostToolUse"], adapter["grouped_events"])

        example = json.loads((ADAPTER / "joker-config.example.json").read_text())
        self.assertEqual(
            {
                "mode": "tactical",
                "allow_network_joker": False,
                "sidecar_timeout_sec": 7,
                "max_joker_calls": 2,
                "changed_scope_threshold": 4,
            },
            example,
        )

    def test_observational_hooks_with_plugin_data_and_privacy(self):
        hooks = json.loads((ADAPTER / "hooks.json").read_text())
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            config_home = root / "agy-config"
            plugin_data = root / "plugin-data"
            project = root / "project"
            for path in (home, config_home, plugin_data, project):
                path.mkdir()
            env = _stripped_agy_env(home, config_home) | {"PLUGIN_ROOT": str(ROOT), "PLUGIN_DATA": str(plugin_data)}
            for event_name in ("SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "PostInvocation", "Stop"):
                payload = {
                    "hookEventName": event_name,
                    "conversationId": "raw-agy-conv-1",
                    "rootConversationId": "raw-agy-conv-1",
                    "cwd": str(project),
                    "lastUserInput": "PRIVATE-AGY-PROMPT",
                    "transcriptPath": "/private/transcript.jsonl",
                    "artifactDirectoryPath": "/private/artifacts",
                    "toolCall": {"id": "tc_1", "name": "run_command", "args": {"CommandLine": "SECRET-COMMAND"}},
                    "result": "PRIVATE-TOOL-OUTPUT",
                }
                res = _run_hook(_command_for(hooks, event_name), payload, env, project)
                self.assertEqual((0, "{}", ""), (res.returncode, res.stdout.strip(), res.stderr))
            events_file = plugin_data / "events.jsonl"
            self.assertTrue(events_file.is_file())
            text = events_file.read_text()
            lines = [json.loads(line) for line in text.splitlines()]
            self.assertEqual(6, len(lines))
            self.assertEqual(
                {"SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "PostInvocation", "Stop"},
                {row["event"] for row in lines},
            )
            for secret in ("PRIVATE-AGY-PROMPT", "raw-agy-conv-1", "SECRET-COMMAND", "PRIVATE-TOOL-OUTPUT", "transcript"):
                self.assertNotIn(secret, text)

    def test_tactical_antigravity_payloads_and_preinvocation_delivery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            config_home = root / "agy-config"
            project = root / "project"
            home.mkdir()
            config_home.mkdir()
            project.mkdir()
            env = _stripped_agy_env(home, config_home)
            install = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, install.returncode, install.stderr)

            hooks = json.loads((config_home / "hooks.json").read_text())
            conv_id = "46a7bf1c-7ac4-406c-a904-19df1522c9b5"

            # 1. SessionStart emits injectSteps
            start = _run_hook(
                _command_for(hooks, "SessionStart"),
                {"hookEventName": "SessionStart", "conversationId": conv_id, "cwd": str(project)},
                env, project,
            )
            self.assertEqual((0, ""), (start.returncode, start.stderr))
            self.assertIn("Joker may challenge", json.loads(start.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"])

            # 2. Read-only read_file + exit-0 run_command with JSON error text must NOT fail
            for idx in range(3):
                r1 = _run_hook(
                    _command_for(hooks, "PostToolUse"),
                    {
                        "hookEventName": "PostToolUse", "conversationId": conv_id, "cwd": str(project),
                        "stepIdx": idx, "toolCall": {"id": f"rd_{idx}", "name": "read_file", "args": {"Path": f"s_{idx}.json"}},
                        "result": '1: {"code": 404, "error": "example"}', "error": "",
                    },
                    env, project,
                )
                self.assertEqual((0, "{}"), (r1.returncode, r1.stdout.strip()))

            state_file = config_home / "esra" / "joker" / f"{digest(('antigravity', conv_id))}.json"
            mid = json.loads(state_file.read_text())
            self.assertEqual((0, 0, 0), (mid["consecutive_failures"], mid["steps_without_delta"], mid["joker_calls_used"]))

            # 3. Failing run_command x2 -> queues Beat 1 R1 Local; PostToolUse returns {}; PreInvocation delivers injectSteps
            for idx in range(2):
                f_res = _run_hook(
                    _command_for(hooks, "PostToolUse"),
                    {
                        "hookEventName": "PostToolUse", "conversationId": conv_id, "cwd": str(project),
                        "stepIdx": 10 + idx, "scope": "src/app.py",
                        "toolCall": {"id": f"fail_{idx}", "name": "run_command", "args": {"CommandLine": "python3 test_fail.py"}},
                        "result": f"Command exited with code 2.\n\nCommand output:\nAssertionError in 0.00{idx + 1}s\n",
                        "error": "",
                    },
                    env, project,
                )
                self.assertEqual((0, "{}"), (f_res.returncode, f_res.stdout.strip()))

            pre_inv = _run_hook(
                _command_for(hooks, "PreInvocation"),
                {"hookEventName": "PreInvocation", "conversationId": conv_id, "cwd": str(project), "invocationNum": 2},
                env, project,
            )
            self.assertEqual(0, pre_inv.returncode)
            self.assertIn("R1 Local", json.loads(pre_inv.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"])

            # 4. PreToolUse edit_file on locked scope -> queued for next PreInvocation (PreToolUse stays {})
            pre_edit = _run_hook(
                _command_for(hooks, "PreToolUse"),
                {
                    "hookEventName": "PreToolUse", "conversationId": conv_id, "cwd": str(project),
                    "stepIdx": 15,
                    "toolCall": {"id": "ed_pre", "name": "edit_file", "args": {"Path": "src/app.py"}},
                },
                env, project,
            )
            self.assertEqual((0, "{}"), (pre_edit.returncode, pre_edit.stdout.strip()))
            nudge_inv = _run_hook(
                _command_for(hooks, "PreInvocation"),
                {"hookEventName": "PreInvocation", "conversationId": conv_id, "cwd": str(project), "invocationNum": 3},
                env, project,
            )
            self.assertIn("is active", json.loads(nudge_inv.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"])

            # Fresh session verifying failed_check + UI edit_file -> Stop decision=continue -> Stop continuationActive=True {}
            conv2 = "46a7bf1c-7ac4-406c-a904-19df1522c9b6"
            _run_hook(
                _command_for(hooks, "PostToolUse"),
                {
                    "hookEventName": "PostToolUse", "conversationId": conv2, "cwd": str(project),
                    "stepIdx": 1, "check_passed": False, "scope": "src/app.py",
                    "toolCall": {"id": "chk1", "name": "run_command", "args": {"CommandLine": "pytest"}},
                    "result": "Command exited with code 1.\n", "error": "",
                },
                env, project,
            )
            _run_hook(
                _command_for(hooks, "PreToolUse"),
                {
                    "hookEventName": "PreToolUse", "conversationId": conv2, "cwd": str(project),
                    "stepIdx": 2,
                    "toolCall": {"id": "ui1", "name": "edit_file", "args": {"Path": "src/view.css"}},
                },
                env, project,
            )
            _run_hook(
                _command_for(hooks, "PostToolUse"),
                {
                    "hookEventName": "PostToolUse", "conversationId": conv2, "cwd": str(project),
                    "stepIdx": 2,
                    "toolCall": {"id": "ui1", "name": "edit_file", "args": {"Path": "src/view.css"}},
                    "result": "Made 1 replacement.", "error": "",
                },
                env, project,
            )
            stop1 = _run_hook(
                _command_for(hooks, "Stop"),
                {"hookEventName": "Stop", "conversationId": conv2, "cwd": str(project), "continuationActive": False},
                env, project,
            )
            stop1_out = json.loads(stop1.stdout)
            self.assertEqual("continue", stop1_out["decision"])
            self.assertIn("R1 Local", stop1_out["reason"])

            stop2 = _run_hook(
                _command_for(hooks, "Stop"),
                {"hookEventName": "Stop", "conversationId": conv2, "cwd": str(project), "continuationActive": True},
                env, project,
            )
            self.assertEqual((0, "{}"), (stop2.returncode, stop2.stdout.strip()))

            persisted = state_file.read_text()
            for private in (conv_id, "AssertionError", "src/app.py", "src/view.css", "s_0.json"):
                self.assertNotIn(private, persisted)

    def test_installer_fresh_project_repair_foreign_merge_and_symlinks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            config_home = root / "agy-config"
            project = root / "proj"
            home.mkdir()
            config_home.mkdir()
            project.mkdir()
            env = _stripped_agy_env(home, config_home)

            # 1. Project tactical install
            proj_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project), "--profile", "tactical"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, proj_res.returncode, proj_res.stderr)
            self.assertTrue((project / ".agents/hooks.json").is_file())
            self.assertTrue((project / ".agents/esra-runtime/esra_joker.py").is_file())
            self.assertTrue((project / ".agents/esra/joker-config.json").is_file())
            for skill in SKILLS:
                self.assertTrue((project / ".agents/skills" / skill / "SKILL.md").is_file())

            refuse = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project)],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, refuse.returncode)

            # 2. User install + dirty repair + custom state preservation
            user_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, user_res.returncode, user_res.stderr)
            custom_skill = config_home / "skills" / "custom-user-skill"
            custom_skill.mkdir(parents=True)
            (custom_skill / "SKILL.md").write_text("# Keep\n")
            data_dir = config_home / "esra"
            (data_dir / "joker").mkdir(parents=True)
            custom_cfg = b'{"mode": "tactical", "changed_scope_threshold": 6, "allow_network_joker": false}\n'
            (data_dir / "joker-config.json").write_bytes(custom_cfg)
            (data_dir / "events.jsonl").write_text('{"kind":"lifecycle"}\n')
            sample_state = data_dir / "joker" / ("b" * 64 + ".json")
            sample_state.write_text('{"schema_version":1}\n')

            shutil.rmtree(config_home / "skills" / "esra-joker")
            (config_home / "esra-runtime" / "esra_hook.py").unlink()
            (config_home / "hooks.json").write_bytes(b"")
            (config_home / "hooks.json").chmod(0o644)

            repaired = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, repaired.returncode, repaired.stderr)
            self.assertTrue((config_home / "esra-runtime" / "esra_hook.py").is_file())
            for skill in SKILLS:
                self.assertTrue((config_home / "skills" / skill / "SKILL.md").is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())
            self.assertEqual(custom_cfg, (data_dir / "joker-config.json").read_bytes())
            self.assertEqual('{"kind":"lifecycle"}\n', (data_dir / "events.jsonl").read_text())
            self.assertEqual('{"schema_version":1}\n', sample_state.read_text())
            if os.name != "nt":
                self.assertEqual(0o600, stat.S_IMODE((config_home / "hooks.json").stat().st_mode))
                self.assertEqual(0o700, stat.S_IMODE((config_home / "esra-runtime").stat().st_mode))

            # 3. Foreign named block preservation + custom collision inside reserved block + enabled=false + malformed JSON refusal
            mixed = {
                "safety-gate": {
                    "enabled": False,
                    "PreToolUse": [{"matcher": "run_command", "hooks": [{"command": "python3 /opt/company/runtime/esra_hook.py --audit"}]}],
                },
                "disabled-empty": {"enabled": False},
                "empty-block": {},
                "esra-lifecycle": {
                    "enabled": False,
                    "PreToolUse": [
                        {
                            "matcher": "run_command",
                            "hooks": [
                                {"type": "command", "command": "python3 /opt/company/runtime/esra_hook.py --host antigravity --audit"},
                                {"type": "command", "command": "python3 ./runtime/esra_hook.py --host antigravity --event PreToolUse > /dev/null; echo '{}'"},
                            ],
                        }
                    ],
                    "Stop": [
                        {"type": "command", "command": "python3 /old/esra-runtime/esra_hook.py --host antigravity"},
                        {"type": "command", "command": "python3 /opt/company/runtime/esra_hook.py --audit"},
                    ],
                },
            }
            (config_home / "hooks.json").write_text(json.dumps(mixed))
            merged = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "observational", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, merged.returncode, merged.stderr)
            merged_json = json.loads((config_home / "hooks.json").read_text())
            self.assertEqual(mixed["safety-gate"], merged_json["safety-gate"])
            self.assertEqual(mixed["disabled-empty"], merged_json["disabled-empty"])
            self.assertEqual(mixed["empty-block"], merged_json["empty-block"])
            self.assertFalse(merged_json["esra-lifecycle"]["enabled"])
            self.assertIn("enabled=false", merged.stderr)
            custom_esra = merged_json["esra-lifecycle-custom"]
            self.assertEqual(
                [{"type": "command", "command": "python3 /opt/company/runtime/esra_hook.py --audit"}],
                custom_esra["Stop"],
            )
            self.assertEqual(
                [{"matcher": "run_command", "hooks": [{"type": "command", "command": "python3 /opt/company/runtime/esra_hook.py --host antigravity --audit"}]}],
                custom_esra["PreToolUse"],
            )
            stop_cmds = [h["command"] for h in merged_json["esra-lifecycle"]["Stop"]]
            self.assertTrue(all("--data-dir" in cmd for cmd in stop_cmds))
            self.assertFalse(any("/old/esra-runtime/" in cmd for cmd in stop_cmds))

            (config_home / "hooks.json").write_text("{invalid json with esra_hook.py")
            bad = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, bad.returncode)
            self.assertEqual("{invalid json with esra_hook.py", (config_home / "hooks.json").read_text())

            # 4. Symlink refusal during --repair
            (config_home / "hooks.json").write_text('{"esra-lifecycle": {"Stop": [{"type": "command", "command": "true"}]}}')
            target = root / "outside"
            target.write_text("keep")
            (config_home / "esra-runtime" / "bad-link").symlink_to(target)
            link_err = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, link_err.returncode)
            self.assertIn("symlink", link_err.stderr)
            self.assertEqual("keep", target.read_text())

    def test_project_and_explicit_data_dir_binding_and_shell_quoting(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            user_cfg = root / "user-agy-cfg"
            plugin_data = root / "plugin-data"
            env_data = root / "env-data"
            project = root / "project-isolated"
            for path in (home, user_cfg, plugin_data, env_data, project):
                path.mkdir()

            (user_cfg / "esra").mkdir()
            (user_cfg / "esra" / "joker-config.json").write_text(
                json.dumps({"mode": "tactical", "changed_scope_threshold": 1, "allow_network_joker": False})
            )
            install_env = _stripped_agy_env(home, user_cfg) | {
                "PLUGIN_DATA": str(plugin_data),
                "ESRA_DATA_DIR": str(env_data),
            }
            proj_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project), "--profile", "tactical"],
                env=install_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, proj_res.returncode, proj_res.stderr)

            proj_data = project / ".agents" / "esra"
            (proj_data / "joker-config.json").write_text(
                json.dumps({"mode": "tactical", "changed_scope_threshold": 2, "allow_network_joker": False})
            )
            proj_hooks = json.loads((project / ".agents" / "hooks.json").read_text())
            conv_id = "46a7bf1c-proj-iso-0001"
            for idx, file_path in enumerate(("src/one.py", "src/two.py")):
                _run_hook(
                    _command_for(proj_hooks, "PostToolUse"),
                    {
                        "hookEventName": "PostToolUse", "conversationId": conv_id, "cwd": str(project),
                        "stepIdx": idx + 1, "toolCall": {"id": f"e{idx}", "name": "edit_file", "args": {"Path": file_path}},
                        "result": "Edited.", "error": "",
                    },
                    install_env, project,
                )
                _run_hook(
                    _command_for(proj_hooks, "Stop"),
                    {"hookEventName": "Stop", "conversationId": conv_id, "cwd": str(project), "continuationActive": False},
                    install_env, project,
                )
                state = json.loads((proj_data / "joker" / f"{digest(('antigravity', conv_id))}.json").read_text())
                self.assertEqual(idx == 1, state["audit_used"])

            self.assertFalse((user_cfg / "esra" / "joker").exists())
            self.assertFalse((plugin_data / "joker").exists())
            self.assertFalse((env_data / "joker").exists())

            # Explicit --data-dir on observational install + upgrade to tactical with custom threshold
            explicit_data = root / "explicit-data"
            obs_explicit = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--data-dir", str(explicit_data)],
                env=install_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, obs_explicit.returncode, obs_explicit.stderr)
            obs_hooks = json.loads((user_cfg / "hooks.json").read_text())
            _run_hook(
                _command_for(obs_hooks, "SessionStart"),
                {"hookEventName": "SessionStart", "conversationId": "obs-exp-1", "cwd": str(project)},
                install_env, project,
            )
            _run_hook(
                _command_for(obs_hooks, "Stop"),
                {"hookEventName": "Stop", "conversationId": "obs-exp-1", "cwd": str(project)},
                install_env, project,
            )
            self.assertEqual(
                ["SessionStart", "Stop"],
                [json.loads(line)["event"] for line in (explicit_data / "events.jsonl").read_text().splitlines()],
            )
            self.assertFalse((user_cfg / "esra" / "events.jsonl").exists())

            # Shell metacharacters & spaces in --project and --data-dir without side effects
            tricky_proj = root / "proj $DOLLAR 'q' $(touch pwn1) `touch pwn2` dir"
            tricky_data = root / "data $VAR 's' $(touch pwn3) dir"
            tricky_proj.mkdir()
            tricky_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(tricky_proj),
                 "--data-dir", str(tricky_data), "--profile", "tactical"],
                env=_stripped_agy_env(home, user_cfg) | {"DOLLAR": "EXPANDED", "VAR": "EXPANDED"},
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, tricky_res.returncode, tricky_res.stderr)
            tricky_hooks = json.loads((tricky_proj / ".agents" / "hooks.json").read_text())
            run_env = _stripped_agy_env(home, user_cfg) | {"DOLLAR": "EXPANDED", "VAR": "EXPANDED"}
            start_out = _run_hook(
                _command_for(tricky_hooks, "SessionStart"),
                {"hookEventName": "SessionStart", "conversationId": "tricky-agy-1", "cwd": str(tricky_proj)},
                run_env, root,
            )
            self.assertEqual((0, ""), (start_out.returncode, start_out.stderr))
            self.assertIn("Joker may challenge", json.loads(start_out.stdout)["injectSteps"][0]["systemMessage"]["systemMessage"])
            for canary in ("pwn1", "pwn2", "pwn3"):
                self.assertFalse((root / canary).exists())
                self.assertFalse((tricky_proj / canary).exists())
            self.assertTrue((tricky_data / "joker" / f"{digest(('antigravity', 'tricky-agy-1'))}.json").is_file())

            # Handled tactical CLI error/malformed-JSON inputs emit neutral {} for Antigravity
            bad_json = subprocess.run(
                ["/bin/sh", "-c", _command_for(tricky_hooks, "PreInvocation")],
                cwd=root, env=run_env, input="{not json", text=True, capture_output=True, check=False,
            )
            self.assertEqual((0, "{}", ""), (bad_json.returncode, bad_json.stdout.strip(), bad_json.stderr))


if __name__ == "__main__":
    unittest.main()
