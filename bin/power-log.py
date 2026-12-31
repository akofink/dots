#!/usr/bin/env python3
"""Sample power and system load, and report on it.

`sample` appends one row to a monthly CSV under ${XDG_STATE_HOME:-~/.local/state}/power-log/.
`report` summarizes those files by day. `probe` names the power sources found, and fails on none.
A source that is missing or fails leaves its fields empty. The sources cover different parts of a
machine (see COVERAGE), so figures from different kinds of source are not comparable.

macOS (laptops) reports the system load that the battery driver accumulates, so each row holds the
average since the previous reading. A Raspberry Pi 5 reports its power chip's rails at one instant.
Elsewhere processor energy comes from the Windows RAPL performance counter under WSL (read at most
every 15 minutes, since starting Windows programs is costly there) and from Linux powercap otherwise.
It is logged as the energy since the previous reading and the seconds that energy covers, so the
report needs no knowledge of counter restarts or wraparound. Process counts use command names only,
never command lines. A row is under 150 bytes, so one a minute stays under 80 MB a year, and
logging stops at 200 MB.
"""
import argparse
import csv
import ctypes
import datetime as dt
import fcntl
import glob
import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time

FIELDS = ("time", "cpu_wh", "cpu_seconds", "gpu_watts", "gpu_util", "load1",
          "mem_used_mib", "mem_total_mib", "processes", "claude", "codex",
          "source", "watts", "watts_seconds", "cpu_pct", "ncpu")
MAX_LOG_BYTES = 200 * 10**6
IOREG = "/usr/sbin/ioreg"
PI_SOURCE, MAC_SOURCE = "pi-pmic", "mac-system"
COVERAGE = {
    PI_SOURCE: (
        "Raspberry Pi power chip (PMIC) rails, summed: processor, memory and board logic. Not USB or",
        "other devices fed from 5 V, the PMIC's own conversion loss or the power supply, so the draw at",
        "the wall is higher. One user's USB-C meter fit, not applied here: input = 1.145 x this + 0.59 W",
        "(github.com/jfikar/RPi5-power). Each sample is one instant a minute."),
    MAC_SOURCE: (
        "macOS SystemLoad telemetry: what the whole laptop uses, display included. Not battery charging",
        "or the power adapter's loss, and nothing while asleep. The key is undocumented and has not been",
        "checked against a meter."),
}
POWERSHELL = "/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe"
NVIDIA_SMI = "/usr/lib/wsl/lib/nvidia-smi"
POWERCAP = "/sys/class/powercap"
WINDOWS_INTERVAL = 900
# A powercap counter can wrap more than once in a long gap, so longer gaps are not counted.
RAPL_MAX_GAP = 600
SAMPLE_SECONDS = 60
COUNTER_QUERY = (
    r"(Get-Counter '\Energy Meter(RAPL_Package0_PKG)\Energy','\Energy Meter(RAPL_Package0_PKG)\Time')"
    r".CounterSamples | ForEach-Object { $_.Path.Split('\')[-1] + '=' + $_.RawValue }")


def state_dir():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "power-log")


def run(command, timeout):
    """Standard output of a command, or None when it is missing, fails or times out."""
    try:
        done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None


def windows_counter(powershell):
    """(energy in picowatt-hours, milliseconds since Windows started), or None."""
    output = run([powershell, "-NoProfile", "-NonInteractive", "-Command", COUNTER_QUERY], 40)
    values = dict(line.strip().split("=", 1) for line in (output or "").splitlines() if "=" in line)
    try:
        return int(values["energy"]), int(values["time"])
    except (KeyError, ValueError):
        return None


def windows_energy(previous, reading, now):
    """(Wh, seconds) since the previous reading; after a Windows restart, since that restart."""
    if not previous:
        return None
    energy, millis = reading
    restarted = (energy < previous["energy"] or millis < previous["millis"]
                 or now - millis / 1000 > previous["wall"] + 60)
    if not restarted:
        energy -= previous["energy"]
        millis -= previous["millis"]
    return (energy / 1e12, millis / 1000) if millis > 0 else None


