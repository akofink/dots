#!/usr/bin/env python3
"""Make the shown Herdr layout able to run these mods.

Usage: ensure-layout.py <app home>                    the vim-peek link handler
       ensure-layout.py <app home> --attention        add the operator-attention indicator and panel
       ensure-layout.py <app home> --remove-attention  take them out of every layout
       ensure-layout.py <app home> --attention-options  add missing options where our nodes are
       ensure-layout.py <app home> --nav               add the back and forward buttons
       ensure-layout.py <app home> --remove-nav        take them out of every layout
       ensure-layout.py <app home> --hosts             show each agent's machine in the Agents list
       ensure-layout.py <app home> --remove-hosts      give every layout the shipped list back
       ensure-layout.py <app home> --resources         the machine resources panel, in place of Files and Changes
       ensure-layout.py <app home> --remove-resources  take it out and put Files and Changes back

`--attention`, `--nav`, `--hosts` and `--resources` also take `--backup <dir>`, for `install-mod.sh <name> add`: copy the
layout there before changing it, say where, and exit 1 when the blocks are not in place.

Only as needed: a shipped layout (one without `cloned_from`) cannot run link handlers, so it is
cloned to `personal` and shown (the copy stops receiving Herdr's updates to the original). A shown
personal layout only gets `vim-peek` added to `link_handlers` when missing. An existing
`personal.json` is never overwritten; when it exists but is not shown, one line says so. Without a
running app (no `herdr-app`, or it does not answer) nothing is changed and one line gives the
command. Prints one line when it acts or cannot.

The back and forward buttons are a `nav-history` block at the left of the tab bar's row (row
`nav-bar` when the bar sits in a column).

The machine names come from mod `agent-host`, which takes over the block of the shown personal layout
that draws the shipped Agents list (`sheet-side`, part `agents`).

The resources nodes go only into the shown personal layout: a `resources-chip` button beside node `tabs`
(same side as the attention chip) and a hidden `resources` block where node `panel` was. A `panel` that
holds only the shipped Files and Changes is taken out, with what the layout options set on it moved to the
new block; both are kept in `.resources-replaced.json` in the app home for `--remove-resources`. Any
other `panel` stays, and the new block goes after it.

The attention nodes go only into the shown personal layout: an `attention-chip` block beside node
`tabs` (right of it on macOS and in a layout with a title bar, else left, clear of the window buttons the
tab bar then draws; the two wrapped in row `attention-bar` when `tabs` sits in a column) and a hidden
`attention` block after `panel` in its row, matched by id and never overwritten, plus the layout options `attention_auto_close` and `attention_auto_open`. The floating
`attention-pill` of earlier versions is dropped once the chip is placed.

With DOTS_HERDR_SYSTEM_TITLEBAR=1, off macOS, `--attention` also takes `"titlebar": "none"` out of
that layout. A chip still directly left of `tabs` in a layout with a title bar moves to its right.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HANDLER = "vim-peek"
MOD = "operator-attention"
PANEL = {"id": "attention", "type": "block", "size": {"px": 360}, "min": 260, "max": 600, "hidden": True,
         "content": {"mod": MOD, "props": {"part": "panel"}}}
CHIP = {"id": "attention-chip", "type": "block", "size": {"px": 56}, "content": {"mod": MOD, "props": {"part": "chip"}}}
BAR = "attention-bar"
NAV_MOD = "nav-history"
NAV = {"id": "nav-history", "type": "block", "size": {"px": 64}, "content": {"mod": NAV_MOD}}
NAV_BAR = "nav-bar"
HOSTS_MOD = "agent-host"
SIDE_MOD = "sheet-side"
RES_MOD = "resources"
RES_PANEL = {"id": "resources", "type": "block", "size": {"px": 272}, "min": 220, "max": 480, "hidden": True,
             "content": {"mod": RES_MOD, "props": {"part": "panel"}}}
RES_CHIP = {"id": "resources-chip", "type": "block", "size": {"px": 40},
            "content": {"mod": RES_MOD, "props": {"part": "chip"}}}
RES_BAR = "resources-bar"
# The nodes `--resources` replaces, and the only mods a `panel` may hold for it to be replaced.
FILES_PANEL = "panel"
FILES_MODS = {"files", "changes"}
REPLACED = ".resources-replaced.json"
OPTIONS = {
    "attention_auto_close": {"kind": "switch", "label": "Close Needs you when done",
                             "description": "The panel closes itself after its last item is addressed.", "default": True},
    "attention_auto_open": {"kind": "switch", "label": "Open Needs you for new decisions",
                            "description": "A new decision opens the closed panel, without taking the keyboard.", "default": True},
}
# Sizing along the parent's axis: it belongs to whichever node sits in that column.
SIZING = ("size", "min", "max")
OLD_PILL = "attention-pill"
# Options an earlier mod declared and no longer reads.
OBSOLETE = ("attention_stall_notice",)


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


def keep_copy(path, directory):
    """Copy the layout as it is now, outside `layouts/` so the app does not list it."""
    if directory is None:
        return
    directory.mkdir(parents=True, exist_ok=True)
    copy = directory / f"{path.stem}-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.json"
    shutil.copyfile(path, copy)
    print(f"Saved a copy of the layout first. To put it back: cp {shlex.quote(str(copy))} {shlex.quote(str(path))}")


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


def chip_side(data):
    """Right of the tab bar, except where the bar draws the window buttons at its right: off macOS,
    in a layout with `"titlebar": "none"`."""
    forced = os.environ.get("DOTS_HERDR_CHIP_SIDE")
    return forced or ("left" if sys.platform != "darwin" and data.get("titlebar") == "none" else "right")


def add_chip(data, tabs, parent):
    """Put the chip beside the tab bar, wrapping the bar in a row if it is in a column."""
    index = parent["children"].index(tabs)
    after = chip_side(data) == "right"
    if parent["type"] == "row":
        parent["children"].insert(index + after, dict(CHIP))
        return
    wrap(tabs, parent, BAR, [tabs, dict(CHIP)] if after else [dict(CHIP), tabs])


def use_title_bar(data):
    """Opt-in, per machine: let the window have a title bar, so the tab bar draws no window buttons."""
    if sys.platform == "darwin" or os.environ.get("DOTS_HERDR_SYSTEM_TITLEBAR") != "1" or data.get("titlebar") != "none":
        return False
    del data["titlebar"]
    return True


def move_chip(data, tabs, parent):
    """Move a chip from where we put it beside the window buttons, directly left of the tabs, once
    there are none there. A chip anywhere else was moved by the person and stays."""
    if sys.platform == "darwin" or data.get("titlebar") == "none" or chip_side(data) != "right":
        return False
    if parent is None or parent.get("type") != "row":
        return False
    children = parent["children"]
    index = children.index(tabs)
    if index == 0 or children[index - 1].get("id") != CHIP["id"]:
        return False
    children[index - 1], children[index] = children[index], children[index - 1]
    return True


def wrap(tabs, parent, bar_id, children):
    """Give the tab bar's place in a column to a row holding it and a neighbor."""
    index = parent["children"].index(tabs)
    bar = {"id": bar_id, "type": "row", "window_drag": True, "resizable": False}
    bar.update({key: tabs.pop(key) for key in SIZING if key in tabs})
    tabs["size"] = {"weight": 1}
    bar["children"] = children
    parent["children"][index] = bar


