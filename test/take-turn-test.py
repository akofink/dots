#!/usr/bin/env python3
"""bin/take-turn: one command at a time per ID."""
import fcntl
import json
import os
from pathlib import Path
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

WRAPPER = str(Path(__file__).resolve().parent.parent / "bin" / "take-turn")
PATIENCE = 60  # seconds; only reached when something is broken or the machine is very loaded


class TakeTurnTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {key: value for key, value in os.environ.items()
                    if key not in ("TAKE_TURN_HELD", "AKAGENT_TASK_ID", "HC_TERMINAL_ID")}
        self.env["HOME"] = str(self.tmp)

    def start(self, *arguments, **env):
        log = tempfile.NamedTemporaryFile(dir=self.tmp, delete=False)
        with log:
            process = subprocess.Popen([WRAPPER, *arguments], env={**self.env, **env}, cwd=self.tmp,
                                       stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        process.output = lambda: Path(log.name).read_text()
        self.addCleanup(self.stop, process)
        return process

    def stop(self, process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        process.wait()

    def until(self, condition, what):
        deadline = time.monotonic() + PATIENCE
        while not condition():
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {what}")
            time.sleep(0.02)

    def hold(self, *identifier, prefix=(), **env):
        """A take-turn whose command records its pid and then sleeps."""
        ready = self.tmp / "holding"
        ready.unlink(missing_ok=True)
        holder = self.start(*identifier, "--", *prefix, "sh", "-c", f"echo $$ > {ready}.new; mv {ready}.new {ready}; exec sleep 600", **env)
        self.until(ready.exists, "the holder to start")
        holder.command_pid = int(ready.read_text())
        return holder

    def wait_behind(self, holder, *identifier, **env):
        ran = self.tmp / "ran"
        waiter = self.start(*identifier, "--", "touch", str(ran), **env)
        self.until(lambda: "waiting for" in waiter.output() or waiter.poll() is not None, "a waiting message")
        self.assertIn(f"pid {holder.pid}", waiter.output())
        time.sleep(0.5)
        self.assertIsNone(waiter.poll())
        self.assertFalse(ran.exists())
        return waiter

    def status(self):
        return subprocess.check_output([WRAPPER, "--status"], env=self.env, text=True, timeout=PATIENCE)

    def test_the_command_runs_niced_without_adding_up(self):
        base = os.nice(0)
        show = [sys.executable, "-c", "import os; print(os.nice(0))"]
        for arguments, env, expected in (([], {}, max(base, 10)), ([WRAPPER, "other", "--"], {}, max(base, 10)),
                                         ([], {"TAKE_TURN_NICE": "0"}, base)):
            with self.subTest(arguments=arguments, env=env):
                process = self.start("--", *arguments, *show, **env)
                self.assertEqual(process.wait(timeout=PATIENCE), 0)
                self.assertEqual(int(process.output().split()[-1]), expected)

    def test_a_bounded_wait_runs_the_command_without_the_turn(self):
        self.hold()
        show = ("import os; print('ran', os.environ.get('TAKE_TURN_EXPIRED'), "
                "os.environ.get('TAKE_TURN_WAIT'), os.environ.get('TAKE_TURN_HELD'))")
        process = self.start("--", sys.executable, "-c", show, TAKE_TURN_WAIT="0.5")
        self.assertEqual(process.wait(timeout=PATIENCE), 0)
        self.assertIn("running without the turn", process.output())
        self.assertIn("ran default None None", process.output())

    def test_waiter_names_holder_and_runs_once_it_is_sigkilled(self):
        holder = self.hold(AKAGENT_TASK_ID="first-task")
        waiter = self.wait_behind(holder)
        self.assertIn(f"held by first-task (pid {holder.pid})", waiter.output())
        self.assertIn("(program: 'sh')", waiter.output())
        os.kill(holder.pid, signal.SIGKILL)  # only take-turn: its command lives on without the lock
        holder.wait()
        self.assertEqual(waiter.wait(timeout=15), 0)
        self.assertTrue((self.tmp / "ran").exists())

    def test_lock_is_released_when_the_command_is_killed(self):
        holder = self.hold()
        waiter = self.wait_behind(holder)
        os.kill(holder.command_pid, signal.SIGKILL)
        self.assertEqual(holder.wait(timeout=PATIENCE), -signal.SIGKILL)
        self.assertEqual(waiter.wait(timeout=15), 0)

    def test_ids_are_independent(self):
        holder = self.hold()
        self.assertEqual(self.start("test-db", "--", "true").wait(timeout=PATIENCE), 0)
        self.wait_behind(holder)

    def test_nested_call_for_a_held_id_runs_through(self):
        nested = self.start("db", "--", WRAPPER, "other", "--", WRAPPER, "db", "--", "true")
        self.assertEqual(nested.wait(timeout=PATIENCE), 0)

    def test_marker_of_a_dead_holder_is_ignored(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        holder = self.hold()
        self.wait_behind(holder, TAKE_TURN_HELD=f"default={dead.pid}")

    def test_exit_code_and_stdin_pass_through(self):
        result = subprocess.run([WRAPPER, "--", "sh", "-c", "cat; exit 7"], env=self.env, input="hello",
                                capture_output=True, text=True, timeout=PATIENCE)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (7, "hello", ""))

    def test_signals_pass_through(self):
        for number in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(signal=number.name):
                ready = self.tmp / f"ready-{number}"
                code = ("import pathlib, signal, sys, time\n"
                        f"signal.signal({int(number)}, lambda *_: sys.exit(5))\n"
                        f"pathlib.Path({str(ready)!r}).touch()\n"
                        "time.sleep(600)\n")
                run = self.start("--", sys.executable, "-c", code)
                self.until(ready.exists, "the command to start")
                os.kill(run.pid, number)
                self.assertEqual(run.wait(timeout=PATIENCE), 5)

    def test_bad_usage(self):
        for arguments in ([], ["true"], ["--"], ["../outside", "--", "true"], ["a", "b", "--", "true"]):
            self.assertEqual(self.start(*arguments).wait(timeout=PATIENCE), 2, arguments)
        self.assertFalse((self.tmp / ".cache").exists())

    def queued(self, number, order):
        waiter = self.start("--", "sh", "-c", f"echo {number} >> {order}")
        self.until(lambda: len(list((self.tmp / ".cache" / "take-turn" / "default").glob("waiting-*"))) == number + 1,
                   "the waiter to queue")
        return waiter

    def test_waiters_are_served_in_arrival_order(self):
        holder = self.hold()
        order = self.tmp / "order"
        waiters = [self.queued(number, order) for number in range(6)]
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait()
        os.kill(holder.command_pid, signal.SIGKILL)
        for waiter in waiters:
            self.assertEqual(waiter.wait(timeout=PATIENCE), 0)
        self.assertEqual(order.read_text().split(), [str(number) for number in range(6)])

    def test_a_dead_waiter_first_in_line_does_not_block_the_line(self):
        holder = self.hold()
        order = self.tmp / "order"
        first = self.queued(0, order)
        second = self.queued(1, order)
        self.stop(first)
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait()
        os.kill(holder.command_pid, signal.SIGKILL)
        self.assertEqual(second.wait(timeout=PATIENCE), 0)
        self.assertEqual(order.read_text().split(), ["1"])

    def test_status_lists_the_holder_and_waiters_by_name(self):
        holder = self.hold("test-db", HC_TERMINAL_ID="t1")
        waiter = self.wait_behind(holder, "test-db")
        output = self.status()
        self.assertRegex(output, rf"test-db: held \d+s by hc t1 \(pid {holder.pid}\) \(program: 'sh'\)")
        self.assertRegex(output, rf"test-db: waiting \d+s: pid {waiter.pid} \(program: 'touch'\)")

    def test_status_and_waiting_log_omit_holder_and_waiter_arguments(self):
        prefix = ("env", "GITHUB_TOKEN=secret-value")
        holder = self.hold(prefix=prefix)
        waiter = self.start("--", *prefix, "true")
        self.until(lambda: "waiting for" in waiter.output(), "a waiting message")
        status = self.status()
        self.assertIn(f"pid {holder.pid}", status)
        self.assertIn(f"pid {waiter.pid}", status)
        directory = self.tmp / ".cache" / "take-turn" / "default"
        records = [directory / "holder.lock", *directory.glob("waiting-*")]
        self.assertEqual(len(records), 2)
        outputs = [("status", status), ("waiting log", waiter.output())]
        outputs.extend((path.name, path.read_text()) for path in records)
        for label, output in outputs:
            with self.subTest(output=label):
                self.assertNotIn("secret-value", output)

    def test_status_and_waiting_log_do_not_echo_legacy_records(self):
        directory = self.tmp / ".cache" / "take-turn" / "default"
        directory.mkdir(parents=True)
        legacy = {"pid": os.getpid(), "who": "legacy", "since": time.time(),
                  "what": "in /path: env GITHUB_TOKEN=secret-value true"}
        with (directory / "holder.lock").open("w") as record:
            fcntl.flock(record, fcntl.LOCK_EX)
            json.dump(legacy, record)
            record.flush()
            waiter = self.start("--", "true")
            self.until(lambda: "waiting for" in waiter.output(), "a waiting message")
            for output in (self.status(), waiter.output()):
                self.assertIn("legacy", output)
                self.assertNotIn("secret-value", output)

    def old_record(self, path, pid):
        """A made-up record as versions that kept the command line wrote it."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"pid": pid, "who": "legacy", "since": 1.5,
                                    "what": "in /path: env GITHUB_TOKEN=secret-value " + "x" * 400}))
        return path

    def test_status_rewrites_old_records_of_gone_holders_without_arguments(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        root = self.tmp / ".cache" / "take-turn"
        # The second pid is alive but holds no lock: the lock, not the pid, says who is gone.
        records = [self.old_record(root / "default" / "holder.lock", dead.pid),
                   self.old_record(root / "other" / "holder.lock", os.getpid()),
                   self.old_record(root / "other" / "waiting-new-gone", dead.pid),
                   # Left by a waiter that died between writing its record and renaming it.
                   self.old_record(root / "other" / "new-gone", dead.pid)]
        self.assertEqual(self.status(), "nobody is holding or waiting\n")
        for path in records:
            with self.subTest(path=path.relative_to(root)):
                record = json.loads(path.read_text())
                self.assertEqual((record["who"], record["since"], record["what"]), ("legacy", 1.5, ""))
                self.assertNotIn("secret-value", path.read_text())

    def test_old_records_of_live_holders_are_untouched_until_they_end(self):
        directory = self.tmp / ".cache" / "take-turn" / "default"
        # status skips a locked record before scrubbing it, except a new-* one: that one needs scrub's own lock.
        names = ("holder.lock", "waiting-new-live", "new-live")
        paths = [self.old_record(directory / name, os.getpid()) for name in names]
        before = [path.read_bytes() for path in paths]
        files = [path.open() for path in paths]
        for file in files:
            self.addCleanup(file.close)
            fcntl.flock(file, fcntl.LOCK_EX)
        self.assertIn("legacy", self.status())
        self.assertEqual([path.read_bytes() for path in paths], before)
        for file in files:
            file.close()
        self.status()
        for path in paths:
            self.assertNotIn("secret-value", path.read_text())

    def test_scrub_reads_again_once_it_holds_the_lock(self):
        path = self.old_record(self.tmp / "holder.lock", os.getpid())
        successor = json.dumps({"pid": os.getpid(), "who": "next", "since": 2.5, "what": "", "program": "true"})
        flock = fcntl.flock

        def replaced_first(file, operation):
            path.write_text(successor)  # a holder came and went between the first read and the lock
            flock(file, operation)

        scrub = runpy.run_path(WRAPPER)["scrub"]
        with mock.patch.object(fcntl, "flock", replaced_first):
            scrub(path)
        self.assertEqual(path.read_text(), successor)

    def test_status_never_shows_the_dead(self):
        self.assertEqual(self.status(), "nobody is holding or waiting\n")
        holder = self.hold(AKAGENT_TASK_ID="first-task")
        waiter = self.wait_behind(holder, AKAGENT_TASK_ID="second-task")
        self.assertIn("second-task", self.status())
        self.stop(waiter)
        output = self.status()
        self.assertIn("first-task", output)
        self.assertNotIn("second-task", output)
        self.stop(holder)
        self.assertEqual(self.status(), "nobody is holding or waiting\n")


if __name__ == "__main__":
    unittest.main()
