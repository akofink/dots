#!/usr/bin/env python3
"""Render machine-scoped agent guidance from the notes checkout."""

from __future__ import annotations

import argparse
import os
import re
import tempfile
from pathlib import Path


ENTRY = re.compile(r"(?m)^## (d-[a-z0-9]{6})[ \t]*\r?$")
SCOPE = re.compile(r"(?m)^- scope: ([^\r\n]+)\r?$")
VALID_SCOPE = re.compile(r"(?:everywhere|personal|work|agent|orchestrator|repo:[^\s]+)")


def render(notes: Path, machine_class: str, destination: Path) -> None:
    global_guidance = (notes / "agents" / f"global-{machine_class}.md").read_bytes()
    directions = (notes / "agents" / "directions.md").read_bytes().decode("utf-8")
    entries = list(ENTRY.finditer(directions))
    headings = re.findall(r"(?m)^## .*$", directions)
    if len(headings) != len(entries):
        raise ValueError("unrecognized direction heading")

    selected = []
    seen = set()
    for index, match in enumerate(entries):
        identifier = match.group(1)
        if identifier in seen:
            raise ValueError(f"duplicate direction: {identifier}")
        seen.add(identifier)
        end = entries[index + 1].start() if index + 1 < len(entries) else len(directions)
        entry = directions[match.start():end]
        scopes = SCOPE.findall(entry)
        if len(scopes) != 1 or not VALID_SCOPE.fullmatch(scopes[0]):
            raise ValueError(f"invalid scope for {identifier}")
        if scopes[0] in ("everywhere", machine_class):
            selected.append(entry.encode("utf-8"))

    preamble_end = entries[0].start() if entries else len(directions)
    preamble = directions[:preamble_end].encode("utf-8")
    content = global_guidance + b"\n\n" + preamble
    content += b"\nOrchestrator and repository-scoped entries remain in the source directions file.\n\n"
    content += b"\n".join(selected)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".guidance-", delete=False) as output:
            temporary = Path(output.name)
            output.write(content)
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", required=True, type=Path)
    parser.add_argument("--class", dest="machine_class", required=True, choices=("personal", "work", "agent"))
    args = parser.parse_args()
    destination = Path.home() / ".config" / "dots" / "agents" / f"global-{args.machine_class}.md"
    render(args.notes, args.machine_class, destination)


if __name__ == "__main__":
    main()
