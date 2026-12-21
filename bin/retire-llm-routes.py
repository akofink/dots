#!/usr/bin/env python3
"""One-way cleanup of old dots launchers and settings. Never run a helper or open auth files."""
from copy import deepcopy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile


DOTS = Path(__file__).resolve().parents[1]
HOME = Path.home().resolve()
BIN = HOME / ".local/bin"
PI = HOME / ".pi/agent"
EXTENSION = DOTS / "pi/work-responses-proxy.ts"
KEEP = "# dots: keep restored settings; remove this line to resume Codex template updates"
# Recognize the exact former default without shipping an endpoint.
ORIGIN_SHA256 = "28264bd5ffe7ea6cafa6f3416b4cb67795ae99433f31728db137438eb0129e15"

spec = importlib.util.spec_from_file_location("hooks", DOTS / "bin/codex-hooks-state.py")
hooks = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hooks)


def retire_links():
    for name in ("ai-proxy", "pi-work-proxy", "pi-work-proxy-link"):
        link = BIN / name
        if link.is_symlink() and link.readlink() == DOTS / "bin" / name:
            link.unlink()
    link = PI / "extensions" / EXTENSION.name
    if link.is_symlink() and link.readlink() == EXTENSION:
        link.unlink()
    link = BIN / "pi"
    if link.is_symlink() and link.readlink() == DOTS / "bin/pi-work-proxy":
        launcher = PI / "bin/pi"
        if launcher.is_file() and os.access(launcher, os.X_OK):
            with tempfile.TemporaryDirectory(dir=BIN) as staging:
                new = Path(staging) / "pi"
                new.symlink_to(launcher)
                new.replace(link)
        else:
            link.unlink()
            print("Removed obsolete Pi link; install the managed launcher to restore it", file=sys.stderr)


def old_origin(value):
    return hashlib.sha256(value).hexdigest() == ORIGIN_SHA256


def claude(data, pair):
    env = data.get("env")
    if not isinstance(env, dict):
        return
    url, helper = env.get("ANTHROPIC_BASE_URL"), data.get("apiKeyHelper")
    # Claude's fragment had no markers. A model or a gateway hint alone is not evidence.
    default = (isinstance(url, str) and old_origin(url.encode())
               and helper == str(BIN / "internal-ai-proxy-api-key-helper"))
    if not default and (url, helper) != pair:
        return
    del data["apiKeyHelper"], env["ANTHROPIC_BASE_URL"]
    if env.get("CLAUDE_CODE_GATEWAY_HINT_HEADERS") == "1":
        del env["CLAUDE_CODE_GATEWAY_HINT_HEADERS"]
    if not env:
        del data["env"]
    if data.get("model") == "claude-sonnet-5-5":
        del data["model"]


def pi(data):
    if data.get("defaultProvider") == "work-responses-proxy":
        data["defaultProvider"] = "openai-codex"
    models = data.get("enabledModels")
    if isinstance(models, list) and models:
        native = [m for m in models if not (isinstance(m, str) and m.startswith("work-responses-proxy/"))]
        if native:
            data["enabledModels"] = native
        else:
            del data["enabledModels"]
    if isinstance(data.get("extensions"), list):
        data["extensions"] = [item for item in data["extensions"] if item != str(EXTENSION)]


def customized(settings):
    """Full setup normally replaces config.toml, carrying only hook trust."""
    settings = hooks.without_state(settings)
    if not settings:
        return False
    template = (DOTS / "templates/dot_codex/config.toml").read_text(encoding="utf-8")
    baseline = hooks.load(os.path.expandvars(template))
    if "mcp_servers" in settings:
        servers = json.loads((DOTS / "templates/dot_pi/agent/mcp.json").read_bytes())["mcpServers"]
        baseline["mcp_servers"] = {"atlassian-remote": {"url": servers["atlassian-remote"]["url"]}}
    return hooks.typed(settings) != hooks.typed(baseline)


