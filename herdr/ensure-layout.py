#!/usr/bin/env python3
"""Make the shown Herdr layout able to run these mods.

Usage: ensure-layout.py <app home>                    the vim-peek link handler
       ensure-layout.py <app home> --attention        add the operator-attention pill and panel
       ensure-layout.py <app home> --remove-attention  take them out of every layout

Only as needed: a shipped layout (one without `cloned_from`) cannot run link handlers, so it is
cloned to `personal` and shown (the copy stops receiving Herdr's updates to the original). A shown
personal layout only gets `vim-peek` added to `link_handlers` when missing. An existing
`personal.json` is never overwritten; when it exists but is not shown, one line says so. Without a
running app (no `herdr-app`, or it does not answer) nothing is changed and one line gives the
command. Prints one line when it acts or cannot.

The attention nodes go only into the shown personal layout: a `floating` pill on node `sheet` and a
hidden `attention` block after `panel` in its row, matched by id and never overwritten.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HANDLER = "vim-peek"
MOD = "operator-attention"
PANEL = {"id": "attention", "type": "block", "size": {"px": 360}, "min": 260, "max": 600, "hidden": True,
         "content": {"mod": MOD, "props": {"part": "panel"}}}
PILL = {"id": "attention-pill", "content": {"mod": MOD, "props": {"part": "pill"}}, "edge": "right", "align": "center"}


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
    save(path, data)
    print(f"Herdr layout {path.name}: added {HANDLER} to link_handlers.")


def save(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".layout.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def nodes(node, parent=None):
    """Every layout node with its parent, depth first."""
    if not isinstance(node, dict):
        return
    yield node, parent
    for child in node.get("children") or []:
        yield from nodes(child, node)


def every_id(tree):
    ids = set()
    for node, _ in nodes(tree):
        ids.add(node.get("id"))
        ids.update(f.get("id") for f in node.get("floating") or [] if isinstance(f, dict))
    return ids


def add_attention(app):
    shown = shown_layout()
    path = app / "layouts" / f"{shown}.json" if shown else None
    data = load(path) if path else None
    if data is None or "cloned_from" not in data:
        print("Herdr operator-attention needs the app running with a personal layout shown; no layout changed.")
        return 0
    ids = every_id(data)
    found = {node.get("id"): (node, parent) for node, parent in nodes(data)}
    added = []
    if PILL["id"] not in ids:
        if "sheet" not in found:
            print(f"Herdr layout {path.name} has no node \"sheet\"; add the attention pill by hand.")
        else:
            found["sheet"][0].setdefault("floating", []).append(PILL)
            added.append("pill")
    if PANEL["id"] not in ids:
        panel, row = found.get("panel", (None, None))
        if row is None or row.get("type") != "row":
            print(f"Herdr layout {path.name} has no \"panel\" node in a row; add the attention panel by hand.")
        else:
            row["children"].insert(row["children"].index(panel) + 1, PANEL)
            added.append("panel")
    if added:
        save(path, data)
        print(f"Herdr layout {path.name}: added the attention {' and '.join(added)}.")
    return 0


def is_ours(entry):
    content = entry.get("content") if isinstance(entry, dict) else None
    return isinstance(content, dict) and content.get("mod") == MOD


def remove_attention(app):
    for path in sorted((app / "layouts").glob("*.json")):
        data = load(path)
        if data is None:
            continue
        changed = False
        for node, _ in nodes(data):
            for key in ("floating", "children"):
                entries = node.get(key)
                if isinstance(entries, list) and any(is_ours(e) for e in entries):
                    node[key] = [e for e in entries if not is_ours(e)]
                    if key == "floating" and not node[key]:
                        del node[key]
                    changed = True
        if changed:
            save(path, data)
            print(f"Herdr layout {path.name}: removed the attention pill and panel.")
    return 0


def main():
    app = Path(sys.argv[1])
    if sys.argv[2:] == ["--attention"]:
        return add_attention(app)
    if sys.argv[2:] == ["--remove-attention"]:
        return remove_attention(app)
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
