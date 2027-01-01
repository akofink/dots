#!/usr/bin/env python3
"""Own the notes repository's task branch and worktree lifecycle.

Agents call this instead of running git worktree or git branch in the notes repo:

  notes-task open <task-id>      create or reuse ~/dev/worktrees/notes/<task-id> on docs/<task-id>,
                                 restoring it from origin when the task was parked; files that were
                                 uncommitted when it was parked come back uncommitted
  notes-task publish <task-id>   rebase the committed task branch onto main, fast-forward it in, and sync;
                                 then fast-forward the NOTES_REPO clone when that is safe;
                                 refuses first if a commit it would push is a park checkpoint, or adds a
                                 likely credential or raw dump. For a dispatched task (akagent records its
                                 parent) with a dispatch directory, also refuses when check-output-paths holds
                                 a committed path, or any commit changes such a path even if a later one
                                 puts it back; --allow-path <path> (repeatable) passes an authorized one.
                                 An executable Python file .publish-check at the root of the notes repo runs
                                 on the rebased branch before main moves; a failure publishes nothing
  notes-task prune [--dry-run] [--no-expire]
                                 remove the task worktrees and branches that origin already holds, then expire
                                 unless --no-expire (syncdots runs it with that)
  notes-task expire [--dry-run]  remove what finished tasks left in tmp/ folders (syncdots starts it in the
                                 background, outside its own lock)
  notes-task retired [--json]   read-only list of recovery checkouts with age and size
  notes-task reclaim [--dry-run]
                                 delete recovery checkouts that Git can rebuild (prune runs this)
  notes-task park <name> --reason <text>
                                 push an unowned worktree's branch to origin's refs/notes-task/parked/<name>,
                                 verify it there, then remove the worktree and local branch
                                 (--checkpoint-dirty commits edits first; use --legacy-branch <exact-branch>
                                 for a clean custom-branch checkout, whose branch is kept)
  notes-task with-fetch-lock [--wait S] -- <command>
                                 internal: run <command> holding the lock open, publish and prune take to
                                 fetch or fast-forward main; syncdots runs its notes pull and push in it.
                                 What <command> starts inherits the lock, which is freed when the last exits

New tasks use the separate NOTES_AGENT_REPO clone by default. Existing task worktrees and
branches in NOTES_REPO remain attached to that legacy checkout until their owners finish.
The isolated lane publishes without refreshing links into the operator checkout.

The rule: nothing worth keeping stays on this machine alone, so what origin holds is removed
here without waiting, and only a dirty worktree whose owner is live is kept for its contents.
Origin holds a commit when it is on origin/main or under origin's refs/notes-task/parked/<name>.
There is no idle window. Prune, for each docs/* task worktree:

- keeps it while a non-terminal akagent task owns it, or a tmux pane or hc terminal is inside it;
- keeps it unless akagent can show the task it is named for, with every execution ended. A store without
  that task (a shell with another XDG_STATE_HOME reads one) says nothing about who owns the worktree.
  This holds for park, reclaim, orphans and branches too, and a store with no task at all stops the
  whole run while there are checkouts. For a checkout that truly has no task, create one:
  `akagent task create --task-id <name> --title <text>`;
- keeps it while its akagent task has not begun and nothing was committed since `open`;
- with uncommitted changes and no live owner, checkpoints and parks it once its files have been
  unchanged for NOTES_TASK_DIRTY_GRACE_HOURS (1), and until then reports why it is held;
- clean, with unpublished commits that origin does not hold, keeps it (park or publish it);
- otherwise retires it into .notes-task-retired, and reclaim deletes it in the same run.

A task still `created` with no execution (its worker never ran `akagent task begin`) is not a
live owner, and the task is not archived. Prune then deletes each unowned, unchecked-out docs/*
branch whose tip origin holds. It never deletes a local refs/notes-task/parked/* ref; only park
removes the one for the worktree it parks.
Prune walks every configured notes clone (NOTES_REPO and NOTES_AGENT_REPO, as
inventory does) unless NOTES_TASK_PRUNE_REPOS=agent limits it to the agent clone
(orphan retirement is then skipped) and always prints a one-line summary, even when nothing changed.
Ignored files (task tmp/
evidence) are copied to the canonical checkout's tmp/<worktree-name>/<stamp>-<n>/ and verified first.
FIFOs and dead sockets there are not copied but listed in <stamp>-<n>.skipped.txt (they stay in the
recovery checkout); a socket that accepts connections, or cannot be proven dead, and any other
special file keep the checkout.
Reclaim deletes recovery checkouts and their registrations, so `open` rebuilds them. It looks first at the
checkout that has waited longest for a look, and remembers in its state folder what keeps one for good (a nested
repository, a FIFO, ...), so that one is not walked again until that entry or the checkout's tip changes. It runs after
a prune, or alone as `notes-task reclaim`, unless NOTES_TASK_ENABLE_PRUNE=0 turns cleanup off. It
deletes on Linux, where write leases keep a file that is opened during removal, and on macOS, where
the filesystem must first show that it refuses to unlink a file any process has open or mapped
(unlinkat AT_NODELETEBUSY), and each file loses its write permission before it is checked and removed (see
`seal` for what that does not stop); elsewhere every recovery checkout stays. A checkout goes only when it is
on docs/<name> with its tip held by origin, clean, byte-identical to that tip
(ignored evidence is archived first), unowned, outside panes, not open or mapped by any
process, and with no mount, FIFO, extended attribute (beyond those macOS sets itself) or ACL
inside. Three things in ignored files would otherwise keep it for good and do not when provably disposable:
a socket, once Linux reports nothing bound to it (kept on macOS); a link to the checkout's own path from before
it was retired, while nothing is at that path again; and a nested repository under tmp/ that is clean, has no
stash or unreachable object, and whose every commit is by t@t or an .invalid address, or already on origin/main.
A process this account cannot inspect, whose directory is inside a checkout,
can lose that emptied folder; files it has open or mapped are still kept. On macOS a file
opened only to watch for changes (O_EVTONLY, as Spotlight does) does not keep it.
The tip, commits only the checkout's own refs name and its last commit message
are pinned under refs/notes-task/reclaimed/<name>/.
Between those two, prune expires what finished tasks left: tmp/<task> in each notes clone and tmp/ in each
recovery checkout. Proof: no name of it is on the keep list (agents/retention-keep.txt on origin/main; without
that file nothing expires); akagent shows the task finished with its delivery succeeded and no execution
active; its branch and parked work are on origin/main; a report of it is on origin/main (report.md
under a folder of its name, or <date>_<task>.md); and neither its report nor a paragraph naming it says
something of it is an only copy, local only or nowhere else. A keep list line `release <folder name> <reason>`
lifts that last wording check, and nothing else, for that exact name.
Nothing with a process, pane, mount or FIFO inside goes, and no link is followed. A repository or linked worktree
inside stays unless it has no uncommitted or untracked file, every commit is by a test address, on our
origin/main, or on a tracking ref of the network remote it was cloned from, and no linked worktree of it is
outside what is removed; the rest of the folder goes around it. A folder goes only after an earlier run listed
those very files (expiry-state.json in the state folder), so a machine's first run only lists. Each listing and
removal is one line in retention.log there, and each kept folder is listed once (--verbose: every time). Expiry has its own time budget
(NOTES_TASK_EXPIRE_BUDGET, 120s) and takes the longest-waiting folders first. Such a task's worktree is then
retired without an archive or size cap, since its files travel with it to expiry.
Prune also retires orphans: unregistered directories under the worktree root
(typically left when macOS recreated .DS_Store during an earlier removal) whose
every file is OS cruft or a blob reachable from origin/main. One item's failure
is reported on stderr without stopping the pass.
"""
import argparse
import collections
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
import ctypes
from dataclasses import dataclass
import errno
try:
    import fcntl
except ImportError:  # Windows uses the standard-library byte-range lock.
    fcntl = None
    import msvcrt
from functools import partial
import hashlib
import json
from multiprocessing import get_context
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
from typing import Optional

HOME = Path.home()
NOTES = Path(os.environ.get("NOTES_REPO", HOME / "dev/repos/notes")).resolve()
AGENT_NOTES = Path(os.environ.get("NOTES_AGENT_REPO", HOME / "dev/repos/notes-agent")).resolve()
ROOT = Path(os.environ.get("NOTES_WORKTREE_ROOT", HOME / "dev/worktrees/notes")).resolve()
PUBLISH_LOCK = Path(os.environ.get("XDG_STATE_HOME", HOME / ".local/state")) / "notes-task" / "publish.lock"
FETCH_LOCK = PUBLISH_LOCK.with_name("fetch.lock")
AKAGENT = os.environ.get("AKAGENT_BIN", "akagent")
TMUX = os.environ.get("TMUX_BIN", "tmux")
HC = os.environ.get("HC_BIN", "hc")
SYNCDOTS = os.environ.get("SYNCDOTS_BIN", "syncdots")
DIRTY_GRACE_HOURS = float(os.environ.get("NOTES_TASK_DIRTY_GRACE_HOURS", "1"))
PARKED = "refs/notes-task/parked/"
# The subject of the commit park makes from uncommitted files. open undoes it and publish refuses it.
CHECKPOINT = "chore: checkpoint uncommitted work before notes-task park"
REMOTE_PARKED = {}  # clone path -> {name: tip} of origin's parked refs, as last listed
OPENED_MARKER = "notes-task-opened"
INSPECTION_WORKERS = 4
HARD_STOP_SLACK = float(os.environ.get("NOTES_TASK_HARD_STOP_SLACK", "60"))
GIT_TIMEOUT = float(os.environ.get("NOTES_TASK_GIT_TIMEOUT", "120"))
SYNC_TIMEOUT = float(os.environ.get("NOTES_TASK_SYNC_TIMEOUT", "900"))
TERMINAL_STATUS = {"finished", "failed", "stopped"}
TERMINAL_DISPOSITION = "terminal"
LOCK_WAIT = float(os.environ.get("NOTES_TASK_LOCK_WAIT", "420"))
FETCH_WAIT = float(os.environ.get("NOTES_TASK_FETCH_WAIT", "20"))  # cap for prune and reclaim, see cleanup_fetch_wait
REFRESH_WAIT = 5.0  # publish's refresh of the primary clone, which runs with no other lock held
LOCK_POLL = 0.2
LOCK_POLL_MAX = 5.0
LOCK_REPORT_INTERVAL = 30.0
STARTED = time.time()
HELD_LOCKS = {}  # descriptor -> (lock path, time acquired)


def git(*args, cwd=None, check=True, raw=False, env=None, errors=None):
    cwd = NOTES if cwd is None else cwd
    try:
        result = subprocess.run(["git", "-C", str(cwd), *args], text=True, capture_output=True, env=env,
                                errors=errors, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"notes-task: git {' '.join(args)} exceeded {GIT_TIMEOUT:g}s; keeping the checkout")
    if check and result.returncode != 0:
        raise SystemExit(f"notes-task: git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout if raw else result.stdout.strip()


def ref_exists(ref):
    return subprocess.run(["git", "-C", str(NOTES), "rev-parse", "--verify", "--quiet", ref],
                          capture_output=True).returncode == 0


def common_dir(repo):
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=repo)).resolve()


def repository_for_worktree(path):
    try:
        task_common = common_dir(path)
    except SystemExit:
        raise SystemExit(f"notes-task: {path} is not a recognized notes worktree; refusing to continue")
    candidates = {NOTES, AGENT_NOTES}
    for repo in candidates:
        if repo.is_dir():
            try:
                if common_dir(repo) == task_common:
                    return repo
            except SystemExit:
                continue
    raise SystemExit(f"notes-task: {path} belongs to an unconfigured notes clone; refusing to rebind it")


def ensure_agent_repo():
    if AGENT_NOTES == NOTES:
        raise SystemExit("notes-task: NOTES_AGENT_REPO must be separate from NOTES_REPO")
    if AGENT_NOTES.exists():
        if not (AGENT_NOTES / ".git").exists():
            raise SystemExit(f"notes-task: agent notes path exists but is not a Git checkout: {AGENT_NOTES}")
        return AGENT_NOTES

    remote = os.environ.get("NOTES_REPO_URL")
    if not remote:
        remote = git("remote", "get-url", "origin", cwd=NOTES)
    AGENT_NOTES.parent.mkdir(parents=True, exist_ok=True)
    cloned = subprocess.run(["git", "clone", "--", remote, str(AGENT_NOTES)], text=True, capture_output=True)
    if cloned.returncode != 0:
        raise SystemExit(f"notes-task: unable to initialize agent notes clone: {cloned.stderr.strip()}")
    return AGENT_NOTES