def read_text(path):
    try:
        with open(path) as stream:
            return stream.read().strip()
    except OSError:
        return None


def rapl_reading(root):
    """{package domain: [energy_uj, max_energy_range_uj]} for every readable package."""
    domains = {}
    for path in sorted(glob.glob(os.path.join(root, "intel-rapl:*"))):
        name = os.path.basename(path)
        if name.count(":") != 1 or not (read_text(os.path.join(path, "name")) or "").startswith("package"):
            continue
        try:
            domains[name] = [int(read_text(os.path.join(path, "energy_uj"))),
                             int(read_text(os.path.join(path, "max_energy_range_uj")))]
        except (TypeError, ValueError):
            continue
    return domains


def rapl_energy(previous, domains, boot, now):
    """(Wh, seconds) since the previous reading, allowing for one wraparound."""
    if not previous or previous["boot"] != boot or set(previous["domains"]) != set(domains):
        return None
    seconds = now - previous["wall"]
    if not 0 < seconds <= RAPL_MAX_GAP:
        return None
    total = 0
    for name, (energy, span) in domains.items():
        delta = energy - previous["domains"][name][0]
        total += delta if delta >= 0 else delta + span
    return total / 3.6e9, seconds


def cpu_sample(state, now, save):
    """Read the processor energy source that applies here, updating state in place."""
    powershell = os.environ.get("POWER_LOG_POWERSHELL", POWERSHELL)
    if os.path.exists(powershell):
        if 0 <= now - state.get("windows_attempt", 0) < WINDOWS_INTERVAL:
            return None
        # Recorded before starting it, so that a hang or a failure is not retried the next minute.
        state["windows_attempt"] = now
        save()
        reading = windows_counter(powershell)
        if reading is None:
            return None
        used = windows_energy(state.get("windows"), reading, now)
        state["windows"] = {"energy": reading[0], "millis": reading[1], "wall": now}
        return used
    domains = rapl_reading(os.environ.get("POWER_LOG_POWERCAP", POWERCAP))
    if not domains:
        return None
    boot = read_text("/proc/sys/kernel/random/boot_id")
    used = rapl_energy(state.get("rapl"), domains, boot, now)
    state["rapl"] = {"domains": domains, "boot": boot, "wall": now}
    return used


def pmic_watts():
    """Watts summed over every rail with both a current and a voltage, or None."""
    program = os.environ.get("POWER_LOG_VCGENCMD") or shutil.which("vcgencmd")
    output = run([program, "pmic_read_adc"], 10) if program else None
    rails = {}
    for name, kind, value in re.findall(r"(\S+)_([AV])\s+\w+\(\d+\)=([0-9.]+)", output or ""):
        rails.setdefault(name, {})[kind] = float(value)
    pairs = [rail["A"] * rail["V"] for rail in rails.values() if len(rail) == 2]
    return round(sum(pairs), 3) if "VDD_CORE" in rails and pairs else None


def mac_reading():
    """(accumulated system load in mW-samples, number of samples), or None."""
    program = os.environ.get("POWER_LOG_IOREG") or IOREG
    output = run([program, "-arw0", "-n", "AppleSmartBattery"], 15) if os.path.exists(program) else None
    try:
        telemetry = plistlib.loads(output.encode())[0]["PowerTelemetryData"]
        return int(telemetry["AccumulatedSystemLoad"]), int(telemetry["SystemLoadAccumulatorCount"])
    except Exception:
        return None


def mac_power(previous, reading, now):
    """(average watts, seconds covered) since the previous reading; the driver samples about once a
    second while awake. None after a restart or wraparound, or for an implausible figure."""
    if not previous:
        return None
    total, count = reading[0] - previous["total"], reading[1] - previous["count"]
    if total <= 0 or not 0 < count <= (now - previous["wall"]) * 1.2 + 120:
        return None
    watts = total / count / 1000
    return (watts, count) if watts < 500 else None


