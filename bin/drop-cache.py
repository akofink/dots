#!/usr/bin/python3
"""Say whether the clean Linux file cache should be dropped to give a WSL2 host's Windows memory back.

`check` exits 0 for "drop it now" and 1 for "leave it". It only reads; the root step is a fixed
command in dots-drop-cache.service, which runs it when `check` (an ExecCondition, as an unprivileged
user) exits 0. Every doubt is a 1: an unreadable /proc/meminfo, a small cache, a recent drop, or a
Windows reading that is missing, malformed or late. `status` prints the same figures and changes
nothing. The options below `check` exist for tests; the installed unit passes none.
"""
import argparse
import os
import re
import signal
import subprocess
import sys
import time

GIB = 1024 ** 3
MIN_CACHE_GIB = 4.0       # reclaimable cache worth a colder next read
BELOW_GIB = 6.0           # Windows available memory that counts as low
COOLDOWN_MIN = 30.0       # between drops, however low Windows stays
TIMEOUT_S = 10.0          # for the Windows query, normally 1.3 s
COUNTER = r"\Memory\Available Bytes"  # English Windows; elsewhere there is no reading, so no drop
ROW = re.compile(r'^"\d[^"]*","(\d+(?:[.,]\d+)?)"\r?$', re.M)
INFO, NOTICE, WARNING = 6, 5, 4   # journal priorities; the unit keeps NOTICE and worse


def say(priority, text):
    print(f"<{priority}>{text}" if os.environ.get("JOURNAL_STREAM") else text, flush=True)


def reclaimable(meminfo):
    """Bytes of clean, unmapped file cache. tmpfs and shared memory are not on the file lists."""
    with open(meminfo) as stream:
        kib = {name: int(rest.split()[0]) for name, _, rest in (line.partition(":") for line in stream)}
    pages = kib["Active(file)"] + kib["Inactive(file)"] - kib["Dirty"] - kib["Writeback"] - kib["Mapped"]
    return max(pages, 0) * 1024


def find_typeperf(mounts="/proc/mounts"):
    with open(mounts) as stream:
        for line in stream:
            source, target = line.split()[:2]
            if source.startswith("C:"):
                return os.path.join(target, "Windows/System32/typeperf.exe")
    return None


def windows_available(typeperf, timeout):
    """Windows' available memory in bytes, asked now, or None."""
    try:
        typeperf = typeperf or find_typeperf()
        if not typeperf:
            return None
        process = subprocess.Popen([typeperf, COUNTER, "-sc", "1"], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, cwd="/",
                                   start_new_session=True)
    except OSError:
        return None
    try:
        output = process.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass  # stuck in the kernel; the unit's own timeout takes the rest
        return None
    rows = ROW.findall(output.decode("utf-8", "replace"))
    if process.returncode != 0 or len(rows) != 1:
        return None
    value = float(rows[0].replace(",", "."))
    return value if 0 < value < 2 ** 50 else None


def cooling_down(stamp, now, cooldown):
    """Whether a drop is too recent. A stamp that cannot be read starts a fresh cooldown."""
    try:
        with open(stamp) as stream:
            last = float(stream.read())
    except FileNotFoundError:
        return False
    except ValueError:
        record(stamp, now)
        return True
    return abs(now - last) < cooldown   # abs: the clock can step back after Windows sleeps


def record(stamp, now):
    with open(stamp, "w") as stream:
        stream.write(f"{now}\n")


def check(args, now=None):
    now = time.time() if now is None else now
    cache = reclaimable(args.meminfo)
    if cache < args.min_cache_gib * GIB:
        say(INFO, f"leave: {cache / GIB:.1f} GiB of cache to reclaim")
        return 1
    if not args.state_dir:
        say(WARNING, "leave: no state directory to keep the cooldown in")
        return 1
    stamp = os.path.join(args.state_dir, "last-drop")
    if cooling_down(stamp, now, args.cooldown_min * 60):
        say(INFO, "leave: dropped recently")
        return 1
    available = windows_available(args.typeperf, args.timeout)
    if available is None:
        say(INFO, "leave: no reading from Windows")
        return 1
    if available >= args.below_gib * GIB:
        say(INFO, f"leave: Windows has {available / GIB:.1f} GiB available")
        return 1
    record(stamp, now)  # before saying yes: a drop that cannot be recorded could repeat
    say(NOTICE, f"dropping the clean file cache: Windows had {available / GIB:.1f} GiB available, "
                f"{cache / GIB:.1f} GiB of cache to reclaim")
    return 0


def run(*command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def status(args):
    cache = reclaimable(args.meminfo)
    available = windows_available(args.typeperf, args.timeout)
    timer = "dots-drop-cache.timer"
    print(f"cache to reclaim:  {cache / GIB:.1f} GiB (drops at {args.min_cache_gib:g} or more)")
    print("Windows available: " + ("no reading" if available is None else f"{available / GIB:.1f} GiB")
          + f" (drops below {args.below_gib:g})")
    print(f"timer:             {run('systemctl', 'is-enabled', timer) or 'unknown'}, "
          f"{run('systemctl', 'is-active', timer) or 'unknown'}")
    drops = run("journalctl", "-u", "dots-drop-cache.service", "-g", "^dropping", "-n", "5", "--no-pager", "-q")
    print("last drops:" + ("\n" + drops if drops else "        none in the journal"))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="drop-cache", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("check", "status"))
    parser.add_argument("--meminfo", default="/proc/meminfo")
    parser.add_argument("--typeperf")
    parser.add_argument("--state-dir", default=os.environ.get("STATE_DIRECTORY"))
    parser.add_argument("--min-cache-gib", type=float, default=MIN_CACHE_GIB)
    parser.add_argument("--below-gib", type=float, default=BELOW_GIB)
    parser.add_argument("--cooldown-min", type=float, default=COOLDOWN_MIN)
    parser.add_argument("--timeout", type=float, default=TIMEOUT_S)
    args = parser.parse_args(argv)
    if args.command == "status":
        return status(args)
    try:
        return check(args)
    except Exception as error:  # any surprise leaves the cache alone, and says so
        say(WARNING, f"leave: {type(error).__name__}: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
