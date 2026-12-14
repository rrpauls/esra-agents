import { execFileSync } from "node:child_process";
import { existsSync, lstatSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const PLUGIN_DIR = dirname(fileURLToPath(import.meta.url));
const CANDIDATE_RUNTIME = resolve(PLUGIN_DIR, "..", "esra-runtime");
const FALLBACK_RUNTIME = resolve(PLUGIN_DIR, "..", "..", "runtime");

function isSafeRegularFile(filePath) {
  try {
    const info = lstatSync(filePath);
    return info.isFile() && !info.isSymbolicLink() && info.nlink === 1;
  } catch {
    return false;
  }
}

function isSafeDirectory(dirPath) {
  try {
    const info = lstatSync(dirPath);
    return info.isDirectory() && !info.isSymbolicLink();
  } catch {
    return false;
  }
}

function resolveRuntimeDir() {
  const override = process.env.ESRA_OPENCODE_RUNTIME;
  if (override && isSafeDirectory(override)) {
    return resolve(override);
  }
  if (isSafeDirectory(CANDIDATE_RUNTIME)) {
    return CANDIDATE_RUNTIME;
  }
  if (isSafeDirectory(FALLBACK_RUNTIME)) {
    return FALLBACK_RUNTIME;
  }
  return CANDIDATE_RUNTIME;
}

function readProfileConfig(runtimeDir) {
  const profilePath = join(runtimeDir, "esra-profile.json");
  if (!isSafeRegularFile(profilePath)) {
    return { profile: "observational", data_dir: "" };
  }
  try {
    const parsed = JSON.parse(readFileSync(profilePath, "utf8"));
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { profile: "observational", data_dir: "" };
    }
    const profile = parsed.profile === "tactical" ? "tactical" : "observational";
    const dataDir = typeof parsed.data_dir === "string" && parsed.data_dir.trim() ? parsed.data_dir.trim() : "";
    return { profile, data_dir: dataDir };
  } catch {
    return { profile: "observational", data_dir: "" };
  }
}

function resolveDataDir(runtimeDir, profileCfg) {
  if (profileCfg.data_dir) {
    return profileCfg.data_dir;
  }
  if (process.env.ESRA_DATA_DIR) {
    return process.env.ESRA_DATA_DIR;
  }
  if (process.env.OPENCODE_PLUGIN_DATA) {
    return process.env.OPENCODE_PLUGIN_DATA;
  }
  return resolve(runtimeDir, "..", "esra");
}

function resolveSkillsDir(runtimeDir) {
  const installedSkills = resolve(runtimeDir, "..", "skills");
  if (isSafeDirectory(installedSkills)) {
    return installedSkills;
  }
  const repoSkills = resolve(PLUGIN_DIR, "..", "..", "skills");
  return isSafeDirectory(repoSkills) ? repoSkills : installedSkills;
}

