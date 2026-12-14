# Installation by host surface

`distributions/targets.json` defines package and capability contracts. The matrix
below is generated; `scripts/sync_manifests.py --check` rejects documentation drift.
Official sources, checked on 2026-10-02, are recorded per target. Package validation
is distinct from host loading, actual hook execution and production readiness.

## Channels, archives and verification

- **Stable:** moving `stable` branch, promoted after a validated tagged release.
- **Edge:** `main`; development changes can require a new plugin version before
  a host version-based updater refreshes its cached copy.
- **Immutable:** version tag or full commit SHA; no automatic movement. Hermes
  accepts only a full 40-character commit SHA for `--ref`.

Version 0.4.1 is an edge candidate in this checkout. Stable branch and
version-tag examples require an accepted release and actual publication by the
release operator; main/edge is available independently. See [Release procedure](docs/RELEASE.md). Existing v0.3.0 assets stay
immutable. No ESRA background updater is installed.

Download ZIPs and `SHA256SUMS` from the same tagged release, then verify:

```bash
shasum -a 256 -c SHA256SUMS
```

Extract the outer `esra-agents-skills.zip` or `esra-agents-claude-skills.zip`
bundle and verify its inner checksums before uploading individual `zip/*.zip`.
Each contains all six canonical skills and matching raw `markdown/*.md` files.
All local script hooks require Python 3.10+ in the host execution environment.
The dependency-free hook entry point imports sibling runtime files directly;
it does not depend on globally installed project packages.

## Codex Desktop: official Git marketplace (edge)

After this fix is published, the catalog on `main` is explicitly
`esra-agents-edge`, and its plugin source follows `main`. It is development
version 0.4.1, not an accepted stable release. As checked on 2026-10-13, public
`main` exists but `stable` and `v0.4.0` do not; the remote catalog still needs
this repair to be published before the following official-URL flow succeeds.

1. Open the Plugins area in Codex Desktop and add a Git marketplace source.
2. Enter exactly `https://github.com/rrpauls/esra-agents/` without a ref.
3. Select the `esra-agents-edge` catalog and install `esra-agents` separately.
4. Confirm the plugin is installed and enabled, with all six ESRA skills.

The equivalent native commands are:

```bash
codex plugin marketplace add https://github.com/rrpauls/esra-agents/
codex plugin add esra-agents@esra-agents-edge
codex plugin list --json
codex plugin marketplace upgrade esra-agents-edge
```

Adding or updating a catalog and installing its plugin are separate operations.
Choosing a catalog revision does not override `plugins[].source.ref`.
`git checkout stable` / `pathspec 'stable' did not match` means the advertised
plugin ref is absent. Updating that same catalog cannot create the branch.
`Repository not found` requires checking the exact owner `rrpauls`; SSH permission
errors concern source access and are separate from a missing plugin ref.

Until the repair is published, stage an explicit edge or immutable catalog from
this checkout. Keep its directory while it is referenced by the host:

```bash
.venv/bin/python scripts/sync_manifests.py --stage-marketplace /tmp/esra-edge --channel edge
codex plugin marketplace add /tmp/esra-edge
codex plugin add esra-agents@esra-agents-edge
.venv/bin/python scripts/sync_manifests.py --stage-marketplace /tmp/esra-pinned --channel immutable --ref 4ea4cbb4ff31e166113d926c17996586c9e92b52
codex plugin marketplace add /tmp/esra-pinned
codex plugin add esra-agents@esra-agents-immutable
```

That exact SHA was available on 2026-10-13. Verify availability again before use.
An immutable installation stays fixed; refreshing its catalog does not move the
pin. Existing working pinned profiles do not need replacement to test this fix.

Stable is unavailable until an accepted release passes [release gates](docs/RELEASE.md)
and is promoted. Only then stage `--channel stable`, verify the published source,
and install `esra-agents@esra-agents-stable`. This is a deliberate channel change;
remove an old channel's plugin only after verifying the replacement. The official
main catalog continues to identify edge even after stable becomes available.

For an offline release installation, extract `esra-agents-openai.zip` and add its
`esra-agents-openai/` directory. That separate archive catalog is named
`esra-agents`; use `codex plugin add esra-agents@esra-agents`. Updates require
manual replacement and native removal/re-addition; Git marketplace upgrade does
not update local catalog files. Older archive roots may be named
`esra-agents-marketplace/`.

### Codex CLI (`codex`) hooks, skills & `--repair` runbook

On `codex-cli 0.177.4`, native plugins install skills cleanly via
`codex plugin add`, whereas `plugin_hooks` is removed: lifecycle hooks only
execute from user `$CODEX_HOME/hooks.json` (default `~/.codex/hooks.json`) or
project `.codex/hooks.json` across `SessionStart`, `UserPromptSubmit`,
`PreToolUse`, `PostToolUse`, `Stop`, and `SessionEnd` (where `SessionEnd` is
capped at 3 seconds), and require approval in `/hooks` (or
`--dangerously-bypass-hook-trust` for vetted headless automation).

To install or repair Codex CLI hooks, skills, and the self-contained ESRA
runtime in one pass (from an extracted `esra-agents-openai/` plugin directory
or repository checkout):

