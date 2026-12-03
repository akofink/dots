#!/usr/bin/env python3
"""Carry Codex's `hooks.state` tables across a rewrite of config.toml.

Codex records the operator's hook trust there. Table text is copied as written, minus comments; nothing here
creates or alters an entry, and nothing else is taken from the old file.

Usage: codex-hooks-state.py --read FILE  (print FILE, refusing to follow a symlink)
       codex-hooks-state.py [--check] OLD NEW   (NEW is updated in place; OLD is only read)
With --check, NEW is never written: it must be valid and already hold exactly OLD's entries.
Exit: 0 NEW holds OLD's entries; 2 OLD is not valid TOML; 3 entries cannot be carried
safely; 4 this Python has no tomllib
(nothing can be validated). NEW is unchanged unless the exit is 0.
"""
import math
import os
from pathlib import Path
import re
import sys

try:
    import tomllib
except ImportError:  # Python < 3.11
    tomllib = None

BAD_OLD, CANNOT_CARRY, NO_PARSER = 2, 3, 4


class CarryError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def location(exc):
    """Only the position: parser messages can quote keys, which hold private paths."""
    found = re.search(r"\(at [^()'\"]*\)\Z", str(exc))
    return f" {found.group()}" if found else ""


# What tomllib raises on bad input: TOMLDecodeError (a ValueError), a bare ValueError for an
# oversized integer, and RecursionError for very deep nesting.
UNPARSEABLE = (ValueError, RecursionError)


# Well under the recursion limit of Codex's parser; Codex and dots nest only a few levels.
MAX_DEPTH = 40


def loadable(value, depth=0):
    """tomllib is laxer than Codex on huge integers, overflowing floats and deep nesting.

    Codex configs have no use for non-finite floats, so all are refused.
    """
    if depth > MAX_DEPTH:
        return False
    if isinstance(value, dict):
        return all(loadable(item, depth + 1) for item in value.values())
    if isinstance(value, list):
        return all(loadable(item, depth + 1) for item in value)
    if isinstance(value, float):
        return math.isfinite(value)
    return not isinstance(value, int) or -(2 ** 63) <= value < 2 ** 63


def load(text):
    data = tomllib.loads(text)
    if not loadable(data):
        raise ValueError("a number or nesting depth is beyond what Codex loads")
    return data


def parses(text):
    try:
        tomllib.loads(text)
    except UNPARSEABLE:
        return False
    return True


# Strings are matched first so that a "#" inside one is never taken for a comment.
TOKEN = re.compile(r'''("{3}(?:\\.|[^\\])*?"{3,5}|'{3}.*?'{3,5}|"(?:\\.|[^"\\\n])*"|'[^'\n]*')|[ \t]*#[^\n]*''', re.S)


def uncomment(table):
    """Drop comments: they are not trust data and must not be carried into a new file."""
    return TOKEN.sub(lambda match: match.group(1) or "", table)


def split_state(text):
    """Return (text without hooks.state tables, [hooks.state tables without comments])."""
    lines = text.split("\n")
    lines = [line + "\n" for line in lines[:-1]] + ([lines[-1]] if lines[-1] else [])
    # A table header can only start where everything before it is complete TOML; this
    # skips look-alike lines inside multiline strings and arrays.
    headers = [
        i for i, line in enumerate(lines)
        if line.lstrip(" \t").startswith("[") and parses("".join(lines[:i])) and parses(line)
    ]
    rest, tables, done = [], [], 0
    for start, end in zip(headers, headers[1:] + [len(lines)]):
        hooks = tomllib.loads(lines[start]).get("hooks")
        if not (isinstance(hooks, dict) and "state" in hooks):
            continue
        rest += lines[done:start]
        tables.append(uncomment("".join(lines[start:end])).rstrip(" \t\n") + "\n")
        done = end
    return "".join(rest + lines[done:]), tables


def state_of(data):
    hooks = data.get("hooks")
    return hooks.get("state") if isinstance(hooks, dict) else None