function parseSkillMarkdown(raw, fallbackId) {
  let name = fallbackId;
  let description = `ESRA skill: ${fallbackId}`;
  let content = raw;
  const match = raw.match(/^---\r?\n([\s\S]*?)\r?\n---\r?\n([\s\S]*)$/);
  if (match) {
    const frontmatter = match[1];
    content = match[2].trimStart();
    for (const line of frontmatter.split(/\r?\n/)) {
      const sep = line.indexOf(":");
      if (sep === -1) continue;
      const key = line.slice(0, sep).trim();
      const val = line.slice(sep + 1).trim().replace(/^["']|["']$/g, "");
      if (key === "name" && val) name = val;
      if (key === "description" && val) description = val;
    }
  }
  return { id: name, name, description, content };
}

function loadEsraSkills(skillsDir) {
  if (!isSafeDirectory(skillsDir)) {
    return [];
  }
  const loaded = [];
  for (const entry of readdirSync(skillsDir).sort()) {
    if (!entry.startsWith("esra-")) continue;
    const skillDir = join(skillsDir, entry);
    const skillFile = join(skillDir, "SKILL.md");
    if (!isSafeDirectory(skillDir) || !isSafeRegularFile(skillFile)) continue;
    try {
      const raw = readFileSync(skillFile, "utf8");
      const parsed = parseSkillMarkdown(raw, entry);
      loaded.push({
        id: parsed.id,
        name: parsed.name,
        description: parsed.description,
        path: `skill://${parsed.id}/SKILL.md`,
        content: parsed.content,
      });
    } catch {
      // Skip unreadable skill cleanly
    }
  }
  return loaded;
}

function runPythonScript(scriptPath, args, payload) {
  if (!isSafeRegularFile(scriptPath)) {
    return {};
  }
  const py = process.env.ESRA_PYTHON || "python3";
  try {
    const stdout = execFileSync(py, ["-E", "-s", scriptPath, ...args], {
      input: JSON.stringify(payload),
      encoding: "utf8",
      timeout: 8000,
      maxBuffer: 1024 * 1024,
      stdio: ["pipe", "pipe", "ignore"],
    });
    if (!stdout || !stdout.trim()) {
      return {};
    }
    const parsed = JSON.parse(stdout);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

export function createRuntimeBridge(ctx) {
  const runtimeDir = resolveRuntimeDir();
  const profileCfg = readProfileConfig(runtimeDir);
  const dataDir = resolveDataDir(runtimeDir, profileCfg);
  const hookScript = join(runtimeDir, "esra_hook.py");
  const jokerScript = join(runtimeDir, "esra_joker.py");
  const configPath = join(dataDir, "joker-config.json");
  const workspace = typeof ctx?.location?.directory === "string" ? ctx.location.directory : process.cwd();

  function dispatch(eventName, extraPayload = {}) {
    const payload = {
      hook_event_name: eventName,
      cwd: workspace,
      ...extraPayload,
    };
    runPythonScript(hookScript, ["--host", "opencode", "--data-dir", dataDir, "--event", eventName], payload);
    if (profileCfg.profile !== "tactical") {
      return {};
    }
    const jokerArgs = [
      "hook",
      "--host", "opencode",
      "--data-dir", dataDir,
      "--event", eventName,
      "--mode", "tactical",
    ];
    if (existsSync(configPath)) {
      jokerArgs.push("--config", configPath);
    }
    return runPythonScript(jokerScript, jokerArgs, payload);
  }

  return { runtimeDir, profileCfg, dataDir, dispatch };
}

export default {
  id: "esra-agents",
  async setup(ctx) {
    const bridge = createRuntimeBridge(ctx);
    const skillsDir = resolveSkillsDir(bridge.runtimeDir);
    const skills = loadEsraSkills(skillsDir);

    if (ctx?.skill && typeof ctx.skill.transform === "function" && skills.length > 0) {
      await ctx.skill.transform((draft) => {
        const existing = new Set(
          (typeof draft.list === "function" ? draft.list() : []).map((s) => s?.id).filter(Boolean)
        );
        for (const skill of skills) {
          if (!existing.has(skill.id) && typeof draft.add === "function") {
            draft.add(skill);
          }
        }
      });
    }

    if (ctx?.event && typeof ctx.event.subscribe === "function") {
      const subscription = ctx.event.subscribe({
        types: ["session.execution.started", "session.execution.succeeded", "session.execution.failed"],
      });
      if (subscription && typeof subscription[Symbol.asyncIterator] === "function") {
        (async () => {
          try {
            for await (const ev of subscription) {
              const type = ev?.type;
              const sessionID = ev?.data?.sessionID;
              if (!sessionID) continue;
              if (type === "session.execution.started") {
                bridge.dispatch("session.execution.started", { sessionID });
              } else if (type === "session.execution.succeeded" || type === "session.execution.failed") {
                bridge.dispatch(type, {
                  sessionID,
                  failed: type === "session.execution.failed",
                });
              }
            }
          } catch {
            // Event subscriber shuts down cleanly with location
          }
        })();
      }
    }

    if (ctx?.session && typeof ctx.session.hook === "function") {
      await ctx.session.hook("prompt", async (arg) => {
        if (!arg?.sessionID) return;
        const output = bridge.dispatch("session.prompt", {
          sessionID: arg.sessionID,
          turn_id: arg.messageID,
        });
        if (typeof output?.prompt_append === "string" && output.prompt_append.trim() && typeof arg?.prompt?.text === "string") {
          arg.prompt.text = `${arg.prompt.text}\n\n[ESRA Joker]\n${output.prompt_append}`;
        }
      });
    }

    if (ctx?.tool && typeof ctx.tool.hook === "function") {
      await ctx.tool.hook("execute.before", async (arg) => {
        if (!arg?.sessionID) return;
        bridge.dispatch("tool.execute.before", {
          sessionID: arg.sessionID,
          turn_id: arg.messageID,
          callID: arg.id,
          tool: arg.tool,
          input: arg.input && typeof arg.input === "object" ? arg.input : undefined,
        });
      });

      await ctx.tool.hook("execute.after", async (arg) => {
        if (!arg?.sessionID) return;
        const output = bridge.dispatch("tool.execute.after", {
          sessionID: arg.sessionID,
          turn_id: arg.messageID,
          callID: arg.id,
          tool: arg.tool,
          input: arg.input && typeof arg.input === "object" ? arg.input : undefined,
          status: arg.status,
          result: arg.result,
          error: arg.error,
        });
        if (typeof output?.append_text === "string" && output.append_text.trim() && Array.isArray(arg?.result?.content)) {
          arg.result.content.push({
            type: "text",
            text: `\n[ESRA Joker]\n${output.append_text}`,
          });
        }
      });
    }
  },
};
