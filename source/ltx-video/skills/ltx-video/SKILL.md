---
name: ltx-video
description: "Use when the user asks for a local video from a prompt or photo (LTX)."
version: 0.4.0
author: gary3207
license: MIT
---

# Local video with LTX (`ltx_video`)

The five options are resolution, length, aspect ratio, fps and audio. `generate` refuses to run (returns
`status: needs_options`) unless the **user** stated all five, or asked to reuse the previous settings. Never fill an
option yourself: not a default, not a guess, not a value derived from the photo (portrait photo ≠ "4:5 named").

Every `generate` call also passes `outputDir` = the absolute path of the project folder this session works in
(your current working directory, shown in the system prompt). The finished mp4 is moved there; report that path.

1. **All five stated by the user** in the request: call `ltx_video action=generate` with the prompt and those fields.
2. **User said to reuse the previous settings** ("이전 설정 그대로", "same as last time"): call `generate` with
   `useLast=true`; named options still win over the remembered ones.
3. **Anything else** (nothing named, or only some of the five): do not generate.
   - Desktop app: call `ltx_video action=form` with the prompt (English, scene + subject + motion + camera), the
     options the user did name, and `imagePath`/`lastImagePath` if a photo was attached. Put the returned `show`
     line (`::preview{file="..."}`) alone on its own line, add one sentence asking the user to adjust the options
     and press Proceed, then end the turn.
   - No widget surface (messaging, CLI): ask in text for the missing options, quoting the `suggested` values from
     `needs_options`, and wait for the answer.
4. A hidden user turn that starts with `ltx-video generate ` carries the chosen options as JSON. Call `generate`
   with exactly those fields, plus `outputDir`, `imagePath`/`lastImagePath`/`cameraMotion`/`seed` from the original request (the
   form does not carry them). Do not show the form again.
5. `generate` may return `status: running` (Hermes cuts a call at about 420 s): call `action=status` until it
   returns `complete`, then put the `media` line alone on its own line. Offer `action=stop` when the user is done,
   because a running backend holds GPU memory and the media lock.
