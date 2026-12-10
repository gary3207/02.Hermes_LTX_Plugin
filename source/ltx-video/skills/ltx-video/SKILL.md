---
name: ltx-video
description: "Use when the user asks for a local video from a prompt (LTX)."
version: 0.2.0
author: gary3207
license: MIT
---

# Local video with LTX (`ltx_video`)

1. **Options named in the request** (size, length, fps, aspect, audio): call `ltx_video action=generate` with the
   prompt and those fields. Do not show the form.
2. **No options named** (desktop app): call `ltx_video action=form` with the prompt (English, scene + subject + motion
   + camera) and any option the user did name. Put the returned `show` line (`::preview{file="..."}`) alone on its
   own line, add one sentence asking the user to adjust the options and press Proceed, then end the turn.
   Do not call `generate` yourself.
3. A hidden user turn that starts with `ltx-video generate ` carries the chosen options as JSON. Parse it and call
   `ltx_video action=generate` with exactly those fields. Do not show the form again.
4. **No widget surface** (messaging, CLI): skip the form and call `generate`; unset fields use the plugin defaults.
5. `generate` may return `status: running` (Hermes cuts a call at about 420 s): call `action=status` until it
   returns `complete`, then put the `media` line alone on its own line. Offer `action=stop` when the user is done,
   because a running backend holds GPU memory and the media lock.
