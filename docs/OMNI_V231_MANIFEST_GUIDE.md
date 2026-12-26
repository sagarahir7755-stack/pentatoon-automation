# PentaToon Omni 2.3.1 authoring guide

Use [the complete working example](../reels/template_omni_v231.json) as a starting point in a new file under `reels/`. Keep the approved story, cast, roles and dialogue. Do not overwrite old manifests. The template is an eight-shot example, not a required story structure or the paid default.

## Choose the schema

| Value of `schema_version` | Behavior |
| --- | --- |
| `omni-2.2` | Original single-speaker prompts. Optional turn, vocal or continuity fields activate existing 2.3 direction. |
| `omni-2.3` | Turn-taking and direction. A tight word budget raises a warning. |
| `omni-2.3.1` | Strict timing, state tracking, running conversation, listener reactions, timed editing and optional local performance analysis. |

Use the new version for new work. Changing a version can change the native prompt and require a new clip. Keep the original version when resuming an old production.

## Build the reel

The top level requires `schema_version`, a unique `reel_id` of 1–64 lowercase letters, digits or underscores, `brand` set to `@pentatoon7`, `lighting_lock`, three distinct reviewed `telegram_titles` in YouTube, Instagram and Facebook order, and `scenes`. Use one to 30 shots. The cost cap governs total generation time.

- Use the exact IDs in [the character registry](../config/character_dna.json) and [lighting map](../config/background_lighting.json). Include only approved visible characters. Keep one location by default. Set `allow_location_changes` to true for intentional location changes. Every background still needs the same lighting tag.
- Use `mid_action_hook: true` and put a visible cause for the first exchange within the opening two seconds. A silent visual opening is fine. Use `watermark: false` for a clean master.
- Define each recurring object once in `prop_locks` with an ID and an 8–600 character description of its shape, count and distinguishing details. Separate permanent geometry from changing placement. Use registered IDs for [known props](../config/prop_library.json). A scene with no objects can use `"props": []`.
- Keep `max_retries_per_scene` at 0 or 1. A creative concern never authorizes another generation. Optional `model_id` must already have an approved contract and rate. Do not put credentials or URLs in a manifest.
- Optional `delivery_rates` is an object of profile names and rates between 1.5 and 2.6 spoken words per second. Calibrate against reviewed footage. Keep the defaults unless there is evidence to change them.

Every scene needs the following fields.

| Field | Authoring rule |
| --- | --- |
| `scene_id` | Consecutive integers from 1. |
| `cast`, `screen_positions` | One visible actor at CENTER or LEFT, two at LEFT and RIGHT, or three at LEFT, CENTER and RIGHT in that order. Trio shots are for conversation or reaction. |
| `background`, `background_crop_mode` | Exact filename, then `crop_a` or `crop_b`. Alternate crops across cuts. A retained-frame continuation may repeat a crop and must match its opening composition. |
| `action_type` | Use `dialogue`, `reaction`, `walk`, `slapstick`, `run`, `chase` or `running_dialogue`. Other descriptive actions fall back to reaction staging. |
| `shot_type` | Prefer `medium_two_shot`, `tight_closeup_reaction`, `over_the_shoulder`, `low_angle_hero`, `establishing_wide` or `side_profile_track`. Use `diagonal_tracking` with running dialogue. |
| `emotion` | Concise mood or a preset. Use structured progression if the mood changes. |
| `visual_prompt` | 25–250 words describing visible acting and action. Keep all spoken words in the speech fields. No quoted lines, extra people, text, music instructions or camera address. |
| `allow_fourth_wall` | Must be false. |

For a two-person conversation, use a medium shot when both faces matter. Set `prop_focus` to true with a selected prop to keep the object, hands and listener visible. A tight shot can widen automatically. Use one primary physical action per short beat. For `slapstick`, supply a visible `actor` and describe a harmless preparation, contact, recoil and recovery. For `walk` set `travel_direction` to `toward`, `away` or a lateral direction.

