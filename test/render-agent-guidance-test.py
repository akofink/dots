#!/usr/bin/env python3
"""The directions-delivery request requires whole, machine-scoped guidance."""

import json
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
                    text = entry.split("- text: ")[1].strip()
                    identifier = entry.split()[1]
                    if scope in ("everywhere", machine_class):
                        self.assertIn(f"- `{identifier}` ({scope}): {text}\n", rendered)
                    else:
                        self.assertNotIn(text, rendered)
                        self.assertNotIn(identifier, rendered)
                self.assertNotIn("- scope:", rendered)

    def add_carried_entry(self, skill_line, entry=None, machines=("personal", "work", "agent"), starts_off=False):
        skill = self.notes / "agents" / "skills" / "some-rules" / "SKILL.md"
        skill.parent.mkdir(parents=True, exist_ok=True)
        skill.write_text(f"---\nname: some-rules\n---\n\n{skill_line}", encoding="utf-8")
        (skill.parent / "runbook.json").write_text(json.dumps(
            {"id": "some-rules", "machines": list(machines), "starts_off": starts_off}), encoding="utf-8")
        with self.directions.open("a", encoding="utf-8") as directions:
            directions.write(entry or (
                "\n## d-mov123\n\n- scope: everywhere\n- loaded-with: some-rules\n- date: 2026-01-02\n"
                "- text: Read the result back.\n"
            ))

    def test_an_entry_a_skill_carries_is_left_out_of_every_class(self):
        self.add_carried_entry("- `d-mov123` (everywhere): Read the result back.\n")
        for machine_class in ("personal", "work", "agent"):
            with self.subTest(machine_class=machine_class):
                result = self.run_renderer(machine_class)
                self.assertEqual(result.returncode, 0, result.stderr)
                rendered = self.output(machine_class).read_text(encoding="utf-8")
                self.assertNotIn("d-mov123", rendered)
                self.assertNotIn("Read the result back.", rendered)
                self.assertNotIn("loaded-with", rendered)
                self.assertIn("`d-all123` (everywhere): Verify changes before delivery.", rendered)

    def override(self, text):
        path = self.home / ".config" / "dots" / "runbooks.env"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def assert_kept_at_startup(self, machine_class, kept):
        result = self.run_renderer(machine_class)
        self.assertEqual(result.returncode, 0, result.stderr)
        line = "- `d-mov123` (everywhere): Read the result back.\n"
        self.assertEqual(line in self.output(machine_class).read_text(encoding="utf-8"), kept)
        self.assertEqual("keeping d-mov123 at startup" in result.stderr, kept)

    def test_an_entry_whose_skill_is_turned_off_stays_at_startup(self):
        self.add_carried_entry("- `d-mov123` (everywhere): Read the result back.\n")
        self.override("some-rules=off\n")
        self.assert_kept_at_startup("personal", True)
        self.override("some-rules=on\n")
        self.assert_kept_at_startup("personal", False)

    def test_an_entry_whose_skill_this_machine_does_not_link_stays_at_startup(self):
        self.add_carried_entry("- `d-mov123` (everywhere): Read the result back.\n", machines=("work",))
        self.assert_kept_at_startup("personal", True)
        self.assert_kept_at_startup("work", False)
        self.add_carried_entry("- `d-mov123` (everywhere): Read the result back.\n", entry="\n", starts_off=True)
        self.assert_kept_at_startup("work", True)
        self.override("some-rules=on\n")
        self.assert_kept_at_startup("work", False)
        (self.notes / "agents" / "skills" / "some-rules" / "runbook.json").unlink()
        (self.home / ".config" / "dots" / "runbooks.env").unlink()
        self.assert_kept_at_startup("work", True)

    def test_an_unreadable_override_file_preserves_previous_output(self):
        self.add_carried_entry("- `d-mov123` (everywhere): Read the result back.\n")
        self.assertEqual(self.run_renderer("personal").returncode, 0)
        previous = self.output("personal").read_bytes()
        self.override("some-rules=maybe\n")
        result = self.run_renderer("personal")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output("personal").read_bytes(), previous)

    def test_the_field_after_the_text_is_not_part_of_it(self):
        self.add_carried_entry(
            "- `d-mov123` (everywhere): Read the result back.\n",
            "\n## d-mov123\n\n- scope: everywhere\n- text: Read the result back.\n- loaded-with: some-rules\n",
        )
        result = self.run_renderer("personal")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("d-mov123", self.output("personal").read_text(encoding="utf-8"))

    def test_an_entry_its_skill_does_not_carry_preserves_previous_output(self):
        self.assertEqual(self.run_renderer("personal").returncode, 0)
        previous = self.output("personal").read_bytes()
        source = self.directions.read_text(encoding="utf-8")
        entry = "\n## d-mov123\n\n- scope: everywhere\n- loaded-with: {}\n- text: Read the result back.\n"
        for name, line in (
            ("some-rules", "- `d-mov123` (everywhere): Read it back.\n"),
            ("some-rules", "- `d-mov123` (everywhere): Read the result back. Or not.\n"),
            ("absent-rules", "- `d-mov123` (everywhere): Read the result back.\n"),
            ("", "- `d-mov123` (everywhere): Read the result back.\n"),
            ("some-rules, other", "- `d-mov123` (everywhere): Read the result back.\n"),
        ):
            with self.subTest(name=name, line=line):
                self.directions.write_text(source, encoding="utf-8")
                self.add_carried_entry(line, entry.format(name))
                result = self.run_renderer("personal")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("d-mov123", result.stderr)
                self.assertEqual(self.output("personal").read_bytes(), previous)

    def test_long_direction_is_not_truncated(self):
        text = "Keep all requested context with the work. " * 2000
        entry = f"\n## d-lng123\n\n- scope: everywhere\n- text: {text}\n"
        with self.directions.open("a", encoding="utf-8") as directions:
            directions.write(entry)
        result = self.run_renderer("agent")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"- `d-lng123` (everywhere): {text.strip()}\n", self.output("agent").read_text(encoding="utf-8"))

    def test_heard_quote_stays_in_the_source(self):
        entry = (
            "\n## d-hrd123\n\n- scope: everywhere\n- date: 2026-01-02\n"
            "- heard: chat: \u201cpush it\n  and tell me\u201d\n- until: some-task\n- text: Push after review.\n"
        )
        with self.directions.open("a", encoding="utf-8") as directions:
            directions.write(entry)
        source = self.directions.read_bytes()
        result = self.run_renderer("personal")
        self.assertEqual(result.returncode, 0, result.stderr)
        rendered = self.output("personal").read_text(encoding="utf-8")
        self.assertIn("- `d-hrd123` (everywhere) (until some-task): Push after review.\n", rendered)
        self.assertNotIn("push it", rendered)
        self.assertNotIn("and tell me", rendered)
        self.assertEqual(self.directions.read_bytes(), source)

    def test_a_text_over_several_lines_stays_whole(self):
        with self.directions.open("a", encoding="utf-8") as directions:
            directions.write("\n## d-two123\n\n- scope: everywhere\n- text: Push after review,\n  never before.\n")
        result = self.run_renderer("personal")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("- `d-two123` (everywhere): Push after review,\n  never before.\n", self.output("personal").read_text(encoding="utf-8"))

    def test_an_entry_without_text_preserves_previous_output(self):
        self.assertEqual(self.run_renderer("personal").returncode, 0)
        previous = self.output("personal").read_bytes()
        with self.directions.open("a", encoding="utf-8") as directions:
            directions.write("\n## d-non123\n\n- scope: everywhere\n")
        result = self.run_renderer("personal")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output("personal").read_bytes(), previous)

    def test_source_only_preamble_is_not_rendered(self):
        self.directions.write_text(
            self.preamble + "<!-- source-only -->\nHow to write an entry.\n<!-- /source-only -->\n\nScopes match classes.\n\n"
            + self.entries["everywhere"], encoding="utf-8",
        )
        result = self.run_renderer("agent")
        self.assertEqual(result.returncode, 0, result.stderr)
        rendered = self.output("agent").read_text(encoding="utf-8")
        self.assertIn(self.preamble + "Scopes match classes.\n", rendered)
        self.assertNotIn("How to write an entry.", rendered)
        self.assertNotIn("source-only", rendered)

    def test_unclosed_source_only_marker_preserves_previous_output(self):
        self.assertEqual(self.run_renderer("personal").returncode, 0)
        previous = self.output("personal").read_bytes()
        self.directions.write_text(
            self.preamble + "<!-- source-only -->\nA rule that must not vanish.\n\n" + self.entries["everywhere"],
            encoding="utf-8",
        )
        result = self.run_renderer("personal")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.output("personal").read_bytes(), previous)

    def test_warns_only_above_the_word_budget(self):
        result = self.run_renderer("personal")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        (self.notes / "agents" / "global-personal.md").write_text("word " * 2001, encoding="utf-8")
        result = self.run_renderer("personal")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("above the 2000-word budget", result.stderr)
        self.assertGreater(len(self.output("personal").read_text(encoding="utf-8").split()), 2000)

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
