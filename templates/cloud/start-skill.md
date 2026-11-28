---
name: cloud-start
description: Use at the very start of every cloud session on the akofink dots, notes and akagent-cli repositories, before any other work, to bring stale checkouts up to date, set up the tools and load the global instructions.
---

# Cloud session start

This skill is stored in the cloud environment settings, not in a repository, so it still works when the attached checkouts are stale. Do these steps first, in order.

1. Update the checkouts. This only fast-forwards clean checkouts and never discards work:

```sh
for r in /workspace/*/ /home/user/*/; do [ -e "$r/.git" ] && [ -z "$(git -C "$r" status --porcelain)" ] && git -C "$r" fetch -q origin main && git -C "$r" merge -q --ff-only origin/main; done
dots=$(ls -d /workspace/dots /home/user/dots 2>/dev/null | head -1)
```

2. Set up and check the tools (this chooses scratch mode itself when `HOME` is read-only):

```sh
bash "$dots/bin/cloud-session-setup.sh" && bash "$dots/bin/cloud-preflight.sh"
```

If `cloud-session-setup.sh` is missing after step 1, report that and stop.

3. Read `agents/global-personal.md` in the notes checkout (it is not loaded as global instructions in OpenAI cloud) and follow its cloud paragraph. The essentials:
- Deliver `notes`, `dots` and `akagent-cli` directly to `main`: no pull request, no remote topic branch, fast-forward only, never force. Use `notes-task publish` (from outside the task worktree) or `git push origin HEAD:main`. Do not push other repositories.
- Commit signing is off. Never bypass the dots git hooks with `--no-verify`.
- In scratch mode call the tools by absolute path: `/tmp/cloud-agent/bin/notes-task`, `/tmp/cloud-agent/bin/akagent`.
- Before finishing run `bash "$dots/bin/cloud-closeout.sh"` and resolve or report whatever it flags.