def initialize_agent_checkout():
    """Safely recover an empty agent clone whose symbolic HEAD has no commit."""
    if subprocess.run(["git", "-C", str(AGENT_NOTES), "rev-parse", "--verify", "--quiet", "HEAD^{commit}"],
                      capture_output=True).returncode == 0:
        return

    remote_head = git("symbolic-ref", "--quiet", "refs/remotes/origin/HEAD", cwd=AGENT_NOTES, check=False)
    candidates = [remote_head, "refs/remotes/origin/main"]
    target = next((ref for ref in candidates if ref and ref.startswith("refs/remotes/origin/") and
                   subprocess.run(["git", "-C", str(AGENT_NOTES), "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
                                  capture_output=True).returncode == 0), None)
    if target is None:
        raise SystemExit("notes-task: agent clone HEAD is unborn and neither origin/HEAD nor origin/main resolves to a commit; "
                         "preserving clone for inspection")

    branch = target.removeprefix("refs/remotes/origin/")
    if subprocess.run(["git", "-C", str(AGENT_NOTES), "check-ref-format", "--branch", branch],
                      capture_output=True).returncode != 0:
        raise SystemExit(f"notes-task: agent clone remote default {target} is not a valid branch; preserving clone")
    local_branches = git("for-each-ref", "--format=%(refname)", "refs/heads/", cwd=AGENT_NOTES)
    if local_branches:
        raise SystemExit(f"notes-task: agent clone HEAD is unborn but local branches exist ({local_branches}); "
                         "preserving clone for inspection")
    listed = git("worktree", "list", "--porcelain", cwd=AGENT_NOTES)
    worktree_paths = [line.removeprefix("worktree ") for line in listed.splitlines() if line.startswith("worktree ")]
    if len(worktree_paths) != 1 or Path(worktree_paths[0]).resolve() != AGENT_NOTES:
        raise SystemExit("notes-task: agent clone HEAD is unborn and other worktrees exist; preserving clone for inspection")
    dirty = git("status", "--porcelain", "--untracked-files=all", cwd=AGENT_NOTES)
    if dirty:
        raise SystemExit(f"notes-task: agent clone HEAD is unborn and checkout/index state is not clean ({dirty}); "
                         "preserving clone for inspection")
    unexpected = [path.name for path in AGENT_NOTES.iterdir() if path.name != ".git"]
    if unexpected:
        raise SystemExit(f"notes-task: agent clone HEAD is unborn but checkout files exist ({', '.join(unexpected)}); "
                         "preserving clone for inspection")

    result = subprocess.run(["git", "-C", str(AGENT_NOTES), "checkout", "-b", branch, target],
                            text=True, capture_output=True)
    if result.returncode != 0:
        raise SystemExit(f"notes-task: unable to initialize empty agent clone on {branch}: {result.stderr.strip()}; "
                         "preserving clone for inspection")


def published(branch):
    """True when every branch commit is already on origin/main."""
    ref = f"refs/heads/{branch}"
    return not ref_exists(ref) or published_tip(git("rev-parse", ref))


def published_tip(tip):
    if is_ancestor(tip, "origin/main"):
        return True
    if git("rev-list", "--merges", "-1", f"origin/main..{tip}"):
        return False
    cherry = git("cherry", "origin/main", tip)
    return not any(line.startswith("+") for line in cherry.splitlines())


def remote_parked_refs():
    """{name: tip} of origin's parked refs for the current clone, and remember them; {} when origin cannot be asked."""
    try:
        listed = subprocess.run(["git", "-C", str(NOTES), "ls-remote", "origin", PARKED + "*"],
                                text=True, capture_output=True, timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired:
        listed = None
    found = {}
    if listed is not None and listed.returncode == 0:
        for line in listed.stdout.splitlines():
            tip, ref = line.split("\t", 1)
            found[ref.removeprefix(PARKED)] = tip
    REMOTE_PARKED[str(NOTES)] = found
    return found


def remote_parked_tip(name):
    """Where origin's parked ref for `name` points right now, "" when there is none."""
    ref = PARKED + name
    for line in git("ls-remote", "origin", ref).splitlines():
        tip, found = line.split("\t", 1)
        if found == ref:
            return tip
    return ""


def fetch_object(ref):
    with fetch_lock("parked"):
        git("fetch", "--quiet", "--no-write-fetch-head", "origin", ref)


def held_by_origin(branch, tip):
    """True when every commit up to `tip` is on origin/main or under origin's parked ref for this task branch."""
    if is_ancestor(tip, "origin/main"):
        return True
    parked = REMOTE_PARKED.get(str(NOTES), {}).get(branch.removeprefix("docs/"))
    return bool(parked) and (parked == tip or is_ancestor(tip, parked))


def delete_ref(ref, tip):
    """Delete `ref` only while it is still the plain ref at `tip` and no worktree has it checked out."""
    if git("symbolic-ref", "--quiet", ref, check=False) or any(e.get("branch") == ref for e in worktrees()):
        return False
    git("update-ref", "-d", ref, tip)
    if ref.startswith("refs/heads/"):
        git("config", "--remove-section", "branch." + ref.removeprefix("refs/heads/"), check=False)
    return True


def split_index(path):
    """True when the checkout's index is split; Git reads then freshen the shared index file's mtime."""
    if git("config", "--type=bool", "core.splitIndex", cwd=path, check=False) == "true":
        return True
    git_dir = Path(git("rev-parse", "--path-format=absolute", "--git-dir", cwd=path))
    return any(git_dir.glob("sharedindex.*"))


def hidden_index_entries(path):
    entries = git("ls-files", "-v", "-z", cwd=path, raw=True)
    return any(entry and (entry[0].islower() or entry[0] == "S") for entry in entries.split("\0"))


def clean(worktree):
    return not hidden_index_entries(worktree) and git("--no-optional-locks", "status", "--porcelain", "--untracked-files=all", cwd=worktree) == ""


def require_task_worktree(task_id, path, branch):
    if not path.is_dir():
        raise SystemExit(f"notes-task: expected task worktree {path} does not exist; run `notes-task open {task_id}` first")
    checked_out = git("branch", "--show-current", cwd=path, check=False)
    if checked_out != branch:
        actual = checked_out or "(detached HEAD or not a worktree)"
        raise SystemExit(f"notes-task: {path} is checked out on {actual}, expected {branch}; refusing to continue")


def holder_file(path):
    return path.with_name(path.name + ".holder")


def record_holder(descriptor, phase):
    """Publish who holds a lock, for waiters to report; never affects the lock itself."""
    path, since = HELD_LOCKS[descriptor]
    temporary = path.with_name(f"{path.name}.holder.{os.getpid()}")
    try:
        temporary.write_text(json.dumps({"pid": os.getpid(), "phase": phase, "since": since}))
        os.replace(temporary, holder_file(path))
    except OSError:
        temporary.unlink(missing_ok=True)


def describe_holder(path):
    try:
        holder = json.loads(holder_file(path).read_text())
        pid, phase = int(holder["pid"]), str(holder["phase"])
        age = max(time.time() - float(holder["since"]), 0)
        if fcntl is not None:  # signal 0 is not a probe on Windows
            os.kill(pid, 0)
    except (OSError, ValueError, KeyError, TypeError):
        return "holder pid unknown, phase unknown, age unknown"
    return f"holder pid {pid}, phase {phase}, age {age:.0f}s"


def publisher_lock(path=PUBLISH_LOCK, wait=0.0, phase="locked"):
    """Take an exclusive lock, backing off for up to `wait` seconds before giving up."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    started = time.monotonic()
    deadline = started + wait
    delay, reported, next_report = LOCK_POLL, None, 0.0
    while True:
        try:
            if fcntl is not None:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            else:
                if os.fstat(descriptor).st_size == 0:
                    os.write(descriptor, b"\0")
                os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            now = time.monotonic()
            holder = describe_holder(path)
            if now < deadline:
                identity = holder.rsplit(", age", 1)[0]
                if identity != reported or now >= next_report:
                    print(f"notes-task: waiting for {path.name} ({holder}); waited {now - started:.0f}s of {wait:g}s",
                          file=sys.stderr, flush=True)
                    reported, next_report = identity, now + LOCK_REPORT_INTERVAL
                time.sleep(min(delay, max(deadline - time.monotonic(), 0)))
                delay = min(delay * 2, LOCK_POLL_MAX)
                continue
            os.close(descriptor)
            if path != PUBLISH_LOCK:
                users = "a notes fetch or sync (open, publish, prune or syncdots)" if path == FETCH_LOCK else \
                    "another checkout operation (prune, park, open or publish)"
                # The fetch lock is taken after other steps may have run, so only the retirement lock can promise this.
                outcome = "retry when it finishes" if path == FETCH_LOCK else "nothing was changed, retry when it finishes"
                raise SystemExit(f"notes-task: {users} still held {path.name} after {wait:g}s ({holder}); {outcome}")
            raise SystemExit(f"notes-task: another notes publication is running ({holder}; waited {wait:g}s); "
                             "preserve state and retry after it finishes")
    HELD_LOCKS[descriptor] = (path, time.time())
    record_holder(descriptor, phase)
    return descriptor


def release_publisher_lock(descriptor, inherited=False):
    """Drop this process's hold on a lock. `inherited`: a command was handed the descriptor, so only this copy
    closes. A flock belongs to the open file and is freed when its last copy closes, so it stays held while any
    process that inherited it runs; an explicit unlock would free it under them."""
    path, _ = HELD_LOCKS.pop(descriptor)
    try:
        holder_file(path).unlink(missing_ok=True)  # before this copy closes: a later holder's record must stay
    except OSError:
        pass
    if not inherited:
        if fcntl is not None:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        else:
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    os.close(descriptor)


@contextmanager
def retirement_lock(wait=None, phase="checkout"):
    descriptor = publisher_lock(PUBLISH_LOCK.with_name("retirement.lock"), LOCK_WAIT if wait is None else wait, phase)
    try:
        yield
    finally:
        release_publisher_lock(descriptor)


@contextmanager
def fetch_lock(phase, wait=None):
    """Keep this process's fetches and fast-forwards of main out of a syncdots notes pull or push, and theirs out
    of ours (syncdots holds it through `with-fetch-lock`). Git keeps one FETCH_HEAD and one origin/main per clone:
    a fetch during a pull rewrites the FETCH_HEAD the pull rebases onto ("Cannot rebase onto multiple branches")
    or moves origin/main under it ("is at X but expected Y"), and moving main fails the pull's fast-forward.
    Take no other lock while holding it: syncdots takes it inside the sync lock, notes-task inside its own."""
    descriptor = publisher_lock(FETCH_LOCK, LOCK_WAIT if wait is None else wait, phase)
    try:
        yield
    finally:
        release_publisher_lock(descriptor)


def cleanup_fetch_wait():
    """How long prune and reclaim wait for fetch.lock: they hold retirement.lock and a time budget, so a long
    syncdots pull must make them skip the clone, not spend the budget or trip the hard stop."""
    if PRUNE_DEADLINE is None:
        return LOCK_WAIT
    return max(0.0, min(FETCH_WAIT, (PRUNE_DEADLINE - time.monotonic()) / 4))


def ownership_timeout(deadline, maximum):
    if deadline is None:
        return maximum
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise SystemExit("notes-task: ownership check exceeded its time budget; keeping the checkout")
    return min(remaining, maximum)


def akagent_json(*args, deadline=None):
    try:
        result = subprocess.run([AKAGENT, *args, "--format", "json"], text=True, capture_output=True,
                                timeout=ownership_timeout(deadline, 60))
    except subprocess.TimeoutExpired:
        if deadline is not None:
            raise SystemExit("notes-task: ownership check exceeded its time budget; keeping the checkout")
        return None
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return None


def configured_repos():
    """Existing notes clones, de-duplicated, in a stable order (NOTES_REPO first)."""
    repos = []
    for repo in (NOTES, AGENT_NOTES):
        if repo.is_dir() and repo not in repos:
            repos.append(repo)
    return repos


def prune_repos():
    """Clones prune may touch: all configured ones, or only the agent clone when
    NOTES_TASK_PRUNE_REPOS=agent. Any other non-empty value is refused (None)."""
    scope = os.environ.get("NOTES_TASK_PRUNE_REPOS", "")
    if not scope:
        return configured_repos()
    if scope == "agent":
        return [AGENT_NOTES] if AGENT_NOTES.is_dir() else []
    return None


TASK_UNREADABLE = "its akagent task cannot be read, so its owner is unknown"


def unended_task(task_id):
    """Why the task a checkout is named for does not release it, or None once every execution has ended.

    Not finding the task is a reason to keep the checkout: `open` registers one for every worktree, so this
    is another store than the one its owner writes to, or a damaged one.
    """
    detail = akagent_json("task", "inspect", task_id)
    record = detail.get("task") if isinstance(detail, dict) else None
    executions = detail.get("executions", []) if isinstance(detail, dict) else None
    if not isinstance(record, dict) or record.get("id") != task_id or \
            not isinstance(executions, list) or not all(isinstance(e, dict) for e in executions):
        return TASK_UNREADABLE
    if any(e.get("status") not in TERMINAL_STATUS for e in executions):
        return "an execution of its task has not ended"
    return None


def never_begun(task, detail):
    """True for a `created` task whose worker never began an execution.

    Needs a successful inspection that carries no executions; an unreadable or
    unexpected record is treated as owned.
    """
    return (task.get("status") == "created" and detail is not None
            and detail.get("task", {}).get("status") == "created" and detail.get("executions", []) == [])


class Ownership:
    """Immutable-by-convention snapshot of what live tasks and panes own, taken at monotonic `taken`.

    Built only by `strict_ownership`; any failure to read ownership raises, so a
    deleter can never act on partial data.
    """

    def __init__(self, paths, branches, unbegun_paths, unbegun_branches, panes):
        self.paths, self.branches, self.panes = paths, branches, panes
        self.unbegun_paths, self.unbegun_branches = unbegun_paths, unbegun_branches
        self.taken = time.monotonic()
        self.task_holds = {}

    def task_hold(self, name):
        """`unended_task` for the checkout or branch `name`, asked once per snapshot."""
        if name not in self.task_holds:
            self.task_holds[name] = unended_task(name)
        return self.task_holds[name]


def inspect_live_tasks(tasks, deadline):
    """Overlap read-only CLI calls without queuing the entire registry or resetting the deadline."""
    def inspect(task):
        detail = akagent_json("task", "inspect", task["id"], deadline=deadline)
        if detail is None:
            raise SystemExit(f"notes-task: inspection of live task {task['id']} unavailable; refusing to proceed")
        record = detail.get("task") if isinstance(detail, dict) else None
        if not isinstance(record, dict) or record.get("id") != task["id"]:
            raise SystemExit(f"notes-task: unexpected inspection for live task {task['id']}; refusing to proceed")
        return task, detail

    # Only the caller assembles claims. Any failure aborts the whole snapshot.
    with ThreadPoolExecutor(max_workers=INSPECTION_WORKERS) as pool:
        # A small lookahead keeps readers busy when individual calls vary in latency.
        window = INSPECTION_WORKERS * 4
        for start in range(0, len(tasks), window):
            yield from pool.map(inspect, tasks[start:start + window])


def any_checkout():
    return ROOT.is_dir() and any(path.is_dir() for path in (*ROOT.glob("[!.]*"), *ROOT.glob(f"{RETIRED_DIR}/*/*")))


def live_claims(*, unbegun=None, deadline=None):
    """Worktree paths and branches owned by akagent tasks that are not terminal.

    Always strict: an unavailable list or inspection, or a listing without a
    `tasks` key, aborts. Every notes resource of a live task is owned. A
    never-begun `created` task owns nothing; the paths and branches it would
    have claimed are added to `unbegun` (when given) so inventory can report them.
    """
    paths, branches = set(), set()
    listing = akagent_json("task", "list", "--all", deadline=deadline)
    if listing is None:
        raise SystemExit("notes-task: akagent task list unavailable; refusing to proceed without ownership data")
    tasks = listing.get("tasks") if isinstance(listing, dict) else None
    if not isinstance(tasks, list):
        raise SystemExit("notes-task: akagent task list has no tasks array; refusing to proceed without ownership data")
    if not tasks and any_checkout():
        raise SystemExit(f"notes-task: akagent knows no task at all, yet {ROOT} holds checkouts, so this is not the store "
                         "their owners use (is XDG_STATE_HOME redirected?); refusing to proceed without ownership data")
    live = []
    for task in tasks:
        if not isinstance(task, dict) or not isinstance(task.get("id"), str) or not task["id"]:
            raise SystemExit("notes-task: akagent task list has a malformed record; refusing to proceed without ownership data")
        # Ownership is released only by a known-terminal status together with a terminal
        # disposition; an unknown status or a deferred disposition keeps the task live.
        if task.get("status") in TERMINAL_STATUS and task.get("disposition") == TERMINAL_DISPOSITION:
            continue
        live.append(task)
    for task, detail in inspect_live_tasks(live, deadline):
        if never_begun(task, detail):
            claim_paths = claim_branches = unbegun if unbegun is not None else set()
        else:
            claim_paths, claim_branches = paths, branches
        claim_paths.add(str(ROOT / task["id"]))
        claim_branches.add(f"docs/{task['id']}")
        resources = detail.get("resources", [])
        if not isinstance(resources, list) or not all(isinstance(r, dict) for r in resources):
            raise SystemExit(f"notes-task: live task {task['id']} has malformed resources; refusing to proceed")
        for resource in resources:
            if resource.get("repository") != "notes":
                continue
            if resource.get("worktree_path"):
                claim_paths.add(str(Path(resource["worktree_path"]).resolve()))
            if resource.get("branch"):
                claim_branches.add(resource["branch"])
    return paths, branches


def strict_ownership():
    """Fresh strict ownership snapshot (task claims plus live pane working directories)."""
    unbegun = set()
    deadline = time.monotonic() + 5
    paths, branches = live_claims(unbegun=unbegun, deadline=deadline)
    panes = pane_paths(deadline=deadline)
    ownership_timeout(deadline, 5)
    return Ownership(paths, branches, unbegun, unbegun, panes)


def pane_paths(*, deadline=None):
    """Working directories of live tmux panes and, under hc, live hc terminals.

    At least one source must answer; unreadable data is never "no live agent".
    """
    paths, answered = [], False
    try:
        tmux = subprocess.run([TMUX, "list-panes", "-a", "-F", "#{pane_current_path}"],
                              text=True, capture_output=True, timeout=ownership_timeout(deadline, 10))
    except (OSError, subprocess.SubprocessError):
        tmux = None
    if tmux is not None and tmux.returncode == 0:
        answered = True
        paths += [Path(p).resolve() for p in tmux.stdout.splitlines() if p]
    if True:  # always ask hc: HC_TERMINAL_ID is unset for agents outside an hc terminal
        try:
            hc = subprocess.run([HC, "ls", "--json"], text=True, capture_output=True, timeout=ownership_timeout(deadline, 10))
            terminals = json.loads(hc.stdout)["terminals"] if hc.returncode == 0 else None
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            terminals = None
        if terminals is not None:
            answered = True
            for t in terminals:
                # `hc ls` reports only the launch folder; the live folder is foreground.cwd.
                cwds = [t.get("cwd")]
                if t.get("address"):
                    # An unreadable live cwd is incomplete coverage, never "outside the checkout".
                    try:
                        got = subprocess.run([HC, "get", t["address"]], text=True, capture_output=True, timeout=ownership_timeout(deadline, 10))
                        if got.returncode != 0:
                            raise ValueError("hc get failed")
                        cwds.append((json.loads(got.stdout).get("foreground") or {}).get("cwd"))
                    except (OSError, subprocess.SubprocessError, ValueError, AttributeError):
                        raise SystemExit(f"notes-task: hc terminal {t['address']} working directory unreadable; refusing to proceed")
                paths += [Path(c).resolve() for c in cwds if c]
    if not answered:
        raise SystemExit("notes-task: tmux pane inspection unavailable; refusing to proceed (no tmux or hc source answered)")
    return paths


def worktrees():
    entries, current = [], {}
    for line in git("worktree", "list", "--porcelain").splitlines() + [""]:
        if not line:
            if current:
                entries.append(current)
            current = {}
        elif " " in line:
            key, value = line.split(" ", 1)
            current[key] = value
        else:
            current[line] = True
    return entries


SCAN_SECONDS = float(os.environ.get("NOTES_TASK_SCAN_SECONDS", "2"))
SCAN_ENTRIES = int(os.environ.get("NOTES_TASK_SCAN_ENTRIES", "100000"))
PRUNE_BUDGET = float(os.environ.get("NOTES_TASK_PRUNE_BUDGET", "300"))
PRUNE_DEADLINE = None  # monotonic deadline for the whole prune run; set by cmd_prune


def over_budget():
    return PRUNE_DEADLINE is not None and time.monotonic() > PRUNE_DEADLINE


def newer(mtime, cutoff):
    """True for an mtime after the cutoff or in the future (clock skew counts as recent)."""
    return mtime > cutoff or mtime > time.time() + 1


def scan_recent(path, cutoff, *, seconds=None, entries=None, ignore=None):
    """Bounded tree walk: True when anything under `path` is recent or the scan cannot finish.

    Deadline, entry cap, per-entry OSError, and future mtimes all mean recent (a hold);
    symlinks are never followed; the walk stops at the first recent entry.
    """
    deadline = time.monotonic() + (SCAN_SECONDS if seconds is None else seconds)
    remaining = SCAN_ENTRIES if entries is None else entries
    try:
        if newer(path.lstat().st_mtime, cutoff):
            return True
    except OSError:
        return True
    stack = [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as listing:
                for entry in listing:
                    remaining -= 1
                    if remaining < 0 or time.monotonic() > deadline:
                        return True
                    if entry.name in OS_CRUFT or entry.path == ignore:
                        continue
                    if newer(entry.stat(follow_symlinks=False).st_mtime, cutoff):
                        return True
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(entry.path)
        except OSError:
            return True
    return False


def register(task_id, branch, path):
    detail = akagent_json("task", "inspect", task_id)
    if detail is None:
        # Interactive opens have no dispatcher-created task; create the caller-owned record first.
        created = subprocess.run([AKAGENT, "task", "create", "--title", task_id.replace("-", " "),
                                  "--task-id", task_id], capture_output=True, text=True)
        detail = akagent_json("task", "inspect", task_id) if created.returncode == 0 else None
    if detail is None:
        print(f"notes-task: akagent task {task_id} could not be created or inspected; resource not registered",
              file=sys.stderr)
        return
    if any(r.get("worktree_path") == str(path) for r in detail.get("resources") or []):
        return
    # Where the branch left main, so a resumed branch's own commits still count. An existing resource keeps its base.
    base = git("merge-base", "HEAD", "origin/main", cwd=path, check=False)
    subprocess.run([AKAGENT, "task", "resource", "create", task_id, "--repository", "notes",
                    "--branch", branch, "--worktree", str(path), *(["--base", base] if base else []),
                    "--metadata", "delivery_contract=local_publication"], capture_output=True, text=True)


def own_commits(branch):
    ahead = int(git("rev-list", "--count", f"origin/main..refs/heads/{branch}"))
    return f"{ahead} commit{'' if ahead == 1 else 's'} not on origin/main" if ahead else "no commits of its own"


def say_resumed(branch):
    """Tell the caller what it got: a branch whose commits were lost otherwise looks like a successful resume."""
    tip = git("rev-parse", "--short", f"refs/heads/{branch}")
    print(f"notes-task: resumed existing {branch} at {tip} ({own_commits(branch)})", file=sys.stderr)


def mark_opened(path):
    """Record the commit a worktree was opened at: until something is committed on top, its task may be starting."""
    (admin_dir(path) / OPENED_MARKER).write_text(git("rev-parse", "HEAD", cwd=path) + "\n")


def opened_at(path):
    try:
        return (admin_dir(path) / OPENED_MARKER).read_text().strip()
    except (OSError, SystemExit):
        return ""


def unpack_checkpoint(branch, path):
    """Give a parked worktree's uncommitted files back as uncommitted changes, without the commit park made of them.

    The checkpoint stays on origin under the parked ref until the task publishes or parks again."""
    start = tip = git("rev-parse", "HEAD", cwd=path)
    while (git("show", "-s", "--format=%s", tip, "--", cwd=path) == CHECKPOINT
           and not is_ancestor(tip, "origin/main")
           and len(git("show", "-s", "--format=%P", tip, "--", cwd=path).split()) == 1):
        tip = git("rev-parse", f"{tip}^", cwd=path)
    if tip == start:
        return
    if not clean(path):
        print(f"notes-task: {branch} ends in a park checkpoint and {path} has other changes; left as it is. "
              f"`git reset --mixed {tip}` there makes its files uncommitted again.", file=sys.stderr)
        return
    # Recorded first: a later park may replace this parked ref, and publish removes it.
    key = f"branch.{branch}.notesTaskParked"
    if not git("config", "--get", key, check=False):
        git("config", key, start)
    git("reset", "--quiet", "--mixed", tip, cwd=path)
    print(f"notes-task: files that were uncommitted when {branch} was parked are uncommitted again in {path}. "
          "Commit the ones you mean to publish by path, and move the rest to ignored tmp/ or delete them.",
          file=sys.stderr)


def parked_work(task_id):
    """The tip of this task's unpublished work parked on origin, fetched, or "" when there is none."""
    tip = remote_parked_tip(task_id)
    if not tip:
        return ""
    fetch_object(PARKED + task_id)
    return "" if published_tip(tip) else tip


def drop_missing_retired(saved, entry):
    """Drop the registration of a recovery checkout whose folder is gone, so open can add the worktree again.

    What only its Git directory names is pinned first, the tip included, so a published branch is not reset.
    """
    staged = reclaim_staging() / saved.parent.name / saved.name
    try:
        if "locked" in entry:
            raise Hold("it is locked")
        if os.path.lexists(staged):
            raise Hold(f"its files may still be at {staged}")
        admin = registered_admin(saved)
        require_quiet_admin(admin, entry["HEAD"])
        pin_checkout_state(admin, saved.name, entry["HEAD"])
        if os.path.lexists(saved):  # `git worktree remove` would delete a folder that came back
            raise Hold("its folder reappeared; run open again")
    except Hold as hold:
        raise SystemExit(f"notes-task: {saved} is missing; preserving its Git registration: {hold}")
    git("worktree", "remove", str(saved))


def cmd_open(args):
    global NOTES
    branch, path = f"docs/{args.task_id}", ROOT / args.task_id
    if path.exists():
        NOTES = repository_for_worktree(path)
        require_task_worktree(args.task_id, path, branch)
    elif subprocess.run(["git", "-C", str(NOTES), "show-ref", "--verify", "--quiet",
                         f"refs/heads/{branch}"]).returncode != 0:
        NOTES = ensure_agent_repo()

    with fetch_lock("open"):
        git("fetch", "--quiet", "origin")
    if NOTES == AGENT_NOTES:
        initialize_agent_checkout()
    if path.exists():
        unpack_checkpoint(branch, path)
        mark_opened(path)
        say_resumed(branch)
        print(path)
        return
    ROOT.mkdir(parents=True, exist_ok=True)
    repair_recovery([NOTES], lambda folder, entry: folder.name == path.name and "locked" not in entry
                    and entry["branch"] == f"refs/heads/{branch}")
    for entry in worktrees():
        saved = Path(entry["worktree"])
        if saved.name != path.name or entry.get("branch") != f"refs/heads/{branch}":
            continue
        interrupted = saved.parent.parent == reclaim_staging()
        if saved.parent.parent != ROOT / RETIRED_DIR and not interrupted:
            continue
        if saved.resolve() != saved:
            raise SystemExit(f"notes-task: {saved} leads outside the recovery folder; preserving it")
        if interrupted:
            clear_git_overrides()
        try:
            require_no_mounts(saved.parent)
        except Hold as hold:
            raise SystemExit(f"notes-task: preserving {saved}: {hold}")
        if not interrupted and not os.path.lexists(saved):
            drop_missing_retired(saved, entry)
            break
        if interrupted:
            if "locked" in entry:
                raise SystemExit(f"notes-task: {saved} is locked; preserving it")
            restore_deleted(saved, entry["HEAD"])  # before the move: a killed restore is retried, not handed out
            if any(not os.path.lexists(saved / rel) for rel in tracked_entries(saved)):
                raise SystemExit(f"notes-task: {saved} is missing files with no matching deletion record; preserving it")
        git("worktree", "move", str(saved), str(path))
        register(args.task_id, branch, path)
        unpack_checkpoint(branch, path)
        mark_opened(path)
        say_resumed(branch)
        print(path)
        return
    reclaimed = git("rev-parse", "--verify", "--quiet", f"refs/notes-task/reclaimed/{args.task_id}/tip", check=False)
    existed = ref_exists(f"refs/heads/{branch}")
    before = git("rev-parse", branch) if existed else None
    # Local unpublished work wins; otherwise parked work on origin is this task's work.
    parked = "" if existed and not published(branch) else parked_work(args.task_id)
    if parked:
        if existed:
            git("branch", "-f", branch, parked)
        else:
            git("branch", "--no-track", branch, parked)
        git("config", f"branch.{branch}.notesTaskParked", parked)
    elif existed and published(branch) and reclaimed != before:
        git("branch", "-f", branch, "origin/main")  # fully published: restart from main
    if existed or parked:
        git("worktree", "add", str(path), branch)
    else:
        git("worktree", "add", "--no-track", "-b", branch, str(path), "origin/main")
    register(args.task_id, branch, path)
    unpack_checkpoint(branch, path)
    mark_opened(path)
    tip = git("rev-parse", "--short", branch)
    if parked:
        print(f"notes-task: restored {branch} from origin's {PARKED}{args.task_id} at {tip} ({own_commits(branch)})",
              file=sys.stderr)
    elif not existed:
        print(f"notes-task: created {branch} new from origin/main at {tip} (no existing branch in this clone)",
              file=sys.stderr)
    elif git("rev-parse", branch) != before and published_tip(before):
        print(f"notes-task: restarted existing {branch} from origin/main at {tip} (it had no unpublished commits)",
              file=sys.stderr)
    else:
        say_resumed(branch)
    print(path)


def is_ancestor(older, newer, cwd=None):
    cwd = NOTES if cwd is None else cwd
    return subprocess.run(["git", "-C", str(cwd), "merge-base", "--is-ancestor", older, newer],
                          capture_output=True).returncode == 0


def rebase_in_progress(path):
    return [m for m in ("rebase-merge", "rebase-apply")
            if Path(git("rev-parse", "--path-format=absolute", "--git-path", m, cwd=path)).exists()]


def shared_guidance(path):
    """True when a conflict in this notes path goes to the operator: the root AGENTS.md and everything under
    agents/ except plain eval code. An eval file named as a hook, guard, settings or policy is not plain."""
    evals = path.removeprefix("agents/evals/")
    if evals != path and path.endswith((".py", ".mjs", ".c")):
        return bool(re.search(r"hook|guard|settings|polic", evals, re.IGNORECASE))
    return path in {"AGENTS.md", "agents"} or path.startswith("agents/")


# The notes repo's own, so which paths need which tests is not written here, in a public repo.
PUBLISH_CHECK = ".publish-check"


def require_publish_check(path):
    """Run the notes repo's check, if it has one, on the tree that is about to reach main."""
    if not (path / PUBLISH_CHECK).is_file():
        return
    try:
        # Its output goes to stderr: stdout stays the publication's own result.
        status = subprocess.run([sys.executable, "-I", "-B", str(path / PUBLISH_CHECK)], cwd=path,
                                stdin=subprocess.DEVNULL, stdout=sys.stderr, timeout=GIT_TIMEOUT).returncode
    except subprocess.TimeoutExpired:
        raise SystemExit(f"notes-task: nothing was published. {PUBLISH_CHECK} ran longer than {GIT_TIMEOUT:g}s")
    if status != 0:
        raise SystemExit(f"notes-task: nothing was published. {PUBLISH_CHECK} failed (exit {status}); "
                         "fix what it reports above, commit, and publish again.")


def integrate_linear(branch, path, attempts=3):
    """Rebase the local, unpushed task branch onto main, then fast-forward main; never a merge commit.

    The caller holds fetch_lock: this fetches and moves main in the integration clone."""
    if ref_exists(f"refs/remotes/origin/{branch}"):
        raise SystemExit(f"notes-task: {branch} exists on origin; refusing to rebase a pushed branch. "
                         "Report to the operator.")
    for _ in range(attempts):
        git("fetch", "--quiet", "origin")
        if git("rev-list", "--merges", "-1", f"origin/main..{branch}"):
            raise SystemExit(f"notes-task: {branch} contains an unpublished merge; preserving its resolution")
        if is_ancestor(branch, "main"):
            return  # already integrated locally (a retry after a failed sync)
        # Behind origin: rebase onto it. Otherwise (up to date, ahead, or diverged) onto local
        # main so unsynced local commits stay ancestors; syncdots then reconciles with origin.
        base = "origin/main" if is_ancestor("main", "origin/main") else "main"
        # git names conflicted files byte for byte; a decode error here would leave the rebase in progress.
        rebased = subprocess.run(["git", "-C", str(path), "rebase", base], text=True, capture_output=True,
                                 errors="surrogateescape")
        if rebased.returncode != 0:
            # -z: without it git quotes unusual names, which would slip past shared_guidance.
            listed = git("diff", "--name-only", "-z", "--diff-filter=U", cwd=path, check=False, raw=True,
                         errors="surrogateescape")
            conflicts = [name for name in listed.split("\0") if name]
            aborted = subprocess.run(["git", "-C", str(path), "rebase", "--abort"], text=True, capture_output=True)
            leftover = rebase_in_progress(path)
            if leftover:
                raise SystemExit(f"notes-task: {branch} rebase failed and the abort did not complete "
                                 f"({aborted.stderr.strip() or ', '.join(leftover)}); preserve and inspect {path} "
                                 "before retrying")
            if any(shared_guidance(c) for c in conflicts):
                raise SystemExit(f"notes-task: {branch} conflicts in shared agent guidance; the rebase was aborted. "
                                 "Preserve both sides and report the conflict to the primary; "
                                 "do not resolve by preference.")
            if not conflicts:
                detail = rebased.stderr.strip() or f"git rebase exited {rebased.returncode} without conflicted paths"
                raise SystemExit(f"notes-task: {branch} rebase failed without content conflicts; it was aborted: "
                                 f"{detail}")
            raise SystemExit(f"notes-task: {branch} conflicts with main; the rebase was aborted. In the task "
                             f"worktree run `git rebase origin/main`, resolve, `git rebase --continue`, "
                             "and publish again.")
        require_publish_check(path)
        merged = subprocess.run(["git", "-C", str(NOTES), "merge", "--ff-only", "--quiet", branch],
                                text=True, capture_output=True)
        if merged.returncode == 0:
            return
    raise SystemExit(f"notes-task: {branch} could not be fast-forwarded after {attempts} attempts because main "
                     f"kept moving; retry publish: {merged.stderr.strip()}")


# What publish refuses to push, because history keeps it. Few rules on purpose: each value pattern has a fixed
# provider prefix or a private key body, and none of them matches prose about credentials.
CREDENTIAL_VALUES = tuple((label, re.compile(pattern)) for label, pattern in (
    ("private key", rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----(?:\\r|\\n|\s)+"
                    rb"(?:[A-Za-z-]+:[^\n]*\s+)*[A-Za-z0-9+/]{40,}"),
    ("GitHub token", rb"(?<![A-Za-z0-9_])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})"),
    ("Anthropic key", rb"(?<![A-Za-z0-9_-])sk-ant-[a-z0-9]+-[A-Za-z0-9_-]{80,}"),
    ("OpenAI key", rb"(?<![A-Za-z0-9_-])sk-(?:proj|svcacct|admin)-[A-Za-z0-9_-]{60,}"),
    ("AWS access key", rb"(?<![A-Za-z0-9])(?:AKIA|ASIA)[A-Z2-7]{16}(?![A-Za-z0-9])"),
    ("Slack token", rb"(?<![A-Za-z0-9])xox[abprs]-[0-9]{8,}-[A-Za-z0-9-]{20,}"),
    ("Google API key", rb"(?<![A-Za-z0-9_-])AIza[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])"),
    ("Atlassian token", rb"(?<![A-Za-z0-9])ATATT3[A-Za-z0-9_=-]{100,}"),
    ("npm token", rb"(?<![A-Za-z0-9])npm_[A-Za-z0-9]{36}(?![A-Za-z0-9])"),
))
CREDENTIAL_NAME = re.compile(r"(?:.*\.env|\.env\..+|id_(?:rsa|dsa|ecdsa|ed25519)|.*\.(?:p12|pfx)|\.netrc)", re.I)
TEMPLATE_NAME = re.compile(r".*\.(?:example|sample|template|dist)", re.I)
DUMP_NAME = re.compile(r".*\.(?:har|sqlite3?|db|heapsnapshot)", re.I)
DUMP_BYTES = 5 << 20
PUBLISH_ALLOW = re.compile(r"^Publish-Allow: (.+?) -- *\S", re.M)


def placeholder(value):
    """True for a documentation or fixture value: EXAMPLE, a counting run, or hardly any distinct characters."""
    body = value[-16:]
    return (b"EXAMPLE" in value.upper() or len(set(body)) < 6
            or any(run in value for run in (b"ABCDEFGH", b"abcdefgh", b"12345678")))


def credential_values(data):
    return {(label, match.group(0)) for label, pattern in CREDENTIAL_VALUES for match in pattern.finditer(data)
            if label == "private key" or not placeholder(match.group(0))}


def read_blobs(oids, contents):
    """{oid: bytes, or size when `contents` is false} for blobs in the notes clone, in one Git call."""
    if not oids:
        return {}
    result = subprocess.run(["git", "-C", str(NOTES), "cat-file", "--batch" if contents else "--batch-check"],
                            input="".join(f"{oid}\n" for oid in oids).encode(), capture_output=True,
                            timeout=GIT_TIMEOUT)
    if result.returncode != 0:
        raise SystemExit("notes-task: git cat-file failed; refusing to publish unchecked")
    found, out, at = {}, result.stdout, 0
    for oid in oids:
        end = out.index(b"\n", at)
        header, at = out[at:end].split(), end + 1
        if len(header) != 3 or header[1] != b"blob":
            raise SystemExit(f"notes-task: cannot read blob {oid}; refusing to publish unchecked")
        size = int(header[2])
        found[oid] = out[at:at + size] if contents else size
        if contents:
            at += size + 1
    return found


def publication_findings(revisions):
    """[(path, rule, short commit)] for likely credentials and raw dumps that any commit in `revisions` adds.

    Every commit is read, not only the final tree: a file added and later deleted still reaches origin.
    A `Publish-Allow: <path> -- <reason>` line in any of those commits' messages passes that one path."""
    messages = git("log", "--format=%B", *revisions, "--")
    allowed = set(PUBLISH_ALLOW.findall(messages))
    listed = git("log", "--no-merges", "--raw", "-z", "--no-renames", "--no-abbrev", "--format=%x01%h",
                 *revisions, "--", raw=True)
    changes, commit, tokens = [], "", iter(listed.split("\0"))
    for token in tokens:
        token = token.lstrip("\n")
        if token.startswith("\x01"):
            commit = token[1:]
        elif token.startswith(":"):
            _, mode, old, new, status = token.split()
            path = next(tokens)
            if status != "D" and mode != "160000" and path not in allowed:
                changes.append((path, commit, old, new))
    sizes = read_blobs(sorted({new for *_, new in changes}), contents=False)
    blobs = read_blobs(sorted(oid for oid, size in sizes.items() if size <= DUMP_BYTES), contents=True)
    values = {oid: credential_values(data) for oid, data in blobs.items()}
    before = read_blobs(sorted({old for _, _, old, new in changes if values.get(new) and old.strip("0")}),
                        contents=True)
    found = {}
    for path, commit, old, new in reversed(changes):  # oldest first, so a finding names where it came in
        name = path.rsplit("/", 1)[-1]
        rules = []
        if CREDENTIAL_NAME.fullmatch(name) and not TEMPLATE_NAME.fullmatch(name):
            rules.append("credential file name")
        if DUMP_NAME.fullmatch(name):
            rules.append("raw dump (capture or database file)")
        if sizes[new] > DUMP_BYTES:
            rules.append(f"raw dump (over {DUMP_BYTES >> 20} MiB)")
        fresh = values.get(new, set())
        if fresh and old in before:
            fresh = fresh - credential_values(before[old])
        rules += sorted({label for label, _ in fresh})
        for rule in rules:
            found.setdefault((path, rule), commit)
    return [(path, rule, commit) for (path, rule), commit in found.items()]


def require_publishable(branch):
    """Stop before main moves or anything is pushed. Local main counts: the sync pushes it too."""
    unpushed = git("log", "--format=%H %s", branch, "main", "--not", "origin/main", "--")
    checkpoints = [line.split(" ", 1)[0] for line in unpushed.splitlines() if line.split(" ", 1)[1:] == [CHECKPOINT]]
    if checkpoints:
        oldest = checkpoints[-1][:12]
        raise SystemExit(
            f"notes-task: nothing was published. {oldest} (on {branch}, or unpushed on main) is a park checkpoint: "
            "cleanup committed whatever was uncommitted in the worktree, including files nobody chose to publish.\n"
            f"In the task worktree, run `git reset --mixed {oldest}^`. That keeps every file and leaves the "
            "checkpoint's files, and anything committed after it, uncommitted. Commit the paths you mean to publish, "
            "move the rest to ignored tmp/ or delete them, and publish again. If the commit is on main and not on "
            "your branch, leave it for its owner.")
    found = publication_findings([branch, "main", "--not", "origin/main"])
    if not found:
        return
    listed = "\n".join(f"  {path}\n    {rule}, added in {commit}" for path, rule, commit in found)
    raise SystemExit(
        f"notes-task: nothing was published. These commits (on {branch}, or unpushed on main) would put a likely "
        f"credential or a raw dump into notes history, which keeps it after a later delete:\n{listed}\n"
        "If it should not be published: a commit that deletes it is not enough. Rewrite the unpushed commits so "
        "none contains it (for example `git reset --soft origin/main`, `git restore --staged <path>`, commit "
        "again), keep the file in ignored tmp/ if you need it, and publish again. If a credential is real, tell "
        "the operator so it can be rotated.\n"
        "If it is meant to be published (a synthetic fixture, say), read the file, then record why, once per path, "
        "and publish again:\n"
        "  git commit --allow-empty -m 'chore: allow a file in publication' "
        "-m 'Publish-Allow: <path> -- <why it is safe>'")


def require_integration_checkout_at_rest():
    """Refuse unless the integration clone is on main with no local changes and no merge or rebase under way.

    The caller holds fetch_lock: a syncdots notes pull moves the index before HEAD and rebases on a detached
    HEAD, so checked outside the lock, its half-done state reads as local changes or a rebase in progress."""
    if git("symbolic-ref", "--short", "HEAD") != "main":
        raise SystemExit("notes-task: integration checkout is not on main; leave it for the owner")
    status_args = ["status", "--porcelain", "--untracked-files=all"] if NOTES == AGENT_NOTES else [
        "status", "--porcelain", "--untracked-files=no"]
    if git(*status_args):
        scope = "agent integration" if NOTES == AGENT_NOTES else "canonical notes"
        raise SystemExit(f"notes-task: {scope} main has local changes; leave them and retry later")
    for marker in ("MERGE_HEAD", "rebase-merge", "rebase-apply"):
        if Path(git("rev-parse", "--path-format=absolute", "--git-path", marker)).exists():
            raise SystemExit(f"notes-task: integration checkout has {marker} in progress; leave it for the owner")


OUTPUT_CHECK = "agents/skills/agent-orchestrator/scripts/check-output-paths"


def dispatch_parent(task_id):
    """The parent akagent records for a dispatched task; None for a primary or operator session.

    An unreadable task also gives None: a publisher need not have an akagent task.
    """
    detail = akagent_json("task", "inspect", task_id)
    record = detail.get("task") if isinstance(detail, dict) else None
    metadata = record.get("metadata") if isinstance(record, dict) else None
    for key, value in (metadata or {}).items():
        # A remote child's task names its parent under its own key, which no watcher or check-in reads.
        if key.startswith(("supervision.", "remote-parent.")):
            try:
                parent = json.loads(value).get("parent_task")
            except (json.JSONDecodeError, AttributeError, TypeError):
                continue
            if parent:
                return parent
    return None


def dispatched_publisher(task_id):
    """The dispatched task whose outputs bound this publication, and its parent; (None, None) when not dispatched.

    The published ID comes first. The publisher's own task covers a child that opens a second notes task ID.
    """
    for candidate in (task_id, os.environ.get("AKAGENT_TASK_ID")):
        parent = candidate and dispatch_parent(candidate)
        if parent:
            return candidate, parent
    return None, None


def has_dispatch_directory(task_id, branch):
    for revision in (branch, "origin/main"):
        for name in git("ls-tree", "-r", "-z", "--name-only", revision, "--", "dated").split("\0"):
            parts = PurePosixPath(name).parts
            if len(parts) >= 7 and parts[3] == "dispatches" and parts[5] == task_id:
                return True
    return False


def committed_paths(branch):
    """Every path that a commit of `branch` on neither main changes, including one a later commit puts back.

    A merge lists only what its resolution made different from every parent, not what it brought in."""
    listed = git("log", "-c", "--name-only", "--no-renames", "-z", "--format=", branch,
                 "--not", "origin/main", "main", "--", raw=True, errors="surrogateescape")
    return {name.lstrip("\n") for name in listed.split("\0")} - {""}


def assigned_output(name, task_id):
    """check-output-paths' own rule: under dated/<yyyy>/<mm>/dispatches/<host>/<task>/."""
    parts = PurePosixPath(name).parts
    return len(parts) >= 7 and parts[0] == "dated" and parts[3] == "dispatches" and parts[5] == task_id


def require_assigned_outputs(branch, path, publisher, allowed):
    """Run the output check for a dispatched task, so that a hold stops publication however the caller chains it."""
    task_id, parent = publisher
    if not parent or not has_dispatch_directory(task_id, branch):
        return
    # The newer of the two fork points, so commits that are on either main are not counted as this task's.
    remote, local = (git("merge-base", branch, ref) for ref in ("origin/main", "main"))
    base = local if is_ancestor(remote, local) else remote
    command = [sys.executable, "-I", str(NOTES / OUTPUT_CHECK), "--task", task_id, "--base", base, "--format", "json"]
    for allowed_path in allowed:
        command += ["--allow-path", allowed_path]
    result = subprocess.run(command, cwd=path, capture_output=True, text=True, timeout=GIT_TIMEOUT)
    try:
        report = json.loads(result.stdout)
    except json.JSONDecodeError:
        report = {}
    held = report.get("unassigned_paths") or []
    if result.returncode != 0 and (result.returncode != 1 or not held):
        raise SystemExit(f"notes-task: nothing was published. check-output-paths could not check {task_id}: "
                         f"{report.get('error') or result.stderr.strip()}")
    # It compares only the two ends, and history also keeps what a commit in between changed.
    earlier = sorted(name for name in committed_paths(branch) - set(allowed) - set(held)
                     if not assigned_output(name, task_id))
    held = [*held, *earlier]
    if not held:
        return
    listed = "".join(f"\n  {name}" for name in held)
    raise SystemExit(
        f"notes-task: nothing was published. check-output-paths holds these paths, which are outside {task_id}'s "
        f"dispatch directory:{listed}\n"
        "Every commit counts: one that undoes an earlier change does not take it out of history.\n"
        "If your assignment explicitly authorizes a path, publish again with --allow-path <path>, once per exact "
        f"path. Otherwise keep the commits, publish nothing and ask your launcher ({parent}).")


def cmd_publish_locked(branch, path, no_prune=False, descriptor=None, publisher=(None, None),
                       allowed=()):
    if not ref_exists(f"refs/heads/{branch}"):
        raise SystemExit(f"notes-task: expected task branch {branch} does not exist; refusing to publish")
    if not clean(path):
        raise SystemExit(f"notes-task: {path} has uncommitted changes; commit owned paths first")
    record_holder(descriptor, "integrate")
    with retirement_lock(phase="publish"):
        require_task_worktree(path.name, path, branch)
        with fetch_lock("publish"):
            require_integration_checkout_at_rest()
            require_publishable(branch)
            nothing_to_publish = published(branch)
            if not nothing_to_publish:
                require_assigned_outputs(branch, path, publisher, allowed)
                integrate_linear(branch, path)

    # Read now: the sync's prune deletes a published, unowned branch and its config.
    restored = git("config", "--get", f"branch.{branch}.notesTaskParked", check=False)
    # Publish syncs only the owning notes clone; dots, skill links and warmup wait for `syncdots`.
    sync_env = {**os.environ, "NOTES_REPO": str(NOTES), "DOTS_SYNC_NOTES_ONLY": "1"}
    sync_command = [SYNCDOTS, "--quiet"]
    if no_prune:
        sync_command.append("--no-prune")
    if NOTES != AGENT_NOTES:
        # Incoming guidance changes reach this checkout here, so a later syncdots would not see them.
        sync_env["DOTS_SYNC_GUIDANCE_MARKER"] = "1"
    else:
        sync_env.pop("DOTS_SYNC_GUIDANCE_MARKER", None)
    record_holder(descriptor, "sync")
    try:
        result = subprocess.run(sync_command, env=sync_env, timeout=SYNC_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"notes-task: syncdots exceeded {SYNC_TIMEOUT:g}s and was stopped; integration checkout keeps the local fast-forward for retry")
    if result.returncode != 0:
        raise SystemExit("notes-task: syncdots failed; integration checkout keeps the local fast-forward for retry")
    if not published(branch):
        raise SystemExit(f"notes-task: {branch} is still not on origin/main after sync")
    if restored and not nothing_to_publish:
        drop_parked_ref(path.name, branch, restored)
    tip = git('rev-parse', '--short', 'origin/main')
    if nothing_to_publish:
        print(f"notes-task: {branch} has no commits of its own beyond origin/main at {tip}; nothing to publish")
    else:
        print(f"notes-task: published {branch} at {tip}")


def drop_parked_ref(name, branch, tip):
    """Remove origin's parked ref once the work restored from it is published, unless it has moved since."""
    ref = PARKED + name
    try:
        if remote_parked_tip(name) == tip:
            git("push", "--quiet", f"--force-with-lease={ref}:{tip}", "origin", f":{ref}")
        git("config", "--unset", f"branch.{branch}.notesTaskParked", check=False)
    except SystemExit as error:
        print(f"notes-task: published, but origin's {ref} could not be removed: {error}", file=sys.stderr)


def primary_clone_hold(repo):
    """Why `repo` must not be fast-forwarded as it stands, or None."""
    if git("symbolic-ref", "--quiet", "--short", "HEAD", cwd=repo, check=False) != "main":
        return "it is not on main"
    for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG", "rebase-merge", "rebase-apply",
                   "index.lock"):
        if Path(git("rev-parse", "--path-format=absolute", "--git-path", marker, cwd=repo)).exists():
            return f"{marker} is present, so another operation may be under way"
    if git("--no-optional-locks", "status", "--porcelain", "--untracked-files=no", cwd=repo):
        return "it has local changes"
    return None


def announce_guidance(repo, old, new):
    """Do for a fast-forward what syncdots does for the ones it makes, since a later sync sees no movement:
    mark changed guidance and render it. Returns why that failed, or None."""
    dots = Path(__file__).resolve().parents[1]
    state = PUBLISH_LOCK.parent.parent / "dots-sync"
    env = {**os.environ, "DOTS_REPO": str(dots), "NOTES_REPO": str(repo), "DOTS_SETUP_ENV_ONLY": "1"}
    commands = [[sys.executable, str(dots / "bin/dots-guidance-marker.py"), str(repo), old, new, str(state)]]
    # As in syncdots, only the canonical clone may write HOME's rendered guidance.
    if repo == (HOME / "dev/repos/notes").resolve():
        commands.insert(0, ["bash", "-c", 'source "$DOTS_REPO/setup/util.sh" && python3 '
                            '"$DOTS_REPO/bin/render-agent-guidance.py" --notes "$NOTES_REPO" --class "$MACHINE_CLASS"'])
    failure = None
    for command in commands:
        result = subprocess.run(command, env=env, text=True, capture_output=True, timeout=GIT_TIMEOUT)
        if result.returncode != 0:
            failure = (result.stderr.strip().splitlines() or [f"exit {result.returncode}"])[-1]
    return failure


def refresh_primary_clone(repo):
    """Fast-forward the clone that skills and scripts are read from, after a publication through another one.

    Best effort: it waits for fetch.lock only as long as another command's fetch takes (REFRESH_WAIT), never
    does more than a fast-forward, and nothing here changes the publication's result. Prints one line either way."""
    if not (repo / ".git").exists():
        return
    note, warning = None, None
    try:
        try:
            descriptor = publisher_lock(FETCH_LOCK, REFRESH_WAIT, "publish-refresh")
        except SystemExit:
            note = f"fetch.lock is held ({describe_holder(FETCH_LOCK)})"
        else:
            try:
                note = primary_clone_hold(repo)
                if note is None:
                    git("fetch", "--quiet", "origin", cwd=repo, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
                    # Again: nothing keeps someone from using the clone while the network is slow.
                    note = primary_clone_hold(repo)
                if note is None and not is_ancestor("HEAD", "origin/main", cwd=repo):
                    note = "it has commits that origin/main does not"
                if note is None:
                    old = git("rev-parse", "HEAD", cwd=repo)
                    git("merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", "--quiet", "origin/main",
                        cwd=repo)
                    new = git("rev-parse", "HEAD", cwd=repo)
                    if new != old:
                        warning = announce_guidance(repo, old, new)
            finally:
                release_publisher_lock(descriptor)
    except (Exception, SystemExit) as error:
        note = str(error).removeprefix("notes-task: ")
    try:
        tip = git("rev-parse", "--short", "HEAD", cwd=repo)
    except (Exception, SystemExit):
        tip = "an unknown commit"
    line, reason = f"notes-task: primary notes clone {repo} is at {tip}", None
    if note is not None:
        line, reason = f"notes-task: primary notes clone {repo} left at {tip}", note
    elif warning is not None:
        line, reason = line + ", but its guidance notice or render failed", warning
    if reason is not None:
        line += f": {' '.join(reason.split())}; run `syncdots --quiet`"
    print(line, file=sys.stderr)  # stdout stays the publication's own result


def cmd_publish(args):
    global NOTES
    primary = NOTES
    branch, path = f"docs/{args.task_id}", ROOT / args.task_id
    require_task_worktree(args.task_id, path, branch)
    NOTES = repository_for_worktree(path)
    if args.no_prune:
        support = subprocess.run([SYNCDOTS, "--help"], capture_output=True, text=True)
        if support.returncode != 0 or "--no-prune" not in support.stdout:
            raise SystemExit("notes-task: syncdots does not advertise --no-prune; refusing before integration. "
                             "Use a matching verified syncdots implementation.")
    publisher = dispatched_publisher(args.task_id)
    descriptor = publisher_lock(wait=LOCK_WAIT, phase="publish")
    try:
        require_task_worktree(args.task_id, path, branch)
        ensure_post_buffer()
        cmd_publish_locked(branch, path, no_prune=args.no_prune, descriptor=descriptor,
                           publisher=publisher, allowed=args.allow_path)
    finally:
        release_publisher_lock(descriptor)
    if NOTES != primary:  # a publication through the primary clone has already synced it
        sys.stdout.flush()  # a caller that times out during the refresh still gets the publication's result
        refresh_primary_clone(primary)


POST_BUFFER = 50 * 1024 * 1024


def ensure_post_buffer():
    """Let the publication's push of more than git's default 1 MiB through.

    Above http.postBuffer git sends the request chunked, which GitHub answered with HTTP 401. Kept in the clone's
    own config, so the sync that pushes, and a later retry, see it; a value already set there is left alone."""
    if not git("config", "--local", "--get", "http.postBuffer", check=False):
        git("config", "--local", "http.postBuffer", str(POST_BUFFER), check=False)


ARCHIVE_MAX_BYTES = int(os.environ.get("NOTES_TASK_ARCHIVE_MAX_BYTES", str(1 << 30)))


def archive_manifest(root, rel, budget=None):
    """{relative path: ("file", size, blob) | ("link", target) | ("dir",) | ("socket",) | ("fifo",)}
    for one ignored entry, without following links.

    Entries are classified with lstat before any open. FIFOs and sockets nobody accepts on are
    recorded but never opened or copied; a socket that may be live, and any other special file,
    refuses the archive. `budget` (a one-item list of remaining bytes) is charged from sizes
    before any content is hashed.
    """
    found = {}
    stack = [rel]
    while stack:
        key = stack.pop()
        try:
            mode = (root / key).lstat().st_mode
        except OSError:
            raise SystemExit(f"notes-task: ignored path {key} vanished or is unreadable before archiving; keeping the checkout")
        if stat.S_ISLNK(mode):
            found[key] = ("link", os.readlink(root / key))
        elif stat.S_ISDIR(mode):
            found[key] = ("dir",)
            try:
                stack.extend(f"{key}/{name}" for name in os.listdir(root / key))
            except OSError:
                raise SystemExit(f"notes-task: cannot list {key}; keeping the checkout")
        elif stat.S_ISREG(mode):
            size = (root / key).lstat().st_size
            if budget is not None:
                budget[0] -= size
                if budget[0] < 0:
                    raise SystemExit(f"notes-task: ignored files exceed the {ARCHIVE_MAX_BYTES} byte archive cap; keeping the checkout")
            found[key] = ("file", size, blob_id(root / key))
        elif stat.S_ISFIFO(mode):
            found[key] = ("fifo",)
        elif stat.S_ISSOCK(mode):
            if socket_may_be_live(root / key):
                raise SystemExit(f"notes-task: ignored path {key} is a socket that may be live; keeping the checkout")
            found[key] = ("socket",)
        else:
            raise SystemExit(f"notes-task: ignored path {key} is a special file; keeping the checkout")
    return found


SKIPPED_KINDS = {"fifo", "socket"}


def socket_may_be_live(path):
    """False only when a connect proves nothing accepts on `path`; every other outcome holds."""
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous = os.open(".", os.O_RDONLY)
    try:
        probe.settimeout(1)
        os.chdir(path.parent)  # a relative name stays within the AF_UNIX path length limit
        probe.connect(path.name)
    except ConnectionRefusedError:
        return False
    except OSError:
        return True
    finally:
        os.fchdir(previous)
        os.close(previous)
        probe.close()
    return True


def ignored_paths(path):
    return git("ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z",
               cwd=path, raw=True).split("\0")


def archive_plan(path):
    listed = [rel.rstrip("/") for rel in ignored_paths(path) if rel]
    # Git can list an ignored directory and also paths inside it; the directory already covers those.
    names = set(listed)
    ignored = [rel for rel in listed if not any(str(parent) in names for parent in PurePosixPath(rel).parents)]
    expected, budget = {}, [ARCHIVE_MAX_BYTES]
    for rel in ignored:
        expected.update(archive_manifest(path, rel, budget))
    total = sum(item[1] for item in expected.values() if item[0] == "file")
    if total > ARCHIVE_MAX_BYTES:
        raise SystemExit(f"notes-task: ignored files in {path.name} total {total} bytes, over the "
                         f"{ARCHIVE_MAX_BYTES} byte archive cap; keeping the checkout")
    return ignored, expected


def remove_partial_archive(dest):
    """Remove the directory a failed archive_ignored call created."""
    try:
        for directory, _, _ in os.walk(dest):
            os.chmod(directory, 0o700)  # copied directory modes may forbid removal
        shutil.rmtree(dest)
    except OSError as error:
        print(f"notes-task: could not remove partial archive {dest}: {error}", file=sys.stderr)


def archive_ignored(path):
    """Archive and verify ignored task evidence in a fresh tmp directory."""
    ignored, expected = archive_plan(path)
    if not ignored:
        return None
    parent = NOTES / "tmp" / path.name
    parent.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    for n in range(1000):
        dest = parent / f"{stamp}-{n}"
        try:
            dest.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise SystemExit(f"notes-task: no unused archive directory under {parent}; keeping the checkout")
    try:
        skipped = {rel: item[0] for rel, item in expected.items() if item[0] in SKIPPED_KINDS}
        special = {str(path / rel) for rel in skipped}

        def skip_special(directory, names):
            return {name for name in names if os.path.join(directory, name) in special}

        for rel in ignored:
            if rel in skipped:
                continue
            source, target = path / rel, dest / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                if expected[rel][0] == "dir":
                    shutil.copytree(source, target, symlinks=True, ignore=skip_special)
                else:
                    shutil.copy2(source, target, follow_symlinks=False)
            except (OSError, shutil.Error) as error:
                raise SystemExit(f"notes-task: could not archive {rel} to {dest}: {error}; keeping the checkout")
        actual = {}
        for rel in ignored:
            if rel not in skipped:
                actual.update(archive_manifest(dest, rel))
        copied = {rel: item for rel, item in expected.items() if rel not in skipped}
        if actual != copied or archive_plan(path) != (ignored, expected):
            raise SystemExit(f"notes-task: archive at {dest} does not match {path}; keeping the checkout")
        if skipped:
            # Beside the archive, so it cannot collide with an archived name.
            record = dest.with_name(f"{dest.name}.skipped.txt")
            record.write_text("".join(f"{kind}\t{rel}\n" for rel, kind in sorted(skipped.items())))
            print(f"notes-task: {path.name}: skipped {len(skipped)} socket or FIFO path(s), recorded in {record}",
                  file=sys.stderr)
    except BaseException:
        remove_partial_archive(dest)
        raise
    # The source travels with the recovery checkout, including writes after verification.
    return dest


OS_CRUFT = {".DS_Store"}


def blob_id(path):
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        data = os.fsencode(os.readlink(path))
        return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    digest = hashlib.sha1(b"blob %d\0" % info.st_size)
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def leftovers(path, accepts):
    """Files other than OS cruft and the .git pointer that `accepts(rel, blob)` rejects."""
    def unreadable(error):
        raise error

    rejected = []
    if path.is_symlink() or not path.is_dir():
        return [path]
    for directory, dirs, files in os.walk(path, onerror=unreadable):
        for name in [*dirs, *files]:
            file = Path(directory) / name
            rel = file.relative_to(path).as_posix()
            if name in OS_CRUFT or (rel == ".git" and file.is_file() and not file.is_symlink()):
                continue
            if not file.is_symlink() and name in dirs and rel != ".git":
                continue
            if not (file.is_file() or file.is_symlink()) or not accepts(rel, blob_id(file)):
                rejected.append(file)
    return rejected


@dataclass(frozen=True)
class RemovalCandidate:
    kind: str
    path: Optional[Path] = None  # not Path | None: macOS system python3 is 3.9
    branch: str = ""
    tip: str = ""


def removal_hold(candidate, *, owned=None, allow_dirty=False):
    """Re-evaluate the candidate without resolving its branch to a new tip."""
    if owned is None:
        owned = strict_ownership()
    path, branch, tip = candidate.path, candidate.branch, candidate.tip
    if str(path) in owned.paths or branch in owned.branches:
        return "owned by a live task"
    if any(pane == path or path in pane.parents for pane in owned.panes):
        return "a tmux pane is inside it"
    if hold := owned.task_hold(path.name):
        return hold
    if path.is_symlink():
        return "checkout path became a symlink"
    if branch:
        ref = f"refs/heads/{branch}"
        if git("symbolic-ref", "--quiet", ref, check=False):
            return "branch is a symbolic ref"
        if git("rev-parse", "--verify", "--quiet", ref, check=False) != tip:
            return "branch tip changed"
        matching = [entry for entry in worktrees() if entry.get("branch") == ref
                    or Path(entry["worktree"]).resolve() == path]
        if not path.is_dir() or len(matching) != 1 or matching[0].get("branch") != ref or \
                matching[0].get("HEAD") != tip or "locked" in matching[0] or \
                Path(matching[0]["worktree"]).resolve() != path:
            return "worktree registration changed or is locked"
        if split_index(path):
            return "split index: previews would modify shared index metadata"
        if hidden_index_entries(path):
            return "index flags hide working-tree changes"
        if not allow_dirty and not clean(path):
            return "has uncommitted changes"
        if candidate.kind != "park":
            if not published_tip(tip) and not held_by_origin(branch, tip):
                return "has unpublished commits"
            unbegun = str(path) in owned.unbegun_paths or branch in owned.unbegun_branches
            if unbegun and opened_at(path) == tip:
                return "opened, nothing committed yet, and its task has not begun"
    elif path not in orphans():
        return "orphan registration changed"
    if over_budget():
        return "prune time budget exhausted"
    return None


def require_removable(candidate, **kwargs):
    if reason := removal_hold(candidate, **kwargs):
        raise SystemExit(f"notes-task: keeping {candidate.path or candidate.branch}: {reason}")


def require_matching_leftovers(candidate, accepts, basis):
    rejected = leftovers(candidate.path, accepts)
    if rejected:
        raise SystemExit(f"{rejected[0].relative_to(candidate.path)} is not on {basis}")


def recovery_destination(path):
    root = ROOT / ".notes-task-retired"
    if root.is_symlink() or (root.exists() and not root.is_dir()):
        raise SystemExit(f"notes-task: unexpected recovery directory {root}")
    root.mkdir(mode=0o700, exist_ok=True)
    return Path(tempfile.mkdtemp(dir=root)) / path.name


def remove_checkout(candidate):
    """Move the original directory intact, and say where. Late writers keep their original inodes."""
    require_removable(candidate)
    path = candidate.path
    if candidate.kind == "orphan":
        blobs = published_blobs()
        require_matching_leftovers(candidate, lambda rel, blob: blob in blobs, "origin/main")
        saved = recovery_destination(path)
        path.rename(saved)
        print(f"notes-task: recovery checkout {saved}", file=sys.stderr)
        return None, saved
    evidence = None if finished_task(path.name, strict_ownership()) else archive_ignored(path)
    require_removable(candidate)
    saved = recovery_destination(path)
    git("worktree", "move", str(path), str(saved))
    print(f"notes-task: recovery checkout {saved}", file=sys.stderr)
    return evidence, saved


def orphans():
    """Directories under ROOT that no configured notes clone registers as a worktree."""
    registered = set()
    original = NOTES
    try:
        for repo in configured_repos():
            globals()["NOTES"] = repo
            registered.update(Path(e["worktree"]).resolve() for e in worktrees())
    finally:
        globals()["NOTES"] = original
    found = []
    for path in sorted(ROOT.iterdir()) if ROOT.is_dir() else []:
        if path.name in (".notes-task-retired", EXPIRING) or path.is_symlink() or not path.is_dir() or path.resolve() in registered:
            continue
        pointer = path / ".git"
        if pointer.is_dir() or pointer.is_symlink():
            continue  # a standalone repository, not a worktree leftover
        if pointer.is_file():
            text = pointer.read_text(errors="replace").strip()
            if not text.startswith("gitdir:"):
                continue  # unfamiliar pointer: no positive evidence of an abandoned checkout
            target = Path(text.removeprefix("gitdir:").strip())
            if not target.is_absolute():
                target = path / target  # Git may write a relative pointer
            if target.exists():
                continue  # registered by a clone this tool does not manage
        found.append(path.resolve())
    return found


def published_blobs():
    """Objects reachable from either configured clone's local origin/main (they share one remote)."""
    found = set()
    for repo in {NOTES, AGENT_NOTES}:
        if repo.is_dir() and ref_exists_in(repo, "refs/remotes/origin/main"):
            found.update(line.split(" ", 1)[0] for line in git("rev-list", "--objects", "origin/main", cwd=repo).splitlines())
    return found


def ref_exists_in(repo, ref):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", ref],
                          capture_output=True).returncode == 0


def checkpoint_dirty(path, reason):
    """Prepare the commit under Git's index lock. Leave the live index intact on failure."""
    index = Path(git("rev-parse", "--path-format=absolute", "--git-path", "index", cwd=path))
    lock = index.with_name(index.name + ".lock")
    try:
        output = lock.open("xb")
    except FileExistsError:
        raise SystemExit(f"notes-task: {index} is locked; keeping the checkout")
    installed = False
    try:
        with output, index.open("rb") as source:
            shutil.copyfileobj(source, output)
        env = {**os.environ, "GIT_INDEX_FILE": str(lock)}
        staged = git("write-tree", cwd=path, env=env)
        if staged != git("rev-parse", "HEAD^{tree}", cwd=path):
            # The working-tree checkpoint may contain different bytes at the same path.
            git("update-ref", f"refs/notes-task/index/{path.name}/{staged}", staged, cwd=path)
        git("add", "--all", cwd=path, env=env)
        try:
            git("commit", "--quiet", "--allow-empty", "-m", CHECKPOINT,
                "-m", f"Historical checkpoint. Reason: {reason}", cwd=path, env=env)
        except SystemExit as error:
            raise SystemExit(f"notes-task: checkpoint commit failed; original index preserved: {error}")
        os.replace(lock, index)
        installed = True
    finally:
        # On successful replacement the path is free for another Git writer.
        if not installed:
            lock.unlink(missing_ok=True)


def push_parked(name, branch, tip):
    """Put `tip` on origin as this task's parked ref, and read it back before anything local goes."""
    ref = PARKED + name
    theirs = remote_parked_tip(name)
    if theirs == tip:
        return
    if theirs:
        fetch_object(ref)
        restored = git("config", "--get", f"branch.{branch}.notesTaskParked", check=False)
        if theirs != restored and not is_ancestor(theirs, tip) and not published_tip(theirs):
            raise SystemExit(f"notes-task: origin's {ref} holds other unpublished work ({theirs}); "
                             "refusing to replace it, nothing was removed")
    try:
        git("push", "--quiet", f"--force-with-lease={ref}:{theirs}", "origin", f"{tip}:{ref}")
    except SystemExit as error:
        raise SystemExit(f"notes-task: could not push {branch} to origin's {ref}; nothing was removed: {error}")
    if remote_parked_tip(name) != tip:
        raise SystemExit(f"notes-task: origin does not hold {ref} at {tip} after the push; nothing was removed")


def free_parked(saved, branch, tip):
    """Delete the checkout park just retired, then its branch. Returns why they stay, for prune to finish later."""
    saved = saved.resolve()
    try:
        entry = next(e for e in worktrees() if Path(e["worktree"]) == saved)
        reclaim_checkout(saved, entry, strict_ownership(), dry_run=False)
        delete_ref(f"refs/heads/{branch}", tip)
    except (Hold, SystemExit, OSError, StopIteration, subprocess.SubprocessError) as error:
        return str(error) or "its retired checkout is not registered"
    return None


def park_worktree(path, reason, *, legacy_branch=None, checkpoint=False, dry_run=False):
    """Move an unowned worktree's work to origin and off this machine. Returns the report and whether it was dirty.

    The branch is pushed as refs/notes-task/parked/<name> and read back first; `open` restores it from there.
    """
    name = path.name
    legacy = legacy_branch is not None
    entry = next((e for e in worktrees() if Path(e["worktree"]).resolve() == path), {})
    branch = entry.get("branch", "").removeprefix("refs/heads/")
    if legacy:
        if not branch or branch.startswith("docs/") or branch != legacy_branch:
            raise SystemExit(f"notes-task: {path} does not match the requested legacy branch")
        if path == NOTES or not (path / ".git").is_file() or "locked" in entry:
            raise SystemExit(f"notes-task: {path} is not an unlocked linked worktree")
        if checkpoint:
            raise SystemExit("notes-task: --legacy-branch requires a clean checkout; no checkpoint allowed")
    elif not branch.startswith("docs/"):
        raise SystemExit(f"notes-task: {path} is not on a docs/* branch; refusing to park")
    require_removable(RemovalCandidate("park", path, branch, entry["HEAD"]), allow_dirty=True)
    dirty = not clean(path)
    if dirty and not checkpoint:
        raise SystemExit(f"notes-task: {path} has uncommitted changes; pass --checkpoint-dirty to commit them "
                         "to its branch before parking")
    local = PARKED + name
    existing = git("rev-parse", "--verify", "--quiet", local, check=False)
    planned = {"name": name, "path": str(path), "branch": branch, "ref": local,
               "head": entry["HEAD"], "checkpoint": None,
               "evidence": None, "reason": reason}
    if existing and (dirty or existing != planned["head"]):
        raise SystemExit(f"notes-task: {local} already pins {existing}; refusing to overwrite")
    if dry_run:
        archive_plan(path)
        return planned, dirty
    if dirty:
        checkpoint_dirty(path, reason)
        if not clean(path):
            raise SystemExit(f"notes-task: {path} is still dirty after checkpoint; preserving it")
        planned["checkpoint"] = planned["head"] = git("rev-parse", "HEAD", cwd=path)
    tip = planned["head"]
    if git("rev-parse", f"refs/heads/{branch}") != tip:
        raise SystemExit(f"notes-task: {branch} does not match {path} HEAD; refusing to park")
    candidate = RemovalCandidate("park", path, branch, tip)
    require_removable(candidate)
    push_parked(name, branch, tip)
    REMOTE_PARKED.setdefault(str(NOTES), {})[name] = tip
    evidence, saved = remove_checkout(candidate)
    planned["evidence"] = str(evidence) if evidence else None
    if legacy:
        planned["kept_locally"] = f"branch {branch} and its recovery checkout"
    else:
        kept = free_parked(saved, branch, tip)
        if kept:
            planned["kept_locally"] = f"{kept}; prune removes it once that clears"
        elif existing == tip:
            delete_ref(local, tip)
    return planned, dirty


def cmd_park(args):
    global NOTES
    reason = " ".join(args.reason.split())
    if not reason:
        raise SystemExit("notes-task: park requires a non-empty --reason")
    path = ROOT / args.name
    if path.parent != ROOT or path.is_symlink() or not path.is_dir():
        raise SystemExit(f"notes-task: {path} is not a notes task worktree")
    NOTES = repository_for_worktree(path)
    clear_git_overrides()
    # No wait: the caller holds retirement.lock, which a running publish may be waiting for.
    descriptor = None if args.dry_run else publisher_lock(phase="park")
    try:
        planned, dirty = park_worktree(path, reason, legacy_branch=args.legacy_branch,
                                       checkpoint=args.checkpoint_dirty, dry_run=args.dry_run)
        print(json.dumps({"would_park": planned, "dirty": dirty} if args.dry_run else {"parked": planned}))
        return 0
    finally:
        if descriptor is not None:
            release_publisher_lock(descriptor)


def park_abandoned(candidate, dry_run):
    """A dirty worktree with no live owner: park it once its files have settled.

    Returns why it is held, or None when it was parked (or would be); raises when parking failed.
    """
    path = candidate.path
    if any(Path(git("rev-parse", "--path-format=absolute", "--git-path", marker, cwd=path)).exists()
           for marker in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD")):
        return "uncommitted changes and a merge, cherry-pick or revert in progress; finish or abort it"
    if scan_recent(path, time.time() - DIRTY_GRACE_HOURS * 3600, ignore=str(path / ".git")):
        return f"uncommitted changes and no live owner; parked to origin once unchanged for {DIRTY_GRACE_HOURS:g}h"
    if dry_run:
        print(f"would park worktree {path.name} ({candidate.branch}): uncommitted changes and no live owner")
        return None
    planned, _ = park_worktree(path, "notes-task prune: uncommitted changes and no live owner", checkpoint=True)
    print(f"park worktree {path.name} ({candidate.branch}) at {planned['head']}")
    return None


def preview_checkout(candidate, *, repo, deadline, owned, parked):
    """Read-only worker. Use the parent's clone, ownership snapshot, parked refs and absolute deadline."""
    global NOTES, PRUNE_DEADLINE
    NOTES, PRUNE_DEADLINE = repo, deadline
    REMOTE_PARKED[str(repo)] = parked
    if over_budget():
        return candidate, "prune time budget exhausted", None
    try:
        reason = removal_hold(candidate, owned=owned)
        if not reason and not finished_task(candidate.path.name, owned):
            archive_plan(candidate.path)
        return candidate, reason, None
    except (SystemExit, OSError) as error:
        return candidate, None, str(error)


def prune_checkouts(candidates, owned, dry_run):
    if dry_run and candidates:
        # Socket probes temporarily change cwd, so isolate previews in processes, not threads.
        # Keep output in Git's order. A hard stop tears down the pool with the context.
        preview = partial(preview_checkout, repo=NOTES, deadline=PRUNE_DEADLINE, owned=owned,
                          parked=REMOTE_PARKED.get(str(NOTES), {}))
        with get_context("spawn").Pool(min(6, len(candidates))) as pool:
            yield from pool.imap(preview, candidates)
        return

    # Mutations stay serial, with fresh checks around the evidence archive.
    for candidate in candidates:
        if over_budget():
            yield candidate, "prune time budget exhausted", None
            continue
        reason = removal_hold(candidate, owned=owned)
        if reason:
            yield candidate, reason, None
            continue
        try:
            remove_checkout(candidate)
            yield candidate, None, None
        except (SystemExit, OSError) as error:
            yield candidate, None, str(error)


def prune_repo(args, owned, stats):
    """Prune one notes clone (the global NOTES).

    Returns whether an item could not be handled, and the branches of the worktrees it retired (or would).
    """
    verb = "would retire" if args.dry_run else "retire"
    failed, retiring = False, set()
    if not args.dry_run:
        with fetch_lock("prune", cleanup_fetch_wait()):
            git("fetch", "--quiet", "origin")
    remote_parked_refs()
    candidates = []
    for entry in worktrees():
        path = Path(entry["worktree"]).resolve()
        branch = entry.get("branch", "").removeprefix("refs/heads/")
        if path.parent == ROOT and branch.startswith("docs/"):
            candidates.append(RemovalCandidate("prune", path, branch, entry.get("HEAD", "")))
    for candidate, reason, error in prune_checkouts(candidates, owned, args.dry_run):
        stats["worktrees_seen"] += 1
        name = candidate.path.name
        if reason == "has uncommitted changes":
            try:
                reason = park_abandoned(candidate, args.dry_run)
            except (SystemExit, OSError) as failure:
                print(f"keep dirty {name}: {failure}", file=sys.stderr)
                stats["failed"] += 1
                failed = True
                continue
            if reason is None:
                stats["parked"] += 1
                continue
            print(f"keep dirty {name}: {reason}", file=sys.stderr)
            reason = "has uncommitted changes"
        elif reason == TASK_UNREADABLE:
            print(f"keep {name}: {reason}", file=sys.stderr)
        elif reason and not reason.startswith(("owned by a live task", "prune time budget", "split index")):
            try:
                if not clean(candidate.path):
                    print(f"keep dirty {name}: {reason}", file=sys.stderr)
            except (SystemExit, OSError):
                pass  # unreadable: the reason already says why it stays
        if reason:
            stats["kept"][reason] += 1
            if reason == "prune time budget exhausted":
                stats["budget"] = True
            if args.verbose:
                print(f"keep {name}: {reason}")
        elif error is not None:
            print(f"keep {name}: {error}", file=sys.stderr)
            stats["failed"] += 1
            failed = True
        else:
            print(f"{verb} worktree {name} ({candidate.branch})")
            stats["worktrees"] += 1
            retiring.add(candidate.branch)
    return failed, retiring


def prune_branches(owned, retiring, dry_run):
    """Delete the docs/* branches origin holds that nothing has checked out or owns. True when one failed.

    `retiring` names branches whose worktrees a dry run would have removed first.
    """
    failed = False
    checked_out = {e.get("branch", "") for e in worktrees()}
    listed = git("for-each-ref", "--format=%(refname) %(objectname) %(symref)", "refs/heads/docs/")
    for line in listed.splitlines():
        ref, tip, *symbolic = line.split()
        branch = ref.removeprefix("refs/heads/")
        if symbolic or (ref in checked_out and not (dry_run and branch in retiring)):
            continue
        if branch in owned.branches or str(ROOT / branch.removeprefix("docs/")) in owned.paths:
            continue
        if not held_by_origin(branch, tip):
            continue
        if hold := owned.task_hold(branch.removeprefix("docs/")):
            print(f"keep branch {branch}: {hold}", file=sys.stderr)
            continue
        if dry_run:
            print(f"would delete branch {branch}")
            continue
        try:
            if delete_ref(ref, tip):
                print(f"delete branch {branch}")
        except SystemExit as error:
            print(f"keep branch {branch}: {error}", file=sys.stderr)
            failed = True
    return failed


def retired_checkouts():
    """Read-only view of the recovery checkouts: age since retirement, size, branch and clone."""
    global NOTES
    registered, original = {}, NOTES
    try:
        for repo in configured_repos():
            NOTES = repo
            for entry in worktrees():
                registered[Path(entry["worktree"])] = (repo, entry.get("branch", "").removeprefix("refs/heads/"))
    finally:
        NOTES = original
    items = []
    for container in recovery_containers():
        for path in sorted(p for p in container.iterdir() if p.is_dir()):
            repo, branch = registered.get(path, ("", ""))
            # The container's mtime is the retirement time.
            items.append({"name": path.name, "path": str(path), "repository": str(repo), "branch": branch,
                          "age_days": round((time.time() - container.stat().st_mtime) / 86400, 1),
                          "bytes": disk_bytes(path)})
    return items


def cmd_retired(args):
    items = retired_checkouts()
    if args.json:
        print(json.dumps({"schema": 1, "items": items}))
        return 0
    for item in sorted(items, key=lambda i: -i["age_days"]):
        print(f"{item['age_days']:6.1f}d  {item['bytes'] / 2**20:8.1f}M  {item['name']}  "
              f"{item['branch'] or '(unregistered)'}")
    print(f"notes-task: {len(items)} retired checkouts, {sum(i['bytes'] for i in items) / 2**30:.2f}G "
          "(read-only; `notes-task reclaim` frees the rebuildable ones)")
    return 0


RETIRED_DIR = ".notes-task-retired"
RECLAIM_BUDGET = float(os.environ.get("NOTES_TASK_RECLAIM_BUDGET", "60"))
# What Git itself leaves in a linked checkout's admin directory; anything else may be the only copy of something.
ADMIN_FILES = {"HEAD", "ORIG_HEAD", "FETCH_HEAD", "REBASE_HEAD", "AUTO_MERGE", "COMMIT_EDITMSG", "MERGE_RR",
               "commondir", "gitdir", "index", "logs", "refs", OPENED_MARKER}

# Some Git builds leave an empty marker file in every checkout's Git directory. Git names its pseudorefs
# in capitals, its lock and config files with a dot and `locked` and `shallow` as single words, so only a
# lowercase hyphenated name can be such a marker, apart from the few of Git's own spelled that way.
MARKER_NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)+")
GIT_HYPHENATED = {"rebase-merge", "rebase-apply", "packed-refs", "rr-cache", "lost-found"}


class Hold(Exception):
    """Why a recovery checkout stays. `witness` is the entry that alone keeps it, when there is one:
    (name in the checkout, its stat signature). `remembered` marks a hold an earlier run found."""

    witness = None
    remembered = False


class OutOfTime(Hold):
    """The checkout was not judged: the run's time budget ended first."""


def lasting_hold(reason, path, rel):
    """A hold that stands for as long as `rel` in the checkout does not change."""
    hold = Hold(reason)
    hold.witness = (rel, entry_signature(os.lstat(os.path.join(path, rel))))
    return hold


def reclaim_staging():
    """Where a checkout sits while it is being deleted, so no one can open it by its old path."""
    return ROOT / RETIRED_DIR / ".reclaim"


def recovery_containers():
    found = []
    for base in (ROOT / RETIRED_DIR, reclaim_staging()):
        if base.is_symlink() or not base.is_dir():
            continue
        found += [c for c in sorted(base.iterdir())
                  if c != reclaim_staging() and not c.is_symlink() and c.is_dir() and any(c.iterdir())]
    return found


def disk_bytes(path, bounded=False):
    """Bytes on disk under `path`; None when `bounded` and the time budget ran out before the walk did."""
    total, folders = 0, [path]
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:  # one at a time: a wide folder is not listed first
                for entry in entries:
                    if bounded and over_budget():
                        return None
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    total += getattr(info, "st_blocks", 0) * 512 or info.st_size
                    if stat.S_ISDIR(info.st_mode):
                        folders.append(entry.path)
        except OSError:
            continue
    return total


def raise_walk_error(error):
    raise error


def tree_files(path):
    """Every non-directory under `path` as a string, symlinked directories included, without following links.

    Strings: a checkout holds tens of thousands of files, and a Path for each costs more than looking at it.
    """
    for directory, dirs, files in os.walk(os.fspath(path), onerror=raise_walk_error):
        for name in files:
            yield os.path.join(directory, name)
        for name in dirs:
            file = os.path.join(directory, name)
            if os.path.islink(file):
                yield file


def within(path):
    """What to cut off a name from `tree_files(path)` to get its name in the checkout."""
    return len(os.path.join(os.fspath(path), ""))


def entry_signature(info):
    return [info.st_ino, info.st_mode, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_gid]


def stat_signature(path):
    found, cut = {}, within(path)
    for file in tree_files(path):
        rel = file[cut:]
        if rel == ".git":
            continue  # `git worktree move` rewrites the pointer
        found[rel] = entry_signature(os.lstat(file))
    return found


F_SETLEASE, F_GETLEASE = getattr(fcntl, "F_SETLEASE", 1024), getattr(fcntl, "F_GETLEASE", 1025)


@contextmanager
def write_lease(file):
    """Hold a Linux write lease, which the kernel grants only when nothing else has `file` open or mapped."""
    previous = signal.signal(signal.SIGIO, signal.SIG_IGN)  # a lease break must not kill this process
    try:
        descriptor = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            try:
                fcntl.fcntl(descriptor, F_SETLEASE, fcntl.F_WRLCK)
            except OSError:
                raise Hold("a file is open elsewhere, or this filesystem cannot show that it is not")
            yield descriptor
        finally:
            os.close(descriptor)  # releases the lease
    finally:
        signal.signal(signal.SIGIO, previous)


# Darwin's unlinkat flag: the filesystem refuses (EBUSY) to remove a file that any process, of any account, has
# open or mapped. Setting a macOS lease needs a private Apple entitlement, so this refusal stands in for the
# Linux write lease. Opens made only to watch for changes (O_EVTONLY, as Spotlight's) do not count.
AT_NODELETEBUSY = 0x4000
DARWIN_AT_FDCWD = -2
BUSY_PROBE_PREFIX = ".busy-probe-"
BUSY_REFUSAL = {}  # filesystem device -> whether unlinking a file in use there is refused


def unlink_unless_busy(file):
    """Remove the name `file` unless the file is open or mapped anywhere; raises OSError(EBUSY) when it is."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.unlinkat(DARWIN_AT_FDCWD, os.fsencode(file), AT_NODELETEBUSY) != 0:  # `file` is absolute
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(file))


def refuses_busy_unlink(folder):
    """Whether the filesystem holding `folder` refuses to unlink a file this process has open, and removes it once closed.

    Each filesystem decides for itself; one that ignored the flag would delete a file someone is still saving.
    """
    for stale in folder.glob(BUSY_PROBE_PREFIX + "*"):
        if not stale.is_symlink() and stale.is_file() and stale.stat().st_size == 0:
            stale.unlink()  # an empty file a stopped probe made
    descriptor, name = tempfile.mkstemp(dir=folder, prefix=BUSY_PROBE_PREFIX)
    probe = Path(name)
    try:
        unlink_unless_busy(probe)
    except OSError as error:
        refused = error.errno == errno.EBUSY
    else:
        refused = False
    finally:
        os.close(descriptor)
    if os.path.lexists(probe):
        try:
            unlink_unless_busy(probe)
        except OSError:
            probe.unlink()
            refused = False  # it refuses a closed file too, so nothing could ever be deleted through it
    return refused


def require_deletion_platform(folder=None):
    """Linux keeps a file opened during removal through write leases, macOS through AT_NODELETEBUSY.

    With `folder`, macOS also proves that the filesystem there honours the refusal before anything is removed.
    """
    if sys.platform.startswith("linux"):
        return
    if sys.platform != "darwin":
        raise Hold("deleting is supported only on Linux and macOS")
    if folder is not None:
        recovery_folder(folder)
        device = folder.stat().st_dev
        if device not in BUSY_REFUSAL:
            BUSY_REFUSAL[device] = refuses_busy_unlink(folder)
        if not BUSY_REFUSAL[device]:
            raise Hold("this filesystem does not refuse to delete a file in use")


def require_no_mounts(path, bound=None):
    """Refuse a recovery folder that is, holds or sits under a mount: a mount shows files that are not this checkout's.

    Recovery's own folders are checked from `path` up to the recovery root; the filesystem above it is the user's.
    """
    bound, folders = bound or ROOT / RETIRED_DIR, [path, *path.parents]
    folders = folders[:folders.index(bound) + 1] if bound in folders else folders
    if not sys.platform.startswith("linux"):  # no bind mounts there: another device marks a mount
        below = path.is_dir() and not path.is_symlink()
        device = path.lstat().st_dev if below else None
        if any(os.path.ismount(folder) for folder in folders) or below and any(
                Path(directory, name).lstat().st_dev != device
                for directory, dirs, _ in os.walk(path, onerror=raise_walk_error) for name in dirs):
            raise Hold("something is mounted in or above it")
        return
    prefix = str(path) + os.sep
    for line in Path("/proc/self/mountinfo").read_bytes().splitlines():
        point = os.fsdecode(re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), line.split()[4]))
        if point.startswith(prefix) or point in map(str, folders):
            raise Hold("something is mounted in or above it")


def require_unused(path):
    """Refuse when any process has `path` or a file under it as its directory, open or mapped.

    /proc hides other users' and non-dumpable processes, and lsof on macOS shows only this account's.
    Their open and mapped files are still refused, by the leases below on Linux and at each removal on
    macOS; one whose directory is inside can lose that emptied folder.
    """
    if sys.platform == "darwin":
        lsof_holder(path)
        return
    prefix = str(path) + os.sep
    for process in Path("/proc").glob("[0-9]*"):
        used = []
        try:
            used.append(os.readlink(process / "cwd"))
            used += [os.readlink(link) for link in (process / "fd").iterdir()]
            for line in (process / "maps").read_bytes().splitlines():
                fields = line.split(None, 5)
                if len(fields) == 6:
                    used.append(os.fsdecode(fields[5]))
        except OSError:
            pass  # hidden or exited
        if any(name == str(path) or name.startswith(prefix) for name in used):
            raise Hold("a process is using it")
    for file in tree_files(path):
        if stat.S_ISREG(os.lstat(file).st_mode):
            with write_lease(file):
                pass


def lsof_holder(path):
    """macOS has no /proc: lsof lists this account's working directories, open files and mapped files."""
    lsof = shutil.which("lsof") or "/usr/sbin/lsof"
    mine, names = str(os.getpid()).encode(), {}
    # Our own read handle proves lsof can see and spell this location, without writing anything.
    name = path / ".git"
    if not name.is_file():
        name = next((Path(file) for file in tree_files(path) if stat.S_ISREG(os.lstat(file).st_mode)), path)
    descriptor = os.open(name, os.O_RDONLY)  # a folder can be opened, but not as a file object
    try:
        try:
            listed = subprocess.run([lsof, "-w", "-n", "-P", "-u", str(os.getuid()), "-F", "pn"],
                                    capture_output=True, timeout=30, env={**os.environ, "LC_ALL": "en_US.UTF-8"})
        except (OSError, subprocess.SubprocessError):
            raise Hold("open files cannot be listed (lsof failed)")
        process = b""
        for line in listed.stdout.split(b"\n"):
            if line.startswith(b"p"):
                process = line[1:]
            elif line.startswith(b"n"):
                names.setdefault(process, []).append(os.fsdecode(line[1:]))
        own = names.get(mine, [])
        if listed.returncode != 0 or str(name) not in own:
            raise Hold("open files cannot be listed (lsof cannot see this checkout)")
        own.remove(str(name))
    finally:
        os.close(descriptor)
    if not str(path).isprintable():
        raise Hold("open files cannot be matched to this path")
    prefix = str(path) + os.sep
    if any(name == str(path) or name.startswith(prefix) for used in names.values() for name in used):
        raise Hold("a process is using it")


def admin_dir(path):
    return Path(git("rev-parse", "--path-format=absolute", "--git-dir", cwd=path))


def registered_admin(path):
    """The registration's Git directory, found from the clone: an emptied checkout has no pointer left."""
    for admin in (common_dir(NOTES) / "worktrees").iterdir():
        pointer = admin / "gitdir"
        if not admin.is_symlink() and pointer.is_file() \
                and Path(os.path.normpath(admin / pointer.read_text().strip())) == path / ".git":
            return admin
    raise Hold("its registration cannot be found")


def empty_marker(item):
    info = item.lstat()
    return stat.S_ISREG(info.st_mode) and info.st_size == 0 and item.name not in GIT_HYPHENATED \
        and MARKER_NAME.fullmatch(item.name) is not None


def require_quiet_admin(admin, tip):
    """Refuse a checkout Git directory holding anything that dropping its registration would lose."""
    if any(item.name not in ADMIN_FILES and not empty_marker(item) for item in admin.iterdir()) or \
            any(not item.is_dir() for item in (admin / "refs").rglob("*")) or \
            any(not item.is_dir() and item != admin / "logs" / "HEAD" for item in (admin / "logs").rglob("*")):
        raise Hold("its Git directory holds an operation in progress or unfamiliar state")
    staged = subprocess.run(["git", f"--git-dir={admin}", "diff-index", "--cached", "--quiet", tip],
                            cwd=admin, capture_output=True, timeout=GIT_TIMEOUT)
    if staged.returncode != 0:
        raise Hold("has uncommitted changes")


def reclaim_owner_hold(path, entry, owned):
    """Keep a registration that is locked, off its task branch, or in use by someone."""
    if "locked" in entry:
        raise Hold("worktree is locked")
    branch = f"docs/{path.name}"
    if entry.get("branch") != f"refs/heads/{branch}":
        raise Hold("not on the docs/<name> branch that `open` rebuilds")
    if {str(path), str(ROOT / path.name)} & set(owned.paths) or branch in owned.branches:
        raise Hold("owned by a live task")
    if any(pane == path or path in pane.parents for pane in owned.panes):
        raise Hold("a tmux pane is inside it")
    if hold := owned.task_hold(path.name):
        raise Hold(hold)


def reclaim_hold(path, entry, owned):
    """The cheap reasons to keep a recovery checkout."""
    if path.resolve() != path or not path.is_dir() or not (path / ".git").is_file():
        raise Hold("unexpected layout")
    if {item.name for item in path.parent.iterdir()} - OS_CRUFT != {path.name}:
        raise Hold("unexpected layout")
    reclaim_owner_hold(path, entry, owned)
    branch = f"docs/{path.name}"
    if git("symbolic-ref", "--quiet", f"refs/heads/{branch}", check=False):
        raise Hold("branch is a symbolic ref")
    tip = entry.get("HEAD", "")
    if git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False) != tip:
        raise Hold("branch tip differs from checkout HEAD")
    if split_index(path):
        raise Hold("split index")
    if hidden_index_entries(path):
        raise Hold("index flags hide working-tree changes")
    require_quiet_admin(admin_dir(path), tip)
    if not clean(path):
        raise Hold("has uncommitted changes")
    # Exact ancestry, unless the task is finished: then a patch-equivalent commit on origin/main is its publication.
    # The branch stays either way.
    if not held_by_origin(branch, tip) and not (finished_task(path.name, owned) and published_tip(tip)):
        raise Hold("tip is not on origin/main or its parked ref there")


