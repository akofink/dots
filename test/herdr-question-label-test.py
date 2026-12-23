#!/usr/bin/env python3
# herdr/question-label.py: the question rule, the hook's hc calls, and its settings entries.
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "herdr" / "question-label.py"
spec = importlib.util.spec_from_file_location("question_label", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class RuleTest(unittest.TestCase):
    def test_questions(self):
        for message, expected in (
            ("Done.\n\nShould I push it?", "Should I push it?"),
            ("I fixed it. Want me to merge?\n\n", "Want me to merge?"),
            ("**Which one do you want?**", "Which one do you want?"),
            ("- Push `main` now?", "Push main now?"),
            ("He asked \"why?\"", "He asked \"why?"),
            ("続けますか？", "続けますか？"),
            ("```\nx\n```\nRun it?", "Run it?"),
        ):
            self.assertEqual(module.question(message), expected, message)

    def test_not_questions(self):
        for message in (None, "", "  \n", "Done.", "Ready? I went ahead.", "Which?\n\n- a\n- b",
                        "Proceed? (y/n)", "```\nwhy?\n```", "```sh\necho ?"):
            self.assertIsNone(module.question(message), message)

    def test_long_question_keeps_its_end(self):
        text = module.question("a " * 300 + "ok?")
        self.assertEqual(len(text), module.LIMIT)
        self.assertTrue(text.startswith("…") and text.endswith("ok?"))


class HookTest(unittest.TestCase):
    def run_hook(self, payload, command=None, **env):
        with tempfile.TemporaryDirectory() as tmp:
            calls = Path(tmp) / "calls"
            hc = Path(tmp) / "hc"
            hc.write_text(f'#!/bin/sh\nprintf "%s|" "$@" >>"{calls}"\nexit {env.pop("HC_EXIT", 0)}\n')
            hc.chmod(0o755)
            base = {"PATH": f"{tmp}:{os.environ['PATH']}", "HOME": tmp, "HC_TERMINAL_ID": "t9",
                    "CLAUDE_CODE_ENTRYPOINT": "cli"}
            base.update(env)
            result = subprocess.run(command or [sys.executable, str(SCRIPT)], input=payload,
                                    env=base, capture_output=True, text=True, timeout=20)
            self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
            return calls.read_text() if calls.exists() else ""

    def stop(self, message, **extra):
        return json.dumps({"hook_event_name": "Stop", "last_assistant_message": message, **extra})

    def test_sets_and_clears(self):
        self.assertEqual(self.run_hook(self.stop("Merge it?")), "label|t9|needs.question=Merge it?|")
        cleared = "label|t9|needs.question=|"
        self.assertEqual(self.run_hook(self.stop("Merged.")), cleared)
        for event in ("UserPromptSubmit", "SessionStart", "SessionEnd"):
            self.assertEqual(self.run_hook(json.dumps({"hook_event_name": event})), cleared, event)

    def test_does_nothing(self):
        for payload, env in (
            (self.stop("Merge it?"), {"HC_TERMINAL_ID": ""}),
            (self.stop("Merge it?"), {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}),
            (self.stop("Merge it?"), {"CURSOR_VERSION": "1"}),
            (self.stop("Merge it?", agent_id="a1"), {}),
            (json.dumps({"hook_event_name": "SessionStart", "source": "compact"}), {}),
            ("not json", {}),
            ("[]", {}),
        ):
            self.assertEqual(self.run_hook(payload, **env), "", (payload, env))

    def test_hc_failure_and_missing_script_do_not_fail_the_hook(self):
        self.run_hook(self.stop("Merge it?"), HC_EXIT=2)
        self.assertEqual(self.run_hook(self.stop("Merge it?"), command=["sh", "-c", module.COMMAND]), "")


class SettingsTest(unittest.TestCase):
    def test_install_twice_then_remove_keeps_other_hooks(self):
        with tempfile.TemporaryDirectory() as home:
            settings = Path(home) / ".claude/settings.json"
            settings.parent.mkdir()
            original = {"model": "x", "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "other"}]}]}}
            settings.write_text(json.dumps(original))
            settings.chmod(0o600)

            def manage(action):
                subprocess.run([sys.executable, str(SCRIPT), action], env={**os.environ, "HOME": home},
                               check=True, timeout=20)
                return json.loads(settings.read_text())

            installed = manage("install")
            self.assertEqual(manage("install"), installed)
            self.assertEqual(sorted(installed["hooks"]), sorted(module.EVENTS))
            self.assertEqual(len(installed["hooks"]["Stop"]), 2)
            self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
            link = Path(home) / ".claude/hooks/herdr-question.py"
            self.assertEqual(link.resolve(), SCRIPT)
            self.assertEqual(manage("remove"), original)
            self.assertFalse(link.is_symlink())


if __name__ == "__main__":
    unittest.main()
