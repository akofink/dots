# dots

Dotfiles plus installers. Run the top-level `./setup.sh` to install the curated defaults, or run any
module script individually.

## Modules

- http
- vim
- tmux
- zsh
- hc
- llm
- rbenv
- go
- tmuxinator
- agent-cap
- glow
- akagent

With your own `HOME`, setup runs only from the canonical clone at `~/dev/repos/dots` and refuses from a
task worktree or fixture checkout; set `HOME` to a throwaway directory to try setup from another checkout.

Additional helpers live under `setup/` (e.g., `git.sh`, `ssh.sh`) and can be run directly.

Machine-role behavior is driven by shared environment detection in `setup/env.sh`. The
`MACHINE_CLASS` variable identifies the role of the current machine and defaults to `work`
on Jamf-managed hosts (`HAS_JAMF=1`) and `personal` everywhere else. Override it before
running setup to force a specific profile on a machine where auto-detection would be wrong:

```sh
MACHINE_CLASS=personal ./setup.sh
```

Current valid values are `work`, `personal`, and `agent`. The variable is the single place to gate
role-dependent behavior; do not add new logic that branches on `HAS_JAMF` directly.

For a persistent machine-local override, create `~/.config/dots/machine.env`.
This file is intentionally outside the synchronized dots repository, so sharing these dotfiles does not classify a personal machine as work:

```sh
mkdir -p ~/.config/dots
printf '%s\n' 'export MACHINE_CLASS="${MACHINE_CLASS:-work}"' > ~/.config/dots/machine.env
chmod 600 ~/.config/dots/machine.env
```

The managed `.zshenv` always exports `MACHINE_CLASS` for ordinary zsh, tmux, and agent shells.
In Claude Code and Codex `zsh -c` shells it also turns `nomatch` off, so an unmatched glob reaches the command instead of skipping it.
It sources this file when present, then defaults to `work` on Jamf-managed hosts and `personal` elsewhere.
Shell setup also exports `PLAYWRIGHT_SKIP_BROWSER_GC=1`: in `.zshenv`, and appended to `~/.bashrc` and `~/.profile`
by the `zsh` setup module, so a Playwright install cannot delete browsers another checkout uses.

An explicitly supplied `MACHINE_CLASS` still wins for a one-off setup command or a current shell.
The tmux configuration and tmux setup both publish the value into the tmux global environment so non-zsh panes inherit it.
Already-running processes keep their existing environment until a new shell or tmux server starts.

##### Targeted setup

`bootstrap.sh` forwards its arguments to `./setup.sh`, so any setup option works through it. Module
selection is independent of `MACHINE_CLASS`, which selects machine-role behavior.
A cloud environment setup script (for example a Claude Code remote environment) can run just the
modules it needs, with the notes repository clone skipped when the session has no access to it:

```sh
curl -fsSL https://raw.githubusercontent.com/akofink/dots/main/bootstrap.sh | SETUP_NOTES_REPO=0 bash -s -- --only llm,go,akagent
```

Operator policy and private context are separate from machine class.
Set `SETUP_NOTES_REPO=0` to skip cloning the private notes repository, including when provisioning a remote worker from the public setup.

## Set up on any machine

Requires `bash`, `curl`, and `git` on the target system.

#### Bootstrap script

```sh
curl -O https://raw.githubusercontent.com/akofink/dots/main/bootstrap.sh && source bootstrap.sh
```

##### Regenerating the bootstrap script

```sh
./create_bootstrap.sh
```

#### From the cloned repo

##### Set up all modules

```sh
./setup.sh
```

##### Preview or select modules

```sh
# Validate and print the default module plan without changing the machine.
./setup.sh --dry-run

# Run only the selected curated modules.
./setup.sh --only tmux,glow
```

`--only` accepts the module names listed above and still runs each module's dependencies.
Use `./setup.sh --help` to see all top-level options.

##### Set up just one module:

```sh
bash setup/<module>.sh
```

Standalone module scripts resolve the checked-out repo automatically, so they can be run from inside the
repo or by absolute path without requiring `DOTS_REPO` to point at `$DEV_REPOS/dots`.

#### 1Password CLI policy

Dots setup must not install or download the 1Password `op` CLI on `MACHINE_CLASS=work` machines.
Currently neither machine class installs it; existing personal-machine installations are left alone.
The setup-policy regression test covers bootstrap, standalone modules, and helper commands without
running provisioning. Setup does not uninstall applications or remove 1Password configuration data.

#### Updating tools

`akupdate` upgrades Homebrew packages, Pi and its installed extensions, Claude Code, and Codex. Pi's
managed installation uses `pi update --all` to update Pi and its packages; this differs from bare
`pi update`, which updates Pi only. Claude Code and Codex use their own `update` commands. On
`MACHINE_CLASS=work` machines `akupdate` also runs the Atlas CLI and plugin update commands. Each
updater is reported separately, and the command returns nonzero if any step fails.

On Linux, `akupdate` and the weekly post-sync warmup also run `apt-get -y upgrade` when sudo needs
no password. A server whose services must not be upgraded that way sets
`export DOTS_APT_UPGRADE=0` in `~/.config/dots/machine.env`.

#### Pi Solarized Auto

New Pi profiles use `"theme": "solarized-light/solarized-dark"` (Pi 1.10).
Setup and `syncdots` link the two palettes and the Herdr extension without
replacing existing files or resetting a saved choice. To adopt the pair in
an existing profile, change just `theme` in `~/.pi/agent/settings.json` to
the value above. Start Pi or run `/reload` in an idle session.

Pi normally follows the terminal background and switches live when the
terminal reports changes. The terminal still paints the page behind Pi.
Herdr Core can report a dark background even when its app is light, so
on macOS in Herdr the extension follows the Mac's appearance for this
pair. It checks the global preferences file timestamp every three seconds
and runs `plutil` only at startup and on changes. Allow one interval after
a change or reload. With extensions disabled or preferences unavailable,
Pi uses terminal detection. Choose a single theme in `/settings` to pin it,
or use `pi --use-theme solarized-dark` for one launch.

#### Pi session retention

[The session retention guide](pi/session-retention.md) covers opt-in seven-day archival, restore, and a coordinated maintenance procedure for existing histories. Use `pi --resume` for ordinary sessions.

#### Repository sync