def tracked_entries(path, commit="HEAD"):
    """{name: (mode, blob)} for `commit`, names read as bytes so no newline translation can rename one."""
    listing = subprocess.run(["git", "-C", str(path), "ls-tree", "-r", "-z", "--full-tree", commit],
                             capture_output=True, check=True, timeout=GIT_TIMEOUT).stdout
    found = {}
    for record in listing.split(b"\0"):
        if record:
            meta, name = record.split(b"\t", 1)
            mode, _, blob = meta.decode().split()
            found[os.fsdecode(name)] = (mode, blob)
    return found


# Attributes macOS sets itself; losing them loses nothing of the person's.
DARWIN_OS_XATTRS = {"com.apple.provenance", "com.apple.quarantine", "com.apple.macl", "com.apple.lastuseddate#PS"}


def darwin_acl(file):
    """Whether `file` has a macOS access control list, which listxattr does not show."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.acl_get_link_np.restype = ctypes.c_void_p
    libc.acl_get_link_np.argtypes = [ctypes.c_char_p, ctypes.c_int]
    acl = libc.acl_get_link_np(os.fsencode(file), 0x100)  # ACL_TYPE_EXTENDED
    if acl:
        libc.acl_free(ctypes.c_void_p(acl))
        return True
    code = ctypes.get_errno()
    if code in (errno.ENOENT, errno.ENOTSUP):  # ENOENT: the file exists and has no list
        return False
    raise OSError(code, os.strerror(code), str(file))


def darwin_attributes(file):
    """listxattr(2) on macOS, where Python has no binding; resource forks and Finder tags are listed too."""
    libc = ctypes.CDLL(None, use_errno=True)
    libc.listxattr.restype = ctypes.c_ssize_t
    libc.listxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
    name, buffer = os.fsencode(file), ctypes.create_string_buffer(1 << 16)
    size = libc.listxattr(name, buffer, len(buffer), 1)  # XATTR_NOFOLLOW
    if size < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(file))
    return [found for found in map(os.fsdecode, buffer.raw[:size].split(b"\0")) if found]


def unpreserved_attributes(file):
    """Extended attributes, POSIX ACLs included, that neither Git nor the archive copy restores."""
    if sys.platform == "darwin":
        found = [name for name in darwin_attributes(file) if name not in DARWIN_OS_XATTRS]
        return [*found, "access control list"] if darwin_acl(file) else found
    try:
        return os.listxattr(file, follow_symlinks=False)  # a security label too: policy decides what a rebuilt file gets
    except OSError as error:
        if error.errno == errno.ENOTSUP:
            return []
        raise


NESTED = "contains a nested repository"
SOCKET = "has a socket, which no lease can show to be unused"
FIFO = "has a FIFO, which no lease can show to be unused"
LINK_INTO_ROOT = "an ignored link points into the worktree root"

NETLINK_SOCK_DIAG, SOCK_DIAG_BY_FAMILY, NLMSG_DONE = 4, 20, 3
NLM_F_REQUEST_DUMP, UDIAG_SHOW_VFS, UNIX_DIAG_VFS = 0x301, 2, 1


def bound_socket_inodes(beside):
    """The low 32 bits of the inode of every socket file that a socket in this network namespace is bound to.

    Asked of the kernel, so it does not matter what path a socket was bound by or whether it listens. The answer
    counts only if it includes a socket bound for the purpose in `beside`, on the filesystem of the sockets asked
    about: not every filesystem shows the inode the kernel reports (overlayfs, 9p). The probe is removed at once,
    a dry run's too.
    """
    found = set()
    with tempfile.TemporaryDirectory(dir=beside, prefix=".socket-probe-") as folder, \
            socket.socket(socket.AF_UNIX) as probe:
        descriptor = os.open(folder, os.O_RDONLY)
        try:
            probe.bind(f"/proc/self/fd/{descriptor}/probe")  # within the AF_UNIX name limit whatever TMPDIR is
        finally:
            os.close(descriptor)
        with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, NETLINK_SOCK_DIAG) as kernel:
            kernel.settimeout(5)
            request = struct.pack("=BBHIIIII", socket.AF_UNIX, 0, 0, 0xFFFFFFFF, 0, UDIAG_SHOW_VFS, 0, 0)
            kernel.send(struct.pack("=IHHII", 16 + len(request), SOCK_DIAG_BY_FAMILY, NLM_F_REQUEST_DUMP, 1, 0)
                        + request)
            done = False
            while not done:
                data = kernel.recv(1 << 18)
                if len(data) < 16:
                    raise OSError("the kernel's list of sockets was cut short")
                while len(data) >= 16:
                    length, kind = struct.unpack_from("=IH", data)
                    if not 16 <= length <= len(data):
                        raise OSError("the kernel's list of sockets was cut short")
                    if kind == NLMSG_DONE:
                        if length >= 20 and struct.unpack_from("=i", data, 16)[0]:
                            raise OSError("the kernel did not finish listing sockets")
                        done = True
                        break
                    if kind != SOCK_DIAG_BY_FAMILY:
                        raise OSError("the kernel did not list sockets")
                    at = 32  # past the netlink header and struct unix_diag_msg
                    while at + 4 <= length:
                        size, attribute = struct.unpack_from("=HH", data, at)
                        if size < 4:
                            raise OSError("the kernel's list of sockets is malformed")
                        if attribute == UNIX_DIAG_VFS and size >= 12:
                            found.add(struct.unpack_from("=I", data, at + 4)[0])
                        at += (size + 3) & ~3
                    data = data[(length + 3) & ~3:]
        if os.lstat(os.path.join(folder, "probe")).st_ino & 0xFFFFFFFF not in found:
            raise OSError("the kernel does not report which files sockets are bound to")
    return found


def require_dead_sockets(path, sockets):
    """Keep the checkout unless nothing is bound to any of `sockets`, its socket files by name in it.

    Asked only after the files were seen: a socket file nothing is bound to can never be bound again, so the
    answer stands for as long as it is the same file. A refused connection alone is no proof, since a socket that
    is bound and not listening refuses too; it is asked as well for a listener in another network namespace. One
    that is bound there and not listening is seen by neither, which is accepted: only the socket file is lost.
    """
    if not sockets:
        return
    if not sys.platform.startswith("linux"):
        raise lasting_hold(SOCKET, path, sockets[0])
    # Never a remembered hold: the file does not change when whatever holds it goes away.
    try:
        bound = bound_socket_inodes(os.path.dirname(os.path.dirname(path)))  # not inside what is being judged
    except OSError:
        raise Hold(SOCKET)
    for rel in sockets:
        file = os.path.join(path, rel)
        if bound is None or os.lstat(file).st_ino & 0xFFFFFFFF in bound or socket_may_be_live(Path(file)):
            raise Hold(SOCKET)


def stays_in_own_root(path, text):
    """Whether link text, followed as it was before the checkout was retired, stays inside the checkout.

    Followed one name at a time against the checkout's current files, links on the way included.
    """
    old = os.path.join(str(ROOT), os.path.basename(path))

    def inside(target):
        return target == old or target.startswith(old + os.sep)

    if not inside(text):
        return False
    left, at, hops = collections.deque(text[len(old):].split("/")), [], 40
    while left:
        name = left.popleft()
        if name in ("", "."):
            continue
        if name == "..":
            if not at:
                return False
            at.pop()
            continue
        here = os.path.join(path, *at, name)
        try:
            linked = stat.S_ISLNK(os.lstat(here).st_mode)
        except FileNotFoundError:
            linked = False
        except OSError:
            return False
        if not linked:
            at.append(name)
            continue
        hops -= 1
        if hops < 0:
            return False
        target = os.readlink(here)
        if os.path.isabs(target):
            if not inside(target):
                return False
            at, target = [], target[len(old):]
        left.extendleft(reversed(target.split("/")))
    return True


def require_disposable_link(path, rel):
    """Keep a checkout for an ignored link into the worktree root, unless it is to the checkout's own old path.

    The archive keeps the link text, which for any other target may be all that says where something is.
    """
    text = os.readlink(os.path.join(path, rel))
    if not text.startswith(str(ROOT) + os.sep):
        return
    if not stays_in_own_root(path, text):
        raise lasting_hold(LINK_INTO_ROOT, path, rel)
    if os.path.lexists(os.path.join(ROOT, os.path.basename(path))):
        raise Hold(LINK_INTO_ROOT)  # the link leads into what is there now; not remembered, since that can go


# What `git init` or `git clone` and ordinary commits leave in a Git directory. Anything else may be work.
NESTED_GIT_ENTRIES = {"HEAD", "config", "description", "hooks", "info", "objects", "refs", "logs", "index",
                      "packed-refs", "COMMIT_EDITMSG", "FETCH_HEAD", "ORIG_HEAD"}
# The only settings Git is run under: others can name a program to run or another place to read.
NESTED_CONFIG = {
    "core": {"repositoryformatversion", "filemode", "bare", "logallrefupdates", "ignorecase", "precomposeunicode"},
    "remote": {"url", "fetch"}, "branch": {"remote", "merge"}, "user": {"name", "email"},
}
NESTED_MAX_ENTRIES = 5000
# Addresses only a test commits as. Kept narrow: people leave real work under test@example.com and the like.
FIXTURE_ADDRESS = re.compile(r"t@t|[^@\s]+@([^@\s]+\.)?invalid")


def plain_nested_config(text):
    allowed = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        if section := re.fullmatch(r'\[([a-z]+)( "[^"\\]*")?\]', line):
            allowed = NESTED_CONFIG.get(section[1])
            if allowed is None:
                return False
        elif setting := re.fullmatch(r"([A-Za-z][A-Za-z0-9-]*)\s*=[^\\]*", line):
            if allowed is None or setting[1].lower() not in allowed:
                return False
        else:
            return False
    return True


def plain_git_directory(store, also=frozenset(), indexed=True):
    if os.path.islink(store) or not os.path.isdir(store):
        return False
    entries = set(os.listdir(store))
    if indexed and "index" not in entries:  # without one, nothing was ever committed here
        return False
    if any(not empty_marker(Path(store, name)) for name in entries - NESTED_GIT_ENTRIES - also):  # as in a checkout's own
        return False
    seen = 0
    for directory, dirs, files in os.walk(store, onerror=raise_walk_error):
        for name in [*dirs, *files]:
            seen += 1
            mode = os.lstat(os.path.join(directory, name)).st_mode
            if seen > NESTED_MAX_ENTRIES or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                return False

    def names(folder):
        folder = os.path.join(store, folder)
        return set(os.listdir(folder)) if os.path.isdir(folder) else set()

    if any(not name.endswith(".sample") for name in names("hooks")) or names("info") - {"exclude", "refs"} \
            or names("objects/info") - {"packs"}:
        return False
    if any(os.path.lexists(os.path.join(store, stash)) for stash in ("refs/stash", "logs/refs/stash")):
        return False
    packed = os.path.join(store, "packed-refs")
    if os.path.lexists(packed) and b"refs/stash" in Path(packed).read_bytes():
        return False
    return plain_nested_config(Path(store, "config").read_text())


def working_tree_is(folder, tree, apart=frozenset()):
    """Whether the files beside `folder`/.git are exactly `tree` ({name: (mode, blob)}), with nothing more.
    Folders in `apart` are other checkouts, judged on their own."""
    found, cut = set(), within(folder)
    for directory, dirs, files in os.walk(folder, onerror=raise_walk_error):
        if directory == folder and ".git" in dirs:
            dirs.remove(".git")
        if apart:
            dirs[:] = [name for name in dirs if os.path.join(directory, name) not in apart]
            if directory == folder:
                files = [name for name in files if name != ".git"]
        for name in [*files, *(d for d in dirs if os.path.islink(os.path.join(directory, d)))]:
            file = os.path.join(directory, name)
            rel = file[cut:]
            mode, blob = tree.get(rel, (None, None))
            info = os.lstat(file)
            if stat.S_ISLNK(info.st_mode):
                found_mode = "120000"
            elif stat.S_ISREG(info.st_mode):
                found_mode = "100755" if info.st_mode & stat.S_IXUSR else "100644"
            else:
                return False
            if found_mode != mode or blob_id(file) != blob:
                return False
            found.add(rel)
    return found == set(tree)


def nested_commits_to_publish(folder):
    """The commits of the repository at `folder` that must be on origin/main for it to be disposable.

    None when it is not disposable whatever origin holds: it may have uncommitted files, staged or stashed
    content, objects no commit reaches, or a layout or setting that is not understood. Empty for a test's fixture.
    """
    store = os.path.join(folder, ".git")
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0"}
    env.pop("GIT_ALTERNATE_OBJECT_DIRECTORIES", None)

    def ask(*args, lines=()):
        return subprocess.run(["git", "--no-replace-objects", f"--git-dir={store}", *args], cwd=folder, env=env,
                              input="".join(f"{line}\n" for line in lines).encode(), capture_output=True,
                              check=True, timeout=GIT_TIMEOUT).stdout

    try:
        if not plain_git_directory(store):
            return None
        tree, index = {}, {}
        for record in ask("ls-tree", "-r", "-z", "--full-tree", "HEAD").split(b"\0"):
            if record:
                meta, name = record.split(b"\t", 1)
                mode, _, blob = meta.decode().split()
                tree[os.fsdecode(name)] = (mode, blob)
        for record in ask("ls-files", "--stage", "-z").split(b"\0"):
            if record:
                meta, name = record.split(b"\t", 1)
                mode, blob, stage = meta.decode().split()
                if stage != "0":
                    return None
                index[os.fsdecode(name)] = (mode, blob)
        if index != tree or not working_tree_is(folder, tree):
            return None
        kinds = dict(line.split() for line in
                     ask("cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)")
                     .decode().splitlines())
        commits = [name for name, kind in kinds.items() if kind == "commit"]
        if not commits or "tag" in kinds.values():
            return None
        if set(kinds) - set(ask("rev-list", "--objects", "--no-object-names", "--stdin", lines=commits)
                            .decode().split()):
            return None
        authored = ask("rev-list", "--no-walk=unsorted", "--no-commit-header", "--format=%H%x00%ae%x00%ce",
                       "--stdin", lines=commits).decode(errors="replace").splitlines()
        if len(authored) != len(commits):
            return None
        return [commit for commit, *addresses in (line.split("\0") for line in authored)
                if len(addresses) != 2 or not all(FIXTURE_ADDRESS.fullmatch(a) for a in addresses)]
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def on_origin_main(commits):
    if not commits:
        return True
    lines = "".join(f"{commit}\n" for commit in commits) + "^refs/remotes/origin/main\n"
    try:
        missing = subprocess.run(["git", "--no-replace-objects", "rev-list", "--max-count=1", "--stdin"], cwd=NOTES,
                                 input=lines.encode(), capture_output=True, timeout=GIT_TIMEOUT,
                                 env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
    except (OSError, subprocess.SubprocessError):
        return False
    return missing.returncode == 0 and not missing.stdout.strip()


def require_disposable_repositories(path, rel, proven):
    """Keep the checkout for the nested repository that `rel`, a name in it with a `.git` part, belongs to,
    unless it is a throwaway one under tmp/. `proven` collects the ones already shown to be."""
    parts = rel.split("/")
    owner = "/".join(parts[:parts.index(".git")])
    if owner in proven:
        return
    folder = os.path.join(path, owner)
    commits = nested_commits_to_publish(folder) if parts[0] == "tmp" and parts[1] != ".git" else None
    if commits is None:
        inside = a_file_in(os.path.join(folder, ".git"))
        raise lasting_hold(NESTED, path, inside[within(path):] if inside else rel)
    if not on_origin_main(commits):
        raise Hold(NESTED)  # not remembered: origin can come to hold them without anything here changing
    proven.add(owner)


def a_file_in(folder):
    """A non-directory at or under `folder`, HEAD for preference; None when it holds only folders."""
    if os.path.islink(folder) or not os.path.isdir(folder):
        return folder
    head = os.path.join(folder, "HEAD")
    if os.path.isfile(head) and not os.path.islink(head):
        return head
    return next(tree_files(folder), None)


# What a finished task leaves behind goes only on proof: the task's delivery succeeded and no execution of it is
# active, its work is on origin/main, nothing is inside it, and every repository in it is held elsewhere.
KEEP_LIST = "agents/retention-keep.txt"  # in the notes repository, read from origin/main; one folder name a line
FOLDER_NAME = r"([A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)/?"
# Lifts the only-copy wording keep for one folder name, and needs a reason that is not a comment. Exactly one space
# after `release`: an older version refuses such a line or keeps a folder called `release`, and releases nothing.
RELEASE_LINE = re.compile(rf"release {FOLDER_NAME}[ \t]+([^#\s].*)")
# Wording that says something exists only here; matched with line breaks folded, erring toward keeping.
ONLY_COPY = re.compile(r"\b(only|sole)\b.{0,60}?\bcop(y|ies)\b|\bno (other|published) cop(y|ies)\b"
                       r"|\blocal[- ]only\b|\b(this (machine|host)|local(ly)?) only\b|\bnowhere else\b"
                       r"|\bonly (on|in|under) (this (machine|host)|(the )?((git-?)?ignored )?`?tmp\b)", re.I)
# The lines `git grep` picks records by, before their paragraphs are read.
ONLY_COPY_WORDS = r"cop(y|ies)|only|nowhere"
NETWORK_REMOTE = re.compile(r"(?:(?:https|ssh|git)://(?:[^/@\s]+@)?|[\w.-]+@)([\w-]+(?:\.[\w-]+)+)[:/]\S+")
MADE_UP_HOST = re.compile(r"(.*\.)?(example\.(com|org|net)|invalid|test|example|localhost|local|127\.0\.0\.1)")
EXPIRE_BUDGET = float(os.environ.get("NOTES_TASK_EXPIRE_BUDGET", "120"))
EXPIRING = ".notes-task-expiring"
UNFINISHED = "its akagent task did not finish with its delivery succeeded"


def folded(text):
    return " ".join(text.split())


def paragraphs(text):
    """Each paragraph and heading of a Markdown record on one line, with the headings it sits under."""
    headings, block, fence = {}, [], ""
    for line in [*text.splitlines(), ""]:
        if edge := re.match(r"\s{0,3}(```+|~~~+)(.*)", line):
            if fence and edge[1].startswith(fence) and not edge[2].strip():
                fence = ""
            elif not fence and not (edge[1][0] == "`" and "`" in edge[2]):  # else an inline code span
                fence = edge[1]
        marks = None if fence else re.match(r"\s{0,3}(#+)\s", line)
        if block and (marks or not line.strip()):
            yield folded(" ".join([*headings.values(), *block, line]))  # with the heading that ended it
            block = []
        if marks:
            headings = {level: value for level, value in headings.items() if level < len(marks[1])}
            headings[len(marks[1])] = folded(line)
            yield " ".join(headings.values())
        elif line.strip():
            block.append(line)


def only_copy_records(repo, cache={}):
    """(file, paragraph) for each paragraph on origin/main that says something exists only here. Read once a commit."""
    head = git("rev-parse", "--verify", "--quiet", "origin/main", cwd=repo, check=False)
    key = (str(repo), head)
    if key not in cache:
        found = subprocess.run(["git", "-C", str(repo), "grep", "-l", "-z", "-i", "-E", ONLY_COPY_WORDS, head,
                                "--", "*.md"], capture_output=True, timeout=GIT_TIMEOUT)
        if not head or found.returncode not in (0, 1):
            raise Hold("the records cannot be searched")
        names = [name for name in found.stdout.split(b"\0") if name]
        read = subprocess.run(["git", "-C", str(repo), "cat-file", "--batch"],
                              input=b"".join(name + b"\n" for name in names), capture_output=True,
                              timeout=GIT_TIMEOUT, check=True).stdout
        kept, at = [], 0
        for name in names:
            end = read.index(b"\n", at)
            size = int(read[at:end].split()[-1])
            text = read[end + 1:end + 1 + size].decode(errors="replace")
            file = name.decode(errors="replace").partition(":")[2]
            kept += [(file, paragraph) for paragraph in paragraphs(text) if ONLY_COPY.search(paragraph)]
            at = end + size + 2
        cache[key] = kept
    return cache[key]


def origin_files(repo, cache={}):
    key = (str(repo), git("rev-parse", "--verify", "--quiet", "origin/main", cwd=repo, check=False))
    if key not in cache:
        cache[key] = git("ls-tree", "-r", "-z", "--name-only", "origin/main", cwd=repo, raw=True).split("\0") \
            if key[1] else []
    return cache[key]


def names_report(file, name):
    """Whether `file`, tracked in the notes repository, is a report of the task `name`: report.md under a folder
    of that name, or a record named for it. Briefs, dispatch, cleanup and work records are not reports."""
    *folders, leaf = file.split("/")
    return name in folders and leaf == "report.md" \
        or bool(re.fullmatch(r"(\d{8}[_-])?" + re.escape(name) + r"\.md", leaf))


class Finished:
    """What says a task's leftovers may go, judged against one ownership snapshot."""

    def __init__(self, owned, repos=None):
        self.owned, self.repos = owned, repos or configured_repos()
        self.kept, self.released, self.parked = None, {}, {}

    def keep_list(self):
        if self.kept is None:
            found = []
            for repo in self.repos:
                if KEEP_LIST in origin_files(repo):
                    # Read as bytes: text mode would turn a lone carriage return into a new line.
                    try:
                        shown = subprocess.run(["git", "-C", str(repo), "show", f"origin/main:{KEEP_LIST}"],
                                               capture_output=True, check=True, timeout=GIT_TIMEOUT).stdout
                    except subprocess.SubprocessError:
                        raise Hold(f"the keep list {KEEP_LIST} cannot be read") from None
                    try:
                        found.append(shown.decode())
                    except UnicodeDecodeError:
                        raise Hold(f"the keep list {KEEP_LIST} is not text") from None
            if not found:
                raise Hold(f"the keep list {KEEP_LIST} is not on origin/main")
            names, releases = set(), []
            for text in found:
                released = {}
                for line in (line.strip() for line in text.split("\n")):
                    # A form feed or U+2028 is one line in an editor: never read half a comment as an entry.
                    if len(line.splitlines()) > 1:
                        raise Hold(f"the keep list has a line with a hidden line break: {line!r}")
                    if not line or line.startswith("#"):
                        continue
                    if match := RELEASE_LINE.fullmatch(line):
                        released[match[1]] = match[2]
                    elif match := re.fullmatch(FOLDER_NAME + r"(|\s+#.*|(\t| {2,}).*)", line):
                        names.add(match[1])
                    else:
                        raise Hold(f"the keep list has a line that is not a folder name or a release: {line}")
                releases.append(released)
            # One clone behind another must not apply a release that was taken back.
            self.released = {name: reason for name, reason in releases[0].items()
                             if len(releases) == len(self.repos) and all(name in other for other in releases)}
            self.kept = names
        return self.kept

    def reports(self, name):
        return [(repo, file) for repo in self.repos for file in origin_files(repo) if names_report(file, name)]

    def task(self, name):
        """Raise unless the task named `name` is done with its folders and its work is published. Returns the proof."""
        global NOTES
        if name in self.keep_list():
            raise Hold("on the keep list")
        detail = akagent_json("task", "inspect", name)
        record = detail.get("task") if isinstance(detail, dict) else None
        executions = detail.get("executions", []) if isinstance(detail, dict) else None
        if not isinstance(record, dict) or record.get("id") != name:
            raise Hold("no akagent task of this name")
        if not isinstance(executions, list) or not all(isinstance(e, dict) for e in executions):
            raise Hold(TASK_UNREADABLE)
        if any(e.get("status") not in TERMINAL_STATUS for e in executions):
            raise Hold("an execution of its task has not ended")
        if (record.get("status"), record.get("condition"), record.get("disposition")) \
                != ("finished", "succeeded", TERMINAL_DISPOSITION):
            raise Hold(UNFINISHED)
        branch, worktree = f"docs/{name}", ROOT / name
        if str(worktree) in self.owned.paths or branch in self.owned.branches:
            raise Hold("owned by a live task")
        if any(pane == worktree or worktree in pane.parents for pane in self.owned.panes):
            raise Hold("a tmux pane is inside it")
        original = NOTES
        try:
            for repo in self.repos:
                NOTES = repo
                parked = self.parked.get(repo)
                if parked is None:  # asked afresh, and an origin that cannot answer proves nothing
                    listed = git("ls-remote", "origin", PARKED + "*").splitlines()
                    parked = self.parked[repo] = {ref.removeprefix(PARKED): tip
                                                  for tip, ref in (line.split("\t", 1) for line in listed)}
                tip = git("rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False)
                if tip and not published_tip(tip):
                    raise Hold("its branch has commits that are not on origin/main")
                if name in parked:
                    fetched = git("rev-parse", "--verify", "--quiet", f"{parked[name]}^{{commit}}", check=False)
                    if not fetched or not published_tip(parked[name]):
                        raise Hold("unpublished work of it is parked on origin")
        finally:
            NOTES = original
        proof = "task finished, delivery succeeded, no execution active, notes branch and parked work on origin/main"
        if name in self.released:
            return f"{proof}, only-copy wording released: {self.released[name]}"
        for repo, file in self.reports(name):
            if ONLY_COPY.search(folded(git("show", f"origin/main:{file}", cwd=repo, errors="replace"))):
                raise Hold("a report of it speaks of an only copy")
        for repo in self.repos:
            for file, paragraph in only_copy_records(repo):
                *folders, leaf = file.split("/")
                if name in paragraph or name in folders and leaf != "prompt.md":
                    raise Hold("a record of it or naming it speaks of an only copy")
        return proof

    def reported(self, name):
        """`task`, and a report of it on origin/main: what an archive or a tmp folder needs before it goes."""
        proof = self.task(name)
        found = self.reports(name)
        if not found:
            raise Hold("no report of its task is on origin/main")
        return f"{proof}, report {found[0][1]}"


def listed_marker():
    """Written by the first run here that recorded a listing. A process that started before it, the listing run
    itself included, removes nothing on the strength of a finished task."""
    return PUBLISH_LOCK.with_name("retention-listed")


def finished_task(name, owned):
    """True when `name` passes `Finished.reported` and an earlier run has listed here."""
    try:
        if not (listed_marker().is_file() and listed_marker().stat().st_mtime < STARTED):
            return False
        Finished(owned).reported(name)
    except (Hold, SystemExit, OSError, subprocess.SubprocessError):
        return False
    return True


def find_repositories(tree):
    """(Git directories, `.git` pointer files) at or under `tree`, following no link."""
    stores, pointers, folders = [], [], [os.fspath(tree)]
    while folders:
        folder = folders.pop()
        with os.scandir(folder) as entries:
            found = {entry.name: entry for entry in entries}
        if {"HEAD", "objects", "refs"} <= set(found) and found["objects"].is_dir(follow_symlinks=False) \
                and os.path.basename(folder) != ".git":
            stores.append(folder)  # a bare repository
            continue
        for name, entry in found.items():
            if name == ".git":
                if entry.is_symlink():
                    raise Hold("has a .git link")
                if not entry.is_dir(follow_symlinks=False):
                    pointers.append(entry.path)
                elif a_file_in(entry.path):
                    stores.append(entry.path)
            elif entry.is_dir(follow_symlinks=False):
                folders.append(entry.path)
    return sorted(stores), sorted(pointers)


def recorded_path(file, base):
    """The path a `.git` or `gitdir` file records, made absolute without looking at the disk."""
    text = Path(file).read_text(errors="replace").strip().removeprefix("gitdir:").strip()
    return os.path.normpath(os.path.join(base, text))


def nested_git(store, *args, lines=(), common=None):
    env = {**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_OPTIONAL_LOCKS": "0",
           "GIT_COMMON_DIR": os.fspath(common or store)}
    env.pop("GIT_ALTERNATE_OBJECT_DIRECTORIES", None)
    return subprocess.run(["git", "--no-replace-objects", f"--git-dir={store}", *args], env=env,
                          cwd=store, input="".join(f"{line}\n" for line in lines).encode(), capture_output=True,
                          check=True, timeout=GIT_TIMEOUT).stdout


def require_committed(folder, admin, apart, common=None):
    """Keep a checkout with anything staged, changed or untracked."""
    listed = {}
    for command in (("ls-tree", "-r", "-z", "--full-tree", "HEAD"), ("ls-files", "--stage", "-z")):
        found = {}
        for record in nested_git(admin, *command, common=common).split(b"\0"):
            if record:
                meta, name = record.split(b"\t", 1)
                fields = meta.decode().split()
                if command[0] == "ls-files" and fields[2] != "0":
                    raise Hold("an unmerged file")
                found[os.fsdecode(name)] = (fields[0], fields[2] if command[0] == "ls-tree" else fields[1])
        listed[command[0]] = found
    if listed["ls-tree"] != listed["ls-files"] or not working_tree_is(folder, listed["ls-tree"], apart):
        raise Hold("uncommitted changes")


def reflog_messages(store, ref):
    try:
        lines = Path(store, "logs", ref).read_text(errors="replace").splitlines()
    except FileNotFoundError:
        return []
    return [line.partition("\t")[2] for line in lines]


def cloned_from(store, url):
    """Whether this repository was cloned from `url`: a remote set afterwards says nothing about what it holds."""
    return reflog_messages(store, "HEAD")[:1] == [f"clone: from {url}"]


def written_by_transfer(store, ref):
    """A clone leaves tracking refs unlogged; a later change to one must be a fetch, pull or push."""
    messages = reflog_messages(store, ref)
    return not messages or messages[-1].startswith(("clone:", "fetch", "pull", "update by push"))


def require_held_commits(store):
    """Keep a repository with a commit that neither its network remote nor our origin/main holds."""
    kinds = dict(line.split() for line in
                 nested_git(store, "cat-file", "--batch-all-objects", "--batch-check=%(objectname) %(objecttype)")
                 .decode().splitlines())
    commits = [name for name, kind in kinds.items() if kind == "commit"]
    if not commits:
        raise Hold("nothing was ever committed")
    urls = subprocess.run(["git", "config", "--file", os.path.join(store, "config"), "--get-regexp",
                           r"^remote\..*\.url$"], capture_output=True, text=True, timeout=GIT_TIMEOUT).stdout
    remotes = []
    for line in urls.splitlines():
        key, _, url = line.partition(" ")
        match = NETWORK_REMOTE.fullmatch(url)
        if match and not MADE_UP_HOST.fullmatch(match[1].lower()) and cloned_from(store, url):
            remotes.append(key[len("remote."):-len(".url")])
    tags = [name for name, kind in kinds.items() if kind == "tag"]
    # A clone receives tags in a pack; a loose tag object was made here.
    if tags and (not remotes or any(os.path.exists(os.path.join(store, "objects", tag[:2], tag[2:])) for tag in tags)):
        raise Hold("an annotated tag that no remote is known to hold")
    reachable = nested_git(store, "rev-list", "--objects", "--no-object-names", "--stdin", lines=commits + tags)
    if set(kinds) - set(reachable.decode().split()):
        raise Hold("objects that no commit reaches")
    held = []
    for remote in remotes:
        for line in nested_git(store, "for-each-ref", "--format=%(objectname) %(refname)",
                               f"refs/remotes/{remote}/").decode().splitlines():
            tip, ref = line.split(" ", 1)
            if written_by_transfer(store, ref):
                held.append(f"^{tip}")
    unpushed = nested_git(store, "rev-list", "--stdin", lines=commits + held).decode().split()
    if not unpushed:
        return
    authored = nested_git(store, "rev-list", "--no-walk=unsorted", "--no-commit-header", "--format=%H%x00%ae%x00%ce",
                          "--stdin", lines=unpushed).decode(errors="replace").splitlines()
    if len(authored) != len(unpushed):
        raise Hold("its commits cannot be listed")
    mine = [commit for commit, *addresses in (line.split("\0") for line in authored)
            if len(addresses) != 2 or not all(FIXTURE_ADDRESS.fullmatch(a) for a in addresses)]
    if not on_origin_main(mine):
        raise Hold("commits missing from its remote and from origin/main")


def repository_problems(tree, former=()):
    """{repository or linked worktree under `tree`: why removing it could lose work}."""
    tree = os.fspath(tree)
    stores, pointers = find_repositories(tree)
    apart = {os.path.dirname(git_path) for git_path in (*stores, *pointers) if os.path.basename(git_path) == ".git"}
    apart |= {store for store in stores if os.path.basename(store) != ".git"}
    problems, claimed, passed = {}, set(), {}

    def inside(path):
        real = os.path.realpath(path)
        return real == os.path.realpath(tree) or real.startswith(os.path.realpath(tree) + os.sep)

    for store in stores:
        bare = os.path.basename(store) != ".git"
        folder = store if bare else os.path.dirname(store)
        mine = set()
        try:
            if bare and subprocess.run(["git", "config", "--file", os.path.join(store, "config"), "--bool",
                                        "core.bare"], capture_output=True, text=True,
                                       timeout=GIT_TIMEOUT).stdout.strip() != "true":
                raise Hold("a Git directory whose working folder is elsewhere")
            if not plain_git_directory(store, also=frozenset({"worktrees", "shallow", "branches"}), indexed=False):
                raise Hold("unfamiliar state or settings in its Git directory")
            require_held_commits(store)
            if not bare:
                require_committed(folder, store, apart - {folder})
            linked = os.path.join(store, "worktrees")
            for name in sorted(os.listdir(linked)) if os.path.isdir(linked) else []:
                admin = os.path.join(linked, name)
                require_quiet_linked_admin(admin, store)
                recorded = recorded_path(os.path.join(admin, "gitdir"), admin)
                matches = [file for file in pointers if os.path.relpath(
                    recorded_path(file, os.path.dirname(file)), recorded) == os.path.relpath(admin, file)]
                if os.path.lexists(recorded) and not inside(recorded) and os.path.isfile(recorded) \
                        and os.path.realpath(recorded_path(recorded, os.path.dirname(recorded))) == os.path.realpath(admin):
                    raise Hold("a linked worktree outside the tree being removed")
                if len(matches) == 1:
                    require_committed(os.path.dirname(matches[0]), admin, apart - {os.path.dirname(matches[0])}, store)
                    mine.add(matches[0])
                elif matches or os.path.lexists(recorded) or not any(
                        recorded.startswith(os.fspath(root) + os.sep) for root in (tree, *former)):
                    raise Hold("a linked worktree outside the tree being removed")
            claimed |= mine
            passed[os.path.realpath(store)] = folder
        except Hold as hold:
            problems[folder] = str(hold)
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            problems[folder] = "its repository cannot be read"
    for file in pointers:
        if file in claimed:
            continue
        problems.setdefault(os.path.dirname(file), "a linked worktree of a repository that is not here or is kept")
        target = os.path.realpath(recorded_path(file, os.path.dirname(file)))
        for store, folder in passed.items():
            if target == store or target.startswith(store + os.sep):
                problems.setdefault(folder, "a kept linked worktree needs this repository")
    # A kept repository may read its objects from another one here, which then has to stay too.
    todo = list(problems)
    while todo:
        folder = todo.pop()
        for store in (os.path.join(folder, ".git"), folder):
            listed = os.path.join(store, "objects", "info", "alternates")
            if os.path.isfile(listed):
                for line in Path(listed).read_text(errors="replace").splitlines():
                    objects = os.path.realpath(os.path.join(store, "objects", line))
                    for other in stores:
                        if objects == os.path.realpath(os.path.join(other, "objects")):
                            owner = other if other not in apart and os.path.basename(other) != ".git" \
                                else os.path.dirname(other) if os.path.basename(other) == ".git" else other
                            if owner not in problems:
                                problems[owner] = "a kept repository reads its objects from this one"
                                todo.append(owner)
    return problems


def require_quiet_linked_admin(admin, store):
    if os.path.islink(admin) or \
            any(item.name not in ADMIN_FILES and not empty_marker(item) for item in Path(admin).iterdir()) or \
            any(not item.is_dir() for item in Path(admin, "refs").rglob("*")) or \
            any(not item.is_dir() and item != Path(admin, "logs", "HEAD") for item in Path(admin, "logs").rglob("*")) or \
            Path(admin, "commondir").read_bytes() != b"../..\n":
        raise Hold("a linked worktree holds an operation in progress or unfamiliar state")


def removable_units(root, kept):
    """What of `root` to remove: all of it when nothing inside is kept, else the largest entries holding nothing kept."""
    if root in kept:
        return []
    ancestors = set()
    for path in kept:
        while path != root and path.startswith(root + os.sep):
            path = os.path.dirname(path)
            ancestors.add(path)
    if root not in ancestors:
        return [root]
    units, folders = [], [root]
    while folders:
        with os.scandir(folders.pop()) as entries:
            for entry in entries:
                if entry.path in kept:
                    continue
                (folders if entry.path in ancestors else units).append(entry.path)
    return sorted(units)


def remove_tree(folder):
    """Delete `folder`, following no link; folders without write permission are given it first."""
    for directory, dirs, _ in os.walk(folder):
        for name in dirs:
            path = os.path.join(directory, name)
            if not os.path.islink(path):
                mode = os.lstat(path).st_mode
                if mode & stat.S_IRWXU != stat.S_IRWXU:
                    os.chmod(path, stat.S_IMODE(mode) | stat.S_IRWXU)
    shutil.rmtree(folder)


def file_signatures(root):
    """Every non-directory under `root`, `.git` pointers included."""
    cut = within(root)
    return {file[cut:]: entry_signature(os.lstat(file)) for file in tree_files(root)}


def judge_tree(root, owned, tracked=(), former=()):
    """What of the folder `root` may go: (units to remove, {kept folder: why}, its stat signature)."""
    top = os.fspath(root)
    if root.resolve() != root or not root.is_dir():
        raise Hold("not a plain folder")
    require_no_mounts(root, root.parent)
    if any(pane == root or root in pane.parents for pane in owned.panes):
        raise Hold("a tmux pane is inside it")
    sockets = []
    for file in tree_files(root):
        mode = os.lstat(file).st_mode
        if stat.S_ISFIFO(mode):
            raise Hold(FIFO)
        if stat.S_ISSOCK(mode):
            sockets.append(file[within(root):])
        elif not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
            raise Hold("has a special file")
    require_dead_sockets(top, sockets)
    require_unused(root)
    signature = file_signatures(root)
    problems = repository_problems(root, former)
    kept = set(problems) | {os.path.join(top, rel) for rel in tracked}
    return removable_units(top, kept), problems, signature


def remove_units(root, units, signature, name, staging_base):
    """Move `units` out of `root` together, look again, then delete. Anything that changed puts them all back."""
    top = os.fspath(root)
    recovery_folder(staging_base)
    staging = Path(tempfile.mkdtemp(dir=staging_base, prefix=f"{name}."))
    moved = []
    try:
        for unit in units:
            held = staging / os.path.relpath(unit, os.path.dirname(top))
            held.parent.mkdir(parents=True, exist_ok=True)
            rename_no_replace(unit, held)
            moved.append((unit, held))
        require_no_mounts(staging, staging_base)
        require_unused(staging)
        for unit, held in moved:
            rel = os.path.relpath(unit, top)
            before = {key: value for key, value in signature.items()
                      if rel == "." or key == rel or key.startswith(rel + os.sep)}
            if os.path.isdir(held) and not os.path.islink(held):
                prefix = "" if rel == "." else rel + os.sep
                after = {prefix + key: value for key, value in file_signatures(held).items()}
            else:
                after = {rel: entry_signature(os.lstat(held))}
                # renaming the entry itself changes its ctime
                before = {key: value[:4] + value[5:] for key, value in before.items()}
                after = {key: value[:4] + value[5:] for key, value in after.items()}
            if before != after:
                raise Hold("changed while it was being checked")
    except BaseException:
        for unit, held in reversed(moved):
            try:
                rename_no_replace(held, unit)
            except OSError as error:
                print(f"notes-task: could not put back {unit}; it is at {held}: {error}", file=sys.stderr)
        remove_empty_tree(staging)
        raise
    verified = staging.with_name(staging.name + ".verified")
    staging.rename(verified)
    remove_tree(verified)


class ExpiryMemory:
    """Whose turn it is, and what has already been listed as kept. No removal relies on it."""

    def __init__(self, writes):
        self.file, self.writes, self.items = PUBLISH_LOCK.with_name("expiry-state.json"), writes, {}
        try:
            loaded = json.loads(self.file.read_text())
            self.items = {key: item for key, item in loaded.items() if isinstance(item, dict)}
        except (OSError, ValueError, AttributeError):
            pass

    def turn(self, key):
        turn = self.items.get(key, {}).get("turn")
        return turn if type(turn) is int else 0

    def listed(self, key):
        return self.items.get(key, {}).get("listed")

    def mark_listed(self, key, digest):
        self.items.setdefault(key, {})["listed"] = digest
        self.save()

    def take_turn(self, key):
        self.items.setdefault(key, {})["turn"] = 1 + max((self.turn(k) for k in self.items), default=0)
        self.save()

    def give_back(self, key, turn):
        self.items.setdefault(key, {})["turn"] = turn
        self.save()

    def first_listing(self, key, reason):
        item = self.items.setdefault(key, {})
        if item.get("kept") == reason:
            return False
        item["kept"] = reason
        self.save()
        return True

    def save(self):
        if not self.writes:
            return
        temporary = self.file.with_name(f"{self.file.name}.{os.getpid()}")
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps({k: v for k, v in self.items.items() if os.path.lexists(k)}))
            os.replace(temporary, self.file)
        except OSError:
            temporary.unlink(missing_ok=True)


