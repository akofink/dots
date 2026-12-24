#!/usr/bin/env python3
"""test/run.py's policies: CI fails closed on a missing tool, elsewhere only the affected tests are left out;
and how many tests run at once."""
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


class WorkerCountTest(unittest.TestCase):
    def test_a_work_machine_runs_three_at_once_however_many_cpus_it_has(self):
        for cpus in (2, 12, 64):
            with self.subTest(cpus=cpus):
                self.assertEqual(run.worker_count({"MACHINE_CLASS": "work"}, cpus=cpus, load=0), 3 if cpus > 2 else 2)

    def test_other_machines_follow_the_cpu_count_between_4_and_16(self):
        for environ in ({}, {"MACHINE_CLASS": "personal"}, {"MACHINE_CLASS": ""}, {"MACHINE_CLASS": "agent"}):
            for cpus, expected in ((1, 2), (8, 8), (64, 16), (0, 4)):
                with self.subTest(environ=environ, cpus=cpus):
                    self.assertEqual(run.worker_count(environ, cpus=cpus, load=0), expected)

    def test_test_jobs_overrides_either_default(self):
        self.assertEqual(run.worker_count({"TEST_JOBS": "7", "MACHINE_CLASS": "work"}, cpus=12), 7)
        self.assertEqual(run.worker_count({"TEST_JOBS": "2"}, cpus=12), 2)

    def test_an_empty_test_jobs_is_ignored(self):
        self.assertEqual(run.worker_count({"TEST_JOBS": "", "MACHINE_CLASS": "work"}, cpus=12, load=0), 3)

    def test_busy_cores_are_left_alone_down_to_a_floor_of_two(self):
        for load, expected in ((0.4, 12), (5.0, 7), (10.6, 2), (43.0, 2)):
            with self.subTest(load=load):
                self.assertEqual(run.worker_count({}, cpus=12, load=load), expected)
        self.assertEqual(run.worker_count({"MACHINE_CLASS": "work"}, cpus=12, load=40), 2)

    def test_ci_takes_the_whole_limit_and_test_jobs_beats_the_load(self):
        self.assertEqual(run.worker_count({"CI": "true"}, cpus=4, load=6), 4)
        self.assertEqual(run.worker_count({"TEST_JOBS": "8"}, cpus=12, load=40), 8)


if __name__ == "__main__":
    unittest.main()
