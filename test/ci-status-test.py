#!/usr/bin/env python3
"""bin/ci-status.py on the job records of real runs of this repository."""
import datetime
import importlib.util
import pathlib
import re
import subprocess
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('ci_status', ROOT / 'bin' / 'ci-status.py')
ci = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ci)
DONE = [{'status': 'completed'}]


def when(stamp):
    return datetime.datetime.strptime(stamp, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)


def equal(got, want, what):
    assert got == want, '%s: got %r, want %r' % (what, got, want)


def job(status='completed', conclusion='success', runner=1, done='2026-12-31T15:10:00Z'):
    return {'name': 'verify-macos', 'status': status,
            'conclusion': conclusion if status == 'completed' else None, 'runner_id': runner,
            'runner_name': '', 'created_at': '2026-12-31T15:00:00Z', 'completed_at': done}


def real(created, done, conclusion, runner):
    return dict(job(conclusion=conclusion, runner=runner, done=done), created_at=created)


# Job records as GitHub returned them for runs of this repository (then in three parts).
MISSED = real('2026-12-31T15:20:02Z', '2026-12-31T15:38:56Z', 'cancelled', 0)  # 52989450178
FAILED = real('2026-12-31T12:50:04Z', '2026-12-31T12:59:39Z', 'failure', 1000009659)  # 52967687034
PASSED = real('2026-12-31T17:27:20Z', '2026-12-31T17:39:28Z', 'success', 1000009678)  # 53008332646
later = '2026-12-31T23:00:00Z'
superseded = job(conclusion='cancelled', done=later)

for jobs, want, what in (([MISSED], 'not-run', 'no runner'), ([FAILED], 'failed', 'real failure'),
                         ([PASSED], 'passed', 'success'), ([superseded], 'not-run', 'cancelled'),
                         ([PASSED, superseded], 'passed', 'passed, then cancelled'),
                         ([FAILED, superseded], 'failed', 'failed, then cancelled'),
                         ([MISSED, FAILED], 'failed', 'missed, then failed'),
                         ([FAILED, job(done=later)], 'passed', 'rerun passed'), ([], 'not-run', 'no job')):
    equal(ci.macos_verdict(DONE, jobs), want, what)
equal(ci.macos_verdict([{'status': 'queued'}], []), 'pending', 'queued run')

for conclusion, verdict in (('success', 'passed'), ('failure', 'failed'), ('cancelled', 'not-run')):
    equal(ci.linux_verdict([{'id': 1, 'status': 'completed', 'conclusion': conclusion}]), verdict,
          conclusion)
equal(ci.linux_verdict([{'id': 1, 'status': 'in_progress', 'conclusion': None}]), 'pending', 'linux')

queued = job(status='queued', runner=0, done=None)
running = job(status='in_progress', done=None)
soon, late = when('2026-12-31T15:12:59Z'), when('2026-12-31T15:13:00Z')
equal(ci.guard_decision([], late), 'wait', 'job not listed yet')
equal(ci.guard_decision([queued], soon), 'wait', 'queued, before the deadline')
equal(ci.guard_decision([queued], late), 'cancel', 'queued, at the deadline')
equal(ci.guard_decision([running], late), 'leave', 'has a runner')
equal(ci.guard_decision([MISSED], late), 'cancel', 'GitHub gave up first')
for ended in (FAILED, PASSED, superseded):
    equal(ci.guard_decision([ended], late), 'leave', ended['conclusion'])

# plan: a push always runs; a scheduled run only a commit that has not run, never counting itself.
ids = iter(range(1, 100))


def stub(runs, jobs):
    def api(path, method='GET'):
        if '/workflows/' in path:
            return {'workflow_runs': runs}
        name = urllib.parse.parse_qs(urllib.parse.urlparse(path).query)['check_name'][0]
        return {'check_runs': [j for j in jobs if j['name'] == name]}
    ci.api = api


own = {'id': 9, 'status': 'in_progress'}
stub([own], [])
equal(ci.plan('schedule', 'a' * 40, 9), True, 'nothing ran')
for jobs, want in (([PASSED], False), ([FAILED], False), ([MISSED], True)):
    stub([own, {'id': 1, 'status': 'completed'}], jobs)
    equal(ci.plan('schedule', 'a' * 40, 9), want, 'schedule')
equal(ci.plan('push', 'a' * 40, 9), True, 'push')


def broken(path, method='GET'):
    raise subprocess.CalledProcessError(1, 'gh')


ci.api = broken
equal(ci.plan('schedule', 'a' * 40, 9), True, 'unreadable history runs the tests')

# guard: cancels once, survives API errors, and leaves a running job alone.
calls = []
answers = [broken, [queued], [MISSED]]

def scripted(path, method='GET'):
    calls.append((method, path))
    if method == 'POST':
        return {}
    answer = answers.pop(0)
    if answer is broken:
        broken(path)
    return {'jobs': answer}


ci.api = scripted
ci.guard(7, 2, sleep=lambda seconds: None)
equal([c for c in calls if c[0] == 'POST'], [('POST', 'actions/runs/7/cancel')], 'guard cancels')
equal(calls[0][1], 'actions/runs/7/attempts/2/jobs?per_page=100', 'this attempt only')

workflow = (ROOT / '.github' / 'workflows' / 'macos.yml').read_text()
assert '\n  %s:\n' % ci.JOB in workflow, 'job name ci-status looks for'
assert 'matrix' not in workflow, 'one job: parts would let one fail the run while others run'
limits = [int(n) for n in re.findall(r'timeout-minutes: (\d+)', workflow[workflow.index('\n  verify-macos:'):])]
assert limits[0] > sum(limits[1:]), 'a hang must end a step, not cancel the job'
print('ci-status-test: ok')
