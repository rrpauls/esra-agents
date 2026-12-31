# Oversight proposal 0011: align external promotion and lock contracts

## Observed failure

Host-native activation can bypass the controller's guarded mode and daily
promotion budget, and external completion is not protected by the same
revision, human-gate, idempotency, and concurrency checks as direct promotion.
Retention pruning can race JSONL writes, while lock cleanup can remove a
replacement lock file after an acquisition timeout.

## Decision

Make `stage-external` and `complete-external` follow the direct `promote`
contract:

- guarded mode is required for activation;
- candidate revision, evaluation, staged state, and human gate remain
  revision-bound prerequisites;
- promotion budget is checked and recorded once under the agent lock;
- repeated idempotency keys and exact-revision active recovery do not consume
  duplicate operations;
- pruning serializes with JSONL writes and lock files preserve live ownership.

Synthetic temporary-state tests cover mode rejection, human and revision gates,
budget and idempotency behavior, concurrent external completion, lock O_EXCL
behavior, live-lock preservation, and prune/write races.

## Boundaries

- No host privilege, network integration, real profile, or external deployment
  is added.
- Rollback, canary, and snapshot behavior remain unchanged.
- Lock files and retention state stay private to the temporary controller
  state directory.

## Rollback

Revert this proposal and the focused controller tests together if the contract
changes conflict with verified host behavior.
