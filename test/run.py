#!/usr/bin/env python3
"""Run every test/*-test.{sh,py,rb} in parallel, hermetically. `make test` calls this.

Each job gets a scratch HOME and TMPDIR and only a few inherited variables, so caller settings,
Git hook variables and live sync state cannot reach a test, on a laptop or in CI. New test files
are picked up by name. A run niceness-floors itself and takes its turn under bin/take-turn, so suites on one machine,
this one or the notes runner, do not run side by side. After TAKE_TURN_WAIT (60) seconds it stops
waiting and runs at 2 workers. TEST_JOBS overrides the worker count, which otherwise follows the cores free under 80% of the
machine at the start (see worker_count). TEST_SPLIT=2/3 runs the second of three parts, so that separate machines can share a run.
"""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

TEST = Path(__file__).resolve().parent
# Slow unittest files, split by test method into this many processes.
SHARDS = {"notes-task-test.py": 36, "dots-sync-dirty-test.py": 4}
SLOWEST_FIRST = ("notes-task", "dots-sync", "llm-skills", "dots-warmup", "tmuxinator-ai-cleanup")
RUNNERS = {".sh": "bash", ".py": "python3", ".rb": "ruby"}
# Needed by `make verify` itself: always fail without them.
REQUIRED = ("bash", "git", "make", "shellcheck")
# Tools each test needs beyond those. CI must have every one; elsewhere (cloud sessions, for one)
# a test with a missing tool is reported as NOT RUN and does not block the commit.
NEEDS = {
    "board-links-test.sh": ("envsubst", "jq"),
    "claude-settings-parity-test.sh": ("envsubst", "jq"),
    "codex-rules-test.sh": ("codex", "jq", "node"),
    "dots-sync-dirty-test.py": ("ssh-keygen",),
    "dots-sync-test.sh": ("rg", "ssh-keygen"),
    "git-credential-config-test.sh": ("envsubst",),
    "llm-skills-test.sh": ("envsubst", "jq", "rg"),
    "retire-llm-routes-test.py": ("envsubst", "jq"),
    "runbook-skills-test.sh": ("envsubst", "jq"),
    "machine-class-test.sh": ("zsh",),
    "pi-managed-install-test.sh": ("rg",),
    "pi-session-retention-test.py": ("lsof",),
    "pi-settings-test.sh": ("rg", "node"),
    "setup-modules-test.sh": ("rg",),
    "tmuxinator-ai-cleanup-test.rb": ("ruby", "tmux"),
    "tmuxinator-ai-layout-test.rb": ("ruby", "tmux"),
    "tmuxinator-ai-reentrancy-test.rb": ("ruby", "tmux"),
    "tmuxinator-ai-test.rb": ("ruby",),
    "zshenv-nvm-default-test.sh": ("zsh",),
    "zshenv-agent-glob-test.sh": ("zsh",),
    "zshrc-autosync-test.py": ("zsh",),
}
INHERITED = ("LANG", "LC_ALL", "LC_CTYPE", "TERM", "USER", "LOGNAME", "SHELLCHECK_JOBS")
# Per job. A slow runner raises it: GitHub's macOS one takes about six times as long as its Ubuntu one.
TIMEOUT = int(os.environ.get("TEST_TIMEOUT") or 150)


def not_run_tests(which=shutil.which, ci=None):
    """{test file: [missing tools]} to leave out; exits when a tool must not be missing."""
    ci = os.environ.get("CI") if ci is None else ci
    absent = {name for needs in NEEDS.values() for name in needs if not which(name)}
    fatal = [name for name in REQUIRED if not which(name)] + (sorted(absent) if ci else [])
    if fatal:
        sys.exit(f"test/run.py: missing required tools: {', '.join(fatal)}")
    return {test: sorted(absent.intersection(needs)) for test, needs in sorted(NEEDS.items())
            if absent.intersection(needs)}


def mktemp_wrapper(real):
    """A mktemp that puts a call without a template under $TMPDIR, for macOS: its own puts those in
    /var/folders whatever TMPDIR says, and Spotlight indexes them there. Any other call passes unchanged."""
    real = shlex.quote(real)
    return f"""#!/bin/sh
for argument in "$@"; do
  case $argument in
    --directory | --quiet | --dry-run) ;;
    -*[!dqu]*) exec {real} "$@" ;;
    -?*) ;;
    *) exec {real} "$@" ;;
  esac
done
[ -n "$TMPDIR" ] || exec {real} "$@"
exec {real} "$@" "${{TMPDIR%/}}/tmp.XXXXXXXXXX"
"""


