#!/usr/bin/env python3
"""Exercise the approved terminal and browser board with portable notes."""
import json
import os
import runpy
import shlex
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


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
        asks = {'asks': [{'id': 'ask-board', 'type': 'confirm', 'title': 'Review board layout', 'artifact': str(card)}]}
        self.tasks_file = base / 'tasks.json'
        self.asks_file = base / 'asks.json'
        self.tasks_file.write_text(json.dumps(data))
        self.asks_file.write_text(json.dumps(asks))
        command = base / 'akagent'
        command.write_text('#!/usr/bin/env python3\nimport os, pathlib, sys\nif os.getenv("BACKEND_FAIL"):\n print("backend unavailable"); sys.exit(4)\nprint(pathlib.Path(os.environ["HOME"], "tasks.json" if sys.argv[1] == "task" else "asks.json").read_text())\n')
        command.chmod(0o755)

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
        for expected in ('Review board layout', '<svg ', 'Both</text>', 'akagent operator answer ask-board --choice'):
            self.assertIn(expected, page)
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o600)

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
