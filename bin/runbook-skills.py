#!/usr/bin/env python3
"""Select notes skills for this machine without executing local configuration."""
import json
import re
import sys
from pathlib import Path


def main():
    skills, machine, overrides_path = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    manifests = sorted(skills.glob('*/runbook.json'))
    if not manifests:
        print('fallback')
        return
    overrides = {}
    if overrides_path.exists():
        for number, raw in enumerate(overrides_path.read_text().splitlines(), 1):
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            match = re.fullmatch(r'([a-z0-9][a-z0-9-]*)\s*=\s*(on|off)', line)
            if not match or match[1] in overrides:
                raise ValueError(f'{overrides_path}:{number}: expected unique skill-id=on or skill-id=off')
            overrides[match[1]] = match[2]
    records = []
    for path in manifests:
        manifest = json.loads(path.read_text())
        name = path.parent.name
        if (not re.fullmatch(r'[a-z0-9][a-z0-9-]*', name)
                or manifest.get('id') != name
                or not isinstance(manifest.get('machines'), list)
                or any(m not in ('personal', 'work', 'agent') for m in manifest['machines'])
                or not isinstance(manifest.get('starts_off'), bool)
                or not (path.parent / 'SKILL.md').is_file()):
            raise ValueError(f'invalid runbook manifest: {path}')
        enabled = overrides.get(name, 'off' if manifest['starts_off'] else 'on') == 'on'
        records.append((name, enabled and machine in manifest['machines']))
    unknown = overrides.keys() - {name for name, _ in records}
    if unknown:
        raise ValueError('unknown runbook override: ' + ', '.join(sorted(unknown)))
    print('manifest')
    for name, selected in records:
        print(('on ' if selected else 'off ') + name)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f'Cannot select runbook skills: {error}', file=sys.stderr)
        sys.exit(1)
