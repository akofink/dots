#!/usr/bin/env python3
"""The notes model router's per-machine overrides file is seeded on a new install and never overwritten.

Intent (task DOTS-25): operators keep paused providers and local pins in local.json; setup creates it
only when absent, at the path the router reads, on every machine class.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

repo = Path(__file__).resolve().parents[1]
source = (repo / 'setup/llm.sh').read_text()
seed_function = re.search(r'^seed_model_route_overrides\(\) \{.*?^\}', source, re.M | re.S).group()
link_function = re.search(r'^link_pi_extensions\(\) \{.*?^\}', source, re.M | re.S).group()
# A pause and a pin as an operator writes them, in the shape the router's local.json documents.
OPERATOR_FILE = '{"paused_providers": ["xai"], "pins": [{"model": "example"}]}\n'


def run(root, machine_class, config_home=None, entry='seed_model_route_overrides'):
    env = {**os.environ, 'HOME': str(root), 'MACHINE_CLASS': machine_class}
    env.pop('XDG_CONFIG_HOME', None)
    if config_home:
        env['XDG_CONFIG_HOME'] = str(config_home)
    script = (seed_function + '\n' + link_function +
              '\nlink_pi_agents() { :; }\nseed_pi_subagent_settings() { :; }\nseed_agent_workflow_defaults() { :; }\n'
              'notes_repo=' + str(root / 'no-notes') + '\n' + entry)
    subprocess.run(['bash', '-euc', script], env=env, check=True)


with tempfile.TemporaryDirectory(prefix='model-route-seed-', dir=os.environ.get('WORKFLOW_TEST_TMP')) as temporary:
    base = Path(temporary)
    for machine_class in ('personal', 'work', 'agent'):
        root = base / machine_class
        run(root, machine_class)
        path = root / '.config/model-route/local.json'
        seeded = json.loads(path.read_text())
        assert seeded == {'paused_providers': [], 'pins': []}, seeded
        assert path.stat().st_mode & 0o777 == 0o600
        path.write_text(OPERATOR_FILE)
        run(root, machine_class)
        run(root, machine_class, entry='link_pi_extensions')
        assert path.read_text() == OPERATOR_FILE, machine_class

    # The full setup entry point seeds a new install too.
    fresh = base / 'fresh'
    run(fresh, 'work', entry='link_pi_extensions')
    assert json.loads((fresh / '.config/model-route/local.json').read_text()) == {'paused_providers': [], 'pins': []}

    # XDG_CONFIG_HOME moves the file exactly as the router's lookup does.
    xdg = base / 'xdg'
    run(base / 'xdg-home', 'personal', config_home=xdg)
    assert (xdg / 'model-route/local.json').exists()
    assert not (base / 'xdg-home/.config/model-route').exists()

    # An empty file or a dangling symlink is still the operator's.
    empty = base / 'empty'
    (empty / '.config/model-route').mkdir(parents=True)
    (empty / '.config/model-route/local.json').write_text('')
    run(empty, 'personal')
    assert (empty / '.config/model-route/local.json').read_text() == ''
    dangling = base / 'dangling'
    (dangling / '.config/model-route').mkdir(parents=True)
    link = dangling / '.config/model-route/local.json'
    link.symlink_to(base / 'missing-target')
    run(dangling, 'personal')
    assert link.is_symlink() and not (base / 'missing-target').exists()
print('model-route-seed-test: ok')
