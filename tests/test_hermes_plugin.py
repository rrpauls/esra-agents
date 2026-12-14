import importlib.util
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from runtime.esra_controller import Controller
from tests.test_controller import passing_evaluation

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "adapters/hermes/plugin/__init__.py"


class FakeContext:
    def __init__(self, state_dir: Path, skills_dir: Path):
        self.settings = {"state_dir": str(state_dir), "agent_id": "hermes-test"}
        self.skills_dir = skills_dir
        self.hooks = {}
        self.skills = {}
        self.commands = {}
        self.cli_commands = {}
        self.tools = {}
        self.dispatched = []

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def register_hook(self, name, callback):
        self.hooks[name] = callback

    def register_skill(self, name, path, *args, **kwargs):
        self.skills[name] = Path(path)

    def register_command(self, name, handler, **kwargs):
        self.commands[name] = handler

    def register_cli_command(self, name, **kwargs):
        self.cli_commands[name] = kwargs

    def register_tool(self, name, handler, **kwargs):
        self.tools[name] = handler

    def dispatch_tool(self, name, args):
        self.dispatched.append((name, args))
        if name == "cronjob_manage":
            return json.dumps({"success": True, "job_id": f"cron-{len(self.dispatched)}"})
        if name != "skill_manage":
            return json.dumps({"success": False})
        for operation in args["operations"]:
            target = self.skills_dir / operation["name"]
            target.mkdir(parents=True, exist_ok=True)
            if operation["action"] in {"create", "patch"}:
                (target / "SKILL.md").write_text(operation["content"], encoding="utf-8")
            elif operation["action"] == "write_file":
                output = target / operation["file_path"]
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(operation["file_content"], encoding="utf-8")
        return json.dumps({"success": True})


