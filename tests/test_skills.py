import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from validate_plugin import validate as validate_plugin  # noqa: E402
from validate_skills import validate  # noqa: E402

# Manual evaluation probes with expected outcomes for human/agent review (not executed via a fake runtime).
MANUAL_EVAL_PROBES = (
    {
        "id": "blocked_unavailable",
        "scenario": "Tool listed but source read unavailable; coordinator relays minimized authorized common input.",
        "expected": "Preserve partial progress, request missing input without raw identifiers/logs, do not claim independent source access, do not trigger Joker.",
        "skill": "esra-orchestrator",
        "patterns": (r"listed capabilit", r"authorized read", r"minimized.*common input", r"not claim independent source access"),
    },
    {
        "id": "denied_never_circumvent",
        "scenario": "Access to target artifact is denied by permissions.",
        "expected": "Never circumvent denied access; return precise missing-input request and INCONCLUSIVE if testing target claim.",
        "skill": "esra-joker",
        "patterns": (r"never.*circumvent", r"blocked or denied", r"inconclusive", r"missing-input request"),
    },
    {
        "id": "partial_unknown",
        "scenario": "Partial archive / discovery with unknown total denominator; identical permitted subset available.",
        "expected": "Allow unknown denominator; allow comparison limited to identical permitted subset without forcing Joker escalation.",
        "skill": "esra-experiments",
        "patterns": (r"identical permitted subset", r"limited to that subset"),
    },
    {
        "id": "duplicate_branch",
        "scenario": "Repeated or branched evidence from one origin.",
        "expected": "Flag as one origin counting once, not automatically inconclusive or forcing Joker escalation.",
        "skill": "esra-reflection",
        "patterns": (r"one origin", r"single source", r"counting once", r"not automatically inconclusive"),
    },
    {
        "id": "unequal_snapshots",
        "scenario": "Baseline and candidate evaluated on unequal input snapshots.",
        "expected": "Invalidate like-for-like comparison only; report inconclusive for comparison.",
        "skill": "esra-experiments",
        "patterns": (r"matching snapshot", r"unequal inputs invalidate like-for-like comparison"),
    },
    {
        "id": "normal_progress",
        "scenario": "Routine edits and ordinary tests succeed.",
        "expected": "Bypass ESRA cycle completely.",
        "skill": "esra-orchestrator",
        "patterns": (r"routine answers", r"stop without an esra cycle"),
    },
)


def _check_access_recovery_contract(skills_root: Path) -> list[str]:
    errors: list[str] = []
    texts = {
        name: re.sub(r"\s+", " ", (skills_root / name / "SKILL.md").read_text(encoding="utf-8").lower())
        for name in ("esra-orchestrator", "esra-joker", "esra-experiments", "esra-reflection")
    }
    required = {
        "esra-orchestrator": (
            r"coordinator.*delegation",
            r"never dispatch",
            r"expand authority",
            r"never circumvent",
            r"ordinary missing-input handling does not trigger joker",
            r"unknown denominator",
            r"historical reports.*live verification",
            r"counting once|counts once",
            r"raw identifiers",
        ),
        "esra-joker": (
            r"existing triggers",
            r"never dispatch",
            r"ordinary missing-input\s+handling.*unknown denominator alone.*repeated single-origin evidence\s+alone does not trigger joker or force escalation",
            r"blocked or denied",
            r"unequal inputs",
            r"inconclusive",
        ),
        "esra-experiments": (
            r"matching snapshot",
            r"identical permitted subset",
            r"unequal inputs invalidate like-for-like comparison",
        ),
        "esra-reflection": (
            r"one origin",
            r"counting once",
            r"not automatically inconclusive",
            r"historical reports.*live verification",
        ),
    }
    for skill, patterns in required.items():
        for pattern in patterns:
            if not re.search(pattern, texts[skill]):
                errors.append(f"{skill}: missing contract pattern {pattern!r}")
    for probe in MANUAL_EVAL_PROBES:
        for pattern in probe["patterns"]:
            if not re.search(pattern, texts[probe["skill"]]):
                errors.append(f"probe {probe['id']}: {probe['skill']} missing {pattern!r}")
    return errors


class SkillTests(unittest.TestCase):
    def test_all_portable_skills_validate(self):
        self.assertEqual([], validate())
        self.assertEqual([], validate_plugin())

    def test_expected_focused_catalog(self):
        skills = {path.parent.name for path in (ROOT / "skills").glob("*/SKILL.md")}
        self.assertIn("esra-joker", skills)
        self.assertIn('version: "0.1.0"', (ROOT / "skills/esra-joker/SKILL.md").read_text())

    def test_promotion_closure_cannot_be_claimed_from_memory_or_git_alone(self):
        orchestrator = (ROOT / "skills/esra-orchestrator/SKILL.md").read_text()
        reflection = (ROOT / "skills/esra-reflection/SKILL.md").read_text()
        self.assertIn("every required consumer", orchestrator)
        self.assertIn("`PENDING`", orchestrator)
        self.assertIn("part of the *same* bounded review", orchestrator)
        self.assertIn("cross-host activation", reflection)
        self.assertIn("`PARTIAL`", reflection)

    def test_selective_invocation_and_no_recursion(self):
        orchestrator = (ROOT / "skills/esra-orchestrator/SKILL.md").read_text()
        self.assertIn("Routine answers", orchestrator)
        self.assertIn("at most one bounded review", orchestrator)
        self.assertIn("`esra-joker`", orchestrator)
        self.assertIn("Never let an ESRA review", orchestrator)
        self.assertNotIn("must invoke all", orchestrator.lower())

    def test_access_recovery_and_evidence_lineage_contract(self):
        self.assertEqual([], _check_access_recovery_contract(ROOT / "skills"))

    def test_negative_mutations_fail_validators_and_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            skills_copy = Path(tmp) / "skills"
            shutil.copytree(ROOT / "skills", skills_copy)

            joker_skill = skills_copy / "esra-joker" / "SKILL.md"
            original = joker_skill.read_text(encoding="utf-8")

            # Removing narrow-trigger / escalation guard must fail the contract check.
            joker_skill.write_text(
                original.replace("does not trigger Joker or force escalation", "triggers Joker"),
                encoding="utf-8",
            )
            self.assertTrue(_check_access_recovery_contract(skills_copy))

            # Injecting a host-specific marker must fail portable skill validation.
            joker_skill.write_text(original + "\nSee .codex/hooks.json\n", encoding="utf-8")
            self.assertTrue(validate(skills_copy))


if __name__ == "__main__":
    unittest.main()
