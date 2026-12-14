# Current State — ESRA Agents

Checkpoint: 2026-10-22
Status: **repository overview verified; chat consolidation and runtime status not verified**

## Canonical project boundary

This repository is the cross-host implementation of ESRA 1.2. The normative specification is maintained separately at [rrpauls/esra](https://github.com/rrpauls/esra). The README advertises prerelease v0.3.0; that claim is not a fresh deployment verification.

Read [README](../README.md), [architecture](ARCHITECTURE.md), [runtime](RUNTIME.md), [autonomous roadmap](AUTONOMOUS_ROADMAP.md), [host gate](AUTONOMOUS_HOST_GATE.md) and [installation](../INSTALL.md) before changes.

## Before resuming

1. Check current branch, open PRs, GitHub Actions and tests.
2. Confirm implementation compatibility with the canonical ESRA specification.
3. Recheck host integration and runtime evidence; documentation alone does not prove deployment.
4. Reconcile prior chat decisions, including any rollback discussions, with current source and commit history.
5. Update this checkpoint with confirmed blockers and immediate next actions.

No historical conversations have been consolidated or archived under this checkpoint.

## Open Research Question — Tactical Joker `steps_without_delta` on Unknown Observations

- **Hypothesis**: `UNKNOWN` or insufficient observation is not evidence of `NO PROGRESS`. A future refinement could distinguish observed progress (reset `steps_without_delta`), evidenced no-progress (increment), and unknown/insufficient observation (leave unchanged).
- **Current `main` behavior (`1044a61`)**: `runtime/esra_joker.py` still increments `steps_without_delta` on generic non-progress `post_tool` events outside the PTC echo exception, and existing tests in `tests/test_joker.py` deliberately expect empty events to count.
- **Prior superseded experiment (`5bafd3fe83eb8001c1edfc10acdcf910bec869ee`)**: Branch `feature/esra-joker-observati-i13` proposed narrowing the no-delta trigger and an unverified nested wrapper interpretation. Its practical MiniMax issues were superseded by PR #34 (`1e1dd24`, real payload calibration) and PRs #35–#39 (`c68a333`, `0406595`, `c500867`, `c61971c`, `1044a61`). No observed evidence demonstrates that the remaining generic behavior caused any reported live failure.
- **Disposition**: Recorded as an open research question only (not marked as a proven defect and not claimed disproven). No runtime or two-beat cap changes are authorized under this record.
- **Reopening criteria**: Reopen only with real sanitized payload evidence of misclassification or unwanted intervention, accompanied by comparative tests covering both missed-stall and false-veto regressions across hosts, while respecting privacy boundaries (no raw payloads) and the two-beat challenge cap ([ADR 0010](oversight/0010-tactical-joker-loop-and-minimax-adapter.md)).
