import importlib.util
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

from runtime import esra_controller, esra_export, esra_runtime, mcp_evidence
from runtime.esra_paths import secure_open
from runtime import esra_paths
from scripts import build_distributions
from scripts.validate_distributions import validate_members
from tests.test_controller import SKILL_V2, passing_evaluation
from tests.test_hermes_plugin import FakeContext


class FilesystemSecurityTests(unittest.TestCase):
    def test_o_excl_lock_is_emergency_and_live_lock_cleanup_is_owner_bound(self):
        with tempfile.TemporaryDirectory() as temporary:
            controller = esra_controller.Controller(Path(temporary) / "state")
            agent_hash = controller.agent_hash("lock-agent")
            lock_path = controller.state / "locks" / f"{agent_hash}.lock"

            with controller.lock(agent_hash):
                lock_path.unlink()
                lock_path.write_text("replacement-live-lock", encoding="utf-8")
                lock_path.chmod(0o600)

            self.assertEqual("replacement-live-lock", lock_path.read_text(encoding="utf-8"))

            lock_path.write_text("external-live-lock", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "already locked"):
                with controller.lock(agent_hash):
                    pass
            self.assertEqual("external-live-lock", lock_path.read_text(encoding="utf-8"))
            lock_path.unlink()

    def test_prune_and_jsonl_append_do_not_lose_concurrent_writes(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state"
            controller = esra_controller.Controller(state)

            def append(number: int) -> None:
                esra_controller.append_jsonl(controller.events_path, {
                    "event_id": f"event-{number}",
                    "timestamp": esra_controller.timestamp(),
                })

            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = [pool.submit(append, number) for number in range(100)]
                futures += [pool.submit(controller.prune) for _ in range(20)]
                for future in futures:
                    future.result()

            event_ids = {
                row["event_id"] for row in esra_controller.load_jsonl(controller.events_path)
                if "event_id" in row
            }
            self.assertEqual({f"event-{number}" for number in range(100)}, event_ids)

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
            expected_user_data = os.path.abspath(str(home / "esra/data"))
            self.assertEqual(
                {"profile": "observational", "data_dir": expected_user_data},
                json.loads((plugin_dir / "esra-profile.json").read_text()),
            )
            self.assertEqual(0o700, plugin_dir.stat().st_mode & 0o777)
            self.assertEqual(0o600, (plugin_dir / "plugin.yaml").stat().st_mode & 0o777)
            self.assertEqual(0o700, (plugin_dir / "review_wakeup.py").stat().st_mode & 0o777)
            self.assertFalse((home / "esra/data/joker-config.json").exists())

            # Re-install without --repair refuses overwrite
            r_dup = subprocess.run(["sh", str(installer), "--user"], env=env, capture_output=True, text=True)
            self.assertNotEqual(0, r_dup.returncode)

            # Dirty state + user artifacts + custom skill + custom joker-config
            data_dir = home / "esra/data"
            data_dir.mkdir(parents=True, exist_ok=True)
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
            self.assertEqual(
                {"profile": "tactical", "data_dir": expected_user_data},
                json.loads((plugin_dir / "esra-profile.json").read_text()),
            )
            self.assertEqual(0o600, (plugin_dir / "plugin.yaml").stat().st_mode & 0o777)
            self.assertFalse(stale_runtime.exists())
            self.assertTrue((custom_skill / "SKILL.md").is_file())
            self.assertEqual('{"kind":"lifecycle"}\n', (data_dir / "events.jsonl").read_text())
            self.assertEqual('{"keep":true}\n', (joker_dir / "session.json").read_text())
            self.assertEqual(custom_cfg, json.loads((data_dir / "joker-config.json").read_text()))
            self.assertEqual(0o600, (data_dir / "joker-config.json").stat().st_mode & 0o777)

            # Project-local install binds <project>/.hermes/esra/data even under competing user env vars
            r3 = subprocess.run(
                ["sh", str(installer), "--project", str(project), "--profile", "tactical"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r3.returncode, r3.stderr)
            proj_data = Path(os.path.abspath(str(project / ".hermes/esra/data")))
            proj_plugin_dir = project / ".hermes/plugins/esra-agents"
            self.assertEqual(
                {"profile": "tactical", "data_dir": str(proj_data)},
                json.loads((proj_plugin_dir / "esra-profile.json").read_text()),
            )
            proj_cfg = json.loads((proj_data / "joker-config.json").read_text())
            proj_cfg["changed_scope_threshold"] = 1
            (proj_data / "joker-config.json").write_text(json.dumps(proj_cfg))

            # Execute installed project plugin with competing HERMES_HOME and ESRA_DATA_DIR + different threshold
            competing_dir = root / "competing-data"
            competing_dir.mkdir()
            (competing_dir / "joker-config.json").write_text(json.dumps({
                "mode": "tactical", "allow_network_joker": False, "max_joker_calls": 2, "changed_scope_threshold": 9,
            }))
            spec = importlib.util.spec_from_file_location("esra_hermes_proj_installed", proj_plugin_dir / "__init__.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            with patch.dict(os.environ, {"HERMES_HOME": str(home), "ESRA_DATA_DIR": str(competing_dir)}, clear=False):
                ctx_proj = FakeContext(root / "proj-ctrl", project / ".hermes/skills")
                mod.register(ctx_proj)
                ctx_proj.hooks["on_session_start"](session_id="proj-bound-1", model="m", platform="cli")
                self.assertTrue((proj_data / "events.jsonl").is_file())
                self.assertTrue((proj_data / "joker").is_dir())
                self.assertFalse((competing_dir / "events.jsonl").exists())
                # Explicit host plugin settings.data_dir overrides installed binding
                ctx_explicit = FakeContext(root / "exp-ctrl", project / ".hermes/skills")
                explicit_target = root / "host-override-data"
                ctx_explicit.settings["data_dir"] = str(explicit_target)
                mod.register(ctx_explicit)
                ctx_explicit.hooks["on_session_start"](session_id="exp-bound-1", model="m", platform="cli")
                self.assertTrue((explicit_target / "events.jsonl").is_file())

    def test_hermes_installer_preserves_parent_mode_and_refuses_hardlinked_config(self):
        installer = build_distributions.ROOT / "adapters/hermes/install.sh"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "hermes-home"
            shared_parent = root / "shared-parent"
            explicit_data = shared_parent / "esra-data"
            home.mkdir()
            shared_parent.mkdir(mode=0o755)
            os.chmod(shared_parent, 0o755)
            env = {**os.environ, "HERMES_HOME": str(home)}

            # Canary 1: --data-dir under pre-existing 0o755 parent must NOT chmod parent (fresh or --repair)
            r_fresh = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "observational", "--data-dir", str(explicit_data)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r_fresh.returncode, r_fresh.stderr)
            self.assertEqual(0o755, shared_parent.stat().st_mode & 0o777)
            self.assertEqual(0o700, explicit_data.stat().st_mode & 0o777)
            r_rep = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair", "--data-dir", str(explicit_data)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r_rep.returncode, r_rep.stderr)
            self.assertEqual(0o755, shared_parent.stat().st_mode & 0o777)
            plugin_dir = home / "plugins/esra-agents"
            self.assertEqual(os.path.abspath(str(explicit_data)), json.loads((plugin_dir / "esra-profile.json").read_text())["data_dir"])

            # Verify installed plugin executes against explicit --data-dir despite competing env
            spec = importlib.util.spec_from_file_location("esra_hermes_explicit_data", plugin_dir / "__init__.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            wrong_data = root / "wrong-env-data"
            with patch.dict(os.environ, {"ESRA_DATA_DIR": str(wrong_data)}, clear=False):
                ctx = FakeContext(root / "exp-state", home / "skills")
                mod.register(ctx)
                ctx.hooks["on_session_start"](session_id="explicit-dd-1", model="m", platform="cli")
            self.assertTrue((explicit_data / "events.jsonl").is_file())
            self.assertFalse(wrong_data.exists())

            # Canary 2: hardlinked joker-config.json must fail closed without touching victim inode mode/content
            victim = root / "victim.txt"
            victim.write_text('{"victim": true}\n')
            os.chmod(victim, 0o644)
            cfg = explicit_data / "joker-config.json"
            cfg.unlink()
            os.link(victim, cfg)
            r_link = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair", "--data-dir", str(explicit_data)],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_link.returncode)
            self.assertEqual(0o644, victim.stat().st_mode & 0o777)
            self.assertEqual('{"victim": true}\n', victim.read_text())

    def test_opencode_installer_repair_parent_mode_and_hardlinks(self):
        installer = build_distributions.ROOT / "adapters/opencode/install.sh"
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            cfg_home = root / "cfg-opencode"
            shared_parent = root / "shared-parent"
            explicit_data = shared_parent / "oc-data"
            cfg_home.mkdir()
            shared_parent.mkdir(mode=0o755)
            os.chmod(shared_parent, 0o755)
            env = {**os.environ, "OPENCODE_CONFIG_HOME": str(cfg_home)}

            # Fresh --user observational + explicit --data-dir preserves 0o755 parent mode
            r1 = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "observational", "--data-dir", str(explicit_data)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r1.returncode, r1.stderr)
            self.assertEqual(0o755, shared_parent.stat().st_mode & 0o777)
            self.assertEqual(0o700, explicit_data.stat().st_mode & 0o777)
            self.assertEqual(0o600, (cfg_home / "plugin/esra-agents.js").stat().st_mode & 0o777)
            self.assertFalse((explicit_data / "joker-config.json").exists())

            # Re-install without --repair refuses overwrite
            r_dup = subprocess.run(["sh", str(installer), "--user"], env=env, capture_output=True, text=True)
            self.assertNotEqual(0, r_dup.returncode)

            # Dirty state + foreign plugin + custom skill + custom joker-config preserved on --repair
            foreign_plugin = cfg_home / "plugin/other.js"
            foreign_plugin.write_text("export default { id: 'other', setup() {} };\n")
            custom_skill = cfg_home / "skills/custom-oc-skill"
            custom_skill.mkdir()
            (custom_skill / "SKILL.md").write_text("# Custom\n")
            stale_rt = cfg_home / "esra-runtime/stale.py"
            stale_rt.write_text("# stale")
            os.chmod(cfg_home / "plugin/esra-agents.js", 0o644)
            custom_cfg = {"mode": "tactical", "allow_network_joker": False, "max_joker_calls": 2, "changed_scope_threshold": 5}
            (explicit_data / "joker-config.json").write_text(json.dumps(custom_cfg))

            r_rep = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair", "--data-dir", str(explicit_data)],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r_rep.returncode, r_rep.stderr)
            self.assertEqual(0o755, shared_parent.stat().st_mode & 0o777)
            self.assertEqual(0o600, (cfg_home / "plugin/esra-agents.js").stat().st_mode & 0o777)
            self.assertFalse(stale_rt.exists())
            self.assertTrue(foreign_plugin.is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())
            self.assertEqual(custom_cfg, json.loads((explicit_data / "joker-config.json").read_text()))
            self.assertEqual(0o600, (explicit_data / "joker-config.json").stat().st_mode & 0o777)

            # Hardlinked joker-config.json refuses mutation without altering victim inode
            victim = root / "oc-victim.txt"
            victim.write_text('{"keep": "victim"}\n')
            os.chmod(victim, 0o644)
            (explicit_data / "joker-config.json").unlink()
            os.link(victim, explicit_data / "joker-config.json")
            r_hl = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair", "--data-dir", str(explicit_data)],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_hl.returncode)
            self.assertEqual(0o644, victim.stat().st_mode & 0o777)
            self.assertEqual('{"keep": "victim"}\n', victim.read_text())

            # Symlinked destination fails closed
            linked_root = root / "linked-proj"
            linked_root.mkdir()
            (linked_root / ".opencode").symlink_to(root / "shared-parent", target_is_directory=True)
            r_sym = subprocess.run(
                ["sh", str(installer), "--project", str(linked_root)],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_sym.returncode)

            # Overlapping --data-dir inside managed trees or ancestor fails closed and preserves pre-seeded canary state on --repair
            for bad_data in (
                cfg_home / "esra-runtime/state",
                cfg_home / "skills/esra-joker/data",
                cfg_home / "plugin/data",
                cfg_home,
            ):
                r_bad = subprocess.run(
                    ["sh", str(installer), "--user", "--profile", "tactical", "--repair", "--data-dir", str(bad_data)],
                    env=env, capture_output=True, text=True,
                )
                self.assertNotEqual(0, r_bad.returncode, f"expected refusal for {bad_data}")

            # Pre-seed canary state inside runtime_dest/state and skills/esra-joker/data, then verify --repair refuses without wiping
            canary_dir = cfg_home / "esra-runtime/state"
            canary_dir.mkdir(parents=True)
            canary_events = canary_dir / "events.jsonl"
            canary_cfg = canary_dir / "joker-config.json"
            canary_events.write_text('{"canary":"keep"}\n')
            canary_cfg.write_text('{"custom":true}\n')
            r_keep = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair", "--data-dir", str(canary_dir)],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_keep.returncode)
            self.assertEqual('{"canary":"keep"}\n', canary_events.read_text())
            self.assertEqual('{"custom":true}\n', canary_cfg.read_text())

    def test_cline_installer_repair_foreign_hook_hardlinks_and_disjoint_data_dir(self):
        installer = build_distributions.ROOT / "adapters/cline/install.sh"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cline_dir = root / "cline-home"
            env = {**os.environ, "HOME": str(root / "home"), "CLINE_DIR": str(cline_dir)}
            (root / "home").mkdir()

            r1 = subprocess.run(["sh", str(installer), "--user"], env=env, capture_output=True, text=True)
            self.assertEqual(0, r1.returncode, r1.stderr)
            self.assertEqual(0o700, stat.S_IMODE((cline_dir / "hooks").stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE((cline_dir / "hooks/PreToolUse").stat().st_mode))

            # Fresh duplicate install must refuse without --repair
            r_dup = subprocess.run(["sh", str(installer), "--user"], env=env, capture_output=True, text=True)
            self.assertNotEqual(0, r_dup.returncode)

            # Corrupt mode, add custom foreign hook extension, zero-byte hook, custom skill & config
            os.chmod(cline_dir / "hooks", 0o755)
            os.chmod(cline_dir / "skills", 0o755)
            os.chmod(cline_dir / "hooks/PostToolUse", 0o644)
            (cline_dir / "hooks/PostToolUse").write_bytes(b"")
            (cline_dir / "hooks/PreToolUse.sh").write_text("#!/bin/sh\necho '{}'\n", encoding="utf-8")
            custom_skill = cline_dir / "skills/custom-skill"
            custom_skill.mkdir(parents=True)
            (custom_skill / "SKILL.md").write_text("---\nname: custom-skill\ndescription: keep\n---\n", encoding="utf-8")
            (cline_dir / "esra/events.jsonl").write_text('{"event":"TaskStart"}\n', encoding="utf-8")
            (cline_dir / "esra/joker-config.json").write_text('{"allow_network_joker":false,"max_joker_calls":1}\n', encoding="utf-8")

            r2 = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair"],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(0, r2.returncode, r2.stderr)
            self.assertEqual(0o700, stat.S_IMODE((cline_dir / "hooks").stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE((cline_dir / "hooks/PostToolUse").stat().st_mode))
            self.assertEqual(0o700, stat.S_IMODE((cline_dir / "skills").stat().st_mode))
            self.assertTrue((cline_dir / "hooks/PreToolUse.sh").is_file())
            self.assertTrue((custom_skill / "SKILL.md").is_file())
            self.assertIn('"max_joker_calls":1', (cline_dir / "esra/joker-config.json").read_text())
            self.assertIn('"TaskStart"', (cline_dir / "esra/events.jsonl").read_text())

            # Foreign non-ESRA hook at PreToolUse must be refused cleanly & preserved
            (cline_dir / "hooks/PreToolUse").write_text("#!/bin/sh\necho '{\"foreign\":true}'\n", encoding="utf-8")
            r_foreign = subprocess.run(
                ["sh", str(installer), "--user", "--profile", "tactical", "--repair"],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_foreign.returncode)
            self.assertIn("foreign", (cline_dir / "hooks/PreToolUse").read_text())

            # Symlinked hooks/ refused
            link_home = root / "linked-cline"
            target_dir = root / "real-dir"
            target_dir.mkdir()
            link_home.mkdir()
            (link_home / "hooks").symlink_to(target_dir, target_is_directory=True)
            r_sym = subprocess.run(
                ["sh", str(installer), "--user"],
                env={**env, "CLINE_DIR": str(link_home)},
                capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_sym.returncode)

            # Hardlinked hook file refused
            hl_home = root / "hl-cline"
            (hl_home / "hooks").mkdir(parents=True)
            hl_src = root / "hl-src"
            hl_src.write_text("#!/bin/sh\n", encoding="utf-8")
            os.link(hl_src, hl_home / "hooks/TaskStart")
            r_hl = subprocess.run(
                ["sh", str(installer), "--user", "--repair"],
                env={**env, "CLINE_DIR": str(hl_home)},
                capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_hl.returncode)

            # Overlapping --data-dir rejected BEFORE any pruning or state loss
            canary = cline_dir / "esra-runtime/canary"
            canary.mkdir(parents=True)
            (canary / "keep.txt").write_text("keep\n", encoding="utf-8")
            (cline_dir / "hooks/PreToolUse").unlink()
            r_overlap = subprocess.run(
                ["sh", str(installer), "--user", "--repair", "--data-dir", str(canary)],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(0, r_overlap.returncode)
            self.assertEqual("keep\n", (canary / "keep.txt").read_text())


if __name__ == "__main__":
    unittest.main()
