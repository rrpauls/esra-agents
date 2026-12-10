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


if __name__ == "__main__":
    unittest.main()
