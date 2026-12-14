import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "adapters/opencode/install.sh"
NODE = shutil.which("node")

RUNNER_JS = r"""
import { pathToFileURL } from "node:url";

const input = JSON.parse(process.env.ESRA_TEST_INPUT);
const mod = await import(pathToFileURL(input.pluginPath).href);
const plugin = mod.default;

const addedSkills = [];
const toolHooks = {};
const sessionHooks = {};
let eventIteratorCalled = false;

const ctx = {
  location: { directory: input.workspace },
  skill: {
    async transform(fn) {
      await fn({
        list: () => [{ id: "opencode" }],
        add: (s) => addedSkills.push(s),
      });
    },
  },
  event: {
    subscribe() {
      eventIteratorCalled = true;
      return {
        async *[Symbol.asyncIterator]() {
          for (const ev of input.events || []) {
            yield ev;
          }
        },
      };
    },
  },
  session: {
    async hook(name, fn) {
      sessionHooks[name] = fn;
    },
  },
  tool: {
    async hook(name, fn) {
      toolHooks[name] = fn;
    },
  },
};

await plugin.setup(ctx);
// Allow async event loop to drain queued mock events cleanly.
await new Promise((r) => setTimeout(r, 150));

const results = [];
for (const step of input.steps || []) {
  if (step.kind === "prompt" && sessionHooks.prompt) {
    const arg = { sessionID: step.sessionID, messageID: step.messageID, prompt: { text: step.text } };
    await sessionHooks.prompt(arg);
    results.push({ kind: "prompt", text: arg.prompt.text });
  } else if (step.kind === "before" && toolHooks["execute.before"]) {
    await toolHooks["execute.before"](step.arg);
    results.push({ kind: "before" });
  } else if (step.kind === "after" && toolHooks["execute.after"]) {
    const arg = JSON.parse(JSON.stringify(step.arg));
    await toolHooks["execute.after"](arg);
    results.push({ kind: "after", content: arg.result?.content || null });
  }
}

console.log(JSON.stringify({
  id: plugin.id,
  skills: addedSkills.map((s) => s.id),
  eventIteratorCalled,
  results,
}));
"""


@unittest.skipUnless(NODE, "node is required for OpenCode plugin JS integration tests")
class OpenCodePluginTests(unittest.TestCase):
    def _run_plugin(self, plugin_path: Path, workspace: Path, payload: dict, env_overrides: dict | None = None) -> dict:
        env = {**os.environ, "ESRA_PYTHON": os.sys.executable, "ESRA_TEST_INPUT": json.dumps({
            "pluginPath": str(plugin_path),
            "workspace": str(workspace),
            **payload,
        })}
        if env_overrides:
            env.update(env_overrides)
        proc = subprocess.run(
            [NODE, "--input-type=module", "-e", RUNNER_JS],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(0, proc.returncode, proc.stderr + proc.stdout)
        return json.loads(proc.stdout)

    def test_opencode_v2_observational_and_tactical_plugin_bridge(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cfg_home = root / "cfg"
            proj = root / "proj"
            competing = root / "competing"
            cfg_home.mkdir()
            proj.mkdir()
            competing.mkdir()

            # 1. Fresh user observational install
            env = {**os.environ, "OPENCODE_CONFIG_HOME": str(cfg_home)}
            r_obs = subprocess.run(
                ["sh", str(INSTALLER), "--user", "--profile", "observational"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, r_obs.returncode, r_obs.stderr)
            obs_out = self._run_plugin(cfg_home / "plugin/esra-agents.js", proj, {
                "events": [
                    {"type": "session.execution.started", "data": {"sessionID": "OC-RAW-OBS"}},
                    {"type": "session.execution.succeeded", "data": {"sessionID": "OC-RAW-OBS"}},
                ],
                "steps": [
                    {"kind": "prompt", "sessionID": "OC-RAW-OBS", "messageID": "m1", "text": "PRIVATE_PROMPT"},
                    {"kind": "before", "arg": {"tool": "shell", "sessionID": "OC-RAW-OBS", "id": "c1", "input": {"command": "SECRET_CMD"}}},
                    {"kind": "after", "arg": {
                        "tool": "shell", "sessionID": "OC-RAW-OBS", "id": "c1",
                        "input": {"command": "SECRET_CMD"}, "status": "completed",
                        "result": {"output": {"exitCode": 1, "output": "ERR"}, "content": [{"type": "text", "text": "ERR"}]},
                    }},
                ],
            }, env_overrides={"ESRA_DATA_DIR": str(competing)})
            self.assertEqual("esra-agents", obs_out["id"])
            self.assertEqual(6, len(obs_out["skills"]))
            self.assertIn("esra-joker", obs_out["skills"])
            self.assertEqual("PRIVATE_PROMPT", obs_out["results"][0]["text"])
            self.assertEqual([{"type": "text", "text": "ERR"}], obs_out["results"][2]["content"])
            obs_events = (cfg_home / "esra/events.jsonl").read_text(encoding="utf-8")
            self.assertIn("tool.execute.after", obs_events)
            self.assertIn("session.execution.succeeded", obs_events)
            for secret in ("OC-RAW-OBS", "PRIVATE_PROMPT", "SECRET_CMD"):
                self.assertNotIn(secret, obs_events)
            self.assertFalse((cfg_home / "esra/joker").exists())
            self.assertFalse((competing / "events.jsonl").exists())

            # 2. Project-local tactical install resists competing env overrides and injects inline + deferred notices
            r_tact = subprocess.run(
                ["sh", str(INSTALLER), "--project", str(proj), "--profile", "tactical"],
                env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(0, r_tact.returncode, r_tact.stderr)
            tact_out = self._run_plugin(proj / ".opencode/plugin/esra-agents.js", proj, {
                "events": [{"type": "session.execution.started", "data": {"sessionID": "oc-tact-1"}}],
                "steps": [
                    # Replay same failing callID -> only counted once, no Beat 1 yet
                    {"kind": "after", "arg": {
                        "tool": "shell", "sessionID": "oc-tact-1", "id": "tc_same",
                        "input": {"command": "pytest"}, "status": "completed",
                        "result": {"output": {"exitCode": 1, "output": "FAIL a"}, "content": [{"type": "text", "text": "FAIL a"}]},
                    }},
                    {"kind": "after", "arg": {
                        "tool": "shell", "sessionID": "oc-tact-1", "id": "tc_same",
                        "input": {"command": "pytest"}, "status": "completed",
                        "result": {"output": {"exitCode": 1, "output": "FAIL a"}, "content": [{"type": "text", "text": "FAIL a"}]},
                    }},
                    # Second distinct callID -> Beat 1 inline append into result.content
                    {"kind": "after", "arg": {
                        "tool": "shell", "sessionID": "oc-tact-1", "id": "tc_two",
                        "input": {"command": "pytest"}, "status": "completed",
                        "result": {"output": {"exitCode": 1, "output": "FAIL a"}, "content": [{"type": "text", "text": "FAIL a"}]},
                    }},
                ],
            }, env_overrides={"ESRA_DATA_DIR": str(competing), "OPENCODE_CONFIG_HOME": str(cfg_home)})
            third_content = tact_out["results"][2]["content"]
            self.assertEqual(2, len(third_content))
            self.assertIn("[ESRA Joker]", third_content[1]["text"])
            self.assertIn("R1 Local", third_content[1]["text"])
            self.assertTrue((proj / ".opencode/esra/events.jsonl").is_file())
            self.assertTrue((proj / ".opencode/esra/joker").is_dir())
            self.assertFalse((competing / "events.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
