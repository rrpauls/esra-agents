import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "adapters/cline/install.sh"
SECRET_PROMPT = "PRIVATE-CLINE-PROMPT-CANARY"
SECRET_INPUT = "PRIVATE-CLINE-TOOL-INPUT"
SECRET_OUTPUT = "PRIVATE-CLINE-TOOL-OUTPUT"
SECRET_TASK = "conv_raw_cline_session_secret_42"


class ClineAdapterTests(unittest.TestCase):
    def _run_hook(self, hook_path: Path, payload: dict, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(hook_path)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            env=env,
            cwd=cwd,
            check=False,
        )

    def _assert_no_privacy_leaks(self, directory: Path) -> None:
        for path in directory.rglob("*"):
            if path.is_file():
                text = path.read_text(encoding="utf-8", errors="replace")
                self.assertNotIn(SECRET_PROMPT, text, f"prompt leaked in {path}")
                self.assertNotIn(SECRET_INPUT, text, f"tool input leaked in {path}")
                self.assertNotIn(SECRET_OUTPUT, text, f"tool output leaked in {path}")
                self.assertNotIn(SECRET_TASK, text, f"raw session id leaked in {path}")

    def test_project_observational_and_tactical_repair_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proj = root / "proj"
            competing_cline = root / "competing-cline"
            proj.mkdir()
            competing_cline.mkdir()

            install = subprocess.run(
                ["sh", str(INSTALLER), "--project", str(proj), "--profile", "observational"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, install.returncode, install.stderr)

            cline_root = proj / ".cline"
            hooks_dir = cline_root / "hooks"
            for name in ("TaskStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "TaskComplete", "TaskError", "TaskCancel", "SessionShutdown"):
                hook = hooks_dir / name
                self.assertTrue(hook.is_file(), f"missing hook {name}")
                self.assertEqual(0o700, stat.S_IMODE(hook.stat().st_mode))
            self.assertTrue((cline_root / "skills/esra-joker/SKILL.md").is_file())
            self.assertFalse((cline_root / "esra/joker-config.json").exists())

            # Competing CLINE_DIR / ESRA_DATA_DIR must not hijack project binding
            stripped_env = {
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(root),
                "CLINE_DIR": str(competing_cline),
                "ESRA_DATA_DIR": str(competing_cline / "hijack"),
            }
            for hook_name, payload in (
                ("TaskStart", {"hookName": "agent_start", "taskId": SECRET_TASK, "workspaceRoots": [str(proj)]}),
                ("UserPromptSubmit", {"hookName": "prompt_submit", "taskId": SECRET_TASK, "userPromptSubmit": {"prompt": SECRET_PROMPT}}),
                ("PreToolUse", {"hookName": "tool_call", "taskId": SECRET_TASK, "tool_call": {"id": "c1", "name": "run_commands", "input": {"commands": [SECRET_INPUT]}}}),
                ("PostToolUse", {"hookName": "tool_result", "taskId": SECRET_TASK, "tool_result": {"id": "c1", "name": "run_commands", "input": {"commands": [SECRET_INPUT]}, "output": [{"query": SECRET_INPUT, "result": SECRET_OUTPUT, "success": True}]}, "postToolUse": {"toolName": "run_commands", "success": True}}),
                ("TaskComplete", {"hookName": "agent_end", "taskId": SECRET_TASK}),
            ):
                res = self._run_hook(hooks_dir / hook_name, payload, stripped_env, proj)
                self.assertEqual(0, res.returncode, res.stderr)
                self.assertEqual("", res.stdout.strip())

            self.assertFalse((competing_cline / "hijack").exists())
            events_file = cline_root / "esra/events.jsonl"
            self.assertTrue(events_file.is_file())
            self.assertEqual(0o600, stat.S_IMODE(events_file.stat().st_mode))
            events = [json.loads(line) for line in events_file.read_text().splitlines()]
            self.assertEqual(
                ["TaskStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "TaskComplete"],
                [e["event"] for e in events],
            )
            self.assertEqual(
                ["session_start", "user_prompt", "pre_tool", "post_tool", "session_end"],
                [e["canonical_event"] for e in events],
            )
            self.assertFalse((cline_root / "esra/joker").exists())
            self._assert_no_privacy_leaks(cline_root / "esra")

            # Upgrade to tactical via --repair; existing events preserved and joker-config.json seeded
            upgrade = subprocess.run(
                ["sh", str(INSTALLER), "--project", str(proj), "--profile", "tactical", "--repair"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, upgrade.returncode, upgrade.stderr)
            self.assertTrue((cline_root / "esra/joker-config.json").is_file())
            self.assertEqual(0o600, stat.S_IMODE((cline_root / "esra/joker-config.json").stat().st_mode))

            self._run_hook(
                hooks_dir / "TaskStart",
                {"hookName": "agent_start", "taskId": SECRET_TASK, "workspaceRoots": [str(proj)]},
                stripped_env, proj,
            )
            fail_payload = {
                "hookName": "tool_result",
                "taskId": SECRET_TASK,
                "workspaceRoots": [str(proj)],
                "tool_result": {
                    "id": "call_fail_1",
                    "name": "run_commands",
                    "input": {"commands": [SECRET_INPUT]},
                    "output": [{
                        "query": SECRET_INPUT,
                        "result": f"[Command exited with code 1]\n{SECRET_OUTPUT}",
                        "error": "Command exited with code 1",
                        "success": False,
                    }],
                },
                "postToolUse": {"toolName": "run_commands", "success": True},
            }
            first = self._run_hook(hooks_dir / "PostToolUse", fail_payload, stripped_env, proj)
            self.assertEqual(0, first.returncode)
            self.assertEqual("", first.stdout.strip())

            fail_payload2 = json.loads(json.dumps(fail_payload))
            fail_payload2["tool_result"]["id"] = "call_fail_2"
            second = self._run_hook(hooks_dir / "PostToolUse", fail_payload2, stripped_env, proj)
            self.assertEqual(0, second.returncode)
            out = json.loads(second.stdout)
            self.assertIs(out["cancel"], False)
            self.assertIn("R1 Local", out["contextModification"])

            joker_files = list((cline_root / "esra/joker").glob("*.json"))
            self.assertEqual(1, len(joker_files))
            self.assertEqual(0o600, stat.S_IMODE(joker_files[0].stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE((cline_root / "esra/joker").stat().st_mode))
            state = json.loads(joker_files[0].read_text())
            self.assertEqual(1, state["joker_calls_used"])
            self._assert_no_privacy_leaks(cline_root / "esra")


if __name__ == "__main__":
    unittest.main()
