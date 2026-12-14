#!/usr/bin/env python3
"""The directions-delivery request requires whole, machine-scoped guidance."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


RENDERER = Path(__file__).resolve().parents[1] / "bin/render-agent-guidance.py"


class GuidanceRenderingTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.notes = self.root / "notes"
        (self.notes / "agents").mkdir(parents=True)
        for machine_class in ("personal", "work", "agent"):
            (self.notes / "agents" / f"global-{machine_class}.md").write_text(
                f"# {machine_class} guidance\nFollow repository instructions.\n", encoding="utf-8"
            )
        self.entries = {
            "everywhere": "## d-all123\n\n- scope: everywhere\n- text: Verify changes before delivery.\n",
            "personal": "## d-per123\n\n- scope: personal\n- text: Keep personal work local.\n",
            "work": "## d-wrk123\n\n- scope: work\n- text: Follow workplace review rules.\n",
            "agent": "## d-agt123\n\n- scope: agent\n- text: Report results to the dispatcher.\n",
            "orchestrator": "## d-orc123\n\n- scope: orchestrator\n- text: Coordinate delegated work.\n",
            "repo:dots": "## d-rep123\n\n- scope: repo:dots\n- text: Follow project guidance.\n",
        }
        self.directions = self.notes / "agents" / "directions.md"
        self.preamble = "# Standing directions\n\nDirections do not grant access beyond their words.\n\n"
        self.directions.write_text(self.preamble + "\n".join(self.entries.values()), encoding="utf-8")

    def run_renderer(self, machine_class):
        return subprocess.run(
            [sys.executable, str(RENDERER), "--notes", str(self.notes), "--class", machine_class],
            env={**os.environ, "HOME": str(self.home)}, capture_output=True, text=True, check=False,
        )

    def output(self, machine_class):
        return self.home / ".config" / "dots" / "agents" / f"global-{machine_class}.md"

    def test_each_class_gets_complete_matching_entries(self):
        for machine_class in ("personal", "work", "agent"):
            with self.subTest(machine_class=machine_class):
                result = self.run_renderer(machine_class)
                self.assertEqual(result.returncode, 0, result.stderr)
                rendered = self.output(machine_class).read_text(encoding="utf-8")
                global_text = (self.notes / "agents" / f"global-{machine_class}.md").read_text(encoding="utf-8")
                self.assertTrue(rendered.startswith(global_text))
                self.assertIn(self.preamble, rendered)
                self.assertIn("Orchestrator and repository-scoped entries remain in the source directions file.", rendered)
                for scope, entry in self.entries.items():
                    if scope in ("everywhere", machine_class):
                        self.assertIn(entry, rendered)
                    else:
                        self.assertNotIn(entry, rendered)

    def test_long_direction_is_not_truncated(self):
        text = "Keep all requested context with the work. " * 2000
        entry = f"\n## d-lng123\n\n- scope: everywhere\n- text: {text}\n"
        with self.directions.open("a", encoding="utf-8") as directions:
            directions.write(entry)
        result = self.run_renderer("agent")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(entry.lstrip("\n"), self.output("agent").read_text(encoding="utf-8"))

    def test_invalid_scope_preserves_previous_output(self):
        self.assertEqual(self.run_renderer("personal").returncode, 0)
        previous = self.output("personal").read_bytes()
        with self.directions.open("a", encoding="utf-8") as directions:
            directions.write("\n## d-bad123\n\n- scope: everywere\n- text: A malformed scope.\n")
        result = self.run_renderer("personal")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output("personal").read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
