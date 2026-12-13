---
name: ltx-video
description: "Use when the user asks for a local video from a prompt, photo or video (LTX)."
version: 0.11.0
author: gary3207
license: MIT
---

# Local video with LTX (`ltx_video`)

The five options are resolution, length, aspect ratio, fps and audio. `generate` refuses to run (returns
`status: needs_options`) unless the **user** stated all five, or asked to reuse the previous settings. Never fill an
option yourself: not a default, not a guess. Exception: with `imagePath`, leave `aspectRatio` out unless the user named
one; the tool picks the ratio closest to the photo (EXIF rotation applied) and counts it as given.

Every `generate` call also passes `outputDir` = the absolute path of the project folder this session works in
(your current working directory, shown in the system prompt). The finished mp4 is moved there; report that path.

1. **All five stated by the user** in the request: call `ltx_video action=generate` with the prompt and those fields.
2. **User said to reuse the previous settings** ("이전 설정 그대로", "same as last time"): call `generate` with
   `useLast=true`; named options still win over the remembered ones.
3. **Anything else** (nothing named, or only some of the five): do not generate.
   - Desktop app with the LTX Video Desktop plugin enabled: call `ltx_video action=form` with the prompt
     (English, scene + subject + motion + camera), the options the user did name, and `imagePath`/`lastImagePath`
     if a photo was attached. Put the returned `show` line (`::ltx-video-form{id="..."}`) alone on its own line,
     say to adjust the options and press Proceed, and end the turn.
   - If the card does not appear or cannot load, or on messaging/CLI: ask in text for the missing options,
     quoting the `suggested` values from `needs_options`, and wait for the answer. Do not show a failed card again.
4. A user turn starting with `ltx-video generate ` carries the selected options as JSON. Preserve the entire prompt. Call `generate`
   with exactly those fields, plus `outputDir`, `imagePath`/`lastImagePath`/`cameraMotion`/`seed` from the original request (the
   form does not carry them). Do not show the form again.
5. `generate` may return `status: running` (Hermes cuts a call at about 420 s): call `action=status` until it
   returns `complete`, then put the `media` line alone on its own line. Offer `action=stop` when the user is done,
   because a running backend holds GPU memory and the media lock.

## Video-to-video (an input clip)

`videoPath` = the absolute path of the user's clip (an attached video arrives as a cached file path). Pass
`outputDir` as above. Size, fps and aspect ratio come from the clip, so the five options do not apply.

- **Redo a part** ("3초부터 2초만 다시"): `action=retake` with `startTime` and `duration` in seconds and a prompt for
  the new part. `mode`: `replace_audio_and_video` (default), `replace_video` or `replace_audio`.
- **Make it longer** ("뒤로 4초 늘려줘"): `action=extend` with `duration` (2–20 s) and `mode` `end` (default) or
  `start`.
- The seconds must come from the user. If they are missing, `needs_options` lists them: ask, never guess.
- Retake with LTX 2.5 on Apple Silicon has returned clips almost identical to the source. If the user reports no
  change, say so plainly and offer `extend` or `ic_lora`. Do not retry the same retake.
- **Transform the whole clip** (day→night, colorize, remove people, restyle by pose/depth/edges...): `action=ic_lora`.
  1. `action=loras` lists the IC-LoRAs; pick the one that matches the request. If none fits, say so; do not
     force one.
  2. `action=loras loraId=<id>` returns its guide. Write the prompt from its `instructions` (most describe the
     result scene, not a command). Pass `controlValues` for its `controls` only when the user chose a value
     (video-guide: `{"control_type": "pose"|"depth"|"canny"}`, default pose). Pass `referenceImagePath` when it
     needs a reference image.
  3. If `downloaded` is false, call `action=download loraId=<id>` and repeat it while `status=downloading`.
     An `HTTP 403` error carries a Hugging Face license link. Give that link to the user (one click on "Agree"
     for that repo) and download again after they confirm. Do not accept the license yourself.
  4. `action=ic_lora` with `videoPath`, `loraId` and `prompt`.
- **Apply body motion to a target photo** ("이 영상 동작을 이 사진 인물에게 적용해줘"): `action=motion_transfer` with
  the motion clip as `videoPath`, the target photo as `referenceImagePath`, an English `prompt` describing the result,
  and `outputDir`. Ask only for missing inputs, not the five generate options. This is Video Guide Pose, not LTX
  standalone Motion Transfer; it does not copy exact frames or camera motion. If the backend reports the weights are
  missing, first use `action=download loraId=video-guide`.
- These actions may return `status: running`: continue with `action=status` as in step 5.
- **CQdesign Freeform** ("CQdesign으로 이 동작을 사진에 적용해줘"): use `action=cq_motion` with `videoPath`,
  `referenceImagePath`, an English scene/motion `prompt`, and `outputDir`. It is a separate ComfyUI workflow, not
  Video Guide Pose. No form; output is silent and fixed at 30 fps, up to 576 px on the long edge. Use a 0.3–10 s reference;
  extra trailing frames may be removed to fit the model. Follow `running` with `action=cq_status` and the returned
  `jobId`, then display the `media` line. ComfyUI stops automatically; do not call `stop` to end CQ.
- **Wan2.2-Animate** ("Wan-Animate로 이 영상 동작을 사진에 적용해줘"): use `action=wan_motion` with the same
  four inputs and no form. Body and facial motion are rendered in an isolated offline ComfyUI process on Mac GPU
  (MPS), not MLX. Use one
  0.6–5 s reference with a visible body and face. Output is silent at 15 fps and follows the photo aspect ratio.
  Use `action=wan_status` with the returned `jobId`, and display the `media` line on completion. Do not switch to
  LTX or CQ if Wan is refused; report the error. Wan releases the media reservation on exit.
