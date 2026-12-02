#!/usr/bin/env python3
"""test/run.py's missing-tool policy: CI fails closed, elsewhere only the affected tests are left out."""
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("run", Path(__file__).resolve().parent / "run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)


def without(*missing):
    return lambda name: None if name in missing else f"/usr/bin/{name}"


class PolicyTest(unittest.TestCase):
    def test_everything_present_runs_everything(self):
        self.assertEqual(run.not_run_tests(without(), ci=""), {})

    def test_missing_tool_outside_ci_names_only_its_tests(self):
        skipped = run.not_run_tests(without("zsh", "codex"), ci="")
        self.assertEqual(skipped, {"codex-rules-test.sh": ["codex"], "machine-class-test.sh": ["zsh"],
                                   "zshenv-nvm-default-test.sh": ["zsh"], "zshrc-autosync-test.py": ["zsh"]})

    def test_missing_tool_in_ci_fails(self):
        with self.assertRaisesRegex(SystemExit, "zsh"):
            run.not_run_tests(without("zsh"), ci="true")

    def test_missing_shellcheck_always_fails(self):
        with self.assertRaisesRegex(SystemExit, "shellcheck"):
            run.not_run_tests(without("shellcheck"), ci="")

    def test_every_listed_test_exists(self):
        self.assertEqual([name for name in run.NEEDS if not (run.TEST / name).is_file()], [])


if __name__ == "__main__":
    unittest.main()
