# Reel 21+ Studio-Cinematic Master Standard

## 10. Studio Pro finishing and retention · 2026-12-23 IST

This additive amendment governs new Seedance reels. Keep all earlier directing, identity, original asset, staging, safety, delivery, wallet and decoded QA requirements. The following refinements supersede conflicting timing and music gain defaults. This one-time amendment closes on commit. The rulebook returns to READ-ONLY under its newly pinned Git blob.

1. **Link related beats.** Set `chain_from_prev_last_frame: true` after shot one to use the preceding shot's last visible clean frame as a pose, lighting and prop guide. Keep original cast references and the same pinned village. In a pair, the clean frame doubles as the village guide to stay within three images. Reset the chain on a location or continuity break.
2. **Direct the camera.** Use `camera_fx` as one cue or an array. Cue `impact_shake` on verified contact, `dramatic_zoom` on a reveal and `freeze_frame_beat` on a silent expression or voice-over. Times start in native scene seconds. Effect lengths are rendered seconds. Keep speaking mouths in sync. Never extend the timeline to insert a hold.
3. **Polish speech.** Preserve the source MP3. Remove edge silence only, retain about 40 ms of breath, measure the clean stem and protect vocal tails. Use `offscreen_voice.distance` of `normal`, `far` or `muffled`. Smoothly move music from −26 dB under voices to −17 dB between lines. Keep impact dips, freeze-drops, two-pass −14 LUFS and decoded peak checks.
4. **Route by shot.** Use `video_tier` of `standard` by default or `fast` for simple beats. Only visible dialogue needs lip sync. Set `offscreen_only: true` for a voice-over. Review the offline shot plan before approving costs.
5. **Repair only selected scenes.** For a matching full run, enter `resume_run_id` and comma-separated `regenerate_scenes` on a fresh manual full run. Include every downstream linked scene through the next chain break. Unselected scenes must be complete and verified. Reuse their media and the music bed. Keep global settings and untouched scenes fixed. Ordinary resume with no list still recovers missing work.
6. **One-prompt setup.** Turn the approved story into the pinned template schema, cue list and manual workflow in one pass. Open mid-action or on a punchline within 0–2 seconds. For micro-reactions use `fallback_duration` 2 or 3. Generate the minimum supported source and trim to the requested screen time. End with a gesture, prop and eyeline that flow back into the hook. Review actual loop, voice and mouth motion before publishing. Start free, listen via approved audio preview, then reuse the preview run ID for full production.

**Current READ-ONLY production rules blob** `2fcd2bf228927b222185614fcfb04f74bfab14e2`. This pin supersedes all earlier pins below.

## 9. Studio Pro · owner amendment · 2026-12-23 IST

This section takes precedence for new Seedance runs only. All other creative, staging, pacing, audio QA, wallet, delivery and recovery rules continue unchanged. The production rulebook is READ-ONLY again. Further edits require explicit owner authorization.

- Cast by slug or PNG filename. The 33 active pins and profiles stay fixed. The only exception to retirement is an explicit cast from `characters_legacy_manifest.json` under `characters_legacy/`. Pin the selected path and SHA-256 in the reel. Verify both inventories, use only safe display names and assign approved distinct IDs in `config/voices.json` before paid speech. Placeholders permit offline checks only.
- Run the manual workflow on main. Default `dry_run` is free. Both paid modes require a fresh dispatch with `approve_paid` and offline preflight. `audio_preview` creates an ElevenLabs MP3 mix and sends only its artifact link. `full_paid` adds Seedance, visible-speaker lip sync, 720×1280 master, 1080×1920 backup and the existing four Telegram messages.
- Supply `resume_run_id` from a completed matching core run, including a failed run or preview. Check provenance, archive digest, input fingerprints, hashes and decodes. Retain per-stage progress, raw media and logs on failure. Reuse completed work, poll accepted jobs and stop on ambiguous billing. No automatic paid retries.
- Use native scene seconds for cues. `bgm_freeze_drop` fires its own ElevenLabs sting at `at_sec`, mutes music for 0.40–0.60 rendered seconds and fades it back. Preserve ducking and master QA.
- Set incoming `j_cut_sec` or outgoing `l_cut_sec` once per boundary, clamped to 0.20–0.45 seconds at 24 fps. Move the picture cut across continuous audio. Keep visible dialogue aligned and protect impact frames.
- Layer `sfx_events` with timed `at_sec` and `sfx_prompt` alongside the original single cue. Keep reactions free of effects. Tune only stability, similarity_boost and style via `voice_override`. A chase or cutaway can use one `offscreen_voice` with speaker, dialogue, at_sec and volume instead of visible speech. Keep mouths closed and measure the whole vocal tail.