## Speech and acting

Choose a single source of speech for each shot.

1. For one speaker use `speaker` and `dialogue`. Optional `tts_text` is the exact spoken line and may be Devanagari while the original line remains Roman Hindi. A Devanagari source and its spoken copy must match.
2. For an exchange use `dialogue_turns`, an array of one or two entries containing `speaker` and `dialogue`. Omit scene-level speech fields. Two turns require two different visible actors. Each turn is delivered once in sequence.
3. For silent action omit the speech fields. Use `action_seconds` for the native action duration. Do not add a vocal direction.

Keep conversational Hindi with light Bhojpuri flavor. Keep a recognizable vocal identity while adapting breath, volume and stress. A turn's `vocal_direction` takes priority over the direction on the scene. The scene overrides the general performance baseline. Identity is guided by native prompt text. It still needs a listening check.

The following fragment shows a question, the reply and a listener's reaction. Merge it into a complete two-person scene. Only the person taking their turn may move their mouth to speak.

```json
{
  "dialogue_turns": [
    {"speaker":"kodibhai","dialogue":"जीतने पर का मिलेगा, भाऊ?","emotion_to":"hopeful"},
    {"speaker":"romanbhau","dialogue":"पूरी थाली, बबुआ!","pause_before_sec":0.35,"emphasis_words":["पूरी"]}
  ],
  "reaction_cues": [
    {"character":"kodibhai","speaker":"romanbhau","trigger_phrase":"पूरी थाली","delay_sec":0.15,"reaction":"His eyebrows rise and he leans forward.","intensity":0.8}
  ]
}
```

Use the exact spoken script for phrase matching. Case and punctuation are normalized. A cue may include `turn` and `occurrence`, both starting at 1. Repeated phrases require `occurrence`. The reaction follows the last word of the phrase. Leave a sufficient pause before a listener's reply. Reactions use intensity 0–1. A listener cannot be the current speaker.

Scene or turn controls include `delivery_style`, `vocal_direction`, `emotion_from`, `emotion_to`, `emotion_intensity` (0–1), `breathing_style` and `emphasis_words` (up to six individual spoken words). Put a precise pause in `pause_before_sec` on a turn. Keep emotional directions separate from the exact dialogue.

## Timing and comedy

| Delivery profile | Default words per second |
| --- | ---: |
| `natural` | 2.2 |
| `serious` | 2.0 |
| `emotional` | 1.8 |
| `argument` | 2.5 |
| `breathless` | 2.2 |
| `reveal` | 1.9 |

The planner starts at 0.15 seconds, adds each pause and divides the actual spoken word count in each turn by that turn's rate. It reserves another 0.25 seconds per running or breathless turn and 0.2 seconds per elongated word with a repeated character. The minimum native duration rounds up this total plus the larger of 1.35 seconds and the requested playback hold multiplied by speed. This avoids counting the opening and reaction twice. These are estimates, not measured delivery times.

- Omit `duration_sec` to plan automatically. Two automatic turns get at least eight seconds. Explicit native durations must be integers from 3 through 15 and meet the calculated minimum. A natural 33-word line requires 17 seconds. A 13-second assignment fails. Shorten it with editorial approval or split the action at a natural pause.
- `speed_multiplier` affects picture and sound together. The new default is 1.0 for ordinary speech and running conversation. Keep speech at or below 1.2. Silent running uses 1.15 by default. General playback range is 0.5–2.0. Increasing playback speed cannot rescue an overlong native line.
- Optional `beat` choices are `hook`, `setup`, `roast`, `response`, `escalation`, `misunderstanding`, `reveal`, `chase`, `reaction`, `reversal`, `punchline`, `ending_cameo`, `loop_exit`, `insult`, `shock`, `twist`, `dialogue` and `slapstick`. Legacy `archetype` also works.
- Use `reaction_action` to describe moving, silent acting after speech. Default holds are 0.4 seconds for ordinary conversation, 0.6 for a roast, 0.75 for shock, 0.8 for a reveal or reversal, 0.9 for an ending cameo and 1.0 for the punchline or twist. Set `reaction_hold_sec` or the older `end_tail_sec`, never both, for an override of 0.3–5 playback seconds.
- Set `post_speech_action` to true with `action_seconds` for a physical action after speech. Post-speech local sounds also reserve time. Overlapping holds use the longest requirement. Supply a longer hold if a sequence must occur one action after another. Missing reaction footage is reported without freezing the actor to manufacture a performance.

