#!/usr/bin/env python3
"""Make the shown Herdr layout able to run the vim-peek link handler.

Usage: ensure-layout.py <app home>

Only as needed: a shipped layout (one without `cloned_from`) cannot run link handlers, so it is
cloned to `personal` and shown (the copy stops receiving Herdr's updates to the original). A shown
personal layout only gets `vim-peek` added to `link_handlers` when missing. An existing
`personal.json` is never overwritten; when it exists but is not shown, one line says so. Without a
running app (no `herdr-app`, or it does not answer) nothing is changed and one line gives the
command. Prints one line when it acts or cannot.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HANDLER = "vim-peek"


def herdr(*args):
    return subprocess.run(["herdr-app", *args], capture_output=True, text=True, timeout=30)


def shown_layout():
    try:
        done = herdr("status")
        if done.returncode != 0:
            return None
        return json.loads(done.stdout).get("layout")
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def load(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def ensure_handler(path):
    data = load(path)
    if data is None:
        print(f"Herdr layout {path.name} is unreadable; add \"{HANDLER}\" to its link_handlers by hand.")
        return
    handlers = data.get("link_handlers")
    if isinstance(handlers, list) and HANDLER in handlers:
        return
    data["link_handlers"] = (handlers if isinstance(handlers, list) else []) + [HANDLER]
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".layout.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    print(f"Herdr layout {path.name}: added {HANDLER} to link_handlers.")


def main():
    app = Path(sys.argv[1])
    layouts = app / "layouts"
    shown = shown_layout()
    if not shown:
        manual = 'herdr-app do layout.clone \'{"name":"main","as":"personal"}\''
        print(f"vim-peek needs a personal layout; with the app running, once: {manual}")
        return 0
    data = load(layouts / f"{shown}.json")
    if data is None:
        return 0
    if "cloned_from" in data:
        ensure_handler(layouts / f"{shown}.json")
        return 0
    if isinstance(data.get("link_handlers"), list) and HANDLER in data["link_handlers"]:
        return 0
    if (layouts / "personal.json").exists():
        print(f"vim-peek needs a personal layout and layouts/personal.json exists but \"{shown}\" is shown; switch with: herdr-app do layout.switch '{{\"name\":\"personal\"}}'")
        return 0
    done = herdr("do", "layout.clone", json.dumps({"name": shown, "as": "personal"}))
    if done.returncode != 0:
        print(f"Herdr layout not cloned ({(done.stderr or done.stdout).strip()[:200]}); run once: herdr-app do layout.clone '{{\"name\":\"{shown}\",\"as\":\"personal\"}}'")
        return 0
    print(f"Cloned Herdr layout \"{shown}\" to \"personal\" and switched to it so vim-peek links work; it no longer receives Herdr's updates to \"{shown}\".")
    if (layouts / "personal.json").exists():
        ensure_handler(layouts / "personal.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
