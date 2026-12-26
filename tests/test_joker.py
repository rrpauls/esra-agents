import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from runtime import esra_joker as joker
from runtime import esra_joker_sidecar as sidecar
from runtime.esra_controller import digest
from runtime.esra_hosts import HOSTS, normalize_hook_event, resolve_data_dir
from runtime.esra_joker_state import RETENTION_SECONDS

ROOT = Path(__file__).resolve().parents[1]
SESSION = "raw-session-joker-fixture"
ERROR = {"error": "Check FAILED in fixture", "error_class": "test", "scope": "src/project.py"}


class JokerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.base = self.root / "host-data"
        self.path = self.base / "joker" / (digest(("minimax", SESSION)) + ".json")

    def hook(self, event="post_tool", **payload):
        return joker.process_hook("minimax", {"session_id": SESSION, "event": event, **payload},
                                  self.base, mode="tactical")

    def state(self):
        return json.loads(self.path.read_text())

    def stall(self, **payload):
        self.assertEqual({}, self.hook(**(ERROR | payload)))
        return self.hook(**(ERROR | payload))

    def invoke(self, script, command, *args, payload=None, env=None):
        return subprocess.run(
            [sys.executable, str(ROOT / "runtime" / script), *command, "--host", "minimax", *args],
            input=json.dumps(payload if payload is not None else {}), text=True, capture_output=True,
            env=env, check=False,
        )

    def test_registry_and_canonical_names(self):
        self.assertEqual(("openai", "claude", "grok", "hermes", "openclaw", "antigravity", "minimax", "opencode", "cline"), tuple(HOSTS))
        for host, field, original, canonical in (
            ("openai", "hook_event_name", "UserPromptSubmit", "user_prompt"),
            ("claude", "hook_event_name", "PreToolUse", "pre_tool"),
            ("grok", "hook_event_name", "PostToolUse", "post_tool"),
            ("hermes", "event", "post_tool_call", "post_tool"),
            ("openclaw", "event", "before_tool_call", "pre_tool"),
            ("antigravity", "event", "PreInvocation", "user_prompt"),
            ("minimax", "hookEventName", "SessionStart", "session_start"),
            ("minimax", "hookEventName", "Stop", "pre_stop"),
            ("opencode", "hook_event_name", "tool.execute.after", "post_tool"),
            ("opencode", "hook_event_name", "session.prompt", "user_prompt"),
            ("cline", "hookName", "agent_start", "session_start"),
            ("cline", "hookName", "prompt_submit", "user_prompt"),
            ("cline", "hookName", "tool_call", "pre_tool"),
            ("cline", "hookName", "tool_result", "post_tool"),
            ("cline", "hookName", "agent_end", "session_end"),
            ("cline", "hookName", "session_shutdown", "session_end"),
            ("minimax", "hookEventName", "SessionEnd", "session_end"),
        ):
            with self.subTest(host=host, original=original):
                self.assertEqual(canonical, normalize_hook_event(host, {field: original})["event"])
        self.assertEqual("session_end", normalize_hook_event("minimax", {"event": "Stop"}, "SessionEnd")["event"])

    def test_minimax_state_precedence_and_observer_is_silent(self):
        payload = {"hookEventName": "SessionStart", "sessionId": SESSION, "prompt": "private"}
        env = os.environ | {"MINIMAX_HOOKS_DATA": str(self.base), "PLUGIN_DATA": str(self.root / "generic")}
        env.pop("ESRA_DATA_DIR", None)
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(self.base, resolve_data_dir("minimax"))
            with patch.dict(os.environ, {"ESRA_DATA_DIR": str(self.root / "esra")}):
                self.assertEqual(self.root / "esra", resolve_data_dir("minimax"))
                self.assertEqual(self.root / "explicit", resolve_data_dir("minimax", str(self.root / "explicit")))
        result = self.invoke("esra_hook.py", [], payload=payload, env=env)
        self.assertEqual((0, "", ""), (result.returncode, result.stdout, result.stderr))
        record = json.loads((self.base / "events.jsonl").read_text())
        self.assertEqual(("minimax", "SessionStart", "session_start"),
                         (record["host"], record["event"], record["canonical_event"]))
        self.assertNotEqual(SESSION, record["session"])
        result = self.invoke("esra_joker.py", ["hook"], payload=payload, env=env)
        self.assertEqual((0, "", ""), (result.returncode, result.stdout, result.stderr))
        self.assertFalse((self.base / "joker").exists())

    def test_healthy_turns_count_fresh_investigation_without_edits(self):
        with patch("urllib.request.build_opener", side_effect=AssertionError("unexpected network")):
            for index in range(8):
                decision = self.hook(tool_name="Read", scope="src/project.py", tool_response=f"fresh result {index}")
                self.assertEqual({}, joker.format_host_output("minimax", "post_tool", decision))
            self.assertEqual({}, self.hook("pre_stop"))
        self.assertEqual(0, self.state()["joker_calls_used"])
        self.assertEqual(0, self.state()["steps_without_delta"])
        self.assertEqual([], self.state()["changed_scope_digests"])

    def test_repeated_error_and_zoom_ladder_stop_at_two_calls(self):
        first = self.stall()
        self.assertEqual(("MISS", 1), (first["verdict"], first["round"]))
        self.assertIn("R1 Local", first["blind_spot_question"])
        nudge = self.hook("pre_tool", edited=True, scope=ERROR["scope"], error_digest=first["evidence_ref"])
        self.assertIn("R2 Structural", nudge["blind_spot_question"])
        self.assertIn("is active", joker.format_host_output("minimax", "pre_tool", nudge)["systemMessage"])
        self.assertEqual(1, self.state()["joker_calls_used"])
        second = self.hook(**ERROR)
        self.assertEqual(("ESCALATE", 3), (second["verdict"], second["round"]))
        self.assertIn("R3 Meta", second["blind_spot_question"])
        packet = second["exclusion_packet"]
        self.assertEqual([1, 2], packet["rounds_exhausted"])
        self.assertEqual([1, 2], [zone["round"] for zone in packet["closed_zones"]])
        self.assertEqual("PostToolUse", joker.format_host_output("minimax", "post_tool", second)
                         ["hookSpecificOutput"]["hookEventName"])
        for index in range(5):
            self.assertEqual({}, self.hook(turn_id=str(index), **ERROR))
        self.assertEqual(joker.MAX_JOKER_CALLS, self.state()["joker_calls_used"])

    def test_normalizes_error_and_triggers_from_distinct_events(self):
        one = ERROR | {"event_id": "id-1"}
        self.assertEqual({}, self.hook(**one))
        self.assertEqual({}, self.hook(**one))
        self.assertEqual("MISS", self.hook(**(ERROR | {"event_id": "id-2", "error": " check  failed IN fixture\n"}))["verdict"])
        self.assertEqual(1, self.state()["joker_calls_used"])

    def test_incremental_edits_keep_the_first_beat_for_a_real_scope_return(self):
        self.assertEqual({}, self.hook(**ERROR))
        for _ in range(3):
            self.assertEqual({}, self.hook(edited=True, scope="src/a.py", progress=True))
        self.assertEqual(0, self.state()["joker_calls_used"])

        self.assertEqual({}, self.hook(edited=True, scope="src/b.py"))
        decision = self.hook(edited=True, scope="src/a.py")
        self.assertEqual("oscillating-edit", decision["new_exclusion_zone"]["reason_code"])
        self.assertEqual(1, self.state()["joker_calls_used"])

    def test_no_delta_and_edit_oscillation(self):
        self.assertEqual({}, self.hook())
        self.assertEqual({}, self.hook())
        beat1 = self.hook()
        self.assertEqual("MISS", beat1["verdict"])
        self.assertEqual(0, self.state()["steps_without_delta"])
        # Next two idle steps must stay silent (no back-to-back Beat 2 burn).
        self.assertEqual({}, self.hook())
        self.assertEqual(1, self.state()["steps_without_delta"])
        self.assertEqual({}, self.hook())
        self.assertEqual(2, self.state()["steps_without_delta"])
        beat2 = self.hook()
        self.assertEqual("ESCALATE", beat2["verdict"])
        self.assertEqual(0, self.state()["steps_without_delta"])
        self.path.unlink()
        self.hook(**ERROR)
        for scope in ("src/a.py", "src/b.py"):
            self.assertEqual({}, self.hook(edited=True, scope=scope))
        decision = self.hook(edited=True, scope="src/a.py")
        self.assertEqual("oscillating-edit", decision["new_exclusion_zone"]["reason_code"])

    def test_new_failure_reopens_only_matching_exclusion(self):
        self.stall()
        self.hook("pre_tool", scope="src/other.py", error="Unrelated failure")
        self.assertTrue(self.state()["exclusion_register"][0]["active"])
        output = self.hook("pre_tool", edited=True, scope=ERROR["scope"], error="Different failure")
        self.assertEqual({}, output)
        self.assertFalse(self.state()["exclusion_register"][0]["active"])
        self.assertEqual(1, self.state()["joker_calls_used"])

    def test_fresh_anomaly_reopens_lock_and_survives_escalation(self):
        self.stall()
        signal = {"signal_code": "artifact-mismatch", "evidence_digest": digest("artifact observation"),
                  "raw": "private anomaly prose"}
        self.assertEqual({}, self.hook("pre_tool", edited=True, scope=ERROR["scope"], anomaly_signal=signal))
        self.assertFalse(self.state()["exclusion_register"][0]["active"])
        packet = self.hook(**ERROR)["exclusion_packet"]
        self.assertFalse(packet["closed_zones"][0]["active"])
        self.assertEqual("artifact-mismatch", packet["anomaly_signals"][0]["signal_code"])
        self.assertNotIn(signal["raw"], json.dumps(packet))

    def test_audit_is_neutral_once_with_ui_or_configured_scope_count(self):
        self.hook(edited=True, scope="page.css")
        decision = self.hook("pre_stop")
        self.assertEqual(("pre_done_audit", "PASS"), (decision["kind"], decision["verdict"]))
        self.assertEqual({}, joker.format_host_output("minimax", "pre_stop", decision))
        self.assertEqual({}, self.hook("pre_stop"))
        self.path.unlink()
        (self.base / "joker-config.json").write_text('{"changed_scope_threshold": 2}')
        self.hook(edited=True, scope="a.py")
        self.hook(edited=True, scope="a.py")
        self.assertEqual({}, self.hook("pre_stop"))
        self.hook(edited=True, scope="b.py")
        self.assertEqual("PASS", self.hook("pre_stop")["verdict"])

    def test_failed_check_can_veto_and_passing_check_can_clear_it(self):
        self.hook(check_passed=False, error_class="check", ui_surface=True)
        decision = self.hook("pre_stop")
        self.assertEqual("MISS", decision["verdict"])
        self.assertIn("systemMessage", joker.format_host_output("minimax", "pre_stop", decision))
        self.path.unlink()
        self.hook(check_passed=False, error_class="check", ui_surface=True)
        self.hook(check_passed=True)
        self.assertEqual("PASS", self.hook("pre_stop")["verdict"])

    def test_unsupported_veto_is_inconclusive_and_silent(self):
        for reference in (None, "", "  ", digest("unrelated")):
            response = {"verdict": "MISS", "evidence_ref": reference, "blind_spot_question": "private plan"}
            with self.subTest(reference=reference), patch.object(joker, "request_verdict", return_value=response):
                decision = self.stall()
                self.assertEqual("INCONCLUSIVE", decision["verdict"])
                self.assertEqual("INCONCLUSIVE", self.state()["last_verdict"])
                self.assertEqual({}, joker.format_host_output("minimax", "post_tool", decision))
                self.assertNotIn("private plan", json.dumps(decision))
                self.path.unlink()

    def test_sidecar_accepts_only_observed_digest_and_local_question(self):
        def answer(_config, _decision, eligible, _event):
            return {"verdict": "MISS", "evidence_ref": next(iter(eligible)),
                    "blind_spot_question": "1. Change everything\n2. Apply this patch",
                    "new_exclusion_zone": "arbitrary private text"}
        with patch.object(joker, "request_verdict", side_effect=answer):
            decision = self.stall()
        question = decision["blind_spot_question"]
        self.assertEqual("MISS", decision["verdict"])
        self.assertLess(question.index("Inhale + Capture"), question.index("Exhale"))
        self.assertLessEqual(len(question), 320)
        self.assertNotIn("Change everything", json.dumps(decision))
        self.assertNotIn("arbitrary private text", json.dumps(decision))

    def test_sidecar_redacts_and_network_is_explicit(self):
        config = {"endpoint": "https://reviewer.example.invalid/joker"}
        (self.base).mkdir()
        path = self.base / "joker-config.json"
        path.write_text(json.dumps(config))
        with patch("urllib.request.build_opener", side_effect=AssertionError("opt-in required")):
            self.assertEqual("PASS", self.hook("pre_stop", ui_surface=True)["verdict"])
        self.path.unlink()
        path.write_text(json.dumps(config | {"allow_network_joker": True}))
        with patch("urllib.request.build_opener") as build:
            build.return_value.open.return_value = io.BytesIO(b'{"verdict":"PASS"}')
            self.assertEqual("PASS", self.hook("pre_stop", ui_surface=True, excerpts=[
                f"session {SESSION} bearer AHIDDEN token=BHIDDEN"
            ])["verdict"])
            request = build.return_value.open.call_args.args[0]
            self.assertEqual(7, build.return_value.open.call_args.kwargs["timeout"])
        self.assertIn(b"[REDACTED]", request.data)
        self.assertIn(b"Prefer PASS", request.data)
        for raw in (SESSION, "AHIDDEN", "BHIDDEN"):
            self.assertNotIn(raw.encode(), request.data)

    def test_sidecar_timeout_defaults_and_ceiling(self):
        config = {"allow_network_joker": True, "endpoint": "https://reviewer.example.invalid/joker"}
        decision = {"kind": "pre_done_audit", "round": 1}
        for configured in (0, -1, True, "2", 12, float("nan")):
            with self.subTest(configured=configured), patch("urllib.request.build_opener") as build:
                build.return_value.open.return_value = io.BytesIO(b'{"verdict":"PASS"}')
                self.assertEqual({"verdict": "PASS"},
                                 sidecar.request_verdict(config | {"sidecar_timeout_sec": configured}, decision, {}, {}))
                self.assertEqual(7, build.return_value.open.call_args.kwargs["timeout"])

    def test_offline_fallback_for_sidecar_failures_and_deadline(self):
        self.base.mkdir()
        (self.base / "joker-config.json").write_text(json.dumps({
            "allow_network_joker": True, "endpoint": "https://reviewer.example.invalid/joker",
            "sidecar_timeout_sec": 0.02,
        }))
        for error in (TimeoutError(), OSError("down")):
            with patch("urllib.request.build_opener", side_effect=error):
                self.assertEqual("MISS", self.stall()["verdict"])
                self.path.unlink()
        with patch("urllib.request.build_opener") as build:
            release = Event()
            started = Event()

            def slow(*args, **kwargs):
                started.set()
                release.wait(timeout=2)
                return io.BytesIO(b'{"verdict":"INCONCLUSIVE"}')
            build.return_value.open.side_effect = slow
            try:
                self.assertEqual("MISS", self.stall()["verdict"])
                self.assertTrue(started.wait(timeout=2))
                self.assertEqual(0.02, build.return_value.open.call_args.kwargs["timeout"])
            finally:
                release.set()

    def test_recursion_guards_suppress_without_state(self):
        ignored = {"ignored": True, "reason": "recursion-suppressed"}
        self.assertEqual(ignored, self.hook(correlation_id="esra:local"))
        self.assertEqual(ignored, self.hook(esra_generated=True))
        with patch.dict(os.environ, {"ESRA_ORIGIN": "esra"}):
            self.assertEqual(ignored, self.hook())
        self.assertFalse(self.base.exists())

    def test_root_budget_persists_across_deliveries_and_concurrent_hooks(self):
        events = [{"session_id": f"child-{i}", "root_task_id": SESSION, "event_id": f"delivery-{i}"}
                  for i in range(12)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda row: self.hook(**(ERROR | row)), events + events))
        self.assertCountEqual(["MISS", "ESCALATE"], [row["verdict"] for row in outcomes if row])
        self.assertEqual(2, self.state()["joker_calls_used"])
        self.assertEqual({"kind": "prime"}, self.hook("session_start"))
        self.assertEqual({}, self.hook("session_start"))
        self.assertEqual(2, self.state()["joker_calls_used"])

    def test_privacy_and_strategic_bridge(self):
        controller = self.root / "esra-controller"
        controller.mkdir()
        private = {
            "prompt": "PRIVATE PROMPT", "transcript": "PRIVATE TRANSCRIPT", "stdout": "PRIVATE STDOUT",
            "cwd": "/var/private/sandbox", "tool_input": {"token": "PRIVATE TOKEN"},
            "tool_output": "PRIVATE TOOL RESULT", "error": "PRIVATE ERROR",
        }
        observer = {"session_id": SESSION, "event": "PRIVATE EVENT", **private}
        self.base.mkdir()
        self.assertEqual({}, joker.process_hook("minimax", observer, self.base))
        self.stall(**private)
        self.assertEqual("ESCALATE", self.hook(**(ERROR | private))["verdict"])
        events = [json.loads(row) for row in (controller / "events.jsonl").read_text().splitlines()]
        self.assertEqual(["tactical_stall", "tactical_escalate"], [row["event_type"] for row in events])
        self.assertTrue(all(row["outcome"] == "failure" and row["failure_fingerprint"] and row["evidence_digest"]
                            for row in events))
        all_data = self.path.read_text() + (controller / "events.jsonl").read_text() + (self.base / "events.jsonl").read_text()
        for fragment in (*[value for key, value in private.items() if isinstance(value, str)],
                         "PRIVATE EVENT", "PRIVATE TOKEN", SESSION, ERROR["scope"]):
            self.assertNotIn(fragment, all_data)
        if os.name != "nt":
            self.assertEqual(0o600, stat.S_IMODE(self.path.stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE(self.path.parent.stat().st_mode))

    def test_bridge_discovers_native_controller(self):
        for host, variable, relative in (
            ("hermes", "HERMES_HOME", "esra/data"),
            ("openclaw", "OPENCLAW_STATE_DIR", "esra"),
        ):
            with self.subTest(host=host):
                home = self.root / host
                controller = home / "esra-controller"
                controller.mkdir(parents=True)
                base = home / relative
                payload = {"session_id": SESSION, "event": "PostToolUse", **ERROR}
                with patch.dict(os.environ, {variable: str(home)}):
                    for _ in range(3):
                        joker.process_hook(host, payload, base, mode="tactical")
                records = [json.loads(row) for row in (controller / "events.jsonl").read_text().splitlines()]
                self.assertEqual(["tactical_stall", "tactical_escalate"], [row["event_type"] for row in records])
                self.assertEqual({host}, {row["host"] for row in records})

    def test_refuses_linked_state_and_backslash_scope(self):
        self.base.mkdir()
        joker_dir = self.base / "joker"
        target = self.root / "target"
        joker_dir.symlink_to(target, target_is_directory=True)
        with self.assertRaises(ValueError):
            self.hook()
        target.mkdir()
        with self.assertRaises(ValueError):
            self.hook()
        self.assertEqual([], list(target.iterdir()))
        joker_dir.unlink()
        self.hook()
        with self.assertRaises(ValueError):
            self.hook(edited=True, scope=r"a\..\outside.py")
        original = self.path.read_bytes()
        hardlink = target / "outside.json"
        os.link(self.path, hardlink)
        with self.assertRaises(ValueError):
            self.hook()
        self.assertEqual(original, hardlink.read_bytes())
        self.path.unlink()
        self.path.symlink_to(target / "missing.json")
        with self.assertRaises(ValueError):
            self.hook()
        self.assertFalse((target / "missing.json").exists())

    def test_cli_challenge_status_reset_and_prune(self):
        tactical = ("--data-dir", str(self.base), "--mode", "tactical")
        payload = {"sessionId": SESSION, "hookEventName": "SessionStart"}
        prime = self.invoke("esra_joker.py", ["hook"], *tactical, payload=payload)
        self.assertEqual((0, ""), (prime.returncode, prime.stderr))
        self.assertEqual("SessionStart", json.loads(prime.stdout)["hookSpecificOutput"]["hookEventName"])
        replay = self.invoke("esra_joker.py", ["hook"], *tactical, payload=payload)
        self.assertEqual((0, "", ""), (replay.returncode, replay.stdout, replay.stderr))
        for command in ("challenge", "status", "reset"):
            result = self.invoke("esra_joker.py", [command], "--data-dir", str(self.base), "--session", SESSION)
            self.assertEqual(0, result.returncode, result.stderr)
            reply = json.loads(result.stdout)
            expected = {"challenge": ("verdict", "PASS"), "status": ("joker_calls_used", 1), "reset": ("reset", 1)}
            key, value = expected[command]
            self.assertEqual(value, reply[key])
        self.assertFalse(self.path.exists())
        self.hook()
        expired = time.time() - RETENTION_SECONDS - 1
        os.utime(self.path, (expired, expired))
        self.hook("session_start", session_id="new-root")
        self.assertFalse(self.path.exists())

    def test_mcode_code_out_failures_ptc_exploration_and_config_fallback(self):
        # 1. Standalone run_code {"out": "...", "code": 1} populates recent_error_digests + last_failure
        fail_a = {"tool_name": "run_code", "tool_response": {"out": "AssertionError: -1 != 5", "code": 1}}
        self.assertEqual({}, self.hook(**fail_a))
        state = self.state()
        self.assertEqual(1, state["consecutive_failures"])
        self.assertIsNotNone(state["last_failure"])
        self.assertEqual(1, len(state["recent_error_digests"]))
        self.assertNotIn("AssertionError", self.path.read_text())

        # Second identical run_code failure triggers R1 Local without burning Beat 2
        beat1 = self.hook(**fail_a)
        self.assertEqual(("MISS", 1), (beat1["verdict"], beat1["round"]))
        self.assertEqual(1, self.state()["joker_calls_used"])

        # 2. Healthy PTC / bash exploration with novel output resets steps_without_delta; identical repeats trigger no-delta
        self.path.unlink()
        for idx in range(5):
            resp = {
                "content": [{"type": "text", "text": f"file_{idx}.py\nline {idx}"}],
                "details": {
                    "execution": {"status": "succeeded", "exitCode": 0},
                    "timing": {"commandTimerStartedAt": 1000 + idx},
                    "task_id": f"bg_{idx}",
                },
            }
            self.assertEqual({}, self.hook(tool_name="bash", tool_response=resp))
            # PTC parent wrapper referencing already-observed child must not double-count steps
            child_id = f"child-{idx}"
            self.assertEqual({}, self.hook(
                tool_name="bash",
                event_id=child_id,
                tool_response={"content": [{"type": "text", "text": f"read {idx}"}],
                               "details": {"execution": {"status": "succeeded", "exitCode": 0}}},
            ))
            self.assertEqual({}, self.hook(
                tool_name="run_code",
                event_id=f"parent-{idx}",
                tool_response={
                    "content": [{"type": "text", "text": json.dumps({"out": f"read {idx}"})}],
                    "details": {"ptc": {"version": 1, "child_calls": [{"child_tool_call_id": child_id}]}},
                },
            ))
        self.assertEqual(0, self.state()["steps_without_delta"])
        self.assertEqual(0, self.state()["joker_calls_used"])

        # Repeating identical bash output (despite different volatile timing/task_id):
        # first call records novel evidence; 3 subsequent identical repeats trigger no-delta
        for idx in range(4):
            same_resp = {
                "content": [{"type": "text", "text": "identical output"}],
                "details": {
                    "execution": {"status": "succeeded", "exitCode": 0},
                    "timing": {"commandTimerStartedAt": 9000 + idx},
                    "task_id": f"bg_repeat_{idx}",
                },
            }
            out = self.hook(tool_name="bash", tool_response=same_resp)
            if idx < 3:
                self.assertEqual({}, out)
            else:
                self.assertEqual("MISS", out["verdict"])
                self.assertEqual(0, self.state()["steps_without_delta"])

        # 3. Config fallback from MINIMAX_HOOKS_DATA to MINIMAX_HOOKS_DIR/esra/joker-config.json
        self.path.unlink()
        hooks_dir = self.root / "minimax-home"
        v2_data = hooks_dir / "v2" / "hook-data" / "user"
        esra_dir = hooks_dir / "esra"
        v2_data.mkdir(parents=True)
        esra_dir.mkdir(parents=True)
        (esra_dir / "joker-config.json").write_text('{"changed_scope_threshold": 2}')
        with patch.dict(os.environ, {"MINIMAX_HOOKS_DIR": str(hooks_dir)}):
            joker.process_hook("minimax", {"session_id": SESSION, "event": "post_tool", "edited": True, "scope": "a.py"}, v2_data, mode="tactical")
            joker.process_hook("minimax", {"session_id": SESSION, "event": "post_tool", "edited": True, "scope": "b.py"}, v2_data, mode="tactical")
            audit = joker.process_hook("minimax", {"session_id": SESSION, "event": "pre_stop"}, v2_data, mode="tactical")
            self.assertEqual("pre_done_audit", audit["kind"])
            self.assertEqual("PASS", audit["verdict"])

    def test_ptc_partial_child_delivery_outer_zero_masking_and_independent_failure(self):
        # 1. Partial child delivery: child #1 observed, child #2 unobserved (failed) -> must NOT drop wrapper
        self.hook(tool_name="bash", event_id="child-obs-1", tool_response={"content": [{"type": "text", "text": "ok"}], "details": {"execution": {"exitCode": 0}}})
        self.hook(
            tool_name="run_code",
            event_id="parent-partial",
            tool_response={
                "content": [{"type": "text", "text": json.dumps({"out": "caught child 2 error", "code": 0})}],
                "details": {
                    "ptc": {
                        "version": 1,
                        "child_calls": [
                            {"child_tool_call_id": "child-obs-1"},
                            {"child_tool_call_id": "child-unobs-2"},
                        ],
                        "retained_facts": [
                            {"kind": "bash_exit", "child_tool_call_id": "child-unobs-2", "exit_code": 2}
                        ],
                    }
                },
            },
        )
        state = self.state()
        self.assertEqual(1, state["consecutive_failures"])
        self.assertIsNotNone(state["last_failure"])
        self.assertEqual(1, len(state["recent_error_digests"]))

        # 2. Observed child failed with exit_code=1, AND outer run_code fails independently -> NOT suppressed
        self.path.unlink()
        self.hook(
            tool_name="bash",
            event_id="child-fail-obs",
            tool_response={
                "content": [{"type": "text", "text": "child fail"}],
                "details": {"is_error": True, "execution": {"status": "failed", "exitCode": 1}},
            },
        )
        first_fail = self.state()["last_failure"]
        self.hook(
            tool_name="run_code",
            event_id="parent-indep-fail",
            tool_response={
                "content": [{"type": "text", "text": json.dumps({"out": "post-process error", "code": 7, "error": "TypeError"})}],
                "details": {
                    "ptc": {
                        "version": 1,
                        "child_calls": [{"child_tool_call_id": "child-fail-obs"}],
                        "retained_facts": [{"kind": "bash_exit", "child_tool_call_id": "child-fail-obs", "exit_code": 1}],
                    }
                },
            },
        )
        after = self.state()
        self.assertNotEqual(first_fail, after["last_failure"])
        self.assertEqual(2, len(after["recent_error_digests"]))

        # 3. Observed child failed (exit_code=1) and outer run_code has independent details.execution.exitCode=7
        #    with no status="failed", no explicit error, and no outer code -> MUST NOT be suppressed
        self.path.unlink()
        self.hook(
            tool_name="bash",
            event_id="child-fail-obs-2",
            tool_response={
                "content": [{"type": "text", "text": "child fail"}],
                "details": {"is_error": True, "execution": {"status": "failed", "exitCode": 1}},
            },
        )
        obs_fail = self.state()["last_failure"]
        self.hook(
            tool_name="run_code",
            event_id="parent-exec-exit7",
            tool_response={
                "content": [{"type": "text", "text": "wrapper failed in execution"}],
                "details": {
                    "execution": {"exitCode": 7},
                    "ptc": {
                        "version": 1,
                        "child_calls": [{"child_tool_call_id": "child-fail-obs-2"}],
                        "retained_facts": [{"kind": "bash_exit", "child_tool_call_id": "child-fail-obs-2", "exit_code": 1}],
                    },
                },
            },
        )
        after_exec = self.state()
        self.assertNotEqual(obs_fail, after_exec["last_failure"])
        self.assertEqual(2, len(after_exec["recent_error_digests"]))

    def test_cross_host_read_json_content_is_not_treated_as_failure(self):
        for host in ("minimax", "openai", "hermes"):
            for payload in (
                '{"code": 404, "error": "example"}',
                {"content": [{"type": "text", "text": '{"code": 404, "error": "example"}'}]},
            ):
                with self.subTest(host=host, payload=type(payload).__name__):
                    base = self.root / f"host-{host}-{type(payload).__name__}"
                    decision = joker.process_hook(
                        host,
                        {
                            "session_id": SESSION,
                            "event": "post_tool",
                            "tool_name": "Read",
                            "scope": "docs/sample.json",
                            "tool_response": payload,
                        },
                        base,
                        mode="tactical",
                    )
                    self.assertEqual({}, decision)
                    state_path = base / "joker" / (digest((host, SESSION)) + ".json")
                    state = json.loads(state_path.read_text())
                    self.assertEqual(0, state["consecutive_failures"])
                    self.assertIsNone(state["last_failure"])
                    self.assertEqual(0, state["steps_without_delta"])
                    self.assertEqual(1, len(state["investigation_digests"]))

        # Successful mcode bash reading JSON stdout (e.g., cat sample.json) must not decode stdout as {out, code}
        bash_base = self.root / "minimax-bash-cat-json"
        bash_decision = joker.process_hook(
            "minimax",
            {
                "session_id": SESSION,
                "event": "post_tool",
                "tool_name": "bash",
                "tool_input": {"command": "cat sample.json"},
                "tool_response": {
                    "content": [{"type": "text", "text": '{"code":404,"error":"example"}'}],
                    "details": {"execution": {"status": "succeeded", "exitCode": 0}},
                },
            },
            bash_base,
            mode="tactical",
        )
        self.assertEqual({}, bash_decision)
        bash_state = json.loads((bash_base / "joker" / (digest(("minimax", SESSION)) + ".json")).read_text())
        self.assertEqual(0, bash_state["consecutive_failures"])
        self.assertIsNone(bash_state["last_failure"])
        self.assertEqual(0, bash_state["steps_without_delta"])
        self.assertEqual(1, len(bash_state["investigation_digests"]))

    def test_openai_codex_format_output_apply_patch_and_codex_home_precedence(self):
        codex_home = self.root / "codex-home"
        with patch.dict(os.environ, {"CODEX_HOME": str(codex_home)}, clear=True):
            self.assertEqual(codex_home / "esra", resolve_data_dir("openai"))
        base = codex_home / "esra"
        prime = joker.process_hook("openai", {"session_id": SESSION, "hook_event_name": "SessionStart"}, base, mode="tactical")
        self.assertEqual(
            {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "Joker may challenge a proven stall or risky completion. The worker keeps execution ownership."}},
            joker.format_host_output("openai", "session_start", prime),
        )
        # Multi-file apply_patch extracts both scopes (and triggers UI pre-done audit on Stop)
        patch_cmd = "*** Begin Patch\n*** Update File: src/app.py\n@@\n+x\n*** Update File: src/ui.css\n@@\n+y\n*** End Patch"
        joker.process_hook(
            "openai",
            {"session_id": SESSION, "hook_event_name": "PostToolUse", "tool_name": "apply_patch",
             "tool_input": {"command": patch_cmd}, "tool_response": "Exit code: 0\n"},
            base, mode="tactical",
        )
        state = json.loads((base / "joker" / (digest(("openai", SESSION)) + ".json")).read_text())
        self.assertEqual(2, len(state["changed_scope_digests"]))
        self.assertTrue(state["ui_touched"])
        joker.process_hook(
            "openai",
            {"session_id": SESSION, "hook_event_name": "PostToolUse", "check_passed": False, "error_class": "check"},
            base, mode="tactical",
        )
        # stop_hook_active=False emits decision=block; stop_hook_active=True never blocks
        block_dec = joker.process_hook(
            "openai", {"session_id": SESSION, "hook_event_name": "Stop", "stop_hook_active": False},
            base, mode="tactical",
        )
        block_out = joker.format_host_output("openai", "pre_stop", block_dec)
        self.assertEqual("block", block_out["decision"])
        self.assertIn("reason", block_out)
        self.assertEqual({"systemMessage": block_out["systemMessage"]},
                         joker.format_host_output("openai", "pre_stop", {**block_dec, "stop_hook_active": True}))

    def test_antigravity_tool_call_exit_codes_and_deferred_preinvocation(self):
        plugin_data = self.root / "agy-plugin-data"
        with patch.dict(os.environ, {"PLUGIN_DATA": str(plugin_data)}, clear=True):
            self.assertEqual(plugin_data, resolve_data_dir("antigravity"))
        base = plugin_data
        prime = joker.process_hook("antigravity", {"conversationId": SESSION, "hookEventName": "SessionStart"}, base, mode="tactical")
        self.assertEqual(
            {"injectSteps": [{"systemMessage": {"systemMessage": "Joker may challenge a proven stall or risky completion. The worker keeps execution ownership."}}]},
            joker.format_host_output("antigravity", "session_start", prime),
        )
        # Successful read_file and exit-0 run_command containing error prose must NOT record failures.
        for idx, (tool_name, args, result_text) in enumerate((
            ("read_file", {"Path": "sample.json"}, 'Showing lines 1-1 of 1\n1: {"code": 404, "error": "example"}'),
            ("run_command", {"CommandLine": "cat sample.json"}, 'Command exited with code 0.\n\nCommand output:\n{"error":"example"}\n'),
        )):
            dec = joker.process_hook(
                "antigravity",
                {
                    "conversationId": SESSION, "hookEventName": "PostToolUse", "stepIdx": idx,
                    "toolCall": {"id": f"tc_{idx}", "name": tool_name, "args": args},
                    "result": result_text, "error": "",
                },
                base, mode="tactical",
            )
            self.assertEqual({}, dec)
        mid = json.loads((base / "joker" / (digest(("antigravity", SESSION)) + ".json")).read_text())
        self.assertEqual((0, 0, 2), (mid["consecutive_failures"], mid["steps_without_delta"], len(mid["investigation_digests"])))

        # Two identical failing run_command calls (empty error, code 2 in result) queue pending_injections for PreInvocation.
        for idx in range(2):
            fail_dec = joker.process_hook(
                "antigravity",
                {
                    "conversationId": SESSION, "rootConversationId": SESSION,
                    "hookEventName": "PostToolUse", "stepIdx": 10 + idx,
                    "toolCall": {"id": f"fail_{idx}", "name": "run_command", "args": {"CommandLine": "pytest"}},
                    "result": f"Command exited with code 2.\n\nCommand output:\nAssertionError in 0.00{idx + 1}s\n",
                    "error": "",
                },
                base, mode="tactical",
            )
            self.assertEqual({}, joker.format_host_output("antigravity", "post_tool", fail_dec))
        deliver = joker.process_hook(
            "antigravity",
            {"conversationId": SESSION, "hookEventName": "PreInvocation", "invocationNum": 1},
            base, mode="tactical",
        )
        deliver_out = joker.format_host_output("antigravity", "user_prompt", deliver)
        self.assertIn("R1 Local", deliver_out["injectSteps"][0]["systemMessage"]["systemMessage"])
        self.assertEqual("", deliver_out["terminationBehavior"])
        # Second PreInvocation must not re-inject the same message.
        self.assertEqual({}, joker.process_hook(
            "antigravity", {"conversationId": SESSION, "hookEventName": "PreInvocation", "invocationNum": 2},
            base, mode="tactical",
        ))

        # Subagent sharing rootConversationId edits UI via edit_file + failed_check -> Stop decision=continue when !continuationActive.
        sub_id = "subagent-conv-9"
        joker.process_hook(
            "antigravity",
            {
                "conversationId": sub_id, "rootConversationId": SESSION,
                "hookEventName": "PostToolUse", "stepIdx": 20, "check_passed": False,
                "toolCall": {"id": "chk_1", "name": "run_command", "args": {"CommandLine": "pytest"}},
                "result": "Command exited with code 1.\n", "error": "",
            },
            base, mode="tactical",
        )
        joker.process_hook(
            "antigravity",
            {
                "conversationId": sub_id, "rootConversationId": SESSION,
                "hookEventName": "PostToolUse", "stepIdx": 21,
                "toolCall": {"id": "ed_1", "name": "edit_file", "args": {"Path": "src/view.css"}},
                "result": "Made 1 replacement.", "error": "",
            },
            base, mode="tactical",
        )
        stop_dec = joker.process_hook(
            "antigravity",
            {"conversationId": SESSION, "hookEventName": "Stop", "continuationActive": False},
            base, mode="tactical",
        )
        stop_out = joker.format_host_output("antigravity", "pre_stop", stop_dec)
        self.assertEqual("continue", stop_out["decision"])
        self.assertIn("R3 Meta", stop_out["reason"])
        self.assertEqual({}, joker.format_host_output("antigravity", "pre_stop", {**stop_dec, "stop_hook_active": True}))
        final = json.loads((base / "joker" / (digest(("antigravity", SESSION)) + ".json")).read_text())
        self.assertTrue(final["ui_touched"])
        self.assertEqual(2, final["joker_calls_used"])

    def test_hermes_tactical_hooks_terminal_json_patch_and_pre_verify(self):
        hermes_session = "20261214_hermes_joker"
        base = self.base
        config_path = base / "joker-config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps({
            "allow_network_joker": False,
            "max_joker_calls": 2,
            "changed_scope_threshold": 4,
        }))

        joker.process_hook("hermes", {"hook_event_name": "on_session_start", "session_id": hermes_session}, base, mode="tactical")

        # First read records novel evidence; 3 subsequent identical repeats trigger Beat 1 MISS + reset.
        for idx in range(4):
            res = joker.process_hook(
                "hermes",
                {
                    "hook_event_name": "transform_tool_result",
                    "session_id": hermes_session,
                    "tool_call_id": f"read_{idx}",
                    "tool_name": "terminal",
                    "args": {"command": "cat file.py"},
                    "result": json.dumps({"output": "same content", "exit_code": 0, "error": None}),
                    "status": "ok",
                },
                base, mode="tactical", config_path=config_path,
            )
            if idx < 3:
                self.assertEqual({}, res)
            else:
                self.assertEqual("MISS", res["verdict"])
                out = joker.format_host_output("hermes", "post_tool", res)
                self.assertIn("R1 Local", out["append_text"])

        # Same terminal JSON failing twice triggers repeat-failure Beat 2 (ESCALATE).
        for idx in range(2):
            ev = {
                "hook_event_name": "transform_tool_result",
                "session_id": hermes_session,
                "tool_call_id": f"fail_{idx}",
                "tool_name": "terminal",
                "args": {"command": "pytest"},
                "result": json.dumps({"output": "FAILED test_a", "exit_code": 1, "error": None}),
                "status": "error",
                "error_type": "tool_error",
                "error_message": "exit 1",
                "cwd": "/tmp/ws",
            }
            dec = joker.process_hook("hermes", ev, base, mode="tactical", config_path=config_path)
        self.assertEqual("ESCALATE", dec["verdict"])

        # Lock nudge from pre_tool_call queues notice for pre_llm_call.
        edit_ev = {
            "hook_event_name": "transform_tool_result",
            "session_id": hermes_session,
            "tool_call_id": "patch_1",
            "tool_name": "patch",
            "args": {"mode": "patch", "patch": "*** Begin Patch\n*** Update File: src/ui.css\n"},
            "result": json.dumps({"success": True}),
            "status": "ok",
            "cwd": "/tmp/ws",
        }
        joker.process_hook("hermes", edit_ev, base, mode="tactical", config_path=config_path)
        deliver = joker.process_hook(
            "hermes",
            {"hook_event_name": "pre_llm_call", "session_id": hermes_session, "parent_session_id": ""},
            base, mode="tactical", config_path=config_path,
        )
        self.assertEqual({}, deliver)  # lock_nudge only runs before budget exhaustion

        # Fresh session validates pre_tool_call lock_nudge -> pre_llm_call + pre_verify.
        sess2 = "hermes-lock-verify"
        joker.process_hook("hermes", {"hook_event_name": "on_session_start", "session_id": sess2}, base, mode="tactical")
        for idx in range(2):
            joker.process_hook(
                "hermes",
                {
                    "hook_event_name": "transform_tool_result",
                    "session_id": sess2,
                    "tool_call_id": f"f_{idx}",
                    "tool_name": "patch",
                    "args": {"mode": "replace", "path": "src/app.css"},
                    "result": json.dumps({"success": False, "error": "no match"}),
                    "status": "error",
                    "error_message": "no match",
                },
                base, mode="tactical", config_path=config_path,
            )
        # Re-editing locked src/app.css via pre_tool_call queues lock nudge for pre_llm_call.
        joker.process_hook(
            "hermes",
            {
                "hook_event_name": "pre_tool_call",
                "session_id": sess2,
                "tool_call_id": "pre_1",
                "tool_name": "write_file",
                "args": {"path": "src/app.css", "content": "body {}"},
            },
            base, mode="tactical", config_path=config_path,
        )
        llm_in = joker.process_hook("hermes", {"hook_event_name": "pre_llm_call", "session_id": sess2}, base, mode="tactical")
        llm_out = joker.format_host_output("hermes", "user_prompt", llm_in)
        self.assertIn("exclusion", llm_out["context"])

        # Pending failed check + UI edit via pre_verify escalates at attempt=0, suppressed at attempt=1.
        joker.process_hook(
            "hermes",
            {
                "hook_event_name": "transform_tool_result",
                "session_id": sess2,
                "tool_call_id": "chk_1",
                "tool_name": "terminal",
                "args": {"command": "pytest"},
                "result": json.dumps({"output": "1 failed", "exit_code": 1}),
                "status": "error",
                "check_passed": False,
            },
            base, mode="tactical", config_path=config_path,
        )
        stop_dec = joker.process_hook(
            "hermes",
            {"hook_event_name": "pre_verify", "session_id": sess2, "attempt": 0, "changed_paths": ["src/app.css"]},
            base, mode="tactical", config_path=config_path,
        )
        stop_out = joker.format_host_output("hermes", "pre_stop", stop_dec)
        self.assertEqual("continue", stop_out["action"])
        self.assertIn("Joker budget exhausted", stop_out["message"])
        stop_retry = joker.process_hook(
            "hermes",
            {"hook_event_name": "pre_verify", "session_id": sess2, "attempt": 1, "changed_paths": ["src/app.css"]},
            base, mode="tactical", config_path=config_path,
        )
        self.assertEqual({}, joker.format_host_output("hermes", "pre_stop", stop_retry))

        # Durable snake_case tool_call_id normalization & replay dedup
        ev_snake = normalize_hook_event(
            "hermes",
            {"hook_event_name": "transform_tool_result", "session_id": "s-snake", "tool_call_id": "tc_snake_1", "tool_name": "terminal"},
        )
        self.assertEqual("tc_snake_1", ev_snake["event_id"])
        sess_dup = "hermes-durable-dedup"
        fail_base = {
            "hook_event_name": "transform_tool_result",
            "session_id": sess_dup,
            "tool_name": "terminal",
            "args": {"command": "pytest"},
            "result": json.dumps({"output": "fail", "exit_code": 1}),
            "status": "error",
        }
        self.assertEqual({}, joker.process_hook("hermes", {**fail_base, "tool_call_id": "id_1"}, base, mode="tactical", config_path=config_path))
        self.assertEqual({}, joker.process_hook("hermes", {**fail_base, "tool_call_id": "id_1"}, base, mode="tactical", config_path=config_path))
        beat1 = joker.process_hook("hermes", {**fail_base, "tool_call_id": "id_2"}, base, mode="tactical", config_path=config_path)
        self.assertEqual("MISS", beat1["verdict"])

    def test_opencode_shell_exit_tool_errors_and_deferred_prompt(self):
        oc_session = "ses_opencode_test_1"
        base = self.base
        config_path = base / "joker-config.json"
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(json.dumps({
            "allow_network_joker": False,
            "max_joker_calls": 2,
            "changed_scope_threshold": 4,
        }))

        joker.process_hook("opencode", {"hook_event_name": "session.execution.started", "sessionID": oc_session}, base, mode="tactical")

        # Repeated identical shell read-only outputs ignore wallTimeSeconds jitter and hit Beat 1 MISS
        for idx in range(4):
            res = joker.process_hook(
                "opencode",
                {
                    "hook_event_name": "tool.execute.after",
                    "sessionID": oc_session,
                    "callID": f"oc_read_{idx}",
                    "tool": "shell",
                    "input": {"command": "cat file.py"},
                    "status": "completed",
                    "result": {
                        "output": {"exitCode": 0, "wallTimeSeconds": 0.1 + idx, "output": "same text\n"},
                        "content": [{"type": "text", "text": "same text\n"}, {"type": "text", "text": "Exit code: 0"}],
                        "metadata": {"exit": 0},
                    },
                },
                base, mode="tactical", config_path=config_path,
            )
            if idx < 3:
                self.assertEqual({}, res)
            else:
                self.assertEqual("MISS", res["verdict"])
                out = joker.format_host_output("opencode", "post_tool", res)
                self.assertIn("R1 Local", out["append_text"])

        # Tool error without result.content (status="error") queues notice for session.prompt
        sess2 = "ses_opencode_test_2"
        joker.process_hook("opencode", {"hook_event_name": "session.execution.started", "sessionID": sess2}, base, mode="tactical")
        for idx in range(2):
            joker.process_hook(
                "opencode",
                {
                    "hook_event_name": "tool.execute.after",
                    "sessionID": sess2,
                    "callID": f"oc_err_{idx}",
                    "tool": "write",
                    "input": {"path": "src/ui.css", "content": "a{}"},
                    "status": "error",
                    "error": {"_tag": "Tool.Error", "message": "Invalid arguments"},
                },
                base, mode="tactical", config_path=config_path,
            )
        prompt_dec = joker.process_hook(
            "opencode", {"hook_event_name": "session.prompt", "sessionID": sess2}, base, mode="tactical",
        )
        prompt_out = joker.format_host_output("opencode", "user_prompt", prompt_dec)
        self.assertIn("R1 Local", prompt_out["prompt_append"])
        self.assertEqual({}, joker.process_hook("opencode", {"hook_event_name": "session.prompt", "sessionID": sess2}, base, mode="tactical"))

    def test_cline_tool_errors_and_context_modification(self):
        cline_task = "conv_cline_test_1"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            config_path = base / "joker-config.json"
            config_path.write_text(json.dumps({"allow_network_joker": False, "max_joker_calls": 2}))
            prime = joker.process_hook(
                "cline",
                {"hookName": "agent_start", "taskId": cline_task, "workspaceRoots": [directory]},
                base, mode="tactical", config_path=config_path,
            )
            self.assertEqual({"kind": "prime"}, prime)
            self.assertEqual({}, joker.format_host_output("cline", "session_start", prime))
            # run_commands non-zero exit with postToolUse.success == True (real Cline 3.0.76 envelope)
            res1 = joker.process_hook(
                "cline",
                {
                    "hookName": "tool_result",
                    "taskId": cline_task,
                    "workspaceRoots": [directory],
                    "tool_result": {
                        "id": "call_cline_1",
                        "name": "run_commands",
                        "input": {"commands": ["pytest -q"]},
                        "output": [{
                            "query": "pytest -q",
                            "result": "[Command exited with code 1]",
                            "error": "Command exited with code 1",
                            "success": False,
                        }],
                        "durationMs": 51,
                    },
                    "postToolUse": {"toolName": "run_commands", "success": True, "executionTimeMs": 51},
                },
                base, mode="tactical", config_path=config_path,
            )
            self.assertEqual({}, res1)
            res2 = joker.process_hook(
                "cline",
                {
                    "hookName": "tool_result",
                    "taskId": cline_task,
                    "workspaceRoots": [directory],
                    "tool_result": {
                        "id": "call_cline_2",
                        "name": "run_commands",
                        "input": {"commands": ["pytest -q"]},
                        "output": [{
                            "query": "pytest -q",
                            "result": "[Command exited with code 1]",
                            "error": "Command exited with code 1",
                            "success": False,
                        }],
                        "durationMs": 52,
                    },
                    "postToolUse": {"toolName": "run_commands", "success": True, "executionTimeMs": 52},
                },
                base, mode="tactical", config_path=config_path,
            )
            self.assertEqual("stall_breaker", res2["kind"])
            out2 = joker.format_host_output("cline", "post_tool", res2)
            self.assertEqual(False, out2["cancel"])
            self.assertIn("R1 Local", out2["contextModification"])

            # Healthy read_files and editor view (must NOT count as edits; view resets/tracks progress without triggering edit)
            editor_view = joker.process_hook(
                "cline",
                {
                    "hookName": "tool_result",
                    "taskId": cline_task,
                    "workspaceRoots": [directory],
                    "tool_result": {
                        "id": "call_cline_view",
                        "name": "editor",
                        "input": {"path": "app.py", "command": "view"},
                        "output": "1 | ok",
                    },
                },
                base, mode="tactical", config_path=config_path,
            )
            self.assertEqual({}, editor_view)
            # First submit_and_exit failure updates error state; second triggers Beat 2 even when tool_result.error == "[object Object]"
            submit_err_payload = {
                "hookName": "tool_result",
                "taskId": cline_task,
                "workspaceRoots": [directory],
                "tool_result": {
                    "id": "call_cline_3",
                    "name": "submit_and_exit",
                    "output": {"error": "Invalid input: summary required"},
                    "error": "[object Object]",
                },
                "postToolUse": {"toolName": "submit_and_exit", "success": False},
            }
            self.assertEqual({}, joker.process_hook("cline", submit_err_payload, base, mode="tactical", config_path=config_path))
            submit_err_payload2 = json.loads(json.dumps(submit_err_payload))
            submit_err_payload2["tool_result"]["id"] = "call_cline_4"
            res4 = joker.process_hook("cline", submit_err_payload2, base, mode="tactical", config_path=config_path)
            self.assertEqual("stall_breaker", res4["kind"])
            self.assertEqual("ESCALATE", res4["verdict"])
            out4 = joker.format_host_output("cline", "post_tool", res4)
            self.assertEqual(False, out4["cancel"])
            self.assertIn("R3 Meta", out4["contextModification"])
            # Also verify output.error superseded "[object Object]" placeholder
            submit_err_digest = joker.digest(("other", "submit_and_exit", "invalid input: summary required"))
            self.assertEqual(submit_err_digest, res4["evidence_ref"])

    def test_cline_read_files_exit_literal_not_error_and_exploration_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            config_path = base / "joker-config.json"
            config_path.write_text(json.dumps({"allow_network_joker": False, "max_joker_calls": 2}))

            # P1: Healthy read_files whose content literally contains "Command exited with code 1"
            # must NOT trigger a failure or Joker challenge.
            task_read = "conv_cline_read_literal"
            joker.process_hook("cline", {"hookName": "agent_start", "taskId": task_read}, base, mode="tactical", config_path=config_path)
            for idx, fname in enumerate(("notes1.log", "notes2.log"), start=1):
                res = joker.process_hook(
                    "cline",
                    {
                        "hookName": "tool_result",
                        "taskId": task_read,
                        "workspaceRoots": [directory],
                        "tool_result": {
                            "id": f"call_read_{idx}",
                            "name": "read_files",
                            "input": {"paths": [fname]},
                            "output": [{
                                "query": fname,
                                "result": f"1 | sample log: Command exited with code 1\n2 | [Command exited with code 2]",
                                "success": True,
                            }],
                            "durationMs": 10 + idx,
                        },
                        "postToolUse": {"toolName": "read_files", "success": True},
                    },
                    base, mode="tactical", config_path=config_path,
                )
                self.assertEqual({}, res)
            read_state = joker._inspect(base, "cline", task_read, reset=False)
            self.assertIsNone(read_state["last_failure"])
            self.assertEqual(0, read_state["joker_calls_used"])
            self.assertEqual(0, read_state["steps_without_delta"])

            # P2a: Three distinct healthy editor(command="view") observations count as novel progress.
            task_view = "conv_cline_editor_view"
            joker.process_hook("cline", {"hookName": "agent_start", "taskId": task_view}, base, mode="tactical", config_path=config_path)
            for idx, target_file in enumerate(("a.py", "b.py", "c.py"), start=1):
                view_res = joker.process_hook(
                    "cline",
                    {
                        "hookName": "tool_result",
                        "taskId": task_view,
                        "workspaceRoots": [directory],
                        "tool_result": {
                            "id": f"call_view_{idx}",
                            "name": "editor",
                            "input": {"command": "view", "path": target_file},
                            "output": f"1 | def fn_{idx}(): return {idx}",
                            "durationMs": 15 + idx,
                        },
                        "postToolUse": {"toolName": "editor", "success": True},
                    },
                    base, mode="tactical", config_path=config_path,
                )
                self.assertEqual({}, view_res)
            view_state = joker._inspect(base, "cline", task_view, reset=False)
            self.assertEqual(0, view_state["steps_without_delta"])
            self.assertEqual(0, view_state["joker_calls_used"])
            self.assertEqual(3, len(view_state["investigation_digests"]))
            self.assertEqual([], view_state["changed_scope_digests"])

            # P2b: Repeated identical read_files with varying id/durationMs/startedAt/endedAt
            # must NOT masquerade as novel evidence; 4th read reaches steps_without_delta == 3 -> no-delta Beat 1.
            task_dup = "conv_cline_dup_read"
            joker.process_hook("cline", {"hookName": "agent_start", "taskId": task_dup}, base, mode="tactical", config_path=config_path)
            nodelta_decision = {}
            for idx in range(1, 5):
                nodelta_decision = joker.process_hook(
                    "cline",
                    {
                        "hookName": "tool_result",
                        "taskId": task_dup,
                        "workspaceRoots": [directory],
                        "tool_result": {
                            "id": f"call_dup_{idx}",
                            "name": "read_files",
                            "input": {"paths": ["same.py"]},
                            "output": [{"query": "same.py", "result": "1 | unchanged = True", "success": True}],
                            "durationMs": 20 * idx,
                            "startedAt": f"2026-12-14T00:00:0{idx}Z",
                            "endedAt": f"2026-12-14T00:00:1{idx}Z",
                        },
                        "postToolUse": {"toolName": "read_files", "success": True, "executionTimeMs": 20 * idx},
                    },
                    base, mode="tactical", config_path=config_path,
                )
                if idx < 4:
                    self.assertEqual({}, nodelta_decision)
            self.assertEqual("stall_breaker", nodelta_decision["kind"])
            self.assertEqual("MISS", nodelta_decision["verdict"])
            nodelta_out = joker.format_host_output("cline", "post_tool", nodelta_decision)
            self.assertEqual(False, nodelta_out["cancel"])
            self.assertIn("R1 Local", nodelta_out["contextModification"])


if __name__ == "__main__":
    unittest.main()