def log_retention(line):
    try:
        log = PUBLISH_LOCK.with_name("retention.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", errors="backslashreplace") as handle:
            handle.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S%z')} {line}\n")
    except OSError:
        pass


def retired_tracked(path, entry, owned):
    """The names tracked under tmp/ of a retired checkout that is clean, published and unowned; raises Hold else."""
    reclaim_hold(path, entry, owned)
    return [rel[len("tmp/"):] for rel in tracked_entries(path) if rel.startswith("tmp/")]


def expiry_candidates(repos):
    """(folder to judge, task name, clone, registration when it is a retired checkout's tmp/) for every store."""
    global NOTES
    found, original = [], NOTES
    try:
        for repo in repos:
            NOTES = repo
            base = repo / "tmp"
            if base.is_dir() and base.resolve() == base:
                found += [(path, path.name, repo, None) for path in sorted(base.iterdir()) if path.name != EXPIRING]
            for entry in worktrees():
                path = Path(entry["worktree"])
                if path.parent.parent == ROOT / RETIRED_DIR and (path / "tmp").is_dir() \
                        and not (path / "tmp").is_symlink():
                    found.append((path / "tmp", path.name, repo, entry))
    finally:
        NOTES = original
    return found


def expire_one(tree, name, entry, finished, listed, dry_run):
    """Remove what is proven of one folder, once an earlier run listed exactly that. `listed` is what it recorded.

    Returns (bytes, digest of what may go or None when nothing may, {kept folder: why}, proof, only listed)."""
    if entry is None:
        if tree.is_symlink() or not tree.is_dir():
            raise Hold("a loose file, not a task folder")
        proof = finished.reported(name)
        if os.path.lexists(ROOT / name):
            raise Hold("its task's worktree is still here")
        tracked = ()
    else:
        proof = finished.reported(name)
        tracked = retired_tracked(tree.parent, entry, finished.owned)
    units, problems, signature = judge_tree(tree, finished.owned, tracked, (ROOT / name,))
    size = sum(disk_bytes(unit) if os.path.isdir(unit) and not os.path.islink(unit)
               else getattr(os.lstat(unit), "st_blocks", 0) * 512 for unit in units)
    if not units:
        return 0, None, problems, proof, False
    going = [os.path.relpath(unit, tree) for unit in units]
    files = sorted((rel, value) for rel, value in signature.items()
                   if any(unit == "." or rel == unit or rel.startswith(unit + os.sep) for unit in going))
    digest = hashlib.sha256(json.dumps([sorted(going), files]).encode()).hexdigest()
    if dry_run or digest != listed:
        return size, digest, problems, proof, True
    # Judging takes a while: ownership and the task are read again before anything moves.
    Finished(strict_ownership(), finished.repos).reported(name)
    staging = (tree.parent if entry is None else ROOT) / EXPIRING
    remove_units(tree, units, signature, name, staging)
    return size, digest, problems, proof, False