def drop_pill(data):
    dropped = False
    for node, _ in nodes(data):
        floating = node.get("floating")
        if isinstance(floating, list) and any(is_ours(f) and f.get("id") == OLD_PILL for f in floating):
            node["floating"] = [f for f in floating if not (is_ours(f) and f.get("id") == OLD_PILL)]
            if not node["floating"]:
                del node["floating"]
            dropped = True
    return dropped


def unwrap_bar(data):
    """Give a bar left with only the tabs its place back; a bar holding anything else stays."""
    for node, _ in list(nodes(data)):
        children = node.get("children") or []
        for index, bar in enumerate(children):
            if bar.get("id") not in (BAR, NAV_BAR, RES_BAR) or len(bar.get("children") or []) != 1:
                continue
            only = bar["children"][0]
            for key in SIZING:
                only.pop(key, None)
                if key in bar:
                    only[key] = bar[key]
            children[index] = only


def shown_personal(app):
    shown = shown_layout()
    path = app / "layouts" / f"{shown}.json" if shown else None
    data = load(path) if path else None
    return (path, data) if data is not None and "cloned_from" in data else (None, None)


def no_personal(app, mod):
    """Say why there is no shown personal layout, with the command that gives one. `add` never
    clones or switches a layout itself."""
    shown = shown_layout()
    if not shown:
        print(f"Herdr {mod} needs the app running with a personal layout shown; no layout changed.")
        return
    switch = (app / "layouts" / "personal.json").exists()
    command = ["herdr-app", "do", "layout.switch" if switch else "layout.clone",
               json.dumps({"name": "personal"} if switch else {"name": shown, "as": "personal"})]
    print(f"Herdr {mod} needs a personal layout and \"{shown}\" is shown; no layout changed. First run: {shlex.join(command)}")


