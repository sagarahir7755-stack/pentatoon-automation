# PentaToon Studio Engine v2

The CLI remains `python core/generate_seedance_reel.py --dry-run --manifest reels/template_seedance_reel.json`. The default template demonstrates the complete v2 schema. Historical manifests without `schema_version: 2` keep their original CLI path and rules; paid runs remain manual only.

| Layer | Implementation | Contract |
|---|---|---|
| 1 | script_validator + story_grammar/pronunciation_map | 4–8 scenes, 18–35s, hook/escalation/twist/loop, one speaker, Hindi-base Devanagari |
| 2 | prompt_compiler + prop_library | Actual image_urls order, exact cast, complete costumes, prop inventory/geometry |
| 3 | camera_director | Six shots, fixed axis/sides, alternate crop_a/crop_b, silent listeners |
| 4 | motion_rules | Real travel, lateral sprints, paired slapstick, live acting |
| 5 | seedance_client | Two Seedance tiers, minimum integer duration, original references + bridge, no retries |
| 6 | audio_engine + emotion_presets | Approved distinct voices, safe edge trim, timestamped effects, real preview audio |
| 7 | lipsync_engine | v3/v2 Pro/off, shared .15s breath, audio-locked hard trim |
| 8 | ffmpeg_master | Camera FX, split cuts, hard BGM drop, 1080/720 masters, two-pass audio |
| 9 | cache_manager + manual workflow | Input-only scene/stage hashes, verified archive recovery, always-upload backups |
| 10 | qa_gate | Decoded technical report, three frames per scene, honest semantic review boundary |

## Unified schema

Top-level fields: `schema_version: 2`, safe `reel_id`, `mid_action_hook: true`, target_duration_sec 18–35, watermark boolean, three clean telegram_titles, pinned asset_pins, prop_locks, bgm_config and scenes. `bgm_config.source` is repository or elevenlabs, with pinned comedy fallback. `config/voices.json` retains every existing voice mapping; it is not rewritten by automatic discovery.

Each scene has sequential scene_id, archetype (`hook`, `dialogue`, `reaction`, `slapstick`, `chase`, `twist`, `punchline`), action_type (`dialogue`, `reaction`, `walk`, `run`, `chase`, `slapstick`), 1–4 characters, background, stable location_id, alternating background_crop_mode (`crop_a`, `crop_b`), explicit screen_positions, speaker slug or null, dialogue and mandatory Devanagari tts_text for speakers, allow_fourth_wall false, shot_type, emotion, target_duration_sec, props, visual_prompt and optional fields below. Keep the visual prompt 25–250 words and describe only the intended original cast, harmless cartoon actions and locked objects.

| Field | Values / semantics |
|---|---|
| shot_type | establishing_wide, medium_two_shot, over_the_shoulder, tight_closeup_reaction, low_angle_hero, side_profile_track |
| emotion | normal, angry, shocked, smug, panicked, sarcastic, whisper, celebrating |
| voice_override | stability/similarity_boost/style in [0,1], use_speaker_boost boolean; never a different character voice ID |
| lipsync_mode | v3 default visible speech; v2_pro optional; off for silent action or masked mouths |
| video_tier | standard or fast; omitted routes dialogue/complex acting standard, simple action/reaction fast |
| continuity_from_prev | Optional previous crisp edited-time frame, same location and ordered cast; originals stay present |
| end_tail_sec | .30 dialogue; .50 shock/twist/punchline; 1.15 for explicit post-dialogue SFX; singing >=1.5 |
| target_duration_sec | Speaking estimate; actual speech governs trim. Silent 2.2–4.0, default3.0 |
| travel_direction | left_to_right/right_to_left (run/chase), also toward/away (walk) |
| runner / actor | Required cast slug for chase/slapstick respectively |
| props / prop_locks | Reviewed geometry keys and exact count/state/ownership; scene locks can refine reel locks |
| sfx_events | Objects with numeric native at_sec or post_dialogue, sfx_prompt, duration_sec .5–3 |
| sfx_prompt / sfx_timing | Compatibility single-effect cue; same measured timeline as the list |
| bgm_freeze_drop | Twist object {at_sec, sfx_prompt}; hard mute until next scene + explicit sting |
| camera_fx | Object/list: dramatic_zoom, punch_in, impact_shake, whip_cut; numeric at_sec; shake matches visual_beat.at_sec |
| j_cut_sec / l_cut_sec | 0–.45, silent reaction/slapstick boundaries only, one instruction per boundary |
| mid_action_hook / hook_at_sec | Scene1 true, hook time0–2s, with visible verbal hook |
| story_beat / loop_to_scene | At least one escalation; last punchline loop_to_scene1 |

Native timestamps precede editorial speed. Record both native_trim_sec and rendered_sec in timing.json. Example: 2.4s active speech + .15 lead + .30 tail = 2.85s native trim; normal1.05x gives 82 frames/2.733s at30fps after frame rounding. Request4 source seconds, never leave the extra provider handle in the edit. Post-speech cues must fit the explicitly chosen tail or preflight fails. Video and replacement audio always share the same trim and speed.

References are original pinned village/cast files plus at most one optional extracted bridge, within the reviewed nine-image limit. Runtime compile inspects the ordered URLs immediately before POST. Cached bridge PNGs retain the exact prior generation input across unrelated postproduction changes. Scale is consistent adult crown-to-boot size; reference art remains authoritative.

