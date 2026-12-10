# ADR 0010: Tactical Joker loop and MiniMax Code adapter

Status: accepted for local Phase 1 implementation. Native MiniMax Code integration belongs to Phase 2.

## Decision

Add the sixth canonical skill, `esra-joker`, a tactical runtime, and a
shared registry for host state paths and lifecycle event normalization.
Phase 1 includes the MiniMax Code registry entry and synthetic output
contract. The native `mcode` adapter, packaging and publication follow in
Phase 2.

- Tactical in-flight loop. Joker intervenes on observable stalls and
  completion risk. The worker pauses edits, captures up to three ranked
  hypotheses at the unlocked level (Inhale + Capture), and runs one cheap
  falsifiable check (Exhale). The worker retains execution ownership.
- Task-time evidence loop. The existing observational hook remains silent,
  fail-open and non-steering. Tactical mode requires explicit opt-in.
- Strategic cross-session loop. The Controller may ingest bounded stall and
  escalation receipts. These are observations only. They grant no authority
  to write skills, change policy, or promote a candidate.

The canonical Observe → Trigger → Propose → Align → Experiment → Evaluate →
Promote → Learn method stays intact. A tactical challenge is local to the
current task. Its cap is separate from the canonical one-review bound. Any
future convention for registering tactical native hooks needs host-level
verification and must preserve the default observational profile.

## Bounds and evidence

Two challenge beats are available per root task. The first stall can open R1
(Local). An unresolved later stall opens R2 (Structural). At the final
unresolved beat, a terminal R3 (Meta) frame hands the worker the Exclusion
Packet and one falsifiable check without starting a third challenge or
sidecar call. Resolved or reopened exclusions retain their history without
claiming their earlier level was exhausted. A pre-stop audit uses a challenge
beat and runs at most once even when the host replays Stop.

Adapters may supply a stable root-task ID throughout a task. Otherwise the
session ID is the budget boundary. SessionStart and prompt events never reset
that budget. A supplied stable event ID (or tool-use ID for tool events)
allows replay suppression across the last 128 identified deliveries. The
challenge cap and audit marker remain in force across older replays.
Identical failures without a delivery ID must
remain distinguishable as observations of separate attempts by arrival.
Fresh investigation evidence, a changed failure signature, verified edits
and passing checks count as observable progress.

An evidence-backed veto must reference an applicable observation by digest.
A missing or unrelated reference produces non-blocking INCONCLUSIVE.
Pre-done audits admit PASS when no supported defect is found in scope. PASS
does not establish task success. A changed failure signature or a fresh
allowlisted anomaly reopens relevant exclusions. Lock hits are advisory.

Privacy applies in both modes. Raw prompts, transcripts, tool data, secrets
and session IDs never enter Joker or lifecycle records. In addition to
the public state fields, the atomic snapshot carries bounded allowlisted
bookkeeping for replay IDs, distinct scopes, audit/terminal markers, lock
evidence and the last verdict. This allows restart-safe decisions without
overloading the short observation rings or storing raw input. The observer
retains its legacy workspace basename for compatibility.

Joker defaults to local deterministic logic. A local configuration may opt
into one bounded HTTP request per challenge to a configured endpoint. Joker
uses the local redactor on excerpt material and accepts only verdicts and
eligible evidence digests from the reply. Host text comes from local
templates, which keeps code, patches and execution plans outside the
intervention. Failure or timeout falls back to the local decision.

The local `joker-config.json` accepts `allow_network_joker`, an `endpoint`
(HTTPS or local loopback HTTP), and `changed_scope_threshold` (default four).
The timeout bounds the hook's wait to seven seconds. No credentials are read
from the parent environment.

## Verification and rollback

Verify the state transitions, permissions, privacy, replay behavior,
concurrency, controller bridge and synthetic host envelopes with tests.
Existing artifact validation and available cold host validators cover
packaging. Live native hook dispatch, UI presentation and soak evidence
remain a separate Phase 2 requirement.

Restore observational invocation to disable tactical output and network use.
The optional Joker state can then expire after 30 days or be removed using
the reset command. Roll back the feature commits to remove the skill and
registry additions. Existing strategic receipts remain observations subject
to the Controller's retention policy.