def load_plugin():
    spec = importlib.util.spec_from_file_location("esra_hermes_plugin_test", PLUGIN)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class HermesPluginTests(unittest.TestCase):
    def test_native_plugin_registers_hooks_commands_tool_and_canonical_skills(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"HERMES_HOME": directory}):
            root = Path(directory)
            ctx = FakeContext(root / "state", root / "skills")
            plugin = load_plugin()
            plugin.register(ctx)
            self.assertEqual(
                {
                    "on_session_start",
                    "pre_llm_call",
                    "pre_tool_call",
                    "transform_tool_result",
                    "post_tool_call",
                    "pre_verify",
                    "post_llm_call",
                    "on_session_end",
                    "on_skill_lifecycle",
                },
                set(ctx.hooks),
            )
            self.assertEqual({path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}, set(ctx.skills))
            self.assertIn("esra-joker", ctx.skills)
            self.assertIn("esra", ctx.commands)
            self.assertIn("esra", ctx.cli_commands)
            self.assertIn("esra_controller", ctx.tools)

    def test_hooks_never_persist_raw_hermes_content(self):
        secret = "RAW-HERMES-SECRET"
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"HERMES_HOME": directory}):
            root = Path(directory)
            ctx = FakeContext(root / "state", root / "skills")
            plugin = load_plugin()
            plugin.register(ctx)
            ctx.hooks["post_tool_call"](
                tool_name="terminal", status="error", duration_ms=12,
                error_type="CommandError", args={"password": secret}, result=secret,
                error_message=secret, session_id="raw-session",
            )
            durable = (root / "state/events.jsonl").read_text(encoding="utf-8")
            self.assertNotIn(secret, durable)
            self.assertNotIn("raw-session", durable)
            self.assertNotIn("password", durable)

    def test_apply_tool_uses_skill_manage_and_completes_exact_revision(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"HERMES_HOME": directory}):
            root = Path(directory)
            state = root / "state"
            skills = root / "skills"
            ctx = FakeContext(state, skills)
            plugin = load_plugin()
            plugin.register(ctx)
            controller = Controller(state, skills)
            candidate = controller.propose({
                "candidate_id": "hermes-candidate",
                "agent_id": "hermes-test",
                "target": "local-helper",
                "files": {"SKILL.md": "---\nname: local-helper\ndescription: Use when testing.\n---\n\nDo the local task.\n"},
            })
            controller.evaluate(
                candidate["candidate_id"],
                passing_evaluation(candidate["revision_hash"], "hermes-evaluation"),
            )
            token = controller.issue_apply_token(
                candidate["candidate_id"], candidate["revision_hash"], candidate["revision_hash"]
            )["apply_token"]
            raw = ctx.tools["esra_controller"]({
                "action": "apply", "candidate_id": candidate["candidate_id"], "apply_token": token,
            })
            result = json.loads(raw)
            self.assertTrue(result["success"])
            self.assertEqual("skill_manage", ctx.dispatched[0][0])
            self.assertEqual("active", Controller(state, skills).load_candidate(candidate["candidate_id"])["state"])

    def test_cron_install_uses_fresh_restricted_jobs_and_durable_monitor(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"HERMES_HOME": directory}):
            root = Path(directory)
            ctx = FakeContext(root / "state", root / "skills")
            plugin = load_plugin()
            result = plugin._install_cron(ctx, "0 2 * * *")
            self.assertTrue(result["nightly"]["success"])
            calls = [args for name, args in ctx.dispatched if name == "cronjob_manage"]
            self.assertEqual(2, len(calls))
            self.assertEqual(["esra", "skills"], calls[0]["enabled_toolsets"])
            self.assertNotIn("script", calls[1])
            self.assertEqual(result["wakeup_script"], calls[1]["monitor"])
            self.assertEqual(["esra-orchestrator"], calls[1]["skills"])
            self.assertTrue(Path(result["wakeup_script"]).is_file())

    def test_observational_profile_records_lifecycle_without_joker_state_or_leaks(self):
        plugin = load_plugin()
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            with patch.dict(os.environ, {"HERMES_HOME": temp}, clear=False):
                ctx = FakeContext(home / "state", home / "skills")
                plugin.register(ctx)
                self.assertIsNone(ctx.hooks["on_session_start"](session_id="RAW-HERMES-SESS", model="m", platform="cli"))
                self.assertIsNone(ctx.hooks["pre_llm_call"](
                    session_id="RAW-HERMES-SESS", task_id="T1", turn_id="TR1",
                    user_message="PRIVATE-USER-PROMPT", is_first_turn=True,
                ))
                self.assertIsNone(ctx.hooks["pre_tool_call"](
                    session_id="RAW-HERMES-SESS", tool_call_id="tc1", tool_name="terminal",
                    args={"command": "SECRET_CMD"},
                ))
                transformed = ctx.hooks["transform_tool_result"](
                    session_id="RAW-HERMES-SESS", tool_call_id="tc1", tool_name="terminal",
                    args={"command": "SECRET_CMD"}, result='{"output":"PROBE","exit_code":1}',
                    status="error", error_type="tool_error", error_message="exit 1",
                )
                self.assertIsNone(transformed)
                ctx.hooks["post_tool_call"](
                    session_id="RAW-HERMES-SESS", tool_call_id="tc1", tool_name="terminal",
                    args={"command": "SECRET_CMD"}, result='{"output":"PROBE","exit_code":1}',
                    status="ok",
                )
                self.assertIsNone(ctx.hooks["pre_verify"](
                    session_id="RAW-HERMES-SESS", attempt=0, changed_paths=["ui/app.css"],
                ))
                ctx.hooks["post_llm_call"](session_id="RAW-HERMES-SESS", assistant_response="SECRET_REPLY")
                ctx.hooks["on_skill_lifecycle"](session_id="RAW-HERMES-SESS", action="use", skill_name="esra-decisions")
                ctx.hooks["on_session_end"](session_id="RAW-HERMES-SESS", completed=True, failed=False, interrupted=False)

            events_file = home / "esra" / "data" / "events.jsonl"
            self.assertTrue(events_file.is_file())
            text = events_file.read_text(encoding="utf-8")
            self.assertIn("transform_tool_result", text)
            self.assertIn("pre_verify", text)
            self.assertIn("on_skill_lifecycle", text)
            self.assertNotIn('"post_tool_call"', text)
            for secret in ("RAW-HERMES-SESS", "PRIVATE-USER-PROMPT", "SECRET_CMD", "SECRET_REPLY"):
                self.assertNotIn(secret, text)
            self.assertFalse((home / "esra" / "data" / "joker").exists())

    def test_tactical_joker_transform_tool_result_dedup_pre_llm_and_pre_verify(self):
        plugin = load_plugin()
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            data_dir = home / "esra" / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "joker-config.json").write_text(json.dumps({
                "mode": "tactical",
                "allow_network_joker": False,
                "max_joker_calls": 2,
                "changed_scope_threshold": 4,
            }))
            with patch.dict(os.environ, {"HERMES_HOME": temp}, clear=False):
                ctx = FakeContext(home / "state", home / "skills")
                ctx.settings["profile"] = "tactical"
                plugin.register(ctx)
                ctx.hooks["on_session_start"](session_id="hermes-tact-1", model="m", platform="cli")

                first = ctx.hooks["transform_tool_result"](
                    session_id="hermes-tact-1", tool_call_id="tc1", tool_name="terminal",
                    args={"command": "pytest"}, result='{"output": "AssertionError: 1 != 2", "exit_code": 1}',
                    status="error", error_type="tool_error", error_message="exit 1",
                )
                self.assertIsNone(first)
                ctx.hooks["post_tool_call"](
                    session_id="hermes-tact-1", tool_call_id="tc1", tool_name="terminal",
                    args={"command": "pytest"}, result='{"output": "AssertionError: 1 != 2", "exit_code": 1}',
                    status="ok",
                )

                second = ctx.hooks["transform_tool_result"](
                    session_id="hermes-tact-1", tool_call_id="tc2", tool_name="terminal",
                    args={"command": "pytest"}, result='{"output": "AssertionError: 1 != 2", "exit_code": 1}',
                    status="error", error_type="tool_error", error_message="exit 1",
                )
                self.assertIsNotNone(second)
                self.assertIn("[ESRA Joker]", second)
                self.assertIn("R1 Local", second)
                ctx.hooks["post_tool_call"](
                    session_id="hermes-tact-1", tool_call_id="tc2", tool_name="terminal",
                    args={"command": "pytest"}, result=second, status="ok",
                )

                # pre_tool_call lock nudge on excluded scope queues context for pre_llm_call
                ctx.hooks["transform_tool_result"](
                    session_id="hermes-tact-1", tool_call_id="tc3", tool_name="write_file",
                    args={"path": "src/view.tsx", "content": "<div/>"}, result='{"bytes_written": 6}',
                    status="ok",
                )
                # Re-opening another session to exercise both lock_nudge -> pre_llm_call and pre_verify
                ctx2 = FakeContext(home / "state2", home / "skills")
                ctx2.settings["profile"] = "tactical"
                plugin.register(ctx2)
                s2 = "hermes-tact-2"
                ctx2.hooks["on_session_start"](session_id=s2, model="m", platform="cli")
                for cid in ("a1", "a2"):
                    ctx2.hooks["transform_tool_result"](
                        session_id=s2, tool_call_id=cid, tool_name="patch",
                        args={"mode": "replace", "path": "src/view.tsx"},
                        result='{"success": false, "error": "mismatch"}',
                        status="error", error_type="tool_error", error_message="mismatch",
                    )
                ctx2.hooks["pre_tool_call"](
                    session_id=s2, tool_call_id="pre1", tool_name="write_file",
                    args={"path": "src/view.tsx", "content": "<div/>"},
                )
                nudge = ctx2.hooks["pre_llm_call"](
                    session_id=s2, task_id="T2", turn_id="TR2", user_message="continue",
                )
                self.assertIsNotNone(nudge)
                self.assertIn("exclusion", nudge["context"])
                self.assertIsNone(ctx2.hooks["pre_llm_call"](
                    session_id=s2, task_id="T2", turn_id="TR3", user_message="next",
                ))

                # pre_verify escalation on UI file with failed check -> continue on attempt=0, None on attempt=1
                ctx2.hooks["transform_tool_result"](
                    session_id=s2, tool_call_id="chk1", tool_name="terminal",
                    args={"command": "npm test"}, result='{"output": "fail", "exit_code": 1}',
                    status="error", check_passed=False,
                )
                verify_nudge = ctx2.hooks["pre_verify"](
                    session_id=s2, attempt=0, changed_paths=["src/view.tsx"],
                )
                self.assertIsNotNone(verify_nudge)
                self.assertEqual("continue", verify_nudge["action"])
                self.assertIn("Joker budget exhausted", verify_nudge["message"])
                self.assertIsNone(ctx2.hooks["pre_verify"](
                    session_id=s2, attempt=1, changed_paths=["src/view.tsx"],
                ))

    def test_controller_accounting_at_post_tool_boundary_and_durable_replay_dedup(self):
        plugin = load_plugin()
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            data_dir = home / "esra" / "data"
            data_dir.mkdir(parents=True)
            (data_dir / "joker-config.json").write_text(json.dumps({
                "mode": "tactical",
                "allow_network_joker": False,
                "max_joker_calls": 2,
                "changed_scope_threshold": 4,
            }))
            with patch.dict(os.environ, {"HERMES_HOME": temp}, clear=False):
                ctx = FakeContext(home / "state", home / "skills")
                ctx.settings["profile"] = "tactical"
                plugin.register(ctx)
                # Session A starts transform, Session B concurrently calls on_session_start (must NOT clear Session A meta)
                ctx.hooks["on_session_start"](session_id="sess-A", model="m", platform="cli")
                self.assertIsNone(ctx.hooks["transform_tool_result"](
                    session_id="sess-A", tool_call_id="tc_split", tool_name="terminal",
                    result="ok", status="",
                ))
                ctx.hooks["on_session_start"](session_id="sess-B", model="m", platform="cli")
                # post_tool_call supplies final error status and duration_ms=12 -> Controller gets exact 1 failure event
                ctx.hooks["post_tool_call"](
                    session_id="sess-A", tool_call_id="tc_split", tool_name="terminal",
                    result="boom", status="error", error_type="tool_error", duration_ms=12,
                )
                telemetry = (home / "state" / "events.jsonl").read_text(encoding="utf-8").splitlines()
                tool_events = [json.loads(line) for line in telemetry if '"tool_call"' in line]
                self.assertEqual(1, len(tool_events))
                self.assertEqual("failure", tool_events[0]["outcome"])
                self.assertEqual(12, tool_events[0]["duration_ms"])

                # Same-ID transform replay across module reload must hit durable JokerState dedup, not fire Beat 1
                replay_payload = dict(
                    session_id="sess-replay", tool_call_id="tc_same", tool_name="terminal",
                    args={"command": "pytest"}, result='{"output": "fail", "exit_code": 1}',
                    status="error", error_type="tool_error", error_message="exit 1",
                )
                ctx.hooks["on_session_start"](session_id="sess-replay", model="m", platform="cli")
                self.assertIsNone(ctx.hooks["transform_tool_result"](**replay_payload))
                plugin_reloaded = load_plugin()
                ctx_reloaded = FakeContext(home / "state2", home / "skills")
                ctx_reloaded.settings["profile"] = "tactical"
                plugin_reloaded.register(ctx_reloaded)
                self.assertIsNone(ctx_reloaded.hooks["transform_tool_result"](**replay_payload))
                # Distinct failing tool_call_id triggers Beat 1 inline challenge; Controller retains failure + duration on post_tool_call
                out2 = ctx_reloaded.hooks["transform_tool_result"](
                    **{**replay_payload, "tool_call_id": "tc_distinct"},
                )
                self.assertIsNotNone(out2)
                self.assertIn("[ESRA Joker]", out2)
                ctx_reloaded.hooks["post_tool_call"](
                    session_id="sess-replay", tool_call_id="tc_distinct", tool_name="terminal",
                    result=out2, status="ok", duration_ms=37,
                )
                reloaded_tools = [
                    json.loads(line)
                    for line in (home / "state2" / "events.jsonl").read_text(encoding="utf-8").splitlines()
                    if '"tool_call"' in line
                ]
                self.assertEqual(1, len(reloaded_tools))
                self.assertEqual("failure", reloaded_tools[0]["outcome"])
                self.assertEqual(37, reloaded_tools[0]["duration_ms"])


if __name__ == "__main__":
    unittest.main()
