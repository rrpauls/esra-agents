import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from runtime.esra_controller import digest
from scripts.distribution_contract import validate_minimax_hooks

ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "adapters/minimax-code"
SKILLS = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}


def _stripped_mcode_env(home: Path, hooks_dir: Path, data_dir: Path, project_dir: Path) -> dict[str, str]:
    """Simulate mcode's fixed environment allowlist with zero inherited shell vars."""
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "MINIMAX_HOOKS_DIR": str(hooks_dir),
        "MINIMAX_HOOKS_DATA": str(data_dir),
        "MINIMAX_PROJECT_DIR": str(project_dir),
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


class MiniMaxAdapterTests(unittest.TestCase):
    def test_adapter_metadata_and_hook_contracts(self):
        for filename in ("hooks.json", "hooks.tactical.json"):
            text = (ADAPTER / filename).read_text(encoding="utf-8")
            self.assertEqual([], validate_minimax_hooks(filename, text), filename)
            parsed = json.loads(text)
            self.assertTrue(parsed["enabled"])
            self.assertEqual(
                {"SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"},
                set(parsed["hooks"]),
            )
            self.assertNotIn("PostToolUseFailure", parsed["hooks"])
            for groups in parsed["hooks"].values():
                for group in groups:
                    for handler in group["hooks"]:
                        self.assertLessEqual(handler["timeout"], 10)
                        self.assertEqual(8, handler["timeout"])
        self.assertIn("esra_hook.py", (ADAPTER / "hooks.json").read_text())
        tactical_cmd = json.loads((ADAPTER / "hooks.tactical.json").read_text())["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("esra_joker.py", tactical_cmd)
        self.assertIn("hook --host minimax --mode tactical", tactical_cmd)

        adapter = json.loads((ADAPTER / "adapter.json").read_text())
        self.assertEqual("minimax", adapter["host"])
        self.assertTrue(adapter["native_lifecycle_hook"])
        self.assertEqual(10, adapter["max_hook_timeout_sec"])

        example = json.loads((ADAPTER / "joker-config.example.json").read_text())
        self.assertEqual(
            {
                "mode": "tactical",
                "auto_enable_models": ["minimax-m3", "minimax-m3.1-flash", "gpt-6-luna"],
                "allow_network_joker": False,
                "sidecar_timeout_sec": 7,
                "max_joker_calls": 2,
                "changed_scope_threshold": 4,
            },
            example,
        )

    def test_tactical_lifecycle_with_stripped_mcode_env(self):
        hooks = json.loads((ADAPTER / "hooks.tactical.json").read_text())["hooks"]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            project = root / "project"
            data_dir = root / "hooks-data"
            home.mkdir()
            project.mkdir()
            data_dir.mkdir()
            (data_dir / "joker-config.json").write_bytes((ADAPTER / "joker-config.example.json").read_bytes())
            env = _stripped_mcode_env(home, ROOT, data_dir, project)
            session_id = "raw-mcode-session-42"

            # 1. SessionStart -> hookSpecificOutput.additionalContext
            start = _run_hook(
                hooks["SessionStart"][0]["hooks"][0]["command"],
                {"hook_event_name": "SessionStart", "session_id": session_id, "cwd": str(project)},
                env,
                project,
            )
            self.assertEqual((0, ""), (start.returncode, start.stderr))
            start_out = json.loads(start.stdout)
            self.assertEqual("SessionStart", start_out["hookSpecificOutput"]["hookEventName"])
            self.assertIn("Joker", start_out["hookSpecificOutput"]["additionalContext"])

            # UserPromptSubmit -> silent (never persists prompt)
            prompt = _run_hook(
                hooks["UserPromptSubmit"][0]["hooks"][0]["command"],
                {"hook_event_name": "UserPromptSubmit", "session_id": session_id, "cwd": str(project),
                 "prompt": "PRIVATE-USER-PROMPT"},
                env,
                project,
            )
            self.assertEqual((0, "", ""), (prompt.returncode, prompt.stdout, prompt.stderr))

            # 2. PostToolUse (same error x2) -> R1 stall challenge in additionalContext
            fail_payload = {
                "hook_event_name": "PostToolUse",
                "session_id": session_id,
                "cwd": str(project),
                "tool_name": "bash",
                "tool_input": {"file_path": "src/app.py"},
                "tool_response": {"exit_code": 1, "error": "assertion failed in unit check"},
                "error_class": "test",
            }
            first_fail = _run_hook(hooks["PostToolUse"][0]["hooks"][0]["command"], fail_payload, env, project)
            self.assertEqual((0, "", ""), (first_fail.returncode, first_fail.stdout, first_fail.stderr))
            second_fail = _run_hook(hooks["PostToolUse"][0]["hooks"][0]["command"], fail_payload, env, project)
            self.assertEqual((0, ""), (second_fail.returncode, second_fail.stderr))
            stall_out = json.loads(second_fail.stdout)
            self.assertEqual("PostToolUse", stall_out["hookSpecificOutput"]["hookEventName"])
            self.assertIn("R1 Local", stall_out["hookSpecificOutput"]["additionalContext"])

            state_file = data_dir / "joker" / f"{digest(('minimax', session_id))}.json"
            state = json.loads(state_file.read_text())
            locked_zone = state["exclusion_register"][0]["zone_id"]

            # 3. PreToolUse (edit attempt matching locked zone) -> nudge referencing locked zone
            pre_tool = _run_hook(
                hooks["PreToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PreToolUse",
                    "session_id": session_id,
                    "cwd": str(project),
                    "tool_name": "edit",
                    "tool_input": {"file_path": "src/app.py"},
                },
                env,
                project,
            )
            self.assertEqual((0, ""), (pre_tool.returncode, pre_tool.stderr))
            pre_out = json.loads(pre_tool.stdout)
            self.assertIn(locked_zone[:19], pre_out["systemMessage"])
            self.assertIn("R2 Structural", pre_out["systemMessage"])

            # Edit a UI file (setting ui_touched), then fail a verification check before Stop.
            ui_edit = _run_hook(
                hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": session_id,
                    "cwd": str(project),
                    "tool_name": "edit",
                    "tool_input": {"file_path": "src/view.css"},
                },
                env,
                project,
            )
            self.assertEqual((0, "", ""), (ui_edit.returncode, ui_edit.stdout, ui_edit.stderr))

            ui_fail = _run_hook(
                hooks["PostToolUse"][0]["hooks"][0]["command"],
                {
                    "hook_event_name": "PostToolUse",
                    "session_id": session_id,
                    "cwd": str(project),
                    "tool_name": "bash",
                    "check_passed": False,
                    "error_class": "check",
                },
                env,
                project,
            )
            self.assertEqual((0, "", ""), (ui_fail.returncode, ui_fail.stdout, ui_fail.stderr))

            # 4. Stop (with ui_touched) -> TUI systemMessage challenge, respecting MAX_JOKER_CALLS = 2
            stop = _run_hook(
                hooks["Stop"][0]["hooks"][0]["command"],
                {"hook_event_name": "Stop", "session_id": session_id, "cwd": str(project)},
                env,
                project,
            )
            self.assertEqual((0, ""), (stop.returncode, stop.stderr))
            stop_out = json.loads(stop.stdout)
            self.assertIn("Joker budget exhausted", stop_out["systemMessage"])
            self.assertIn("R3 Meta", stop_out["systemMessage"])

            final_state = json.loads(state_file.read_text())
            self.assertEqual(2, final_state["joker_calls_used"])
            self.assertTrue(final_state["ui_touched"])
            self.assertTrue(final_state["terminal"])

            # Replayed Stop must stay within MAX_JOKER_CALLS = 2.
            replay = _run_hook(
                hooks["Stop"][0]["hooks"][0]["command"],
                {"hook_event_name": "Stop", "session_id": session_id, "cwd": str(project)},
                env,
                project,
            )
            self.assertEqual((0, "", ""), (replay.returncode, replay.stdout, replay.stderr))
            self.assertEqual(2, json.loads(state_file.read_text())["joker_calls_used"])

            persisted = state_file.read_text()
            for private in ("PRIVATE-USER-PROMPT", session_id, "src/app.py", "src/view.css"):
                self.assertNotIn(private, persisted)

    def test_observational_hook_with_stripped_mcode_env(self):
        hooks = json.loads((ADAPTER / "hooks.json").read_text())["hooks"]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home, project, data_dir = root / "home", root / "project", root / "hooks-data"
            home.mkdir()
            project.mkdir()
            data_dir.mkdir()
            env = _stripped_mcode_env(home, ROOT, data_dir, project)
            for event_name in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"):
                payload = {
                    "hook_event_name": event_name,
                    "session_id": "RAW-MCODE-SESSION",
                    "cwd": str(project),
                    "prompt": "PRIVATE-PROMPT-BODY",
                    "transcript_path": "/private/transcript.jsonl",
                    "tool_input": {"secret": "SECRET-TOKEN"},
                    "tool_response": {"output": "PRIVATE-TOOL-OUTPUT"},
                }
                result = _run_hook(hooks[event_name][0]["hooks"][0]["command"], payload, env, project)
                self.assertEqual((0, "", ""), (result.returncode, result.stdout, result.stderr))
            events_text = (data_dir / "events.jsonl").read_text()
            records = [json.loads(line) for line in events_text.splitlines()]
            self.assertEqual(5, len(records))
            self.assertTrue(all(record["host"] == "minimax" for record in records))
            for private in ("PRIVATE-PROMPT-BODY", "RAW-MCODE-SESSION", "SECRET-TOKEN", "PRIVATE-TOOL-OUTPUT", "transcript"):
                self.assertNotIn(private, events_text)

    def test_installer_project_tactical_and_user_observational(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            project = root / "proj"
            home = root / "home"
            data_dir = root / "mcode-data"
            project.mkdir()
            home.mkdir()
            data_dir.mkdir()

            # --project --profile tactical
            res_proj = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project), "--profile", "tactical"],
                env={"PATH": os.environ["PATH"], "HOME": str(home), "MINIMAX_HOOKS_DATA": str(data_dir)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(0, res_proj.returncode, res_proj.stderr)
            proj_minimax = project / ".minimax"
            self.assertTrue((proj_minimax / "hooks.json").is_file())
            self.assertTrue((proj_minimax / "esra-runtime/esra_joker.py").is_file())
            self.assertTrue((data_dir / "joker-config.json").is_file())
            for skill in SKILLS:
                self.assertTrue((project / ".agents/skills" / skill / "SKILL.md").is_file())
            installed_hooks = json.loads((proj_minimax / "hooks.json").read_text())
            cmd = installed_hooks["hooks"]["SessionStart"][0]["hooks"][0]["command"]
            self.assertIn("/esra-runtime/esra_joker.py", cmd)
            self.assertIn("MINIMAX_HOOKS_DIR", cmd)
            if os.name != "nt":
                self.assertEqual(0o700, stat.S_IMODE(proj_minimax.stat().st_mode))
                self.assertEqual(0o600, stat.S_IMODE((proj_minimax / "hooks.json").stat().st_mode))
                self.assertEqual(0o600, stat.S_IMODE((data_dir / "joker-config.json").stat().st_mode))

            # Execute installed tactical hook via stripped mcode env
            hook_run = _run_hook(
                cmd,
                {"hook_event_name": "SessionStart", "session_id": "installed-sess", "cwd": str(project)},
                _stripped_mcode_env(home, proj_minimax, data_dir, project),
                project,
            )
            self.assertEqual((0, ""), (hook_run.returncode, hook_run.stderr))
            self.assertEqual("SessionStart", json.loads(hook_run.stdout)["hookSpecificOutput"]["hookEventName"])

            # Refuse overwrite on reinstall
            reinstall = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project)],
                env={"PATH": os.environ["PATH"], "HOME": str(home)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(0, reinstall.returncode)

            # --user (default observational)
            user_data = root / "user-data"
            user_data.mkdir()
            res_user = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user"],
                env={"PATH": os.environ["PATH"], "HOME": str(home)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(0, res_user.returncode, res_user.stderr)
            user_minimax = home / ".minimax"
            self.assertTrue((user_minimax / "hooks.json").is_file())
            self.assertTrue((user_minimax / "esra-runtime/esra_hook.py").is_file())
            self.assertFalse((user_minimax / "esra/joker-config.json").exists())
            for skill in SKILLS:
                self.assertTrue((user_minimax / "skills" / skill / "SKILL.md").is_file())
            user_cmd = json.loads((user_minimax / "hooks.json").read_text())["hooks"]["Stop"][0]["hooks"][0]["command"]
            self.assertIn("/esra-runtime/esra_hook.py", user_cmd)
            obs_run = _run_hook(
                user_cmd,
                {"hook_event_name": "Stop", "session_id": "user-sess", "cwd": str(project)},
                _stripped_mcode_env(home, user_minimax, user_data, project),
                project,
            )
            self.assertEqual((0, "", ""), (obs_run.returncode, obs_run.stdout, obs_run.stderr))
            self.assertTrue((user_data / "events.jsonl").is_file())

    def test_installer_preserves_existing_json_destinations(self):
        for filename in ("hooks.json", "joker-config.json"):
            for kind in ("file", "symlink", "dangling"):
                with self.subTest(filename=filename, kind=kind), tempfile.TemporaryDirectory() as temp:
                    root = Path(temp)
                    project = root / "project"
                    hooks_dir = project / ".minimax"
                    data_dir = hooks_dir / "esra"
                    data_dir.mkdir(parents=True)
                    destination = (hooks_dir if filename == "hooks.json" else data_dir) / filename
                    target = root / "external"
                    original = b'{"sentinel": true}\n'
                    if kind == "file":
                        destination.write_bytes(original)
                        destination.chmod(0o644)
                    else:
                        if kind == "symlink":
                            target.write_bytes(original)
                        destination.symlink_to(target)

                    result = subprocess.run(
                        ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(project), "--profile", "tactical"],
                        env={"PATH": os.environ["PATH"], "HOME": str(root)},
                        capture_output=True, text=True, check=False,
                    )

                    if kind == "file":
                        if filename == "hooks.json":
                            self.assertNotEqual(0, result.returncode)
                        else:
                            self.assertEqual(0, result.returncode, result.stderr)
                        self.assertEqual(original, destination.read_bytes())
                        self.assertEqual(0o644, stat.S_IMODE(destination.stat().st_mode))
                    else:
                        self.assertNotEqual(0, result.returncode)
                        self.assertEqual(target, destination.readlink())
                        if kind == "symlink":
                            self.assertEqual(original, target.read_bytes())
                        else:
                            self.assertFalse(target.exists())

    def test_installer_refuses_symlinks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            real_proj = root / "real-proj"
            real_proj.mkdir()
            link_proj = root / "link-proj"
            link_proj.symlink_to(real_proj, target_is_directory=True)
            res = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--project", str(link_proj)],
                env={"PATH": os.environ["PATH"], "HOME": str(root)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(0, res.returncode)
            self.assertIn("symlinked", res.stderr)

            # Also refuse symlinked source tree
            pkg = root / "pkg"
            shutil.copytree(ADAPTER, pkg / "adapters/minimax-code")
            shutil.copytree(ROOT / "runtime", pkg / "runtime", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            shutil.copytree(ROOT / "skills", pkg / "skills")
            shutil.copyfile(ROOT / "VERSION", pkg / "VERSION")
            (pkg / "runtime/evil-link").symlink_to("/etc/passwd")
            clean_proj = root / "clean-proj"
            clean_proj.mkdir()
            res_src = subprocess.run(
                ["/bin/sh", str(pkg / "adapters/minimax-code/install.sh"), "--project", str(clean_proj)],
                env={"PATH": os.environ["PATH"], "HOME": str(root)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(0, res_src.returncode)
            self.assertIn("symlink", res_src.stderr)

    def test_installer_repair_recovery_preserves_state_and_foreign_hooks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            home.mkdir()
            v2_dir = home / ".minimax" / "v2"
            v2_dir.mkdir(parents=True)

            # 1. Fresh --user observational install
            env = {"PATH": os.environ["PATH"], "HOME": str(home)}
            fresh = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, fresh.returncode, fresh.stderr)

            user_minimax = home / ".minimax"
            # Plant custom non-ESRA skill, state files, custom joker-config.json, and dirty corruption
            custom_skill = user_minimax / "skills" / "custom-user-skill"
            custom_skill.mkdir(parents=True)
            (custom_skill / "SKILL.md").write_text("# Keep Me\n")

            v2_data = user_minimax / "v2" / "hook-data" / "user"
            (v2_data / "joker").mkdir(parents=True)
            custom_cfg = b'{"mode": "tactical", "changed_scope_threshold": 6, "allow_network_joker": false}\n'
            (v2_data / "joker-config.json").write_bytes(custom_cfg)
            (v2_data / "joker-config.json").chmod(0o600)
            (v2_data / "events.jsonl").write_text('{"kind":"lifecycle"}\n')
            sample_state = v2_data / "joker" / ("a" * 64 + ".json")
            sample_state.write_text('{"schema_version":1}\n')

            # Corrupt ESRA state: remove 2 skills, remove esra_joker.py, drift hooks.json permissions & truncate
            shutil.rmtree(user_minimax / "skills" / "esra-joker")
            shutil.rmtree(user_minimax / "skills" / "esra-crisis")
            (user_minimax / "esra-runtime" / "esra_joker.py").unlink()
            (user_minimax / "hooks.json").write_bytes(b"")
            (user_minimax / "hooks.json").chmod(0o644)

            # Reinstall without --repair must still refuse
            no_repair = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, no_repair.returncode)

            # Repair & switch to tactical (detects v2 data dir automatically)
            repaired = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, repaired.returncode, repaired.stderr)
            self.assertTrue((user_minimax / "esra-runtime" / "esra_joker.py").is_file())
            for skill in SKILLS:
                self.assertTrue((user_minimax / "skills" / skill / "SKILL.md").is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())
            self.assertEqual(custom_cfg, (v2_data / "joker-config.json").read_bytes())
            self.assertEqual('{"kind":"lifecycle"}\n', (v2_data / "events.jsonl").read_text())
            self.assertEqual('{"schema_version":1}\n', sample_state.read_text())
            hooks_data = json.loads((user_minimax / "hooks.json").read_text())
            self.assertIn("esra_joker.py", hooks_data["hooks"]["Stop"][0]["hooks"][0]["command"])
            if os.name != "nt":
                self.assertEqual(0o600, stat.S_IMODE((user_minimax / "hooks.json").stat().st_mode))
                self.assertEqual(0o700, stat.S_IMODE((user_minimax / "esra-runtime").stat().st_mode))

            # 2. Repair preserves foreign hooks in hooks.json and switches profile back to observational
            hooks_data["hooks"]["PreToolUse"].insert(0, {
                "matcher": "edit",
                "hooks": [{"type": "command", "name": "Foreign guard", "command": "echo ok", "timeout": 5}],
            })
            hooks_data["hooks"]["PreCompact"] = [{
                "hooks": [{"type": "command", "name": "Foreign compact", "command": "true", "timeout": 3}],
            }]
            (user_minimax / "hooks.json").write_text(json.dumps(hooks_data))
            merged_repair = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "observational", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, merged_repair.returncode, merged_repair.stderr)
            merged_hooks = json.loads((user_minimax / "hooks.json").read_text())
            self.assertEqual("Foreign compact", merged_hooks["hooks"]["PreCompact"][0]["hooks"][0]["name"])
            self.assertEqual("Foreign guard", merged_hooks["hooks"]["PreToolUse"][0]["hooks"][0]["name"])
            self.assertEqual(
                "ESRA observational lifecycle (PreToolUse)",
                merged_hooks["hooks"]["PreToolUse"][1]["hooks"][0]["name"],
            )

            # 3. Repair refuses invalid non-ESRA hooks.json and refuses symlinks inside runtime
            (user_minimax / "hooks.json").write_text("{corrupt non-esra json")
            bad_json = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, bad_json.returncode)
            self.assertEqual("{corrupt non-esra json", (user_minimax / "hooks.json").read_text())

            (user_minimax / "hooks.json").write_text('{"enabled": true, "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "esra_hook.py"}]}]}}')
            evil_target = root / "do-not-touch"
            evil_target.write_text("secret")
            (user_minimax / "esra-runtime" / "sneaky").symlink_to(evil_target)
            bad_link = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, bad_link.returncode)
            self.assertIn("symlink", bad_link.stderr)
            self.assertEqual("secret", evil_target.read_text())

    def test_real_mcode_ptc_and_bash_payload_shapes(self):
        hooks = json.loads((ADAPTER / "hooks.tactical.json").read_text())["hooks"]
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home, project, data_dir = root / "home", root / "project", root / "v2" / "hook-data" / "user"
            home.mkdir()
            project.mkdir()
            data_dir.mkdir(parents=True)
            (home / ".minimax" / "esra").mkdir(parents=True)
            (home / ".minimax" / "esra" / "joker-config.json").write_bytes((ADAPTER / "joker-config.example.json").read_bytes())
            env = _stripped_mcode_env(home, ROOT, data_dir, project)
            session_id = "mvs_live_ptc_shape_1"

            # Healthy exploration via child bash + parent run_code wrapper (x4)
            for idx in range(4):
                child_id = f"child-read-{idx}"
                res_child = _run_hook(
                    hooks["PostToolUse"][0]["hooks"][0]["command"],
                    {
                        "hook_event_name": "PostToolUse",
                        "session_id": session_id,
                        "cwd": str(project),
                        "tool_name": "bash",
                        "tool_use_id": child_id,
                        "tool_input": {"command": f"cat file_{idx}.py"},
                        "tool_response": {
                            "content": [{"type": "text", "text": f"print({idx})"}],
                            "details": {
                                "execution": {"status": "succeeded", "reason": "exited", "exitCode": 0},
                                "timing": {"commandTimerStartedAt": 1000 + idx},
                                "processOutput": {"stdout": f"print({idx})", "stderr": "", "exitCode": 0},
                            },
                        },
                    },
                    env, project,
                )
                self.assertEqual((0, "", ""), (res_child.returncode, res_child.stdout, res_child.stderr))
                res_parent = _run_hook(
                    hooks["PostToolUse"][0]["hooks"][0]["command"],
                    {
                        "hook_event_name": "PostToolUse",
                        "session_id": session_id,
                        "cwd": str(project),
                        "tool_name": "run_code",
                        "tool_use_id": f"call_ptc_{idx}",
                        "tool_input": {"code": "await tools.bash(...)"},
                        "tool_response": {
                            "content": [{"type": "text", "text": json.dumps({"out": f"print({idx})"})}],
                            "details": {"ptc": {"version": 1, "child_calls": [{"child_tool_call_id": child_id}]}},
                        },
                    },
                    env, project,
                )
                self.assertEqual((0, "", ""), (res_parent.returncode, res_parent.stdout, res_parent.stderr))

            state_file = data_dir / "joker" / f"{digest(('minimax', session_id))}.json"
            state = json.loads(state_file.read_text())
            self.assertEqual(0, state["steps_without_delta"])
            self.assertEqual(0, state["joker_calls_used"])

            # Failing bash inside run_code x2 -> first is silent, second triggers R1 Local (never burns Beat 2 on first fail)
            for attempt in (1, 2):
                child_fail_id = f"child-fail-{attempt}"
                fail_child = _run_hook(
                    hooks["PostToolUse"][0]["hooks"][0]["command"],
                    {
                        "hook_event_name": "PostToolUse",
                        "session_id": session_id,
                        "cwd": str(project),
                        "tool_name": "bash",
                        "tool_use_id": child_fail_id,
                        "tool_input": {"command": "python3 test_app.py"},
                        "tool_response": {
                            "content": [{"type": "text", "text": "FAIL: AssertionError: -1 != 5"}],
                            "details": {
                                "is_error": True,
                                "execution": {"status": "failed", "reason": "exited", "exitCode": 1, "message": "Command exited with code 1"},
                                "processOutput": {"stdout": "", "stderr": "FAIL: AssertionError: -1 != 5", "exitCode": 1},
                            },
                        },
                    },
                    env, project,
                )
                fail_parent = _run_hook(
                    hooks["PostToolUse"][0]["hooks"][0]["command"],
                    {
                        "hook_event_name": "PostToolUse",
                        "session_id": session_id,
                        "cwd": str(project),
                        "tool_name": "run_code",
                        "tool_use_id": f"call_fail_{attempt}",
                        "tool_response": {
                            "content": [{"type": "text", "text": 'PTC Bash child failed.\n{"out":"FAIL: AssertionError: -1 != 5","code":1}'}],
                            "details": {"ptc": {
                                "version": 1,
                                "child_calls": [{"child_tool_call_id": child_fail_id}],
                                "retained_facts": [{"kind": "bash_exit", "child_tool_call_id": child_fail_id, "exit_code": 1}],
                            }},
                        },
                    },
                    env, project,
                )
                self.assertEqual((0, "", ""), (fail_parent.returncode, fail_parent.stdout, fail_parent.stderr))
                if attempt == 1:
                    self.assertEqual("", fail_child.stdout)
                else:
                    out = json.loads(fail_child.stdout)
                    self.assertIn("R1 Local", out["hookSpecificOutput"]["additionalContext"])

            final = json.loads(state_file.read_text())
            self.assertEqual(1, final["joker_calls_used"])
            self.assertIsNotNone(final["last_failure"])
            self.assertTrue(len(final["recent_error_digests"]) >= 1)
            self.assertNotIn("AssertionError", state_file.read_text())

    def test_repair_preserves_legacy_config_without_shadowing_and_protects_mixed_hooks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            home = root / "home"
            home.mkdir()
            user_minimax = home / ".minimax"
            v2_dir = user_minimax / "v2"
            v2_data = v2_dir / "hook-data" / "user"
            esra_dir = user_minimax / "esra"
            v2_data.mkdir(parents=True)
            esra_dir.mkdir(parents=True)

            # 1. Legacy customized joker-config.json only (no v2 primary) -> --repair must NOT shadow it
            legacy_cfg = {"mode": "tactical", "allow_network_joker": False, "changed_scope_threshold": 2}
            (esra_dir / "joker-config.json").write_text(json.dumps(legacy_cfg))
            env = {"PATH": os.environ["PATH"], "HOME": str(home)}
            repaired = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "tactical", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, repaired.returncode, repaired.stderr)
            self.assertFalse((v2_data / "joker-config.json").exists())
            self.assertEqual(legacy_cfg, json.loads((esra_dir / "joker-config.json").read_text()))

            # Invoke installed Stop hook via stripped mcode env -> effective threshold=2 triggers pre_done_audit
            installed_hooks = json.loads((user_minimax / "hooks.json").read_text())
            post_cmd = installed_hooks["hooks"]["PostToolUse"][0]["hooks"][0]["command"]
            stop_cmd = installed_hooks["hooks"]["Stop"][0]["hooks"][0]["command"]
            project = root / "proj"
            project.mkdir()
            mcode_env = _stripped_mcode_env(home, user_minimax, v2_data, project)
            for fname in ("a.py", "b.py"):
                _run_hook(
                    post_cmd,
                    {"hook_event_name": "PostToolUse", "session_id": "legacy-cfg-sess",
                     "cwd": str(project), "tool_name": "edit", "tool_input": {"file_path": fname}},
                    mcode_env, project,
                )
            _run_hook(
                post_cmd,
                {"hook_event_name": "PostToolUse", "session_id": "legacy-cfg-sess",
                 "cwd": str(project), "check_passed": False, "error_class": "check"},
                mcode_env, project,
            )
            stop_res = _run_hook(
                stop_cmd,
                {"hook_event_name": "Stop", "session_id": "legacy-cfg-sess", "cwd": str(project)},
                mcode_env, project,
            )
            self.assertEqual(0, stop_res.returncode, stop_res.stderr)
            self.assertIn("R1 Local", json.loads(stop_res.stdout)["systemMessage"])

            # 2. Valid mixed hooks.json with enabled=false -> --repair preserves enabled=false (does not activate foreign hooks)
            mixed_disabled = {
                "enabled": False,
                "hooks": {
                    "PreToolUse": [{"matcher": "bash", "hooks": [{"type": "command", "name": "Foreign disabled", "command": "echo foreign", "timeout": 5}]}],
                    "Stop": [{"hooks": [{"type": "command", "name": "ESRA stale", "command": "python3 /old/esra_hook.py --host minimax", "timeout": 8}]}],
                },
            }
            (user_minimax / "hooks.json").write_text(json.dumps(mixed_disabled))
            merged = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--profile", "observational", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, merged.returncode, merged.stderr)
            merged_json = json.loads((user_minimax / "hooks.json").read_text())
            self.assertFalse(merged_json["enabled"])
            self.assertEqual("Foreign disabled", merged_json["hooks"]["PreToolUse"][0]["hooks"][0]["name"])
            self.assertIn("enabled=false", merged.stderr)

            # 3. Malformed mixed JSON containing ESRA marker -> --repair MUST fail closed without replacing
            malformed_mixed = '{"enabled": true, "hooks": {"PreToolUse": [{"hooks": [{"command": "Foreign"}]}], "Stop": [{"command": "esra_hook.py"'
            (user_minimax / "hooks.json").write_text(malformed_mixed)
            failed = subprocess.run(
                ["/bin/sh", str(ADAPTER / "install.sh"), "--user", "--repair"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertNotEqual(0, failed.returncode)
            self.assertEqual(malformed_mixed, (user_minimax / "hooks.json").read_text())


if __name__ == "__main__":
    unittest.main()
