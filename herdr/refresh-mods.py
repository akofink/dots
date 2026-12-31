#!/usr/bin/env python3
"""Refresh the Herdr mods that are already installed, for `syncdots`.

Usage: refresh-mods.py    (app home from app-home.sh; HERDR_APP_HOME wins)

Copies only: it never installs an absent mod, runs setup, or restarts anything. A mod is installed
when the app home has its mod.json. agent-host also gets the app's shipped sheet-side and peek
modules, which are not in the checkout, whenever the app's differ. A mod listed in ADDABLE that is not installed, and was not taken
out with `install-mod.sh <name> remove`, gets one line with the command that installs it; so does one
whose `add` could not place its blocks. The source is what the checkout has committed (HEAD). An
installed file that differs is an old version, and is replaced, when its content was committed at
that path at some point in HEAD's history; anything else is a local edit, and the whole mod is left
alone. DOTS_HERDR=0 skips everything, DOTS_HERDR_ATTENTION=0 skips operator-attention. Prints
nothing when there is nothing to do, one line per mod otherwise. Always exits 0.
"""
import os
import shlex
import signal
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

HERDR = Path(__file__).resolve().parent
REPO = HERDR.parent
ATTENTION = "operator-attention"
TIME_LIMIT = 60
# The mods `install-mod.sh <name> add` installs whole.
HOSTS = "agent-host"
ADDABLE = (HOSTS, "nav-history", ATTENTION, "resources")


def git(*args, data=None):
    return subprocess.run(["git", "-C", str(REPO), *args], input=data, capture_output=True, check=True).stdout


def app_home():
    done = subprocess.run(["bash", str(HERDR / "app-home.sh")], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=TIME_LIMIT / 2)
    if done.returncode != 0 or not done.stdout.strip():
        raise OSError("could not find the app home")
    return Path(done.stdout.strip())


def exists(path):
    """Like Path.exists, but an unreadable or unreachable path raises instead of reading as absent."""
    try:
        return path.stat()
    except (FileNotFoundError, NotADirectoryError):
        return None


def committed(name):
    """File name to blob id for the mod's files at HEAD. The app reloads on each write and loads by
    mod.json, so main.js comes after the modules it imports and mod.json last."""
    files = {}
    for line in git("ls-tree", "-z", "HEAD", f"herdr/mods/{name}/").decode().split("\0"):
        if line:
            meta, path = line.split("\t", 1)
            file = path.rsplit("/", 1)[1]
            if file.endswith((".js", ".svg")) or file == "mod.json":
                files[file] = meta.split()[2]
    return dict(sorted(files.items(), key=lambda item: (item[0] == "mod.json", item[0] == "main.js", item[0])))


def once_committed(name, file):
    log = git("log", "-m", "--no-renames", "--no-abbrev", "--raw", "--format=", "HEAD", "--",
              f"herdr/mods/{name}/{file}").decode()
    return {line.split()[3] for line in log.splitlines() if line.startswith(":")}


def write(path, data):
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".refresh.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def borrow(app, target):
    """Bring agent-host's copy of the shipped sidebar and peek modules up to what the app now ships.

    None, with nothing written, when the app no longer has one of them."""
    shipped = app / "mods" / "sheet-side"
    peek = app / "mods" / "peek" / "main.js"
    if not (exists(shipped / "agents.js") and exists(shipped / "main.js") and exists(peek)):
        return None
    wanted = {"shipped.js" if path.name == "main.js" else path.name: path
              for path in sorted(shipped.glob("*.js"))}
    wanted["shipped-peek.js"] = peek
    changed = {}
    for file, path in wanted.items():
        data = path.read_bytes()
        if not exists(target / file) or (target / file).read_bytes() != data:
            write(target / file, data)
            changed[file] = None
    return changed


def refresh(app, name):
    target = app / "mods" / name
    installed = exists(target / "mod.json")
    command = f"{shlex.quote(str(HERDR / 'install-mod.sh'))} {name} add"
    if not installed or not stat.S_ISREG(installed.st_mode):
        if not installed and name in ADDABLE and not exists(app / f".removed-{name}"):
            print(f"Herdr mod {name} is not installed here; to install it: {command}")
        return
    if name in ADDABLE and exists(app / f".unplaced-{name}"):
        print(f"Herdr mod {name} is not in the layout yet; to finish: {command}")
    stale, edited = {}, []
    if target.is_symlink():
        edited.append("a symlinked folder")
    else:
        for file, blob in committed(name).items():
            path = target / file
            if exists(path):
                have = git("hash-object", "--no-filters", "--stdin", data=path.read_bytes()).decode().strip()
                if have == blob:
                    continue
                if path.is_symlink() or have not in once_committed(name, file):
                    edited.append(file)
                    continue
            stale[file] = blob
    if edited:
        print(f"Herdr mod {name} not refreshed, local edits in {', '.join(edited)}; "
              f"to replace them: {HERDR}/install-mod.sh {name}")
        return
    # The app's modules first: ours import them. Without them ours would not load, so keep the old.
    borrowed = borrow(app, target) if name == HOSTS else {}
    if borrowed is None:
        print(f"Herdr mod {name} not refreshed: the app's sheet-side or peek mod is missing from {app / 'mods'}")
        return
    for file, blob in stale.items():
        write(target / file, git("cat-file", "blob", blob))
    stale.update(borrowed)
    if stale:
        print(f"Herdr mod {name} refreshed in {target}")
    if name == ATTENTION:
        # Run even when the files were current, so a failed earlier attempt is retried.
        done = subprocess.run([sys.executable, str(HERDR / "ensure-layout.py"), str(app), "--attention-options"],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if done.returncode != 0:
            raise OSError("layout options not added")
        sys.stdout.write(done.stdout)


def reason(error):
    text = str(error).strip().splitlines()
    return text[-1][:200] if text else type(error).__name__


class TimedOut(BaseException):
    pass


def alarm(*_):
    raise TimedOut()


def main():
    if os.environ.get("DOTS_HERDR") == "0":
        return
    signal.signal(signal.SIGALRM, alarm)
    signal.alarm(TIME_LIMIT)
    try:
        app = app_home()
        if not exists(app):
            return
        for name in git("ls-tree", "-d", "--name-only", "HEAD", "herdr/mods/").decode().split():
            name = name.rsplit("/", 1)[1]
            if name == ATTENTION and os.environ.get("DOTS_HERDR_ATTENTION") == "0":
                continue
            try:
                refresh(app, name)
            except (OSError, subprocess.SubprocessError) as error:
                print(f"Herdr mod {name} not refreshed, will retry on the next sync: {reason(error)}")
    except TimedOut:
        print("Herdr mods not refreshed, will retry on the next sync: timed out")
    except (OSError, subprocess.SubprocessError) as error:
        print(f"Herdr mods not refreshed, will retry on the next sync: {reason(error)}")
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    main()
