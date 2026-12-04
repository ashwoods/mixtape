---
name: ci-after-landing
description: Push a mixtape landing to GitHub and confirm its CI (Ubuntu rs, Ubuntu stock, macOS, docs) with scripts/ci-status, polling without blocking. Use after a branch lands on main in ~/Code/mixtape, and whenever someone asks whether CI passed for a commit.
---

# CI after landing

The lander checks a landing locally; GitHub Actions then runs CI on it. CI has three jobs (`ci.yml`: Ubuntu 24.04 with
gst-plugins-rs, stock Ubuntu, macOS with Homebrew) plus the docs build (`docs.yml`). A landing is done once all four
have passed.

1. Push from the user's checkout, never forced: `git -C ~/Code/mixtape push origin main`. Skip this when the lander
   pushes itself.
2. Wait in one `bash` call with `interruptible: true`, so a steering message ends it early, and `timeout: 1500`.
   Never run the push in the same call:

   ```bash
   cd ~/Code/mixtape && scripts/ci-status --wait "$(git rev-parse main)"
   ```

   `scripts/ci-status [--wait] [COMMIT]` prints one line per job: ✓, ✗, ↻ or …, the job, its state, its time and
   its URL. Exit 0 means every job passed, 1 means one failed or was cancelled, 4 means a job never got a runner
   (↻), and 8 means one is still queued or running, or no run has started yet. Without `--wait` it answers at once;
   with it, it asks again every 30 s while the answer is 8 and prints the jobs when they change. Never use
   `gh run watch`: it blocks without output. The macOS job takes about 6 minutes. When the call times out after 25
   minutes, run `scripts/ci-status` once more and report what is still running.
3. Report the final `scripts/ci-status` lines. On ↻ (exit 4), GitHub cancelled the job before it had a runner
   ("The job was not acquired by Runner…", macOS runners run short): it never ran, so run the command its line
   shows, `gh run rerun <run> --failed`, and go back to step 2. That is the only re-run allowed. On ✗, open the
   job's URL with `gh run view --log-failed --job <id>` (the id is the last number of the URL) and name the failing
   test. A timing bound that broke is a flaky XFAIL, never a failure (CONTRIBUTING, "Tests that may be flaky"). A
   real failure goes back to a branch to fix; never re-run a failed job until it passes.