def finish_stopped(repos, memory, dry_run):
    """A run stopped while deleting: what it had moved and looked at again is finished here."""
    for base in [repo / "tmp" / EXPIRING for repo in repos] + [ROOT / EXPIRING]:
        for folder in sorted(base.iterdir()) if base.is_dir() and not base.is_symlink() else []:
            if over_budget():
                return
            if not folder.name.endswith(".verified"):
                if memory.first_listing(str(folder), "left"):
                    print(f"keep {folder}: a stopped or refused expiry left files here", file=sys.stderr)
            elif not dry_run:
                try:
                    require_unused(folder)
                    remove_tree(folder)
                    log_retention(f"expire {folder}: finishing a removal a stopped run had verified")
                except (Hold, OSError) as error:
                    print(f"keep {folder}: {error}", file=sys.stderr)


def printable(text):
    """`text` with what cannot be written as UTF-8, such as a raw byte in a file name, escaped."""
    return text.encode(errors="backslashreplace").decode()


def removal_lock():
    """retirement.lock for one expiry removal: no other removal, `open` or publication runs beside it."""
    return publisher_lock(PUBLISH_LOCK.with_name("retirement.lock"), FETCH_WAIT, "expire")


def expire_locked(tree, name, repo, listed, repos):
    """Judge `tree` again from the start and remove what that proves. The caller holds retirement.lock.

    Nothing learned before the lock is used: the registration, origin's parked refs, ownership, the task and the
    keep list are all read again.
    """
    current = {str(found[0]): found for found in expiry_candidates([repo])}.get(str(tree))
    if current is None:
        raise Hold("it changed while it was being looked at")
    remote_parked_refs()
    return expire_one(tree, name, current[3], Finished(strict_ownership(), repos), listed, False)


