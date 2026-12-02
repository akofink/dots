#!/usr/bin/env python3
"""Run every test/*-test.{sh,py,rb} in parallel, hermetically. `make test` calls this.

Each job gets a scratch HOME and TMPDIR and only a few inherited variables, so caller settings,
Git hook variables and live sync state cannot reach a test, on a laptop or in CI. New test files
are picked up by name. TEST_JOBS overrides the worker count.
"""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

TEST = Path(__file__).resolve().parent
EXCLUDED = {
    "pi-work-proxy-test.py": "needs an installed managed Pi launcher; run `make test-pi-proxy PI=/path`",
}
# Slow unittest files, split by test method into this many processes.
SHARDS = {"notes-task-test.py": 12, "dots-sync-dirty-test.py": 4}
SLOWEST_FIRST = ("notes-task", "dots-sync", "llm-skills", "dots-warmup", "tmuxinator-ai-cleanup")
RUNNERS = {".sh": "bash", ".py": "python3", ".rb": "ruby"}
# A missing tool would make some tests skip themselves, so require them all up front.
REQUIRED = ("bash", "envsubst", "git", "jq", "lsof", "make", "rg", "ruby", "shellcheck", "ssh-keygen", "tmux", "zsh")
# Tools not every machine that pushes has (cloud sessions, for one). CI must have them; elsewhere
# the test that needs one is reported as NOT RUN.
OPTIONAL = {"codex-rules-test.sh": ("codex", "node")}
INHERITED = ("LANG", "LC_ALL", "LC_CTYPE", "TERM", "USER", "LOGNAME", "SHELLCHECK_JOBS")
TIMEOUT = 150


def tool_path(base):
    """PATH with the resolved tools first and nothing from the real HOME."""
    wanted = list(REQUIRED)
    missing = [name for name in REQUIRED if not shutil.which(name)]
    for test, needs in OPTIONAL.items():
        absent = [name for name in needs if not shutil.which(name)]
        if not absent:
            wanted += needs
        elif os.environ.get("CI"):
            missing += absent
        else:
            EXCLUDED[test] = f"NOT RUN: {', '.join(absent)} not on PATH (GitHub Actions still runs it)"
    if missing:
        sys.exit(f"test/run.py: missing required tools: {', '.join(missing)}")
    home = os.path.expanduser("~") + os.sep
    outside = [entry for entry in os.environ["PATH"].split(os.pathsep)
               if entry and not (entry + os.sep).startswith(home)]
    # Version-manager shims need the real HOME to pick a version: link the interpreters themselves.
    ruby = subprocess.check_output(["ruby", "-e", "require 'rbconfig'; print RbConfig.ruby"], text=True)
    tools = {name: shutil.which(name) for name in wanted}
    tools.update(ruby=ruby, python3=sys.executable)
    bin_dir = base / "bin"
    bin_dir.mkdir()
    for name, target in tools.items():
        (bin_dir / name).symlink_to(target)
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


def jobs():
    files = sorted(path for path in TEST.iterdir()
                   if path.suffix in RUNNERS and path.stem.endswith("-test") and path.name not in EXCLUDED)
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


def main():
    started = time.monotonic()
    os.umask(0o022)  # as on CI; some tools refuse group-writable state
    # A short real path: tmux and test sockets live below it.
    base = Path(tempfile.mkdtemp(prefix="dt-", dir="/tmp")).resolve()
    failed, skipped = [], []
    try:
        search_path = tool_path(base)
        queue = list(jobs())
        workers = int(os.environ.get("TEST_JOBS") or max(4, min(16, os.cpu_count() or 4)))
        with ThreadPoolExecutor(workers) as pool:
            results = pool.map(lambda item: run(base, search_path, item[0], *item[1]), enumerate(queue))
            for name, status, seconds, output in results:
                ok = status == 0
                print(f"{'ok  ' if ok else 'FAIL'} {seconds:6.1f}s {name}", flush=True)
                if not ok:
                    failed.append(name)
                    print(f"----- {name} (exit {status}) -----\n{output}\n-----", flush=True)
                for count in re.findall(r"skipped=(\d+)", output):
                    skipped.append(f"{name}: {count} unittest case(s)")
                skipped.extend(f"{name}: {line}" for line in output.splitlines() if re.search(r"-test: skipped", line))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    for name, reason in EXCLUDED.items():
        print(f"excluded: {name}: {reason}")
    for line in skipped:
        print(f"skipped: {line}")
    print(f"tests: {len(queue) - len(failed)}/{len(queue)} jobs passed in {time.monotonic() - started:.1f}s "
          f"({workers} workers){'; FAILED: ' + ', '.join(failed) if failed else ''}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
