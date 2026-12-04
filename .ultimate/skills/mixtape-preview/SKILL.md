---
name: mixtape-preview
description: Run a mixtape control page (`mixtape run --http`) as a preview for the user or for your own screenshots, on a free port, with the mixtapesink plugin, stopped cleanly, and ask for approval with a card. Use whenever a mixtape branch needs a running control page, Preview strip or assistant to look at or show, and before any UI change to the page lands.
---

# A mixtape preview

Ultimate's `ui-preview-round` skill applies; this skill gives its mixtape steps. Run every command from your
worktree, with its own `.venv/bin/mixtape`.

1. **A free port.** Never pick one by hand:

   ```bash
   python3 -c 'import socket; s = socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'
   ```

2. **Start** with the `bash` tool and `background: true`, never with `&`, `nohup` or `(cmd &)`: only a background
   run gets a process group you can stop. Put the port you got in place of `PORT`:

   ```bash
   GST_PLUGIN_PATH="$(scripts/build-sink 2>/dev/null)" exec .venv/bin/mixtape run --http PORT --assistant test \
     "mixtapesink name=s  videotestsrc is-live=true ! s.video  audiotestsrc is-live=true ! s.audio"
   ```

   - **mixtapesink:** when your checkout has `sink/`, `scripts/build-sink` builds the plugin (a no-op once built)
     and prints its folder; put it on `GST_PLUGIN_PATH` inline, as above, never in your shell profile. Without
     `sink/`, leave out `GST_PLUGIN_PATH=…`. The dev venv does not install `mixtape-sink`, so mixtape's own
     registry scan finds the element only where `mixtape[sink]` is installed. `.venv/bin/mixtape inspect
     mixtapesink` says whether it is found.
   - **The assistant:** `--assistant test` (pydanticAI's test model, no key). Use `anthropic:claude-sonnet-5-5` only
     with an API key the user gave you for it, never a model name from memory or from older docs.

3. **Check it is up** before you look or post a link; this waits up to 30 s:

   ```bash
   curl -sf --retry 30 --retry-connrefused --retry-delay 1 -o /dev/null 127.0.0.1:PORT/api/model && echo up
   ```

   If it fails, read the log file the background result named.

4. **Screenshots** go outside the repository, in `/tmp/mixtape-preview-shots/`, or in `preview-shots/`, which is
   git-ignored. Never commit them, and never leave other untracked files: they block the landing.

5. **Links.** The page decodes H.264 and plays sound with WebCodecs, which a browser allows only at `localhost` or
   over https. `http://127.0.0.1:PORT` is the full preview. For the phone, start without `--assistant` (it is
   loopback only) on `--http 0.0.0.0:PORT`, and link `http://$(tailscale ip -4):PORT`: that page falls back to
   JPEG, without sound, and says so above its tiles. Name the fallback on the card.

6. **Approval.** Ask with an `ask` card, as `ui-preview-round` step 5 says: the link first, the screenshots as
   `images`, what changed, what to try, the review state, and a choice (approve as is, or change something). Run
   step 3 again before you post, and whenever you are woken while the card waits.

7. **Stop** with the command the background result printed, `kill -- -PGID`: mixtape stops with an EOS
   (`Interrupt: stopping (EOS)…` in its log). Never `pkill` or `killall`: they are refused, and they would hit
   other branches' servers.
