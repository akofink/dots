#!/usr/bin/env python3
"""bin/power-log.py with fake counters, graphics card and PowerShell."""
import datetime as dt
import importlib.util
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("power_log", ROOT / "bin/power-log.py")
power_log = importlib.util.module_from_spec(spec)
spec.loader.exec_module(power_log)

START = dt.datetime(2026, 3, 10, 12, 0).timestamp()


def row(time, **values):
    made = dict.fromkeys(power_log.FIELDS)
    made.update(values, time=dt.datetime.fromtimestamp(time).astimezone())
    return made


class SampleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.log = self.base / "log"
        env = mock.patch.dict(os.environ, {
            "POWER_LOG_POWERSHELL": str(self.base / "powershell"),
            "POWER_LOG_NVIDIA_SMI": str(self.base / "nvidia-smi"),
            "POWER_LOG_POWERCAP": str(self.base / "powercap"),
            "POWER_LOG_VCGENCMD": str(self.base / "vcgencmd"),
            "POWER_LOG_IOREG": str(self.base / "ioreg"),
        })
        env.start()
        self.addCleanup(env.stop)

    def program(self, name, body):
        path = self.base / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def counter(self, energy, millis):
        self.program("powershell", f"echo run >>'{self.base}/runs'\necho energy={energy}\necho time={millis}")

    def test_windows_counter_is_read_at_most_every_15_minutes(self):
        self.counter(5 * 10**12, 1_000_000)
        self.assertIsNone(power_log.sample(str(self.log), START)["cpu_wh"])
        self.assertIsNone(power_log.sample(str(self.log), START + 60)["cpu_wh"])
        self.counter(14 * 10**12, 1_900_000)
        row = power_log.sample(str(self.log), START + 900)
        self.assertEqual((row["cpu_wh"], row["cpu_seconds"]), (9.0, 900.0))
        self.assertEqual((self.base / "runs").read_text().count("run"), 2)

    def test_windows_restart_counts_from_the_restart(self):
        previous = {"energy": 5 * 10**12, "millis": 9_000_000, "wall": START}
        # The counter went back.
        self.assertEqual(power_log.windows_energy(previous, (10**12, 600_000), START + 900), (1.0, 600))
        # It climbed past the previous value, but Windows started after the previous reading.
        previous = {"energy": 10**12, "millis": 100_000, "wall": START}
        self.assertEqual(power_log.windows_energy(previous, (3 * 10**12, 300_000), START + 3600), (3.0, 300))

    def test_powershell_failure_leaves_fields_empty_and_keeps_the_last_reading(self):
        self.counter(10**12, 1_000_000)
        power_log.sample(str(self.log), START)
        self.program("powershell", "echo nonsense; exit 1")
        self.assertIsNone(power_log.sample(str(self.log), START + 900)["cpu_wh"])
        self.counter(3 * 10**12, 2_800_000)
        self.assertEqual(power_log.sample(str(self.log), START + 1800)["cpu_wh"], 2.0)

    def test_missing_nvidia_smi_is_not_an_error(self):
        row = power_log.sample(str(self.log), START)
        self.assertIsNone(row["gpu_watts"])
        self.assertIsNone(row["gpu_util"])
        self.assertIsNone(row["cpu_wh"])
        self.assertEqual(len(power_log.load_rows(str(self.log))), 1)

    def test_graphics_cards_are_summed(self):
        self.program("nvidia-smi", "echo '15.50, 5'\necho '[N/A], 40'\necho '10, 7'")
        self.assertEqual(power_log.gpu_sample(), (25.5, 40))

    def test_powercap_wraparound(self):
        package = self.base / "powercap/intel-rapl:0"
        package.mkdir(parents=True)
        (package / "name").write_text("package-0\n")
        (package / "max_energy_range_uj").write_text("10000000000\n")
        (package / "energy_uj").write_text("9000000000\n")
        power_log.sample(str(self.log), START)
        (package / "energy_uj").write_text("2600000000\n")
        row = power_log.sample(str(self.log), START + 60)
        self.assertEqual((row["cpu_wh"], row["cpu_seconds"]), (1.0, 60.0))
        self.assertIsNone(power_log.sample(str(self.log), START + 4000)["cpu_wh"])

    def test_a_year_of_full_rows_is_under_80_megabytes(self):
        longest = ("2026-03-10T12:00:00-05:00,999.9999,9999999.9,999.99,100,999.99,9999999,9999999,99999,999,999,"
                   "mac-system,999.999,9999999,100.0,999\n")
        self.assertLess(len(longest), 150)
        self.assertLess(len(longest) * 60 * 24 * 366, 80 * 10**6)

    def test_pi_rails_are_summed_without_unpaired_voltages(self):
        # A recorded Raspberry Pi 5 reading, cut to three rails and the two unpaired voltages.
        self.program("vcgencmd", """cat <<'END'
   3V3_SYS_A current(1)=0.13955800A
   1V8_SYS_A current(2)=0.19908970A
  VDD_CORE_A current(7)=1.25020000A
   3V3_SYS_V volt(9)=3.33508800V
   1V8_SYS_V volt(10)=1.80024200V
  VDD_CORE_V volt(15)=0.90820420V
     EXT5V_V volt(24)=5.14426000V
      BATT_V volt(25)=0.00256410V
END""")
        row = power_log.sample(str(self.log), START)
        self.assertEqual((row["source"], row["watts"], row["cpu_wh"]), ("pi-pmic", 1.959, None))
        self.assertEqual(power_log.sources(), ["pi-pmic"])
        self.assertIn("PMIC", power_log.report(power_log.load_rows(str(self.log))))

    def telemetry(self, total, count):
        data = plistlib.dumps([{"PowerTelemetryData": {"AccumulatedSystemLoad": total,
                                                       "SystemLoadAccumulatorCount": count}}])
        (self.base / "telemetry").write_bytes(data)
        self.program("ioreg", f"cat '{self.base}/telemetry'")

    def test_mac_average_between_two_readings(self):
        self.telemetry(1_000_000, 500)
        self.assertIsNone(power_log.sample(str(self.log), START)["watts"])
        self.assertIn("whole laptop", power_log.report(power_log.load_rows(str(self.log))))
        self.assertIsNone(power_log.sample(str(self.log), START + 60)["watts"])  # not updated yet
        self.telemetry(1_000_000 + 120 * 9000, 620)
        row = power_log.sample(str(self.log), START + 120)
        self.assertEqual((row["source"], row["watts"], row["watts_seconds"]), ("mac-system", 9.0, 120))
        self.telemetry(5000, 2)  # restarted
        self.assertIsNone(power_log.sample(str(self.log), START + 180)["watts"])
        text = power_log.report(power_log.load_rows(str(self.log)))
        self.assertIn("whole laptop", text)
        self.assertIn("9.0", text)

    def test_a_desktop_mac_has_no_source(self):
        self.program("ioreg", "true")
        self.assertEqual(power_log.sources(), [])

    def test_older_columns_are_left_in_their_own_file(self):
        self.log.mkdir()
        old = self.log / "power-2026-03.csv"
        old.write_text("time,cpu_wh\n2026-03-01T00:00:00+00:00,1\n")
        power_log.sample(str(self.log), START)
        self.assertEqual(old.read_text().count("\n"), 2)
        self.assertTrue((self.log / "power-2026-03.2.csv").exists())
        self.assertEqual(len(power_log.load_rows(str(self.log))), 2)

    def test_a_full_log_is_not_grown(self):
        with mock.patch.object(power_log, "MAX_LOG_BYTES", 1):
            power_log.sample(str(self.log), START)
            power_log.sample(str(self.log), START + 60)
        self.assertEqual(len(power_log.load_rows(str(self.log))), 1)


