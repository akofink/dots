#!/usr/bin/env python3
"""Apply and remove the work-machine Codex provider and model defaults."""
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile


ROOT_START = "# BEGIN dots ai-proxy defaults\n"
ROOT_END = "# END dots ai-proxy defaults\n"
PROVIDER_START = "# BEGIN dots ai-proxy provider\n"
PROVIDER_END = "# END dots ai-proxy provider\n"
SAVED = "# dots ai-proxy original: "


def lines_of(text):
    """Split on LF only, as TOML does; splitlines() also splits on U+2028 and friends."""
    return re.findall(r"[^\n]*\n|[^\n]+\Z", text)


def configure(config, enabled, url, helper):
    root, provider = "", ""
    remaining = []
    block = None
    for line in lines_of(config):
        if line in (ROOT_START, PROVIDER_START):
            block = line
        elif line in (ROOT_END, PROVIDER_END):
            block = None
        elif block == ROOT_START and line.startswith(SAVED):
            remaining.append(line[len(SAVED):])
        elif block is None:
            remaining.append(line)

    if not enabled:
        return "".join(remaining)

    defaults = []
    for index, line in enumerate(remaining):
        if line.lstrip().startswith("["):
            break
        if re.match(r"^\s*(model|model_provider)\s*=", line):
            defaults.append(index)

    saved = [SAVED + remaining.pop(index).rstrip("\n") + "\n" for index in reversed(defaults)]
    root = ROOT_START + "".join(reversed(saved))
    root += 'model = "gpt-6.2-sol"\nmodel_provider = "internal-ai-proxy"\n' + ROOT_END

    if not re.search(r"^\s*\[model_providers\.internal-ai-proxy[.\]]", "".join(remaining), re.M):
        provider = (
            PROVIDER_START
            + "[model_providers.internal-ai-proxy]\n"
            + 'name = "Internal AI Proxy"\n'
            + f"base_url = {json.dumps(url + '/v1')}\n"
            + 'wire_api = "responses"\n'
            + "[model_providers.internal-ai-proxy.auth]\n"
            + f"command = {json.dumps(helper)}\n"
            + f"args = {json.dumps(['--base-url', url])}\n"
            + "timeout_ms = 35000\n"
            + PROVIDER_END
        )

    if provider and remaining and not remaining[-1].endswith("\n"):
        remaining[-1] += "\n"
    return root + "".join(remaining) + provider


def hooks_state():
    """The sibling helper that keeps Codex's hook trust through a rewrite."""
    spec = importlib.util.spec_from_file_location("codex_hooks_state", Path(__file__).with_name("codex-hooks-state.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main():
    settings, mode, url, helper = sys.argv[1:]
    path = Path(settings)
    helper_module = hooks_state()
    if helper_module.symlinked(path):
        print(f"{path} left unchanged: it or its directory is a symlink", file=sys.stderr)
        return

    def current():
        try:
            return helper_module.read_nofollow(path).decode()
        except FileNotFoundError:
            return ""

    try:
        original = current()
    except UnicodeDecodeError:
        print(f"{path} left unchanged: it is not UTF-8", file=sys.stderr)
        return
    if "\r" in original:
        print(f"{path} left unchanged: CR or CRLF line endings are not rewritten", file=sys.stderr)
        return
    # Codex may have written hooks.state inside a managed block; a failure leaves the file alone.
    try:
        base = configure(original, False, url, helper)
        if base != original:
            base = helper_module.carry(original, base)
    except helper_module.CarryError as exc:
        sys.exit(f"{path} left unchanged: Codex hooks.state not carried: {exc}")
    updated = configure(base, mode == "apply", url, helper)
    if updated == original:
        return
    try:
        helper_module.check(original, updated)
    except helper_module.CarryError as exc:
        sys.exit(f"{path} left unchanged: {exc}")

    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as temp:
        try:
            temp.write(updated)
            temp.close()
            if helper_module.symlinked(path) or current() != original:
                sys.exit(f"{path} left unchanged: it changed during the update")
            os.replace(temp.name, path)
        finally:
            Path(temp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    main()
