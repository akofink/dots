#!/usr/bin/env python3
"""Whether a commit's CI passed, failed or has not run; also the macOS workflow's two decisions.

    bin/ci-status.py [--wait] [REVISION]    default: origin/main
    exit 0: both passed; 1: a failure; 2: something has not run; 3: still pending; 4: cannot tell

GitHub sometimes finds no macOS runner and cancels the job after about 15 minutes, which turns the run red
and mails its owner. `.github/workflows/macos.yml` therefore runs `guard` beside its test jobs, which
cancels the run first (a cancelled run is not a failure), and `plan`, which lets the scheduled run
retry only a commit whose tests have not run.
"""

import argparse
import datetime
import json
import os
import subprocess
import sys
import time
import urllib.parse

REPO = os.environ.get('GITHUB_REPOSITORY') or 'akofink/dots'
JOB = 'verify-macos'  # in macos.yml
# GitHub gives up on a job without a runner at 15 minutes; this cancels first.
DEADLINE = 13 * 60
POLL = 30
NOTICE_AFTER = 3
EXIT = {'passed': 0, 'failed': 1, 'not-run': 2, 'pending': 3}
FAILURES = ('failure', 'timed_out', 'startup_failure')


def api(path, method='GET'):
    out = subprocess.run(['gh', 'api', '-X', method, 'repos/%s/%s' % (REPO, path)],
                         check=True, capture_output=True, text=True, timeout=60).stdout
    return json.loads(out) if out.strip() else {}


def runs_for(workflow, sha):
    return api('actions/workflows/%s/runs?head_sha=%s&per_page=100' % (workflow, sha))['workflow_runs']


def has_runner(job):
    return bool(job.get('runner_id') or job.get('runner_name'))


def macos_verdict(runs, jobs):
    """runs: a commit's macOS workflow runs; jobs: its test job's records, from any run or attempt.

    The latest real result counts: a cancelled job says nothing about the code.
    """
    results = [job['conclusion'] for job in sorted(jobs, key=lambda j: j.get('completed_at') or '')
               if job['name'] == JOB and job.get('conclusion') in ('success',) + FAILURES]
    if results:
        return 'passed' if results[-1] == 'success' else 'failed'
    if any(run['status'] != 'completed' for run in runs):
        return 'pending'
    return 'not-run'


def linux_verdict(runs):
    if not runs:
        return 'not-run'
    run = max(runs, key=lambda r: r['id'])
    if run['status'] != 'completed':
        return 'pending'
    if run['conclusion'] in FAILURES:
        return 'failed'
    return 'passed' if run['conclusion'] == 'success' else 'not-run'


def macos_state(sha, ignore_run=None):
    runs = [r for r in runs_for('macos.yml', sha) if r['id'] != ignore_run]
    # The commit's check runs are its jobs, whichever run or attempt they came from. Asking by name
    # leaves out the many scheduled runs that had nothing to do.
    jobs = api('commits/%s/check-runs?check_name=%s&filter=all&per_page=100' % (sha, JOB))['check_runs']
    return macos_verdict(runs, jobs), runs


def guard_decision(jobs, now):
    """What to do about this run's test job: 'wait', 'cancel' (it has no runner), or 'leave' (it has
    one, so the run will show what happens to it)."""
    for job in jobs:
        if job['name'] != JOB:
            continue
        if job['status'] == 'completed':
            missed = job['conclusion'] == 'cancelled' and not has_runner(job)
            return 'cancel' if missed else 'leave'
        if job['status'] == 'in_progress':
            return 'leave'
        created = datetime.datetime.strptime(job['created_at'], '%Y-%m-%dT%H:%M:%SZ')
        age = (now - created.replace(tzinfo=datetime.timezone.utc)).total_seconds()
        return 'cancel' if age >= DEADLINE else 'wait'
    return 'wait'  # not listed yet