def system_sample(state, now):
    """(source, watts, seconds) for a source that covers more than processor and graphics card."""
    reading = mac_reading()
    if reading is not None:
        previous = state.get("mac")
        # The driver updates about once a minute: keep the old reading until it has moved.
        if previous and reading[1] == previous["count"]:
            return MAC_SOURCE, None, None
        state["mac"] = {"total": reading[0], "count": reading[1], "wall": now}
        used = mac_power(previous, reading, now)
        return (MAC_SOURCE, round(used[0], 3), used[1]) if used else (MAC_SOURCE, None, None)
    watts = pmic_watts()
    return (None, None, None) if watts is None else (PI_SOURCE, watts, None)


def cpu_ticks():
    """(busy, total) processor ticks since start, over all threads, or None."""
    text = read_text("/proc/stat")
    if text:
        try:
            ticks = [int(value) for value in text.splitlines()[0].split()[1:9]]
            return sum(ticks) - ticks[3] - ticks[4], sum(ticks)
        except (IndexError, ValueError):
            return None
    if sys.platform != "darwin":
        return None
    try:
        library = ctypes.CDLL("/usr/lib/libSystem.dylib")
        library.mach_host_self.restype = ctypes.c_uint
        ticks = (ctypes.c_uint * 4)()  # user, system, idle, nice
        count = ctypes.c_uint(4)
        if library.host_statistics(library.mach_host_self(), 3, ticks, ctypes.byref(count)) != 0:
            return None
    except (OSError, AttributeError):
        return None
    return ticks[0] + ticks[1] + ticks[3], sum(ticks)


def cpu_percent(state, now):
    """Share of all processor threads in use since the previous sample, or None."""
    reading = cpu_ticks()
    previous = state.get("ticks")
    if reading is None:
        return None
    state["ticks"] = {"busy": reading[0], "total": reading[1], "wall": now}
    if not previous or not 0 < now - previous["wall"] <= RAPL_MAX_GAP:
        return None
    busy, total = reading[0] - previous["busy"], reading[1] - previous["total"]
    return round(100 * busy / total, 1) if 0 <= busy <= total and total > 0 else None


def gpu_sample():
    """(watts, utilization percent) over all cards; either is None when unavailable."""
    program = os.environ.get("POWER_LOG_NVIDIA_SMI") or (
        NVIDIA_SMI if os.path.exists(NVIDIA_SMI) else shutil.which("nvidia-smi"))
    if not program:
        return None, None
    output = run([program, "--query-gpu=power.draw,utilization.gpu", "--format=csv,noheader,nounits"], 15)
    watts, util = [], []
    for line in (output or "").splitlines():
        for values, text in zip((watts, util), line.split(",")):
            try:
                values.append(float(text))
            except ValueError:
                pass
    return (round(sum(watts), 2) if watts else None), (round(max(util)) if util else None)


def memory_sample():
    """(used MiB, total MiB) from /proc/meminfo, where used is total less available."""
    values = {}
    for line in (read_text("/proc/meminfo") or "").splitlines():
        key, _, rest = line.partition(":")
        values[key] = rest.split()[0] if rest.split() else ""
    try:
        total, available = int(values["MemTotal"]), int(values["MemAvailable"])
    except (KeyError, ValueError):
        return None, None
    return (total - available) // 1024, total // 1024


def command_names():
    """The command name of every process: never its arguments."""
    if os.path.isdir("/proc/self"):
        names = (read_text(path) for path in glob.glob("/proc/[0-9]*/comm"))
        return [name for name in names if name is not None]
    output = run(["ps", "-A", "-o", "comm="], 15)
    return [os.path.basename(line.strip()) for line in (output or "").splitlines() if line.strip()]


def log_path(directory, stamp):
    """This month's file, or a numbered one when an earlier version wrote other columns to it."""
    header = ",".join(FIELDS)
    path = os.path.join(directory, f"power-{stamp:%Y-%m}.csv")
    number = 1
    while True:
        try:
            with open(path) as stream:
                first = stream.readline().rstrip("\n")
        except FileNotFoundError:
            return path
        if first in ("", header):
            return path
        number += 1
        path = os.path.join(directory, f"power-{stamp:%Y-%m}.{number}.csv")


