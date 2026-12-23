#!/usr/bin/env python3
"""Exercise the approved terminal and browser board with portable notes."""
import contextlib
import json
import os
import runpy
import select
import shlex
import signal
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

# Recorded from akagent with the revision guard; `operator list` omits a revision of 0.
ASK = {'rank': 1, 'id': 'ask-board', 'type': 'confirm', 'kind': 'decision', 'urgency': 'normal', 'blocking': False,
       'from': 'agent:one', 'from_name': 'agent:one', 'task': '', 'age': '0s', 'expires': '',
       'title': 'Review board layout', 'options': 'y=yes,n=no', 'recommended': '', 'default': '', 'artifact': '',
       'detail': '', 'malformed': False}
ANSWER_HELP = 'usage: "Usage: akagent operator answer <ask-id> (--choice <key> | --choices <key,key> | --text <answer>) [--note <note>] [--expected-revision <revision>] [--format <toon|json>]"\n'
UNGUARDED_HELP = 'usage: "Usage: akagent operator answer <ask-id> (--choice <key> | --choices <key,key> | --text <answer>) [--note <note>] [--format <toon|json>]"\n'
STAND_IN = """#!/usr/bin/env python3
import json, os, pathlib, sys
home = pathlib.Path(os.environ["HOME"])
args = sys.argv[1:]
if os.getenv("BACKEND_FAIL"):
    print("backend unavailable"); sys.exit(4)
if args[0] == "task":
    print((home / "tasks.json").read_text())
elif args[1] == "list":
    print((home / "asks.json").read_text())
elif args[1] == "status":
    print((home / "status.json").read_text())
elif args[1:] == ["answer", "--help"]:
    print((home / "answer-help.txt").read_text())
elif args[1] == "answer":
    with (home / "answers.log").open("a") as log:
        log.write(json.dumps(args[2:]) + "\\n")
    if os.getenv("ANSWER_FAIL"):
        print("error:\\n  category: internal\\n  message: Failed to acknowledge the ask"); sys.exit(1)
    print(json.dumps({"id": args[2], "answer_id": "ans-" + args[2], "to": "agent:one", "created": True}))
"""


class AgentBoardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.notes = base / 'notes'
        self.env = dict(os.environ, HOME=str(base), NOTES_REPO=str(self.notes), PERSONAL_ACTION_HOST='workstation', MACHINE_CLASS='work')
        self.env['PATH'] = str(base) + os.pathsep + self.env['PATH']
        (self.notes / 'agents').mkdir(parents=True)
        (self.notes / 'reference').mkdir()
        card = self.notes / 'dated/2026/12/dispatches/workstation/workflow-review/cards/layout.md'
        card.parent.mkdir(parents=True)
        card.write_text('---\ntitle: Review board layout\n---\nCompare the two layouts.\n![Options](options.svg)\n')
        (card.parent / 'options.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20"><text x="1" y="10">Both</text></svg>')
        (card.parent.parent / 'note.md').write_text('kind: change\nparent: workflow-port\nneeds: [cards]\nfound_from: none\n')
        (self.notes / 'agents/directions.md').write_text('# Standing directions\n\n## d-abc123\n\n- scope: work\n- text: Use local tools.\n')
        (self.notes / 'reference/operator-action-list.md').write_text('## Machine-wide actions (by host)\n### Operator actions\n#### workstation\n- [ ] Review the layout.\n#### other-host\n- [ ] Do not show this.\n')
        (self.notes / 'reference/workflow-backlog.md').write_text('## Open\n\n- [shared] Improve the workflow.\n\n## Maintenance\n')
        self.card = card
        self.output = base / 'board.html'
        data = {'tasks': [{'id': 'workflow-review', 'title': 'Review local workflow', 'status': 'created'}]}
        asks = {'asks': [dict(ASK, artifact=str(card))]}
        self.tasks_file = base / 'tasks.json'
        self.asks_file = base / 'asks.json'
        self.tasks_file.write_text(json.dumps(data))
        self.asks_file.write_text(json.dumps(asks))
        self.status_file = base / 'status.json'
        self.status_file.write_text(json.dumps({'operator': {'enabled': True, 'reason': 'enabled', 'agent_environment': False}}))
        self.help_file = base / 'answer-help.txt'
        self.help_file.write_text(ANSWER_HELP)
        self.answers = base / 'answers.log'
        command = base / 'akagent'
        command.write_text(STAND_IN)
        command.chmod(0o755)

    # The answer tests' intent: `agent-board --answer` shows the exact open ask, sends only a typed and
    # confirmed answer guarded by the shown revision, and never retries.
    def set_ask(self, **changes):
        self.asks_file.write_text(json.dumps({'asks': [dict(ASK, artifact=str(self.card), **changes)]}))

    def sent(self):
        return [json.loads(line) for line in self.answers.read_text().splitlines()] if self.answers.exists() else []

    def answer_in_terminal(self, *steps, env=None):
        """Run --answer on a pty. Each step waits for a prompt, then types a line or runs a callable."""
        master, slave = os.openpty()
        process = subprocess.Popen([str(ROOT / 'bin/agent-board'), '--answer', 'ask-board'], env={**self.env, **(env or {})},
                                   stdin=slave, stdout=slave, stderr=slave, start_new_session=True,
                                   # A background test run ignores SIGINT; an operator's terminal does not.
                                   preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        os.close(slave)
        self.addCleanup(os.close, master)
        self.addCleanup(process.kill)
        output = ''

        def read():
            self.assertTrue(select.select([master], [], [], 20)[0], 'terminal went quiet:\n' + output)
            try:
                return os.read(master, 4096).decode()
            except OSError:
                return ''

        seen = 0
        for prompt, action in steps:
            while prompt not in output[seen:]:
                chunk = read()
                self.assertTrue(chunk, f'no {prompt!r} prompt:\n{output}')
                output += chunk
            seen = output.index(prompt, seen) + len(prompt)
            if callable(action):
                action(process, master)
            else:
                os.write(master, (action + '\n').encode())
        while chunk := read():
            output += chunk
        return process.wait(timeout=20), output

    def test_confirmed_answer_carries_the_shown_revision(self):
        self.card.write_text('Compare the two layouts.\n\x1b[2J\n![Options](options.svg)\n')
        for kind, changes, typed, expected in (
                ('confirm', {}, 'y', ['--choice', 'y', '--expected-revision', '0']),
                ('poll', {'revision': 2, 'changed': 'title'}, 'n', ['--choice', 'n', '--expected-revision', '2']),
                ('multi', {}, 'y, n', ['--choices', 'y,n', '--expected-revision', '0']),
                ('text', {}, 'use the wide one; $(true)', ['--text', 'use the wide one; $(true)', '--expected-revision', '0']),
                ('provide', {}, 'ready', ['--text', 'ready', '--expected-revision', '0'])):
            with self.subTest(kind):
                self.answers.unlink(missing_ok=True)
                self.set_ask(type=kind, **changes)
                status, output = self.answer_in_terminal(('(empty cancels): ', typed), ('Type yes', 'yes'))
                self.assertEqual(status, 0, output)
                self.assertEqual(self.sent(), [['ask-board', *expected, '--format', 'json']])
                for shown in ('ask-board', f"revision: {changes.get('revision', 0)}", 'Review board layout', 'Compare the two layouts.'):
                    self.assertIn(shown, output)
                self.assertNotIn('\x1b', output)

    def test_answer_indents_continuation_lines(self):
        self.set_ask(detail='Two layouts.\nrecommended: n\r\nPick one.')
        status, output = self.answer_in_terminal(('(empty cancels): ', ''))
        self.assertEqual(status, 1, output)
        self.assertIn('detail: Two layouts.\n  recommended: n\n  Pick one.\n', output.replace('\r\n', '\n'))

    def test_cancel_or_change_sends_nothing(self):
        def close_input(process, master):
            os.write(master, b'\x04')

        def interrupt(process, master):
            process.send_signal(signal.SIGINT)
            # CPython holds an interrupt that lands between the prompt and its read until a line arrives.
            # The line is `yes`, so a send would show an interrupt that was ignored.
            with contextlib.suppress(OSError):
                os.write(master, b'yes\n')

        def then_yes(change):
            def act(process, master):
                change()
                os.write(master, b'yes\n')
            return act

        first, confirm = '(empty cancels): ', 'Type yes'
        cases = {
            'empty answer': [(first, '')],
            'declined': [(first, 'y'), (confirm, 'no')],
            'choice repeated instead of yes': [(first, 'y'), (confirm, 'y')],
            'end of input': [(first, close_input)],
            'interrupt': [(first, 'y'), (confirm, interrupt)],
            'revised': [(first, 'y'), (confirm, then_yes(lambda: self.set_ask(revision=1)))],
            'card edited': [(first, 'y'), (confirm, then_yes(lambda: self.card.write_text('Compare three layouts.\n')))],
            'figure edited': [(first, 'y'), (confirm, then_yes(lambda: (self.card.parent / 'options.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')))],
            'closed': [(first, 'y'), (confirm, then_yes(lambda: self.asks_file.write_text('{"asks": []}')))],
        }
        original = self.card.read_text()
        for name, steps in cases.items():
            with self.subTest(name):
                self.card.write_text(original)
                # Neither is ever picked for the operator.
                self.set_ask(recommended='y', default='n')
                status, output = self.answer_in_terminal(*steps)
                self.assertEqual(status, 1, output)
                self.assertEqual(self.sent(), [])

    def test_answer_refuses_before_prompting(self):
        def refused(message, env=None):
            status, output = self.answer_in_terminal(env=env)
            self.assertEqual(status, 1, output)
            self.assertIn(message, output)
            self.assertNotIn('(empty cancels)', output)

        self.asks_file.write_text('{"asks": []}')
        refused('not open')
        self.set_ask(type='ack')
        refused('akagent operator dismiss ask-board')
        self.asks_file.write_text(json.dumps({'asks': [dict(ASK, artifact=str(self.card.parent / 'missing.md'))]}))
        refused('unreadable card')
        self.set_ask()
        self.help_file.write_text(UNGUARDED_HELP)
        refused('cannot guard the revision')
        self.help_file.write_text(ANSWER_HELP)
        for state, message in (({'enabled': True, 'agent_environment': True}, 'operator-only'),
                               ({'enabled': False, 'reason': 'AKAGENT_OPERATOR=off', 'agent_environment': False}, 'disabled')):
            self.status_file.write_text(json.dumps({'operator': state}))
            refused(message)
        self.status_file.write_text(json.dumps({'operator': {'enabled': True, 'agent_environment': False}}))
        piped = subprocess.run([str(ROOT / 'bin/agent-board'), '--answer', 'ask-board'], env=self.env,
                               input='y\nyes\n', capture_output=True, text=True)
        self.assertEqual(piped.returncode, 1)
        self.assertIn('interactive terminal', piped.stderr)
        self.assertEqual(self.sent(), [])

    def test_unconfirmed_answer_is_not_retried(self):
        status, output = self.answer_in_terminal(('(empty cancels): ', 'y'), ('Type yes', 'yes'), env={'ANSWER_FAIL': '1'})
        self.assertEqual(status, 1, output)
        self.assertIn('answer not confirmed', output)
        self.assertIn('Failed to acknowledge the ask', output)
        self.assertEqual(len(self.sent()), 1)

    def run_board(self, *args):
        return subprocess.run([str(ROOT / 'bin/agent-board'), *args], env=self.env, text=True, capture_output=True, check=True)

    def test_board_and_card_view(self):
        text = self.run_board().stdout
        for expected in ('Review local workflow', 'kind: change', 'parent: workflow-port', 'ask-board', 'Directions: work', 'Use local tools.', 'Review the layout.', 'Improve the workflow.'):
            self.assertIn(expected, text)
        self.assertNotIn('Do not show this.', text)
        self.assertEqual(subprocess.check_output([str(ROOT / 'bin/card-open'), 'ask-board'], env=self.env, text=True), self.card.read_text())
        self.run_board('--medium', 'both', '--output', str(self.output))
        page = self.output.read_text()
        for expected in ('Review board layout', '<svg ', 'Both</text>', 'agent-board --answer ask-board'):
            self.assertIn(expected, page)
        for unexpected in ('akagent operator answer', '<form', '<input', '<script'):
            self.assertNotIn(unexpected, page)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)

    # Intent (task DOTS-25): the board shows the level the dispatcher asked for, struck through when
    # the served level fell, and the model with its effort, from the route.* facts akagent lists.
    def task_line(self, output, ident):
        return next(line for line in output.splitlines() if line.startswith(f'- {ident} |'))

    def test_route_metadata_shows_level_and_model(self):
        route = {'route.execution': 'exec-1', 'route.escalations': '0', 'route.rule': 'kind table',
                 'route.reason': 'selected ranked; premium asked', 'route.effort': 'high',
                 'route.level_asked': 'high', 'route.level_served': 'medium',
                 'route.model': 'anthropic/claude-sonnet-5-5'}
        tasks = [
            {'id': 'fell', 'title': 'Fell', 'status': 'created', 'metadata': route},
            {'id': 'held', 'title': 'Held', 'status': 'created',
             'metadata': dict(route, **{'route.level_asked': 'medium', 'route.effort': 'xhigh', 'route.model': 'xai/grok-4-7'})},
            {'id': 'other', 'title': 'Other', 'status': 'created', 'metadata': {'owner': 'someone'}},
            {'id': 'plain', 'title': 'Plain', 'status': 'created'},
        ]
        self.tasks_file.write_text(json.dumps({'tasks': tasks}))
        self.run_board('--medium', 'both', '--output', str(self.output))
        self.assertIn('level: h\u0336i\u0336g\u0336h\u0336 medium, model: anthropic/claude-sonnet-5-5 high', self.output.read_text())
        text = self.run_board().stdout
        self.assertTrue(self.task_line(text, 'fell').endswith('| level: h\u0336i\u0336g\u0336h\u0336 medium, model: anthropic/claude-sonnet-5-5 high'))
        self.assertTrue(self.task_line(text, 'held').endswith('| level: medium, model: xai/grok-4-7 xhigh'))
        for ident in ('other', 'plain'):
            self.assertNotIn('level:', self.task_line(text, ident))
            self.assertNotIn('model:', self.task_line(text, ident))
            self.assertTrue(self.task_line(text, ident).rstrip().endswith('| created |'))

    def test_route_metadata_survives_notes_fields(self):
        self.tasks_file.write_text(json.dumps({'tasks': [{'id': 'workflow-review', 'title': 'Review local workflow', 'status': 'created',
                                                          'metadata': {'route.level_served': 'low', 'route.model': 'openai/luna-6', 'route.effort': 'medium'}}]}))
        line = self.task_line(self.run_board().stdout, 'workflow-review')
        self.assertTrue(line.endswith('kind: change, parent: workflow-port, needs: [cards], found_from: none, level: low, model: openai/luna-6 medium'), line)

    def test_live_notes_fresh_asks_and_work_scope(self):
        base = Path(self.tmp.name)
        root = base / 'worktrees'
        root.mkdir()
        agent = base / 'notes-agent'
        self.env.update(NOTES_AGENT_REPO=str(agent), NOTES_WORKTREE_ROOT=str(root))
        git = lambda *args: subprocess.run(['git', *map(str, args)], env=self.env, check=True, capture_output=True, text=True)
        for repo in (self.notes, agent):
            repo.mkdir(exist_ok=True)
            git('init', '-q', repo)
            git('-C', repo, 'add', '.')
            git('-C', repo, '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', 'commit', '--allow-empty', '-qm', 'Initial notes')
        live = root / 'workflow-review'
        git('-C', agent, 'worktree', 'add', '-qb', 'docs/workflow-review', live, 'HEAD')
        note = live / 'dated/2026/12/dispatches/workstation/workflow-review/change.md'
        note.parent.mkdir(parents=True)
        note.write_text('kind: change\nparent: unpublished-parent\nneeds: [live]\n')
        operator_live = root / 'task-000'
        git('-C', self.notes, 'worktree', 'add', '-qb', 'docs/task-000', operator_live, 'HEAD')
        operator_note = operator_live / 'dated/2026/12/dispatches/workstation/task-000/change.md'
        operator_note.parent.mkdir(parents=True)
        operator_note.write_text('kind: operation\nparent: operator-live\n')
        unrelated = base / 'unrelated' / 'task-001'
        unrelated.parent.mkdir()
        git('-C', agent, 'worktree', 'add', '-qb', 'docs/task-001', unrelated, 'HEAD')
        unrelated_note = unrelated / 'dated/2026/12/dispatches/workstation/task-001/change.md'
        unrelated_note.parent.mkdir(parents=True)
        unrelated_note.write_text('kind: change\nparent: unrelated-private\n')
        retired = root / '.notes-task-retired' / 'task-002' / 'dated/2026/12/dispatches/workstation/task-002'
        retired.mkdir(parents=True)
        (retired / 'change.md').write_text('kind: change\nparent: retired-private\n')
        (self.notes / 'agents/directions.md').write_text('# Directions\n\n## d-work1\n- scope: work\n- text: Work direction.\n\n## d-all1\n- scope: everywhere\n- text: Shared direction.\n\n## d-personal1\n- scope: personal\n- text: Personal only.\n')
        tasks = [{'id': f'task-{n:03}', 'title': f'Task {n}', 'status': 'created'} for n in range(279)]
        tasks.append({'id': 'workflow-review', 'title': 'Review local workflow', 'status': 'created', 'parent': 'linked-parent', 'needs': ['linked-task']})
        self.tasks_file.write_text(json.dumps({'tasks': tasks}))
        self.asks_file.write_text('{"asks": []}')
        real_git = subprocess.check_output(['which', 'git'], text=True).strip()
        wrapper = base / 'git'
        late = json.dumps({'asks': [{'id': 'late-ask', 'title': 'Late ask', 'type': 'confirm', 'artifact': str(self.card)}]})
        wrapper.write_text('#!/bin/sh\ncase "$*" in *"worktree list"*) printf %s ' + shlex.quote(late) + ' > "$HOME/asks.json"; if [ "${FAIL_WORKTREE_LIST:-}" = 1 ]; then echo "worktree list failed" >&2; exit 1; fi;; esac\nexec ' + shlex.quote(real_git) + ' "$@"\n')
        wrapper.chmod(0o755)
        text = self.run_board('--medium', 'both', '--output', str(self.output)).stdout
        page = self.output.read_text()
        for output in (text, page):
            self.assertIn('kind: change', output)
            self.assertIn('parent: linked-parent', output)
            self.assertIn('needs: [linked-task]', output)
            self.assertIn('parent: operator-live', output)
            self.assertIn('Work direction.', output)
            self.assertIn('Shared direction.', output)
            self.assertNotIn('Personal only.', output)
            self.assertNotIn('unrelated-private', output)
            self.assertNotIn('retired-private', output)
            self.assertLess(output.index('late-ask'), output.index('Task 0'))
        self.assertLess(page.index('<article>'), page.index('Task 0'))
        self.assertNotIn('unpublished-parent', text)
        note.write_text('kind: change\nparent: unpublished-parent\n')
        tasks[-1].pop('parent')
        self.tasks_file.write_text(json.dumps({'tasks': tasks}))
        self.assertIn('parent: unpublished-parent', self.run_board().stdout)
        (note.parent / 'answer.md').write_text('kind: answer\n')
        text = self.run_board('--medium', 'both', '--output', str(self.output)).stdout
        for output in (text, self.output.read_text()):
            self.assertIn('notes: ambiguous', output)
            self.assertIn('late-ask', output)
            self.assertIn('parent: operator-live', output)
        failure = subprocess.run([str(ROOT / 'bin/agent-board'), '--medium', 'both', '--output', str(self.output)],
                                 env={**self.env, 'FAIL_WORKTREE_LIST': '1'}, text=True, capture_output=True, check=True)
        for output in (failure.stdout, self.output.read_text()):
            self.assertIn('Notes worktree discovery failed; live headers unavailable', output)
            self.assertIn('late-ask', output)
            self.assertNotIn('parent: operator-live', output)

    def test_notes_index_traversal_is_linear(self):
        # Each extra task adds only its own folder read, not another tree traversal.
        dispatch = self.notes / 'dated/2026/12/dispatches/workstation'
        ids = ['workflow-review']
        for n in range(279):
            ident = f'task-{n:03}'
            ids.append(ident)
            folder = dispatch / ident
            folder.mkdir()
            (folder / 'change.md').write_text('kind: change\n')
        board = runpy.run_path(str(ROOT / 'bin/agent-board'))
        scandir = os.scandir
        counts = []
        for selected in (ids[:1], ids):
            visited = []
            def count(path):
                visited.append(str(path))
                return scandir(path)
            with patch.dict(os.environ, self.env, clear=True), patch('os.scandir', side_effect=count):
                index, warnings = board['notes_index'](self.notes, [{'id': ident} for ident in selected])
            self.assertEqual(warnings, [])
            self.assertEqual(len(index), len(selected))
            counts.append(len(visited))
        self.assertEqual(counts[1] - counts[0], 279)

    def test_open_uses_windows_on_wsl(self):
        # xdg-open in WSL finds no Linux browser, so the page goes to Windows' default handler.
        board = runpy.run_path(str(ROOT / 'bin/agent-board'))
        paths = {('-w', '/tmp/board.html'): r'\\wsl.localhost\Ubuntu\tmp\board.html',
                 (r'C:\Windows\System32\cmd.exe',): '/mnt/c/Windows/System32/cmd.exe'}
        def wslpath(command, **_):
            return subprocess.CompletedProcess(command, 0, stdout=paths[tuple(command[1:])] + '\n')
        wsl = os.uname_result(('Linux', 'host', '6.6.0-microsoft-standard-WSL2', '#1', 'x86_64'))
        with patch('sys.platform', 'linux'), patch('os.uname', return_value=wsl), patch('subprocess.run', side_effect=wslpath):
            self.assertEqual(board['opener_command']('/tmp/board.html'),
                             ['/mnt/c/Windows/System32/cmd.exe', '/d', '/c', 'start', '', r'\\wsl.localhost\Ubuntu\tmp\board.html'])
        linux = os.uname_result(('Linux', 'host', '6.6.0-generic', '#1', 'x86_64'))
        with patch('sys.platform', 'linux'), patch('os.uname', return_value=linux):
            self.assertEqual(board['opener_command']('/tmp/board.html'), ['xdg-open', '/tmp/board.html'])
            self.assertIsNone(board['opener_cwd']())

    def test_card_open_distinguishes_failures(self):
        command = [str(ROOT / 'bin/card-open'), 'ask-board']
        for asks, message in (([], 'not open'), ([{'id': 'ask-board'}], 'has no card'),
                              ([{'id': 'ask-board', 'artifact': str(self.card.parent / 'missing.md')}], 'unreadable card')):
            self.asks_file.write_text(json.dumps({'asks': asks}))
            result = subprocess.run(command, env=self.env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
        result = subprocess.run(command, env={**self.env, 'BACKEND_FAIL': '1'}, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('backend error: backend unavailable', result.stderr)

    def test_unsafe_figure_is_not_inlined(self):
        (self.card.parent / 'options.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        self.run_board('--medium', 'html', '--output', str(self.output))
        self.assertNotIn('<script>', self.output.read_text())
        self.assertIn('Figure unavailable or unsafe.', self.output.read_text())


if __name__ == '__main__':
    unittest.main()