`syncdots` pulls and pushes the dots and notes repositories, skipping the push when nothing is outgoing.
A pull fast-forwards a branch that is level with, behind or ahead of its upstream, so unpublished merge commits are pushed as they are. Only a branch that diverged from its upstream is rebased, with `--rebase-merges` so its merge commits are kept rather than flattened. A rebase or merge already under way in a clean checkout stops the pull until it is finished or aborted. A rebase that the pull starts and cannot finish, such as one that conflicts, is aborted in either repository, so the branch stays where it was with no conflict markers; the sync fails, lists the conflicting paths and leaves integrating the upstream to a person. This keeps a conflict from breaking `syncdots` and `notes-task`, which run from the dots checkout, for the rest of that sync and for later unattended ones.
It prints a short result with per-phase timings on stdout and progress on stderr; Git and link-setup output appears only on failure or with `--verbose`.
With tracked edits, it rebases committed history in an isolated temporary worktree, signs and verifies outgoing commits, and preserves unrelated staged, unstaged, and untracked files.
The shared index and branch are locked during the final checks, push, and checkout advance; concurrent commits, overlapping edits, conflicts, and signing/push failures defer synchronization rather than stash or discard work.
This dirty-checkout path requires Python 3. A deferred sync returns nonzero but still tries the other repository and reapplies skill links.
After synchronization, it reapplies the configured notes-backed agent skill links and links `agent-board`, `card-open`, `take-turn` and, on personal machines, `quota-axi` into `~/.local/bin` without rerunning CLI installers. The link pass finds an installed `envsubst` on PATH or in standard Homebrew and system locations.
It is also launched asynchronously at most once every six hours when a managed zsh shell starts, so it never delays shell startup.
Missing repositories remain harmless no-ops, but Git, lock, and link failures are reported. The link pass fails if `envsubst` is unavailable or a board command name collides with an unrelated file or link; it preserves the existing destination.
With `--quiet` or no terminal on stdin, `syncdots` disables credential prompts and stops each network Git command, and a pull's rebase or merge, after 120 seconds (`DOTS_SYNC_GIT_TIMEOUT=<seconds>`), so a hung credential helper cannot hold the lock indefinitely.

If another sync holds the lock, `syncdots` waits with backoff for up to 180 seconds (`DOTS_SYNC_LOCK_WAIT=<seconds>`), printing the holder PID, phase and lock age while it waits and on timeout.
After a sync that pulled changes, a background warmup holds the sync lock only while it runs `setup.sh --changed`; its daily and weekly updates hold a separate `warmup-lock`, so they no longer block later syncs.
`notes-task publish` syncs only the notes clone that owns the task worktree (agent or canonical); run `syncdots` to sync dots, relink skills and start the warmup. After publishing through another clone it also fast-forwards the `NOTES_REPO` clone, where skills and scripts are read from, so it does not fall behind. It does this only when that clone is on `main`, has no tracked changes, no operation under way and no commits missing from `origin/main`, and only if `fetch.lock` is free; it never merges, rebases, stashes, switches branches or overwrites untracked or ignored files. Changed guidance is marked and rendered as `syncdots` would; added, renamed or removed skills are relinked by the next `syncdots`. It prints the commit that clone is at, with the reason and `syncdots --quiet` when it was left behind; the publication succeeds either way.
`notes-task publish` likewise waits for another publication and for checkout operations for up to 420 seconds (`NOTES_TASK_LOCK_WAIT`). Run either in the background when a caller has a short command timeout.
For a dispatched task (akagent records its parent) with a dispatch directory, `publish` runs `check-output-paths` on the commits it would integrate and refuses on a hold, however the caller chained its own run of the check; `--allow-path <path>` (repeatable) passes an exact authorized path. A second notes task ID published by the same child is checked against the child's own task (`AKAGENT_TASK_ID`). Primary and operator sessions, which have no parent, are not checked, and neither is a child on a remote host, whose own task records no parent.
`syncdots` pulls and pushes a notes clone while holding notes-task's `fetch.lock`, which `notes-task open`, `publish`, `prune`, `expire` and `reclaim` also hold while they fetch or fast-forward `main`. Git keeps one `FETCH_HEAD` and one `origin/main` per clone, so a fetch or fast-forward during a pull would fail it; instead each waits for the other, `syncdots` for up to `DOTS_SYNC_LOCK_WAIT` seconds. `publish` also checks inside the lock that the integration clone is on a clean `main` with no merge or rebase under way, so a pull part-way through makes it wait instead of refusing. Likewise `syncdots` checks a notes clone for tracked edits inside the lock, so a `publish` part-way through its fast-forward of `main` makes it wait and then pull, instead of syncing the clone as a dirty checkout. `prune` and `reclaim` hold the retirement lock and run on a time budget, so they wait at most `NOTES_TASK_FETCH_WAIT` seconds (20), and no more than a quarter of the budget left; if a pull is still running, that step skips the clone and says which step (retiring or reclaiming) it skipped, and the command exits non-zero. Each step takes the lock for its own fetch, so a prune that skipped retiring can still reclaim in the same run if the pull has finished by then; the next run retries what was skipped. `syncdots` probes, pulls and rolls back a failed notes rebase or merge inside the lock, and aborts only one its own pull started. On macOS and Linux the pull or push and every process it starts, Git under its network time limit included, hold the lock themselves, so a `syncdots` that is stopped or killed leaves it held until the last of them exits; a background process started under the lock, such as Git's detached automatic `gc`, holds it until it finishes. A dirty-checkout sync that is stopped (Ctrl-C, `SIGTERM` or `SIGHUP`) cuts short only its fetch, rebase or merge, or push, and always removes its index lock and scratch checkout first, even if a second stop arrives meanwhile.

Use `syncdots --no-prune` when task resources or ignored evidence must remain in place.
It skips only managed notes-task pruning for that invocation, including notes-only syncs;
Git synchronization, locks, signing, conflict handling, skill links and warmup behavior stay unchanged.
Managed pruning runs in `syncdots`, `notes-task publish`, and manual `notes-task prune`.
Set `NOTES_TASK_ENABLE_PRUNE=0` to turn it off; any value but `0` or `1` also holds it. The `--no-prune`
option takes precedence.
Optionally set `NOTES_TASK_PRUNE_REPOS=agent` to limit an enabled prune to the agent clone (`NOTES_AGENT_REPO`);
the operator clone is not scanned and orphan retirement is skipped. Unset keeps the existing both-clone walk; other values hold.
`notes-task inventory`, `notes-task prune --dry-run` and `notes-task reclaim --dry-run` remain available while it is off.

A full `syncdots` also removes the `/tmp/claude-<uid>` scratch and task output folders of ended Claude Code sessions, through
`child_scratch.py sweep` in the notes checkout. It removes a session only when every akagent execution naming it has ended,
nothing running uses its folders and no git tree inside holds work kept nowhere else; everything else is kept and logged once
in `~/.local/state/agent-workflow/scratch-sweep.log`, which also has one line per removal. Where `MACHINE_CLASS` is not
`personal` or `agent`, syncs only list what would go until one has listed something; the next one removes. `--no-prune` and
`NOTES_TASK_ENABLE_PRUNE=0` skip it, and `child_scratch.py sweep --dry-run` shows everything without removing.

`notes-task expire` removes what finished tasks left in the clones' `tmp/<task>/` and in recovery checkouts'
`tmp/`. It takes minutes, so `syncdots` runs `prune --no-expire` and then starts `expire` in the background, where it
holds up no `open` or `publish`: it looks under its own `expire.lock` and takes the retirement lock only to remove a
folder, judging it again under that lock. Its output is in `~/.local/state/dots-sync/expire.log`. A manual `prune`
expires after its other steps unless given `--no-expire`. Expiry takes a folder only for a task whose delivery succeeded and whose work and report are on `origin/main`. A folder goes only
after an earlier run listed it, so a machine's first run only lists. A repository inside that may hold work stays, names listed in the notes repository's
`agents/retention-keep.txt` stay, and without that list nothing expires. A folder held only because a record says it has
the only copy of something is released by its owner with a `release <folder name> <reason>` line there. Removals are logged in
`~/.local/state/notes-task/retention.log`; `notes-task --help` and the script's header give the rules.