def expire_run(owned, repos, dry_run, verbose):
    """Remove what finished tasks left in the notes clones' tmp/ and in retired checkouts' tmp/.

    A folder goes only when an earlier run on this machine recorded that it would: the first run that finds one
    only lists it. A record that cannot be read or written therefore leaves everything listed and nothing gone.

    The caller holds no other lock. Looking is slow and removes nothing, so it runs under expire.lock alone, which
    keeps two expiry runs apart; each removal also takes retirement.lock and judges its folder again under it.
    """
    if dry_run:
        return expire_folders(owned, repos, dry_run, verbose)
    try:
        only = publisher_lock(PUBLISH_LOCK.with_name("expire.lock"), phase="expire")
    except SystemExit:
        print("notes-task: nothing expired: another expiry is running")
        return
    try:
        expire_folders(owned, repos, dry_run, verbose)
    finally:
        release_publisher_lock(only)


def expire_folders(owned, repos, dry_run, verbose):
    global NOTES, PRUNE_DEADLINE
    original, PRUNE_DEADLINE = NOTES, time.monotonic() + EXPIRE_BUDGET
    memory, finished = ExpiryMemory(writes=not dry_run), Finished(owned, repos)
    removed, removed_bytes, kept, late = 0, 0, collections.Counter(), False
    listed, listed_bytes = 0, 0
    try:
        found = expiry_candidates(repos)
        if not found and not any((base / EXPIRING).is_dir() for base in [ROOT, *(repo / "tmp" for repo in repos)]):
            return
        try:
            require_deletion_platform()
            finished.keep_list()
        except (Hold, SystemExit) as hold:
            print(f"notes-task: nothing expired: {hold}", file=sys.stderr)
            return
        if dry_run:
            finish_stopped(repos, memory, dry_run)
        elif any(any(base.iterdir()) for base in (folder / EXPIRING for folder in
                                                 [ROOT, *(repo / "tmp" for repo in repos)]) if base.is_dir()):
            try:
                lock = removal_lock()
            except SystemExit as error:
                print(f"notes-task: a stopped run's files wait for the next run: {error}", file=sys.stderr)
            else:
                try:
                    finish_stopped(repos, memory, dry_run)
                finally:
                    release_publisher_lock(lock)
        candidates = sorted(found, key=lambda c: (memory.turn(str(c[0])), str(c[0])))
        for tree, name, repo, entry in candidates:
            if over_budget():
                late = True
                break
            NOTES, key = repo, str(tree)
            turn = memory.turn(key)
            memory.take_turn(key)
            problems, reason = {}, None
            try:
                recorded = memory.listed(key)
                judged = expire_one(tree, name, entry, finished, recorded, True)  # removes nothing
                if not dry_run and judged[1] is not None and judged[1] == recorded:
                    try:
                        lock = removal_lock()
                    except SystemExit as error:
                        memory.give_back(key, turn)
                        print(f"notes-task: expiry stopped, the rest wait: {error}", file=sys.stderr)
                        break
                    try:
                        # A second judgement: the hard stop allows this one as long as the first had.
                        signal.setitimer(signal.ITIMER_REAL, max(EXPIRE_BUDGET, 0) + HARD_STOP_SLACK)
                        judged = expire_locked(tree, name, repo, recorded, finished.repos)
                    finally:
                        release_publisher_lock(lock)
                size, digest, problems, proof, listing = judged
            except (SystemExit, Exception) as error:  # one folder's trouble must not stop the pass
                reason = str(error) or type(error).__name__
            else:
                if digest is not None:
                    if listing:
                        listed, listed_bytes = listed + 1, listed_bytes + size
                        memory.mark_listed(key, digest)
                    else:
                        removed, removed_bytes = removed + 1, removed_bytes + size
                    part = f"all but {len(problems)} kept folders" if problems else "all of it"
                    line = (f"{'would expire' if listing else 'expire'} {tree} ({size / 2**20:.1f}M, {part}, "
                            f"task {name}: {proof})")
                    print(printable(line))
                    if not dry_run:
                        log_retention(line)
                if problems:
                    counts = collections.Counter(problems.values())
                    reason = "keeps " + "; ".join(f"{count} x {why}" for why, count in sorted(counts.items()))
            if reason:
                kept["repositories that may hold work" if problems else reason] += 1
                first = memory.first_listing(key, reason)
                if first or verbose:
                    held = sum(disk_bytes(folder) for folder in problems if not any(
                        folder.startswith(other + os.sep) for other in problems)) if problems else None
                    if held is None and dry_run and os.path.isdir(tree) and not os.path.islink(tree):
                        held = disk_bytes(tree)
                    line = f"keep {tree}{'' if held is None else f' ({held / 2**20:.1f}M)'}: {reason}"
                    print(printable(line))
                    if not dry_run:
                        log_retention(line)
        if listed and not dry_run and not listed_marker().exists():
            try:
                if ExpiryMemory(writes=False).items:  # the listing was recorded, not only printed
                    listed_marker().write_text(time.strftime("%Y-%m-%dT%H:%M:%S%z") + "\n")
            except OSError as error:
                print(f"notes-task: expiry stays listing-only: {error}", file=sys.stderr)
    finally:
        NOTES = original
    reasons = ", ".join(f"{reason}: {count}" for reason, count in sorted(kept.items()))
    first = f"; {listed} listed to go next run, {listed_bytes / 2**20:.1f}M" if listed and not dry_run else ""
    print(printable(
        f"notes-task: {'would expire' if dry_run else 'expired'} {listed if dry_run else removed} folders of finished "
        f"tasks, {(listed_bytes if dry_run else removed_bytes) / 2**20:.1f}M{first}"
        f"{f'; kept ({reasons})' if reasons else ''}{' (dry run: nothing changed)' if dry_run else ''}"
        f"{'; time budget reached, the rest wait for the next run' if late else ''}"))