def guard(run_id, attempt, sleep=time.sleep, clock=time.monotonic):
    # Never fails: on trouble the run is left as GitHub reports it.
    end = clock() + 16 * 60
    while clock() < end:
        try:
            jobs = api('actions/runs/%d/attempts/%d/jobs?per_page=100' % (run_id, attempt))['jobs']
            decision = guard_decision(jobs, datetime.datetime.now(datetime.timezone.utc))
            if decision == 'leave':
                return
            if decision == 'cancel':
                print('::warning title=macOS tests not run::No macOS runner. This run is cancelled, '
                      'not failed; the scheduled run retries the commit.', flush=True)
                api('actions/runs/%d/cancel' % run_id, 'POST')
                sleep(120)  # until the cancellation stops this job too
                return
        except (subprocess.SubprocessError, ValueError, KeyError) as error:
            print('could not read or cancel the run: %s' % error, flush=True)
        sleep(POLL)
    print('::warning::gave up watching for a macOS runner')


def plan(event, sha, run_id):
    """Whether this run should start the macOS job."""
    if event != 'schedule':
        return True
    try:
        verdict, runs = macos_state(sha, ignore_run=run_id)
    except (subprocess.SubprocessError, ValueError, KeyError) as error:
        print('could not read earlier runs, so running the tests: %s' % error)
        return True
    print('macOS tests for %s: %s' % (sha[:8], verdict))
    if verdict == 'not-run' and len(runs) >= NOTICE_AFTER:
        print('::warning title=macOS tests still not run::%d earlier runs of %s did not finish them.'
              % (len(runs), sha[:8]))
    return verdict == 'not-run'


def status(revision, wait, sleep=time.sleep, clock=time.monotonic):
    sha = subprocess.run(['git', '-C', os.path.dirname(os.path.realpath(__file__)), 'rev-parse',
                          '--verify', revision + '^{commit}'],
                         check=True, capture_output=True, text=True).stdout.strip()
    start = clock()
    errors = 0
    while True:
        try:
            linux_runs = runs_for('check.yml', sha)
            linux = linux_verdict(linux_runs)
            macos, mac_runs = macos_state(sha)
            errors = 0
        except (subprocess.SubprocessError, ValueError, KeyError):
            errors += 1  # a long wait outlives a passing API error
            if not wait or errors > 5:
                raise
            sleep(60)
            continue
        # A run takes a moment to appear after a push.
        unregistered = not (linux_runs and mac_runs) and clock() - start < 180
        if not wait or clock() - start > 60 * 60:
            break
        if 'failed' in (linux, macos) or not ('pending' in (linux, macos) or unregistered):
            break
        sleep(60)
    print('%s check (Linux): %s' % (sha[:8], linux))
    print('%s macos: %s' % (sha[:8], macos))
    for verdict in ('failed', 'pending', 'not-run'):
        if verdict in (linux, macos):
            return EXIT[verdict]
    return 0


def main():
    if sys.argv[1:2] == ['plan']:
        run = plan(os.environ['GITHUB_EVENT_NAME'], os.environ['GITHUB_SHA'],
                   int(os.environ['GITHUB_RUN_ID']))
        with open(os.environ['GITHUB_OUTPUT'], 'a') as output:
            output.write('run=%s\n' % ('true' if run else 'false'))
        return 0
    if sys.argv[1:2] == ['guard']:
        guard(int(os.environ['GITHUB_RUN_ID']), int(os.environ['GITHUB_RUN_ATTEMPT']))
        return 0
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('revision', nargs='?', default='origin/main')
    parser.add_argument('--wait', action='store_true', help='wait while anything is pending')
    args = parser.parse_args()
    try:
        return status(args.revision, args.wait)
    except (subprocess.SubprocessError, OSError, ValueError, KeyError) as error:
        print('cannot tell: %s %s' % (error, getattr(error, 'stderr', '') or ''), file=sys.stderr)
        return 4


if __name__ == '__main__':
    sys.exit(main())
