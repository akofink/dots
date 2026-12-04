#!/usr/bin/env python3
"""Test the Pi work launcher with an isolated home and loopback Responses fixture.

Run: python3 test/pi-work-proxy-test.py /absolute/path/to/managed/pi
"""

import errno
import fcntl
import json
import os
import pty
import select
import shlex
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODEL = "gpt-6.2-sol"
DIRECT_MODEL = "gpt-6.2-astra"
ROUTE_ERROR = "work proxy route is unavailable or was changed"


class Responses(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.inputs.append(data["input"])
        self.server.requests.append((self.path, data["model"], self.headers["Authorization"],
                                     data.get("reasoning", {}).get("effort")))
        if self.server.reject:
            self.send_response(403)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"fixture rejected request"}}')
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        part = {"type": "output_text", "text": "fixture-ok", "annotations": []}
        item = {"type": "message", "id": "msg_fixture", "role": "assistant", "content": [part]}
        for event in (
            {"type": "response.created", "response": {"id": "resp_fixture"}},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {"status": "completed", "model": data["model"]}},
        ):
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())


def script(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    path.chmod(0o700)


class Terminal:
    def __init__(self, argv, cwd, env):
        self.master, self.slave = pty.openpty()
        fcntl.ioctl(self.slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
        self.original_mode = termios.tcgetattr(self.slave)
        self.process = subprocess.Popen(argv, cwd=cwd, env=env, stdin=self.slave,
                                        stdout=self.slave, stderr=self.slave)
        self.output = bytearray()

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(timeout=5)
        os.close(self.master)
        os.close(self.slave)

    def read(self, timeout):
        if select.select([self.master], [], [], timeout)[0]:
            try:
                self.output.extend(os.read(self.master, 65536))
            except OSError as err:
                if err.errno != errno.EIO:
                    raise

    def expect(self, text, timeout=15):
        deadline = time.monotonic() + timeout
        while text.encode() not in self.output:
            assert self.process.poll() is None and time.monotonic() < deadline, self.transcript()
            self.read(0.1)

    def send(self, text):
        os.write(self.master, text.encode())

    def finish(self):
        deadline = time.monotonic() + 15
        while self.process.poll() is None:
            assert time.monotonic() < deadline, self.transcript()
            self.read(0.1)
        while select.select([self.master], [], [], 0)[0]:
            self.read(0)
        assert self.process.returncode == 0, self.transcript()
        assert termios.tcgetattr(self.slave) == self.original_mode, "Pi did not restore terminal mode"
        return self.transcript()

    def transcript(self):
        return self.output.decode(errors="replace").replace("\r", "")


@contextmanager
def endpoint():
    with HTTPServer(("127.0.0.1", 0), Responses) as server:
        server.requests, server.inputs, server.reject = [], [], False
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def main(real_pi):
    # Exercise shell quoting in the direct resume command as well as startup.
    with tempfile.TemporaryDirectory(prefix="pi work's proxy.") as tmp, endpoint() as server, endpoint() as direct:
        home = Path(tmp)
        managed = home / ".pi/agent/bin/pi"
        helper = home / ".local/bin/internal-ai-proxy-api-key-helper"
        shim = home / ".local/bin/pi"
        script(managed, '#!/bin/sh\nprintf "direct:%s\\n" "$@"\n')
        launcher = ROOT / "bin/pi-work-proxy"
        shim.parent.mkdir(parents=True)
        shim.symlink_to(managed)
        env = {
            "PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}",
            "HOME": tmp,
            "MACHINE_CLASS": "work",
            "PI_OFFLINE": "1",
            "TERM": "xterm-256color",
        }

        def invoke(executable, *args, **overrides):
            # Pi -p reads piped stdin to EOF; never inherit the caller's.
            return subprocess.run([executable, *args], cwd=home, env=env | overrides,
                                  stdin=subprocess.DEVNULL, text=True, capture_output=True, timeout=30)

        def run(*args, **overrides):
            return invoke(launcher, *args, **overrides)

        link = ROOT / "bin/pi-work-proxy-link"
        assert invoke(link, "on").returncode and shim.readlink() == managed
        assert invoke(link, "on", MACHINE_CLASS="personal").returncode
        assert shim.readlink() == managed

        def expect_success(result, output):
            assert result.returncode == 0 and output in result.stdout, (result.stdout, result.stderr)

        expect_success(run("--direct", "--model", "other"), "direct:--model\ndirect:other")
        expect_success(run("arg with spaces", PI_DIRECT="1"), "direct:arg with spaces")
        expect_success(run("--model", "other", MACHINE_CLASS="personal"), "direct:other")
        expect_success(run("arg", MACHINE_CLASS=""), "direct:arg")
        assert "only supports" in run("--model", "other").stderr
        assert "use --model openai-codex/" in run("--provider", "openai-codex", "--model", DIRECT_MODEL).stderr
        assert "endpoint is not configured" in run().stderr
        assert "not supported" in run("--session", "direct.jsonl").stderr
        assert "not supported" in run("--api-key", "synthetic").stderr

        origin = f"http://127.0.0.1:{server.server_port}"
        provision = home / ".config/dots/pi-work-proxy-url"
        provision.parent.mkdir(parents=True)
        provision.write_text(origin + "\n")
        assert "helper is missing" in run().stderr
        assert "HTTPS origin" in run(INTERNAL_AI_PROXY_URL="https://fake.test@other.test").stderr
        script(helper, "#!/bin/sh\nexit 1\n")
        # The fully qualified spelling can select direct Sol despite the legacy alias.
        args = run("--model", f"openai-codex/{MODEL}").stdout.splitlines()
        start = args.index("direct:--provider")
        assert args[start + 1:start + 4] == ["direct:openai-codex", "direct:--model", f"direct:{MODEL}"]
        managed.unlink()
        managed.symlink_to(real_pi)
        script(helper, f'''#!/bin/sh
[ "$1" = --base-url ] && [ "$2" = "{origin}" ] || exit 1
printf '.\\n' >> "$HOME/mints"
printf 'fixture-key-token-%s\\n' "$(wc -l < "$HOME/mints" | tr -d ' ')"
''')
        (managed.parent.parent / "models.json").write_text(json.dumps({
            "providers": {"direct-fixture": {
                "baseUrl": f"http://127.0.0.1:{direct.server_port}/v1",
                "api": "openai-responses",
                "apiKey": "synthetic-direct",
                "models": [{"id": DIRECT_MODEL, "name": "Astra Fixture"}],
            }},
        }))
        safe_flags = ("--no-extensions", "--no-context-files", "--no-skills", "--no-mcp",
                      "--no-prompt-templates", "--no-themes", "--no-tools", "--no-approve",
                      "--thinking", "off")
        flags = (*safe_flags, "--no-session", "-p", "synthetic")
        assert invoke(link, "on").returncode == 0 and shim.readlink() == launcher
        assert invoke(link, "on").returncode == 0  # idempotent
        expect_success(invoke(shim, *flags), "fixture-ok")
        expect_success(invoke(shim, "--provider", "openai-codex", "--model", MODEL, *flags), "fixture-ok")
        def expected(n):
            return ("/v1/responses", MODEL, f"Bearer fixture-key-token-{n}", "low")

        assert server.requests == [expected(1), expected(2)], server.requests
        switch = home / "switch-model.ts"
        switch.write_text('''export default function (pi) {
  pi.on("session_start", async (_event, ctx) => {
    const model = ctx.modelRegistry.find("direct-fixture", "gpt-6.2-astra");
    if (model) await pi.setModel(model);
  });
}
''')
        result = invoke(shim, "-e", str(switch), *flags)
        expect_success(result, "fixture-ok")
        for selection in (("--model", f"direct-fixture/{DIRECT_MODEL}"),
                          ("--provider", "direct-fixture", "--model", DIRECT_MODEL)):
            expect_success(invoke(shim, *selection, *flags), "fixture-ok")
        direct_request = ("/v1/responses", DIRECT_MODEL, "Bearer synthetic-direct")
        assert [r[:3] for r in direct.requests] == [direct_request] * 3
        assert len((home / "mints").read_text().splitlines()) == 2
        assert server.requests == [expected(1), expected(2)], server.requests

        server.reject = True
        result = run(*flags)
        assert result.returncode and "fixture rejected request" in result.stderr, result
        assert server.requests == [expected(1), expected(2), expected(3)], server.requests
        server.reject = False
        attempts = home / "attempts"
        curl_failure = "printf 'curl: (6) Could not resolve host: fixture-private-host\\n' >&2"
        leak_markers = ("fixture-private-host", "fixture-private-diagnostic", "fixture-key-")

        def no_echo(output):
            assert all(marker not in output for marker in leak_markers)

        def set_helper(body):
            attempts.unlink(missing_ok=True)
            script(helper, f'''#!/bin/sh
[ "$#" = 2 ] && [ "$1" = --base-url ] && [ "$2" = "{origin}" ] || exit 99
printf '.\\n' >> "$HOME/attempts"
{body}
''')

        set_helper(f'''if [ "$(wc -l < "$HOME/attempts")" -eq 1 ]; then
  {curl_failure}
  printf '[internal-ai-proxy-api-key-helper] Error: failed to mint a token through SLAuth\n' >&2
  exit 1
fi
printf 'fixture-key-recovered\\n'
''')
        expect_success(run("--list-models", *safe_flags), MODEL)
        assert not attempts.exists(), "Listing models must not mint credentials"
        result = run(*flags)
        expect_success(result, "fixture-ok")
        no_echo(result.stdout + result.stderr)
        assert attempts.read_text().splitlines() == [".", "."]
        assert server.requests[3:] == [("/v1/responses", MODEL, "Bearer fixture-key-recovered", "low")]
        baseline = list(server.requests)

        for body, count in (
            (f"{curl_failure}\nexit 1", 2),  # Exhausted transport failure.
            ("printf 'curl: (22) The requested URL returned error: 403\\n' >&2\nexit 1", 1),
            (f"{curl_failure}\nprintf 'fixture-private-diagnostic\\n' >&2\nexit 1", 1),
            ("exit 1", 1),  # Unknown/configuration failure.
            (f"{curl_failure}\nprintf 'fixture-key-malformed\\nextra\\n'", 1),
            ("trap '' TERM\n(sleep 60) &\nwait", 1),  # Deadline includes a hanging helper.
        ):
            start = time.monotonic()
            set_helper(body)
            result = run(*flags)
            assert result.returncode and "API key auth failed" in result.stderr, result
            no_echo(result.stdout + result.stderr)
            assert attempts.read_text().splitlines() == ["."] * count
            assert server.requests == baseline, server.requests
            assert time.monotonic() - start < 13, "Credential acquisition exceeded its deadline"

        auth = home / ".pi/agent/auth.json"
        if auth.exists():
            no_echo(auth.read_text())
        sessions = home / ".pi/agent/work-proxy-sessions"
        assert not sessions.exists()
        script(helper, '#!/bin/sh\nprintf "fixture-key-interactive\\n"\n')
        fixture = home / "observe.ts"
        fixture.write_text('''import { appendFileSync } from "node:fs";
export default function (pi) {
  let settled = 0;
  pi.on("resources_discover", (_event, ctx) => ctx.ui.setStatus("fixture", "fixture-ready"));
  pi.on("agent_settled", (_event, ctx) => ctx.ui.setStatus("fixture", "fixture-settled-" + ++settled));
  pi.on("session_shutdown", (event, ctx) => {
    appendFileSync(process.env.HOME + "/shutdowns", `${event.reason} ${ctx.sessionManager.getSessionId()}\\n`);
  });
  pi.registerCommand("fixture-remove-route", { handler: async (_args, ctx) => {
    pi.unregisterProvider("work-responses-proxy");
    ctx.ui.notify("fixture-route-removed");
  } });
  pi.on("before_agent_start", async (event, ctx) => {
    if (event.prompt === "fixture late route change") {
      await pi.setModel({ ...ctx.model, baseUrl: process.env.INTERNAL_AI_PROXY_URL + "/changed-route" });
    }
  });
}
''')
        interactive = (shim, *safe_flags, "-e", str(fixture))
        set_helper('''trap '' TERM
sleep 60 &
printf '%s\\n' "$!" > "$HOME/helper-child"
printf 'fixture-key-canceled\\n'
wait''')
        with Terminal([*interactive, "--no-session", "fixture cancel auth"], home, env) as tty:
            deadline = time.monotonic() + 5
            child = home / "helper-child"
            while not child.exists() or not child.stat().st_size:
                assert time.monotonic() < deadline, tty.transcript()
                tty.read(0.05)
            pid = int(child.read_text())
            try:
                start = time.monotonic()
                tty.send("\x1b")  # The interactive abort binding (Escape).
                tty.expect("fixture-settled")
                assert time.monotonic() - start < 4, "Cancel waited for the credential deadline"
                no_echo(tty.transcript())
                assert attempts.read_text().splitlines() == ["."]
                assert server.requests == baseline, server.requests
                tty.send("\x04")
                no_echo(tty.finish())
                (home / "shutdowns").unlink()
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    state = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                                           text=True, capture_output=True).stdout.strip()
                    if not state or state.startswith("Z"):
                        break
                    time.sleep(0.02)
                else:
                    raise AssertionError("Credential helper descendant survived cancellation")
            finally:
                # Avoid leaving fixture processes running if an assertion fails.
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass

        set_helper("printf 'fixture-key-interactive\\n'")
        with Terminal([*interactive, "fixture proxy prompt"], home, env) as tty:
            tty.expect("fixture-settled-1")
            tty.expect("fixture-ok")
            tty.send("/model Astra Fixture\r")
            tty.expect("Only showing models from configured providers")
            tty.expect("Astra Fixture")
            tty.send("\r")
            tty.expect(f"Model: {DIRECT_MODEL}")
            tty.send("fixture direct prompt\r")
            tty.expect("fixture-settled-2")
            assert attempts.read_text().splitlines() == ["."]
            tty.send(f"/model work-responses-proxy/{MODEL}\r")
            tty.expect(f"Model: {MODEL}")
            tty.send("fixture switched back\r")
            tty.expect("fixture-settled-3")
            assert attempts.read_text().splitlines() == [".", "."]

            # A broken proxy registration must still stop before another request.
            tty.send("/fixture-remove-route\r")
            tty.expect("fixture-route-removed")
            tty.send("must not send\r")
            output = tty.finish()

        (session,) = sessions.glob("*.jsonl")
        header = json.loads(session.read_text().splitlines()[0])
        session_id = header["id"]
        assert (home / "shutdowns").read_text() == f"quit {session_id}\n"
        assert ROUTE_ERROR in output and f"To resume session {session_id}" in output, output
        (resume,) = [line for line in output.splitlines() if line.startswith("pi --direct ")]
        assert shlex.split(resume)[-2:] == ["--session", str(session)], resume
        proxy_request = ("/v1/responses", MODEL, "Bearer fixture-key-interactive", "low")
        assert server.requests == [*baseline, proxy_request, proxy_request]
        assert [r[:3] for r in direct.requests] == [direct_request] * 4
        assert "fixture proxy prompt" in json.dumps(direct.inputs[-1])
        assert "fixture direct prompt" in json.dumps(server.inputs[-1])
        entries = [json.loads(line) for line in session.read_text().splitlines()]
        replies = [e["message"] for e in entries if e["type"] == "message" and e["message"]["role"] == "assistant"]
        assert [msg["provider"] for msg in replies] == ["work-responses-proxy", "direct-fixture", "work-responses-proxy"]
        no_echo(output)
        no_echo(session.read_text())

        # Execute the printed command with the fixture's explicit direct model.
        direct_args = (*safe_flags, "--model", f"direct-fixture/{DIRECT_MODEL}", "--mode", "json", "fixture explicit direct resume")
        result = invoke("/bin/bash", "-c", f"exec {resume} {shlex.join(direct_args)}")
        expect_success(result, "fixture-ok")
        assert json.loads(result.stdout.splitlines()[0])["id"] == session_id, result.stdout
        assert "fixture proxy prompt" in session.read_text() and "fixture explicit direct resume" in session.read_text()
        assert [r[:3] for r in direct.requests] == [direct_request] * 5

        before = list(server.requests)
        with Terminal([*interactive, "--no-session"], home, env) as tty:
            tty.expect("fixture-ready")
            tty.send("/fixture-remove-route\r")
            tty.expect("fixture-route-removed")
            tty.send("must not send\r")
            output = tty.finish()
        assert ROUTE_ERROR in output and "No saved session to resume" in output, output

        with Terminal([*interactive, "--no-session", "fixture late route change"], home,
                      env | {"INTERNAL_AI_PROXY_URL": origin}) as tty:
            output = tty.finish()
        assert ROUTE_ERROR in output and "No saved session to resume" in output, output
        assert server.requests == before, server.requests
        assert len(direct.requests) == 5

        assert invoke(link, "off").returncode == 0 and shim.readlink() == managed
        shim.unlink()
        script(shim, "#!/bin/sh\\nexit 99\\n")
        assert invoke(link, "on").returncode and shim.is_file() and not shim.is_symlink()
    print("pi-work-proxy-test: ok")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
