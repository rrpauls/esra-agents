import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from runtime.esra_controller import digest
from scripts.distribution_contract import validate_openai_hooks

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "adapters/openai"
SKILLS = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}


def _stripped_codex_env(home: Path, codex_home: Path) -> dict[str, str]:
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "CODEX_HOME": str(codex_home),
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


class OpenAICodexAdapterTests(unittest.TestCase):
    def test_adapter_metadata_and_hook_contracts(self):
        for filename in ("hooks.json", "hooks.tactical.json"):
            text = (ADAPTER / filename).read_text(encoding="utf-8")
            self.assertEqual([], validate_openai_hooks(filename, text), filename)
            parsed = json.loads(text)
            self.assertEqual(
                {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"},
                set(parsed["hooks"]),
            )
            self.assertLessEqual(parsed["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"], 3)
        self.assertIn("esra_hook.py", (ADAPTER / "hooks.json").read_text())
        tactical = json.loads((ADAPTER / "hooks.tactical.json").read_text())["hooks"]
        self.assertIn("esra_joker.py", tactical["SessionStart"][0]["hooks"][0]["command"])
        self.assertIn("--host openai --mode tactical", tactical["SessionStart"][0]["hooks"][0]["command"])
        self.assertIn("esra_hook.py", tactical["SessionEnd"][0]["hooks"][0]["command"])

        adapter = json.loads((ADAPTER / "adapter.json").read_text())
        self.assertEqual("openai", adapter["host"])
        self.assertTrue(adapter["native_lifecycle_hook"])
        self.assertEqual(3, adapter["max_session_end_timeout_sec"])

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

    def test_observational_hooks_with_codex_home_env(self):
        hooks = json.loads((ADAPTER / "hooks.json").read_text())["hooks"]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            codex_home = root / "custom-codex"
            project = root / "project"
            home.mkdir()
            codex_home.mkdir()
            project.mkdir()
            env = _stripped_codex_env(home, codex_home) | {"PLUGIN_ROOT": str(ROOT)}
            for event_name in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd"):
                payload = {
                    "hook_event_name": event_name,
                    "session_id": "raw-codex-session-1",
                    "cwd": str(project),
                    "prompt": "PRIVATE-CODEX-PROMPT",
                    "transcript_path": "/private/rollout.jsonl",
                    "tool_input": {"command": "SECRET-COMMAND"},
                    "tool_response": "PRIVATE-TOOL-OUTPUT",
                }
                res = _run_hook(hooks[event_name][0]["hooks"][0]["command"], payload, env, project)
                self.assertEqual((0, "", ""), (res.returncode, res.stdout, res.stderr))
            events_file = codex_home / "esra" / "events.jsonl"
            self.assertTrue(events_file.is_file())
            text = events_file.read_text()
            self.assertEqual(6, len(text.splitlines()))
            for secret in ("PRIVATE-CODEX-PROMPT", "raw-codex-session-1", "SECRET-COMMAND", "PRIVATE-TOOL-OUTPUT", "rollout"):
                self.assertNotIn(secret, text)

    def test_tactical_codex_payloads_bash_and_apply_patch(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            codex_home = root / "custom-codex"
            project = root / "project"
            home.mkdir()
            codex_home.mkdir()
            project.mkdir()
            env = _stripped_codex_env(home, codex_home)
            install = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, install.returncode, install.stderr)

            hooks = json.loads((codex_home / "hooks.json").read_text())["hooks"]
            session_id = "01a26f99-a2dc-7ec0-a55b-c5fd3bb0b1b9"

            # 1. SessionStart
            start = _run_hook(
                hooks["SessionStart"][0]["hooks"][0]["command"],
                {"hook_event_name": "SessionStart", "session_id": session_id, "cwd": str(project)},
                env, project,
            )
            self.assertEqual((0, ""), (start.returncode, start.stderr))
            self.assertEqual("SessionStart", json.loads(start.stdout)["hookSpecificOutput"]["hookEventName"])

            # 2. Read-only Bash reading JSON containing {"code":404,"error":"example"} must NOT count as failure
            for idx in range(4):
                cat_res = _run_hook(
                    hooks["PostToolUse"][0]["hooks"][0]["command"],
                    {
                        "hook_event_name": "PostToolUse",
                        "session_id": session_id,
                        "cwd": str(project),
                        "tool_name": "Bash",
                        "tool_use_id": f"call_cat_{idx}",
                        "tool_input": {"command": f"cat sample_{idx}.json"},
                        "tool_response": '{"code": 404, "error": "example", "idx": ' + str(idx) + '}',
                    },
                    env, project,
                )
                self.assertEqual((0, "", ""), (cat_res.returncode, cat_res.stdout, cat_res.stderr))

            state_file = codex_home / "esra" / "joker" / f"{digest(('openai', session_id))}.json"
            mid_state = json.loads(state_file.read_text())
            self.assertEqual(0, mid_state["consecutive_failures"])
            self.assertEqual(0, mid_state["steps_without_delta"])
            self.assertEqual(0, mid_state["joker_calls_used"])

            # 3. Failing Bash (unittest) x2 with timing jitter (0.001s vs 0.002s) -> R1 Local
            for idx, elapsed in enumerate(("0.001s", "0.002s"), 1):
                fail_res = _run_hook(
                    hooks["PostToolUse"][0]["hooks"][0]["command"],
                    {
                        "hook_event_name": "PostToolUse",
                        "session_id": session_id,
                        "cwd": str(project),
                        "tool_name": "Bash",
                        "tool_use_id": f"call_fail_{idx}",
                        "scope": "src/app.py",
                        "tool_input": {"command": "python3 test_fail.py"},
                        "tool_response": (
                            "F\n======================================================================\n"
                            "FAIL: test_x (__main__.T.test_x)\n"
                            "Traceback (most recent call last):\n"
                            "  File \"test_fail.py\", line 3, in test_x\n"
                            "AssertionError: 1 != 2\n\n"
                            f"Ran 1 test in {elapsed}\n\nFAILED (failures=1)\n"
                        ),
                    },
                    env, project,
                )
                if idx == 1:
                    self.assertEqual("", fail_res.stdout)
                else:
                    out = json.loads(fail_res.stdout)
                    self.assertEqual("PostToolUse", out["hookSpecificOutput"]["hookEventName"])
                    self.assertIn("R1 Local", out["hookSpecificOutput"]["additionalContext"])

            # 4. PreToolUse apply_patch targeting locked scope -> PreToolUse lock_nudge
            patch_cmd = "*** Begin Patch\n*** Update File: src/app.py\n@@\n-return 1\n+return 2\n*** End Patch"
            pre_patch = _run_hook(
                hooks["PreToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": session_id,
                    "cwd": str(project),
                    "tool_name": "apply_patch",
                    "tool_use_id": "patch_pre_1",
                    "tool_input": {"command": patch_cmd},
                },
                env, project,
            )
            pre_out = json.loads(pre_patch.stdout)
            self.assertEqual("PreToolUse", pre_out["hookSpecificOutput"]["hookEventName"])
            self.assertIn("is active", pre_out["systemMessage"])

            # 5. PostToolUse apply_patch touching UI file -> neutral pre_done_audit PASS (silent Stop)
            ui_patch = "*** Begin Patch\n*** Update File: src/view.css\n@@\n+body { color: red; }\n*** End Patch"
            _run_hook(
                hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": session_id,
                    "cwd": str(project),
                    "tool_name": "apply_patch",
                    "tool_use_id": "patch_post_ui",
                    "tool_input": {"command": ui_patch},
                    "tool_response": "Exit code: 0\nWall time: 0 seconds\nOutput:\nSuccess. Updated the following files:\nM src/view.css\n",
                },
                env, project,
            )
            neutral_stop = _run_hook(
                hooks["Stop"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "Stop",
                    "session_id": session_id,
                    "cwd": str(project),
                    "stop_hook_active": False,
                },
                env, project,
            )
            self.assertEqual((0, "", ""), (neutral_stop.returncode, neutral_stop.stdout, neutral_stop.stderr))
            final_state = json.loads(state_file.read_text())
            self.assertTrue(final_state["ui_touched"])
            self.assertTrue(final_state["audit_used"])
            self.assertEqual("PASS", final_state["last_verdict"])
            self.assertEqual(2, final_state["joker_calls_used"])

            # 6. Fresh session with failed_check + UI apply_patch -> Stop blocks once, then stop_hook_active avoids loop
            audit_session = "01a26f99-a2dc-7ec0-a55b-c5fd3bb0b1c0"
            _run_hook(
                hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": audit_session,
                    "cwd": str(project),
                    "tool_name": "Bash",
                    "tool_use_id": "check_fail_1",
                    "check_passed": False,
                    "error": "check failed in fixture",
                },
                env, project,
            )
            _run_hook(
                hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": audit_session,
                    "cwd": str(project),
                    "tool_name": "apply_patch",
                    "tool_use_id": "audit_patch_ui",
                    "tool_input": {"command": ui_patch},
                    "tool_response": "Exit code: 0\nWall time: 0 seconds\nOutput:\nSuccess. Updated the following files:\nM src/view.css\n",
                },
                env, project,
            )
            stop_res = _run_hook(
                hooks["Stop"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "Stop",
                    "session_id": audit_session,
                    "cwd": str(project),
                    "stop_hook_active": False,
                },
                env, project,
            )
            stop_out = json.loads(stop_res.stdout)
            self.assertEqual("block", stop_out["decision"])
            self.assertIn("R1 Local", stop_out["reason"])
            self.assertNotIn("hookSpecificOutput", stop_out)

            # Privacy check
            persisted = state_file.read_text()
            for private in (session_id, "AssertionError", "src/app.py", "src/view.css"):
                self.assertNotIn(private, persisted)

    def test_installer_fresh_project_repair_foreign_merge_and_symlinks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            codex_home = root / "codex-home"
            project = root / "proj"
            home.mkdir()
            codex_home.mkdir()
            project.mkdir()
            env = _stripped_codex_env(home, codex_home)

            # 1. Project tactical install
            proj_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project), "--profile", "tactical"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, proj_res.returncode, proj_res.stderr)
            self.assertTrue((project / ".codex/hooks.json").is_file())
            self.assertTrue((project / ".codex/esra-runtime/esra_joker.py").is_file())
            self.assertTrue((project / ".codex/esra/joker-config.json").is_file())
            for skill in SKILLS:
                self.assertTrue((project / ".agents/skills" / skill / "SKILL.md").is_file())

            # Reinstall without --repair must refuse
            refuse = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project)],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, refuse.returncode)

            # 2. User install + dirty repair + preservation
            user_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, user_res.returncode, user_res.stderr)
            custom_skill = codex_home / "skills" / "custom-user-skill"
            custom_skill.mkdir(parents=True)
            (custom_skill / "SKILL.md").write_text("# Keep\n")
            data_dir = codex_home / "esra"
            (data_dir / "joker").mkdir(parents=True)
            custom_cfg = b'{"mode": "tactical", "changed_scope_threshold": 6, "allow_network_joker": false}\n'
            (data_dir / "joker-config.json").write_bytes(custom_cfg)
            (data_dir / "events.jsonl").write_text('{"kind":"lifecycle"}\n')
            sample_state = data_dir / "joker" / ("b" * 64 + ".json")
            sample_state.write_text('{"schema_version":1}\n')

            shutil.rmtree(codex_home / "skills" / "esra-joker")
            (codex_home / "esra-runtime" / "esra_hook.py").unlink()
            (codex_home / "hooks.json").write_bytes(b"")
            (codex_home / "hooks.json").chmod(0o644)

            repaired = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, repaired.returncode, repaired.stderr)
            self.assertTrue((codex_home / "esra-runtime" / "esra_hook.py").is_file())
            for skill in SKILLS:
                self.assertTrue((codex_home / "skills" / skill / "SKILL.md").is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())
            self.assertEqual(custom_cfg, (data_dir / "joker-config.json").read_bytes())
            self.assertEqual('{"kind":"lifecycle"}\n', (data_dir / "events.jsonl").read_text())
            self.assertEqual('{"schema_version":1}\n', sample_state.read_text())
            if os.name != "nt":
                self.assertEqual(0o600, stat.S_IMODE((codex_home / "hooks.json").stat().st_mode))
                self.assertEqual(0o700, stat.S_IMODE((codex_home / "esra-runtime").stat().st_mode))

            # 3. Foreign hook merge preserving disableAllHooks=true & malformed JSON refusal
            mixed = {
                "disableAllHooks": True,
                "hooks": {
                    "PreCompact": [{"hooks": [{"type": "command", "command": "true", "timeout": 3}]}],
                    "Stop": [{"hooks": [{"type": "command", "command": "python3 /old/esra_hook.py --host openai", "timeout": 5}]}],
                },
            }
            (codex_home / "hooks.json").write_text(json.dumps(mixed))
            merged = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "observational", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, merged.returncode, merged.stderr)
            merged_json = json.loads((codex_home / "hooks.json").read_text())
            self.assertTrue(merged_json["disableAllHooks"])
            self.assertEqual("true", merged_json["hooks"]["PreCompact"][0]["hooks"][0]["command"])
            self.assertIn("disableAllHooks=true", merged.stderr)

            (codex_home / "hooks.json").write_text("{invalid json with esra_hook.py")
            bad = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, bad.returncode)
            self.assertEqual("{invalid json with esra_hook.py", (codex_home / "hooks.json").read_text())

            # 4. Symlink refusal during --repair
            (codex_home / "hooks.json").write_text('{"hooks": {}}')
            target = root / "outside"
            target.write_text("keep")
            (codex_home / "esra-runtime" / "bad-link").symlink_to(target)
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
            user_codex = root / "user-codex"
            plugin_data = root / "plugin-data"
            env_data = root / "env-data"
            project = root / "project-isolated"
            for path in (home, user_codex, plugin_data, env_data, project):
                path.mkdir()

            # Plant competing user config (threshold=1) that must NOT be used by --project hooks.
            (user_codex / "esra").mkdir()
            (user_codex / "esra" / "joker-config.json").write_text(
                json.dumps({"mode": "tactical", "changed_scope_threshold": 1, "allow_network_joker": False})
            )

            install_env = _stripped_codex_env(home, user_codex) | {
                "PLUGIN_DATA": str(plugin_data),
                "ESRA_DATA_DIR": str(env_data),
            }
            proj_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project), "--profile", "tactical"],
                env=install_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, proj_res.returncode, proj_res.stderr)

            # Customize project threshold=2 and run installed hooks under competing CODEX_HOME/PLUGIN_DATA/ESRA_DATA_DIR.
            proj_data = project / ".codex" / "esra"
            (proj_data / "joker-config.json").write_text(
                json.dumps({"mode": "tactical", "changed_scope_threshold": 2, "allow_network_joker": False})
            )
            proj_hooks = json.loads((project / ".codex" / "hooks.json").read_text())["hooks"]
            session_id = "01a26f99-proj-isolation-0001"
            patch_1 = "*** Begin Patch\n*** Update File: src/one.py\n@@\n+x = 1\n*** End Patch"
            patch_2 = "*** Begin Patch\n*** Update File: src/two.py\n@@\n+y = 2\n*** End Patch"

            _run_hook(
                proj_hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse", "session_id": session_id, "cwd": str(project),
                    "tool_name": "apply_patch", "tool_use_id": "p1", "tool_input": {"command": patch_1},
                    "tool_response": "Exit code: 0\nSuccess.\n",
                },
                install_env, project,
            )
            stop_1 = _run_hook(
                proj_hooks["Stop"][0]["hooks"][0]["command"],
                {"hook_event_name": "Stop", "session_id": session_id, "cwd": str(project), "stop_hook_active": False},
                install_env, project,
            )
            self.assertEqual((0, ""), (stop_1.returncode, stop_1.stdout))
            state_file = proj_data / "joker" / f"{digest(('openai', session_id))}.json"
            self.assertFalse(json.loads(state_file.read_text())["audit_used"])

            _run_hook(
                proj_hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse", "session_id": session_id, "cwd": str(project),
                    "tool_name": "apply_patch", "tool_use_id": "p2", "tool_input": {"command": patch_2},
                    "tool_response": "Exit code: 0\nSuccess.\n",
                },
                install_env, project,
            )
            stop_2 = _run_hook(
                proj_hooks["Stop"][0]["hooks"][0]["command"],
                {"hook_event_name": "Stop", "session_id": session_id, "cwd": str(project), "stop_hook_active": False},
                install_env, project,
            )
            self.assertEqual(0, stop_2.returncode)
            self.assertTrue(json.loads(state_file.read_text())["audit_used"])
            _run_hook(
                proj_hooks["SessionEnd"][0]["hooks"][0]["command"],
                {"hook_event_name": "SessionEnd", "session_id": session_id, "cwd": str(project)},
                install_env, project,
            )
            self.assertTrue((proj_data / "events.jsonl").is_file())
            self.assertFalse((user_codex / "esra" / "joker").exists())
            self.assertFalse((plugin_data / "joker").exists())
            self.assertFalse((env_data / "joker").exists())

            # Explicit --data-dir on observational install + SessionEnd & upgrade to tactical with custom threshold.
            explicit_data = root / "explicit-data"
            obs_explicit = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--data-dir", str(explicit_data)],
                env=install_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, obs_explicit.returncode, obs_explicit.stderr)
            obs_hooks = json.loads((user_codex / "hooks.json").read_text())["hooks"]
            _run_hook(
                obs_hooks["SessionStart"][0]["hooks"][0]["command"],
                {"hook_event_name": "SessionStart", "session_id": "obs-explicit-1", "cwd": str(project)},
                install_env, project,
            )
            _run_hook(
                obs_hooks["SessionEnd"][0]["hooks"][0]["command"],
                {"hook_event_name": "SessionEnd", "session_id": "obs-explicit-1", "cwd": str(project)},
                install_env, project,
            )
            obs_events = [json.loads(line)["event"] for line in (explicit_data / "events.jsonl").read_text().splitlines()]
            self.assertEqual(["SessionStart", "SessionEnd"], obs_events)
            self.assertFalse((user_codex / "esra" / "events.jsonl").exists())
            self.assertFalse((plugin_data / "events.jsonl").exists())
            self.assertFalse((env_data / "events.jsonl").exists())

            tac_explicit = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical",
                 "--data-dir", str(explicit_data), "--repair"],
                env=install_env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, tac_explicit.returncode, tac_explicit.stderr)
            (explicit_data / "joker-config.json").write_text(
                json.dumps({"mode": "tactical", "changed_scope_threshold": 1, "allow_network_joker": False})
            )
            tac_hooks = json.loads((user_codex / "hooks.json").read_text())["hooks"]
            tac_sid = "tac-explicit-1"
            _run_hook(
                tac_hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse", "session_id": tac_sid, "cwd": str(project),
                    "tool_name": "apply_patch", "tool_use_id": "t1", "tool_input": {"command": patch_1},
                    "tool_response": "Exit code: 0\nSuccess.\n",
                },
                install_env, project,
            )
            _run_hook(
                tac_hooks["Stop"][0]["hooks"][0]["command"],
                {"hook_event_name": "Stop", "session_id": tac_sid, "cwd": str(project), "stop_hook_active": False},
                install_env, project,
            )
            tac_state = explicit_data / "joker" / f"{digest(('openai', tac_sid))}.json"
            self.assertTrue(json.loads(tac_state.read_text())["audit_used"])

            # Shell metacharacters & spaces in --project and --data-dir must be safely quoted (no expansion/side effects).
            tricky_proj = root / "proj $DOLLAR 'q' $(touch pwn1) `touch pwn2` dir"
            tricky_data = root / "data $VAR 's' $(touch pwn3) dir"
            tricky_proj.mkdir()
            tricky_res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(tricky_proj),
                 "--data-dir", str(tricky_data), "--profile", "tactical"],
                env=_stripped_codex_env(home, user_codex) | {"DOLLAR": "EXPANDED", "VAR": "EXPANDED"},
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, tricky_res.returncode, tricky_res.stderr)
            tricky_hooks = json.loads((tricky_proj / ".codex" / "hooks.json").read_text())["hooks"]
            run_env = _stripped_codex_env(home, user_codex) | {"DOLLAR": "EXPANDED", "VAR": "EXPANDED"}
            start_out = _run_hook(
                tricky_hooks["SessionStart"][0]["hooks"][0]["command"],
                {"hook_event_name": "SessionStart", "session_id": "tricky-1", "cwd": str(tricky_proj)},
                run_env, root,
            )
            self.assertEqual((0, ""), (start_out.returncode, start_out.stderr))
            self.assertEqual("SessionStart", json.loads(start_out.stdout)["hookSpecificOutput"]["hookEventName"])
            end_out = _run_hook(
                tricky_hooks["SessionEnd"][0]["hooks"][0]["command"],
                {"hook_event_name": "SessionEnd", "session_id": "tricky-1", "cwd": str(tricky_proj)},
                run_env, root,
            )
            self.assertEqual((0, "", ""), (end_out.returncode, end_out.stdout, end_out.stderr))
            for canary in ("pwn1", "pwn2", "pwn3"):
                self.assertFalse((root / canary).exists(), f"shell expansion created {canary}")
                self.assertFalse((tricky_proj / canary).exists(), f"shell expansion created {canary}")
            self.assertTrue((tricky_data / "joker" / f"{digest(('openai', 'tricky-1'))}.json").is_file())
            self.assertTrue((tricky_data / "events.jsonl").is_file())


if __name__ == "__main__":
    unittest.main()