**Current READ-ONLY production rules blob** `fed3ae8ef0ff5a6ff44828e95711e41ea8c11dba`. This pin supersedes all earlier pins below.

## 8. Active Seedance + ElevenLabs core · 2026-12-22 IST

**Current READ-ONLY production rules blob** `64251eedc30d50be7fb8892064c14cb8352affce`. Further changes require explicit owner authorization. This pin replaces every historical blob reference below. Apply the [active owner amendment](PRODUCTION_RULES.md#active-production-core--owner-amendment--2026-12-22-ist) first. All prior creative, safety, retirement, asset, cinematic, pacing, QA and delivery requirements remain in force. The additive engine migration changes the following production details for new reels.

1. Run `core/generate_seedance_reel.py` with the schema in `reels/template_seedance_reel.json`. Use fal.ai ByteDance Seedance via `FAL_KEY` and `FAL_MODEL_ENDPOINT`, original pinned character references and one village reference. Use `asset_catalog.py` and `asset_integrity.py` with the current 33-character manifest, matching profiles, backgrounds, logo and BGM pins. Block retired characters. Preserve `CHARACTER_CONTRAST_LOCKS`, living 3D foliage, planted feet, subtle footfall dust, side continuity and exact faces. No floating graphics, stars, sparks or smoke. Alternate Crop A / Crop B and camera compositions. Keep `allow_fourth_wall: false` even on CTAs and use only Rollin or Rollinwa in public text.
2. One speaker per shot. Keep `GROUP_3_4` dialogue/reaction only at 1:1 crown-to-boot scale. Cover larger groups with matched singles/pairs in this core. Use crisp two-shot slapstick. Keep real travel, zero treadmill walks, and nonconsecutive 0.0 s, 90° lateral chases with strong horizontal blur, angry pursuers, a panicked runner and zero smiles.
3. Use only ElevenLabs audio via `ELEVENLABS_API_KEY`. Lock per-character voices in `config/voices.json` for Hinglish, Bhojpuri and Punjabi. Measure MP3s with `ffprobe` before video. Allow at least 0.6 s clean tail after speech or 1.5 s after singing through retiming. Send silent video and padded speech to `FAL_LIPSYNC_ENDPOINT` on spoken shots. Replace all provider audio. Use `/v1/sound-generation` from `sfx_prompt` for timed impacts or post-line punchlines, never phantom reactions. Generate/cache light cartoon instrumental music, falling back only to the pinned `bgm/` inventory.
4. Deliver 720x1280 9:16 H.264/AAC at 24 fps. Retain the 1080p polish in the backup. Apply lockstep `setpts` / `atempo` at 1.05x normal or 1.20x chase and remap every cue. Mix dialogue at 100%, SFX at 80% and ducked BGM at −25 dB. Retain two-pass −14 LUFS, safe decoded dBTP and exact timeline QA.
5. Use `pentatoon_seedance_core.yml` only via manual `workflow_dispatch` with `approve_paid` default false. Run the full free `--dry-run` before paid credentials. Never trigger paid jobs on push, retry automatically or commit MP4s. Always preserve raw media and logs on failure with `actions/upload-artifact@v4`. Keep §7 delivery via `telegram_delivery_v21.py` using this core's delivery-only command. Send three clean titles and the verified artifact link, nothing else.

### Legacy Archive

Google-only video, native generated sound, old delivery CLI and historical pins below belong to earlier implementations. New production uses no Google video key or OpenAI key. Retain their safety review and all applicable directing rules. The dated amendments govern conflicts.
Apply this standard to every new PentaToon reel from Reel 21 onward. It carries forward the active lessons from Reels 1–20 alongside [the production rules](PRODUCTION_RULES.md), [the quality addendum](PRODUCTION_RULES_ADDENDUM_V2.md) and [the recovery record](Auto_Recovery.md). Leave historical reels intact.

## Repository & Execution Locks

- **Protect the repository.** On `sagarahir7755-stack/pentatoon-automation` → `main`, keep `PRODUCTION_RULES.md` strictly **READ-ONLY** at Git blob `8fedba575c2bad2260d6739156756ed4a847a39c`. Never delete files. Leave existing Python and validator files unchanged unless the user explicitly requests an edit.
- **Resolve technical tags autonomously.** Aim for 100% of validators passing on Attempt #1. Adjust `kind`, `camera`, `shot`, `scene_id`, `background_crop_mode`, reviewed `subject_boxes` and small timing buffers locally. Never pause on `PRODUCTION HOLD` for technical JSON tags. Preserve the approved story, cast, speakers and lines when fixing technical tags. Keep every validator enabled.
- **Verify before committing.** Check character slugs, asset pins, effective prompts and the three-image limit including the background. Verify the 9:16 format, 720p source, 1080 × 1920 final frame and 24 fps timeline. Run the full credential-free preflight, including asset decoding, unit tests, the complete FFmpeg assembly fixture, audio QA and mock delivery. Resolve local failures and rerun checks before publishing.
- **Make single-file commits only.** Commit the manifest JSON first. Commit the manual-only `workflow_dispatch` YAML second. Set `approve_paid` to boolean `false` by default and keep remote Vision QA **OFF**. Verify each commit on `main`.
- **Isolate every new reel.** Use fresh, non-colliding reel, run and cache identifiers. For an approved repair, pin the source run, artifact, commit and ZIP digest. Verify the ledger, prompt hashes and raw media before reusing clips. Stop if required clips cannot be verified. Never silently regenerate them.
- **Keep paid generation manual.** No paid test runs, automatic dispatches, retries or provider fallbacks. On a refusal, preserve the evidence and completed clips. Require fresh manual approval before another submission.

## Gold-Standard Blueprint (`reels/reel_19_championship_ka_number.json`)

Use [Reel 19 — Championship Ka Number](reels/reel_19_championship_ka_number.json) as the permanent camera, continuity and two-shot slapstick blueprint.

| Sequence | Direction |
| --- | --- |
| Dialogue, Clips 1–3 | Alternate a knee-up two-shot, a three-quarter over-the-shoulder medium close-up and a waist-up 50 mm close-up. Preserve the 180-degree axis, screen sides, eyelines, headroom and apparent scale. |
| Group, Clips 4–6 | Use `group_medium` for dialogue or reaction only. A valid `kind: "other"` may describe a non-action beat. Keep listeners silent and their mouths closed during each line. |
| Slapstick, Clips 7–12 | Frame exactly two characters in `full_body_action`. Show one readable comic action, its recoil and the resulting pose. Match that pose at the next cut. Keep other characters off-screen. |

**Group scale lock.** For `GROUP_3_4`, use `impact_intervals: []`. No fights, slams or chases. Include “staggered 9:16, no overlap, max-1 active speaker” in the prompt. Stagger the screen slots while keeping everyone at the same depth.

Inspect each original PNG and review tight crown-to-boot `subject_boxes` in source pixels, with right and bottom edges exclusive. Match alpha bounds where available. For consecutive three-character shots, reuse the same ordered boxes, cast sheet and `equal_adult_baseline` layout. Keep all adults at 1:1 standing height on one flat boot baseline. Change the background crop without shrinking, dwarfing or pushing anyone farther back.

## Automatic Safety-Word Audit & Proven Slapstick Balance

Automatically include this Google API safety review **before every manifest commit**. Read every dialogue, vocal cue, visual direction and final expanded prompt, including added identity tags. The current Python checks cover only part of this review. Treat the examples below as editing guidance. A `content_blocked` response may leave the exact cause unspecified, and a local pass cannot guarantee acceptance.

- Remove slurs, vulgar slang and harsh literal descriptions while preserving the Bhojpuri rhythm, meaning and punchline. For example, change “do langoors” to “do namuno” and “salaam thokne ka” to “salaam karne ka”.
- Avoid literal directions such as “direct cheek contact” or “head snaps sharply”. Avoid “no-contact” or “non-violent” staging that leaves the performer clapping or swinging at empty air. Name both characters, the comic action, its timing and the visible reaction.
- **Slaps, Reel 19 Clips 7–10.** Use “delivers one fast comic slap” and “Crisp native slap sound and cartoon recoil, no extra slap.” Keep the cheek and both characters visible. Adapt the timestamp to the beat.
- **Body slams, Reel 19 Clips 11–12.** Use the same two-shot rhythm. Show a clear lift, one comic landing on dirt, a light dust puff, a native thud and a wordless reaction.
- Exclude `fonchheena` and `sandyviper` unless explicitly requested. Use original stylized cartoon identities and respect provider moderation.

## Living 3D Studio-Cinematic Environment, Walk & Chase Rules

- Use one background throughout, `backgrounds/village_bg.png`. Match `background_angle` to `background_crop_mode`. Alternate `CENTER_WIDE`, `LEFT_TREE_CROP`, `RIGHT_FENCE_CROP` and `SOFT_BOKEH_MCU` with zero consecutive duplicates.
- Let a subtle breeze sway leaves and foliage. Keep boots and feet grounded on the flat dirt road with contact shadows, planted boots and natural push-off. Add small dust puffs at footfalls and landings during walks, sprints and slams.
- **Walks.** Start moving at `0.0s`. Cross the frame, advance in depth or track alongside the walker. Show real displacement as near dirt moves faster than fences and distant trees. No treadmill walking against a frozen background.
- **Chases.** Start at `0.0s` already at full speed in mid-stride. Use pure 90-degree side-profile lateral tracking and heavy horizontal background blur. Keep faces sharp, pursuers scowling and the runner genuinely panicked. No smiling, warm-up frames or consecutive chase clips. Separate sprints with a distinct reaction or cutaway.
- **Pace.** Direct `1.15x–1.25x` cartoon sprint energy. Use `1.25x` for actual FFmpeg chase retiming through `postprocess.action_speed_segments`. At 24 fps, 120 source frames become 96 output frames. Preserve pitch with `atempo` and verify remapped speech, effects, keyframes and total duration.
- Set `allow_fourth_wall: false` on every clip, including calls to action. Keep gaze on a partner or off-screen target, never the lens. Apply `CHARACTER_CONTRAST_LOCKS` to every visible character. Prevent face morphing, outfit swaps, floating feet, stickers, sparks, smoke, icons and text popups.

## Audio, SFX & Dialogue Sync

- **Mix.** Duck the approved comedy BGM under voices at a `-25 dB` base gain. Target `-14 LUFS`. Measure decoded AAC against the `-1.5 dBTP` ceiling and recheck the final MP4 against the existing FFmpeg QA limits of `-16.5` to `-12 LUFS` and at most `-1.0 dBTP`. Verify audio duration and video frame count together.
- **Effects.** Place slap sounds, slam thuds and comic impact stings only on actual impact clips. Align each cue to the confirmed event within its `postprocess.impact_windows` search range. Omit uncertain hits. Keep non-impact reactions free of impact intervals, carried-over hits and phantom SFX.
- **Voices.** Give each speaker a distinct timed turn. Keep listeners’ mouths closed. Separate laughter from dialogue and split crowded exchanges into clean cuts. Deliver each line exactly once, without repeated words, speaker swaps or ad-libs. Pronounce `budbak`, `gaonwa` and `bachega` clearly.
- **Clean tails.** Leave at least `0.6s` after the last spoken or vocal beat and at least `1.5s` after singing. Preserve these buffers through trimming and speed changes. Use silent expressions or natural movement through the cut.

## 6. ZERO-DELAY ONE-TURN DIRECT WORKFLOW EXECUTION

- **Direct One-Turn Execution (No Extra Messages, No Confirmation Delays, No Excuses):** Whenever I send a new reel story/script (or setup prompt), DO NOT reply with a preview plan asking "Should I commit?", DO NOT ask unnecessary follow-up questions, and DO NOT stop on `PRODUCTION HOLD` for minor technical JSON/validator metadata.
- **Complete Setup in ONE Single Turn:** In that very same turn, silently read the required live repo files, verify character slugs, auto-sanitize safety-trigger words, apply all Reel 19-21+ visual/motion/audio/slapstick rules, auto-adjust any minor technical JSON fields to pass 100% of offline preflight + FFmpeg Audio QA, and commit in separate single-file commits:
  1. **Commit 1:** New reel manifest JSON (`reels/reel_XX_...json`)
  2. **Commit 2:** Story-specific manual `workflow_dispatch` YAML (`.github/workflows/reel_XX_production.yml`) with the approved manifest fixed, `approve_paid` defaulting to `false`, remote Vision QA OFF, and fresh non-colliding cache/run IDs.
- **Read-Only-Safe Direct Green-Button URL (MANDATORY):** Never rely only on masked clickable links or connector buttons (which freeze if a chat turns read-only). At the very end of every setup reply, ALWAYS put ONLY the exact direct workflow page URL inside a clean 1-line plain text code block so 1-tap Copy opens directly to that reel's green "Run workflow" button page with zero searching:
  `https://github.com/sagarahir7755-stack/pentatoon-automation/actions/workflows/<exact_yaml_filename>`
- **Concise Reply + Strict 2-Step User Run Flow:** Keep `Paid API calls: 0` and `Workflow dispatches: 0` during setup. Reply concisely ONLY with: exact workflow name, JSON & YAML Commit SHAs, Offline Preflight + FFmpeg Audio QA PASS confirmation, confirmation that it is ready for my 2-step manual run (`approve_paid` UNCHECKED -> `approve_paid` CHECKED), and the 1-line plain code block containing the exact direct workflow URL.
- **Hard Stop Exception ONLY:** Pause without committing ONLY for a genuine unfixable blocker (missing character file in `characters/`, unresolvable `PRODUCTION_RULES.md` conflict, or a code bug in a locked Python file).

## 7. CLEAN TELEGRAM DELIVERY & FFMPEG SPEED PACING

Apply the user-authorized [2026-12-21 IST superseding amendment](PRODUCTION_RULES.md#superseding-amendment--2026-12-21-ist) to new Reel 21+ productions. Sections 1–6 are preserved verbatim. The new locked `PRODUCTION_RULES.md` Git blob is `0792567cd34d908e2198ba2f3f21341dffbdbc2b`; this updates only the old blob reference in Section 1 and the superseded delivery/speed instructions, not any other rule.

- **Minimal Telegram output.** Use `telegram_delivery.schema_version: 2` with `editorial_review: true`, complete reviewed `public_names`, and `titles: {youtube, facebook, instagram}` (each one clean title line, no platform names/labels, hashtags, SEO, descriptions or other metadata). No teaser fields, extracted teaser PNGs, video upload or extra messages. Three separate titles in that order, then only the authenticated original GitHub final-artifact download URL. Retain the final MP4, existing split artifact names, quality/retention/size safeguards, journal and fail-closed behavior.
- **Manual same-job artifact-first delivery.** Every new story-specific workflow keeps the free preflight path and explicit `approve_paid` gate. After successful approved generation and final QA, upload only the final MP4 via `actions/upload-artifact` with `id: final_artifact`, existing compression-level 0 and 3-day retention, and `if-no-files-found: error`. Only on that successful approved run, set `FINAL_ARTIFACT_URL` from the upload step's `artifact-url` output and run `python generate_reel_pro.py --approve-paid --deliver-artifact --manifest <fixed_manifest>`, with `REEL_PRO_APPROVED=true` and Telegram credentials only. Do not pass Gemini credentials to the delivery step. Upload the raw/log backup after this step, retaining failure evidence. No paid provider call, cleanup or delivery on the unpaid preflight path. Fail closed on missing upload/URL, wrong run, changed media, or ambiguous delivery.
- **Uniform pacing before joining.** Use nominal `1.05x` every normal clip and `1.20x` every chase/running clip via explicit `pacing_kind` or the validated continuity fallback. Do not use old `action_speed_segments` for new reels. Round retained source windows to whole frames at 24 fps; scale video and audio with the same effective ratio through setpts/atempo. Maintain pitch, exact frame/sample duration and remap impact/SFX, speech and all protected timing. Preserve silent reaction trim, chase directing, no-side-flip and all existing validators. Mark singing vocal intervals with `singing: true` if not already typed singing or humming. Keep -14 LUFS target and decoded peak QA; synthetic fixtures cannot prove actual generated semantic lip-sync. The old 1.25x chase retiming reference in Section 4 is superseded only by this rate.
- **Offline gate.** Run asset integrity, both `telegram_delivery.py --self-test` and `telegram_delivery_v21.py --self-test`, unit tests and the full actual story FFmpeg/Audio QA fixture with no paid calls or dispatches; only send a ready-to-run workflow link after checks pass. No historical manifests or workflows are changed.
