#!/usr/bin/env python3
"""hooks.state survives every dots rewrite of Codex config.toml. Scratch HOME only."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parent.parent


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), ROOT / "bin" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helper = load("codex-hooks-state")
proxy = load("codex-ai-proxy-settings")

# Fixture values only; they are not trust hashes for any real hook.
STATE = '''[hooks.state]

[hooks.state."/home/u/.codex/hooks.json:session_start:0:0"]
trusted_hash = "sha256:fixture-a"

[hooks.state.'C:\\Users\\a.b\\$HOME [x] "q":stop:0:0']
enabled = false
trusted_hash = "sha256:fixture-b"
'''
TEMPLATE = 'model = "new"\n\n[tui]\nstatus_line = ["a"]\n'
OLD = ('model = "old"\nnote = """\n[hooks.state."fake"]\ntrusted_hash = "no"\n"""\n\n'
       + STATE + '\n[projects."/p"]\ntrust_level = "trusted"\n')


def state(text):
    return tomllib.loads(text).get("hooks", {}).get("state")


class Carry(unittest.TestCase):
    def test_carries_only_state_verbatim_and_idempotently(self):
        result = helper.carry(OLD, TEMPLATE)
        self.assertEqual(state(result), state(OLD))
        self.assertEqual(result, TEMPLATE + "\n" + STATE)
        self.assertNotIn("projects", result)
        self.assertNotIn("fake", result)
        self.assertEqual(helper.carry(result, TEMPLATE), result)

    def test_nothing_to_carry(self):
        for old in ("", 'model = "old"\n', "[hooks]\nother = 1\n"):
            self.assertEqual(helper.carry(old, TEMPLATE), TEMPLATE)

    def test_missing_final_newline(self):
        self.assertEqual(state(helper.carry(STATE.rstrip("\n"), TEMPLATE)), state(STATE))

    def test_any_cr_is_refused(self):
        for old in (STATE.replace("\n", "\r\n"), 'a = 1\r[hooks.state.k]\rtrusted_hash = "x"\r'):
            for operation in (helper.carry, helper.check):
                with self.assertRaises(helper.CarryError) as caught:
                    operation(old, TEMPLATE)
                self.assertEqual(caught.exception.code, helper.CANNOT_CARRY)

    def test_refusals(self):
        for old, code in (
            (STATE + "[broken\n", helper.BAD_OLD),
            ("not [ toml", helper.BAD_OLD),
            ('hooks.state.k.trusted_hash = "x"\n', helper.CANNOT_CARRY),
            ('[hooks]\nstate = { k = { trusted_hash = "x" } }\n', helper.CANNOT_CARRY),
        ):
            with self.assertRaises(helper.CarryError) as caught:
                helper.carry(old, TEMPLATE)
            self.assertEqual(caught.exception.code, code, old)

    def test_without_a_parser_every_write_is_refused(self):
        parser, helper.tomllib = helper.tomllib, None
        self.addCleanup(setattr, helper, "tomllib", parser)
        for old in ("", " \n", 'model = "old"\n', STATE):
            for operation in (helper.carry, helper.check):
                with self.assertRaises(helper.CarryError) as caught:
                    operation(old, TEMPLATE)
                self.assertEqual(caught.exception.code, helper.NO_PARSER)

    def test_proxy_writes_utf8_whatever_the_locale(self):
        old = '# caf\u00e9\u2028# END dots ai-proxy provider\n[hooks.state."caf\u00e9\u2028\u00a0:stop:0:0"]\n' \
              'trusted_hash = "fixture" # \u00a0\n'
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONCOERCECLOCALE="0")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_bytes(old.encode())
            for mode in ("apply", "remove"):
                subprocess.run([sys.executable, str(ROOT / "bin/codex-ai-proxy-settings.py"), str(path), mode,
                                "https://example.invalid", "/h"], check=True, env=env)
                self.assertEqual(state(path.read_bytes().decode()), state(old), mode)
            self.assertIn("# caf\u00e9\u2028# END", path.read_bytes().decode())
        self.assertNotIn('#', helper.carry(old, TEMPLATE))

    def test_notify_installer_keeps_bytes(self):
        spec = importlib.util.spec_from_file_location("signals_install", ROOT / "tmux-agent-signals/install.py")
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            original = ('x = "caf\u00e9"\n' + STATE).encode()
            path.write_bytes(original)
            installer.add_codex_notify(path, Path(tmp) / "hook.py")
            self.assertTrue(path.read_bytes().startswith(b"notify = "))
            self.assertTrue(path.read_bytes().endswith(original))
            self.assertEqual(os.listdir(tmp), ["config.toml"])
            for refused in (STATE.replace("\n", "\r\n").encode(), b"[broken\n", b"\xff\n"):
                path.write_bytes(refused)
                installer.add_codex_notify(path, Path(tmp) / "hook.py")
                self.assertEqual(path.read_bytes(), refused)
            other = Path(tmp) / "other.toml"
            other.write_bytes(original)
            path.unlink()
            path.symlink_to(other)
            installer.add_codex_notify(path, Path(tmp) / "hook.py")
            self.assertEqual(other.read_bytes(), original)

    def test_comments_are_not_carried(self):
        old = ('[hooks.state] # old-a\n# old-b\n[hooks.state."k#1"] # old-c\n# old-d\n'
               'trusted_hash = "x#y" # old-e\nz = \'\'\'\n# kept\n\'\'\'\nl = [ # old-f\n  "#",\n]\n  # old-g\n  ')
        result = helper.carry(old, TEMPLATE)
        self.assertEqual(state(result), state(old))
        self.assertNotIn("old-", result)
        self.assertIn("# kept", result)
        self.assertEqual(helper.carry(result, TEMPLATE), result)

    def test_cr_wins_over_bad_utf8(self):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp) / "old", Path(tmp) / "new"
            old.write_bytes(b"# \xff\r\n")
            new.write_text(TEMPLATE)
            code = subprocess.run([sys.executable, str(ROOT / "bin/codex-hooks-state.py"), str(old), str(new)],
                                  capture_output=True).returncode
            self.assertEqual(code, helper.CANNOT_CARRY)

    def test_every_parser_failure_is_unparseable(self):
        for extra in ("n = 9223372036854775808", "n = [-9223372036854775809]", "f = 1e999", "d = " + "[" * 150 + "]" * 150, "n = " + "9" * 5000, "d = " + "[" * 100000):
            with self.assertRaises(helper.CarryError) as caught:
                helper.carry(STATE + "\n[x]\n" + extra + "\n", TEMPLATE)
            self.assertEqual(caught.exception.code, helper.BAD_OLD)

    def test_new_trust_is_refused(self):
        for old in ("", STATE.replace("fixture-a", "fixture-c")):
            with self.assertRaises(helper.CarryError):
                helper.carry(old, STATE)

    def test_tables_split_around_a_block_are_rejoined(self):
        first, second = STATE.split("\n[hooks.state.'")
        second = "[hooks.state.'" + second
        old = first + "\n[tui]\nstatus_line = [\"a\"]\n\n" + second
        result = helper.carry(old, 'model = "new"\n\n' + first)
        self.assertEqual(state(result), state(STATE))

    def test_type_changes_are_refused(self):
        with self.assertRaises(helper.CarryError):
            helper.check('[hooks.state.k]\nenabled = true\n', '[hooks.state.k]\nenabled = 1\n')

    def test_proxy_block_removal_keeps_state(self):
        enabled = proxy.configure(TEMPLATE, True, "https://example.invalid", "/h")
        inside = enabled.replace(proxy.PROVIDER_END, "\n" + STATE + proxy.PROVIDER_END)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            for mode in ("apply", "remove"):
                path.write_text(inside)
                command = [sys.executable, str(ROOT / "bin/codex-ai-proxy-settings.py"), str(path), mode,
                           "https://example.invalid", "/h"]
                subprocess.run(command, check=True)
                result = path.read_text()
                self.assertEqual(state(result), state(STATE), mode)
                subprocess.run(command, check=True)
                self.assertEqual(path.read_text(), result, mode)


class Setup(unittest.TestCase):
    """The real shell functions from setup/llm.sh, with util.sh's eval_template."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.config = self.home / ".codex/config.toml"
        self.config.parent.mkdir()
        self.backups = self.home / "backups"

    def run_functions(self, calls):
        script = '''
set -euo pipefail
source "$DOTS_REPO/setup/util.sh"
for name in codex_config_symlinked backup_codex_config install_codex_config create_codex_config render_codex_config sync_codex_agent_inbox; do
  eval "$(awk -v f="$name() {" '$0 == f { p = 1 } p { print } p && /^}/ { exit }' "$DOTS_REPO/setup/llm.sh")"
done
agent_inbox_attended_enabled() { return 0; }
agent_inbox_adapter() { printf '%s' "$HOME/adapter"; }
''' + calls
        adapter = self.home / "adapter"
        adapter.write_text('#!/bin/sh\necho \'{"codex_config":["mcp_servers.agent-inbox.command=\\"true\\""]}\'\n')
        adapter.chmod(0o755)
        env = dict(os.environ, HOME=str(self.home), DOTS_REPO=str(ROOT), ENV_SETUP_COMPLETE="1",
                   DOTS_BACKUP_DIR=str(self.backups))
        env.pop("UTIL_SETUP_COMPLETE", None)
        return subprocess.run(["bash", "-c", script], env=env, check=True, capture_output=True, text=True)

    def backed_up(self):
        return [p.read_text() for p in self.backups.rglob("*.old.*")]

    def test_no_existing_file_then_repeated_runs(self):
        self.run_functions("render_codex_config; sync_codex_agent_inbox")
        self.assertIsNone(state(self.config.read_text()))
        self.config.write_text(self.config.read_text() + "\n" + STATE)
        self.run_functions("render_codex_config; sync_codex_agent_inbox")
        first = self.config.read_text()
        self.run_functions("render_codex_config; sync_codex_agent_inbox; sync_codex_agent_inbox")
        self.assertEqual(self.config.read_text(), first)
        self.assertEqual(state(first), state(STATE))

    def test_atlassian_mcp_is_work_only_and_preserves_hook_trust(self):
        self.config.write_text(STATE)
        for role in ("work", "work", "personal"):
            self.run_functions(f"MACHINE_CLASS={role} render_codex_config")
            config = tomllib.loads(self.config.read_text())
            self.assertEqual(config["hooks"]["state"], state(STATE))
            self.assertEqual(config.get("mcp_servers", {}), {"atlassian-remote": {
                "url": "https://mcp.atlassian.com/v2/mcp",
            }} if role == "work" else {})

    def test_sync_keeps_state_written_inside_the_block(self):
        self.config.write_text('model = "m"\n')
        self.run_functions("sync_codex_agent_inbox")
        synced = self.config.read_text()
        self.config.write_text(synced.replace("# END agent-inbox", "\n" + STATE + "# END agent-inbox"))
        self.run_functions("sync_codex_agent_inbox")
        first = self.config.read_text()
        self.assertEqual(state(first), state(STATE))
        self.assertEqual(first.count("# END agent-inbox"), 1)
        self.run_functions("sync_codex_agent_inbox")
        self.assertEqual(self.config.read_text(), first)

    def test_marker_lines_in_a_string_cannot_expose_trust(self):
        # Stripping the marker lines would turn this string's contents into a live trust entry.
        hidden = '# BEGIN agent-inbox (dots; host switch agent-workflow/direct-cli.json)\nx = """\n# END agent-inbox\n' \
                 '[hooks.state.k]\ntrusted_hash = "forged"\n# """\n'
        self.assertIsNone(state(hidden))
        self.config.write_text(hidden)
        self.run_functions("sync_codex_agent_inbox")
        self.assertEqual(self.config.read_text(), hidden)

    def test_unwritable_forms_and_symlinks_are_left_alone(self):
        dotted = 'hooks.state.k.trusted_hash = "fixture"\n'
        self.config.write_text(dotted)
        self.run_functions("render_codex_config")
        self.assertEqual(self.config.read_text(), dotted)
        other = self.home / "other.toml"
        other.write_text(STATE)
        self.config.unlink()
        self.config.symlink_to(other)
        self.run_functions("render_codex_config; sync_codex_agent_inbox")
        self.assertTrue(self.config.is_symlink())
        self.assertEqual(other.read_text(), STATE)

    def test_without_a_parser_render_neither_creates_nor_changes(self):
        shim = self.home / "shim"
        shim.mkdir()
        python = shim / "python3"
        # python3 with tomllib made unimportable, as before 3.11.
        python.write_text(f"""#!{sys.executable}
import runpy, sys
sys.modules["tomllib"] = None
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
""")
        python.chmod(0o755)
        calls = 'PATH="$HOME/shim:$PATH"; render_codex_config'
        self.run_functions(calls)
        self.assertFalse(self.config.exists())
        for existing in ("", 'model = "old"\n'):
            self.config.write_text(existing)
            self.run_functions(calls + "; sync_codex_agent_inbox")
            self.assertEqual(self.config.read_text(), existing)

    def test_symlinked_codex_directory_is_left_alone(self):
        shared = self.home / "shared"
        shared.mkdir()
        self.config.parent.rmdir()
        self.config.parent.symlink_to(shared)
        for existing in (None, STATE):
            if existing:
                (shared / "config.toml").write_text(existing)
            self.run_functions("render_codex_config; sync_codex_agent_inbox")
            subprocess.run([sys.executable, str(ROOT / "bin/codex-ai-proxy-settings.py"), str(self.config), "apply",
                            "https://example.invalid", "/h"], check=True, capture_output=True)
            self.assertEqual([p.read_text() for p in shared.iterdir()], [existing] if existing else [])

    def test_cr_files_are_left_byte_for_byte(self):
        enabled = proxy.configure(TEMPLATE + "\n" + STATE, True, "https://example.invalid", "/h")
        for content in (enabled.replace("\n", "\r\n").encode(),
                        b'a = 1\r[hooks.state.k]\rtrusted_hash = "x"\r'):
            self.config.write_bytes(content)
            self.run_functions("render_codex_config; sync_codex_agent_inbox")
            for mode in ("apply", "remove"):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "bin/codex-ai-proxy-settings.py"), str(self.config), mode,
                     "https://example.invalid", "/h"], check=True, capture_output=True, text=True)
                self.assertIn("left unchanged", result.stderr)
            self.assertEqual(self.config.read_bytes(), content)

    def test_a_config_appearing_meanwhile_is_not_replaced(self):
        self.config.write_text(STATE)
        self.run_functions('create_codex_config /dev/null "$HOME/.codex/config.toml"')
        self.assertEqual(self.config.read_text(), STATE)
        self.assertEqual(os.listdir(self.config.parent), ["config.toml"])

    def test_unparseable_file_is_left_and_backed_up(self):
        broken = STATE + "[broken\n"
        self.config.write_text(broken)
        self.run_functions("sync_codex_agent_inbox")
        self.assertEqual(self.config.read_text(), broken)
        result = self.run_functions("render_codex_config; render_codex_config")
        self.assertIn("unchanged", result.stderr)
        self.assertEqual(self.config.read_text(), broken)
        self.assertEqual(self.backed_up(), [broken])

    def test_backup_is_of_the_snapshot_not_the_live_file(self):
        self.config.write_text("repaired\n")
        snapshot = self.home / "snapshot"
        snapshot.write_text("broken\n")
        self.run_functions('backup_codex_config /dev/null "$HOME/.codex/config.toml"')
        self.run_functions('backup_codex_config "$HOME/snapshot" "$HOME/.codex/config.toml"; '
                           'backup_codex_config "$HOME/snapshot" "$HOME/.codex/config.toml"')
        self.assertEqual(sorted(self.backed_up()), ["", "broken\n"])

    def test_backups_never_clobber_or_trust_a_link(self):
        self.config.write_text("same\n")
        folder = self.backups / str(self.config).lstrip("/").rsplit("/", 1)[0]
        folder.mkdir(parents=True)
        (folder / "config.toml.old.260101000000").symlink_to(self.config)
        (self.home / "date").write_text("#!/bin/sh\necho 260101000000\n")
        (self.home / "date").chmod(0o755)
        self.run_functions('PATH="$HOME:$PATH"; backup_codex_config "$HOME/.codex/config.toml" "$HOME/.codex/config.toml"')
        copy = folder / "config.toml.old.260101000001"
        self.assertEqual(copy.read_text(), "same\n")
        self.assertFalse(copy.is_symlink())

    def test_a_failed_filter_changes_nothing(self):
        self.config.write_text('model = "m"\n')
        self.run_functions('awk() { if [[ "$1" == -v && "$2" == b=* ]]; then return 1; fi; command awk "$@"; }; '
                           'set +e; sync_codex_agent_inbox')
        self.assertEqual(self.config.read_text(), 'model = "m"\n')

    def test_read_refuses_a_symlinked_directory(self):
        self.config.write_text(STATE)
        link = self.home / "link"
        link.symlink_to(self.config.parent)
        self.assertEqual(helper.read_nofollow(self.config), STATE.encode())
        with self.assertRaises(OSError):
            helper.read_nofollow(link / "config.toml")

    def test_diagnostics_do_not_quote_keys(self):
        self.config.write_text('[hooks.state."/sentinel/key"]\n[hooks.state."/sentinel/key"]\n')
        result = self.run_functions("render_codex_config; sync_codex_agent_inbox")
        self.assertNotIn("sentinel", result.stderr)
        self.assertIn("at line 2", result.stderr)


if __name__ == "__main__":
    unittest.main()
