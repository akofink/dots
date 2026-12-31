#!/usr/bin/env python3
"""Merge herdr/settings-fragment.json into the Herdr app's settings.json.

Usage: apply-settings.py <app home> [fragment]

The fragment's keys are managed defaults: they overwrite the same keys, nothing else is touched.
`layouts.main` is applied to `main`, and to `personal` when layouts/personal.json exists. A missing
or invalid settings.json is left alone and reported. The file is rewritten only when it changes.
"""
import json
import os
import sys
import tempfile
from pathlib import Path


def merge(base, fragment):
    for key, value in fragment.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge(base[key], value)
        else:
            base[key] = json.loads(json.dumps(value))


def main():
    app = Path(sys.argv[1])
    fragment_path = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).with_name("settings-fragment.json")
    settings_path = app / "settings.json"
    try:
        raw = settings_path.read_bytes().decode("utf-8")
        settings = json.loads(raw)
        if not isinstance(settings, dict):
            raise ValueError("not a JSON object")
    except FileNotFoundError:
        print(f"Herdr settings not applied: {settings_path} does not exist yet (open the app once).")
        return 0
    except (ValueError, OSError) as error:
        print(f"Herdr settings not applied: {settings_path} is unreadable or not valid JSON ({error}).")
        return 0

    fragment = json.loads(fragment_path.read_text())
    layouts = fragment.pop("layouts", {})
    merge(settings, fragment)
    if "main" in layouts:
        targets = ["main"] + (["personal"] if (app / "layouts" / "personal.json").is_file() else [])
        for name in targets:
            merge(settings.setdefault("layouts", {}).setdefault(name, {}), layouts["main"])
    for name, value in layouts.items():
        if name != "main":
            merge(settings.setdefault("layouts", {}).setdefault(name, {}), value)

    crlf = "\r\n" in raw
    text = json.dumps(settings, indent=2, ensure_ascii=False)
    if raw.endswith("\n"):
        text += "\n"
    if crlf:
        text = text.replace("\n", "\r\n")
    if json.loads(raw) == settings:
        return 0
    fd, tmp = tempfile.mkstemp(dir=app, prefix=".settings.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(text.encode("utf-8"))
        os.replace(tmp, settings_path)
    except BaseException:
        os.unlink(tmp)
        raise
    print(f"Herdr settings updated: {settings_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