Retiring frees no disk: it moves a checkout into `.notes-task-retired`. Prune then runs
reclaim, which deletes recovery checkouts that Git can rebuild and keeps their branches, so
`notes-task open` recreates them at the same commit. Ignored files are not recreated; their copy stays
under the clone's `tmp/`. `notes-task reclaim` runs that step alone, under the same switch.
It keeps anything unpublished (not an ancestor of `origin/main`), modified, owned, in a pane, open or
mapped by a process, locked, holding a nested repository, mount, FIFO or socket, or carrying extended
attributes or ACLs nothing would restore; `--verbose` prints why. It also keeps a checkout whose Git
folder holds an operation in progress or a file or folder it does not know, except an empty file with a
lowercase hyphenated name, such as a marker some Git builds add. A checkout goes once unchanged for
`NOTES_TASK_RECLAIM_DAYS` (7), or
for one day while recovery exceeds `NOTES_TASK_RECLAIM_MAX_COUNT` (50) or
`NOTES_TASK_RECLAIM_MAX_BYTES` (5 GiB), or free space is under `NOTES_TASK_RECLAIM_MIN_FREE_BYTES`
(10 GiB). The caps cannot free what is kept for another reason, unregistered leftovers, or the evidence
copies under `tmp/`. A run stops after `NOTES_TASK_RECLAIM_BUDGET` (60) seconds and the next run
continues. A reclaim that finds a deletion a stopped run left half done gives the checkout back whole and
judges it again like any other, unless it is locked, claimed, or has a mount in or above it. An explicit
`open` of that task restores it the same way, stopping only at a lock or a mount, and moves it to the
working folder instead of judging it again. Only `open` can recover a checkout whose folder the stopped
run had already removed: reclaim keeps it and says so.

Reclaim deletes on Linux and macOS, and keeps every recovery checkout elsewhere. On both, a file that
another process has open, or opens during removal, is kept. On Linux, `/proc` and file leases check open
and mapped files. On macOS, `lsof` checks this account's processes, and each file is removed with
`unlinkat(AT_NODELETEBUSY)`, which the filesystem refuses while any process of any account has the file
open or mapped. A real run there first proves the filesystem honours that refusal and deletes nothing
where it does not; a dry run skips that proof. Each file also loses its write permission just before it
is checked and removed, so a process that tries to open it for writing from then on is refused. A file
that is kept gets the permission back, after a stopped run at the next `reclaim` or `open`, and one that
cannot get it back is reported. This narrows the time in which a finished save can be lost on
macOS and does not close it. What remains: an open already under way at that moment, a process that
restores the permission itself or is root, and another file renamed over the private name a file has
while it is removed. A file with a second hard link keeps its permission, and a late save to it stays
under the other name. A file opened only to watch for changes, as Spotlight does, does not keep its
checkout, and nor do the attributes macOS sets itself, such as provenance and quarantine. An ordinary
account cannot see every process's working directory, so one it cannot see can lose an emptied folder. To
preview, then clear a backlog down to what changed in the last day, when no agents are publishing:

```sh
NOTES_TASK_RECLAIM_MAX_BYTES=0 notes-task reclaim --dry-run --verbose
NOTES_TASK_RECLAIM_MAX_BYTES=0 NOTES_TASK_RECLAIM_BUDGET=1800 notes-task reclaim
```

For task publication, use `notes-task publish <task-id> --no-prune`; it forwards the option
and refuses before integration if the selected sync script does not advertise support.

When validating an uninstalled version, the existing `SYNCDOTS_BIN` override can select a
matching, reviewed candidate sync script while invoking that candidate's `notes-task.py`.
Check both candidates' help, tests and committed revisions first. This runs the same publication
and sync guards; it is not an installation, a way to merge a dots task branch into main, or
a substitute for resolving publication authority. Do not point it at an older sync script
that silently ignores unknown arguments.

If you are iterating on setup scripts in the same shell, clear the exported setup state first:

```sh
eval "$(make clean)"
```

This intentionally resets the `*_SETUP_COMPLETE` flags and related exported setup variables so a later
`bash setup/<module>.sh` run does not no-op because of state leaked from an earlier sourced setup run.

The top-level `setup.sh` orchestrates a curated subset of modules: `http`, `aws`, `vim`, `tmux`, `zsh`, `llm`,
`rbenv`, `go`, `tmuxinator`, `glow`, and `akagent`. Feel free to tailor that list or run any other module
script directly.

#### AWS CLI module

`bash setup/aws.sh` installs AWS CLI v2 for the current user using the official installer from
`https://awscli.amazonaws.com/v2/install.sh`. The managed zsh configuration enables command completion
through the bundled `aws_completer` executable when it is available.

#### LLM CLI tools

`bash setup/llm.sh` installs the common LLM CLI tools configured by this repo using their official installers:

- Claude Code from `https://claude.ai/install.sh`
- Codex from `https://chatgpt.com/codex/install.sh` with `CODEX_NON_INTERACTIVE=1`
- Pi Coding Agent from the managed installer at `https://pi.dev/install.sh`, which pins its dependencies and updates Pi with `pi update`
- ACPX, the Pi ACP adapter, ccusage and Chrome DevTools AXI from npm (`acpx`, `pi-acp`, the pinned `ccusage` and `chrome-devtools-axi`), listed in `setup/npm-clis.sh`. Every post-sync warmup on every machine class installs the ones that are missing (also under a new nvm Node version) and puts a pinned one back on its pin; a failed install is retried by the next warmup
- The `gh-axi` and `lavish` skills through `npx skills add kunchenguid/<repo> --skill <name> -g` (the Lavish skill is a stub that runs the CLI on demand with `npx -y lavish-axi`, so no global npm install is needed)
- Pi web search from npm (`npm:pi-web-search@1.6.0`), using native search support for the selected provider when available

Rovo/RovoDev is configuration-only; setup does not auto-install it.
Atlassian CLI (`acli`) is not installed by dots on any machine class.

#### go module

`bash setup/go.sh` installs Go `1.25.9` through `goenv` at `~/.goenv`, sets it globally, and ensures `~/go/bin` is available on `PATH` for binaries installed with `go install`.
Set `GO_VERSION` before running the module to intentionally install a different version.

#### Ruby module

`bash setup/rbenv.sh` installs Ruby `4.0.6` through rbenv and sets it globally.
Set `RUBY_VERSION` before running the module to intentionally install a different version.

#### HTTP clients module

`bash setup/http.sh` installs HTTPie and xh.
On macOS it uses Homebrew for both tools.
On yum-based Linux systems it installs HTTPie with the system Python's user-level pip because
Amazon Linux does not package HTTPie.
On other Linux distributions it uses the system package manager for HTTPie and xh when the distribution packages xh; otherwise it uses xh's official release installer.
The resulting binaries are `http`, `https`, `xh`, and `xhs`.
Interactive zsh sessions alias `http` and `https` to xh when xh is available, while agents should invoke `xh` or `xhs` directly.

