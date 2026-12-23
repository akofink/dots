#!/usr/bin/env python3
"""Claude Code hook: label an hc terminal `needs.question` while its agent's chat question waits.

The operator-attention mod lists those terminals under Decisions. Stop sets or clears the label,
the next prompt and the session's start and end clear it. Outside hc it does nothing, and it never
fails a hook. `install` and `remove` manage the entries in ~/.claude/settings.json.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

LABEL = "needs.question"
LIMIT = 200
EVENTS = ("Stop", "UserPromptSubmit", "SessionStart", "SessionEnd")
# A missing script or interpreter must not fail the hook: exit status 2 would block a Stop.
COMMAND = 'f="$HOME/.claude/hooks/herdr-question.py"; [ ! -f "$f" ] || python3 "$f" || exit 0'


def question(message):
    """The question a final message ends with, or None.

    The rule: its last non-blank line, outside a code block, ends with a question mark, ignoring
    closing emphasis, quotes and brackets after it. Returns that line's last sentence.
    """
    if not isinstance(message, str):
        return None
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    if not lines or sum(line.startswith(("```", "~~~")) for line in lines) % 2:
        return None
    last = lines[-1].rstrip("*_`\"')]}»”’ ")
    if not last.endswith(("?", "？")):
        return None
    last = re.sub(r"^(?:[#>]+\s*|[-*+]\s+|\d+[.)]\s+)+", "", last)
    last = last.replace("**", "").replace("__", "").replace("`", "")
    last = re.split(r"(?<=[.!?])\s+(?=[A-Z])", last)[-1]
    last = " ".join("".join(c if c.isprintable() else " " for c in last).split())
    return last if len(last) <= LIMIT else "…" + last[1 - LIMIT:]


def label_for(data):
    """The label value for this hook input: text to set, "" to clear, None to leave alone."""
    # agent_id marks a subagent, whose question goes to the agent that started it.
    if not isinstance(data, dict) or data.get("agent_id"):
        return None
    event = data.get("hook_event_name")
    if event == "Stop":
        return question(data.get("last_assistant_message")) or ""
    if event in ("UserPromptSubmit", "SessionEnd"):
        return ""
    # Compaction starts a "session" in the middle of one.
    if event == "SessionStart" and data.get("source") != "compact":
        return ""
    return None


def hook():
    terminal = os.environ.get("HC_TERMINAL_ID")
    # `claude -p` and SDK runs inherit the terminal of whatever started them; nobody reads them there.
    if (not terminal or os.environ.get("CURSOR_VERSION")
            or os.environ.get("CLAUDE_CODE_ENTRYPOINT", "").startswith("sdk")):
        return
    try:
        value = label_for(json.load(sys.stdin))
        if value is None:
            return
        subprocess.run(["hc", "label", terminal, f"{LABEL}={value}"], stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def edit_settings(settings, install):
    """Add or drop this hook's entries, leaving every other hook and key as it is."""
    target = settings.resolve()
    if not target.exists() and not install:
        return
    data = json.loads(target.read_text()) if target.exists() else {}
    before = json.dumps(data)
    hooks = data.setdefault("hooks", {})
    for event in EVENTS:
        entries = hooks.get(event, [])
        owned = any(h.get("command") == COMMAND for e in entries for h in e.get("hooks", []))
        if install and not owned:
            hooks[event] = entries + [{"hooks": [{"type": "command", "command": COMMAND, "timeout": 5}]}]
        elif not install and owned:
            kept = []
            for entry in entries:
                rest = [h for h in entry.get("hooks", []) if h.get("command") != COMMAND]
                if rest:
                    kept.append({**entry, "hooks": rest})
            if kept:
                hooks[event] = kept
            else:
                del hooks[event]
    if json.dumps(data) == before:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = target.stat().st_mode & 0o777 if target.exists() else 0o600
    with tempfile.NamedTemporaryFile("w", dir=target.parent, delete=False) as temp:
        temp.write(json.dumps(data, indent=2) + "\n")
    os.chmod(temp.name, mode)
    os.replace(temp.name, target)


def manage(install):
    claude = Path.home() / ".claude"
    link = claude / "hooks/herdr-question.py"
    if link.exists() and not link.is_symlink():
        raise ValueError(f"keeping the existing file {link}")
    if link.is_symlink():
        link.unlink()
    if install:
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(Path(__file__).resolve())
    edit_settings(claude / "settings.json", install)


def main(argv):
    if not argv:
        hook()
    elif argv[0] in ("install", "remove"):
        try:
            manage(argv[0] == "install")
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            sys.exit(f"Herdr question hook not {argv[0]}ed: {exc}")
    else:
        sys.exit("usage: question-label.py [install|remove]")


if __name__ == "__main__":
    main(sys.argv[1:])