def sources():
    """Names of the power sources that work here."""
    found = []
    if mac_reading() is not None:
        found.append(MAC_SOURCE)
    if pmic_watts() is not None:
        found.append(PI_SOURCE)
    if os.path.exists(os.environ.get("POWER_LOG_POWERSHELL", POWERSHELL)):
        found.append("windows-rapl")
    elif rapl_reading(os.environ.get("POWER_LOG_POWERCAP", POWERCAP)):
        found.append("powercap")
    if gpu_sample()[0] is not None:
        found.append("nvidia-smi")
    return found


def sample(directory, now=None):
    now = time.time() if now is None else now
    os.makedirs(directory, mode=0o700, exist_ok=True)
    state_path = os.path.join(directory, "state.json")
    with open(os.path.join(directory, "lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = json.loads(read_text(state_path) or "{}")
        except ValueError:
            state = {}

        def save():
            with open(state_path + ".tmp", "w") as stream:
                json.dump(state, stream)
            os.replace(state_path + ".tmp", state_path)

        # Read first, before this sample's own work raises the draw.
        source, system_watts, system_seconds = system_sample(state, now)
        busy = cpu_percent(state, now)
        energy = None if source or "mac" in state else cpu_sample(state, now, save)
        save()
        watts, util = gpu_sample()
        used, total = memory_sample()
        names = command_names()
        stamp = dt.datetime.fromtimestamp(now).astimezone()
        row = {
            "time": stamp.isoformat(timespec="seconds"),
            "cpu_wh": None if energy is None else round(energy[0], 4),
            "cpu_seconds": None if energy is None else round(energy[1], 1),
            "gpu_watts": watts,
            "gpu_util": util,
            "load1": round(os.getloadavg()[0], 2),
            "mem_used_mib": used,
            "mem_total_mib": total,
            "processes": len(names) or None,
            "claude": names.count("claude") if names else None,
            "codex": names.count("codex") if names else None,
            "source": source,
            "watts": system_watts,
            "watts_seconds": system_seconds,
            "cpu_pct": busy,
            "ncpu": os.cpu_count(),
        }
        if sum(os.path.getsize(path) for path in glob.glob(os.path.join(directory, "power-*.csv"))) >= MAX_LOG_BYTES:
            print(f"power-log: {directory} holds {MAX_LOG_BYTES // 10**6} MB; not logging", file=sys.stderr)
            return row
        with open(log_path(directory, stamp), "a", newline="") as stream:
            writer = csv.DictWriter(stream, FIELDS, lineterminator="\n")
            if stream.tell() == 0:
                writer.writeheader()
            writer.writerow(row)
    return row


def parse_since(text, now):
    """A date (2026-01-31) or a span back from now (7d, 12h)."""
    try:
        if text[-1:] in ("d", "h"):
            span = dt.timedelta(**{"days" if text[-1] == "d" else "hours": float(text[:-1])})
            return now - span
        return dt.datetime.strptime(text, "%Y-%m-%d").astimezone()
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, Nd or Nh, not {text!r}")


def load_rows(directory, since=None):
    rows = []
    for path in sorted(glob.glob(os.path.join(directory, "power-*.csv"))):
        with open(path, newline="") as stream:
            for raw in csv.DictReader(stream):
                try:
                    row = {"time": dt.datetime.fromisoformat(raw["time"])}
                    for field in FIELDS[1:]:
                        text = raw.get(field)
                        row[field] = text or None if field == "source" else float(text) if text else None
                except (KeyError, TypeError, ValueError):
                    continue  # a row cut short by a crash or a full disk
                if since is None or row["time"] >= since:
                    rows.append(row)
    rows.sort(key=lambda row: row["time"])
    return rows


class Power:
    """Energy, covered time and the highest reading of one source."""

    def __init__(self):
        self.wh = self.seconds = self.peak = 0.0

    def add(self, wh, seconds, watts):
        self.wh += wh
        self.seconds += seconds
        self.peak = max(self.peak, watts)

    def average(self):
        return self.wh * 3600 / self.seconds if self.seconds else None


def split_by_day(end, seconds):
    """(local date, share) of the interval of this length that ends at this time."""
    end = end.astimezone()
    start = end - dt.timedelta(seconds=seconds)
    while start.date() < end.date():
        midnight = dt.datetime.combine(start.date() + dt.timedelta(days=1), dt.time()).astimezone()
        yield start.date(), (midnight - start).total_seconds() / seconds
        start = midnight
    yield end.date(), (end - start).total_seconds() / seconds


def summarize(rows, busy_load):
    days, groups = {}, {}
    for name in ("cpu", "gpu"):
        groups[name] = {True: Power(), False: Power()}
    previous = None
    loads = []  # since the previous processor reading
    for row in rows:
        day = row["time"].astimezone().date()
        if row["load1"] is not None:
            loads.append(row["load1"])
        busy = None if row["load1"] is None else row["load1"] >= busy_load
        if row["gpu_watts"] is not None:
            gap = (row["time"] - previous).total_seconds() if previous else SAMPLE_SECONDS
            seconds = min(max(gap, 0), SAMPLE_SECONDS)
            wh = row["gpu_watts"] * seconds / 3600
            days.setdefault(day, {"cpu": Power(), "gpu": Power()})["gpu"].add(wh, seconds, row["gpu_watts"])
            if busy is not None:
                groups["gpu"][busy].add(wh, seconds, row["gpu_watts"])
        if row["cpu_wh"] is not None and row["cpu_seconds"]:
            wh, seconds = row["cpu_wh"], row["cpu_seconds"]
            watts = wh * 3600 / seconds
            for date, share in split_by_day(row["time"], seconds):
                days.setdefault(date, {"cpu": Power(), "gpu": Power()})["cpu"].add(
                    wh * share, seconds * share, watts)
            # Only an interval the samples cover well can be called busy or quiet.
            if loads and seconds <= 2 * WINDOWS_INTERVAL:
                groups["cpu"][sum(loads) / len(loads) >= busy_load].add(wh, seconds, watts)
            loads = []
        previous = row["time"]
    return days, groups


def number(value, digits=1):
    return "-" if value is None else f"{value:.{digits}f}"


def work_line(rows):
    """Processor use, to set power against work done."""
    previous, percent, threads, seconds = None, 0.0, 0.0, 0.0
    for row in rows:
        gap = (row["time"] - previous).total_seconds() if previous else SAMPLE_SECONDS
        previous = row["time"]
        if row["cpu_pct"] is None or row["ncpu"] is None:
            continue
        covered = min(max(gap, 0), SAMPLE_SECONDS)
        percent += row["cpu_pct"] * covered
        threads += row["cpu_pct"] / 100 * row["ncpu"] * covered
        seconds += covered
    if not seconds:
        return "Processor use: no readings."
    return (f"Processor use: mean {percent / seconds:.1f}%, {threads / 3600:.1f} busy thread-hours over "
            f"{seconds / 3600:.1f} h (a thread is not the same amount of work on different processors).")


def system_report(rows, source, busy_load):
    """The report for a source that reads one figure for the machine."""
    days, groups, total = {}, {True: Power(), False: Power()}, Power()
    previous = None
    for row in rows:
        gap = (row["time"] - previous).total_seconds() if previous else SAMPLE_SECONDS
        previous = row["time"]
        watts = row["watts"]
        if row["source"] != source or watts is None:
            continue
        seconds = row["watts_seconds"] or min(max(gap, 0), SAMPLE_SECONDS)
        if not seconds:
            continue
        for date, share in split_by_day(row["time"], seconds):
            days.setdefault(date, Power()).add(watts * seconds * share / 3600, seconds * share, watts)
        total.add(watts * seconds / 3600, seconds, watts)
        if row["load1"] is not None:
            groups[row["load1"] >= busy_load].add(watts * seconds / 3600, seconds, watts)

    def line(label, power):
        peak = power.peak if power.seconds else None
        return (f"{label:<10}  {number(power.average()):>5}  {number(peak):>5}  {power.wh / 1000:6.3f}  "
                f"{power.seconds / 3600:5.1f}")

    out = ["date        avg W  max W     kWh  hours"]
    out += [line(str(date), days[date]) for date in sorted(days)]
    out += [line("total", total), "", f"Busy is a 1-minute load average of {busy_load:g} or more."]
    out += [f"{label:<6} {number(groups[busy].average())} W over {groups[busy].seconds / 3600:.1f} h"
            for busy, label in ((True, "busy"), (False, "quiet"))]
    return out


def report(rows, busy_load=2.0):
    source = next((row["source"] for row in reversed(rows) if row["source"] in COVERAGE), None)
    out = list(COVERAGE.get(source, (
        "Power of the processor and graphics card only, not the whole computer (no board, memory,",
        "disks, fans, monitor or power supply losses).")))
    if not rows:
        return "\n".join(out + ["No samples."]) + "\n"
    out += ["", f"{len(rows)} samples, {rows[0]['time']:%Y-%m-%d %H:%M} to {rows[-1]['time']:%Y-%m-%d %H:%M}", ""]
    if source:
        out += system_report(rows, source, busy_load)
        return "\n".join(out + footer(rows)) + "\n"
    days, groups = summarize(rows, busy_load)
    out += ["            ------------ processor ------------   ---------- graphics card ----------",
            "date        avg W  max W     kWh  hours           avg W  max W     kWh  hours"]
    totals = {"cpu": Power(), "gpu": Power()}

    def line(label, powers):
        cells = []
        for name in ("cpu", "gpu"):
            power = powers[name]
            peak = power.peak if power.seconds else None
            cells.append(f"{number(power.average()):>5}  {number(peak):>5}  {power.wh / 1000:6.3f}  "
                         f"{power.seconds / 3600:5.1f}")
        return f"{label:<10}  {cells[0]}           {cells[1]}"

    for date in sorted(days):
        out.append(line(str(date), days[date]))
        for name in totals:
            power = days[date][name]
            totals[name].add(power.wh, power.seconds, power.peak)
    out.append(line("total", totals))
    out += ["", f"Total: {(totals['cpu'].wh + totals['gpu'].wh) / 1000:.3f} kWh over the hours shown.",
            "", f"Busy is a 1-minute load average of {busy_load:g} or more (for the processor, its mean over the reading)."]
    for busy, label in ((True, "busy"), (False, "quiet")):
        cpu, gpu = groups["cpu"][busy], groups["gpu"][busy]
        out.append(f"{label:<6} processor {number(cpu.average())} W over {cpu.seconds / 3600:.1f} h, "
                   f"graphics card {number(gpu.average())} W over {gpu.seconds / 3600:.1f} h")

    out += footer(rows)
    out.append("Processor max W is the highest average between two readings, not a momentary peak.")
    return "\n".join(out) + "\n"


def footer(rows):
    def highest(field):
        values = [row[field] for row in rows if row[field] is not None]
        return max(values) if values else None

    out = ["", work_line(rows)]
    if highest("mem_used_mib") is not None:
        out.append(f"Memory high mark: {number(highest('mem_used_mib'), 0)} of {number(highest('mem_total_mib'), 0)} MiB"
                   " used (this Linux system; under WSL that is the VM, not Windows).")
    out.append(f"Highest: load {number(highest('load1'), 2)}, processes {number(highest('processes'), 0)}, "
               f"claude {number(highest('claude'), 0)}, codex {number(highest('codex'), 0)}.")
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(prog="power-log", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sample", help="append one sample")
    commands.add_parser("probe", help="name the power sources found; fails when there is none")
    reporting = commands.add_parser("report", help="summarize the samples by day")
    reporting.add_argument("--since", help="YYYY-MM-DD, or a span such as 7d or 12h")
    reporting.add_argument("--busy-load", type=float, default=2.0, help="load average counted as busy")
    args = parser.parse_args(argv)
    if args.command == "sample":
        sample(state_dir())
        return 0
    if args.command == "probe":
        found = sources()
        print(" ".join(found) or "no power source")
        return 0 if found else 1
    try:
        since = parse_since(args.since, dt.datetime.now().astimezone()) if args.since else None
    except argparse.ArgumentTypeError as error:
        parser.error(str(error))
    sys.stdout.write(report(load_rows(state_dir(), since), args.busy_load))
    return 0


if __name__ == "__main__":
    sys.exit(main())
