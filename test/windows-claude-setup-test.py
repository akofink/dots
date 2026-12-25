#!/usr/bin/env python3
"""Static checks for the opt-in Windows-native Claude/Codex setup."""
from pathlib import Path
import os
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "setup/windows-claude.sh"
GUIDANCE = ROOT / "templates/windows-home/CLAUDE.md"


class WindowsClaudeSetupTest(unittest.TestCase):
    def test_script_copies_canonical_common_skills_to_native_config(self):
        script = SCRIPT.read_text()
        self.assertIn('notes_repo/agents/skills/$skill', script)
        self.assertIn('"$claude_config/skills" "$codex_config/skills"', script)
        self.assertIn('cp -RL -- "$source/."', script)
        self.assertNotIn("ln -s", script)
        for skill in (
            "agent-feedback-guidance", "akagent", "agent-orchestrator",
            "coding-workflow", "durable-work-notes", "pr-review",
            "quota-axi", "skills-via-dots-notes", "task-self-cleanup", "tmux",
        ):
            self.assertIn(f"  {skill}\n", script)

    def test_everything_it_overwrites_is_backed_up(self):
        """Runs the real script against a stand-in Windows home, never the real one."""
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            home, windows, notes, backups, tools = (base / n for n in ("home", "win", "notes", "backups", "tools"))
            for folder in (home, windows, tools):
                folder.mkdir()
            script = SCRIPT.read_text()
            for skill in script.split("common_skills=(\n")[1].split("\n)")[0].split():
                (notes / "agents/skills" / skill).mkdir(parents=True)
                (notes / "agents/skills" / skill / "SKILL.md").write_text("new\n")
            (tools / "wslpath").write_text('#!/bin/sh\nprintf "%s\\n" "$2"\n')
            (tools / "wslpath").chmod(0o755)
            mine = {
                ".claude/skills/tmux/mine.txt": "my note\n",
                ".claude/CLAUDE.md": "my claude\n",
                ".codex/AGENTS.md": "my agents\n",
                ".codex/hooks.json": '{"mine": 1}\n',
                ".codex/hooks/tmux-agent-state.py": "my hook\n",
            }
            for name, text in mine.items():
                (windows / name).parent.mkdir(parents=True, exist_ok=True)
                (windows / name).write_text(text)
            env = {"HOME": str(home), "PATH": f"{tools}:{os.environ['PATH']}", "NOTES_REPO": str(notes),
                   "WINDOWS_HOME": str(windows), "DOTS_BACKUP_DIR": str(backups), "UTIL_SETUP_COMPLETE": "1"}

            def run():
                subprocess.run(["bash", str(SCRIPT)], env=env, check=True, capture_output=True)

            def saved():
                return sorted(p.read_text() for p in backups.rglob("*") if p.is_file())

            run()
            for text in mine.values():
                self.assertIn(text, saved())
            self.assertEqual((windows / ".claude/skills/tmux/SKILL.md").read_text(), "new\n")
            self.assertIn('"mine": 1', (windows / ".codex/hooks.json").read_text())
            first = saved()
            run()
            # The second run changes nothing but keeps one copy of the merged hooks file.
            self.assertEqual(len(saved()), len(first) + 1)
            run()
            self.assertEqual(len(saved()), len(first) + 1)

    def test_personal_only_skill_exclusion_is_explicit_and_testable(self):
        script = SCRIPT.read_text()
        self.assertIn("Personal-only sandustry-play is not", script)
        self.assertNotIn("  sandustry-play\n", script)

    def test_guidance_uses_script_file_for_wsl_operations(self):
        guidance = GUIDANCE.read_text()
        self.assertIn("wsl.exe --distribution Ubuntu --exec bash", guidance)
        self.assertIn("do not compose nested PowerShell, WSL, and shell quoting", guidance)
        self.assertIn("notes-task open my-task", guidance)
        self.assertIn("akagent task inspect my-task", guidance)
        self.assertIn("native Windows", guidance)


if __name__ == "__main__":
    unittest.main()
