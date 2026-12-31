#!/usr/bin/env python3
"""bin/cli-link-check.py, and the shell report that runs it."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("cli_link_check", ROOT / "bin/cli-link-check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


class LinkCheck(unittest.TestCase):
    def setUp(self):
        # Not under TMPDIR: an agent's holds a "scratchpad" folder, which the check flags wherever it is.
        temporary = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.home = self.root / "home"
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"}
        # The fixture is itself under a temporary folder, so each test names what counts as temporary.
        self.roots = [str(self.root / "tmp")]

    def target(self, *parts):
        path = self.root.joinpath(*parts)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n")
        path.chmod(0o755)
        return path

    def test_a_good_link_and_a_plain_file_pass(self):
        (self.bin / "claude").symlink_to(self.target("share/claude/versions/1.2.3"))
        self.target("home/.local/bin/codex")
        self.assertEqual([], check.check(self.env, self.roots))

    def test_a_broken_link_is_flagged(self):
        (self.bin / "claude").symlink_to(self.root / "gone")
        [line] = check.check(self.env, self.roots)
        self.assertIn(f"{self.bin / 'claude'} is broken", line)

    def test_a_target_in_temporary_storage_or_a_scratchpad_is_flagged(self):
        (self.bin / "claude").symlink_to(self.target("tmp/dt/claude/versions/1.2.3"))
        (self.bin / "codex").symlink_to(self.target("work/scratchpad/codex"))
        lines = check.check(self.env, self.roots)
        self.assertEqual(2, len(lines))
        self.assertTrue(all("temporary storage" in line for line in lines))

    def test_a_relative_link_through_a_temporary_hop_is_flagged(self):
        (self.root / "tmp").mkdir()
        (self.root / "tmp/current").symlink_to(self.target("share/pi"))
        (self.bin / "pi").symlink_to("../../../tmp/current")
        [line] = check.check(self.env, self.roots)
        self.assertIn(str(self.root / "tmp/current"), line)

    def test_a_link_elsewhere_on_path_is_checked(self):
        other = self.root / "other"
        other.mkdir()
        (other / "codex").symlink_to(self.root / "gone")
        self.env["PATH"] += f":{other}"
        self.assertEqual(1, len(check.check(self.env, self.roots)))

    def test_tmpdir_counts_unless_it_holds_home(self):
        self.assertIn(str(self.root / "t"), check.temporary_roots(dict(self.env, TMPDIR=f"{self.root}/t/")))
        self.assertNotIn(str(self.root), check.temporary_roots(dict(self.env, TMPDIR=str(self.root))))
        self.assertIn("/var/tmp", check.temporary_roots(self.env))

    def test_the_shell_report_runs_it_through_its_installed_link(self):
        (self.bin / "claude").symlink_to(self.root / "gone")
        report = self.bin / "dots-warmup-report"
        report.symlink_to(ROOT / "bin/dots-warmup-report.sh")
        env = dict(self.env, XDG_STATE_HOME=str(self.root / "state"),
                   PATH=f"{self.bin}:{os.environ['PATH']}", DOTS_ACTION_LIST_HELPER=str(self.root / "none"))
        done = subprocess.run([str(report)], env=env, capture_output=True, text=True, timeout=60)
        self.assertIn(f"{self.bin / 'claude'} is broken", done.stderr)


if __name__ == "__main__":
    unittest.main()