def typed(value):
    """Comparable form that keeps TOML types apart (Python has True == 1 == 1.0)."""
    if isinstance(value, dict):
        return ("table", sorted((k, typed(v)) for k, v in value.items()))
    if isinstance(value, list):
        return ("array", [typed(v) for v in value])
    return (type(value).__name__, repr(value))


def only_from(candidate, wanted):
    """Whether every entry in `candidate` is an unchanged entry of `wanted`."""
    if candidate is None:
        return True
    return isinstance(candidate, dict) and isinstance(wanted, dict) and all(
        key in wanted and typed(value) == typed(wanted[key]) for key, value in candidate.items())


def symlinked(path):
    """Whether the file or its directory is a symlink, so may belong to another host."""
    return os.path.islink(path) or os.path.islink(os.path.dirname(os.path.abspath(path)))


def read_nofollow(path):
    """Read a file, following neither a symlinked file nor a symlinked directory."""
    folder, name = os.path.split(os.path.abspath(path))
    directory = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=directory), "rb") as handle:
            return handle.read()
    finally:
        os.close(directory)


def without_state(data):
    """Everything except hooks.state, ignoring a `hooks` table that only held it."""
    data = dict(data)
    if isinstance(data.get("hooks"), dict):
        data["hooks"] = {k: v for k, v in data["hooks"].items() if k != "state"}
        if not data["hooks"]:
            del data["hooks"]
    return data


def carry(old, new):
    """Return `new` holding exactly the hooks.state of `old`, including none at all."""
    if "\r" in old or "\r" in new:
        raise CarryError(CANNOT_CARRY, "CR or CRLF line endings are not rewritten")
    if tomllib is None:
        # Nothing can be validated, so nothing is written, not even over an empty file.
        raise CarryError(NO_PARSER, "this python3 has no tomllib (needs 3.11+)")
    try:
        old_data = load(old)
    except UNPARSEABLE as exc:
        raise CarryError(BAD_OLD, f"existing file is not valid TOML{location(exc)}") from None
    wanted = state_of(old_data)
    try:
        new_data = load(new)
        if typed(state_of(new_data)) == typed(wanted):
            return new
        if not only_from(state_of(new_data), wanted):
            raise CarryError(CANNOT_CARRY, "the new file holds different hooks.state")
        rest, _ = split_state(new)
        tables = split_state(old)[1]
        body = rest.rstrip(" \t\n")
        result = "\n".join(([body + "\n"] if body else []) + tables)
        result_data = load(result)
    except UNPARSEABLE as exc:
        raise CarryError(CANNOT_CARRY, f"result would not be valid TOML{location(exc)}") from None
    if typed(state_of(result_data)) != typed(wanted) \
            or typed(without_state(result_data)) != typed(without_state(new_data)):
        raise CarryError(CANNOT_CARRY, "hooks.state is not written as plain tables")
    return result


def check(old, new):
    """Raise unless `new` can replace `old` without changing hooks.state."""
    if carry(old, new) != new:
        raise CarryError(CANNOT_CARRY, "the new file does not hold the same hooks.state")


def main():
    args = sys.argv[1:]
    if args[:1] == ["--read"]:
        sys.stdout.buffer.write(read_nofollow(args[1]))
        return 0
    checking = args[:1] == ["--check"]
    old, new = map(Path, args[checking:])
    try:
        raw_old, raw_new = old.read_bytes(), new.read_bytes()
        # Before decoding: a CR file must be left alone even if it is not UTF-8 either.
        if b"\r" in raw_old or b"\r" in raw_new:
            raise CarryError(CANNOT_CARRY, "CR or CRLF line endings are not rewritten")
        text = raw_new.decode()
        try:
            previous = raw_old.decode()
        except UnicodeDecodeError:
            raise CarryError(BAD_OLD, "existing file is not UTF-8") from None
        if checking:
            check(previous, text)
            return 0
        result = carry(previous, text)
    except CarryError as exc:
        print(f"Codex hooks.state not carried from {old}: {exc}", file=sys.stderr)
        return exc.code
    if result != text:
        new.write_bytes(result.encode())
    return 0


if __name__ == "__main__":
    sys.exit(main())