## Motion, continuity and memory

Use a short silent `chase` with `side_profile_track` for maximum speed. Switch to `running_dialogue` for short breathless speech while running. Set `runner` to the leader on RIGHT for `left_to_right` or LEFT for `right_to_left`. Keep the same `travel_direction` across connected shots. Let the camera track diagonally with visible mouths, grounded strides and real displacement. Keep the runner worried and the pursuer stern. Do not use a side profile, locked camera, stationary acting or consecutive identical running exchanges.

Use `entry_continuity` and `exit_state` for short natural-language poses. Matching background and positions inherit the preceding exit unless an explicit entry or reset is supplied. Set `continuity_from_prev: true` only for matching cast, setting and positions. The reference uses the clean retained frame before local effects. The editor protects the next opening. Use `reset_state: true` without an anchor for an intentional re-establishing cut. An unanchored change of cast alone preserves last-known memory.

| State | Supported values |
| --- | --- |
| `character_state` | Map visible IDs to `screen_position`, `body_orientation`, `gaze_target`, `posture`, `movement`, `left_hand`, `right_hand`, `held_props` and emotion fields. A gaze target can be another visible actor, a selected prop, `ahead`, `away` or `ground`. |
| `emotional_state` | String or per-character map of `emotion`, `emotion_from`, `emotion_to`, `confidence`, `emotion_intensity` and `breathing_style`. Confidence and intensity use 0–1. |
| `prop_state` | String or per-selected-object map of `owner` (visible actor or null), `geometry`, `color`, `size`, `attachment`, `position`, `orientation`, `condition`, `details` and Boolean `visible`. |
| `state_transitions` | Map actor or object IDs to short descriptions of visible changes. A handoff needs the object key, visible participants and a new owner. Update both actors' hand positions. |

Use structured fields for inheritance. Free text is useful for additional instructions but cannot be reliably parsed as state. Review placement warnings, re-entries and missing transitions in the plan. Do not assign two holders to a single prop. Scene 6 of the template demonstrates a handoff.

## Camera, sound and music

Use `camera_fx: "none"` for no local camera effect. Add `stable_camera: true` for a locked composition. Camera effects accept a type, a cue object or up to four cues in a list. Valid types are `punch_in`, `dramatic_zoom`, `impact_shake` and `whip_cut`. Optional `target_character` biases a zoom toward a screen slot. It does not track a face. Camera intensity is 0.001–0.2. Zoom is capped at 10% for props or multiple people and 20% for a solo. Separate timed camera events by at least 0.15 seconds.

```json
{
  "event_times": {"prop_contact": 1.2},
  "camera_fx": [{"type":"impact_shake","trigger":"prop_contact"}],
  "bgm_freeze_drop": {"trigger":"dialogue_word","turn":2,"phrase":"दावत","duration_sec":1.2}
}
```

- Supply either `at_sec` on the original source clock or a named `trigger`. The editor adjusts for trim, playback speed and lead frames. `delay_sec` is in source seconds.
- `dialogue_word` and `dialogue_phrase` use `phrase` and optional `speaker`, `turn` or `occurrence`. `turn_start` and `turn_end` require a speaker or turn for an exchange. Other triggers include `speech_end`, `post_speech`, `reaction_start`, `prop_contact`, `action_peak`, `realization` and `punchline`. Supply `event_times` for intentional action marks. Unmeasured cues use labeled estimates.
- Choose one `bgm_mood` from `normal`, `tense`, `emotional_drop` or `twist_silence`. Boolean `bgm_freeze_drop: true` mutes the final 1.2 seconds. A timed freeze object accepts 0.6–1.2 seconds. Avoid masking dialogue or duplicating a sound already in the native take.
- Optional `sfx_events` entries require an existing approved local `file` under `assets/sfx/`. Add a trigger or timestamp and `duration_sec` of 0.03–5 seconds. Local `music_file` and `hook_stinger_sfx` remain optional. Do not reference a missing file.

