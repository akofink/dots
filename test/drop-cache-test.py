#!/usr/bin/env python3
"""bin/drop-cache.py and setup/drop-cache.sh with fake meminfo, typeperf, sudo and systemctl."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("drop_cache", ROOT / "bin/drop-cache.py")
drop_cache = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drop_cache)

LOW = '"(PDH-CSV 4.0)","x"\\r\\n"12/31/2026 09:00:00.000","3221225472.000000"\\r\\n'


class Check(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.asked = self.tmp / "asked"
        self.meminfo(file_gib=10)
        self.windows(LOW)

    def meminfo(self, file_gib, dirty_gib=0, mapped_gib=0, shmem_gib=0):
        kib = {"Active(file)": file_gib / 2, "Inactive(file)": file_gib / 2, "Dirty": dirty_gib, "Writeback": 0,
               "Mapped": mapped_gib, "Shmem": shmem_gib, "Cached": file_gib + shmem_gib}
        (self.tmp / "meminfo").write_text("".join(f"{k}: {int(v * 1024 ** 2)} kB\n" for k, v in kib.items()))

    def windows(self, output, code=0, script=""):
        fake = self.tmp / "typeperf"
        fake.write_text(f"#!/bin/sh\n: > '{self.asked}'\n{script}\nprintf '%b' '{output}'\nexit {code}\n")
        fake.chmod(0o755)

    def check(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = drop_cache.main(["check", "--meminfo", str(self.tmp / "meminfo"), "--typeperf",
                                    str(self.tmp / "typeperf"), "--state-dir", str(self.tmp), *extra])
        self.out = out.getvalue()
        return code

    def wait_minutes(self):
        return (float((self.tmp / "ask-after").read_text()) - time.time()) / 60

    def test_low_windows_and_large_cache_drops_once_per_cooldown(self):
        self.assertEqual(0, self.check())
        self.assertIn("Windows had 3.0 GiB available, 10.0 GiB", self.out)
        self.assertAlmostEqual(30, self.wait_minutes(), delta=1)
        self.asked.unlink()
        self.assertEqual(1, self.check())
        self.assertFalse(self.asked.exists(), "Windows was asked during the cooldown")
        (self.tmp / "ask-after").write_text(f"{time.time() - 1}\n")
        self.assertEqual(0, self.check())

    def test_no_reading_is_said_once_and_not_retried_at_once(self):
        self.windows("", 1)
        self.assertEqual(1, self.check())
        self.assertIn("no reading from Windows", self.out)
        self.assertAlmostEqual(15, self.wait_minutes(), delta=1)
        self.asked.unlink()
        self.assertEqual(1, self.check())
        self.assertFalse(self.asked.exists())

    def test_how_soon_windows_is_asked_again_follows_its_room(self):
        self.windows(LOW.replace("3221225472", "8589934592"))
        self.assertEqual(1, self.check())
        self.assertFalse((self.tmp / "ask-after").exists())
        self.windows(LOW.replace("3221225472", "16106127360"))
        self.assertEqual(1, self.check())
        self.assertAlmostEqual(10, self.wait_minutes(), delta=1)

    def test_clock_stepped_back_does_not_block_for_ever(self):
        (self.tmp / "ask-after").write_text(f"{time.time() + 3600}\n")
        self.assertEqual(0, self.check())

    def test_unreadable_stamp_waits(self):
        (self.tmp / "ask-after").write_text("garbage")
        self.assertEqual(1, self.check())
        self.assertFalse(self.asked.exists())
        float((self.tmp / "ask-after").read_text())

    def test_no_state_directory_or_unwritable_stamp_leaves_the_cache(self):
        self.assertEqual(1, self.check("--state-dir", ""))
        self.assertEqual(1, self.check("--state-dir", str(self.tmp / "missing")))

    def test_small_cache_does_not_ask_windows(self):
        for args in ({"file_gib": 3}, {"file_gib": 10, "dirty_gib": 7}, {"file_gib": 10, "mapped_gib": 7},
                     {"file_gib": 1, "shmem_gib": 9}):
            with self.subTest(args):
                self.meminfo(**args)
                self.assertEqual(1, self.check())
                self.assertFalse(self.asked.exists())

    def test_windows_with_room_leaves_the_cache(self):
        self.windows(LOW.replace("3221225472", "12884901888"))
        self.assertEqual(1, self.check())
        self.assertNotIn("dropping", self.out)

    def test_decimal_comma(self):
        self.windows(LOW.replace(".000000", ",000000"))
        self.assertEqual(0, self.check())

    def test_bad_readings_leave_the_cache(self):
        for output, code in (("", 0), (LOW, 1), ("Error: No valid counters.\\r\\n", 0),
                             (LOW.replace("3221225472.000000", " "), 0), (LOW.replace("3221225472", "-1"), 0),
                             (LOW.replace("3221225472.000000", "0"), 0), (LOW + LOW, 0),
                             (LOW.replace('000000"', '000000","1"'), 0), (LOW[:-12], 0)):
            with self.subTest(output=output, code=code):
                (self.tmp / "ask-after").unlink(missing_ok=True)
                self.windows(output, code)
                self.assertEqual(1, self.check())
                self.assertIn("no reading", self.out)

    def test_hung_windows_program_is_killed_in_time(self):
        self.windows(LOW, script="sleep 60")
        began = time.monotonic()
        self.assertEqual(1, self.check("--timeout", "0.5"))
        self.assertLess(time.monotonic() - began, 10)

    def test_missing_windows_program_or_meminfo(self):
        self.assertEqual(1, self.check("--typeperf", str(self.tmp / "absent")))
        self.assertEqual(1, self.check("--meminfo", str(self.tmp / "absent")))
        (self.tmp / "meminfo").write_text("MemTotal: 1 kB\n")
        self.assertEqual(1, self.check())

    def test_the_unit_passes_no_override_and_root_runs_one_fixed_command(self):
        lines = (ROOT / "templates/systemd/dots-drop-cache.service").read_text().splitlines()
        self.assertIn("ExecCondition=/usr/bin/python3 -I /usr/local/libexec/dots/drop-cache check", lines)
        self.assertEqual(["ExecStart=+/bin/sh -c 'echo 1 > /proc/sys/vm/drop_caches'"],
                         [line for line in lines if line.startswith("ExecStart")])
        self.assertFalse([line for line in lines if line.startswith("Environment")])


class Setup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        for name in ("bin", "run", "root", "home"):
            (self.tmp / name).mkdir()
        self.log = self.tmp / "log"
        self.stub("sudo", '[ -e "$STUBS/nosudo" ] && exit 1\nshift\n[ "$1" = true ] && exit 0\nexec "$@"')
        self.stub("systemctl", 'if [ "$1" = is-enabled ]; then cat "$STUBS/state" 2>/dev/null; exit 0; fi\n'
                  'echo "$*" >> "$STUBS/log"\nif [ "$1" = enable ]; then echo enabled > "$STUBS/state"; fi')
        (self.tmp / "release").write_text("6.18.0-microsoft-standard-WSL2\n")

    def stub(self, name, body):
        path = self.tmp / "bin" / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def setup_run(self):
        env = dict(os.environ, PATH=f"{self.tmp / 'bin'}:{os.environ['PATH']}", STUBS=str(self.tmp),
                   HOME=str(self.tmp / "home"), DOTS_REPO=str(ROOT), DOTS_SYSTEM_ROOT=str(self.tmp / "root"),
                   DOTS_PROC_OSRELEASE=str(self.tmp / "release"), DOTS_SYSTEMD_RUNTIME=str(self.tmp / "run"),
                   UTIL_SETUP_COMPLETE="", DROP_CACHE_SETUP_COMPLETE="")
        script = 'UTIL_SETUP_COMPLETE=1; warn() { echo "$@" >&2; }; source "$DOTS_REPO/setup/drop-cache.sh"'
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30,
                              stdin=subprocess.DEVNULL)

    def installed(self):
        return sorted(str(p.relative_to(self.tmp / "root")) for p in (self.tmp / "root").rglob("*") if p.is_file())

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    @unittest.skipUnless(Path("/usr/bin/python3").exists() and os.uname().sysname == "Linux", "installs on Linux only")
    def test_installs_once_and_leaves_a_masked_timer(self):
        result = self.setup_run()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(["usr/local/lib/systemd/system/dots-drop-cache.service",
                          "usr/local/lib/systemd/system/dots-drop-cache.timer",
                          "usr/local/libexec/dots/drop-cache"], self.installed())
        self.assertEqual(["daemon-reload", "enable --now dots-drop-cache.timer"], self.calls())
        self.assertEqual(0, self.setup_run().returncode)
        self.assertEqual(2, len(self.calls()), "an unchanged install ran again")
        (self.tmp / "state").write_text("masked\n")
        (self.tmp / "root/usr/local/libexec/dots/drop-cache").write_text("old")
        self.assertEqual(0, self.setup_run().returncode)
        self.assertEqual(["daemon-reload"], self.calls()[2:])

    @unittest.skipUnless(Path("/usr/bin/python3").exists() and os.uname().sysname == "Linux", "installs on Linux only")
    def test_without_passwordless_sudo_installs_nothing_and_succeeds(self):
        (self.tmp / "nosudo").touch()
        result = self.setup_run()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("passwordless sudo", result.stderr)
        self.assertEqual([], self.installed())

    def test_other_kernels_get_nothing(self):
        for release in ("6.8.0-generic", "4.4.0-19041-Microsoft"):
            (self.tmp / "release").write_text(release + "\n")
            self.assertEqual(0, self.setup_run().returncode)
            self.assertEqual([], self.installed())
            self.assertEqual([], self.calls())


if __name__ == "__main__":
    unittest.main()