class ReportTest(unittest.TestCase):
    def test_arithmetic(self):
        rows = [row(START + 60 * i, gpu_watts=30.0, load1=4.0, mem_used_mib=1000.0 + i) for i in range(60)]
        rows[-1].update(cpu_wh=50.0, cpu_seconds=900.0, gpu_watts=90.0)
        rows += [row(START + 7200 + 60 * i, gpu_watts=10.0, load1=0.5) for i in range(15)]
        rows[-1].update(cpu_wh=5.0, cpu_seconds=900.0)
        days, groups = power_log.summarize(rows, 2.0)
        day = days[dt.date(2026, 3, 10)]
        self.assertAlmostEqual(day["gpu"].wh, (59 * 30 + 90 + 15 * 10) / 60)
        self.assertEqual(day["gpu"].peak, 90.0)
        self.assertAlmostEqual(day["cpu"].wh, 55.0)
        self.assertAlmostEqual(day["cpu"].average(), 110.0)
        self.assertAlmostEqual(day["cpu"].peak, 200.0)
        self.assertAlmostEqual(groups["cpu"][True].average(), 200.0)
        self.assertAlmostEqual(groups["cpu"][False].average(), 20.0)
        self.assertAlmostEqual(groups["gpu"][False].average(), 10.0)
        text = power_log.report(rows)
        self.assertIn("not the whole computer", text)
        self.assertIn("Memory high mark: 1059 of - MiB", text)

    def test_energy_is_divided_at_midnight(self):
        end = dt.datetime(2026, 3, 11, 0, 30).timestamp()
        days, _ = power_log.summarize([row(end, cpu_wh=40.0, cpu_seconds=7200.0)], 2.0)
        self.assertAlmostEqual(days[dt.date(2026, 3, 10)]["cpu"].wh, 30.0)
        self.assertAlmostEqual(days[dt.date(2026, 3, 11)]["cpu"].wh, 10.0)

    def test_since_and_cut_rows(self):
        with tempfile.TemporaryDirectory() as temp:
            Path(temp, "power-2026-03.csv").write_text(
                ",".join(power_log.FIELDS) + "\n2026-03-01T00:00:00+00:00,,,5,,,,,,,\n"
                "2026-03-05T00:00:00+00:00,,,6,,,,,,,\n2026-03-0")
            since = power_log.parse_since("2026-03-03", dt.datetime.now().astimezone())
            self.assertEqual([r["gpu_watts"] for r in power_log.load_rows(temp, since)], [6.0])


class SetupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / "home"
        self.bin = Path(temp.name) / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        self.calls = Path(temp.name) / "calls"
        for name in ("systemctl", "launchctl", "xcode-select"):
            # Nothing is loaded yet: `launchctl print` and `systemctl is-enabled` fail.
            self.program(name, f"echo {name} \"$@\" >>'{self.calls}'\ncase \"$*\" in print*|*is-enabled*) exit 1;; esac")

    def program(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/bin/sh\n{body}\n")
        path.chmod(0o755)

    def setup_module(self, system, found=True, **extra):
        self.program("python3", "exit 0" if found else "exit 1")
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:{os.environ['PATH']}", "DOTS_REPO": str(ROOT),
               "MACHINE_CLASS": "personal", "DOTS_UNAME": system,
               "DOTS_SERVICE_HOME": str(self.home),
               "DOTS_POWER_LOG_PYTHON": str(self.bin / "python3"), **extra}
        subprocess.run(["bash", str(ROOT / "setup/power-log.sh")], env=env, check=True, capture_output=True)
        return self.calls.read_text() if self.calls.exists() else ""

    def test_a_host_that_opted_out_or_has_no_source_is_left_alone(self):
        for system in ("Linux", "Darwin"):
            self.setup_module(system, DOTS_POWER_LOG="0")
            self.setup_module(system, found=False)
        self.assertEqual(os.listdir(self.home), [])

    def test_a_throwaway_home_does_not_reach_the_service_manager(self):
        for system in ("Linux", "Darwin"):
            self.assertEqual(self.setup_module(system, DOTS_SERVICE_HOME=str(self.bin)), "")
        self.assertEqual(os.listdir(self.home), [])

    def test_linux_enables_the_timer(self):
        calls = self.setup_module("Linux")
        self.assertIn("enable --now power-log.timer", calls)
        self.assertTrue((self.home / ".config/systemd/user/power-log.service").is_file())

    def test_macos_loads_the_agent(self):
        calls = self.setup_module("Darwin")
        self.assertIn("launchctl bootstrap gui/", calls)
        plist = plistlib.loads((self.home / "Library/LaunchAgents/com.github.akofink.power-log.plist").read_bytes())
        self.assertEqual(plist["ProgramArguments"][1], f"{self.home}/.local/bin/power-log")
        self.assertTrue((self.home / ".local/bin/power-log").is_symlink())


if __name__ == "__main__":
    unittest.main()
