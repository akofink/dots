#!/usr/bin/env python3
"""Synchronize committed history without stashing a shared checkout's edits."""
import contextlib
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile


# Ctrl-C reaches this process as SIGINT; a sync that is cancelled any of these ways unwinds rather than dies.
STOPS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
stopping = []


def on_stop(number, frame):
    stopping.append(number)
    if len(stopping) == 1:  # a second stop must not cut short the cleanup the first one started
        raise SystemExit(128 + number)


def unwind_on_cancel():
    """A cancelled sync must unwind, not die: the index lock and scratch checkout are removed on the way out."""
    for number in STOPS:
        if signal.getsignal(number) != signal.SIG_IGN:  # a background job's shell ignores Ctrl-C for it; keep that
            signal.signal(number, on_stop)


@contextlib.contextmanager
def masked(how):
    before = signal.pthread_sigmask(signal.SIG_BLOCK, [])
    try:  # a stop delivered the instant the mask changes is raised inside this try, so the mask is still restored
        signal.pthread_sigmask(how, STOPS)
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, before)


def stops_held():
    """Hold stops until the block ends. Git started meanwhile inherits the mask, so it finishes its step and
    removes its own lock files; it is never told to ignore them, which would skip that removal."""
    return masked(signal.SIG_BLOCK)


def stops_allowed():
    """Let a stop cut this block short. Use it only inside a try whose cleanup undoes the block."""
    return masked(signal.SIG_UNBLOCK)


def git(repo, *args, env=None):
    command = ["git", "-C", str(repo), *args]
    limit = os.environ.get("DOTS_SYNC_NET_TIMEOUT")
    if limit and args[0] in ("fetch", "push"):
        # timeout(1) also stops credential helpers, which would hold the pipe open.
        command = [shutil.which("timeout") or "gtimeout", "--kill-after=10", limit, *command]
    # close_fds=False: Git inherits the notes fetch lock syncdots hands this helper, so a Git that outlives a
    # killed sync keeps the lock until it exits. Pipes Python opens are not inheritable, so none leak.
    child = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, close_fds=False)
    try:
        output = child.stdout.read()
        code = child.wait()
    except BaseException:
        # Pass the stop on and wait: timeout(1) runs Git in a process group of its own, which a terminal's Ctrl-C
        # does not reach. The child is not yet reaped, so its process ID cannot belong to another process.
        child.send_signal(stopping[0] if stopping else signal.SIGTERM)
        child.stdout.close()
        child.wait()
        raise
    finally:
        child.stdout.close()
    if code:
        raise subprocess.CalledProcessError(code, command, output)
    return output


def text(repo, *args):
    return git(repo, *args).decode().strip()


def paths(repo, *args):
    return set(filter(None, git(repo, *args).split(b"\0")))


def check_overlap(repo, old, new):
    changed = paths(repo, "diff", "--name-only", "--no-renames", "-z", old, new)
    dirty = paths(repo, "diff", "--name-only", "--no-renames", "-z")
    dirty |= paths(repo, "diff", "--cached", "--name-only", "--no-renames", "-z")
    # Include ignored files too: none belong to the synchronizer. Restrict the
    # untracked scan to incoming paths to avoid traversing the scratch checkout.
    if changed:
        dirty |= paths(repo, "--literal-pathspecs", "ls-files", "--others", "-z", "--",
                       *(os.fsdecode(p) for p in changed))
    for a in changed:
        for b in dirty:
            if a == b or a.startswith(b + b"/") or b.startswith(a + b"/"):
                raise RuntimeError("incoming/rebased changes overlap local edits: " + os.fsdecode(b))