def require_no_lasting_hold(path):
    """Look for what a listing alone shows will keep the checkout, before anything is leased, measured or hashed.

    Only reasons `rebuildable_contents` keeps a clean checkout for; finding none proves nothing.
    """
    cut, links, sockets, proven = within(path), [], [], set()
    folders = collections.deque([os.fspath(path)])
    while folders:  # breadth first: a nested repository is usually found before the deep trees are listed
        with os.scandir(folders.popleft()) as entries:
            for entry in entries:
                if entry.name == ".git":
                    if len(entry.path) != cut + 4 and a_file_in(entry.path):
                        require_disposable_repositories(path, entry.path[cut:], proven)
                elif entry.is_dir(follow_symlinks=False):
                    folders.append(entry.path)
                elif entry.is_symlink():
                    if os.readlink(entry.path).startswith(str(ROOT) + os.sep):
                        links.append(entry.path[cut:])
                elif not entry.is_file(follow_symlinks=False):
                    mode = os.lstat(entry.path).st_mode
                    if stat.S_ISFIFO(mode):
                        raise lasting_hold(FIFO, path, entry.path[cut:])
                    if stat.S_ISSOCK(mode):
                        sockets.append(entry.path[cut:])
    require_dead_sockets(path, sockets)
    if links:
        # Git called the checkout clean, so a link it does not track is ignored or untracked, and either keeps it.
        tracked = tracked_entries(path)
        for rel in links:
            if rel not in tracked:
                require_disposable_link(path, rel)


def rebuildable_contents(path):
    """Raise unless every file is HEAD's exact bytes, ignored evidence, or nothing. Returns the archive plan.

    `git status` alone is not enough: clean filters and line-ending conversion can report a
    file clean while the disk holds bytes that no object has.
    """
    tracked = tracked_entries(path)
    if any(mode == "160000" for mode, _ in tracked.values()):
        raise Hold("has a submodule")
    cut = within(path)
    if unpreserved_attributes(path):
        raise lasting_hold("has extended attributes that nothing would restore", path, "")
    for directory, dirs, files in os.walk(os.fspath(path), onerror=raise_walk_error):
        for name in [*dirs, *files]:
            item = os.path.join(directory, name)
            if unpreserved_attributes(item):
                raise lasting_hold("has extended attributes that nothing would restore", path, item[cut:])
    # Before the archive plan, which would report a socket as a failure rather than a reason to keep it.
    # A bound socket can refuse connections, and no lease shows a process holding one.
    require_dead_sockets(path, [file[cut:] for file in tree_files(path) if stat.S_ISSOCK(os.lstat(file).st_mode)])
    ignored, expected = archive_plan(path)
    proven = set()
    for file in tree_files(path):
        rel = file[cut:]
        info = os.lstat(file)
        if rel == ".git" and stat.S_ISREG(info.st_mode):
            continue
        if ".git" in rel.split("/"):
            require_disposable_repositories(path, rel, proven)
        if rel in tracked:
            mode, blob = tracked[rel]
            if stat.S_ISLNK(info.st_mode) != (mode == "120000") or \
                    not (stat.S_ISLNK(info.st_mode) or stat.S_ISREG(info.st_mode)) or blob_id(file) != blob:
                hold = Hold("a tracked file differs from HEAD byte for byte")
                hold.witness = (rel, entry_signature(info))  # as it was before it was read
                raise hold
        elif stat.S_ISFIFO(info.st_mode):
            raise lasting_hold(FIFO, path, rel)
        elif rel in expected:
            if stat.S_ISLNK(info.st_mode):
                require_disposable_link(path, rel)
        elif os.path.basename(file) not in OS_CRUFT:
            raise Hold("has an untracked file")
    # An empty nested repository holds no files of its own.
    for rel in expected:
        if ".git" in rel.split("/"):
            require_disposable_repositories(path, rel, proven)
    return ignored, expected


def independent_copy(copy, source, ignored, expected):
    """True when `copy` holds the evidence itself, not links or mounts that lead back to what is being deleted."""
    wanted = {rel: item for rel, item in expected.items() if item[0] not in SKIPPED_KINDS}
    try:
        base = copy.resolve()
        if base == ROOT or ROOT in base.parents or any((base / rel).parent.resolve() != (base / rel).parent
                                                       for rel in wanted):
            return False
        # A bind mount is no link: only the object itself tells that a copy is one of the files being deleted.
        objects = {(info.st_dev, info.st_ino) for info in map(os.lstat, tree_files(source))}
        if any((info.st_dev, info.st_ino) in objects for info in ((base / rel).lstat() for rel in wanted)):
            return False
        actual = {}
        for rel in ignored:
            if expected[rel][0] not in SKIPPED_KINDS:
                actual.update(archive_manifest(base, rel))
    except (SystemExit, OSError):
        return False
    return actual == wanted


def ensure_archived(path, ignored, expected):
    """A verified copy of the ignored evidence outside recovery: the one made at retirement, or a new one."""
    if not ignored:
        return
    parent = NOTES / "tmp" / path.name
    forbidden = [ROOT, common_dir(NOTES)]
    if any(parent.resolve() == bad or bad in parent.resolve().parents for bad in forbidden):
        raise Hold("the evidence archive would sit inside what is being deleted")
    for copy in sorted(parent.iterdir()) if parent.is_dir() else []:
        if not copy.is_symlink() and copy.is_dir() and independent_copy(copy, path, ignored, expected):
            return
    if not independent_copy(archive_ignored(path), path, ignored, expected):
        raise Hold("the evidence archive cannot be verified")


def pin_checkout_state(admin, checkout, tip):
    """Keep what only this checkout's Git directory names: commits, the last commit message and the tip."""
    at = f"--git-dir={admin}"
    named = git(at, "rev-list", "--walk-reflogs", "HEAD").split()
    for name in ("ORIG_HEAD", "REBASE_HEAD", "FETCH_HEAD"):
        if (admin / name).exists():
            named += [line.split()[0] for line in (admin / name).read_text().splitlines() if line.strip()]
    keep = []
    if named:
        unreachable = set(git(at, "rev-list", *sorted(set(named)), "--not", tip, "origin/main").split())
        keep = sorted(unreachable.intersection(named))
    if (admin / "AUTO_MERGE").exists():
        keep += (admin / "AUTO_MERGE").read_text().split()[:1]  # a tree a ref can name
    for name in ("COMMIT_EDITMSG", "MERGE_RR"):
        if (admin / name).exists():
            keep.append(git(at, "hash-object", "-w", "--no-filters", str(admin / name)))
    ref = f"refs/notes-task/reclaimed/{checkout}"
    for oid in keep:
        git(at, "update-ref", f"{ref}/{oid}", oid)
    # Tells `open` this branch was reclaimed, so it rebuilds the retained tip.
    git(at, "update-ref", f"{ref}/tip", tip)


def verified_manifest(path):
    """Beside the staged checkout, never inside it: what was verified, written before anything is deleted."""
    return path.parent / f"{path.name}.verified"


def read_manifest(path, tip):
    """The record of the deletion this checkout and tip began, None when none had begun."""
    manifest = verified_manifest(path)
    if not os.path.lexists(manifest):
        return None
    try:
        if manifest.is_symlink():
            raise ValueError("a link")
        record = json.loads(manifest.read_text())
        if record["tip"] != tip or (path.exists() and record["folder"] != path.stat().st_ino):
            raise ValueError("another checkout or tip")
        holding = record["holding"]
        if Path(holding).name != holding or not holding.startswith(HOLDING_PREFIX):
            raise ValueError("a holding folder elsewhere")
        for rel in record["files"]:
            parts = rel.split("/")
            if parts[0] in ("", ".git") or ".." in parts:
                raise ValueError("a path outside the checkout")
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Hold("its deletion record does not match it")
    return record


def write_record(path, record, install):
    """Appear complete or not at all."""
    with tempfile.NamedTemporaryFile("w", dir=path.parent, prefix=".verified-", delete=False) as handle:
        json.dump(record, handle)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        install(handle.name, verified_manifest(path))
    finally:
        if os.path.lexists(handle.name):
            os.unlink(handle.name)
    descriptor = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def write_manifest(path, tip, signature):
    """Never replace or follow what already has the name."""
    write_record(path, {"tip": tip, "folder": path.stat().st_ino, "files": signature,
                        "holding": HOLDING_PREFIX + os.urandom(8).hex()}, os.link)


def linked_parent(path, rel):
    parts = rel.split("/")[:-1]
    return any((path / "/".join(parts[:end])).is_symlink() for end in range(1, len(parts) + 1))


# Files being removed wait in the recorded `.removing-*` folder beside the staged checkout, at their relative paths.
HOLDING_PREFIX = ".removing-"


def rename_no_replace(source, target):
    """rename(2) that fails instead of discarding whatever already has the target name.

    Linux has renameat2(RENAME_NOREPLACE) and macOS renamex_np(RENAME_EXCL); a test-then-rename
    would lose the attributes of an empty folder that arrives between the two steps.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    at_cwd, no_replace, exclusive = -100, 1, 4
    if hasattr(libc, "renameat2"):  # found by name: a test may pose as another platform
        status = libc.renameat2(at_cwd, os.fsencode(source), at_cwd, os.fsencode(target), no_replace)
    else:
        status = libc.renamex_np(os.fsencode(source), os.fsencode(target), exclusive)
    if status != 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()), str(target))


def put_back(held, file):
    """Give a set-aside file its name again, never over a file that has taken it since."""
    try:
        os.link(held, file, follow_symlinks=False)
    except FileExistsError:
        if not os.path.samestat(held.lstat(), file.lstat()):
            return  # both stay
        # stopped between the two steps of an earlier return: the file already has its name
    held.unlink()


def remove_empty_tree(folder):
    if folder.is_symlink():
        return
    for directory, _, _ in os.walk(folder, topdown=False):
        try:
            os.rmdir(directory)
        except OSError:
            pass  # something is still in it


def return_quarantined(path, holding, signatures):
    """Undo the renames and seals of a run that stopped before removing what it had set aside."""
    discard_busy_probe(holding)
    if not os.path.lexists(holding):
        return
    if not holding.is_symlink() and holding.is_dir():
        for held in map(Path, list(tree_files(holding))):
            rel = held.relative_to(holding).as_posix()
            if signatures.get(rel):
                unseal(held, signatures[rel])  # also one that cannot go back and stays here
            if not linked_parent(path, rel):
                (path / rel).parent.mkdir(parents=True, exist_ok=True)
                put_back(held, path / rel)
        remove_empty_tree(holding)
    if os.path.lexists(holding):
        raise Hold(f"a file set aside during deletion cannot be put back; it is in {holding}")


def recover_staged(path, tip):
    """Return what a stopped run set aside, then the pointer; give the deletion record, if there is one."""
    record = read_manifest(path, tip)
    if record is not None:
        signatures = {**record["files"], ".git": record.get("pointer")}  # it may hold the pointer itself
        return_quarantined(path, path.parent / record["holding"], signatures)
    restore_pointer(path)
    return record


def recreate_folder(path, record):
    """Make a removed checkout's folder again. The record learns the new folder before it takes the name."""
    folder = Path(tempfile.mkdtemp(dir=path.parent, prefix=".recreating-"))
    write_record(path, {**record, "folder": folder.stat().st_ino}, os.replace)
    rename_no_replace(folder, path)  # an empty folder that arrived meanwhile is kept, not replaced


def restore_deleted(path, tip):
    """Put back the tracked files an interrupted deletion removed, with their permissions, group and mtime.

    Each file appears complete or not at all, and an existing one is never replaced.
    """
    try:
        if not path.is_dir():
            record = read_manifest(path, tip)
            if record is None:
                raise Hold("nothing records that its deletion was verified")
            recreate_folder(path, record)
        record = recover_staged(path, tip)
    except (Hold, OSError) as error:
        raise SystemExit(f"notes-task: preserving {path}: {error}")
    if record is None:
        return
    recorded = record["files"]
    tracked = tracked_entries(path, tip)
    missing = [rel for rel in recorded if rel in tracked and not os.path.lexists(path / rel)]
    for rel in missing:
        if linked_parent(path, rel):
            raise SystemExit(f"notes-task: a folder above {path / rel} is a link; restore stopped")
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".restoring-") as scratch:
        staging = Path(scratch) / "file"
        for rel in missing:
            _, mode, _, mtime, _, group = recorded[rel]
            file = path / rel
            file.parent.mkdir(parents=True, exist_ok=True)
            data = subprocess.run(["git", "-C", str(path), "cat-file", "blob", tracked[rel][1]],
                                  capture_output=True, check=True, timeout=GIT_TIMEOUT).stdout
            if stat.S_ISLNK(mode):
                os.symlink(os.fsdecode(data), staging)
                os.chown(staging, -1, group, follow_symlinks=False)
            else:
                staging.write_bytes(data)
                os.chown(staging, -1, group)
                os.chmod(staging, stat.S_IMODE(mode))  # after chown, which clears set-id bits
            os.utime(staging, ns=(mtime, mtime), follow_symlinks=False)
            os.link(staging, file, follow_symlinks=False)
            staging.unlink()
    verified_manifest(path).unlink()


def publish_pointer(path, content):
    """Give `path` a complete `.git` pointer or none, never replacing one that is there."""
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pointer-", delete=False) as handle:
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        os.chmod(handle.name, 0o644)
        os.link(handle.name, path / ".git")
    finally:
        os.unlink(handle.name)


def restore_pointer(path):
    """Give a staged checkout its `.git` pointer back when a stopped removal left the folder without it."""
    if path.is_dir() and not os.path.lexists(path / ".git"):
        publish_pointer(path, os.fsencode(f"gitdir: {registered_admin(path)}\n"))


def remove_emptied_folder(path, admin, holding, tip):
    """Remove the folders of a checkout with no file left. The pointer goes last and comes back if it cannot."""
    for directory, _, _ in os.walk(path, topdown=False, onerror=raise_walk_error):
        if unpreserved_attributes(directory):
            raise Hold("has extended attributes that nothing would restore")
        if Path(directory) != path:
            os.rmdir(directory)  # refuses anything that still holds a file, a new .DS_Store included
    pointer = path / ".git"
    signature = entry_signature(pointer.lstat())
    content = pointer.read_bytes()
    if Path(os.path.normpath(path / os.fsdecode(content).removeprefix("gitdir:").strip())) != admin:
        raise Hold("its Git pointer names something else")
    if sys.platform == "darwin":  # where the pointer is sealed: a stopped run reads its permissions here
        write_record(path, {**read_manifest(path, tip), "pointer": signature}, os.replace)
    try:
        unlink_unchanged(pointer, signature, holding / ".git", busy_probe(holding))
        os.rmdir(path)
    except OSError:
        if not os.path.lexists(pointer):
            publish_pointer(path, content)
        raise
    finally:
        remove_empty_tree(holding)


def finish_reclaim(path, tip):
    """Drop the registration of a checkout with no file left, keeping what its Git directory names now.

    The record alone only says deletion was meant to happen: the empty tree says it did.
    """
    require_deletion_platform()
    if path.resolve() != path:
        raise Hold("unexpected layout")
    require_no_mounts(path.parent)
    holding = path.parent / read_manifest(path, tip)["holding"]
    remove_empty_tree(holding)
    remove_empty_tree(bundle_probes(holding))
    if any(map(os.path.lexists, (holding, busy_probe(holding), bundle_probes(holding)))) or \
            path.is_dir() and any(file != os.path.join(path, ".git") for file in tree_files(path)):
        raise OSError("a file appeared or changed during deletion and is kept; `open` restores the rest")
    admin = registered_admin(path)
    require_quiet_admin(admin, tip)
    pin_checkout_state(admin, path.name, tip)
    if path.is_dir():
        restore_pointer(path)
        remove_emptied_folder(path, admin, holding, tip)
    git("worktree", "remove", str(path))  # the folder is gone, so this only drops the registration
    verified_manifest(path).unlink(missing_ok=True)
    for folder in (path.parent, ROOT / RETIRED_DIR / path.parent.name):
        try:
            folder.rmdir()
        except OSError:
            pass


def busy_probe(holding):
    """The second name a file gets while macOS checks that nothing has it open: beside the holding folder,
    so a stopped run never returns it into the checkout."""
    return holding.with_name(holding.name + ".probe")


def bundle_probes(holding):
    """Where that second name goes for a file macOS gives one only inside an app bundle: a folder beside the
    holding folder, at the file's relative path, which is how `put_back` returns such a file."""
    return holding.with_name(holding.name + ".probes")


def bundle_probe(held, probe):
    holding = probe.parent / held.relative_to(probe.parent).parts[0]
    return bundle_probes(holding) / held.relative_to(holding)


def discard_busy_probe(holding):
    """Drop a stopped run's second name for a file that still has its own; an only name stays."""
    probe, probes = busy_probe(holding), bundle_probes(holding)
    names = [probe] if os.path.lexists(probe) else []
    if os.path.lexists(probes):
        if probes.is_symlink() or not probes.is_dir():
            raise Hold(f"a file set aside during deletion cannot be put back; it is in {probes}")
        names += map(Path, list(tree_files(probes)))
    for name in names:
        if name.is_symlink() or not name.is_file() or name.lstat().st_nlink < 2:
            raise Hold(f"a file set aside during deletion cannot be put back; it is in {name}")
        name.unlink()
    remove_empty_tree(probes)
    if os.path.lexists(probes):
        raise Hold(f"a file set aside during deletion cannot be put back; it is in {probes}")


WRITE_BITS = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH


def set_mode(file, signature, change):
    """Give `file` the mode `change(mode now)` if it is still the regular file `signature` describes, whatever its mode.

    Through a descriptor that follows no link, closed again before anything asks whether the file is in use.
    """
    descriptor = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_ino != signature[0]:
            raise Hold("a file was replaced during deletion")
        wanted = change(info)
        if wanted != info.st_mode:
            os.fchmod(descriptor, stat.S_IMODE(wanted))
            if os.fstat(descriptor).st_mode != wanted:
                raise Hold("a file's permissions did not change as asked")
        return wanted
    finally:
        os.close(descriptor)


def seal(held, signature):
    """Take write permission off a file set aside for deletion (macOS), and return the mode it has until then.

    An open for writing that starts after this is refused by any name, folder descriptor or inode path. This
    narrows the time in which a finished save can be lost; it does not close it. Still possible: an open already
    under way when the permission goes, a process that gives the permission back or is root, and another file
    renamed over `held` after the last comparison. A file with a second name is not sealed, since the mode is
    shared with that name: a save through `held` is then still in the file under the other name.
    """
    def sealed(info):
        if info.st_mode != signature[1]:
            raise Hold("a file was replaced during deletion")
        return info.st_mode if info.st_nlink > 1 else info.st_mode & ~WRITE_BITS

    try:
        return set_mode(held, signature, sealed)
    except OSError as error:
        raise Hold(f"a file's write permission cannot be taken away ({error.strerror})")


def unseal(held, signature):
    """Give a file that is kept after all the permissions recorded in `signature`, if the seal is all that changed."""
    if sys.platform != "darwin":
        return
    info = held.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_ino != signature[0] \
            or info.st_mode != signature[1] & ~WRITE_BITS or info.st_mode == signature[1]:
        return  # never sealed, or someone else's change, which stays as it is
    try:
        set_mode(held, signature, lambda _: signature[1])
    except (Hold, OSError) as error:
        raise Hold(f"a file set aside during deletion cannot be given its permissions back; it is in {held} ({error})")


def require_closed(held, probe):
    """Prove that no process, of any account, has `held` open or mapped (macOS).

    A second name is removed with AT_NODELETEBUSY, leaving `held`, a name in a private folder that
    nothing else has. A write through an open that ended before this lands before the comparison
    that follows. `seal`, called first, refuses most opens that could write after it, and names the rest.
    """
    try:
        os.link(held, probe, follow_symlinks=False)
    except OSError as error:
        if error.errno != errno.EPERM:
            raise
        # macOS refuses some files of an app bundle (`X.app/Contents/PkgInfo`, those under `*.lproj` and
        # `_CodeSignature`, as in a browser a test downloaded) any other name than their own inside a bundle.
        probe = bundle_probe(held, probe)
        probe.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.link(held, probe, follow_symlinks=False)
        except OSError as error:
            if error.errno != errno.EPERM:
                raise
            raise Hold("macOS refuses a file a second name, so nothing shows that it is closed")
    try:
        unlink_unless_busy(probe)
    except OSError as error:
        probe.unlink()  # `held` still names the file
        if error.errno == errno.EBUSY:
            raise Hold("a process has a file open")
        raise


def unlink_unchanged(file, signature, held, probe):
    """Unlink `file` only while it is still the object that was verified.

    It moves to `held` first, so what is checked is what gets removed even if another file
    was saved over the old name. A regular file is also held under a write lease on Linux, so an
    open that arrived meanwhile shows as a broken lease and is given its file back; on macOS it loses
    its write permission and is proven closed before the comparison, and its removal is refused while
    anything has it open. A file that is kept gets its permissions back before its name.
    """
    info = file.lstat()
    if entry_signature(info) != signature:
        return
    regular = stat.S_ISREG(info.st_mode)
    leased = regular and sys.platform != "darwin"
    lease = write_lease(file) if leased else nullcontext()
    with lease as descriptor:
        if descriptor is not None and entry_signature(os.fstat(descriptor)) != signature:
            return
        held.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            rename_no_replace(file, held)
        except FileExistsError:
            raise Hold("something already has the name a file is set aside under")
        mode = signature[1]
        try:
            if regular and not leased:
                mode = seal(held, signature)  # first, so that an open from before it shows in the proof
                require_closed(held, probe)
            moved = entry_signature(held.lstat())
            expected = [signature[0], mode, *signature[2:]]
            if moved[:4] + moved[5:] != expected[:4] + expected[5:]:  # renaming and linking change ctime
                raise Hold("a file was replaced during deletion")
            if unpreserved_attributes(held):  # written by name since the check; no name leads here now
                raise Hold("has extended attributes that nothing would restore")
            if descriptor is not None and fcntl.fcntl(descriptor, F_GETLEASE) != fcntl.F_WRLCK:
                raise Hold("a process opened a file during deletion")
            if regular and not leased:
                try:
                    unlink_unless_busy(held)
                except OSError as error:
                    if error.errno == errno.EBUSY:
                        raise Hold("a process opened a file during deletion")
                    raise
            else:
                held.unlink()
        except BaseException:
            for second in (probe, bundle_probe(held, probe)):
                if os.path.lexists(second) and os.path.lexists(held) \
                        and os.path.samestat(second.lstat(), held.lstat()):
                    second.unlink()  # stopped between the two steps of the proof
            if os.path.lexists(held):
                unseal(held, signature)
                put_back(held, file)
            raise


def delete_checkout(path, verified, tip):
    """Unlink only what was verified and is still unchanged, then drop the registration."""
    tracked = tracked_entries(path, tip)
    holding = path.parent / read_manifest(path, tip)["holding"]
    holding.mkdir(mode=0o700, exist_ok=True)
    if holding.is_symlink():
        raise Hold("unexpected layout")
    try:
        # Archived evidence first, so a stop leaves the files Git can rebuild.
        for rel, signature in sorted(verified.items(), key=lambda item: item[0] in tracked):
            file = path / rel
            if not linked_parent(path, rel) and os.path.lexists(file):
                unlink_unchanged(file, signature, holding / rel, busy_probe(holding))
    finally:
        remove_empty_tree(holding)
        remove_empty_tree(bundle_probes(holding))
    finish_reclaim(path, tip)


def repair_recovery(repos, may_change):
    """A reclaim killed inside `git worktree move` leaves the folder moved and Git still naming the old path.

    Only reclaim's own moves, into or out of staging, are repaired, and only of a checkout that
    `may_change(folder, registration)` accepts; any other mismatch stays held.
    """
    admins = {common_dir(repo) / "worktrees": repo for repo in repos if repo.is_dir()}
    for container in recovery_containers():
        for path in container.iterdir():
            pointer = path / ".git"
            if path.resolve() != path or pointer.is_symlink() or not pointer.is_file():
                continue
            admin = Path(os.path.normpath(path / pointer.read_text(errors="replace").strip()
                                          .removeprefix("gitdir:").strip()))
            repo = admins.get(admin.parent.resolve())
            if repo is None or admin.is_symlink() or (admin / "gitdir").is_symlink() \
                    or not (admin / "gitdir").is_file():
                continue
            recorded = Path(os.path.normpath(admin / (admin / "gitdir").read_text().strip()))
            retired, staged = (base / path.parent.name / path.name for base in (ROOT / RETIRED_DIR, reclaim_staging()))
            moved_from = {retired: staged, staged: retired}.get(path)
            if moved_from and recorded == moved_from / ".git" and not recorded.exists():
                entry = {"branch": (admin / "HEAD").read_text().removeprefix("ref:").strip()}
                if (admin / "locked").exists():
                    entry["locked"] = ""
                try:
                    require_no_mounts(path.parent)
                    require_no_mounts(moved_from.parent)
                except Hold:
                    continue
                if not (may_change(path, entry) and may_change(moved_from, entry)):
                    continue
                git("worktree", "repair", str(path), cwd=repo)


