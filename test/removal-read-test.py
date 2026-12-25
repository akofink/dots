#!/usr/bin/env python3
"""Code that removes files, or decides what may be removed, ships only after a recorded full read.

removal-read.json names each such part with a hash of its source, who read it and when. This fails when a listed
part changes or goes, and when something unlisted calls a removal primitive. It guards against forgetting: it
cannot tell that a read happened, and does not see removal reached through another file, an overwrite by a plain
write, or a new function or constant that only decides (its callers trip it only if they are listed and change).
"""
import ast
import hashlib
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "test/removal-read.json"
# Functions of the checked file that remove: a call to one counts as a removal primitive.
HELPERS = {"delete_ref", "drop_parked_ref", "free_parked", "remove_partial_archive", "remove_checkout",
           "drop_missing_retired", "remove_tree", "remove_units", "remove_empty_tree", "remove_emptied_folder",
           "unlink_unchanged", "delete_checkout", "finish_reclaim", "unlink_unless_busy", "reclaim_checkout",
           "park_worktree", "finish_stopped", "expire_one", "expire_locked", "expire_run", "reclaim_run"}
OS_NAMES = {"remove", "unlink", "rmdir", "removedirs", "rename", "renames", "replace", "truncate", "ftruncate",
            "rmtree", "move"}
CALL_NAMES = {"unlink", "rmdir", "rmtree", "unlinkat", "renameat2", "renamex_np"}
SHELL_REMOVAL = re.compile(
    r"(?<![\w-])(rm|rmdir|unlink|shred|mv)(?![\w-])|(?<!\w)-delete(?![\w-])|\bsweep --|\"\$notes_task\" +(prune|expire|reclaim)"
    r"|\bgit\b.*\b(clean|worktree +(remove|prune)|branch +-[dDf]|update-ref +-d|reset +--hard|stash +(drop|clear)"
    r"|push\b.*(--delete|--force))")
# Top-level shell that decides or starts a removal, as (first line, last line) patterns.
REGIONS = {
    "region: --no-prune option": (r"--no-prune\) ", r"--no-prune\) "),
    "region: prune": (r"notes_task=", r"sweep_session_scratch$"),
    "region: expire": (r"if \(\( expire \)\)", r"fi$"),
}


def removing_git(words):
    """Whether the string arguments of one call spell a command that removes."""
    def has(*names):
        return any(name in words for name in names)

    return (has("rm", "--remove-section")
            or has("worktree") and has("remove", "prune")
            or has("update-ref") and has("-d")
            or has("branch") and has("-d", "-D", "-f", "--delete", "--force")
            or has("push") and any(w in ("-d", "--delete", "--mirror", "--prune") or w.startswith("--force")
                                   for w in words)
            or has("clean") and any(w.startswith("-f") for w in words)
            or has("reset") and has("--hard")
            or has("stash") and has("drop", "clear")
            or any(w.startswith("rm ") or " rm -" in w for w in words))


def removes(node):
    for child in ast.walk(node):
        if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name) \
                and child.value.id in ("os", "shutil") and child.attr in OS_NAMES:
            return True
        if not isinstance(child, ast.Call):
            continue
        called = child.func
        if isinstance(called, ast.Name) and called.id in CALL_NAMES | HELPERS:
            return True
        if isinstance(called, ast.Attribute) and (
                called.attr in CALL_NAMES
                # Path.rename and Path.replace take one argument; str.replace takes two.
                or called.attr in ("rename", "replace") and len(child.args) == 1 and not child.keywords):
            return True
        if removing_git([n.value for argument in child.args for n in ast.walk(argument)
                         if isinstance(n, ast.Constant) and isinstance(n.value, str)]):
            return True
    return False


def python_parts(source):
    """({name: source} of functions, methods and module constants; names that call a removal primitive)."""
    lines, parts, removing = source.splitlines(), {}, set()
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)

    def visit(node, prefix):
        for child in node.body:
            if isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
                continue
            if isinstance(child, functions):
                names = [prefix + child.name]
            elif isinstance(child, ast.Assign) and not prefix:
                names = [n.id for target in child.targets for n in ast.walk(target) if isinstance(n, ast.Name)]
            else:
                names = []
            first = min([child.lineno, *(d.lineno for d in getattr(child, "decorator_list", []))])
            text = "\n".join(lines[first - 1:child.end_lineno])
            for name in names:
                parts[name] = parts.get(name, "") + text + "\n"
            if removes(child):
                removing.update(names if isinstance(child, functions) else [prefix + "<module level>"])

    visit(ast.parse(source), "")
    return parts, removing