The common environment setup also installs ripgrep (`rg`) for file and content searches.
On yum-based Linux systems where ripgrep is not packaged, it installs the pinned official release
under `~/.local/bin`.
Linux setup also installs bubblewrap (`bwrap`), which Codex uses for sandboxing.

#### glow module

`bash setup/glow.sh` installs glow from the local source checkout at `~/dev/repos/glow`.
It clones `https://github.com/charmbracelet/glow.git` when missing, fast-forwards the checkout,
builds with `go install`, and installs the resulting binary at `/usr/local/bin/glow`.
The managed solarized config is rendered to `~/Library/Preferences/glow` on macOS and
`${XDG_CONFIG_HOME:-~/.config}/glow` elsewhere.

#### akagent module

`bash setup/akagent.sh` clones `github.com/akofink/akagent-cli` to `~/dev/repos/akagent-cli`, or safely fast-forwards an existing clean `main` checkout to `origin/main`.
It builds the command from that checkout and atomically installs it at `~/.local/bin/akagent`.
It also installs the optional `aka` command as the relative symlink `~/.local/bin/aka -> akagent`, so it works for interactive and noninteractive processes and follows atomic `akagent` replacements.
The module refuses to update a dirty checkout or a checkout on another branch so setup cannot overwrite active development.

Run `akagent update` to perform the same clean-main fast-forward, build, and atomic replacement from the installed command.
Automatic network updates on every invocation are intentionally disabled so normal commands remain deterministic and fast.

A remote worker can install only the required public modules without cloning private operator context:

```sh
SETUP_NOTES_REPO=0 ./setup.sh --only tmux,zsh,go,akagent
```

#### Agent board

`agent-board` reads the bounded in-flight akagent task list, current operator asks and the notes checkout selected by `NOTES_REPO` (default `~/dev/repos/notes`). It indexes published task headers once, preferring an exact active task note in a registered worktree under `NOTES_WORKTREE_ROOT` from either `NOTES_REPO` or `NOTES_AGENT_REPO`. Ambiguous notes are marked on the affected task; worktree discovery failures produce a warning without hiding asks. Structured task links take precedence over note headers. A header that exists only in a task worktree shows on that worktree's host alone: another host, or this one once the worktree is pruned, shows it only after `notes-task publish` and a `syncdots` that brings it into `NOTES_REPO`. The board shows asks first, directions scoped to everywhere or `MACHINE_CLASS`, this host's operator actions and the first five backlog items. `card-open <ask-id>` prints an open ask's attached card and distinguishes unavailable asks, missing cards, unreadable cards and backend errors. Neither tool calls GitHub.

When akagent holds the notes model router's `route.*` facts for a task, the board adds its difficulty level (the level asked for is struck through beside the served level when the served one is lower) and its model with effort; a task with none shows neither. Setup also creates `~/.config/model-route/local.json` (under `XDG_CONFIG_HOME` when set) with empty `paused_providers` and `pins` lists for the router's per-machine overrides, on every machine class, only when the file does not exist; an existing file is never changed.

`agent-board --answer <ask-id>` answers one open ask from an interactive terminal. It shows the ask, its revision and its card, asks for a choice key, comma-separated keys or one line of text, and sends it only after you type `yes`. It passes the shown revision to `akagent operator answer --expected-revision`, and sends nothing if you cancel, the ask has closed, the ask or card changed while you were answering, the card cannot be read, the input is not a terminal, the shell carries dispatched-agent markers, or the installed `akagent` lacks the revision guard. If `akagent` does not confirm the send, the command says so and does not retry. An `ack` notice takes no answer; dismiss it with `akagent operator dismiss`.

Use `agent-board --watch` to refresh the terminal view. `agent-board --medium both --open` also writes and opens a static HTML page with card figures and the terminal command for each ask; the page itself cannot answer. `--medium html` writes only the page. `--output <path>` selects its location. The page contains private runtime data and is written with owner-only permissions; remove it when finished. The output path is printed so it can be found. No web server is required. SVG figures with scripts, external references or unsupported active content are omitted.

#### Ubuntu / WSL2 notes

WSL2 system-level config is included as examples only:

- `templates/wsl/wsl.conf`
- `templates/windows-home/.wslconfig`

Those files usually need to be applied manually to `/etc/wsl.conf` and `%USERPROFILE%/.wslconfig`,
then WSL restarted.

The opt-in `setup/windows-claude.sh` copies the selected common skills from the canonical notes checkout
into native Windows Claude and Codex skill directories, and installs Windows-specific global guidance
at `.claude/CLAUDE.md` and `.codex/AGENTS.md`. It copies files rather than linking WSL config directories
across filesystems. Run it from WSL only when ready to modify the specified Windows profile:

```sh
WINDOWS_HOME='C:\Users\name' bash setup/windows-claude.sh
```

It requires `wslpath` and the notes skill sources. The selected skill list is explicit and excludes the
personal-only `sandustry-play` skill even if that skill exists in the notes checkout. This setup path
has not been run against Windows; the static test checks its scope, copy behavior, explicit exclusion,
and script-file WSL guidance.

For multi-step notes or akagent operations from a Windows-native agent, keep the calls in a WSL script
file and invoke that file with `wsl.exe --distribution <name> --exec bash /path/to/script.sh`. Do not
embed compound shell commands in nested PowerShell/WSL quoting. A minimal script can contain:

```bash
#!/usr/bin/env bash
set -euo pipefail
notes-task open my-task
akagent task inspect my-task
```

#### CPU cap for agent work

`setup/agent-cap.sh` installs the systemd user slice `agents.slice` on every Linux host with a systemd
user session: everything in it together gets at most 80% of the online cores (`CPUQuota=960%` on 12)
and yields to other programs when the CPU is contended (`CPUWeight=50`). `claude` and `codex` typed in
an interactive zsh prompt start inside it (not in `zsh -c` or `-ic` commands); whatever else launches
agents has to put them there. Programs
already running stay where they are. macOS has no such cap (measured 2027-01-01). Install it without
the package step with `REPOS_SETUP_COMPLETE=1 ./setup.sh --only agent-cap`, and run that again after
the core count changes.

To turn it off, set `export DOTS_AGENT_CPU_CAP=0` in `~/.config/dots/machine.env` (so that setup
leaves it off), delete `~/.config/systemd/user/agents.slice` and run `systemctl --user daemon-reload`.

#### Power and load log

`setup/power-log.sh` installs on every host where `power-log probe` finds a power source: it links
`~/.local/bin/power-log` and samples once a minute into
`${XDG_STATE_HOME:-~/.local/state}/power-log/`, one CSV a month (under 80 MB a year; logging stops
at 200 MB, nothing is deleted). Linux uses a systemd user timer, macOS a launchd agent. Install or
update it without the package step with `REPOS_SETUP_COMPLETE=1 ./setup.sh --only power-log`.

```sh
power-log report               # all samples, by day
power-log report --since 7d    # or 12h, or 2026-01-31
```

The sources cover different parts of a machine, so never compare figures from different kinds as if
they measured the same thing; the report names its coverage. A meter at the wall is the reference.