## Validate, recover and review

Run the credential-free preflight with the new manifest path.

```sh
python core/generate_omni_reel.py --dry-run --manifest reels/template_omni_v231.json
```

Review `build/omni/preflight/plan.json` and scene prompts. Check the timing, comedy notes, camera decisions, estimated edited duration before trim, selected scenes, dependencies and estimated spend. The automatic timing cost delta compares auto-planned missing shots with baseline natural timing. Explicit durations stay unchanged. The default estimated cap is USD 8.00. A plan passing the cap does not authorize spending.

| Invalid input | Correction |
| --- | --- |
| Scene-level speaker mixed with turns | Keep one speech representation. |
| Trigger phrase not in spoken text | Match the spoken wording and script, then disambiguate any repeat. |
| Frame anchor on a first shot or changed cast | Use a fresh opening with authored memory. |
| A speaking chase in side profile | Use `running_dialogue` and a clear three-quarter view. |
| Silent listener instructed to speak or react before a reveal | Assign the correct turn and a phrase-triggered reaction. |
| Plate changes hands without explanation | Bind the selected prop, declare the new owner and show the handoff. |

Recovery still requires a verified prior run and matching input hashes. Changes to dialogue, native instructions, references, duration, model or resolution can require explicit repair. A changed retained anchor can affect the next linked shot. Include affected cached successors in `regenerate_scenes` after review. A stand-alone test of a linked scene requires a restored predecessor. Editorial-only changes can reuse matching RAW footage when the native prompt, duration and references remain identical. Do not retry ambiguous charges.

Technical QA checks decoded media. Creative QA uses separate evidence in `qa_report.json` and `review_scene_NNN.jpg` alongside the original contact sheet. Check the first spoken word, role handoff, listener lips, prop contact, last word and both sides of each cut. Guides stay out of the final video.

By default, speech recognition and mouth tracking are unavailable. On a runner with locally installed optional packages, `PENTATOON_VOSK_MODEL` selects a local Hindi Vosk directory and `PENTATOON_FACE_LANDMARKER` selects a local MediaPipe Face Landmarker task file. No workflow installs or downloads these models. Only confident matching transcripts supply word boundaries. Cross-script differences, weak face coverage and stylized anatomy may require manual review. Slot motion does not establish identity. Listen for swapped voices and overlapping words. Inspect actual expressions, object stability and framing. No creative result triggers a paid retry.

### Local checks and provider rejections

The offline plan checks every compiled shot before generation, including when a single shot is selected. Each selected shot has an `input_review` in `plan.json`. Compare the ordered speakers, dialogue hashes, prompt hash and reference hashes with the version under review. A linked shot also needs its retained frame at render time. The engine verifies that frame against the generated anchor before submission. Review inherited hand poses when an actor returns to the frame.

For new 2.3.1 shots, describe the intended setting and original cartoon acting directly. Crops change framing within that setting. A medium shot follows the actual cast size. The earlier 2.3.1 prompt format is considered only to match an existing completed clip during recovery. A change in native direction, script, image, anchor, duration, resolution or model still requires explicit repair for affected cached inputs.

A local pass leaves `provider_moderation` at `NOT_CHECKED`. It cannot certify acceptance, likeness, generated acting or billing. No external check runs during preflight.

If generation stops, open the run's `raw-clips-and-logs-backup` and inspect `scene_NNN/failure.json` alongside the plan and that scene's `prompt.txt`. The diagnostic records the phase, HTTP status when known, category, actual attempt count, completed scenes and cache state. The console no longer appends the complete prompt to provider errors.