@stops_held()
def advance(repo, branch, old, new, remote, remote_ref, outgoing=True):
    """Hold Git's index and ref locks across validation, push, and checkout.

    Two-tree read-tree carries unrelated staged and unstaged edits forward.
    Unlike a check followed by reset --keep, the prepared ref transaction keeps
    a concurrent commit from slipping between the HEAD check and ref update.
    Only the push may be cut short by a stop; until the index lock is released
    or replaced, stops wait, so it is never left behind.
    """
    index = Path(text(repo, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    lock = Path(str(index) + ".lock")
    transaction = None
    checkout_started = False
    success = False
    created = False
    try:
        fd = os.open(lock, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        created = True
        with os.fdopen(fd, "wb") as dest, index.open("rb") as source:
            shutil.copyfileobj(source, dest)
        if text(repo, "symbolic-ref", "HEAD") != branch or text(repo, "rev-parse", "HEAD") != old:
            raise RuntimeError("HEAD moved; retry after the concurrent commit")
        transaction = subprocess.Popen(
            ["git", "-C", str(repo), "update-ref", "--stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, close_fds=False)

        def send(command, expected):
            transaction.stdin.write(command + "\n")
            transaction.stdin.flush()
            if transaction.stdout.readline().strip() != expected:
                raise RuntimeError("unable to lock/update the expected branch tip")

        send("start", "start: ok")
        transaction.stdin.write(f"update {branch} {new} {old}\n")
        send("prepare", "prepare: ok")
        check_overlap(repo, old, new)
        # Explicit source and destination; never force-push or depend on
        # push.default. Rejection leaves the original checkout untouched.
        if outgoing:
            with stops_allowed():
                git(repo, "push", remote, f"{new}:{remote_ref}")
        if old != new:
            checkout_started = True
            git(repo, "read-tree", "-m", "-u", old, new,
                env={**os.environ, "GIT_INDEX_FILE": str(lock)})
        send("commit", "commit: ok")
        transaction.stdin.close()
        if transaction.wait() != 0:
            raise RuntimeError("ref transaction failed after checkout")
        os.replace(lock, index)
        success = True
    finally:
        with stops_held():
            if transaction is not None:
                if not transaction.stdin.closed:
                    try:
                        transaction.stdin.close()  # EOF aborts an uncommitted transaction.
                    except BrokenPipeError:
                        pass
                transaction.wait()
            if not success and checkout_started:
                # Do not guess a rollback after a filesystem/ref failure. Retain
                # the candidate index for explicit recovery, outside Git's lock.
                recovery_fd, recovery = tempfile.mkstemp(prefix="index.dots-sync-recovery-", dir=index.parent)
                os.close(recovery_fd)
                os.replace(lock, recovery)
                print(f"Remote push succeeded but checkout needs inspection; candidate index retained at {recovery}",
                      file=sys.stderr)
            elif created and not success:
                # After a success the lock became the index; a lock there now is another Git's.
                lock.unlink(missing_ok=True)


@stops_held()
def sync(repo, scratch_root, mode="rebase"):
    """Stops cut short only the fetch, the rebase or merge in the scratch checkout, and the push; the rest,
    removing the scratch checkout included, runs to its end first."""
    repo = Path(repo).resolve()
    branch = text(repo, "symbolic-ref", "HEAD")
    old = text(repo, "rev-parse", "HEAD")
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply", "sequencer"):
        if Path(text(repo, "rev-parse", "--path-format=absolute", "--git-path", name)).exists():
            raise RuntimeError("repository operation in progress: " + name)
    if git(repo, "ls-files", "--unmerged", "-z"):
        raise RuntimeError("unmerged index entries require owner resolution")
    remote = text(repo, "for-each-ref", "--format=%(upstream:remotename)", branch)
    remote_ref = text(repo, "for-each-ref", "--format=%(upstream:remoteref)", branch)
    if not remote or remote == "." or not remote_ref.startswith("refs/heads/"):
        raise RuntimeError("a remote branch upstream is required")
    with stops_allowed():
        git(repo, "fetch", remote)
    upstream = text(repo, "rev-parse", "@{upstream}")
    scratch_root = Path(scratch_root)
    scratch_root.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="sync-", dir=scratch_root))
    worktree = scratch / "checkout"
    try:
        git(repo, "worktree", "add", "--detach", str(worktree), old)
        with stops_allowed():
            if mode == "merge":
                # Keep local commits (and merged task branches) as ancestors.
                git(worktree, "-c", "commit.gpgSign=true", "merge", "--no-edit", "--gpg-sign", upstream)
            else:
                git(worktree, "-c", "rebase.autoStash=false", "-c", "commit.gpgSign=true",
                    "rebase", "--rebase-merges", "--gpg-sign", upstream)
            new = text(worktree, "rev-parse", "HEAD")
            # Verify every outgoing commit, including retained commits when no
            # rebase was necessary. Signing failures never reach the push.
            for commit in text(worktree, "rev-list", f"{upstream}..{new}").splitlines():
                git(worktree, "verify-commit", commit)
        advance(repo, branch, old, new, remote, remote_ref, outgoing=new != upstream)
    finally:
        if worktree.exists():
            # Only our isolated rebase scratch, never the shared checkout.
            git(repo, "worktree", "remove", "--force", str(worktree))
        shutil.rmtree(scratch)


if __name__ == "__main__":
    unwind_on_cancel()
    try:
        sync(*sys.argv[1:])
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"Deferred dirty-checkout synchronization: {exc}", file=sys.stderr)
        sys.exit(128 + stopping[0] if stopping else 1)  # cleanup that fails after a stop replaced its SystemExit
