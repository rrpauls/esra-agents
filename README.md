# ESRA Agents — Universal ESRA Implementation

[![Validate](https://github.com/rrpauls/esra-agents/actions/workflows/validate.yml/badge.svg)](https://github.com/rrpauls/esra-agents/actions/workflows/validate.yml)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)
[![Specification: ESRA 1.2](https://img.shields.io/badge/Specification-ESRA%201.2-6f42c1.svg)](https://github.com/rrpauls/esra/blob/main/docs/ESRA_Technical_Specification.md)
[![Release: v0.3.0 prerelease](https://img.shields.io/badge/Release-v0.3.0%20prerelease-orange.svg)](https://github.com/rrpauls/esra-agents/releases/tag/v0.3.0)

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo-inverse.svg">
    <source media="(prefers-color-scheme: light)" srcset="assets/logo.svg">
    <img src="assets/logo.svg" alt="ESRA — Evolutionary Self-Recursive Architecture logo" width="240">
  </picture>
</p>

<p align="center">
  <strong>The canonical cross-host implementation of ESRA 1.2</strong>
</p>

<p align="center">
  Portable skills, evidence records, bounded experiments, audits, export, and guarded evolutionary self-correction.
</p>

<p align="center">
  <a href="docs/ARCHITECTURE.md">Architecture</a> ·
  <a href="docs/RUNTIME.md">Runtime</a> ·
  <a href="INSTALL.md">Installation</a> ·
  <a href="docs/AUTONOMOUS_ROADMAP.md">Autonomous roadmap</a> ·
  <a href="docs/AUTONOMOUS_HOST_GATE.md">Host gate</a> ·
  <a href="https://github.com/rrpauls/esra">ESRA specification</a> ·
  <a href="LICENSE">Apache-2.0 License</a>
</p>

---

## What is ESRA Agents?

ESRA Agents is the canonical implementation source for six selective ESRA
skills, a dependency-free shared runtime, portable evidence export, and thin
host adapters for chat-scoped and autonomous agents.

It implements the runtime-neutral contracts defined by the
[ESRA specification](https://github.com/rrpauls/esra) while keeping host names,
paths, lifecycle mappings, permissions, and installation mechanics outside the
portable core.

Routine work bypasses ESRA. Focused skills work independently, and a major
change may receive at most one bounded review.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/ESRA_Loop_Diagram_Dark.png">
  <source media="(prefers-color-scheme: light)" srcset="docs/images/ESRA_Loop_Diagram.png">
  <img alt="ESRA Loop Diagram" src="docs/images/ESRA_Loop_Diagram.png">
</picture>

## Current status

- **Specification target:** ESRA 1.2.
- **Portable core:** six selective Agent Skills, evidence records, bounded
  experiments, audits, and export.
- **Autonomous controller:** exact-revision promotion, one-time authorization,
  blind evaluation, canary rollout, rollback, and privacy-bounded persistence.
- **Native adapters:** OpenClaw TypeScript adapter at
  [`v0.3.0` prerelease](https://github.com/rrpauls/esra-agents/releases/tag/v0.3.0),
  Hermes Python plugin; 0.4.0 adds managed discovery and separate Antigravity packaging.
- **Maturity boundary:** stable autonomous capability remains gated by the
  shared host gate and seven-day soak. Package validation and passing tests do
  not by themselves prove native lifecycle behavior in every host.

See the [autonomous roadmap](docs/AUTONOMOUS_ROADMAP.md),
[host-gate evidence](docs/AUTONOMOUS_HOST_GATE.md), and normative
[Autonomous Agent Profile](https://github.com/rrpauls/esra/blob/main/docs/ESRA_Autonomous_Agent_Profile.md)
for the exact claim boundaries.

---

## Core components

| Component | Purpose |
|-----------|---------|
| [`skills/`](skills/) | Six host-neutral, selectively invoked ESRA skills |
| [`runtime/`](runtime/) | Shared runtime, tactical Joker loop, portable exporter, lifecycle hook, and guarded autonomous controller |
| [`runtime/mcp_evidence.py`](runtime/mcp_evidence.py) | Privacy-bounded receipts for GitHub, security, browser-pilot, and SOFA evidence |
| [`adapters/`](adapters/) | Thin host integrations for OpenAI clients, Claude Code, OpenClaw, Hermes Agent, and MiniMax Code |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Portability boundary, controller policy boundary, and persistence model |
| [`docs/RUNTIME.md`](docs/RUNTIME.md) | Runtime, export, and autonomous-controller commands |
| [`INSTALL.md`](INSTALL.md) | Reproducible installation instructions by host |
| [`esra-conformance.json`](esra-conformance.json) | Machine-readable implementation capability declaration |

## Supported hosts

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
Web-only clients receive the portable guidance available to them, not local
Python hooks or filesystem persistence. Use a tagged release and verify
`SHA256SUMS` before installation. Full commands are in
[Installation](INSTALL.md).

---

## Autonomous loop

The autonomous profile implements:

`observation → trigger → proposal → alignment → experiment → blind evaluation → local promotion → canary/rollback`

Guarded mode can promote only an exact evaluated revision of a local,
agent-owned, text-only skill. ESRA core, controller and evaluator code, values,
safety rules, credentials, runtime code, host configuration, and canonical
repository content remain human-approved proposals.

Hooks persist only allowlisted metadata and hashes. Prompts, transcripts, tool
arguments and results, secrets, and raw run identifiers are excluded.

## Design principles

- **One portable core** — every supported host uses the same open Agent Skills tree.
- **Thin adapters** — host-specific manifests, event mappings, paths, and installers stay outside the core.
- **Selective invocation** — routine work bypasses ESRA and focused skills operate independently.
- **Evidence before promotion** — experiments require explicit alignment, evaluation, authorization, and rollback.
- **Privacy by construction** — lifecycle hooks retain only allowlisted metadata and hashes.
- **Bounded autonomy** — protected surfaces remain human-approved and native mutation uses a separate authorized identity.

---

## How to use this repository

1. Read [Architecture](docs/ARCHITECTURE.md) for the portable-core and host-adapter boundary.
2. Choose a host and follow [Installation](INSTALL.md) using a tagged release.
3. Use the focused skill that matches the task; do not load the full catalog for routine work.
4. Use [Runtime commands](docs/RUNTIME.md) for evidence export or guarded controller operations.
5. Complete the [host gate](docs/AUTONOMOUS_HOST_GATE.md) before making native autonomous-capability claims.

## Development

Run the repository checks from the project root:

```bash
.venv/bin/python scripts/validate_skills.py
.venv/bin/python scripts/validate_plugin.py
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/build_distributions.py
.venv/bin/python scripts/validate_distributions.py
```

## Relationship to ESRA

The [`esra`](https://github.com/rrpauls/esra) repository defines **what** the
architecture is: its specification, data contracts, conformance tests, and
host-pilot gates.

This repository defines the canonical cross-host implementation: portable
skills and runtime behavior with thin host adapters.

Earlier host-specific repositories remain available during migration and retain
their existing release URLs:

- **[hermes-esra](https://github.com/rrpauls/hermes-esra)** (archived) — legacy Hermes skills and integration toolkit
- **[chatgpt-esra](https://github.com/rrpauls/chatgpt-esra)** (archived) — legacy OpenAI distribution for ChatGPT and Codex
- **[claude-esra](https://github.com/rrpauls/claude-esra)** (archived) — legacy Claude Code distribution

## License

Apache-2.0 — see [LICENSE](LICENSE). Attribution and trademark separation are
recorded in [NOTICE](NOTICE).

---

**ESRA Agents is a living implementation.**
It evolves together with the ESRA specification and its host evidence.
