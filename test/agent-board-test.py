#!/usr/bin/env python3
"""Exercise the approved terminal and browser board with portable notes."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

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
        command = base / 'akagent'
        command.write_text('#!/usr/bin/env python3\nimport sys\nprint(' + repr(json.dumps(data)) + ' if sys.argv[1] == "task" else ' + repr(json.dumps(asks)) + ')\n')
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

    def test_unsafe_figure_is_not_inlined(self):
        (self.card.parent / 'options.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        self.run_board('--medium', 'html', '--output', str(self.output))
        self.assertNotIn('<script>', self.output.read_text())
        self.assertIn('Figure unavailable or unsafe.', self.output.read_text())


if __name__ == '__main__':
    unittest.main()