def tool_path(base):
    """PATH with the resolved tools first and nothing from the real HOME."""
    home = os.path.expanduser("~") + os.sep
    outside = [entry for entry in os.environ["PATH"].split(os.pathsep)
               if entry and not (entry + os.sep).startswith(home)]
    names = set(REQUIRED).union(*NEEDS.values())
    tools = {name: found for name in names if (found := shutil.which(name))}
    # Version-manager shims need the real HOME to pick a version: link the interpreters themselves.
    if "ruby" in tools:
        tools["ruby"] = subprocess.check_output(
            ["ruby", "-e", "require 'rbconfig'; print RbConfig.ruby"], text=True)
    tools["python3"] = sys.executable
    bin_dir = base / "bin"
    bin_dir.mkdir()
    for name, target in tools.items():
        if name == "git":
            # A relocatable Git (Apple's) finds its templates and helpers from the path it was
            # started by, so a symlink here would leave new repositories without hooks/ and info/.
            wrapper = bin_dir / name
            wrapper.write_text(f'#!/bin/sh\nexec {shlex.quote(target)} "$@"\n')
            wrapper.chmod(0o755)
            continue
        (bin_dir / name).symlink_to(target)
    if sys.platform == "darwin" and (real := shutil.which("mktemp")):
        wrapper = bin_dir / "mktemp"
        wrapper.write_text(mktemp_wrapper(real))
        wrapper.chmod(0o755)
    return os.pathsep.join([str(bin_dir), *outside])