| Host | Source | Covers |
| --- | --- | --- |
| WSL2, x86 Linux | RAPL counter (Windows or powercap), `nvidia-smi` | processor package and graphics card |
| Raspberry Pi 5 | `vcgencmd pmic_read_adc`, one instant a minute | board rails; not USB, conversion or supply loss |
| macOS laptop | battery driver's `SystemLoad` telemetry (undocumented) | whole laptop; not charging or adapter loss |

Native Linux powercap energy files are often readable only by root. Samples are taken only while the
system (or WSL) is awake.

To turn it off, set `export DOTS_POWER_LOG=0` in `~/.config/dots/machine.env` (so that setup leaves
it off), then on Linux run `systemctl --user disable --now power-log.timer`, or on macOS
`launchctl bootout gui/$(id -u)/com.github.akofink.power-log` and delete
`~/Library/LaunchAgents/com.github.akofink.power-log.plist`.

#### File cache release on WSL2

WSL2 keeps Linux's file cache in memory Windows cannot use. `setup/drop-cache.sh` installs a system
timer on every WSL2 host with systemd that looks every two minutes and drops the clean file cache
when Windows has less than 6 GiB available and at least 4 GiB of cache can be reclaimed, at most once
in 30 minutes. Windows is not asked while the cache is smaller than that, and waits 10 minutes after
it had 12 GiB or more. No answer from Windows, or an answer it cannot read (including a Windows
display language other than English), means no drop, one journal line and 15 minutes' wait. A cache
that has fragmented all free memory can stop Windows programs from starting, so the job can miss that
case; looking early is what usually gets there first.
The check runs as a throwaway unprivileged user from a root-owned copy; root only writes `1` to
`/proc/sys/vm/drop_caches`. Nothing is stopped or restarted, and the next read of dropped files comes
from disk. The cache is shared by every WSL2 distribution and Docker Desktop's containers.

Setup installs it with passwordless sudo and otherwise says how to; it never prompts.

```sh
/usr/local/libexec/dots/drop-cache status                # figures now, timer state, last drops
sudo systemctl stop dots-drop-cache.timer && sudo systemctl mask dots-drop-cache.timer    # off (setup leaves it off)
sudo systemctl unmask dots-drop-cache.timer && sudo systemctl enable --now dots-drop-cache.timer
```

#### hc module

`setup/hc.sh` installs `hc` (herdr-core) with its official installer where no `hc` is present. On a
Linux host that is not WSL it also installs and enables the user unit `hc-core.service` and turns
lingering on, so the core starts at boot and kept terminals come back without a sign-in.
`export DOTS_HC_BOOT=0` in `~/.config/dots/machine.env` leaves a host out; to turn it off later,
also run `systemctl --user disable hc-core.service` and, if nothing else needs it,
`sudo loginctl disable-linger "$USER"`. Work machines are skipped.

A host without the commit signing key (a headless server) needs `export GIT_COMMIT_GPGSIGN=false`
in the same file before setup, or every commit there fails.

#### LLM config module

`bash setup/llm.sh` renders tool configs and global agent guidance from the private notes repo
(`~/dev/repos/notes` by default), and symlinks shared skill files. A standing direction marked
`loaded-with: <skill>` is left out of the rendered guidance, and rendering fails unless that skill holds the
same line. `setup/repos.sh`
clones it from `NOTES_REPO_URL` (`https://github.com/akofink/notes.git` by default)
when `NOTES_REPO` is missing:

`setup/repos.sh` first installs `gh` when it is missing (from the
package manager). On Linux, where it is older than 2.82.1, an apt host with sudo gets GitHub's apt
repository (pinned above the distribution's package); elsewhere, or where `gh` is not packaged, a
pinned, checksum-verified release goes into `~/.local/bin`. A release installed because apt
failed stays ahead of apt's `gh`; delete `~/.local/bin/gh` and rerun setup to return to apt. Under WSL,
when the github.com sign-in works without the desktop keyring, `~/.local/bin/gh` links to `bin/gh-wsl`,
which keeps the packaged `gh` from waiting for a locked one. Under that launcher, `gh auth login` and
`gh auth refresh` store the token in a plain file. Processes that `gh` starts (browser, editor,
extensions) get no desktop bus. Before
cloning notes from GitHub, it runs `gh auth login` if `gh` is not signed in; without a terminal it
prints that command instead. With no browser, open <https://github.com/login/device> on any device
and enter the code shown.

The `.gitconfig` setup renders has Git ask `gh` alone for `github.com`: an empty
`helper =` clears the general credential helper for that host. On a work machine `gh` is signed in to the
work account, which is a collaborator on the dots and notes repositories. An existing machine gets it when setup
renders the file again; `syncdots` does not.

On those machines `setup/env.sh` also asks for the `sudo` password before installing anything and
keeps it valid while setup runs, so the GitHub login is the only later prompt from setup's own steps.
On macOS it asks only when Homebrew is missing, and the login follows the Homebrew install, which
`gh` comes from.

- `~/.agents/AGENTS.md`
- `~/.claude/CLAUDE.md`
- `~/.codex/config.toml`
- `~/.codex/AGENTS.md`
- `~/.codex/rules/dots.rules`
- `~/.pi/agent/AGENTS.md`
- `~/.pi/agent/settings.json`
- `~/dev/AGENTS.md`

If the notes repo is not present when the LLM module runs directly, the module still renders the repo-managed Codex
config and rules, then skips the notes-backed agent and skill symlinks with a warning.
Codex reads its canonical global guidance from `~/.codex/AGENTS.md`; setup does not deploy a second generic
`instructions.md` layer.
Run `bin/verify-llm-skills.sh` to check that every configured common skill is present and points to its canonical source.
A missing configured skill or broken link makes the verification fail instead of being silently omitted.

On work machines (`MACHINE_CLASS=work`) it additionally manages work-only dev and Rovo/RovoDev links:

- `~/dev/AGENTS.bbc-core.md` when the notes repo has the target file
- `~/dev/AGENTS.dss.md` when the notes repo has the target file
- `~/.rovodev/config.yml`
- `~/.rovodev/AGENTS.md`
- `~/.rovo/AGENTS.md`
- `~/.pi/agent/mcp.json` with the work-only Pi MCP servers

The Codex rules file is a repo-managed baseline for portable allow-prefix rules. Keep machine-specific or
task-specific approvals in separate files such as `~/.codex/rules/default.rules`; `setup/llm.sh` will not
overwrite those.

The LLM tools do not expose one common config model, so tool-specific configuration remains explicit rather than
hidden behind an abstraction layer. When changing durable defaults, check the corresponding tool config directly:

- Codex model, reasoning, approval policy, sandbox mode, and TUI defaults live in `templates/dot_codex/config.toml`. Upgrades that restore custom settings add a `# dots: keep restored settings` comment to `config.toml`. Remove that line only when ready for setup to replace the file with the template.
- Work setup installs `templates/dot_pi/agent/mcp.json` into `~/.pi/agent/mcp.json` and uses its `atlassian-remote` URL in `~/.codex/config.toml`. Both clients use native streamable HTTP. In a fresh terminal, run `pi mcp login atlassian-remote` or `codex mcp login atlassian-remote` to authorize that client; v1 credentials do not carry over.
- In Claude Code, check `claude mcp list` for the connected Atlassian v2 connector first. A user entry at the same URL hides the claude.ai connector, so setup does not add a duplicate. Only if your Claude profile has no connector, use `claude mcp add --transport http --scope user atlassian-remote https://mcp.atlassian.com/v2/mcp`, then `claude mcp login atlassian-remote`. See the [Atlassian migration guide](https://support.atlassian.com/atlassian-ai-gateway/docs/how-to-upgrade-from-atlassian-mcp-v1-to-atlassian-mcp-v2/) for existing v1 registrations.
- A Claude Code MCP server needed only now and then can stay out of every session: keep its definition in `templates/claude-mcp/` and start the session that needs it with `claude --mcp-config=$HOME/dev/repos/dots/templates/claude-mcp/cloudflare-api.json`. Setup neither loads nor registers these files; `dispatch-agent --mcp-config FILE` passes one to a new local Claude child. To register the server for every session again, use `claude mcp add --transport http --scope user cloudflare-api https://mcp.cloudflare.com/mcp`.
- Pi's agent-level retry defaults are managed in `templates/dot_pi/agent/settings.json`: retries are enabled with up to 8 attempts and a 2-second base delay, while provider-level retries remain disabled.
- Canonical Pi extensions live in the notes repo `agents/pi-extensions` directory and are symlinked into `~/.pi/agent/extensions`. The `disable-animations.ts` extension replaces the default animated working spinner with a static indicator. The local `pi-event-monitor.ts` copy auto-approves only shell monitor starts so unattended CI monitors are not lost to an idle prompt.
- That local copy is the only event monitor. Setup and `syncdots` remove the upstream `Helmi/pi-event-monitor` package entry from Pi settings, because Pi cannot start when both register the monitor tools; other packages and settings are unchanged.
- Claude Code's `~/.claude/settings.json` is local, not a symlink. `setup/tmux.sh` runs `tmux-agent-signals/install.py`, which merges its tmux hooks into that file without removing anything already there. For each spelling of `akagent`, `wake-orchestrator`, and the agent-orchestrator `checkin` script, it also adds a `Bash(<command> *)` allow rule and a `sandbox.excludedCommands` entry. The work-orchestrator `checkin` path is added only when `MACHINE_CLASS=work`. These tools need the tmux socket and `~/.local/state`. Both settings match the literal command text, so each path spelling gets its own entry.
- Where managed Claude Code policy sets `allowManagedPermissionRulesOnly`, user `permissions` rules (including the allow rules above) are ignored and only the sandbox exclusions take effect. `setup/llm.sh` therefore broadens work Claude Code access through sandbox settings instead: `bin/claude-work-settings.py` merges `templates/dot_claude/work-settings.json` into `~/.claude/settings.json` when `MACHINE_CLASS=work`, and removes entries that still match the template otherwise. The template adds writable development and toolchain cache paths, local port binding, and sandbox exclusions for `tmux`, signed `git commit`, and self-built tools. Excluded commands still go through managed permission rules or the auto-mode classifier. Both the personal and work templates also deny a plain force push (`--force`, `-f`, `+refspec`) and `git rebase -x`/`--exec`; managed policy may ignore the work copy. `dots.rules` forbids the same forms for Codex, but only in the word positions it lists.
- `notes-task` (`bin/notes-task.py`, linked into `~/.local/bin`) owns notes task branches/worktrees so agents do not run `git worktree` or `git branch` manually. New tasks use the separate `NOTES_AGENT_REPO` clone (`~/dev/repos/notes-agent` by default); an existing worktree or branch remains attached to its owning legacy `NOTES_REPO` checkout. `publish <task-id>` first sets `http.postBuffer` to 50 MiB in the owning clone's local config unless one is set there (a larger push otherwise goes chunked and fails with HTTP 401), serializes integration, rebases the local unpushed task branch onto main and fast-forwards it in (linear history, no merge commits; a conflict aborts the rebase, and conflicts in `agents/` or `AGENTS.md` are reported with both sides preserved), and synchronizes only the owning notes clone for the agent lane, then fast-forwards the `NOTES_REPO` clone when that is safe. That lane does not push dots or refresh installed skill links; those links continue to use the configured notes source until a separate cutover. Unless turned off, `prune` walks every configured notes clone (`NOTES_REPO` and `NOTES_AGENT_REPO`, as `inventory` does), retires worktrees to the recovery folder when clean, published, outside tmux panes and not owned by a live akagent task, then reclaims recovery checkouts as above on Linux and macOS, and deletes the unowned `docs/*` branches that origin holds. It prints a one-line summary for retirement (scanned, retired, kept by reason, failed) and a separate one for reclaim, so silence is never mistaken for success. A task that is still `created` with no execution (its worker never ran `akagent task begin`) is not a live owner, so it no longer holds its worktree forever; every other gate still applies, and prune never archives the task. `inventory` lists such a task with `"markers": ["never_begun"]` instead of a `live_owner` hold. `park <name> --reason <text>` retires an idle, unowned worktree that prune keeps because it is unpublished: it keeps the branch, pins its tip at `refs/notes-task/parked/<name>` with the reason in the reflog, moves ignored evidence like prune, and removes only the checkout without forcing. Archiving ignored evidence copies files, links and directories; at retirement it records FIFOs and dead sockets in a sibling `<stamp>-<n>.skipped.txt` without copying them (they stay in the recovery checkout until a later reclaim, which keeps a checkout holding a FIFO or live socket), and keeps the checkout for a socket that accepts connections or cannot be proven dead, and for any other special file. Dirty work is refused unless `--checkpoint-dirty` first commits it to the branch; `open` resumes a parked branch. For a clean, linked checkout on an older custom branch, pass `--legacy-branch <exact-branch>` to `park` (preview with `--dry-run`). The branch keeps its original name and a parked pin; `open` does not resume custom branches. Legacy parking checks every notes resource claimed by a live task. Automatic pruning still excludes custom branches. Normal `syncdots` now integrates notes upstream by fast-forward, or by rebase when the branch diverged (aborting a conflicting rebase), and runs managed prune after a successful notes sync unless `NOTES_TASK_ENABLE_PRUNE=0` or `--no-prune` turns it off.
- On personal machines the Claude Code settings also add hooks: the US Eastern time with each prompt, a count and the IDs of waiting inbox messages after a tool call, and the guidance-change notice (its baseline is recorded at session start and `/clear`, not on resume). The first two stay off in cloud sessions. Codex gets the inbox and guidance-change notices from hooks appended to `~/.codex/hooks.json` (`templates/dot_codex/personal-hooks.json`); it skips each until you trust it in `/hooks`. Where a notice cannot work is recorded in `sync_codex_personal_hooks` in `setup/llm.sh`.
- The Claude Code settings templates also set `claudeMdExcludes` so guidance files under a `tmp/` directory in `~/dev/{repos,worktrees,workspaces,sandbox}` (scratch third-party clones) do not auto-load. Checkouts elsewhere, including under `/tmp`, are unaffected.
- Wherever `hc` is installed, `setup/llm.sh` adds a Claude Code hook (`bin/claude-resume.py`) on `SessionStart`, `UserPromptSubmit` and `Stop`, so a terminal that loses its Claude session (a reboot, a core restart, a crashed holder) comes back in the same conversation and waits. It reports `claude <launch flags> --resume <session>` to `hc` over OSC 7577 (a child of `dispatch-agent` reports its saved launch instead) and turns `hc keep` on; a session you end with `/exit` or `hc kill` does not come back. `DOTS_CLAUDE_RESUME=0`, in the environment or `machine.env`, removes it, and a managed policy that allows no user hooks leaves it out. Failures go to `~/.local/state/claude-resume/log`, never to the session. Known gaps: the shell's other environment variables are not carried, inline JSON flags are dropped, and a core restarted while the old `claude` is still exiting opens a shell ([herdr-core#550](https://github.com/herdrdev/herdr-core/issues/550)). It is a workaround for [herdr-core#510](https://github.com/herdrdev/herdr-core/issues/510) and [claude-code#112408](https://github.com/anthropics/claude-code/issues/112408): to tell whether Claude Code now reports by itself, start `DOTS_CLAUDE_RESUME=0 claude` under `hc` and run `! python3 ~/.claude/hooks/claude-resume.py status` in it; a recorded command there means this can go. Codex has merged its own report upstream but not released it, so nothing is installed for it; once a stable release has it, check that a kept Codex terminal comes back (Codex needs `--no-daemon` under `hc`). Pi reports by itself.
- On every machine class, `setup/llm.sh` sets Claude Code's `permissions.defaultMode` to `auto` and disables auto memory, so new sessions start in auto mode and the classifier, rather than the operator, approves routine actions.
- Global agent instructions link to a generated class-specific file; skills link to their notes sources.
- Each tool receives the canonical global instructions at one native path; setup does not alias the same file under multiple names for one tool.
- On personal machines, `setup/llm.sh` pre-trusts `~/dev` and each git clone directly under `~/dev/repos` (`bin/folder-trust.py`), so Claude Code, Codex and Pi start there without a folder trust question and those folders' hooks and project config run unasked. That covers every clone there, upstream code such as the ones setup builds from included, and their worktrees; Pi's `~/dev` entry covers everything below `~/dev`. A new clone is picked up by the next LLM setup run. Work machines keep asking: relaxing that prompt there is a corporate policy call (checked 2026-12-30). Clones in `~/clones` stay untrusted.
- Tool-specific auth, cache, history, other project trust, missing features, and one-off permission/access grants remain local.

Shared agent instructions are canonical in the notes repo and differ by machine role. Setup combines
`agents/global-personal.md`, `agents/global-work.md`, or `agents/global-agent.md` with matching entries
from `agents/directions.md` into `~/.config/dots/agents/global-<class>.md`. Each CLI links to that rendered
file. Orchestrator and repository-scoped entries remain in the source list because machine setup cannot
identify an individual session's role or repository. Each entry renders on one line; its date and
`heard` quote and any `<!-- source-only -->` preamble block stay in the source only, and the renderer warns when the
result is over 2,000 words. Edits take effect at the next setup or syncdots run;
existing sessions may need a restart.

The `~/dev/AGENTS.md` link follows the same split: personal machines link to
`~/dev/repos/notes/agents/guidance/dev-root-personal.md`, while work machines link to
`~/dev/repos/notes/agents/guidance/dev-root-work.md`.

Skills are also symlinked from `~/dev/repos/notes/agents/skills/` into the tool-specific skill directories.
Common skills are linked for all machines; work-only skills such as Jira authoring and on-call support are linked only when `MACHINE_CLASS=work`.

Pi 1.0 or newer is required for the built-in MCP configuration; update the active executable with `pi update` before using it with an older installation. The managed installer stores Pi under `~/.pi/agent/install` and links its launcher into `~/.local/bin`; setup leaves older npm/NVM executables and caches in place so running sessions are not disrupted, while fresh zsh launches prioritize the managed launcher over NVM bins. The installer uses a release-specific package lock and `npm ci`, pinning the full dependency tree. Dots seeds `~/.pi/agent/settings.json` from its template only when it does not exist, preserving existing provider, model, and UI preferences. Pi auth, sessions, packages, extensions, skills, and MCP configuration remain in their normal user-data locations. No third-party MCP adapter package is installed.
Use `/mcp` for session connections and `pi mcp list` to check the configured servers from a shell. Servers use Pi's default codemode exposure; scripts discover tools with `searchTools()` and `describeTool()` and call their exact discovered identifiers through `tools`. Long MCP identifiers may have hash suffixes.
The template keeps `tuiMode: "regular"` for terminal scrollback even though Pi 1.0 defaults to fullscreen.
Its work profile receives the work Atlassian MCP servers, while personal setup removes the dots-managed Pi MCP config.

TWG installs its canonical global skill bundle under `~/.agents/skills/`. On
`MACHINE_CLASS=work` machines, Dots symlinks only the `twg` and `twg-*` skills
from that install into Claude, Codex, and Pi's agent skill roots, so
these tools use the same current bundle. Rovo/RovoDev load their skills natively.
The names are discovered at runtime, and links are removed on personal machines
or when the canonical TWG install is absent.

Rovo/RovoDev setup is work-only because those tools and instructions assume Atlassian-specific workflows.

### Template system

Templates live in `templates/` and are rendered to the home directory by the
`eval_template` helper in `setup/util.sh`. It wraps `envsubst` and writes
atomically: a temp file is rendered, compared with `cmp -s` against the
destination, and the destination is only replaced when the content has changed.
Any previous destination is archived with a timestamped `.old.<timestamp>`
suffix.

`eval_template` accepts an optional third argument: a shell-format variable
list (e.g. `'$FOO $BAR'`). This controls which variables `envsubst` expands:

- **No third argument** — expands every `$VAR`. Use only for templates whose
  variables are all setup-time values resolved when setup runs (e.g.
  `templates/.gitconfig` with `$GIT_EMAIL`, `$GIT_SIGNINGKEY`, etc.).

- **Explicit variable list** — only the listed variables are substituted; all
  other `$VAR` references are passed through verbatim. Required for templates
  that mix setup-time and runtime shell variables. For example,
  `templates/.zshrc` is rendered with:

  ```bash
  eval_template "$DOTS_REPO/templates/.zshrc" "$HOME/.zshrc" '$GIT_EMAIL'
  ```

  `$GIT_EMAIL` is stamped in at install time; `$HOME`, `$PATH`, `$NVM_DIR`,
  and every other variable are left as literal `$VAR` strings for the shell to
  expand at runtime. This is the same mechanism `envsubst` itself exposes — the
  variable list argument is passed straight through.

When adding a variable to any template, decide whether it is setup-time or
runtime. If the template mixes both kinds, supply the explicit variable list.

### Setup architecture

`setup.sh` sources the curated modules in dependency order, while each script can also be run directly.
Scripts that must run only once per shell session use exported `*_SETUP_COMPLETE` guards.
Use `eval "$(make clean)"` to clear those guards while iterating in the same shell.

`bootstrap.sh` is generated from `setup/home-guard.sh`, `setup/sudo.sh`, `setup/env.sh`, `setup/util.sh`, `setup/git.sh`, and `setup/repos.sh` by
`create_bootstrap.sh`.
Do not edit it directly.
The pre-commit hook regenerates and stages it when a staged `setup/*.sh` change affects the generated bootstrap.

`make verify` (`make check` plus `make test`) runs on every push to `main` in GitHub Actions, on Linux
(`.github/workflows/check.yml`) and macOS (`.github/workflows/macos.yml`), and locally in the pre-commit hook.
When GitHub has no macOS runner, the `macos` run ends cancelled rather than failed and is retried on a
schedule; `bin/ci-status.py` says whether a commit passed, failed or has not run.
Cross-distribution Docker testing is manual.

### Backup audit and pruning

Setup scripts archive replaced destinations under the dots repository's
`.backups/` directory before installing the new file or symlink.
The archive preserves the destination's absolute path below `.backups/`.
Most backups use a `<destination>.old.YYMMDDHHMMSS` suffix; a few directory setup
scripts use `<destination>.old.YYYYMMDDTHHMMSS`.

Setup leaves backups in the dots repository so they can be reviewed before cleanup.
Audit backups first:

```sh
bin/dots-backups.sh
```

The audit is a dry run.
It only checks known destinations managed by this repo, including archives
under `.backups/`; legacy in-place backups are also recognized.
It reports matching backups and prints `WOULD DELETE` only for older backups it
can prove are
redundant because they match the current destination or a newer backup for the
same destination.
It always keeps the newest matching backup for each destination and skips
backups whose safety cannot be confidently determined.

To inspect a smaller tree, pass `--root`:

```sh
bin/dots-backups.sh --root ~/.config
```

Prune only after reviewing the audit output:

```sh
bin/dots-backups.sh --prune
```

The prune mode only targets the same exact `.old.<timestamp>` suffixes used by
this repo.
It does not delete unique backups, the newest backup for a destination, or paths
with non-dots backup names.

To also select the newest backup for a known destination when it matches the
current destination, pass `--delete-newest`.
Add `--prune` after reviewing the dry run:

```sh
bin/dots-backups.sh --delete-newest
bin/dots-backups.sh --prune --delete-newest
```

To select every matching backup for known destinations, including unique backups,
pass `--all`.
Add `--prune` after reviewing the dry run:

```sh
bin/dots-backups.sh --all
bin/dots-backups.sh --prune --all
```

Both flags are intentionally explicit and still ignore unrelated paths, source
repos, current dotfiles, and files without dots backup suffixes.

### Contributing

Fork this repo, and add your own templates. Pull requests for updates to setup scripts are welcome!

#### Local development and testing

A Makefile is provided with some commands for testing across various Linux distros:

```sh
make docker-build # build all three Linux variants

# Run the top level setup.sh in a new container, and drop the user into a shell afterwards:
make docker-run-alpine
make docker-run-debian
make docker-run-fedora

# Lint all shell scripts with ShellCheck, in parallel
make check

# Run all tests in parallel with a scratch HOME
make test

# Both: exactly what pre-commit and GitHub Actions run
make verify
```

The `make check` target requires [`shellcheck`](https://www.shellcheck.net/) to be installed in your
environment. It runs ShellCheck with `--severity=warning` so you see actionable warnings and errors
without the noisier informational suggestions. Each file is checked on its own by `bin/lint-shell.sh`.

`make test` (`test/run.py`) runs every `test/*-test.{sh,py,rb}`. Tests use `envsubst`, `jq`, `lsof`, `rg`,
`ruby`, `ssh-keygen`, `tmux`, `zsh`, and for the Codex rules, `codex` and `node`. CI (`CI` set) fails when one is
missing; elsewhere each test needing it is reported as `NOT RUN`, with a final count, and does not block the
commit. A missing `shellcheck` always fails.

Tests run several at once: at most three on a work machine (`MACHINE_CLASS=work`), where starting a process is
slow and more workers push tests past their time limit, and otherwise one per CPU, between 4 and 16; then no more
than the cores free at the start (a short `/proc/stat` sample, or `ps` on macOS), and at least 2. CI takes the whole limit.
`make test` also nices itself and takes its turn under `take-turn`, as the notes runner does, so two suites do
not run side by side; after 60 seconds (`TAKE_TURN_WAIT`) it stops waiting and runs beside the other at 2. `TEST_JOBS=<n>` overrides the count (`SHELLCHECK_JOBS=<n>` for the lint).

When a change touches `bin/notes-task.py`, `make verify` also runs the tests in the notes checkout (`NOTES_REPO`)
that call it, against this tree; without that checkout, CI included, it reports them as `NOT RUN`.

Shell tests support the stock macOS Bash 3.2. Use `[[ condition ]] || assertion_failed 'reason'`
(or an explicit `if` with a failure branch), including for arithmetic assertions. Bash 3.2 can
continue after a failed bare `[[ ... ]]` or `(( ... ))` despite `set -e`. Source `test/assert.sh`
for `assertion_failed` and `assert_no_match`. Use `assert_no_match grep -q ...` or
`assert_no_match rg -q ...` instead of bare `! grep` or `! rg`: a match and a search error both fail
that assertion.

#### Cloud environment setup script

`templates/cloud/environment-setup.sh` is the canonical copy of the setup script pasted into the Claude Code cloud and OpenAI cloud environment settings. It delegates to `bin/cloud-session-setup.sh`; edit the file here and paste it into each provider's settings.

`templates/cloud/start-skill.md` is the canonical text of the `cloud-start` skill pasted into the OpenAI cloud environment's start skill field. Because it lives in the environment settings, it runs even when the attached checkouts are stale; it updates them, runs the cloud setup and points the agent at the global instructions.

#### pre-commit hooks

The tracked pre-commit hook in `.githooks` (enabled by `bin/install-git-hooks.sh`, which `setup/git.sh` and the cloud session setup run) runs `make verify` on a copy of the staged content, so unstaged and untracked files do not affect the result, and regenerates `bootstrap.sh`. There is no pre-push check. Rebases (including the one `syncdots` performs), merges and cherry-picks do not run pre-commit; GitHub Actions checks those after the push. It uses the pre-commit framework below when installed and configured.

This repository ships with a [pre-commit](https://pre-commit.com/) configuration that runs the same
verification before each commit. Enable it locally with:

```sh
pip install pre-commit
pre-commit install
# Optional: run every hook against the whole repository
pre-commit run --all-files
```

### Runbook skill links

Setup links each notes skill that has a `runbook.json` manifest only on
its listed machine classes. `starts_off: true` disables a skill by default.
To override a default on one machine, add `skill-id=on` or `skill-id=off` to
`~/.config/dots/runbooks.env`, one entry per line. Overrides do not bypass the
manifest's machine list. Remove an entry to restore its manifest default. Run
setup again to apply a change, then run `bin/verify-llm-skills.sh` to check the
links. A notes checkout with no manifests adds no skill links and removes none.