```bash
# Default observational profile (silent lifecycle counters only):
sh adapters/openai/install.sh --user
# Or project-scoped (.codex/hooks.json, .codex/esra-runtime/, .agents/skills/esra-*):
sh adapters/openai/install.sh --project /path/to/repo

# Opt-in tactical Joker profile (Blind-Spot Hunt across Bash & apply_patch):
sh adapters/openai/install.sh --user --profile tactical

# Idempotent repair / upgrade / profile switch (preserves joker-config.json, state, and non-ESRA hooks/skills):
sh adapters/openai/install.sh --user --profile tactical --repair
```

**Single-prompt agent install/repair runbook:** If `install.sh` reports an
existing partial, stale, or broken ESRA setup, re-run the exact target command
with `--repair`. Every installed hook (including `observational` and
`SessionEnd`) binds its resolved `esra-runtime/` executable and effective
`--data-dir` (`--data-dir`, `.codex/esra` for `--project`, or `$PLUGIN_DATA` /
`$CODEX_HOME/esra` for `--user`) as shell-quoted literals so project config and
state stay isolated from user `CODEX_HOME`. Under `--repair`, empty or ESRA-only
`hooks.json` files are atomically replaced, valid `hooks.json` files with
non-ESRA handlers keep all foreign entries via an ESRA-scoped merge (preserving
`"disableAllHooks": true` if set), invalid non-empty JSON `hooks.json` and any
symlinked paths fail closed without modification, and existing
`joker-config.json`, `joker/*.json`, and `events.jsonl` are preserved with
`0700`/`0600` permissions.

To revert tactical mode back to silent observation, run
`sh adapters/openai/install.sh --user --profile observational --repair`. To
remove ESRA from Codex CLI, remove `esra-runtime/` and the `esra-*` skill
folders, remove `hooks.json` **only if it contains ESRA hooks solely** (if
`hooks.json` contains merged non-ESRA hooks, edit it to delete only the ESRA
handler entries rather than deleting the file), and run
`python3 runtime/esra_joker.py reset --host openai`. Live `codex-cli 0.177.4`
lab verification covers native `codex plugin` lifecycle, fresh install,
dirty-state `--repair`, foreign merge preservation, observational (`events.jsonl`)
dispatch, and tactical `Bash`/`apply_patch` Blind-Spot Hunt injection.

ChatGPT Desktop local sources and GitHub-managed workspace catalogs below are
separate host surfaces. Hooks require the host's script trust and Python runtime.
Installation/discovery does not prove hook execution or skill use in a new chat.
ESRA installs no background updater.

## Source readiness versus package validation

Offline validators and Git fixtures check the current working tree. They do not
prove that the public catalog contains it. Check advertised remote refs separately:

```bash
.venv/bin/python scripts/verify_published_sources.py
.venv/bin/python scripts/verify_published_sources.py --catalog-root /tmp/esra-pinned
.venv/bin/python scripts/verify_installations.py --host codex --install --git-fixture
.venv/bin/python scripts/verify_installations.py --host codex --install --source https://github.com/rrpauls/esra-agents/
```

The final command tests the actually published catalog in a clean temporary
profile and may fail until this repair is published. Branch/tag checks require
nonempty `git ls-remote --exit-code` output; full SHA checks fetch and check out
the commit in isolation. Ref availability alone does not prove native loading.

## ChatGPT GitHub-managed workspace marketplace

After stable release acceptance and source verification, an administrator imports
a staged stable catalog from an admin-controlled mirror from Workspace
settings → Plugins → Marketplaces. Public and private repositories are supported
subject to the workspace's GitHub access. OpenAI owns daily synchronization;
**Sync now** requests a refresh. Select the enabled installation policy for
members. Removing the marketplace or changing the policy is an admin operation.
For edge/pinned provisioning, commit the staged catalog from above into a
separate admin-controlled repository. Never advertise an immutable source as
updateable. A synced plugin does not deploy Python into ChatGPT Web.

