#!/usr/bin/env python3
"""setup/agent-cap.sh and the agent wrapper in templates/.zshrc, with a throwaway HOME and stand-ins."""
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
ZSH = shutil.which("zsh")


def executable(path, content):
    path.write_text(content)
    path.chmod(0o755)


class Fixture(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.bin = self.base / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        self.calls = self.base / "calls"
        self.unit = self.home / ".config/systemd/user/agents.slice"
        self.env = {"HOME": str(self.home), "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                    "CALLS": str(self.calls)}

    def called(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []


@unittest.skipUnless(shutil.which("envsubst"), "envsubst is required")
class SetupTest(Fixture):
    def setUp(self):
        super().setUp()
        executable(self.bin / "systemctl", '''#!/bin/sh
echo "systemctl $*" >>"$CALLS"
case "$*" in
  '--user show-environment') exit "${NO_MANAGER:-0}" ;;
  '--user is-enabled agents.slice') echo "${SLICE_STATE:-static}" ;;
esac
''')
        executable(self.bin / "getconf", '#!/bin/sh\necho "${CORES:-12}"\n')
        self.env.update(DOTS_SERVICE_HOME=str(self.home), DOTS_UNAME="Linux",
                        DOTS_BACKUP_DIR=str(self.base / "backups"))

    def setup_module(self, **env):
        result = subprocess.run(["bash", str(ROOT / "setup/agent-cap.sh")], env={**self.env, **env},
                                capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result

    def test_quota_is_80_percent_of_the_online_cores(self):
        for cores, quota in (("12", "960%"), ("4", "320%"), ("1", "80%")):
            with self.subTest(cores=cores):
                self.setup_module(CORES=cores)
                lines = self.unit.read_text().splitlines()
                self.assertIn(f"CPUQuota={quota}", lines)
                self.assertIn("CPUWeight=50", lines)

    def test_it_only_reloads_and_never_starts_stops_or_moves_anything(self):
        self.setup_module()
        self.setup_module()
        verbs = {line.split()[2] for line in self.called()}
        self.assertEqual(verbs, {"show-environment", "is-enabled", "daemon-reload"})

    def test_nothing_is_installed_where_it_does_not_apply(self):
        machine_env = self.home / ".config/dots/machine.env"
        for name, env in (("opt-out", {"DOTS_AGENT_CPU_CAP": "0"}), ("macOS", {"DOTS_UNAME": "Darwin"}),
                          ("another account", {"DOTS_SERVICE_HOME": str(self.base)}),
                          ("no user manager", {"NO_MANAGER": "1"}), ("masked", {"SLICE_STATE": "masked"}),
                          ("no core count", {"CORES": "unknown"})):
            with self.subTest(name):
                self.setup_module(**env)
                self.assertFalse(self.unit.exists())
                self.assertNotIn("systemctl --user daemon-reload", self.called())
        machine_env.parent.mkdir(parents=True)
        machine_env.write_text("export DOTS_AGENT_CPU_CAP=0\n")
        self.setup_module()
        self.assertFalse(self.unit.exists())


@unittest.skipUnless(ZSH, "zsh is required")
class WrapperTest(Fixture):
    def setUp(self):
        super().setUp()
        template = (ROOT / "templates/.zshrc").read_text()
        start = template.index("# Agents typed by hand run in agents.slice")
        end = template.index("# rbenv\n", start)
        self.block = self.base / "wrapper.zsh"
        self.block.write_text(template[start:end])
        self.unit.parent.mkdir(parents=True)
        self.unit.write_text("[Slice]\n")
        self.cgroup = self.base / "cgroup"
        self.cgroup.write_text("0::/user.slice/user-1000.slice/user@1000.service/app.slice/x.scope\n")
        self.env["DOTS_PROC_CGROUP"] = str(self.cgroup)
        # The stand-in agent reports its arguments, and exits with a status of its own.
        for name in ("claude", "codex"):
            executable(self.bin / name, f'#!/bin/sh\nprintf "{name}"; printf " [%s]" "$@"; printf "\\n"; exit 7\n')
        executable(self.bin / "systemctl", '''#!/bin/sh
echo "systemctl $*" >>"$CALLS"
printf '%s\\n' 'hc-shutdown-abc.service loaded active exited mark'
''')
        # macOS has no `timeout`.
        executable(self.bin / "timeout", '#!/bin/sh\nshift\nexec "$@"\n')
        # Records the options, then runs what follows `--` in its place, as a scope does.
        executable(self.bin / "systemd-run", '''#!/bin/sh
if [ "$1" = --help ]; then echo "${SYSTEMD_HELP:-  --expand-environment=BOOL}"; exit 0; fi
[ -z "$NO_SCOPE" ] || exit 1
options=
while [ "$1" != -- ]; do options="$options $1"; shift; done
shift
echo "systemd-run$options -- $1" >>"$CALLS"
exec "$@"
''')

    def launch(self, command="claude", flags="-dfi", **env):
        """`command` typed at a prompt: zsh reads it from stdin."""
        return subprocess.run([ZSH, flags], input=f"source {shlex.quote(str(self.block))}\n{command}\n",
                              env={**self.env, **env}, capture_output=True, text=True,
                              timeout=60, start_new_session=True)

    def scopes(self):
        return [line for line in self.called() if line.startswith("systemd-run")]

    def test_a_typed_agent_starts_in_the_slice_with_its_arguments_and_status(self):
        for name in ("claude", "codex"):
            with self.subTest(name):
                self.calls.unlink(missing_ok=True)
                result = self.launch(f"{name} 'a b' '$HOME' --flag ''")
                self.assertEqual(result.stdout, f"{name} [a b] [$HOME] [--flag] []\n", result.stderr)
                self.assertEqual(result.returncode, 7)
                options = ("systemd-run --user --scope --quiet --collect --slice=agents.slice "
                           "--expand-environment=no -p OOMPolicy=continue -p Before=hc-shutdown-abc.service")
                self.assertEqual(self.scopes(), [f"{options} -- true", f"{options} -- {self.bin / name}"])

    def test_an_older_systemd_is_not_given_options_it_rejects(self):
        self.assertEqual(self.launch(SYSTEMD_HELP="--scope").returncode, 7)
        self.assertNotIn("expand-environment", self.calls.read_text())
        self.assertNotIn("OOMPolicy", self.calls.read_text())

    def test_the_program_runs_unchanged_when_the_slice_does_not_apply(self):
        inside = "0::/user.slice/user-1000.slice/user@1000.service/agents.slice"
        for name, change, options in (
                ("already inside", lambda: self.cgroup.write_text(f"{inside}/run-1.scope\n"), {}),
                ("the slice itself", lambda: self.cgroup.write_text(f"{inside}\n"), {}),
                ("not interactive", lambda: None, {"flags": "-df"}),
                ("no scope can be made", lambda: None, {"NO_SCOPE": "1"}),
                ("no unit", self.unit.unlink, {})):
            with self.subTest(name):
                change()
                result = self.launch("claude 'a b'", **options)
                self.assertEqual((result.stdout, result.returncode), ("claude [a b]\n", 7), result.stderr)
                self.assertEqual(self.scopes(), [])
                self.cgroup.write_text("0::/app.slice\n")

    def test_a_missing_program_fails_as_it_would_without_the_wrapper(self):
        (self.bin / "codex").unlink()
        result = self.launch("codex", PATH=f"{self.bin}{os.pathsep}/usr/bin{os.pathsep}/bin")
        if shutil.which("codex", path="/usr/bin:/bin"):
            self.skipTest("a system codex is installed")
        self.assertEqual(result.returncode, 127, result.stderr)
        self.assertEqual(self.scopes(), [])

    def test_wsl_loads_node_before_looking_for_codex(self):
        later = self.base / "node-bin"
        later.mkdir()
        (self.bin / "codex").rename(later / "codex")
        load = f'load_nvm() {{ NVM_LAZY_LOADED=1; PATH="{later}:$PATH"; print loaded }}'
        result = self.launch(f"{load}; codex a; codex b", WSL_DISTRO_NAME="test")
        self.assertEqual(result.stdout, "loaded\ncodex [a]\ncodex [b]\n", result.stderr)
        self.assertEqual(self.scopes()[-1].split()[-1], str(later / "codex"))

    def test_a_command_string_exec_replaces_the_shell_with_the_program(self):
        """A dispatched launch is `zsh -lic 'exec claude'`: the program must keep the terminal's process."""
        for name in ("claude", "codex"):
            executable(self.bin / name, '#!/bin/sh\necho $$\n')
            for unit in (True, False):
                with self.subTest(name, unit=unit):
                    if not unit:
                        self.unit.unlink(missing_ok=True)
                    else:
                        self.unit.write_text("[Slice]\n")
                    shell = subprocess.Popen(
                        [ZSH, "-dfic", f'source "$1"; exec {name}', "test", str(self.block)], env=self.env,
                        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, start_new_session=True)
                    output, _ = shell.communicate(timeout=60)
                    self.assertEqual(output, f"{shell.pid}\n")
                    self.assertEqual(self.scopes(), [])

    def test_wsl_still_loads_node_for_codex_in_a_command_string(self):
        load = 'load_nvm() { NVM_LAZY_LOADED=1; print loaded }'
        result = subprocess.run(
            [ZSH, "-dfic", f'{load}; source "$1"; codex a; codex b', "test", str(self.block)],
            env={**self.env, "WSL_DISTRO_NAME": "test"}, capture_output=True, text=True,
            stdin=subprocess.DEVNULL, timeout=60, start_new_session=True)
        self.assertEqual(result.stdout, "loaded\ncodex [a]\ncodex [b]\n", result.stderr)
        self.assertEqual(self.scopes(), [])

    def test_an_alias_of_the_same_name_does_not_break_the_rest_of_the_file(self):
        result = subprocess.run(
            [ZSH, "-dfi"], input=f"alias claude=other codex=other\nsource {shlex.quote(str(self.block))} && print ok\n",
            env=self.env, capture_output=True, text=True, timeout=60, start_new_session=True)
        self.assertEqual(result.stdout, "ok\n", result.stderr)


if __name__ == "__main__":
    unittest.main()
