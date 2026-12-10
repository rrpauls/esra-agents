import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from validate_skills import validate  # noqa: E402


class SkillTests(unittest.TestCase):
    def test_all_portable_skills_validate(self):
        self.assertEqual([], validate())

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


if __name__ == "__main__":
    unittest.main()
