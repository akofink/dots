#!/usr/bin/env python3
"""Render machine-scoped agent guidance from the notes checkout."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path


ENTRY = re.compile(r"(?m)^## (d-[a-z0-9]{6})[ \t]*\r?$")
SCOPE = re.compile(r"(?m)^- scope: ([^\r\n]+)\r?$")
VALID_SCOPE = re.compile(r"(?:everywhere|personal|work|agent|orchestrator|repo:[^\s]+)")
# Quoted operator words stay in the source file; the rendered entry carries the active text.
HEARD = re.compile(r"(?ms)^- heard:.*?(?=^- (?:scope|date|until|text|loaded-with):|\Z)")
# A text may run over several lines; it ends at the next field or the end of the entry.
TEXT = re.compile(r"(?ms)^- text: (.*?)(?=^- (?:scope|date|until|loaded-with):|\Z)")
UNTIL = re.compile(r"(?m)^- until: ([^\r\n]+)\r?$")
# An entry carried by a skill, loaded on demand instead of at start.
LOADED_WITH = re.compile(r"(?m)^- loaded-with:[ \t]*([^\r\n]*?)[ \t]*\r?$")
SOURCE_ONLY = re.compile(r"(?ms)^<!-- source-only -->[ \t]*\r?\n.*?^<!-- /source-only -->[ \t]*\r?\n(?:[ \t]*\r?\n)?")
# Every session loads the rendered file, so growth is paid on every launch.
WORD_BUDGET = 2000


def require_carried(notes: Path, identifier: str, skills: list[str], line: str) -> None:
    """Refuse to leave out an entry unless its one named skill holds the same rendered line."""
    if len(skills) != 1 or not re.fullmatch(r"[a-z0-9][a-z0-9-]*", skills[0]):
        raise ValueError(f"invalid loaded-with for {identifier}")
    skill = notes / "agents" / "skills" / skills[0] / "SKILL.md"
    if not skill.is_file() or "\n" + line not in skill.read_text(encoding="utf-8"):
        raise ValueError(f"{identifier} is not carried word for word by skill {skills[0]}")


def linked_skills(notes: Path, machine_class: str) -> set[str]:
    """The notes skills setup links on this machine, asked of the selector setup uses."""
    selector = Path(__file__).resolve().parent / "runbook-skills.py"
    overrides = Path.home() / ".config" / "dots" / "runbooks.env"
    done = subprocess.run(
        [sys.executable, str(selector), str(notes / "agents" / "skills"), machine_class, str(overrides)],
        capture_output=True, text=True, check=False,
    )
    if done.returncode:
        raise ValueError(done.stderr.strip())
    return {line[3:] for line in done.stdout.splitlines() if line.startswith("on ")}


def render(notes: Path, machine_class: str, destination: Path) -> None:
    global_guidance = (notes / "agents" / f"global-{machine_class}.md").read_bytes()
    directions = (notes / "agents" / "directions.md").read_bytes().decode("utf-8")
    entries = list(ENTRY.finditer(directions))
    headings = re.findall(r"(?m)^## .*$", directions)
    if len(headings) != len(entries):
        raise ValueError("unrecognized direction heading")

    selected = []
    seen = set()
    linked = None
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
            body = HEARD.sub("", entry)
            texts = TEXT.findall(body)
            if len(texts) != 1 or not texts[0].strip():
                raise ValueError(f"expected one text for {identifier}")
            until = UNTIL.findall(body)
            note = f" (until {until[0]})" if until else ""
            line = f"- `{identifier}` ({scopes[0]}){note}: {texts[0].strip()}\n"
            skills = LOADED_WITH.findall(body)
            if skills:
                require_carried(notes, identifier, skills, line)
                if linked is None:
                    linked = linked_skills(notes, machine_class)
                if skills[0] in linked:
                    continue
                # No session here can load that skill, so the entry stays where every session reads it.
                print(f"warning: skill {skills[0]} is not linked on this machine; keeping {identifier} at startup",
                      file=sys.stderr)
            selected.append(line.encode("utf-8"))

    preamble_end = entries[0].start() if entries else len(directions)
    preamble = SOURCE_ONLY.sub("", directions[:preamble_end])
    if "source-only -->" in preamble:
        raise ValueError("unbalanced source-only marker in directions preamble")
    content = global_guidance + b"\n\n" + preamble.encode("utf-8")
    content += b"\nOrchestrator and repository-scoped entries remain in the source directions file."
    content += b" So do each entry's date and `heard` quote.\n\n"
    content += b"".join(selected)
    words = len(content.decode("utf-8").split())
    if words > WORD_BUDGET:
        print(
            f"warning: rendered {machine_class} agent guidance is {words} words, above the {WORD_BUDGET}-word budget;"
            " move rare procedures into the owning skill",
            file=sys.stderr,
        )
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
