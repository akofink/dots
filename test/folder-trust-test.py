#!/usr/bin/env python3
"""bin/folder-trust.py and the setup functions that call it, on a scratch HOME."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import tomllib
except ImportError:
    tomllib = None

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "bin" / "folder-trust.py"


class FolderTrust(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(os.path.realpath(self.tmp.name))
        self.dev = self.home / "dev"
        for clone in ("dots", "tool"):
            (self.dev / "repos" / clone / ".git").mkdir(parents=True)
        (self.dev / "repos" / "plain").mkdir()
        (self.dev / "repos" / "linked-worktree").mkdir()
        (self.dev / "repos" / "linked-worktree" / ".git").write_text("gitdir: elsewhere\n")
        (self.home / "clones" / "third" / ".git").mkdir(parents=True)
        (self.dev / "repos" / "alias").symlink_to(self.home / "clones" / "third")
        self.folders = [str(self.dev), str(self.dev / "repos/dots"), str(self.dev / "repos/tool")]
        self.claude = self.home / ".claude.json"
        self.pi = self.home / ".pi/agent/trust.json"

    def run_script(self, *args):
        env = dict(os.environ, HOME=str(self.home))
        env.pop("CLAUDE_CONFIG_DIR", None)
        return subprocess.run(["python3", str(SCRIPT), *args], env=env, check=True, capture_output=True, text=True)

    @unittest.skipIf(tomllib is None, "python3 has no tomllib")
    def test_codex_adds_only_missing_tables(self):
        staged = self.home / "staged.toml"
        staged.write_text(f'model = "m"\n\n[projects."{self.folders[1]}"]\ntrust_level = "trusted"\n')
        self.run_script("codex", str(staged))
        first = staged.read_text()
        projects = tomllib.loads(first)["projects"]
        self.assertEqual(sorted(projects), self.folders)
        self.assertEqual({p["trust_level"] for p in projects.values()}, {"trusted"})
        self.run_script("codex", str(staged))
        self.assertEqual(staged.read_text(), first)

    def test_apply_keeps_other_settings_and_is_repeatable(self):
        self.claude.write_text(json.dumps({"userID": "u", "projects": {
            self.folders[0]: {"hasTrustDialogAccepted": False, "allowedTools": ["x"]},
            "/elsewhere": {"hasTrustDialogAccepted": False}}}))
        self.claude.chmod(0o600)
        self.run_script("apply")
        data = json.loads(self.claude.read_text())
        self.assertEqual(data["userID"], "u")
        self.assertEqual(data["projects"][self.folders[0]], {"hasTrustDialogAccepted": True, "allowedTools": ["x"]})
        self.assertEqual(data["projects"]["/elsewhere"], {"hasTrustDialogAccepted": False})
        self.assertEqual({k for k, v in data["projects"].items() if v["hasTrustDialogAccepted"]}, set(self.folders))
        self.assertEqual(self.claude.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.pi.read_text()), {self.folders[0]: True})
        before = self.claude.stat().st_mtime_ns, self.pi.stat().st_mtime_ns
        self.run_script("apply")
        self.assertEqual((self.claude.stat().st_mtime_ns, self.pi.stat().st_mtime_ns), before)
        self.assertEqual(sorted(p.name for p in self.home.iterdir() if p.name.startswith(".claude")), [".claude.json"])

    def test_apply_leaves_a_saved_no_for_pi_and_unreadable_files(self):
        self.pi.parent.mkdir(parents=True)
        self.pi.write_text(json.dumps({self.folders[0]: False}))
        self.claude.write_text("{not json")
        done = self.run_script("apply")
        self.assertEqual(json.loads(self.pi.read_text()), {self.folders[0]: False})
        self.assertEqual(self.claude.read_text(), "{not json")
        self.assertIn("unchanged", done.stderr)

    def test_no_dev_folder_writes_nothing(self):
        self.dev.rename(self.home / "other")
        self.run_script("apply")
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.pi.exists())

    def test_setup_function_is_personal_only(self):
        script = '''
set -euo pipefail
source "$DOTS_REPO/setup/util.sh"
eval "$(awk '$0 == "sync_dev_folder_trust() {" { p = 1 } p { print } p && /^}/ { exit }' "$DOTS_REPO/setup/llm.sh")"
sync_dev_folder_trust
'''
        for role, recorded in (("work", False), ("agent", False), ("personal", True)):
            env = dict(os.environ, HOME=str(self.home), DOTS_REPO=str(ROOT), ENV_SETUP_COMPLETE="1",
                       MACHINE_CLASS=role)
            env.pop("UTIL_SETUP_COMPLETE", None)
            env.pop("CLAUDE_CONFIG_DIR", None)
            subprocess.run(["bash", "-c", script], env=env, check=True, capture_output=True)
            self.assertEqual(self.claude.exists(), recorded, role)


if __name__ == "__main__":
    unittest.main()
