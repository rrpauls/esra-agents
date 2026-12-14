import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from runtime import esra_controller, esra_export, esra_runtime, mcp_evidence
from runtime.esra_paths import secure_open
from runtime import esra_paths
from scripts import build_distributions
from scripts.validate_distributions import validate_members
from tests.test_controller import SKILL_V2, passing_evaluation


class FilesystemSecurityTests(unittest.TestCase):
    def test_portable_fallback_preserves_valid_output_and_rejects_links(self):
        with tempfile.TemporaryDirectory() as temporary, patch.object(esra_paths, "DESCRIPTOR_PATHS", False):
            root = Path(temporary)
            output = root / "nested/output"
            with os.fdopen(secure_open(output, os.O_WRONLY | os.O_CREAT | os.O_TRUNC), "w") as handle:
                handle.write("safe")
            self.assertEqual("safe", output.read_text())
            link = root / "link"
            link.symlink_to(output)
            with self.assertRaises(ValueError):
                secure_open(link, os.O_WRONLY | os.O_TRUNC)
            self.assertEqual("safe", output.read_text())

    def test_outputs_reject_dangling_links_ancestors_and_hardlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "outside"
            outside.mkdir()
            victim = outside / "victim"
            victim.write_text("preserve")
            parent = root / "parent"
            parent.symlink_to(outside, target_is_directory=True)
            dangling = root / "dangling"
            dangling.symlink_to(outside / "missing")
            hardlink = root / "hardlink"
            os.link(victim, hardlink)
            for path in (parent / "victim", parent / "new", dangling, hardlink):
                for writer in (
                    lambda p: esra_export.write_jsonl([], str(p)),
                    lambda p: mcp_evidence.write_receipt({}, str(p)),
                    lambda p: os.close(secure_open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC)),
                ):
                    with self.subTest(path=path, writer=writer), self.assertRaises(ValueError):
                        writer(path)
            self.assertEqual("preserve", victim.read_text())
            self.assertFalse((outside / "new").exists())
            self.assertFalse((outside / "missing").exists())

    def test_readers_reject_dangling_symlinks(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "outside"
            outside.mkdir()
            dangling = root / "dangling.json"
            dangling.symlink_to(outside / "missing.json")

            with self.assertRaises(ValueError):
                esra_controller.read_json(dangling)
            with self.assertRaises(ValueError):
                esra_controller.load_jsonl(dangling)
            with self.assertRaises(ValueError):
                esra_runtime.read_json(dangling, default={})

            data_dir = root / "data"
            data_dir.mkdir()
            (data_dir / "events.jsonl").symlink_to(outside / "missing_events.jsonl")
            with self.assertRaises(ValueError):
                esra_runtime.load_events(data_dir)
            with self.assertRaises(ValueError):
                list(esra_export.load_source_records(data_dir))

            state_dir = root / "state"
            state_dir.mkdir()
            controller = esra_controller.Controller(state_dir)
            controller.events_path.symlink_to(outside / "missing_events.jsonl")
            with self.assertRaises(ValueError):
                controller.prune()
            with self.assertRaises(ValueError):
                controller._live_revision(dangling)
            (state_dir / "candidates" / "trial.json").symlink_to(outside / "missing_candidate.json")
            with self.assertRaises(ValueError):
                controller.ingest({"agent_id": "test-agent", "candidate_id": "trial"})

    def test_state_directories_and_changed_skills_root_reject_links(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "outside"
            outside.mkdir()
            link = root / "link"
            link.symlink_to(outside, target_is_directory=True)
            for path in (link / "state", root / "broken"):
                if path.name == "broken":
                    path.symlink_to(outside / "missing", target_is_directory=True)
                with self.assertRaises(ValueError):
                    esra_controller.Controller(path)
                with self.assertRaises(ValueError):
                    esra_runtime.resolve_data_dir("openai", str(path))
            skills = root / "skills"
            controller = esra_controller.Controller(root / "state", skills)
            skills.rmdir()
            skills.symlink_to(outside, target_is_directory=True)
            with self.assertRaises(ValueError):
                controller._target({"target": "helper"})
            self.assertFalse((outside / "state").exists())

    def test_rollback_rejects_linked_snapshot_and_traversal_revision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            skills = root / "skills"
            (skills / "helper").mkdir(parents=True)
            (skills / "helper/SKILL.md").write_text("old")
            controller = esra_controller.Controller(root / "state", skills)
            candidate = controller.propose({"candidate_id": "trial", "agent_id": "agent",
                                            "target": "helper", "surface": "skills",
                                            "files": {"SKILL.md": SKILL_V2}})
            revision = candidate["revision_hash"]
            controller.evaluate("trial", passing_evaluation(revision))
            controller.promote("trial", revision, "promote")
            snapshot = controller.state / "snapshots/trial" / revision / "skill"
            snapshot.chmod(0o700)
            (snapshot / "SKILL.md").unlink()
            victim = root / "private"
            victim.write_text("private data")
            (snapshot / "SKILL.md").symlink_to(victim)
            with self.assertRaises(ValueError):
                controller.rollback("trial", "rollback")
            self.assertEqual(SKILL_V2, (skills / "helper/SKILL.md").read_text())
            stored = controller.load_candidate("trial")
            stored["revision_hash"] = "../../outside"
            controller.save_candidate(stored)
            with self.assertRaises(ValueError):
                controller.rollback("trial", "rollback-traversal")

    def test_archive_paths_and_symlink_members_are_rejected(self):
        for name in ("../outside", "/outside", "C:/outside", "a\\..\\outside", "a/../outside", "a/./file", "a/.. /outside", "a/.../outside"):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    esra_controller.safe_relative(name)
                buffer = io.BytesIO()
                with ZipFile(buffer, "w") as archive:
                    archive.writestr(name, b"payload")
                with ZipFile(buffer) as archive:
                    self.assertTrue(validate_members(archive))
        buffer = io.BytesIO()
        member = ZipInfo("link")
        member.external_attr = (stat.S_IFLNK | 0o777) << 16
        with ZipFile(buffer, "w") as archive:
            archive.writestr(member, b"../outside")
        with ZipFile(buffer) as archive:
            self.assertTrue(validate_members(archive))

    def test_packager_rejects_linked_inputs_and_outputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("LICENSE", "NOTICE", "INSTALL.md"):
                (root / name).write_text("text")
            skill = root / "skills/helper"
            skill.mkdir(parents=True)
            victim = root / "private"
            victim.write_text("preserve")
            (skill / "SKILL.md").symlink_to(victim)
            with patch.object(build_distributions, "ROOT", root), self.assertRaises(ValueError):
                build_distributions.build_portable_skills(root / "bundle.zip")
            output = root / "output.zip"
            output.symlink_to(victim)
            with self.assertRaises(ValueError):
                with build_distributions.output_archive(output):
                    pass
            self.assertEqual("preserve", victim.read_text())

    def test_hermes_installer_rejects_linked_destination_and_extra_source(self):
        installer = build_distributions.ROOT / "adapters/hermes/install.sh"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "package"
            package.mkdir()
            for name in ("plugin.yaml", "__init__.py", "review_wakeup.py", "esra-conformance.json", "VERSION"):
                (package / name).write_text("fixture")
            for name in ("runtime", "skills"):
                (package / name).mkdir()
            outside = root / "outside"
            outside.mkdir()
            home = root / "home"
            home.mkdir()
            (home / "plugins").symlink_to(outside, target_is_directory=True)
            env = {**os.environ, "HERMES_HOME": str(home), "ESRA_PACKAGE_ROOT": str(package)}
            result = subprocess.run(["sh", str(installer)], env=env, capture_output=True)
            self.assertNotEqual(0, result.returncode)
            self.assertFalse((outside / "esra-agents").exists())
            (home / "plugins").unlink()
            (package / "review_wakeup.py").unlink()
            (package / "review_wakeup.py").symlink_to(package / "__init__.py")
            self.assertNotEqual(0, subprocess.run(["sh", str(installer)], env=env, capture_output=True).returncode)
            (package / "review_wakeup.py").unlink()
            (package / "review_wakeup.py").write_text("fixture")
            result = subprocess.run(["sh", str(installer)], env=env, capture_output=True)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("fixture", (home / "plugins/esra-agents/review_wakeup.py").read_text())
            self.assertEqual("fixture", (home / "plugins/esra-agents/VERSION").read_text())

    def test_hermes_installer_profiles_repair_and_preservation(self):
        installer = build_distributions.ROOT / "adapters/hermes/install.sh"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "hermes-home"
            project = root / "project"
            home.mkdir()
            project.mkdir()
            env = {**os.environ, "HERMES_HOME": str(home)}

            # Fresh observational --user install
            r1 = subprocess.run(["sh", str(installer), "--user"], env=env, capture_output=True, text=True)
            self.assertEqual(0, r1.returncode, r1.stderr)
            plugin_dir = home / "plugins/esra-agents"
            self.assertEqual({"profile": "observational"}, json.loads((plugin_dir / "esra-profile.json").read_text()))
            self.assertEqual(0o700, plugin_dir.stat().st_mode & 0o777)
            self.assertEqual(0o600, (plugin_dir / "plugin.yaml").stat().st_mode & 0o777)
            self.assertEqual(0o700, (plugin_dir / "review_wakeup.py").stat().st_mode & 0o777)
            self.assertFalse((home / "esra/data/joker-config.json").exists())

            # Re-install without --repair refuses overwrite
            r_dup = subprocess.run(["sh", str(installer), "--user"], env=env, capture_output=True, text=True)
            self.assertNotEqual(0, r_dup.returncode)

            # Dirty state + user artifacts + custom skill + custom joker-config
            data_dir = home / "esra/data"
            data_dir.mkdir(parents=True)
            (data_dir / "events.jsonl").write_text('{"kind":"lifecycle"}\n')
            joker_dir = data_dir / "joker"
            joker_dir.mkdir()
            (joker_dir / "session.json").write_text('{"keep":true}\n')
            custom_cfg = {"mode": "tactical", "allow_network_joker": False, "max_joker_calls": 2, "changed_scope_threshold": 6}
            (data_dir / "joker-config.json").write_text(json.dumps(custom_cfg))
            custom_skill = plugin_dir / "skills/custom-user-skill"
            custom_skill.mkdir()
            (custom_skill / "SKILL.md").write_text("# Keep custom skill\n")
            stale_runtime = plugin_dir / "runtime/stale.py"
            stale_runtime.write_text("# stale")
            os.chmod(plugin_dir / "plugin.yaml", 0o644)

            r2 = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r2.returncode, r2.stderr)
            self.assertEqual({"profile": "tactical"}, json.loads((plugin_dir / "esra-profile.json").read_text()))
            self.assertEqual(0o600, (plugin_dir / "plugin.yaml").stat().st_mode & 0o777)
            self.assertFalse(stale_runtime.exists())
            self.assertTrue((custom_skill / "SKILL.md").is_file())
            self.assertEqual('{"kind":"lifecycle"}\n', (data_dir / "events.jsonl").read_text())
            self.assertEqual('{"keep":true}\n', (joker_dir / "session.json").read_text())
            self.assertEqual(custom_cfg, json.loads((data_dir / "joker-config.json").read_text()))
            self.assertEqual(0o600, (data_dir / "joker-config.json").stat().st_mode & 0o777)

            # Project-local install initializes tactical joker-config cleanly when absent
            r3 = subprocess.run(
                ["sh", str(installer), "--project", str(project), "--profile", "tactical"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r3.returncode, r3.stderr)
            proj_cfg = json.loads((project / ".hermes/esra/data/joker-config.json").read_text())
            self.assertFalse(proj_cfg["allow_network_joker"])
            self.assertEqual(2, proj_cfg["max_joker_calls"])


if __name__ == "__main__":
    unittest.main()