[Official workspace guidance](https://help.openai.com/en/articles/20001256-plugins-in-chatgpt).

## Direct OpenAI plugin, ChatGPT Work and Agents API

`esra-agents-openai-plugin.zip` contains one plugin root with portable and Codex
manifests, six skills, hook resources and runtime. It is a direct plugin archive,
separate from the backward-compatible marketplace wrapper. Upload where the host
accepts a plugin archive; use the marketplace wrapper for local catalog installs.
Full local/Work execution provides skills plus runtime/hooks only where scripts
are present, executable and trusted. A Work label alone does not prove execution.

Agents API supports one ZIP per plugin in `environment.plugins` for hosted
sandboxes, and staged plugin directories in self-hosted environments. Follow
[the API environment contract](https://developers.openai.com/api/docs/guides/agents-api/tools/plugins).
Keep environment permissions unchanged. Replace a ZIP or directory to update;
remove its environment plugin configuration to uninstall. Credential-backed
provisioning/invocation must be tested separately in an authorized disposable
environment; ordinary CI does not make API calls or create billable sandboxes.

## ChatGPT Web / public directory

Use `esra-agents-openai-web.zip` for manual import/submission where available.
It has one plugin root, canonical skills and presentation metadata, with no
hook declarations, hook scripts, local runtime or controller. Public submission
requires review; ESRA is not claimed to be listed. Skills/metadata updates require
a replacement ZIP. Remove through the plugin's host controls.

[OpenAI submission rules](https://developers.openai.com/plugins/deploy/submission)
currently reject lifecycle-hook packages. Web-only installation provides portable
reasoning workflows; optional runtime references inside unchanged canonical skills
apply only if separately provisioned and authorized.

## Claude Code

The official main catalog is edge; the commands below require publication of this repair.

```bash
claude plugin marketplace add https://github.com/rrpauls/esra-agents.git
claude plugin install esra-agents@esra-agents-edge
claude plugin update esra-agents@esra-agents-edge
claude plugin marketplace update esra-agents-edge
claude plugin uninstall esra-agents@esra-agents-edge
claude plugin marketplace remove esra-agents-edge
```

Native custom-marketplace auto-update is off by default. In `/plugin` →
Marketplaces, select this marketplace and **Enable auto-update**. Administrators
can set `autoUpdate: true` for its managed `extraKnownMarketplaces` entry. ESRA
never changes that setting. Each published plugin change bumps VERSION.

For edge/pinned installs, use the staged catalogs above with `claude plugin
marketplace add /tmp/esra-edge` (or `/tmp/esra-pinned`) and the matching qualified
plugin name. Both the catalog ref and the plugin source must select the channel.
For local development or an extracted `esra-agents-claude.zip`:

```bash
claude plugin validate --strict /absolute/path/to/esra-agents-claude
claude --plugin-dir /absolute/path/to/esra-agents-claude
```

Local directories/ZIPs update by replacing files; omit `--plugin-dir` to unload
an ephemeral local plugin. Native hooks live at `hooks/hooks.json`, resolve
`${CLAUDE_PLUGIN_ROOT}` and use the host's data directory. Review hook commands
and host trust prompts before enabling them.
[Official update policy](https://code.claude.com/docs/en/plugins/host-marketplace).

## Claude Web personal skills

Extract `esra-agents-claude-skills.zip`; upload individual `zip/<skill>.zip`
through Customize → Skills. Each ZIP contains `<skill>/SKILL.md`, license and
notice **inside** that folder. Gemini's root-file ZIP is a different format.
Enable cloud code execution/Skills where the account requires them, then test a
matching prompt. This package deploys no ESRA Python runtime, local lifecycle
hooks, filesystem persistence or autonomous controller. Replace/upload each skill
manually; delete it from Skills to uninstall.
[Official ZIP structure](https://support.claude.com/en/articles/12512198-how-to-create-custom-skills).

## Claude Team / Enterprise organization provisioning

Provision individual skills through organization Plugins & skills settings, or
connect a private/internal GitHub marketplace with the Claude GitHub App installed.
The public canonical repository cannot itself be the synchronized organization
marketplace. Use **public canonical source → private/internal organization mirror
→ Claude marketplace sync**. Mirror the validated revision and catalog without
putting credentials or proprietary automation here. An admin enables automatic
sync; manual **Update** remains available. Removing the plugin from the mirror
and syncing removes it. Hook/runtime availability depends on the execution
surface; organization provisioning does not deploy local Python to web chats.
[Official organization restrictions](https://support.claude.com/en/articles/13837433-manage-plugins-for-your-organization).

## Gemini Web skills

Extract `esra-agents-skills.zip`. Settings → Skills → Upload accepts each
`zip/<skill>.zip`, raw `SKILL.md` or extracted skill folder. Gemini ZIPs place
`SKILL.md` at ZIP root. Review and create the skill; eligibility depends on the
account. Updates are manual replacement; remove the skill in Settings. These
skills provide no ESRA hooks, runtime, autonomous persistence or controller.
[Google's upload requirements](https://support.google.com/gemini/answer/17094296?hl=en).

## Grok Build / CLI

Reuse the Claude plugin archive and root marketplace; no duplicated Grok source
tree is needed. Grok sets both its native root/data variables and Claude aliases.
The shared hook detects `GROK_PLUGIN_ROOT` and records under `GROK_PLUGIN_DATA`.

```bash
grok plugin marketplace add rrpauls/esra-agents
grok plugin install rrpauls/esra-agents@main --trust
grok plugin details esra-agents
grok inspect --json
grok plugin update esra-agents
grok plugin marketplace update esra-agents-edge
grok plugin uninstall esra-agents --confirm
```

Use `@stable` only after accepted stable promotion; use an available version tag
or `@<full-commit-sha>` for immutable direct installs. A catalog install follows
its entry's source; use a staged edge/pinned
catalog for that path. A local path or `grok --plugin-dir /absolute/path` supports
development; `.grok/plugins/` and `~/.grok/plugins/` support discovery. Review
code before granting `--trust`; project hooks need host trust. Native manual
updates are supported; unattended updates are not claimed.
[xAI compatibility and discovery](https://docs.x.ai/build/features/skills-plugins-marketplaces).

## Grok Web / Bot

Use individual `markdown/*.md` files from `esra-agents-skills.zip` as reusable
instructions where the account supports file-based skills. Bot surfaces without
that feature can consume the instructions in context only; persistent Bot skill
registration is unverified. ZIP import is unverified. Replace the instructions
manually and remove them in the host's library or bot configuration. No ESRA
local hooks, runtime, filesystem persistence or autonomous controller is deployed.

## Hermes Agent / Desktop

The repository root exposes native `plugin.yaml` and a small Python entry point
delegating to `adapters/hermes/plugin/`. Native or script installation registers
all six skills, nine lifecycle hooks (`on_session_start`, `pre_llm_call`,
`pre_tool_call`, `transform_tool_result`, `post_tool_call`, `pre_verify`,
`post_llm_call`, `on_session_end`, `on_skill_lifecycle`), and the guarded
controller. Explicit enablement in Hermes is required.

### One-Prompt Install & Repair (`install.sh`)

```bash
# Fresh user install (observational lifecycle recording + guarded controller)
sh adapters/hermes/install.sh --user --profile observational
hermes plugins enable esra-agents

# Enable opt-in Tactical Joker (offline blind-spot checks, zero network calls)
sh adapters/hermes/install.sh --user --profile tactical --repair

# Repair a partial or drifted install (preserves joker-config.json, events.jsonl, joker/, and custom skills)
sh adapters/hermes/install.sh --user --repair

# Project-local install (requires HERMES_ENABLE_PROJECT_PLUGINS=1 when launching Hermes)
sh adapters/hermes/install.sh --project /path/to/repo --profile tactical
```

From an extracted `esra-agents-hermes.zip`, run `./install.sh` with the same
flags (`--user` or `--project <dir>`, `--profile observational|tactical`,
`--repair`, `--data-dir <dir>`). `install.sh` binds the resolved absolute data directory into
`esra-profile.json` at install time (`<project>/.hermes/esra/data` for
`--project`, `${HERMES_HOME:-$HOME/.hermes}/esra/data` for `--user`, or the
explicit `--data-dir` / install-time `ESRA_DATA_DIR` override). Runtime data
directory precedence in the Hermes plugin is:
1. Explicit host plugin config (`plugins.entries.esra-agents.settings.data_dir`);
2. Installed plugin binding in `esra-profile.json` (`data_dir`);
3. Runtime `ESRA_DATA_DIR` or `HERMES_HOME/esra/data`.

Without `--repair`, `install.sh` refuses to overwrite an existing
`plugins/esra-agents` directory or any symlinked path. With `--repair`,
ESRA-owned plugin files (`plugin.yaml`, `__init__.py`, `review_wakeup.py`,
`esra-profile.json`, `runtime/`, `skills/esra-*`) are atomically repaired with
`0700`/`0600` permissions while preserving user custom skills, existing
`joker-config.json`, `events.jsonl`, `joker/`, and `esra-controller/` state;
pre-existing parent directories and unrelated files are never chmodded.

Verify plugin registration and Joker status:

```bash
hermes plugins validate ~/.hermes/plugins/esra-agents --json
python3 ~/.hermes/plugins/esra-agents/runtime/esra_joker.py status --host hermes
```

```bash
# Native install follows the repository default branch (main / edge).
hermes plugins install rrpauls/esra-agents --no-enable
hermes plugins enable esra-agents
hermes plugins check-updates
hermes plugins update esra-agents
hermes plugins remove esra-agents
```

Current Hermes `--ref` accepts **only exact commits**, not branch names. For
stable, clone its branch into the plugin directory and adopt that native source:

```bash
git clone --branch stable https://github.com/rrpauls/esra-agents.git ~/.hermes/plugins/esra-agents
hermes plugins adopt esra-agents
hermes plugins enable esra-agents
# Immutable installation (replace the placeholder with a verified full SHA):
hermes plugins install rrpauls/esra-agents --ref <40-character-commit-sha> --no-enable
```

Use separate profiles/directories rather than overwriting an existing install.
Branch-adopted update behavior must be verified on the installed Hermes version;
its update checker may compare remote HEAD even when Git pull follows stable.
Pinned sources remain pinned; deliberately install a new exact SHA to move them.

Hermes checks tracked sources periodically (`plugins.auto_update_check_hours`,
default 24). Applying updates requires `hermes plugins update` unless the operator
explicitly sets `plugins.auto_apply: true`; ESRA never enables it. Native metadata
belongs to Hermes. Dependencies and changed capabilities require host consent.

Desktop supports `hermes://plugin/install?repo=rrpauls/esra-agents`, with a
confirmation dialog and component selection; it follows the default branch.
Custom sources can require native scan confirmation. After reviewing caution
findings, use the host's explicit `--force` option; dangerous findings are still
blocked. Never disable scanning to install ESRA. No ESRA catalog listing is claimed. For offline use, extract the Hermes ZIP and
review/run `./install.sh`; it refuses overwrites and is **unmanaged**, updated
by manual replacement. Remove it through Hermes' plugin manager. It preserves
existing runtime/state locations and registers bundled skills instead of copying
them into the shared skill catalog.

After reviewing their definitions, `hermes esra install-cron --schedule "0 2 * * *"`
creates guarded review jobs explicitly. These review jobs are unrelated to plugin
updates and are never installed by package discovery.
[Official native install and update controls](https://hermes-agent.nousresearch.com/docs/user-guide/features/plugins/).

## OpenClaw Gateway / CLI

```bash
openclaw plugins install --force --accept-capabilities git:github.com/rrpauls/esra-agents@stable
openclaw plugins enable --accept-capabilities esra-agents
openclaw plugins inspect esra-agents --runtime --json
openclaw plugins update esra-agents --dry-run
openclaw plugins update esra-agents
openclaw plugins uninstall esra-agents
```

Use `@main` for edge, a tag or exact SHA for reproducible source selection.
Do not invoke update on an immutable install; select a new reviewed ref explicitly.
Keep the native TypeScript adapter and package identity `@rrpauls/esra-agents`.
Release ZIP/local folders, `--link /absolute/path` development installs, packaged
`.tgz` and npm installs are native alternatives. Create a local tarball with
`npm pack --ignore-scripts`; a registry command such as `npm:@rrpauls/esra-agents`
becomes usable only after actual npm publication. ClawHub/catalog publication
has not been performed. Arbitrary ESRA Git sources use manual native updates;
trusted official-package auto-update policies do not make this source automatic.

`--force` acknowledges untrusted third-party code. The `agent_end` subscriber
requires explicit conversation-access consent:
`openclaw config set plugins.entries.esra-agents.hooks.allowConversationAccess true`.
Omit this consent to retain the other six sanitized hooks. ESRA discards message
payloads even when consent is granted. Restart/reload the Gateway as required and
inspect a real event separately; CLI registration alone is not live Gateway proof.
A separate `operator.admin` controller identity owns authorized Skill Workshop
promotion. Do not broaden the ordinary agent's scope.
[Official source/update commands](https://docs.openclaw.ai/cli/plugins).

## Google Antigravity CLI / IDE / 2.0

Extract `esra-agents-antigravity.zip` and install the **inner plugin directory**
(which bundles `plugin.json` with `name`, `version`, and `description`, six
skills, and root `hooks.json` across `SessionStart`, `PreInvocation`,
`PreToolUse`, `PostToolUse`, `PostInvocation`, and `Stop`):

```bash
agy plugin validate ./esra-agents-antigravity
agy plugin install /absolute/path/to/esra-agents-antigravity
agy plugin list
agy plugin uninstall esra-agents
```

### Antigravity CLI / IDE hooks, skills & `--repair` runbook

For standalone user or project setups (without `agy plugin install`), or to
enable the opt-in tactical Joker profile, use the hardened POSIX installer
`adapters/antigravity/install.sh` (from an extracted `esra-agents-antigravity/`
directory or repository checkout):

```bash
# Default observational profile (silent lifecycle counters only):
sh adapters/antigravity/install.sh --user
# Or project-scoped (.agents/hooks.json, .agents/esra-runtime/, .agents/skills/esra-*):
sh adapters/antigravity/install.sh --project /path/to/repo

# Opt-in tactical Joker profile (Blind-Spot Hunt with PreInvocation injectSteps & Stop continuation):
sh adapters/antigravity/install.sh --user --profile tactical

# Idempotent repair / upgrade / profile switch (preserves joker-config.json, state, and foreign hooks/skills):
sh adapters/antigravity/install.sh --user --profile tactical --repair
```

**Single-prompt agent install/repair runbook:** If `install.sh` reports an
existing partial, stale, or broken ESRA setup, re-run the exact target command
with `--repair` (repeating `--data-dir` if a nondefault data directory was
selected). `--user` targets `$AGY_CONFIG_HOME` (default `~/.gemini/config`),
and `--project <dir>` targets `<dir>/.agents`. Every installed hook binds its
resolved `esra-runtime/` script path and effective `--data-dir` (`--data-dir`,
`.agents/esra` for `--project`, or `$PLUGIN_DATA` / `$AGY_CONFIG_HOME/esra` for
`--user`) as shell-quoted literals. Under `--repair`, empty `hooks.json` files
are atomically replaced, foreign named hook blocks and `"enabled": false` on
`esra-lifecycle` are preserved, malformed non-empty JSON and symlinked paths
fail closed without modification, and existing `joker-config.json`,
`joker/*.json`, `events.jsonl`, and non-ESRA skills are preserved with
`0700`/`0600` permissions.

In tactical mode on Antigravity, `SessionStart` injects prime guidance via
`injectSteps`, `PostToolUse` classifies authoritative `run_command` exit headers
(`Command exited with code N.`) and queues challenges in root-scoped shared
session state without altering tool results (`{}`), the next `PreInvocation`
renders queued challenges as best-effort `injectSteps` (clearing the queue
before host acknowledgment; with concurrent subagents sharing
`rootConversationId`, the next `PreInvocation` may fire on a sibling worker),
and `Stop` requests one re-entry (`decision: "continue"`) only when
`!continuationActive`. Non-`esra-lifecycle` named hook blocks in `hooks.json`
are preserved verbatim on `--repair`.

To revert tactical mode back to silent observation, run
`sh adapters/antigravity/install.sh --user --profile observational --repair`. To
remove ESRA standalone installs, remove `esra-runtime/` and `esra-*` skills,
remove `hooks.json` **only if it contains `esra-lifecycle` solely** (if
`hooks.json` contains foreign named hook blocks, remove only the
`esra-lifecycle` entry rather than deleting the file), and run
`python3 runtime/esra_joker.py reset --host antigravity`.

Manual IDE/2.0 installs place that folder in workspace `.agents/plugins/` or
`~/.gemini/config/plugins/`; CLI staging uses its own managed profile directory.
Do not unzip the enclosing folder inside another `esra-agents` folder. Custom
updates are manual replacement/reinstall. Build from a checkout of stable, main,
a tag or SHA to select the source channel for local development. Remove a manually
placed folder to uninstall; inspect `/hooks` and skill discovery after approval.
`distribution.json` and `VERSION` keep standalone release metadata alongside
`plugin.json`. No curated Marketplace listing or automatic update is claimed.
Hooks execute after host trust and Python provisioning. Live `agy 1.5.30`
lab verification covers native `agy plugin` lifecycle, fresh install,
dirty-state `--repair`, foreign hook block preservation, observational
(`events.jsonl`), and tactical `PreInvocation`/`Stop` hook dispatch.
[Google's schema and installation paths](https://antigravity.google/docs/plugins).

## MiniMax Code (`mcode` CLI)

MiniMax Code (`mcode` v0.8.x / v2) runs hooks through `/bin/sh` with a strict
10-second per-handler timeout limit, a fixed environment allowlist (`PATH`,
`HOME`, `MINIMAX_HOOKS_DIR`, `MINIMAX_HOOKS_DATA`, `MINIMAX_PROJECT_DIR`), and
five lifecycle events (`SessionStart`, `UserPromptSubmit`, `PreToolUse`,
`PostToolUse`, `Stop` — `PostToolUseFailure` is not supported). User-scoped v2
hooks set `MINIMAX_HOOKS_DATA` to `~/.minimax/v2/hook-data/user`.

Extract `esra-agents-minimax-code.zip` (or run from a repository checkout) and
use the hardened POSIX installer `adapters/minimax-code/install.sh`, which
refuses symlinked paths and refuses silent overwrites unless `--repair` is
explicitly passed:

```bash
# Default observational profile (silent lifecycle counters only):
sh adapters/minimax-code/install.sh --user
# Or project-scoped:
sh adapters/minimax-code/install.sh --project /path/to/repo

# Opt-in tactical Joker profile (Blind-Spot Hunt for MiniMax-M3 / MiniMax-M3.1-Flash):
sh adapters/minimax-code/install.sh --user --profile tactical
# Or project-scoped:
sh adapters/minimax-code/install.sh --project /path/to/repo --profile tactical

# Idempotent repair / upgrade / profile switch (preserves joker-config.json, state, and non-ESRA hooks/skills):
sh adapters/minimax-code/install.sh --user --profile tactical --repair
```

**Single-prompt agent install/repair runbook:** If `install.sh` reports an
existing partial, stale, or broken ESRA setup, re-run the exact target command
with `--repair` (never manually delete non-ESRA skills or user state). Under
`--repair`, empty or ESRA-only `hooks.json` files are atomically replaced,
valid `hooks.json` files with non-ESRA handlers keep all foreign entries via an
ESRA-scoped merge (preserving `"enabled": false` if set rather than activating
foreign hooks), any invalid non-empty JSON `hooks.json` and any symlinked
paths fail closed without modification, and existing `joker-config.json` (both
primary and legacy `~/.minimax/esra/joker-config.json`, without creating a
shadowing default file when a valid legacy config exists), `joker/*.json`, and
`events.jsonl` are preserved.

`--user` installs `~/.minimax/hooks.json`, `~/.minimax/esra-runtime/`, and
`~/.minimax/skills/esra-*`. `--project <dir>` installs `.minimax/hooks.json`,
`.minimax/esra-runtime/`, and `.agents/skills/esra-*` (project hooks must also
be turned on in MiniMax Code Settings → Hooks → Project). Because `mcode` strips
inherited shell environment variables, `--profile tactical` writes
`joker-config.json` from `adapters/minimax-code/joker-config.example.json` into
`$MINIMAX_HOOKS_DATA/joker-config.json` (auto-detecting
`~/.minimax/v2/hook-data/user/joker-config.json` on v2 user installs, or
`.minimax/esra/joker-config.json` / `~/.minimax/esra/joker-config.json`; `esra_joker.py`
also falls back to `$MINIMAX_HOOKS_DIR/esra/joker-config.json` if absent in
`$MINIMAX_HOOKS_DATA`) when both primary and legacy configs are absent, with
`"allow_network_joker": false` by default.

All hook entries set `"timeout": 8`. To revert tactical mode back to silent
observation, run `install.sh --user --profile observational --repair`. To
remove ESRA from MiniMax Code, remove `esra-runtime/` and the `esra-*` skill
folders, remove `hooks.json` **only if it contains ESRA hooks solely** (if
`hooks.json` contains merged non-ESRA hooks, edit it to delete only the ESRA
handler entries rather than deleting the file), and run
`python3 runtime/esra_joker.py reset --host minimax`. Live `mcode` 0.8.8 lab
verification covers fresh install, dirty-state `--repair`, stripped-env
observational (`events.jsonl`) and tactical PTC/`bash` hook dispatch
(`joker/*.json`), privacy scans, and `0700`/`0600` permissions.

## OpenCode (`opencode` v2.4+)

From a checked-out repository or extracted `esra-agents-opencode.zip`:

```bash
# Observational install (user scope; logs allowlisted lifecycle events only)
sh adapters/opencode/install.sh --user --profile observational

# Project-local install with opt-in Tactical Joker
sh adapters/opencode/install.sh --project /path/to/repo --profile tactical

# Idempotent repair / upgrade / profile switch (preserves joker-config.json, state, custom skills, and foreign plugins)
sh adapters/opencode/install.sh --user --profile tactical --repair
```

- `--user` installs `~/.config/opencode/plugin/esra-agents.js` (respecting `OPENCODE_CONFIG_HOME` / `XDG_CONFIG_HOME`), `esra-runtime/`, `skills/esra-*`, and binds the data directory (`~/.config/opencode/esra` or `--data-dir`) into `esra-runtime/esra-profile.json`.
- `--project <dir>` installs `<dir>/.opencode/plugin/esra-agents.js`, `.opencode/esra-runtime/`, `.opencode/skills/esra-*`, and binds `<dir>/.opencode/esra` into `esra-runtime/esra-profile.json` so competing `OPENCODE_CONFIG_HOME` / `ESRA_DATA_DIR` values do not hijack project state.
- OpenCode v2 discovers ESRA skills via `ctx.skill.transform` (`draft.add`) and invokes lifecycle hooks (`session.execution.started`, `session.prompt`, `tool.execute.before`, `tool.execute.after`, `session.execution.succeeded`, `session.execution.failed`). In `tactical` mode, `tool.execute.after` appends same-turn Blind-Spot challenges directly to `arg.result.content`, and `session.prompt` delivers deferred `tool.execute.before` / error-without-content notices at the next prompt boundary (best-effort; not guaranteed same-turn after a tool error). OpenCode v2 exposes no pre-stop / pre-done audit hook, so pre-stop completion audits are unsupported on OpenCode.
- `--data-dir` must stay disjoint from OpenCode's managed ESRA paths (`plugin/`, `esra-runtime/`, `skills/`); overlapping paths fail closed to prevent `--repair` pruning from touching user data.

## Cline (`cline` CLI v3+ / IDE)

From a checked-out repository or extracted `esra-agents-cline.zip`:

```bash
# Observational install (user scope; logs allowlisted lifecycle events only)
sh adapters/cline/install.sh --user --profile observational

# Project-local install with opt-in Tactical Joker
sh adapters/cline/install.sh --project /path/to/repo --profile tactical

# Idempotent repair / upgrade / profile switch (preserves joker-config.json, state, custom skills, and non-ESRA hooks)
sh adapters/cline/install.sh --user --profile tactical --repair
```

- `--user` installs extensionless executable hook scripts (`TaskStart`, `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `TaskComplete`, `TaskError`, `TaskCancel`, `SessionShutdown`) under `$CLINE_DIR/hooks/` (default `~/.cline/hooks/`), `$CLINE_DIR/esra-runtime/`, and `$CLINE_DIR/skills/esra-*`, and binds `$CLINE_DIR/esra` (or `--data-dir`) in `esra-runtime/esra-profile.json`.
- `--project <dir>` installs `<dir>/.cline/hooks/*`, `<dir>/.cline/esra-runtime/`, and `<dir>/.cline/skills/esra-*`, binding `<dir>/.cline/esra` into `esra-runtime/esra-profile.json`.
- In `tactical` mode, `PreToolUse` and `PostToolUse` run blocking and return `{"cancel": false, "contextModification": "..."}` so Cline injects `<hook_context>` into the next model turn. `TaskStart`, `UserPromptSubmit`, `TaskComplete`, `TaskError`, `TaskCancel`, and `SessionShutdown` run fire-and-forget; Cline file hooks expose no non-destructive pre-stop completion audit hook (`cancel: true` aborts the run).
- `--repair` preserves foreign hooks (`hooks/` entries lacking `# ESRA-AGENTS-CLINE-HOOK` fail closed rather than being overwritten) and rejects overlapping `--data-dir` targets before mutating disk.

## Generic Agent Skills consumers

Copy individual canonical `skills/<name>/` folders or use the portable bundle
according to the host's Agent Skills contract. Update/remove those folders with
the host's supported controls. These are portable reasoning workflows; lifecycle
hooks, runtime/controller and persistence are not guaranteed.

## Developer verification

From the repository root, create a project environment once (`python3 -m venv
.venv`), then use its interpreter:

```bash
.venv/bin/python scripts/sync_manifests.py --check
.venv/bin/python scripts/validate_skills.py
.venv/bin/python scripts/validate_plugin.py
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/build_distributions.py
.venv/bin/python scripts/validate_distributions.py dist
.venv/bin/python scripts/verify_installations.py
.venv/bin/python scripts/verify_installations.py --host codex --install
```

For tracked source tests without publication, use `--host codex --install
--git-fixture` (also supported for Claude/Grok/Hermes). The fixture serves only a
disposable bare repository over loopback and never exposes host profiles. Hermes
requires a prepared `--hermes-cli`; `--trust-source` explicitly accepts caution
findings only for its isolated install. `--pin-fixture` verifies its exact-commit
update refusal. Opt-in unittest integrations use `ESRA_HOST_INTEGRATIONS=1` and,
for Hermes, `ESRA_HERMES_CLI` pointing at the prepared environment entry point.

The smoke harness reports PASS, SKIPPED or FAIL, uses disposable profiles and
never installs globally. `--install` permits isolated native installs; `--source`
with `--host` tests a published tracked Git source. Missing CLIs/credentials and
unavailable runtime bootstraps skip explicitly. A prepared Hermes environment
entry point can be supplied through `--hermes-cli`. API provisioning and live web
uploads remain separate credential/account tests. All hooks remain observational,
non-steering and privacy-allowlisted; no prompts, transcripts, tool payloads,
secrets or raw session identifiers are persisted.

<!-- distribution-matrix:start -->
<!-- Generated from distributions/targets.json; do not edit. -->
| Host / surface | Install modes (preferred first) | Stable / edge updates | Hooks | Runtime | Verification |
|---|---|---|---|---|---|
| OpenAI / Codex / Desktop | native-marketplace, git, release-zip, local-path | manual-native / manual-native | runtime-dependent | local | isolated native marketplace add/list/remove and repair; live codex-cli 0.177.4 observational and tactical hooks verified |
| OpenAI / ChatGPT GitHub workspace marketplace | native-marketplace, git | automatic / automatic | runtime-dependent | environment-dependent | official-docs; package-contract-tested; live-integration-pending |
| OpenAI / ChatGPT Work runtime | release-zip, local-path | manual-replace / manual-replace | runtime-dependent | environment-dependent | official-docs; package-contract-tested; live-integration-pending |
| OpenAI / ChatGPT Web / public directory | manual-upload, catalog-submission | manual-replace / manual-replace | none | none | official-docs; package-contract-tested; live-integration-pending |
| OpenAI / Agents API environments | manual-upload, local-path, release-zip | manual-replace / manual-replace | runtime-dependent | environment-dependent | official-docs; package-contract-tested; live-integration-pending |
| Claude / Claude Code | native-marketplace, git, local-path, release-zip | automatic-opt-in / automatic-opt-in | native | local | native strict manifests and isolated tracked Git install/list/update/remove; live hooks pending |
| Claude / Web personal skills | manual-upload | manual-replace / manual-replace | none | none | official-docs; package-contract-tested; live-integration-pending |
| Claude / Team / Enterprise marketplace | native-marketplace, manual-upload | automatic-opt-in / automatic-opt-in | runtime-dependent | environment-dependent | official-docs; package-contract-tested; live-integration-pending |
| Google / Gemini Web skills | manual-upload | manual-replace / manual-replace | none | none | official-docs; package-contract-tested; live-integration-pending |
| xAI / Grok Build / CLI | git, native-marketplace, local-path, release-zip | manual-native / manual-native | native | local | native validate and isolated tracked Git install/discovery/update/remove; five skills and hooks discovered; live dispatch pending |
| xAI / Grok Web / Bot instructions | manual-upload | manual-replace / manual-replace | none | none | file guidance only; persistent Bot skills and ZIP import unverified |
| Hermes / Agent / Desktop | git, local-path, release-zip, catalog-submission | manual-native / automatic-opt-in | native | local | native root/archive validation, hardened install/--repair, observational and live tactical Joker verified against isolated hermes -z; managed git update/pin skipped without source |
| OpenClaw / Gateway / CLI | git, local-path, release-zip, tarball, npm, catalog-submission | manual-native / manual-native | native | local | official-docs; package-contract-tested; live-integration-pending |
| Google / Antigravity CLI / IDE / 2.0 custom | local-path, release-zip | manual-replace / manual-replace | native | local | isolated agy plugin lifecycle and repair; live agy 1.5.30 observational and tactical hooks verified |
| MiniMax / MiniMax Code (mcode) CLI | local-path, release-zip, git | manual-replace / manual-replace | native | local | live-verified on mcode 0.8.8 (fresh install, --repair, observational & tactical PTC/bash hooks, privacy & 0700/0600) |
| OpenCode / OpenCode v2 CLI | local-path, release-zip, git | manual-replace / manual-replace | native | local | inline stall-breaker (tool.execute.after), session.prompt notices, observational lifecycle, and --repair verified on opencode v2.4.2; pre-stop audit unsupported in v2 plugin API |
| Cline / Cline CLI / IDE | local-path, release-zip, git | manual-replace / manual-replace | native | local | live-verified on cline 3.0.76 (fresh install, --repair, observational & tactical PreToolUse/PostToolUse <hook_context> injection, privacy & 0700/0600); pre-stop audit unsupported in file hooks |
| Agent Skills / Generic consumers | manual-upload, local-path, git | manual-replace / manual-replace | none | none | official-docs; package-contract-tested; live-integration-pending |
<!-- distribution-matrix:end -->