def add_nav(app, backup=None):
    path, data = shown_personal(app)
    if data is None:
        no_personal(app, NAV_MOD)
        return 0 if backup is None else 1
    if NAV["id"] in every_id(data):
        return 0
    tabs, parent = {node.get("id"): (node, parent) for node, parent in nodes(data)}.get("tabs", (None, None))
    if parent is None or parent.get("type") not in ("column", "row"):
        print(f"Herdr layout {path.name} has no \"tabs\" node in a row or column; add the back and forward buttons by hand.")
        return 0 if backup is None else 1
    if parent["type"] == "row":
        # First in our own bar, left of anything else there; in another row, right before the tabs.
        index = 0 if parent.get("id") in (BAR, NAV_BAR, RES_BAR) else parent["children"].index(tabs)
        parent["children"].insert(index, dict(NAV))
    else:
        wrap(tabs, parent, NAV_BAR, [dict(NAV), tabs])
    keep_copy(path, backup)
    save(path, data)
    print(f"Herdr layout {path.name}: added the back and forward buttons.")
    return 0


def remove_nav(app):
    for path in sorted((app / "layouts").glob("*.json")):
        data = load(path)
        if data is None:
            continue
        changed = False
        for node, _ in nodes(data):
            entries = node.get("children")
            if isinstance(entries, list) and any(is_ours(e, NAV_MOD) for e in entries):
                node["children"] = [e for e in entries if not is_ours(e, NAV_MOD)]
                changed = True
        if changed:
            unwrap_bar(data)
            save(path, data)
            print(f"Herdr layout {path.name}: removed the back and forward buttons.")
    return 0


def agents_lists(data, mod):
    return [node for node, _ in nodes(data)
            if is_ours(node, mod) and (node["content"].get("props") or {}).get("part") == "agents"]


def add_hosts(app, backup=None):
    path, data = shown_personal(app)
    if data is None:
        no_personal(app, HOSTS_MOD)
        return 0 if backup is None else 1
    if agents_lists(data, HOSTS_MOD):
        return 0
    found = agents_lists(data, SIDE_MOD)
    if not found:
        print(f"Herdr layout {path.name} does not show the shipped Agents list; agents keep no machine names there.")
        return 0 if backup is None else 1
    for node in found:
        node["content"]["mod"] = HOSTS_MOD
    keep_copy(path, backup)
    save(path, data)
    print(f"Herdr layout {path.name}: the Agents list now names each agent's machine.")
    return 0


def remove_hosts(app):
    for path in sorted((app / "layouts").glob("*.json")):
        data = load(path)
        found = agents_lists(data, HOSTS_MOD) if data is not None else []
        if found:
            for node in found:
                node["content"]["mod"] = SIDE_MOD
            save(path, data)
            print(f"Herdr layout {path.name}: gave the shipped Agents list back.")
    return 0


def add_attention(app, backup=None):
    path, data = shown_personal(app)
    if data is None:
        no_personal(app, MOD)
        return 0 if backup is None else 1
    ids = every_id(data)
    found = {node.get("id"): (node, parent) for node, parent in nodes(data)}
    added = []
    titled = use_title_bar(data)
    chip = CHIP["id"] in ids
    tabs, parent = found.get("tabs", (None, None))
    moved = chip and move_chip(data, tabs, parent)
    if not chip:
        if parent is None or parent.get("type") not in ("column", "row"):
            print(f"Herdr layout {path.name} has no \"tabs\" node in a row or column; add the attention indicator by hand.")
        else:
            add_chip(data, tabs, parent)
            added.append("indicator")
            chip = True
    dropped = chip and drop_pill(data)
    if PANEL["id"] not in ids:
        # Where the resources panel took the Files and Changes panel's place, it marks the spot.
        panel, row = found.get(FILES_PANEL) or found.get(RES_PANEL["id"]) or (None, None)
        if row is None or row.get("type") != "row":
            print(f"Herdr layout {path.name} has no \"panel\" node in a row; add the attention panel by hand.")
        else:
            row["children"].insert(row["children"].index(panel) + 1, PANEL)
            added.append("panel")
    options = data.get("options", {})
    missing = {}
    if PANEL["id"] in every_id(data) and isinstance(options, dict):
        missing = {name: option for name, option in OPTIONS.items() if name not in options}
    if missing:
        data["options"] = {**options, **missing}
    if added or dropped or missing or titled or moved:
        keep_copy(path, backup)
        save(path, data)
        done = [f"added the attention {' and '.join(added)}"] if added else []
        done += ["added " + " and ".join(o["label"] for o in missing.values())] if missing else []
        done += ["removed the floating pill"] if dropped else []
        done += ["gave the window its title bar"] if titled else []
        done += ["moved the indicator right of the tabs"] if moved else []
        print(f"Herdr layout {path.name}: {', '.join(done)}.")
    placed = {CHIP["id"], PANEL["id"]} <= every_id(data)
    return 0 if backup is None or placed else 1


