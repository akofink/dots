#!/usr/bin/env python3
"""Warn when a claude, codex or pi link is broken or leads into temporary storage.

A reboot or a cleanup clears such a target, and every later launch then fails. An agent's test once moved the
claude link there. Prints nothing when all is well; dots-warmup-report runs it in each interactive shell.
"""
import os
from pathlib import Path
import shlex
import sys

CLIS = ("claude", "codex", "pi")
HOPS = 20


def temporary_roots(env):
    """Folders a reboot or routine cleanup may empty."""
    roots = ["/tmp", "/var/tmp", "/private/tmp", "/private/var/tmp"]
    own = env.get("TMPDIR", "").rstrip("/")
    home = os.path.realpath(env.get("HOME") or Path.home())
    # A TMPDIR that holds the home folder would condemn every link.
    if own and not (home + "/").startswith(os.path.realpath(own) + "/"):
        roots.append(own)
    return sorted({*roots, *(os.path.realpath(root) for root in roots)})


def chain(link):
    """The paths a link leads through, ending at what it names in the end."""
    path, seen = str(link), []
    while os.path.islink(path) and len(seen) < HOPS:
        path = os.path.normpath(os.path.join(os.path.dirname(path), os.readlink(path)))
        seen.append(path)
    return [*seen, os.path.realpath(link)]


def problem(link, roots):
    """What is wrong with this link, or None."""
    if not os.path.exists(link):
        return f"is broken: it points at {os.readlink(link)}"
    for path in chain(link):
        if "scratchpad" in Path(path).parts or any(path.startswith(root + "/") for root in roots):
            return f"leads into temporary storage: {path}"
    return None


def links(env):
    """Every claude, codex and pi symlink on PATH or in ~/.local/bin, which a broken one drops out of."""
    home = Path(env.get("HOME") or Path.home())
    folders = [str(home / ".local/bin"), *env.get("PATH", "").split(os.pathsep)]
    for folder in dict.fromkeys(f.rstrip("/") for f in folders if os.path.isabs(f)):
        for name in CLIS:
            path = os.path.join(folder, name)
            if os.path.islink(path):
                yield name, path


def check(env, roots=None):
    """One warning per bad link."""
    roots = temporary_roots(env) if roots is None else roots
    found = []
    for name, link in links(env):
        wrong = problem(link, roots)
        if wrong:
            found.append(f"CLI link check: {shlex.quote(link)} {wrong}. Point it back at the installed "
                         f"{name} (ln -sfn <target> {shlex.quote(link)}).")
    return found


def main():
    found = check(os.environ)
    for line in found:
        print(line, file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