## Manual modes and recovery

- dry_run: full asset decode, script checks, synthetic FFmpeg production, QA/contact sheet and mock delivery. No network/provider clients.
- list_voices: exactly one account GET /v1/voices and available_voices.json. No speech/video spend.
- audio_preview: approve_paid required; real ElevenLabs audio/SFX and optional music, storyboard MP4 and QA. No fal inference.
- full_paid: approve_paid required; approved voices required before any speech/video. Automatic voices require explicit allow_auto_voices=true; the default rejects them and lists exact registry keys. The current template deliberately does not pretend existing auto IDs are newly approved.

Resume accepts the originating manual core run's raw-clips-and-logs-backup only, verified by repository/run/commit and archive digest. Cache stages preserve raw speech/effects/source video/lipsync and queued requests. A changed scene needs explicit regenerate_scenes; include its linked continuity successors. Unrelated code or final-master settings do not invalidate paid stage keys. Ambiguous submissions never auto-resubmit, even with a repair selection. A completed/refused stage may be explicitly repaired; its previous media is retained. v1 archives must use the original v1 manifest/path.

The workflow uses read-only contents/actions permissions, manual dispatch, default dry_run and both booleans false. Backups are always uploaded even on partial failure; final files go in artifacts only. Telegram delivery is the existing four-message contract. Setup/test/commit actions incur zero paid calls or workflow dispatches.

## Source contracts verified 2026-12-23

- [Seedance standard schema](https://fal.ai/api/openapi/queue/openapi.json?endpoint_id=bytedance/seedance-2.0/reference-to-video)
- [Seedance fast schema](https://fal.ai/api/openapi/queue/openapi.json?endpoint_id=bytedance/seedance-2.0/fast/reference-to-video)
- [sync v3 schema](https://fal.ai/api/openapi/queue/openapi.json?endpoint_id=fal-ai/sync-lipsync/v3)
- [sync v2 Pro schema](https://fal.ai/api/openapi/queue/openapi.json?endpoint_id=fal-ai/sync-lipsync/v2/pro)
- [ElevenLabs speech](https://elevenlabs.io/docs/api-reference/text-to-speech/convert)
- [ElevenLabs SFX](https://elevenlabs.io/docs/api-reference/text-to-sound-effects/convert)

A zero-cost local pass cannot certify model acceptance, actual face/prop consistency, lip motion, pronunciation or comedy. qa_report.json records these review requirements. Never repeat a refused paid request automatically.


## v2.1 additive manifest fields and workflow

Keep `schema_version: 2` and the existing CLI. Add these optional reel fields:

```json
{
  "lighting_lock": "warm vibrant late-afternoon Indian village golden sunlight, consistent soft directional shadows, cohesive Pixar-grade color temperature across all shots",
  "cinema_finish": true,
  "hook_stinger_sfx": {
    "sfx_prompt": "One short playful wooden comic pop, no speech or music.",
    "duration_sec": 0.5
  },
  "watermark": true
}
```

Omit `hook_stinger_sfx` for a quiet opening; if present it starts exactly at 0.0s. Do not put spoken lines or quotes in `visual_prompt`, prop states, lighting or beat actions. Keep `dialogue`/Devanagari `tts_text` in their existing fields. `emotion` selects both vocal controls and the matching facial directive; `visual_acting` is never sent as a TTS voice setting. Do not override lighting per scene. DNA reads only the selected cast and falls back to exact reference preservation when custom descriptions are absent.

For a static dialogue/reaction `target_duration_sec > 3.5`, declare `camera_fx: [{"type":"punch_in"}]` or `dramatic_zoom`; measured speech timing is checked again before Seedance. Chase/run targets accept 2.0–3.2s, remain silent and side-tracked. Lens and safe-zone directions are automatic. Optional branding is applied in post at the top left; no subtitles are burned into the master.

The speech outputs retain raw MP3, trimmed PCM, -16 LUFS matched PCM and measurement receipts. The mixer exports paced program/dialogue-key stems; a single continuous breeze is sidechained below the final concatenated program. Reusable foley cache keys cover prompt, model, duration and output format only. `assets/sfx_cache` is restored/saved using manual workflow cache steps and copied into the existing raw backup; generated binaries are ignored by Git. Ambience is deterministic local synthesis when the optional source WAV is absent.

`qa_report.json` includes `av_sync_delta_sec`, `av_start_delta_sec`, `max_frozen_sec`, all prior technical checks and the chosen cover timestamp/scene. `qa_contact_sheet.jpg` alone carries safe-zone guides. `cover_frame.jpg` is a 1080x1920 frame from the hook or climax selected by contrast/edge scoring. Judge faces, props, mouth targeting, character motion and cover suitability visually. This turn validates synthetic local outputs, never paid provider quality.

Verified API references: [Seedance 2.0](https://fal.ai/models/bytedance/seedance-2.0/reference-to-video/api), [fast](https://fal.ai/models/bytedance/seedance-2.0/fast/reference-to-video/api), [sync v3](https://fal.ai/models/fal-ai/sync-lipsync/v3/api), [sync v2 Pro](https://fal.ai/models/fal-ai/sync-lipsync/v2/pro/api), [FFmpeg filters](https://ffmpeg.org/ffmpeg-filters.html), [GitHub cache](https://github.com/actions/cache). Endpoints and paid retry policy are unchanged.
