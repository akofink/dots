# Keep the Pi session picker small

Pi 1.7.0 has no automatic session archive setting. `pi-session-retention` adds a reversible seven-day archive on macOS and Linux. It never uses the trash, expires archive data, logs transcripts, or changes the default `pi` command.

## Automatic retention for new sessions

From the canonical dotfiles checkout:

```sh
bin/pi-session-retention install-link
pi-session-retention init
pi-session-retention sweep                      # dry run, counts only
pi-session-retention run direct                 # ordinary direct configuration
pi-session-retention run proxy                  # work machines with the proxy configured
pi-session-retention run direct --resume        # same route as the original session
```

This option starts with **empty, separate pickers**. Ordinary `pi --resume` or `pi --direct --resume` still opens the original histories. Continue to use ordinary Pi for task-bound sessions and terminal-managed recovery. For retained sessions, use `run` for all launches and resumes, not a bare `pi --session`/`--session-dir` or a generated quit hint. The retention launcher does not emit a terminal auto-restart recipe. Do not copy sessions into the retained stores, point another client at them, or set them as a project's `sessionDir`. Those uses bypass the full-process lease. Pin a retained session before sharing its path or recording any external reference:

```sh
pi-session-retention pin direct 'EXACT.jsonl'
```

The first managed launch after all managed Pi processes have exited tries one sweep before opening its picker. Parallel launches hold shared leases; maintenance never works from a list of open files alone. A session must have a graceful close record from the launcher and be older than seven days according to the newest persisted timestamp, filesystem write/change time, and close time. Opening and closing a history without prompting still counts. Crashed, unrecognized, linked, pinned, active, or ambiguous histories stay put. Native fork/clone lineage protects both ends even if one end is in the archive. `lsof` is a supplemental veto. Incomplete checks hold maintenance, rather than disappearing histories on a best guess. A pass has a three-second scan budget, a bounded scan size, and a 25-move cap; a held or partial pass leaves remaining files alone. If `sweep --apply` reports `busy`, close your sessions normally and retry in a quiet window.

Files move, on the same filesystem and without overwriting, into `~/.local/share/pi-session-retention-v1/archive/direct-sessions` or `archive/work-proxy-sessions`. The owner-private archive is outside both pickers. List archive filenames locally to find the exact filename, then restore and resume:

```sh
pi-session-retention restore direct 'EXACT.jsonl'
pi-session-retention run direct --resume
```

Use `proxy` for proxy sessions. Restore keeps the bytes and mode and gives the history a fresh modification time, so it remains visible for the next seven days. Close any managed Pi before `pin`, `restore`, `disable`, or `enable`. `pi-session-retention disable` stops all managed automatic and manual sweeps without changing where `run` reads or writes histories. Restoring remains available. `enable` reverses that switch. If you stop using the wrapper, preserve its storage and archive; removing the command link does not migrate or delete them.

## Existing histories: maintenance during coordinated downtime

`pi-session-retention audit` is a bounded, read-only inventory of standard roots. Its old-by-mtime count is **not** an eligibility count. Ordinary direct Pi uses `~/.pi/agent/sessions/<cwd-bucket>`; ordinary work proxy Pi uses `~/.pi/agent/work-proxy-sessions`. Pi can keep a history in memory without any open handle. No background job or managed launch moves files in these legacy roots.

If you can arrange downtime, quit every Pi instance normally (including idle or detached terminals and embedded SDK/RPC clients) and pause launches and recovery until the operation finishes. Use a regular shell, not a tool inside Pi. The command checks for Pi and possible JS SDK runtimes and open handles; even these checks do not prove that another tool cannot concurrently open the same path. Do not continue if a writer or externally recorded session reference cannot be accounted for. Select exact files whose external references you checked, including task recovery, handoff bookmarks, and any custom-profile forks or links. The command scans both standard roots and the legacy archives for Pi's native `parentSession` links. Up to 25 exact keys, all from one route, may be checked per plan. A direct key is `--cwd-bucket--/filename.jsonl`; a proxy key is just `filename.jsonl`.

```sh
pi-session-retention legacy-plan --quiesced -- direct '--cwd-bucket--/EXACT.jsonl'
# Review selected/eligible/protected/recent/missing/collisions. Reuse the exact keys and plan value.
pi-session-retention legacy-archive --quiesced --references-checked --plan PLAN -- direct '--cwd-bucket--/EXACT.jsonl'
# When needed, in a new quiet window, restore to the original picker:
pi-session-retention legacy-restore --quiesced -- direct '--cwd-bucket--/EXACT.jsonl'
pi --direct --resume  # or the ordinary direct launcher on machines without a routing shim
```

The apply step repeats the eligibility checks, rejects a stale plan, and checks each inode again immediately before moving it. Nothing is overwritten; after any failure only the reported successful moves need restoration. Legacy files keep their mode and bytes; the enclosing archive directories are owner-private. Restore to the original cwd bucket or original proxy root, then use that route's ordinary picker.

## Using this policy for ordinary launches

The safe cutover is not to alias the command above over `pi`: that would hide the original pickers. A default integration must keep the original direct cwd buckets and the original flat proxy root, acquire the lease **before** startup `--resume`/`--continue`/explicit-path opening, and retain it across runtime session switching. Every stock entry point, SDK writer, terminal restart, and fallback that can open those histories must either participate or use a different store. Make that cutover only after draining unguarded readers, preserving original route semantics, and proving no unguarded path remains. Newly observed closes can then establish automatic eligibility; an old file without an established close stays in the picker until explicitly checked during downtime. No such cutover is performed by this command.
