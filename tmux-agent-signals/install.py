#!/usr/bin/env python3
"""Install tmux-only provider hooks without replacing other integrations."""
import importlib.util
import json
import os
from pathlib import Path
import shlex
import sys
import tempfile


def link(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() and target.resolve() == source.resolve():
        return
    if target.exists() or target.is_symlink():
        print(f"Keeping existing provider hook: {target}", file=sys.stderr)
        return
    target.symlink_to(source)


def add_codex_notify(config, script):
    """Prepend `notify` to Codex config.toml, leaving every existing byte as it is.

    The file holds the operator's hook trust, so it is replaced atomically, and only after the
    shared helper confirms the result is valid TOML with the same hooks.state.
    """
    helper = Path(__file__).resolve().parent.parent / "bin/codex-hooks-state.py"
    spec = importlib.util.spec_from_file_location("codex_hooks_state", helper)
    state = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(state)
    if state.symlinked(config):
        print(f"{config} left unchanged: it or its directory is a symlink", file=sys.stderr)
        return
    if not config.exists():
        return
    original = state.read_nofollow(config)
    # Codex has one notify command. Never displace an existing owner of that slot.
    if any(line.strip().startswith(b"notify =") for line in original.split(b"\n")):
        print("Codex notify already configured; leave it unchanged", file=sys.stderr)
        return
    command = json.dumps([sys.executable, str(script)])
    updated = f"notify = {command}\n".encode() + original
    try:
        state.check(original.decode(), updated.decode())
    except (state.CarryError, UnicodeError) as exc:
        print(f"{config} left unchanged: {exc}", file=sys.stderr)
        return
    with tempfile.NamedTemporaryFile(dir=config.parent, delete=False) as temp:
        try:
            temp.write(updated)
            temp.close()
            if state.symlinked(config) or state.read_nofollow(config) != original:
                print(f"{config} left unchanged: it changed during the update", file=sys.stderr)
                return
            os.replace(temp.name, config)
        finally:
            Path(temp.name).unlink(missing_ok=True)


def unsandboxed_agent_commands(home):
    """Commands Claude may run outside its sandbox without a prompt."""
    skills = [("agent-orchestrator", "checkin"), ("agent-orchestrator", "wake-orchestrator")]
    if os.environ.get("MACHINE_CLASS") == "work":
        skills.append(("work-agent-orchestrator", "checkin"))
    commands = []
    for skill, script in skills:
        relative = f".claude/skills/{skill}/scripts/{script}"
        commands += [str(home / relative), f"~/{relative}"]
    return commands + ["wake-orchestrator", "akagent", str(home / ".local/bin/akagent")]


def main():
    root = Path(__file__).resolve().parent
    home = Path.home()
    link(root / "state.py", home / ".local/bin/tmux-agent-state")
    link(root / "pi.ts", home / ".pi/agent/extensions/tmux-agent-state.ts")
    link(root / "claude.py", home / ".claude/hooks/tmux-agent-state.py")
    link(root / "codex.py", home / ".codex/tmux-agent-state.py")

    settings = home / ".claude/settings.json"
    try:
        data = json.loads(settings.read_text()) if settings.exists() else {}
        if not isinstance(data, dict):
            raise ValueError("settings is not an object")
        hooks = data.setdefault("hooks", {})
        command = "python3 " + shlex.quote(str(home / ".claude/hooks/tmux-agent-state.py"))
        changed = False
        for event in ("SessionStart", "UserPromptSubmit", "PostToolUse", "Stop", "Notification", "SessionEnd"):
            entries = hooks.setdefault(event, [])
            if any(h.get("command") == command for entry in entries for h in entry.get("hooks", []) if isinstance(h, dict)):
                continue
            entries.append({"hooks": [{"type": "command", "command": command, "timeout": 5}]})
            changed = True
        # Agent tooling needs the tmux socket and ~/.local/state, which the Bash
        # sandbox blocks. Rules match command text, so list each spelling.
        permissions = data.setdefault("permissions", {})
        if not isinstance(permissions, dict):
            raise ValueError("permissions is not an object")
        allow = permissions.setdefault("allow", [])
        if not isinstance(allow, list):
            raise ValueError("permissions.allow is not an array")
        sandbox = data.setdefault("sandbox", {})
        if not isinstance(sandbox, dict):
            raise ValueError("sandbox is not an object")
        excluded = sandbox.setdefault("excludedCommands", [])
        if not isinstance(excluded, list):
            raise ValueError("sandbox.excludedCommands is not an array")
        for command in unsandboxed_agent_commands(home):
            for rules, rule in ((allow, f"Bash({command} *)"), (excluded, f"{command} *")):
                if rule not in rules:
                    rules.append(rule)
                    changed = True

        if changed:
            settings.parent.mkdir(parents=True, exist_ok=True)
            settings.write_text(json.dumps(data, indent=2) + "\n")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"Claude hook setup skipped: {exc}", file=sys.stderr)

    # Codex hooks are additive; preserve existing session hooks from other hosts.
    codex_hooks = home / ".codex/hooks.json"
    command = "python3 " + shlex.quote(str(home / ".codex/tmux-agent-state.py"))
    try:
        data = json.loads(codex_hooks.read_text()) if codex_hooks.exists() else {}
        hooks = data.setdefault("hooks", {})
        changed = False
        for event in ("SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"):
            entries = hooks.setdefault(event, [])
            owned = [h for entry in entries for h in entry.get("hooks", [])
                     if isinstance(h, dict) and h.get("command") == command]
            if owned:
                if event == "SessionEnd":
                    for hook in owned:
                        if hook.get("timeout") != 3:
                            hook["timeout"] = 3
                            changed = True
                continue
            entries.append({"hooks": [{"type": "command", "command": command,
                                        "timeout": 3 if event == "SessionEnd" else 5}]})
            changed = True
        if changed:
            codex_hooks.parent.mkdir(parents=True, exist_ok=True)
            codex_hooks.write_text(json.dumps(data, indent=2) + "\n")
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"Codex hook setup skipped: {exc}", file=sys.stderr)

    add_codex_notify(home / ".codex/config.toml", home / ".codex/tmux-agent-state.py")


if __name__ == "__main__":
    main()