def recovery_folder(folder):
    """Make a folder inside recovery, refusing one that any link redirects."""
    if folder.resolve() != folder:
        raise Hold("unexpected layout")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)


def move_within_recovery(path, destination):
    recovery_folder(destination.parent)
    require_no_mounts(path.parent)  # a mount at either end would take the checkout, or its Git registration, with it
    require_no_mounts(destination.parent)
    if os.path.lexists(destination):
        raise Hold("unexpected layout")
    git("worktree", "move", str(path), str(destination))


# Raised when reclaim learns to free what it used to keep, so holds remembered before that are judged again.
RECLAIM_RULES = 3


class ReclaimMemory:
    """What earlier runs learned about recovery checkouts: whose turn it is, and what keeps one for good.

    It can put a checkout later in line or keep it, and nothing else: no deletion relies on it. A file that
    cannot be read is an empty memory. A dry run reads it and writes nothing.
    """

    def __init__(self, writes):
        self.file, self.writes, self.items = PUBLISH_LOCK.with_name("reclaim-state.json"), writes, {}
        try:
            loaded = json.loads(self.file.read_text())
        except (OSError, ValueError):
            return
        if isinstance(loaded, dict):
            self.items = {key: item for key, item in loaded.items() if isinstance(item, dict)}

    def item(self, path):
        # The same checkout while it is staged for deletion.
        return self.items.setdefault(f"{path.parent.name}/{path.name}", {})

    def turn(self, path):
        turn = self.item(path).get("turn")
        return turn if type(turn) is int else 0

    def take_turn(self, path):
        """Send `path` to the back of the line, before it is looked at: a run stopped during it moves on too."""
        previous = self.turn(path)
        self.item(path)["turn"] = 1 + max((t for t in (i.get("turn") for i in self.items.values())
                                           if type(t) is int), default=0)
        self.save()
        return previous

    def give_back(self, path, turn):
        self.item(path)["turn"] = turn
        self.save()

    def remember(self, path, tip, hold):
        rel, signature = hold.witness
        try:
            folder = path.lstat().st_ino
        except OSError:
            return
        self.item(path)["hold"] = {"reason": str(hold), "rules": RECLAIM_RULES, "tip": tip, "folder": folder,
                                   "entry": rel, "signature": signature}
        self.save()

    def require_no_remembered_hold(self, path, tip):
        """Keep the checkout while it is the same one, at the same tip, and what kept it last time is untouched."""
        record = self.item(path).get("hold")
        try:
            rel = record["entry"]
            stands = (record["rules"] == RECLAIM_RULES and record["tip"] == tip
                      and record["folder"] == path.lstat().st_ino
                      and not linked_parent(path, rel)
                      and entry_signature(os.lstat(os.path.join(path, rel))) == record["signature"])
            reason = str(record["reason"])
        except (OSError, TypeError, KeyError, ValueError, AttributeError):
            return
        if stands:
            hold = Hold(reason)
            hold.remembered = True
            raise hold

    def save(self):
        if not self.writes:
            return
        bases = (ROOT / RETIRED_DIR, reclaim_staging())
        kept = {key: item for key, item in self.items.items() if item and any((base / key).exists() for base in bases)}
        temporary = self.file.with_name(f"{self.file.name}.{os.getpid()}")
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(kept))
            os.replace(temporary, self.file)
        except OSError:
            temporary.unlink(missing_ok=True)


def reclaim_checkout(path, entry, owned, dry_run, relocated=lambda old, new: None, memory=None):
    """Delete one recovery checkout and return its size, or raise Hold and leave it rebuildable."""
    require_deletion_platform(None if dry_run else reclaim_staging())  # a dry run writes nothing, not even a probe
    if path.resolve() != path:
        raise Hold("unexpected layout")
    reclaim_owner_hold(path, entry, owned)  # before anything about a checkout someone holds is changed
    tip = entry.get("HEAD", "")
    staged = path.parent.parent == reclaim_staging()
    if memory and not staged:
        memory.require_no_remembered_hold(path, tip)  # before the look for mounts, which walks it on macOS
    require_no_mounts(path.parent)  # before anything is restored or removed through one
    if staged:
        # An interrupted run is never finished from what it recorded: the checkout is given back whole
        # and judged again from the start, like any other.
        if not path.is_dir():
            raise Hold("its folder is gone; `open` restores it")
        if dry_run:
            raise Hold("an interrupted deletion is restored by `open` or a real reclaim")
        returned = ROOT / RETIRED_DIR / path.parent.name / path.name
        reclaim_owner_hold(returned, entry, owned)  # a claim on the place it returns to holds it as well
        require_no_mounts(returned.parent)  # before restoring changes anything
        try:
            restore_deleted(path, tip)
        except SystemExit as error:
            raise Hold(str(error))
        staging = path.parent
        move_within_recovery(path, returned)
        relocated(path, returned)
        path = returned
        try:
            staging.rmdir()
        except OSError:
            pass  # a stopped run's temporary files or someone else's folder stay where they are
        if memory:
            memory.require_no_remembered_hold(path, tip)
    reclaim_hold(path, entry, owned)
    require_no_lasting_hold(path)
    require_unused(path)
    signature = stat_signature(path)
    ignored, expected = rebuildable_contents(path)
    size = disk_bytes(path, bounded=True)
    if size is None:
        raise OutOfTime("the time budget ran out before it was measured")
    if dry_run:
        return size
    ensure_archived(path, ignored, expected)
    # Hashing and archiving take a while: ownership, age and Git state are read again before anything moves.
    reclaim_hold(path, entry, strict_ownership())
    container = path.parent
    retired_at = container.stat()
    staged = reclaim_staging() / container.name / path.name
    require_no_mounts(reclaim_staging())
    move_within_recovery(path, staged)
    try:
        # Nothing can reach it by the old path now, so what these see is final. A mount can show the very
        # same files, which no signature or lease check can tell apart: look before the first write.
        require_no_mounts(staged.parent)
        require_unused(staged)
        if stat_signature(staged) != signature:
            raise Hold("changed while it was being checked")
    except BaseException:
        move_within_recovery(staged, path)
        staged.parent.rmdir()
        os.utime(container, ns=(retired_at.st_atime_ns, retired_at.st_mtime_ns))
        raise
    write_manifest(staged, tip, signature)
    delete_checkout(staged, signature, tip)
    return size


def clear_git_overrides():
    """Variables such as GIT_INDEX_FILE would make Git answer about another repository than the one deleted."""
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"):
        os.environ.pop(name, None)


def reclaim_run(owned, repos, dry_run, verbose, freed_branches=None):
    """Free recovery checkouts, whichever has waited longest for a look first; returns True when one could not be
    handled.

    `freed_branches` collects {clone: branches} of the checkouts that went, or in a dry run would."""
    global NOTES, PRUNE_DEADLINE
    if not (ROOT / RETIRED_DIR).is_dir():
        return False
    clear_git_overrides()
    original, PRUNE_DEADLINE = NOTES, time.monotonic() + RECLAIM_BUDGET
    registered, reasons = {}, {}
    freed, freed_bytes, failed, late = 0, 0, False, False
    deletes = not dry_run and (sys.platform.startswith("linux") or sys.platform == "darwin")
    verb = "would reclaim" if dry_run else "reclaim"
    try:
        def free_to_repair(folder, entry):
            try:
                reclaim_owner_hold(folder, entry, owned)
            except Hold:
                return False
            return True

        if deletes:
            repair_recovery(repos, free_to_repair)
        for repo in repos:
            NOTES = repo
            try:
                if repo != original and os.environ.get("NOTES_TASK_PRUNE_REPOS") and original.is_dir() \
                        and common_dir(repo) == common_dir(original):
                    continue  # an agent "clone" sharing the operator's Git directory is not a separate scope
                if deletes:  # only what origin holds right now counts as published or parked
                    # One FETCH_HEAD and origin/main per clone, shared with syncdots.
                    with fetch_lock("reclaim", cleanup_fetch_wait()):
                        git("fetch", "--quiet", "origin", "+refs/heads/main:refs/remotes/origin/main")
                remote_parked_refs()
            except SystemExit as error:
                print(f"notes-task: skipped {repo.name} (reclaiming): {error}", file=sys.stderr)
                failed = True
                continue
            for entry in worktrees():
                path = Path(entry["worktree"])
                if path.parent.parent in (ROOT / RETIRED_DIR, reclaim_staging()):
                    registered[path] = (repo, entry)
        memory = ReclaimMemory(writes=not dry_run)
        pending = sorted(registered, key=lambda p: (p.parent.parent != reclaim_staging(), memory.turn(p),
                                                    p.parent.stat().st_mtime if p.parent.is_dir() else 0, str(p)))
        moved, fresh = {}, True
        for path in pending:
            if over_budget():
                late = True
                break
            repo, entry = registered[path]
            NOTES = repo
            turn, first = memory.take_turn(path), fresh
            fresh = False
            try:
                size = reclaim_checkout(path, entry, owned, dry_run, moved.__setitem__, memory)
            except Hold as hold:
                reasons[path] = str(hold)
                if hold.remembered:
                    fresh = first  # it took none of the budget
                    memory.give_back(path, turn)
                elif isinstance(hold, OutOfTime) and not first:
                    memory.give_back(path, turn)  # it had only what others left: next time it has the whole budget
                elif hold.witness:
                    memory.remember(moved.get(path, path), entry.get("HEAD", ""), hold)
                continue
            except (SystemExit, OSError, subprocess.SubprocessError) as error:
                print(f"keep retired {path.name}: {error}", file=sys.stderr)
                reasons[path], failed = "failed", True
                continue
            path = moved.get(path, path)
            if freed_branches is not None:
                freed_branches.setdefault(repo, set()).add(entry["branch"].removeprefix("refs/heads/"))
            freed, freed_bytes = freed + 1, freed_bytes + size
            print(f"{verb} {path.name} ({entry['branch'].removeprefix('refs/heads/')}, {size / 2**20:.1f}M)")
    finally:
        NOTES = original
    for path, reason in reasons.items():
        if reason == "has uncommitted changes":
            print(f"keep dirty retired {path.name}: {reason}", file=sys.stderr)
        if verbose:
            print(f"keep retired {path.name}: {reason}")
    counts = collections.Counter(reasons.values())
    held = ", ".join(f"{reason}: {count}" for reason, count in sorted(counts.items()))
    print(f"notes-task: {verb} {freed} of {len(registered)} retired checkouts, {freed_bytes / 2**20:.1f}M"
          f"{f'; kept ({held})' if held else ''}"
          f"{' (dry run: nothing changed)' if dry_run else ''}"
          f"{'; time budget reached, the rest wait for the next run' if late else ''}")
    return failed


def prune_switch():
    """Why cleanup is off, or None when it runs: it does unless NOTES_TASK_ENABLE_PRUNE=0.

    Any other value but 1 also holds it, so a mistyped opt-out never deletes.
    """
    value = os.environ.get("NOTES_TASK_ENABLE_PRUNE", "")
    if value in ("", "1"):
        return None
    if value == "0":
        return "off (NOTES_TASK_ENABLE_PRUNE=0)"
    return "held (NOTES_TASK_ENABLE_PRUNE must be 0 or 1)"


def cmd_reclaim(args):
    off = None if args.dry_run else prune_switch()
    if off:
        print(f"notes-task: reclaim {off}")
        return 0
    repos = prune_repos()
    if repos is None:
        print("notes-task: unknown NOTES_TASK_PRUNE_REPOS value (only 'agent' is supported); reclaim held",
              file=sys.stderr)
        return 1
    clear_git_overrides()

    def run():
        return 1 if reclaim_run(strict_ownership(), repos, args.dry_run, args.verbose) else 0

    return under_hard_stop("reclaim", RECLAIM_BUDGET, run)


class HardStop(BaseException):
    """Raised by the prune alarm; not an Exception so per-repo handlers cannot swallow it."""


def under_hard_stop(name, budget, run):
    """Run under a hard alarm so a blocking call cannot hold the worker past its budget."""
    def hard_stop(signum, frame):
        raise HardStop()

    previous = signal.signal(signal.SIGALRM, hard_stop)
    signal.setitimer(signal.ITIMER_REAL, max(budget, 0) + HARD_STOP_SLACK)
    try:
        return run()
    except HardStop:
        print(f"notes-task: {name} exceeded its hard time limit in a blocking call; stopped (checkouts kept)",
              file=sys.stderr)
        return 1
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def cmd_prune(args):
    fetched = []  # prune_run adds (ownership, clones) once every clone was brought up to date
    real = not args.dry_run and prune_switch() is None
    with retirement_lock(phase="prune") if real else nullcontext():
        status = under_hard_stop("prune", PRUNE_BUDGET, partial(prune_run, args, fetched))
    if fetched and not args.no_expire:  # a clone that could not be fetched may hold an old keep list
        under_hard_stop("expiry", EXPIRE_BUDGET, partial(expire_run, *fetched[0], args.dry_run, args.verbose))
    return status


def cmd_expire(args):
    off = None if args.dry_run else prune_switch()
    if off:
        print(f"notes-task: expiry {off}")
        return 0
    repos = prune_repos()
    if repos is None:
        print("notes-task: unknown NOTES_TASK_PRUNE_REPOS value (only 'agent' is supported); expiry held",
              file=sys.stderr)
        return 1
    clear_git_overrides()

    def run():
        global NOTES
        original = NOTES
        try:
            for repo in repos:
                NOTES = repo
                try:
                    if not args.dry_run:
                        with fetch_lock("expire", FETCH_WAIT):
                            git("fetch", "--quiet", "origin")
                    remote_parked_refs()
                except SystemExit as error:  # it may hold an old keep list
                    print(f"notes-task: nothing expired: {repo.name}: {error}", file=sys.stderr)
                    return 1
        finally:
            NOTES = original
        expire_run(strict_ownership(), repos, args.dry_run, args.verbose)
        return 0

    return under_hard_stop("expiry", EXPIRE_BUDGET, run)


def prune_run(args, fetched):
    global NOTES, PRUNE_DEADLINE
    off = None if args.dry_run else prune_switch()
    if off:
        print(f"notes-task: pruning {off}")
        return 0
    repos = prune_repos()
    if repos is None:
        print("notes-task: unknown NOTES_TASK_PRUNE_REPOS value (only 'agent' is supported); pruning held",
              file=sys.stderr)
        return 1
    clear_git_overrides()  # before any fetch: a redirected one must not count as this clone's
    scoped = bool(os.environ.get("NOTES_TASK_PRUNE_REPOS"))
    original = NOTES
    PRUNE_DEADLINE = time.monotonic() + PRUNE_BUDGET

    owned = strict_ownership()
    verb = "would retire" if args.dry_run else "retired"
    stats = {"worktrees_seen": 0, "worktrees": 0, "orphans": 0, "parked": 0, "failed": 0,
             "kept": collections.Counter()}
    failed, pruned = False, []
    try:
        for repo in repos:
            NOTES = repo
            try:
                repo_failed, retiring = prune_repo(args, owned, stats)
                failed |= repo_failed
                pruned.append((repo, retiring))
            except SystemExit as error:
                print(f"notes-task: skipped {repo.name} (retiring): {error}", file=sys.stderr)
                stats["failed"] += 1
                failed = True
    finally:
        NOTES = original
    blobs = None
    for path in ([] if scoped else orphans()):
        if over_budget():
            stats["budget"] = True
            stats["kept"]["prune time budget exhausted"] += 1
            continue
        candidate = RemovalCandidate("orphan", path)
        if removal_hold(candidate, owned=owned):
            continue
        blobs = published_blobs() if blobs is None else blobs
        try:
            require_matching_leftovers(candidate, lambda rel, blob: blob in blobs, "origin/main")
            if not args.dry_run:
                remove_checkout(candidate)
            print(f"{'would retire' if args.dry_run else 'retire'} orphan {path.name}")
        except (SystemExit, OSError) as error:
            print(f"keep orphan {path.name}: {error}", file=sys.stderr)
            stats["failed"] += 1
            failed = True
            continue
        stats["orphans"] += 1
    kept = sum(stats["kept"].values())
    reasons = ", ".join(f"{reason}: {count}" for reason, count in sorted(stats["kept"].items()))
    print(f"notes-task: prune scanned {len(repos)} {'repository' if len(repos) == 1 else 'repositories'} "
          f"({', '.join(repo.name for repo in repos) or 'none'}), {stats['worktrees_seen']} task "
          f"{'worktree' if stats['worktrees_seen'] == 1 else 'worktrees'}: {verb} {stats['worktrees']} "
          f"{'worktree' if stats['worktrees'] == 1 else 'worktrees'}, "
          f"{stats['orphans']} "
          f"{'orphan' if stats['orphans'] == 1 else 'orphans'}"
          f"{', ' + ('would park ' if args.dry_run else 'parked ') + str(stats['parked']) if stats['parked'] else ''}"
          f"; kept {kept}"
          f"{f' ({reasons})' if reasons else ''}; {stats['failed']} failed"
          f"{' (dry run: nothing changed); origin/main as of last fetch' if args.dry_run else ''}"
          f"{'; stopped early: prune time budget exhausted' if stats.get('budget') else ''}")
    clear_git_overrides()
    if len(pruned) == len(repos):
        fetched.append((owned, repos))
    signal.setitimer(signal.ITIMER_REAL, max(RECLAIM_BUDGET, 0) + HARD_STOP_SLACK)
    freed = {}
    failed |= reclaim_run(owned, repos, args.dry_run, args.verbose, freed)
    if not stats.get("budget"):
        # After reclaim, which drops the registrations that had these branches checked out.
        try:
            for repo, retiring in pruned:
                NOTES = repo
                failed |= prune_branches(owned, retiring | freed.get(repo, set()), args.dry_run)
        finally:
            NOTES = original
    return 1 if failed or stats.get("budget") else 0


def retention_inventory(task_ids=()):
    """Read-only local retention view; no fetch, Git mutation, or deletion authority.

    `holds` lists exactly what keeps prune from removing an item. `markers` is an
    additive note: `never_begun` means the owning akagent task is still `created`
    with no execution, so it is not a `live_owner` hold.
    """
    global NOTES
    original = NOTES
    result = {"schema": 1, "complete": True, "items": [], "errors": [],
              "publication_basis": "local origin/main; no network refresh"}
    try:
        unbegun = set()
        paths, branches = live_claims(unbegun=unbegun)
        panes = pane_paths()
        for repo in configured_repos():
            NOTES = repo
            for entry in worktrees():
                path = Path(entry["worktree"]).resolve()
                branch = entry.get("branch", "").removeprefix("refs/heads/")
                if path.parent != ROOT or not branch.startswith("docs/"):
                    continue
                task_id = path.name
                if task_ids and task_id not in task_ids:
                    continue
                holds = []
                if str(path) in paths or branch in branches:
                    holds.append("live_owner")
                if any(p == path or path in p.parents for p in panes):
                    holds.append("pane")
                if "locked" in entry:
                    holds.append("locked")
                if git("symbolic-ref", "--quiet", f"refs/heads/{branch}", check=False):
                    holds.append("symbolic_ref")
                if split_index(path):
                    holds.append("split_index")  # not read further: Git would freshen the shared index
                else:
                    if hidden_index_entries(path):
                        holds.append("index_flags")
                    if not clean(path):
                        holds.append("dirty")
                if not published_tip(entry["HEAD"]):
                    holds.append("unpublished")
                item = {"task_id": task_id, "path": str(path), "branch": branch,
                        "repository": str(repo), "holds": holds}
                if "live_owner" not in holds and (str(path) in unbegun or branch in unbegun):
                    # Informational only: prune treats this task as unowned, so it is not a hold.
                    item["markers"] = ["never_begun"]
                result["items"].append(item)
        NOTES = original
        blobs = None
        for path in orphans():
            if task_ids and path.name not in task_ids:
                continue
            blobs = published_blobs() if blobs is None else blobs
            holds = ["orphan"]
            if str(path) in paths:
                holds.append("live_owner")
            if any(p == path or path in p.parents for p in panes):
                holds.append("pane")
            if leftovers(path, lambda rel, blob: blob in blobs):
                holds.append("unpublished")
            result["items"].append({"task_id": path.name, "path": str(path), "branch": "",
                                    "repository": "", "holds": holds})
    except (SystemExit, OSError, ValueError, subprocess.SubprocessError) as error:
        result["complete"] = False
        result["errors"].append(str(error))
    finally:
        NOTES = original
    return result


def cmd_inventory(args):
    result = retention_inventory(args.task_id)
    print(json.dumps(result))
    return 0 if result["complete"] else 1


def cmd_with_fetch_lock(args):
    command = args.argv[1:] if args.argv[:1] == ["--"] else args.argv
    if not command:
        raise SystemExit("notes-task: with-fetch-lock needs a command after --")
    if fcntl is None:  # a Windows byte-range lock belongs to this process; no command can inherit it
        with fetch_lock(args.phase, args.wait):
            try:
                code = subprocess.run(command).returncode
            except KeyboardInterrupt:
                return 130
        return 128 - code if code < 0 else code
    descriptor = publisher_lock(FETCH_LOCK, LOCK_WAIT if args.wait is None else args.wait, args.phase)
    interrupted = False
    try:
        # The command and every process it starts inherit the locked file: Git under timeout(1), which keeps its
        # own process group, and the rollback after a failed pull. The lock is freed only when the last of them
        # exits, so a sync that is stopped or killed while Git writes leaves it held until that Git is done.
        # Nothing here looks up or signals a process, so a reused process ID is never at risk, and no time limit
        # can free the lock under a running Git. A process left running in the background, such as Git's
        # detached auto gc, holds it until it finishes.
        # The command stays in this terminal's foreground group so a credential or signing prompt still works.
        child = subprocess.Popen(command, pass_fds=(descriptor,))
        while True:
            try:
                code = child.wait()
                break
            except KeyboardInterrupt:  # the terminal's Ctrl-C reached the command too; report once it ends
                interrupted = True
    finally:
        release_publisher_lock(descriptor, inherited=True)
    if interrupted:
        return 130
    return 128 - code if code < 0 else code  # a signal, as a shell reports it


def task_id_arg(value):
    # The id becomes both the worktree directory name and the `docs/<id>` branch suffix,
    # so a separator or a pre-applied `docs/` prefix nests the worktree where prune cannot see it.
    if not value or value in (".", "..", ".notes-task-retired") or "/" in value or "\\" in value or value.startswith("-"):
        raise argparse.ArgumentTypeError(
            f"invalid task id {value!r}: use a single path segment without '/' (the docs/ branch prefix is added for you)")
    return value


def main():
    parser = argparse.ArgumentParser(prog="notes-task", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("open", "publish"):
        p = sub.add_parser(name)
        p.add_argument("task_id", type=task_id_arg)
        if name == "publish":
            p.add_argument("--no-prune", action="store_true",
                           help="skip managed pruning during this publication; preserve task resources and evidence")
            p.add_argument("--allow-path", action="append", default=[], metavar="PATH",
                           help="passed to check-output-paths for a dispatched task: an exact path outside its "
                                "dispatch directory that its assignment authorizes; repeatable")
    p = sub.add_parser("prune", description="Removes task worktrees and branches that origin already holds, and "
                       "parks dirty ones whose owner is gone. Set NOTES_TASK_ENABLE_PRUNE=0 to turn it off. "
                       "--dry-run previews without changing anything.")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--no-expire", action="store_true", help="leave retention expiry to `expire`")
    p.add_argument("--idle-hours", type=float, help=argparse.SUPPRESS)  # no idle window; accepted for old callers
    p = sub.add_parser("expire", description="Removes what finished tasks left in tmp/ folders, holding "
                       "retirement.lock only while it removes one (off with NOTES_TASK_ENABLE_PRUNE=0)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("inventory", help="Read-only structured retention inventory using local refs")
    p.add_argument("--task-id", action="append", default=[])
    p.add_argument("--idle-hours", type=float, help=argparse.SUPPRESS)
    p = sub.add_parser("retired", help="Read-only list of recovery checkouts with age and size")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("reclaim", help="Delete recovery checkouts Git can rebuild, keeping branches "
                       "(off with NOTES_TASK_ENABLE_PRUNE=0)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p = sub.add_parser("park", help="Push an unowned worktree's branch to origin, verify it, then remove it here")
    p.add_argument("name", help="worktree directory name under the notes worktree root")
    p.add_argument("--reason", required=True)
    p.add_argument("--legacy-branch", metavar="BRANCH",
                   help="require this exact non-docs branch on a clean linked worktree; keep the branch")
    p.add_argument("--checkpoint-dirty", action="store_true",
                   help="commit uncommitted changes to the branch before parking")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--idle-hours", type=float, help=argparse.SUPPRESS)
    p = sub.add_parser("with-fetch-lock", help="Internal (syncdots): run a command holding the lock notes-task "
                       "takes around its fetches and integration; what it starts keeps the lock until the last exits")
    p.add_argument("--wait", type=float, help="seconds to wait for the lock (default NOTES_TASK_LOCK_WAIT)")
    p.add_argument("--phase", default="syncdots", help="what the holder is doing, shown to waiters")
    p.add_argument("argv", nargs=argparse.REMAINDER, metavar="-- command ...")
    args = parser.parse_args()
    if args.command == "open":
        # A publication syncs (pull, then push) in the integration clone after releasing retirement.lock, and
        # an open fetching there meanwhile fails one of them on FETCH_HEAD or origin/main. Taking the
        # publication lock first, in publish's own order, keeps them apart without risking a deadlock.
        descriptor = publisher_lock(wait=LOCK_WAIT, phase="open")
        try:
            with retirement_lock(phase="open"):
                return cmd_open(args)
        finally:
            release_publisher_lock(descriptor)
    if (args.command == "park" and not args.dry_run) or (
            args.command == "reclaim" and not args.dry_run and prune_switch() is None):
        with retirement_lock(phase=args.command):
            return {"park": cmd_park, "reclaim": cmd_reclaim}[args.command](args)
    return {"open": cmd_open, "publish": cmd_publish, "prune": cmd_prune, "expire": cmd_expire,
            "inventory": cmd_inventory, "park": cmd_park, "retired": cmd_retired,
            "reclaim": cmd_reclaim, "with-fetch-lock": cmd_with_fetch_lock}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
