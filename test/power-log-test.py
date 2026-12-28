#!/usr/bin/env python3
"""bin/power-log.py with fake counters, graphics card and PowerShell."""
import datetime as dt
import importlib.util
import os
from pathlib import Path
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

    def test_a_year_of_full_rows_is_under_100_megabytes(self):
        longest = "2026-03-10T12:00:00-05:00,999.9999,9999999.9,999.99,100,999.99,9999999,9999999,99999,999,999\n"
        self.assertLess(len(longest) * 60 * 24 * 366, 100 * 10**6)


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
    def test_a_host_that_did_not_opt_in_is_left_alone(self):
        with tempfile.TemporaryDirectory() as home:
            import subprocess
            env = {"HOME": home, "PATH": os.environ["PATH"], "DOTS_REPO": str(ROOT), "MACHINE_CLASS": "personal"}
            subprocess.run(["bash", str(ROOT / "setup/power-log.sh")], env=env, check=True)
            self.assertEqual(os.listdir(home), [])


if __name__ == "__main__":
    unittest.main()