def option_sets(data):
    """Each option value's patches: ((option, value), {node id: patch})."""
    options = data.get("options")
    for name, option in options.items() if isinstance(options, dict) else []:
        sets = option.get("set") if isinstance(option, dict) else None
        for value, patches in sets.items() if isinstance(sets, dict) else []:
            if isinstance(patches, dict):
                yield (name, value), patches


def only_files(panel):
    mods = [node["content"].get("mod") for node, _ in nodes(panel) if isinstance(node.get("content"), dict)]
    return bool(mods) and set(mods) <= FILES_MODS


def read_replaced(app):
    return load(app / REPLACED) or {}


def take_files_panel(data, panel, row):
    """Put the resources block where the Files and Changes panel is; return what was taken."""
    gone = every_id(panel)
    taken = {"panel": panel, "sets": []}
    for (name, value), patches in option_sets(data):
        for node_id in [i for i in patches if i in gone]:
            taken["sets"].append([name, value, node_id, patches.pop(node_id)])
            if node_id == FILES_PANEL:
                # The app rejects these on a block, and with them the whole layout.
                patches[RES_PANEL["id"]] = {key: value for key, value in taken["sets"][-1][3].items()
                                            if key not in ("corners", "gap", "divider")}
    row["children"][row["children"].index(panel)] = dict(RES_PANEL)
    return taken


def add_resources(app, backup=None):
    path, data = shown_personal(app)
    if data is None:
        no_personal(app, RES_MOD)
        return 0 if backup is None else 1
    ids = every_id(data)
    found = {node.get("id"): (node, parent) for node, parent in nodes(data)}
    added = []
    taken = None
    if RES_CHIP["id"] not in ids:
        tabs, parent = found.get("tabs", (None, None))
        if parent is None or parent.get("type") not in ("column", "row"):
            print(f"Herdr layout {path.name} has no \"tabs\" node in a row or column; add the resources button by hand.")
        elif parent["type"] == "row":
            index = parent["children"].index(tabs)
            if chip_side(data) == "right":
                index += 1
            elif index and parent["children"][index - 1].get("id") == CHIP["id"]:
                # Keep the attention chip next to the tabs, where `move_chip` looks for it.
                index -= 1
            parent["children"].insert(index, dict(RES_CHIP))
            added.append("button")
        else:
            pair = [tabs, dict(RES_CHIP)] if chip_side(data) == "right" else [dict(RES_CHIP), tabs]
            wrap(tabs, parent, RES_BAR, pair)
            added.append("button")
    # Without the button, Files and Changes stay: nothing else would take their place.
    if RES_PANEL["id"] not in ids and RES_CHIP["id"] in every_id(data):
        panel, row = found.get(FILES_PANEL, (None, None))
        if row is not None and row.get("type") == "row" and only_files(panel):
            taken = take_files_panel(data, panel, row)
            added.append("panel, in place of Files and Changes")
        else:
            beside, row = (panel, row) if panel else found.get("main", (None, None))
            if row is None or row.get("type") != "row":
                print(f"Herdr layout {path.name} has no \"panel\" or \"main\" node in a row; add the resources panel by hand.")
            else:
                row["children"].insert(row["children"].index(beside) + 1, dict(RES_PANEL))
                added.append("panel")
    if added:
        keep_copy(path, backup)
        replaced = read_replaced(app)
        # Written before the layout: once the panel is gone from it, this is what `remove` restores. A panel
        # placed without taking one is recorded too, so `remove` does not invent one.
        if taken:
            save(app / REPLACED, {**replaced, path.stem: taken})
        elif RES_PANEL["id"] not in ids and path.stem not in replaced:
            save(app / REPLACED, {**replaced, path.stem: {"panel": None, "sets": []}})
        save(path, data)
        print(f"Herdr layout {path.name}: added the resources {' and '.join(added)}.")
    placed = {RES_CHIP["id"], RES_PANEL["id"]} <= every_id(data)
    return 0 if backup is None or placed else 1