def test_names(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    module = importlib.util.module_from_spec(spec)
    saved = dict(os.environ)
    try:
        spec.loader.exec_module(module)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    loader = unittest.TestLoader()
    return [f"{name}.{method}"
            for name, case in vars(module).items()
            if isinstance(case, type) and issubclass(case, unittest.TestCase)
            for method in loader.getTestCaseNames(case)]


def jobs(not_run):
    files = sorted(path for path in TEST.iterdir()
                   if path.suffix in RUNNERS and path.stem.endswith("-test")
                   and path.name not in not_run)
    files.sort(key=lambda path: next((i for i, name in enumerate(SLOWEST_FIRST) if path.name.startswith(name)),
                                     len(SLOWEST_FIRST)))
    for path in files:
        command = [RUNNERS[path.suffix], str(path)]
        count = SHARDS.get(path.name)
        if not count:
            yield path.name, command
            continue
        names = test_names(path)
        for shard in range(min(count, len(names))):
            yield f"{path.name}[{shard + 1}]", command + names[shard::count]


def split(queue, part_of):
    """The jobs of one part, given as PART/COUNT: every job is in exactly one part. All of them without it."""
    if not part_of:
        return queue
    part, count = (int(number) for number in part_of.split("/"))
    if not 1 <= part <= count:
        sys.exit(f"test/run.py: TEST_SPLIT={part_of} is not a part of {count}")
    return queue[part - 1::count]


def run(base, search_path, number, name, command):
    home, tmp = base / f"h{number}", base / f"t{number}"
    home.mkdir()
    tmp.mkdir()
    env = {key: os.environ[key] for key in INHERITED if key in os.environ}
    env.update(PATH=search_path, HOME=str(home), TMPDIR=str(tmp), TMUX_TMPDIR=str(tmp),
               PI_RETENTION_TEST_DIR=str(tmp))
    log = base / f"{number}.log"
    started = time.monotonic()
    with log.open("wb") as output:
        process = subprocess.Popen(command, cwd=TEST.parent, env=env, stdin=subprocess.DEVNULL,
                                   stdout=output, stderr=output, start_new_session=True)
        try:
            status = process.wait(timeout=TIMEOUT)
        except subprocess.TimeoutExpired:
            status = f"timeout after {TIMEOUT}s"
        finally:
            try:  # also reaps anything the test left running in its group
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            process.wait()
    return name, status, time.monotonic() - started, log.read_text(errors="replace")


def busy_cores(cpus, interval=0.5):
    """Cores in use now, from a short /proc/stat sample, or without /proc (macOS) from what ps reports for
    the live processes. Both forget a suite that has just released the turn; the load average, the last
    resort, does not."""
    def read():
        with open("/proc/stat") as stat:
            fields = [int(value) for value in stat.readline().split()[1:9]]
        return sum(fields), fields[3] + fields[4]  # total, idle + iowait
    try:
        total, idle = read()
        time.sleep(interval)
        later, idled = read()
        return cpus * (1 - (idled - idle) / (later - total))
    except (OSError, ValueError, IndexError, ZeroDivisionError):
        pass
    try:
        shares = subprocess.check_output(["ps", "-A", "-o", "%cpu="], text=True)
        return min(cpus, sum(float(share) for share in shares.split()) / 100)
    except (OSError, ValueError, subprocess.SubprocessError):
        return os.getloadavg()[0]


def worker_count(environ=None, cpus=None, load=None):
    """How many tests run at once: TEST_JOBS when set. Otherwise at most three on a work machine, where
    starting a process is slow and more workers pushed tests past TIMEOUT, and elsewhere one per CPU,
    between 4 and 16; then no more than the cores free under 80% of them at the start (see busy_cores),
    and at least 2. Just 2 when the turn never came. CI has its runner to itself, so it takes the whole
    limit whatever its setup left behind."""
    environ = os.environ if environ is None else environ
    if environ.get("TEST_JOBS"):
        return int(environ["TEST_JOBS"])
    if environ.get("TAKE_TURN_EXPIRED"):
        return 2
    cpus = (os.cpu_count() if cpus is None else cpus) or 4
    limit = 3 if environ.get("MACHINE_CLASS") == "work" else max(4, min(16, cpus))
    if environ.get("CI"):
        return limit
    load = busy_cores(cpus) if load is None else load
    return max(2, min(limit, int(cpus * 0.8) - round(load)))


def take_turn():
    """Start over under take-turn, which runs at once if a caller already holds the turn, and run niced."""
    if "--in-turn" not in sys.argv:
        os.environ.setdefault("TAKE_TURN_WAIT", "60")
        os.execv(sys.executable, [sys.executable, str(TEST.parent / "bin" / "take-turn"), "--",
                                  sys.executable, os.path.abspath(__file__), "--in-turn"])
    os.nice(max(0, int(os.environ.get("TAKE_TURN_NICE") or 10) - os.nice(0)))
    if os.environ.get("TAKE_TURN_EXPIRED"):
        print("test/run.py: another suite still holds the turn; running beside it at 2 workers", flush=True)


def main():
    take_turn()
    started = time.monotonic()
    os.umask(0o022)  # as on CI; some tools refuse group-writable state
    # A short real path: tmux and test sockets live below it.
    base = Path(tempfile.mkdtemp(prefix="dt-", dir="/tmp")).resolve()
    failed, skipped = [], []
    verbose = os.environ.get("CI") or os.environ.get("TEST_VERBOSE")
    try:
        not_run = not_run_tests()
        search_path = tool_path(base)
        queue = split(list(jobs(not_run)), os.environ.get("TEST_SPLIT"))
        workers = worker_count()
        with ThreadPoolExecutor(workers) as pool:
            results = pool.map(lambda item: run(base, search_path, item[0], *item[1]), enumerate(queue))
            for name, status, seconds, output in results:
                ok = status == 0
                if verbose or not ok:
                    print(f"{'ok  ' if ok else 'FAIL'} {seconds:6.1f}s {name}", flush=True)
                if not ok:
                    failed.append(name)
                    print(f"----- {name} (exit {status}) -----\n{output}\n-----", flush=True)
                for count in re.findall(r"skipped=(\d+)", output):
                    skipped.append(f"{name}: {count} unittest case(s)")
                skipped.extend(f"{name}: {line}" for line in output.splitlines() if re.search(r"-test: skipped", line))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for line in skipped:
        print(f"skipped: {line}")
    for name, missing in not_run.items():
        print(f"NOT RUN: {', '.join(missing)} missing: {name}")
    print(f"tests: {len(queue) - len(failed)}/{len(queue)} jobs passed in {time.monotonic() - started:.1f}s "
          f"({workers} workers); {len(not_run)} test file(s) NOT RUN"
          f"{'; FAILED: ' + ', '.join(failed) if failed else ''}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
