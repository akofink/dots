#!/usr/bin/env python3
"""Give each machine hc here connects to a link back to this one, when that needs nothing new.

  hc-link-back [--retry]   check the machines added here; syncdots does this on every sync
  hc-link-back --facts ID  what the check on machine ID, which connects here, asks of this one, as JSON

A link is added there only when non-interactive SSH from there already reaches this machine: its host key
already trusted, its key already authorized. Nothing creates or copies a key, accepts a host key or prompts,
and work machines are never linked with others. A link once seen is not added again, so removing it stands.
What could not be linked is reported and tried again a day later, or at once with --retry.
"""
from __future__ import annotations

import getpass
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

RETRY_AFTER = 24 * 3600
# The sync waits for this check, so it stops trying further names after this long.
PROBE_SECONDS = 20
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*\Z")
# No prompt, no new or changed host key, nothing forwarded.
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no",
       "-o", "ForwardAgent=no", "-o", "ClearAllForwardings=yes", "-o", "ConnectTimeout=5"]
# Run there over SSH, whose shell may not have ~/.local/bin on PATH.
WHO = 'PATH="$HOME/.local/bin:$PATH" hc server status --json'
# Runs the other machine's copy of this file, found beside its syncdots link: that link is on every machine,
# while a link to this file appears only with a full setup.
THERE = 'sync=$(readlink "$HOME/.local/bin/syncdots") && exec python3 "${sync%/*}/hc-link-back.py" "$@"'


def say(message):
    print(f"hc-link-back: {message}", file=sys.stderr, flush=True)


def run(*argv, timeout=30):
    """(exit status, stdout, stderr); a program that cannot run or hangs is a failure like any other."""
    try:
        done = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        return 127, "", str(error)
    return done.returncode, done.stdout, done.stderr


def parsed(*argv):
    status, out, _ = run(*argv)
    if status:
        return None
    try:
        value = json.loads(out)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def on(machine, *argv):
    return ("hc", "exec", "--on", machine, "--timeout", "20", "--", *argv)


def state_home():
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")


def added_machines():
    """This machine's `hc machine ls`, without calling hc where none was ever added: a call starts its core."""
    if not any((state_home() / "herdr-core").glob("*/machines.json")):
        return []
    listing = parsed("hc", "machine", "ls", "--json")
    return [m for m in (listing or {}).get("machines", []) if isinstance(m, dict)]


def machine_class():
    """MACHINE_CLASS as setup/env.sh decides it, or '' when that cannot be told."""
    if os.environ.get("MACHINE_CLASS"):
        return os.environ["MACHINE_CLASS"]
    util = Path(__file__).resolve().parent.parent / "setup/util.sh"
    status, out, _ = run("bash", "-c", 'DOTS_SETUP_ENV_ONLY=1 source "$1" >/dev/null && printf %s "$MACHINE_CLASS"',
                         "bash", str(util))
    return "" if status else out.strip()


def record_path():
    return state_home() / "dots/hc-link-back.json"


def records():
    try:
        value = json.loads(record_path().read_text())
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def remember(machine, entry):
    record = {**records(), machine: entry}
    path = record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(f"{path.name}.{os.getpid()}")
    part.write_text(json.dumps(record, indent=1) + "\n")
    os.replace(part, path)


def facts(asker):
    machines = added_machines()
    # The asker connects to this machine, so its link back to it exists now: should someone remove that,
    # this machine's own check must not add it, even if it never saw it.
    name = next((m.get("name") for m in machines if m.get("id") == asker), "")
    remember(asker, {"name": name, "linked": True, "settled": True, "tried": int(time.time())})
    print(json.dumps({"class": machine_class(), "machines": [m.get("id") for m in machines]}))


def candidates(short, machines):
    """Names another machine might reach this one by, best first."""
    domains = ["home.arpa"]
    for entry in machines:
        host = str(entry.get("target", "")).rpartition("@")[2].partition(":")[0]
        domain = host.partition(".")[2]
        # A dotted name's domain, not the tail of an IP address.
        if domain and not host.replace(".", "").isdigit() and domain not in domains:
            domains.append(domain)
    names = [short, *(f"{short}.{domain}" for domain in domains), socket.getfqdn(), f"{short}.local"]
    return [n for n in dict.fromkeys(names) if NAME.match(n) and not n.startswith("localhost")]


def link_back(name, own, own_class, short, machines):
    """(linked, settled, why). Settled means there is nothing to try again."""
    theirs = parsed(*on(name, "sh", "-c", THERE, "hc-link-back", "--facts", own))
    if theirs is None:
        return False, False, "it has no working hc-link-back yet (run syncdots there)"
    if not own_class or not theirs.get("class"):
        return False, False, "cannot tell whether both are work machines or neither is"
    if (theirs["class"] == "work") != (own_class == "work"):
        return False, True, "work and personal machines are not linked"
    if own in theirs.get("machines", []):
        return True, True, ""
    user, errors = getpass.getuser(), []
    deadline = time.monotonic() + PROBE_SECONDS
    for candidate in candidates(short, machines):
        if time.monotonic() >= deadline:
            errors.append("other names not tried")
            break
        target = f"{user}@{candidate}"
        status, out, err = run(*on(name, *SSH, target, WHO))
        try:
            found = json.loads(out)["core"]["id"] if not status else None
        except (ValueError, KeyError, TypeError):
            found = None
        if found != own:
            why = (err.strip().splitlines() or ["another machine answered" if found else "no hc answered"])[-1]
            errors.append(f"{target}: {why}")
            continue
        status, out, err = run(*on(name, "hc", "machine", "add", target, "--name", short))
        theirs = parsed(*on(name, "sh", "-c", THERE, "hc-link-back", "--facts", own))
        if theirs and own in theirs.get("machines", []):
            say(f"added the link back on {name}: {target}")
            return True, True, ""
        return False, False, f"`hc machine add {target}` there failed: {(err or out).strip()[-300:]}"
    return False, False, ("SSH from there does not reach this machine with what it already trusts ("
                          + "; ".join(errors) + ")")


def check(retry):
    machines = added_machines()
    if not machines:
        return
    record = records()
    now = int(time.time())
    due = [m for m in machines
           if m.get("state") == "connected" and m.get("id") and NAME.match(str(m.get("name", "")))
           and not record.get(m["id"], {}).get("linked")
           and (retry or not record.get(m["id"], {}).get("settled"))
           and (retry or now - record.get(m["id"], {}).get("tried", 0) >= RETRY_AFTER)]
    if not due:
        return
    core = (parsed("hc", "server", "status", "--json") or {}).get("core", {})
    if not core.get("id"):
        say("cannot read this machine's hc identity; nothing checked")
        return
    short = socket.gethostname().partition(".")[0]
    own_class = machine_class()
    for entry in due:
        name = entry["name"]
        linked, settled, why = link_back(name, core["id"], own_class, short, machines)
        if not linked:
            say(f"no link back added on {name}: {why}. Until there is one, a reply from there is collected instead")
        # Kept after each one, so an interrupted run does not forget a link it saw.
        remember(entry["id"], {"name": name, "linked": linked, "settled": settled, "tried": now})


def main(argv):
    if len(argv) == 2 and argv[0] == "--facts":
        facts(argv[1])
    elif argv in ([], ["--retry"]):
        check(retry=bool(argv))
    else:
        print((__doc__ or "").strip(), file=sys.stderr)
        return 0 if argv in (["-h"], ["--help"]) else 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