def shipped_files_panel(app):
    for node, _ in nodes(load(app / "layouts" / "main.json") or {}):
        if node.get("id") == FILES_PANEL and only_files(node):
            return node
    return None


def remove_resources(app):
    replaced = read_replaced(app)
    for path in sorted((app / "layouts").glob("*.json")):
        data = load(path)
        if data is None:
            continue
        taken = replaced.get(path.stem)
        changed = False
        for node, _ in list(nodes(data)):
            entries = node.get("children")
            if not isinstance(entries, list) or not any(is_ours(e, RES_MOD) for e in entries):
                continue
            kept = []
            for entry in entries:
                if not is_ours(entry, RES_MOD):
                    kept.append(entry)
                elif entry.get("id") == RES_PANEL["id"] and FILES_PANEL not in every_id(data):
                    # No record at all: the shipped layout's panel.
                    back = shipped_files_panel(app) if taken is None else taken.get("panel")
                    if back:
                        kept.append(back)
            node["children"] = kept
            changed = True
        if not changed:
            continue
        for _, patches in option_sets(data):
            patches.pop(RES_PANEL["id"], None)
            patches.pop(RES_CHIP["id"], None)
        for name, value, node_id, patch in (taken or {}).get("sets", []):
            patches = dict(option_sets(data)).get((name, value))
            if patches is not None:
                patches[node_id] = patch
        unwrap_bar(data)
        save(path, data)
        replaced.pop(path.stem, None)
        print(f"Herdr layout {path.name}: removed the resources button and panel.")
    if replaced:
        save(app / REPLACED, replaced)
    else:
        (app / REPLACED).unlink(missing_ok=True)
    return 0


def is_ours(entry, mod=MOD):
    content = entry.get("content") if isinstance(entry, dict) else None
    return isinstance(content, dict) and content.get("mod") == mod


def add_options(app):
    """Declare options a newer mod needs, only in layouts that already hold its nodes. No app needed."""
    for path in sorted((app / "layouts").glob("*.json")):
        data = load(path)
        if data is None:
            continue
        options = data.get("options", {})
        ours = any(is_ours(entry) for node, _ in nodes(data)
                   for entry in [node, *(node.get("floating") or [])])
        missing = {name: option for name, option in OPTIONS.items() if name not in options} if ours and isinstance(options, dict) else {}
        stale = [name for name in OBSOLETE if isinstance(options, dict) and name in options]
        if missing or stale:
            data["options"] = {name: value for name, value in {**options, **missing}.items() if name not in stale}
            save(path, data)
        if missing:
            print(f"Herdr layout {path.name}: added {' and '.join(o['label'] for o in missing.values())}.")
        if stale:
            print(f"Herdr layout {path.name}: removed a setting the mod no longer reads.")
    return 0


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
        options = data.get("options")
        if isinstance(options, dict) and [name for name in OPTIONS if options.pop(name, None) is not None]:
            if not options:
                del data["options"]
            changed = True
        if changed:
            unwrap_bar(data)
            save(path, data)
            print(f"Herdr layout {path.name}: removed the attention indicator and panel.")
    return 0


def main():
    app = Path(sys.argv[1])
    adds = {"--nav": add_nav, "--attention": add_attention, "--hosts": add_hosts, "--resources": add_resources}
    if len(sys.argv) == 5 and sys.argv[3] == "--backup" and sys.argv[2] in adds:
        return adds[sys.argv[2]](app, Path(sys.argv[4]))
    if sys.argv[2:] == ["--attention"]:
        return add_attention(app)
    if sys.argv[2:] == ["--attention-options"]:
        return add_options(app)
    if sys.argv[2:] == ["--remove-attention"]:
        return remove_attention(app)
    if sys.argv[2:] == ["--nav"]:
        return add_nav(app)
    if sys.argv[2:] == ["--remove-nav"]:
        return remove_nav(app)
    if sys.argv[2:] == ["--hosts"]:
        return add_hosts(app)
    if sys.argv[2:] == ["--remove-hosts"]:
        return remove_hosts(app)
    if sys.argv[2:] == ["--resources"]:
        return add_resources(app)
    if sys.argv[2:] == ["--remove-resources"]:
        return remove_resources(app)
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
