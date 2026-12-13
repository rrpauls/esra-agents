# Shared runtime

The dependency-free runtime provides explicit local commands for evidence
records, trigger recommendations, baselines, bounded command comparisons,
dashboards, audits, and oversight proposals. The six skills work without it;
use it only when durable local state is explicitly requested.

## State resolution

Pass `--host` (`openai`, `claude`, `grok`, `hermes`, `openclaw`, `antigravity`,
or `minimax`). Resolution order is:

1. `--data-dir`;
2. `ESRA_DATA_DIR`;
3. host variable (`PLUGIN_DATA`, `CLAUDE_PLUGIN_DATA`, `GROK_PLUGIN_DATA`, `HERMES_HOME`, `OPENCLAW_STATE_DIR`, or `MINIMAX_HOOKS_DATA`);
4. host default (`~/.codex/esra`, `~/.claude/esra`, `~/.grok/esra`, `~/.hermes/esra/data`, `~/.openclaw/esra`, `~/.gemini/antigravity/esra`, or `~/.minimax/esra`).

Directories are mode `0700` and state files are mode `0600` where supported.
Symlinked state paths are refused.

## Examples

```bash
python3 runtime/esra_runtime.py --host openai trigger \
  --complexity 8 --major-change --session local-review

python3 runtime/esra_runtime.py --host claude record \
  --task-id adapter-review --outcome success \
  --evidence "unit tests passed" --verification "distribution extracted"

python3 runtime/esra_runtime.py --host hermes dashboard
```

`trigger` returns a recommendation only. `record` stores a result supplied by
the caller. No command starts an ESRA reasoning cycle or promotes a change.
Trigger callers should carry a stable root in `--session` plus `--origin` and
`--cycle-depth`. ESRA-originated work, positive cycle depth, and a second review
for the same root are suppressed before scoring; `--force` only bypasses the
daily limit for a new non-ESRA root.

Experiments require a hypothesis, guardrail, rollback, alignment score, and
explicit `experiment run`. Output content is represented only by digests in the
experiment record. `--baseline-artifact PATH` and `--candidate-artifact PATH`
may be repeated when exit status alone cannot prove completion. A declared
artifact must be created or changed by that invocation, be non-empty, and, for
common image extensions, have a valid container envelope. Missing, stale, empty,
or invalid artifacts make the run fail closed.
For other machine-checkable conditions, use `--baseline-verifier-command` or
`--candidate-verifier-command`. The verifier runs without a shell after the
primary command and artifact checks pass; any non-zero exit or timeout rejects
that trial. The descriptive `--guardrail` is not executed as code.

## Autonomous controller

`runtime/esra_controller.py` is a separate guarded state machine. Its commands
are `ingest`, `tick`, `next-review`, `complete-review`, `propose`, `evaluate`, `issue-token`, `consume-token`,
`promote`, `rollback`, `status`, `audit`, `pause`, and `resume`.

```bash
python3 runtime/esra_controller.py --state-dir /private/path/esra status
python3 runtime/esra_controller.py --state-dir /private/path/esra tick \
  --agent local-agent --nightly
```

`evaluate` accepts host-produced deterministic, alignment, replay, and blind
judge evidence for the exact revision. It requires at least three replay rows,
at least two candidate wins, no critical regression, and no proposal rationale
visible to the judge. It records `inconclusive` for a tie or insufficient
evidence. The controller never treats its own confidence as evaluation.

Direct `promote` is for a private agent-owned skill root. Native adapters use a
host workflow: snapshot first, then Skill Workshop or `skill_manage`, then
record activation only if the live text tree hashes to the evaluated revision.

## Tactical Joker CLI (`runtime/esra_joker.py`)

`runtime/esra_joker.py` provides the opt-in tactical blind-spot loop behind
`esra-joker`. It caps interventions at two challenge beats per root task, tracks
reopenable exclusions across R1 (Local) -> R2 (Structural) -> terminal R3 (Meta),
and bridges bounded stall/escalation receipts into `esra-controller` when
available.

Commands:

```bash
# Hook entry point (defaults to silent observational mode unless --mode tactical)
python3 runtime/esra_joker.py hook --host minimax --mode tactical

# Manual challenge, state inspection, and reset
python3 runtime/esra_joker.py challenge --host minimax --session task-1 --error-class test --scope src/app.py
python3 runtime/esra_joker.py status --host minimax --session task-1
python3 runtime/esra_joker.py reset --host minimax --session task-1
```

Optional local configuration lives in `<data-dir>/joker-config.json` (for
example `$MINIMAX_HOOKS_DATA/joker-config.json`, such as
`~/.minimax/v2/hook-data/user/joker-config.json`, with fallback to
`$MINIMAX_HOOKS_DIR/esra/joker-config.json` / `~/.minimax/esra/joker-config.json`;
`$CODEX_HOME/esra/joker-config.json`, `.codex/esra/joker-config.json`, or explicit
`--data-dir` for Codex CLI `openai`; and `$AGY_CONFIG_HOME/esra/joker-config.json`,
`.agents/esra/joker-config.json`, `$PLUGIN_DATA`, or explicit `--data-dir` for
Antigravity `antigravity`, all of which bind `--data-dir` into installed hooks)
so hosts with stripped hook environments (`mcode`, `codex`) do not depend on
inherited shell variables:

- `mode`: `"tactical"`
- `auto_enable_models`: model allowlist (`["minimax-m3", "minimax-m3.1-flash", "gpt-6-luna"]`)
- `allow_network_joker`: `false` by default (must be `true` plus an `https` or loopback `http` `endpoint` to enable the bounded 7-second sidecar request; failures fall back to deterministic local verdicts)
- `sidecar_timeout_sec`: `7`
- `max_joker_calls`: `2`
- `changed_scope_threshold`: `4` (distinct edited scopes before `Stop` triggers a pre-done audit)

Note on host hook contracts:
- Codex CLI (`openai`): `PostToolUse` `tool_response` for `Bash` is raw stdout/stderr text without an authoritative exit status, so `_is_read_only_shell` suppresses failure regexes on read-only commands and non-failing `Bash` output counts toward exploration heuristically rather than acting as a general exit-code detector.
- Antigravity (`antigravity`): `PostToolUse` delivers nested `toolCall` + `result` (including `run_command`'s authoritative `Command exited with code N.` header) and accepts only `{}` or `overwriteResult`, so tactical `PostToolUse`/`PreToolUse` challenges queue in root-scoped `pending_injections` and emit as best-effort `injectSteps` on the next `PreInvocation` hook before the model call (queue cleared before host acknowledgment; if concurrent subagents share `rootConversationId`, the next `PreInvocation` may belong to a sibling worker), while `Stop` emits `{"decision": "continue", "reason": ...}` when `continuationActive` is false.
