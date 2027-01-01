#!/usr/bin/env python3
"""test/run.py's policies: CI fails closed on a missing tool, elsewhere only the affected tests are left out;
and how many tests run at once."""
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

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
                                   "zshenv-agent-glob-test.sh": ["zsh"],
                                   "zshenv-nvm-default-test.sh": ["zsh"], "zshrc-autosync-test.py": ["zsh"]})

    def test_missing_tool_in_ci_fails(self):
        with self.assertRaisesRegex(SystemExit, "zsh"):
            run.not_run_tests(without("zsh"), ci="true")

    def test_missing_shellcheck_always_fails(self):
        with self.assertRaisesRegex(SystemExit, "shellcheck"):
            run.not_run_tests(without("shellcheck"), ci="")

    def test_every_listed_test_exists(self):
        self.assertEqual([name for name in run.NEEDS if not (run.TEST / name).is_file()], [])


class SplitTest(unittest.TestCase):
    def test_every_job_is_in_exactly_one_part(self):
        queue = list(range(11))
        parts = [run.split(queue, f"{part}/3") for part in (1, 2, 3)]
        self.assertEqual(sorted(sum(parts, [])), queue)
        self.assertEqual(run.split(queue, None), queue)

    def test_a_part_outside_the_count_fails(self):
        for part_of in ("0/3", "4/3"):
            with self.subTest(part_of=part_of), self.assertRaisesRegex(SystemExit, "TEST_SPLIT"):
                run.split([1], part_of)


class MktempWrapperTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()

    def made(self, *arguments, real=None, **environ):
        """What the wrapper prints; `echo` in place of mktemp shows what it would have been given."""
        wrapper = self.base / "mktemp"
        wrapper.write_text(run.mktemp_wrapper(real or shutil.which("mktemp")))
        wrapper.chmod(0o755)
        return subprocess.check_output([str(wrapper), *arguments], text=True, cwd=self.base,
                                       env={"TMPDIR": str(self.base), **environ}).rstrip("\n")

    def test_a_call_without_a_template_lands_under_tmpdir(self):
        for arguments, is_kind in ((("-d",), Path.is_dir), ((), Path.is_file), (("-q", "-d"), Path.is_dir),
                                   (("-qd",), Path.is_dir)):
            with self.subTest(arguments=arguments):
                path = Path(self.made(*arguments))
                self.assertEqual(path.parent, self.base)
                self.assertTrue(is_kind(path))

    def test_any_other_call_passes_unchanged(self):
        for arguments in (("-d", "x.XXXXXX"), ("x.XXXXXX",), ("-t", "name"), ("-dt", "name"), ("-p", "/x"),
                          ("--tmpdir=/x",), ("-",)):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.made(*arguments, real=shutil.which("echo")), " ".join(arguments))
        self.assertEqual(self.made("-d", real=shutil.which("echo"), TMPDIR=""), "-d")


class WorkerCountTest(unittest.TestCase):
    def test_a_work_machine_runs_three_at_once_however_many_cpus_it_has(self):
        for cpus in (2, 12, 64):
            with self.subTest(cpus=cpus):
                self.assertEqual(run.worker_count({"MACHINE_CLASS": "work"}, cpus=cpus, load=0), 3 if cpus > 2 else 2)

    def test_other_machines_follow_the_cpu_count_between_4_and_16(self):
        for environ in ({}, {"MACHINE_CLASS": "personal"}, {"MACHINE_CLASS": ""}, {"MACHINE_CLASS": "agent"}):
            for cpus, expected in ((1, 2), (8, 6), (64, 16), (0, 3)):
                with self.subTest(environ=environ, cpus=cpus):
                    self.assertEqual(run.worker_count(environ, cpus=cpus, load=0), expected)

    def test_test_jobs_overrides_either_default(self):
        self.assertEqual(run.worker_count({"TEST_JOBS": "7", "MACHINE_CLASS": "work"}, cpus=12), 7)
        self.assertEqual(run.worker_count({"TEST_JOBS": "2"}, cpus=12), 2)

    def test_an_empty_test_jobs_is_ignored(self):
        self.assertEqual(run.worker_count({"TEST_JOBS": "", "MACHINE_CLASS": "work"}, cpus=12, load=0), 3)

    def test_busy_cores_are_left_alone_down_to_a_floor_of_two(self):
        for load, expected in ((0.4, 9), (5.0, 4), (10.6, 2), (43.0, 2)):
            with self.subTest(load=load):
                self.assertEqual(run.worker_count({}, cpus=12, load=load), expected)
        self.assertEqual(run.worker_count({"MACHINE_CLASS": "work"}, cpus=12, load=40), 2)

    def test_jobs_and_busy_cores_together_stay_under_80_percent(self):
        for cpus, load, expected in ((4, 0, 3), (12, 0, 9), (16, 2, 10), (20, 0, 16)):
            with self.subTest(cpus=cpus, load=load):
                self.assertEqual(run.worker_count({}, cpus=cpus, load=load), expected)

    def test_a_run_whose_turn_never_came_takes_two(self):
        self.assertEqual(run.worker_count({"TAKE_TURN_EXPIRED": "default"}, cpus=12, load=0), 2)
        self.assertEqual(run.worker_count({"TAKE_TURN_EXPIRED": "default", "TEST_JOBS": "5"}, cpus=12, load=0), 5)

    def test_busy_cores_is_within_the_machine(self):
        self.assertTrue(-0.01 <= run.busy_cores(4, interval=0.05) <= 4.01 or not Path("/proc/stat").exists())

    def test_without_proc_busy_cores_comes_from_ps(self):
        with mock.patch("builtins.open", side_effect=OSError), \
                mock.patch.object(run.subprocess, "check_output", return_value=" 150.0\n  50.0\n"):
            self.assertEqual(run.busy_cores(4), 2.0)

    def test_ci_takes_the_whole_limit_and_test_jobs_beats_the_load(self):
        self.assertEqual(run.worker_count({"CI": "true"}, cpus=4, load=6), 4)
        self.assertEqual(run.worker_count({"TEST_JOBS": "8"}, cpus=12, load=40), 8)


if __name__ == "__main__":
    unittest.main()
