#!/usr/bin/env python3
"""Pre-trust the dev folders for the agent CLIs, so agents there start without a trust question.

The folders are ~/dev and each git clone directly under ~/dev/repos. Claude Code and Codex key trust on
a repository's root (a worktree uses its main checkout's), so every clone needs its own entry. Pi applies
the nearest saved parent, so its ~/dev entry covers everything below it. Whatever is cloned directly under
~/dev/repos is trusted, upstream code included; clones in ~/clones are not.

  folder-trust.py codex FILE   append the missing [projects] tables to a rendered Codex config
  folder-trust.py apply        record the folders for Claude Code and Pi
"""

import json
import os
import stat
import sys
import tempfile
from pathlib import Path


def roots(home):
    dev = home / "dev"
    if not dev.is_dir():
        return []
    found = [dev]
    repos = dev / "repos"
    if repos.is_dir():
        # A symlink may lead anywhere, and a `.git` file marks a worktree or submodule of another clone.
        found += sorted(p for p in repos.iterdir() if not p.is_symlink() and (p / ".git").is_dir())
    return [os.path.realpath(p) for p in found]


def codex(staged, folders):
    try:
        import tomllib
    except ImportError:
        return  # The renderer cannot validate the config either, and leaves the live one alone.
    path = Path(staged)
    text = path.read_text()
    have = tomllib.loads(text).get("projects", {})
    added = "".join(f'\n[projects.{json.dumps(f, ensure_ascii=False)}]\ntrust_level = "trusted"\n'
                    for f in folders if f not in have)
    if added:
        # Append, so a name that cannot be encoded fails with the rendered config still whole.
        with path.open("a", encoding="utf-8") as out:
            out.write(added)


def update_json(path, change, indent):
    """Apply `change` to a JSON object file, atomically, unless the file changed meanwhile."""
    if path.is_symlink():
        print(f"Leaving {path} unchanged: it is a symlink", file=sys.stderr)
        return
    try:
        before = path.read_bytes()
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        before, mode = None, 0o600
    try:
        data = {} if before is None else json.loads(before)
        if not isinstance(data, dict) or not change(data):
            return
    except (ValueError, AttributeError, TypeError):
        print(f"Leaving {path} unchanged: it does not have the expected shape", file=sys.stderr)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, staged = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w") as out:
            json.dump(data, out, indent=indent)
            out.write("\n")
        os.chmod(staged, mode)
        current = path.read_bytes() if path.exists() else None
        if current != before:
            print(f"Leaving {path} unchanged: it changed during the update", file=sys.stderr)
            return
        os.replace(staged, path)
    finally:
        if os.path.exists(staged):
            os.unlink(staged)


def apply(home, folders):
    if not folders:
        return

    def claude(data):
        projects = data.setdefault("projects", {})
        missing = [f for f in folders if not projects.get(f, {}).get("hasTrustDialogAccepted")]
        for folder in missing:
            projects.setdefault(folder, {})["hasTrustDialogAccepted"] = True
        return bool(missing)

    def pi(data):
        # A saved "no" is the operator's answer; Pi's nearest entry wins, so ~/dev covers the rest.
        if folders[0] in data:
            return False
        data[folders[0]] = True
        return True

    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    update_json((Path(config_dir) if config_dir else home) / ".claude.json", claude, 2)
    update_json(home / ".pi" / "agent" / "trust.json", pi, 2)


def main(argv):
    home = Path.home()
    if argv[:1] == ["codex"] and len(argv) == 2:
        codex(argv[1], roots(home))
    elif argv == ["apply"]:
        apply(home, roots(home))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
