#!/usr/bin/env python3
"""bin/heavy-slot and its wiring into `make verify` and the pre-commit path."""
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parent.parent
WRAPPER = ROOT / "bin" / "heavy-slot"
PATIENCE = 60  # seconds; only reached when something is broken or the machine is very loaded


class Run:
    """A process in its own group, with its stderr collected as it arrives."""

    def __init__(self, command, env, cwd):
        self.process = subprocess.Popen(command, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        text=True, start_new_session=True)
        self.lines = []
        self.reader = threading.Thread(target=lambda: self.lines.extend(self.process.stderr), daemon=True)
        self.reader.start()

    @property
    def stderr(self):
        return "".join(self.lines)

    def finish(self):
        status = self.process.wait(timeout=PATIENCE)
        self.reader.join(timeout=5)
        return status

    def stop(self):
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.process.wait()
        self.reader.join(timeout=5)
        self.process.stderr.close()


class HeavySlotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("CI", "GITHUB_ACTIONS", "HEAVY_SLOT_HELD", "MAKEFLAGS", "MAKELEVEL")
                    and not key.startswith("GIT_")}
        self.env.update(HOME=str(self.tmp), XDG_CACHE_HOME=str(self.tmp / "cache"), HEAVY_SLOTS="1")

    def start(self, *command, cwd=None, **env):
        run = Run(list(command), {**self.env, **env}, cwd or self.tmp)
        self.addCleanup(run.stop)
        return run

    def slot(self, *command, **env):
        return self.start(str(WRAPPER), *command, **env)

    def until(self, condition, what):
        deadline = time.monotonic() + PATIENCE
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {what}")
            time.sleep(0.02)

    def hold(self):
        ready = self.tmp / "holding"
        holder = self.slot("sh", "-c", f"touch {ready}; exec sleep 600")
        self.until(ready.exists, "the holder to start")
        return holder

    def assert_waits(self, run, holder, ran):
        self.until(lambda: "waiting" in run.stderr or run.process.poll() is not None, "a waiting message")
        self.assertIn(f"pid {holder.process.pid}", run.stderr)
        time.sleep(0.5)
        self.assertIsNone(run.process.poll())
        self.assertFalse(ran.exists())

    def test_waiter_names_holder_and_proceeds_after_sigkill(self):
        holder = self.hold()
        ran = self.tmp / "ran"
        waiter = self.slot("touch", str(ran))
        self.assert_waits(waiter, holder, ran)
        self.assertIn("sleep 600", waiter.stderr)
        self.assertIn(str(self.tmp), waiter.stderr)
        # Only the wrapper is killed; its command lives on and must not keep the slot.
        os.kill(holder.process.pid, signal.SIGKILL)
        holder.process.wait()
        killed = time.monotonic()
        self.until(ran.exists, "the waiter to run")
        self.assertLess(time.monotonic() - killed, 15)
        self.assertEqual(waiter.finish(), 0)

    def test_lone_run_does_not_wait_and_keeps_the_exit_status(self):
        run = self.slot("sh", "-c", "exit 7")
        self.assertEqual(run.finish(), 7)
        self.assertEqual(run.stderr, "")

    def test_nested_run_does_not_wait(self):
        run = self.slot(str(WRAPPER), "true")
        self.assertEqual(run.finish(), 0)
        self.assertNotIn("waiting", run.stderr)

    def test_marker_of_a_dead_parent_is_ignored(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        holder = self.hold()
        ran = self.tmp / "ran"
        waiter = self.slot("touch", str(ran), HEAVY_SLOT_HELD=str(dead.pid))
        self.assert_waits(waiter, holder, ran)

    def test_ci_runs_do_not_wait(self):
        self.hold()
        for variable in ("CI", "GITHUB_ACTIONS"):
            run = self.slot("true", **{variable: "true"})
            self.assertEqual(run.finish(), 0)
            self.assertEqual(run.stderr, "")

    def test_a_second_slot_admits_a_second_run(self):
        self.hold()
        run = self.slot("true", HEAVY_SLOTS="2")
        self.assertEqual(run.finish(), 0)
        self.assertEqual(run.stderr, "")

    def test_zero_slots_turns_the_limit_off(self):
        self.hold()
        run = self.slot("true", HEAVY_SLOTS="0")
        self.assertEqual(run.finish(), 0)

    def test_unusable_lock_directory_runs_anyway(self):
        blocker = self.tmp / "file"
        blocker.touch()
        run = self.slot("true", XDG_CACHE_HOME=str(blocker))
        self.assertEqual(run.finish(), 0)
        self.assertIn("running without a slot", run.stderr)

    def test_missing_command_is_127(self):
        self.assertEqual(self.slot(str(self.tmp / "absent")).finish(), 127)

    def test_termination_reaches_the_command(self):
        ready, caught = self.tmp / "ready", self.tmp / "caught"
        code = ("import pathlib, signal, sys, time\n"
                f"def stop(*_): pathlib.Path({str(caught)!r}).touch(); sys.exit(5)\n"
                "signal.signal(signal.SIGTERM, stop)\n"
                f"pathlib.Path({str(ready)!r}).touch()\n"
                "time.sleep(600)\n")
        run = self.slot(sys.executable, "-c", code)
        self.until(ready.exists, "the command to start")
        os.kill(run.process.pid, signal.SIGTERM)
        self.assertEqual(run.finish(), 5)
        self.assertTrue(caught.exists())

    def test_death_by_signal_is_passed_on(self):
        self.assertEqual(self.slot("sh", "-c", "kill -KILL $$").finish(), -signal.SIGKILL)

    def test_callable_by_name_on_path(self):
        run = self.start("heavy-slot", "true", PATH=f"{WRAPPER.parent}{os.pathsep}{self.env['PATH']}")
        self.assertEqual(run.finish(), 0)

    def fixture(self):
        """A tiny repository with the real wiring and a stub check and test."""
        repo = self.tmp / "repo"
        (repo / "bin").mkdir(parents=True)
        (repo / "test").mkdir()
        for path in ("Makefile", "bin/heavy-slot", "bin/verify-staged.sh"):
            shutil.copy2(ROOT / path, repo / path)
        ran = self.tmp / "ran"
        (repo / "bin" / "lint-shell.sh").write_text("true\n")
        (repo / "test" / "run.py").write_text(f"open({str(ran)!r}, 'w')\n")
        for args in (["init", "-q"], ["add", "-A"]):
            subprocess.run(["git", *args], cwd=repo, env=self.env, check=True)
        return repo, ran

    def check_wiring(self, *command):
        repo, ran = self.fixture()
        holder = self.hold()
        run = self.start(*command, cwd=repo)
        self.assert_waits(run, holder, ran)
        holder.stop()
        self.assertEqual(run.finish(), 0, run.stderr)
        self.assertTrue(ran.exists())

    def test_make_verify_takes_a_slot(self):
        self.check_wiring("make", "verify")

    def test_verify_staged_takes_a_slot(self):
        self.check_wiring("bash", "bin/verify-staged.sh")

    def test_verify_staged_names_the_checkout_not_the_snapshot(self):
        repo, _ = self.fixture()
        ready = self.tmp / "in-test"
        (repo / "test" / "run.py").write_text(f"import time\nopen({str(ready)!r}, 'w')\ntime.sleep(600)\n")
        subprocess.run(["git", "add", "-A"], cwd=repo, env=self.env, check=True)
        holder = self.start("bash", "bin/verify-staged.sh", cwd=repo)
        self.until(lambda: ready.exists() or holder.process.poll() is not None, "verify to start")
        record = (self.tmp / "cache" / "heavy-slot" / "slot-0.lock").read_text()
        self.assertIn(f'"repository": "{repo}"', record)
        os.killpg(holder.process.pid, signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