- For `content_review`, review the original reference images, exact spoken turns and visual directions together. A generic refusal does not identify a particular word or image. There is no automatic rewrite, resubmission or model switch.
- For `submitting`, an earlier request may have succeeded. Check provider status and billing before taking action. A failed poll or download does not grant permission to repeat the request.
- For `failed`, review the cause before selecting repairs. Use a verified backup to retain completed clips. Only a downloaded clip that fails local media checks can receive the existing single budgeted replacement.

## Reading the scene checks

The dry-run summary and `build/omni/preflight/plan.json` report the same eleven checks for each selected shot. Read `shots[].rule_compliance` alongside `shots[].rule_notes`. Even a single-scene test considers preceding shots in the manifest.

- `APPLIED` means the local input or planned edit passed that check.
- `WARN` calls for review. Each warning has a reason. Budget, asset, timing and other hard failures still block generation.
- `N/A` means the rule has no applicable input for this shot. For example, a silent action has no vocal performance to direct.

| Rule | What to check |
| --- | --- |
| `single_bg` | A locked location matches the opening background. Deliberate location changes can opt out. |
| `continuity_lock` | The link or entry pose is present in the instructions. A real retained frame is checked once the predecessor exists. |
| `prop_memory` | Selected geometry, placement and handoffs are represented in the shot. |
| `vocal_energy` | Review `input_review.energetic_turns` for the one-based turn numbers. A historical clip can retain its old cadence. |
| `shot_variety` | Three consecutive effective medium two-shots raise an advisory. Change the framing only where lips, props and continuity allow it. |
| `reaction_cue` | The listener response and phrase-bound event are present. |
| `dead_air_guard` | Check tight word budgets, scripted pauses of two seconds or more and surplus footage after the planned hold. Only rendered sound can establish quiet edges. |
| `bgm_shift` | A mood change or freeze is scheduled. A drop inside a fully muted shot is redundant. |
| `sfx_events` | Local sounds, including a first-shot stinger, must resolve and have an audio stream. An empty list adds no effects. |
| `anti_400_clean` | Fresh 2.3.1 prompts exclude conflicting English boilerplate. Review flagged language in manifest fields and inherited directions. |
| `safe_zone` | The prompt contains the mobile framing limits. Verify actual composition on the review sheet. |

Fresh 2.3.1 directions remove fixed energy and cadence cues for expressive delivery, including `argument`, `emotional`, `breathless` and `reveal`. Pitch, timbre, dialect, speaker identity, approved speech and timing budgets remain locked. Legacy 2.2 and 2.3 defaults remain unchanged. The two previous 2.3.1 formats can match verified completed clips during recovery. A matching retained frame in a different PNG encoding must have identical pixels, dimensions, color metadata and the original complete generation key. Historical prompts cannot be resubmitted.

## Optional pacing

Add `"pacing_profile": "viral_engaging"` at the top level to opt in. Omit it for the original playback and mix. The profile can affect a native instruction or retained frame, so keep the original profile when resuming a production.

- Speech plays at 1.08× by default or 1.10× for an expressive shot. The profile bounds explicit speech multipliers to 1.06–1.12× and reports adjustments. Silent movement keeps its own speed. The native dialogue budget still has to fit in full.
- Ordinary 2.3.1 dialogue uses a 0.35-second default reaction. Authored holds, dramatic defaults, linked openings and timed events remain protected. The editor checks quiet edges across channels at −65 dBFS. It preserves audible tails and internal pauses. Inspect `qa_report.json` under `scenes[].dead_air_guard` for measured edges, trimmed source time and uncertain holds.
- Adjacent tension shots share a continuous rise. Music changes and freeze boundaries use 60 ms ramps. Local effects require real files under `assets/sfx/`. Native foley stays on the original audio track.

The matrix covers offline inputs and edit decisions. Provider moderation, actual delivery, performance, lip-sync and comic timing still require separate evidence.