def shell_parts(source):
    lines, parts, removing, taken = source.splitlines(), {}, set(), set()

    def add(name, start, last):
        end = next((i for i in range(start, len(lines)) if re.match(last, lines[i])), None)
        if end is None:
            return
        parts[name] = "\n".join(lines[start:end + 1]) + "\n"
        taken.update(range(start, end + 1))
        if any(SHELL_REMOVAL.search(line) for line in lines[start:end + 1] if not line.lstrip().startswith("#")):
            removing.add(name)

    for start, line in enumerate(lines):
        if function := re.match(r"(\w+)\(\) *\{", line):
            add(function[1], start, re.escape(line) if line.rstrip().endswith("}") else r"\}$")
    for name, (first, last) in REGIONS.items():
        start = next((i for i, line in enumerate(lines) if re.match(first, line)), None)
        if start is not None:
            add(name, start, last)
    if any(SHELL_REMOVAL.search(line) for i, line in enumerate(lines)
           if i not in taken and not line.lstrip().startswith("#")):
        removing.add("<top level>")
    # A script that removes outside any function is recorded as everything outside them.
    parts["<top level>"] = "\n".join(line for i, line in enumerate(lines) if i not in taken) + "\n"
    return parts, removing


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def problems(path, source, record):
    parts, removing = (shell_parts if path.endswith(".sh") else python_parts)(source)
    found = []
    how = ("Have it and its removal path read in full by someone who did not write the change, then record the "
           "new hash, that reader and the date in test/removal-read.json")
    for name, (seen, reader, date) in record.items():
        if name not in parts:
            found.append(f"{path}: {name} is recorded but gone; have the removal path that used it read, then drop "
                         "its entry")
        elif digest(parts[name]) != seen:
            found.append(f'{path}: {name} changed since it was read. {how}: "{name}": ["{digest(parts[name])}", '
                         '"<reader>", "<YYYY-MM-DD>"]')
        elif not reader.strip() or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            found.append(f"{path}: {name} has no reader or date. {how}")
    for name in sorted(removing - set(record)):
        hint = f'"{name}": ["{digest(parts[name])}", "<reader>", "<YYYY-MM-DD>"]' if name in parts else \
            "move the removal into a function or a listed region first"
        found.append(f"{path}: {name} removes files and has no read record. {how}: {hint}")
    return found


class RemovalRead(unittest.TestCase):
    records = json.loads(RECORD.read_text())

    def check(self, path, edit=lambda source: source):
        return problems(path, edit((ROOT / path).read_text()), self.records[path])

    def test_recorded_code_is_current(self):
        for path in self.records:
            with self.subTest(path):
                self.assertEqual([], self.check(path), "\n" + "\n".join(self.check(path)))

    def assert_reports(self, path, edit, *expected):
        found = self.check(path, edit)
        self.assertEqual(len(expected), len(found), found)
        for text, line in zip(expected, found):
            self.assertIn(text, line)

    def test_a_changed_removal_function_fails(self):
        self.assert_reports("bin/notes-task.py", lambda s: s.replace("shutil.rmtree(folder)", "shutil.rmtree(folder, True)"),
                            "remove_tree changed")

    def test_a_changed_decision_constant_fails(self):
        self.assert_reports("bin/notes-task.py", lambda s: s.replace('OS_CRUFT = {".DS_Store"}', 'OS_CRUFT = {"x"}'),
                            "OS_CRUFT changed")

    def test_new_removal_code_fails(self):
        for body in ("os.unlink(path)", "path.unlink()", "shutil.rmtree(path)", "path.rename(other)",
                     "apply(os.remove, path)", "remove_tree(path)", 'git("worktree", "remove", path)',
                     'subprocess.run(["rm", "-rf", path])'):
            with self.subTest(body):
                self.assert_reports("bin/notes-task.py", lambda s: f"{s}\n\ndef added(path, other):\n    {body}\n",
                                    "added removes files")

    def test_unrelated_changes_pass(self):
        self.assert_reports("bin/notes-task.py",
                            lambda s: s + '\n\ndef added(text):\n    return text.replace("a", "b")\n')
        self.assert_reports("bin/dots-sync.sh", lambda s: s.replace("Refreshing agent guidance", "Refreshing")
                            + "\nadded() {\n  echo hello\n}\n")

    def test_shell_changes_fail(self):
        path = "bin/dots-sync.sh"
        self.assert_reports(path, lambda s: s.replace('rm -rf "$stale_lock"', 'rm -rf "$state_dir"'),
                            "acquire_lock changed")
        self.assert_reports(path, lambda s: s.replace("prune --no-expire >&2", "prune >&2"), "region: prune changed")
        self.assert_reports(path, lambda s: s + '\nadded() {\n  rm -rf "$1"\n}\n', "added removes files")
        self.assert_reports(path, lambda s: s + '\nfind "$x" -delete\n', "<top level> removes files")

    def test_a_changed_top_level_removal_fails(self):
        self.assert_reports("bin/cloud-link-repos.sh", lambda s: s.replace('rm -rf "$target"', 'rm -rf "$dev_repos"'),
                            "<top level> changed")


if __name__ == "__main__":
    unittest.main()