def codex(text):
    """Restore saved root lines and drop only the exact generated provider tables."""
    if hooks.tomllib is None or "\r" in text:
        raise ValueError
    expected = hooks.load(text)
    lines = text.split("\n")  # TOML permits other Unicode line separators inside values.
    pair = None
    for kind in ("defaults", "provider"):
        begin, end = (f"# {side} dots ai-proxy {kind}" for side in ("BEGIN", "END"))
        if begin not in lines and end not in lines:
            continue
        if lines.count(begin) != 1 or lines.count(end) != 1:
            raise ValueError
        start, stop = lines.index(begin), lines.index(end)
        if start >= stop or not hooks.parses("\n".join(lines[:start])):
            raise ValueError
        block = lines[start + 1:stop]
        if kind == "defaults":
            saved = []
            while block and block[0].startswith("# dots ai-proxy original: "):
                line = block.pop(0).split(": ", 1)[1]
                if not re.match(r"^\s*(model|model_provider)\s*=", line):
                    raise ValueError
                saved.append(line)
            if block != ['model = "gpt-6.2-sol"', 'model_provider = "internal-ai-proxy"']:
                raise ValueError
            expected.pop("model")
            expected.pop("model_provider")
            expected.update(hooks.load("\n".join(saved)))
            lines[start:stop + 1] = saved
        else:
            # Codex inserts hooks.state and other tables before a trailing comment.
            # Keep that suffix verbatim rather than deleting through the end marker.
            cut = block.index("timeout_ms = 35000") + 1
            if cut != 8 or block[0] != "[model_providers.internal-ai-proxy]":
                raise ValueError
            provider = expected["model_providers"].pop("internal-ai-proxy")
            auth = provider["auth"]
            url, helper = auth["args"][1], auth["command"]
            if not isinstance(url, str) or not isinstance(helper, str) or provider != {
                "name": "Internal AI Proxy", "base_url": url + "/v1", "wire_api": "responses",
                "auth": {"command": helper, "args": ["--base-url", url], "timeout_ms": 35000},
            }:
                raise ValueError
            pair = (url, helper)
            if not expected["model_providers"]:
                del expected["model_providers"]
            lines[start:stop + 1] = block[cut:]
    result = "\n".join(lines)
    # Reject lookalike markers, changed scope, or any lost/altered user data, including hook trust.
    if hooks.typed(hooks.load(result)) != hooks.typed(expected):
        raise ValueError
    if result != text and customized(expected):
        result = KEEP + "\n" + result
    return result, pair


def regular(path):
    return (path.parent.resolve() == path.parent and not path.is_symlink()
            and path.is_file() and path.stat().st_nlink == 1)


def replace(path, original, updated):
    if updated == original:
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(updated)
            tmp.close()
            if not regular(path) or hooks.read_nofollow(path) != original:
                sys.exit(f"{path.name} changed during migration; rerun setup")
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def update_json(path, edit):
    if not regular(path):
        return
    raw = hooks.read_nofollow(path)
    try:
        data = json.loads(raw, object_pairs_hook=unique_object)
        if not isinstance(data, dict):
            raise ValueError
        updated = deepcopy(data)
        edit(updated)
        if updated != data:
            replace(path, raw, (json.dumps(updated, indent=2, allow_nan=False) + "\n").encode())
    except (ValueError, RecursionError):
        print(f"Unrecognized {path.parent.name} settings; left unchanged", file=sys.stderr)


def main():
    retire_links()
    config = HOME / ".codex/config.toml"
    raw = hooks.read_nofollow(config) if regular(config) else b""
    updated, pair = None, None
    if b"dots ai-proxy" in raw:
        try:
            updated, pair = codex(raw.decode())
        except (ValueError, RecursionError, KeyError, IndexError, TypeError, AttributeError):
            print("Could not verify legacy Codex settings; left unchanged (requires Python 3.11+)", file=sys.stderr)
            print("preserve")

    # Remove a matching custom Claude fragment before dropping its only ownership evidence.
    update_json(HOME / ".claude/settings.json", lambda data: claude(data, pair))
    if updated is not None:
        replace(config, raw, updated.encode())
        raw = updated.encode()
    if KEEP.encode() in raw.split(b"\n"):
        print("preserve")
    update_json(PI / "settings.json", pi)
    origin = HOME / ".config/dots/pi-work-proxy-url"
    if regular(origin) and origin.stat().st_size < 256:
        if old_origin(hooks.read_nofollow(origin).removesuffix(b"\n")):
            origin.unlink()


if __name__ == "__main__":
    main()
