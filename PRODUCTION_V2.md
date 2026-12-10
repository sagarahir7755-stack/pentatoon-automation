# PENTATOON V2 — single-click production integration

Legacy V2 contract for Reel 6–7; for Reel 8 onward the cinematic variable-shot lock below supersedes fixed-duration and fixed-camera requirements. Historical runners and approved reels remain intact. No new generation is triggered by adding this module.

## One story-specific workflow per reel

Assistant writes the complete approved v2 JSON and a manual workflow with its manifest fixed. Example shape (replace the manifest and name with the actual story, never commit a placeholder as runnable):

```yaml
name: Pentatoon Reel N Direct Google Production
on:
  workflow_dispatch:
    inputs:
      approve_paid:
        description: 'Approve the planned new Google clips'
        type: boolean
        required: true
        default: false
permissions:
  contents: read
  actions: read
jobs:
  production:
    uses: ./.github/workflows/production_v2_shared.yml
    with:
      manifest: reels/reel_N_v2.json
      approve_paid: ${{ inputs.approve_paid }}
    secrets: inherit
```

Only one user click after approval. Local validation and generation occur in the same run. No automatic retry, no separate test generations. Existing Google native audio, three references, 3 x 10s, watermark and Telegram Document unchanged.

## Manifest contract

- schema_version: 2; reel: integer >=6; revision: positive integer; status: approved_story_pending_paid_confirmation.
- title, story_summary, model: gemini-omni-1.2-flash, clip_seconds: 10, scene_count: 3, aspect_ratio: "9:16", resolution: "720p".
- left, right: exact canonical character names; background: existing filename; references: ordered array of path/git_blob objects (left, right, background); watermark: assets/logo.png; watermark_git_blob: actual Git blob.
- cast_direction: keyed by both character names, each with inspected outfit, appearance, scale. Optional approved personality and voice overrides; otherwise fictional defaults in character_profiles.json. Profiles are descriptive prompts, not fixed voice IDs. No guarantee of identical audio.
- scenes: exactly three, numbered 1–3. Each contains purpose, identical camera description, opening and closing objects keyed by both names. Each state contains position, orientation, pose, hands, gaze, expression, effects (strings). Closing and next opening match exactly.
- dialogue_turns: list of objects {start,end,speaker,listener,text,delivery}; seconds within 0–10, ordered, no overlap; multiple speakers supported. Empty list allowed for action-only clip. Exact approved words. Rough 4.5 words/sec upper bound, manual timing review required.
- beats: chronological contiguous intervals covering 0–10; {start,end,characters,sound,impact}. characters maps BOTH names to {action,target,movement,expression,gaze,reaction}; target is another character/environment/none; gaze another character/environment. impact boolean: true cannot overlap speech. Put impact in its own timed beat. Explicitly describe actor and recipient, footwork, reactions, sound and effects, avoid camera gaze. Each clip's opening/closing states and beats must match the approved story.
- estimated_usd_per_generated_second: optional verified rate or null. Report estimates separately from actual billed amount, which is unknown unless confirmed independently.
- reuse: optional map by scene number string. Each entry {approved_for_reuse:true,run_id,artifact_id,sha256} references explicitly approved successful raw clip from the SAME V2 reel, exact unchanged scene fingerprint, source ledger and exact raw SHA256. Assistant configures it, never the user. No reuse of unverified legacy clips, changed prompts, changed assets or expired artifacts; fail before spending if any reuse prerequisite fails. New source revision can change other scenes but must preserve matched boundaries for reused clip. Never use prior video frames as generation inputs.

## QA and records

Local FFmpeg checks decode, duration, aspect ratio, audio presence and flags black/frozen/silent intervals. Near-total failures stop without automatic retry; lesser flags are review signals. This does NOT check semantic costume, character ownership, exact dialogue, lip-sync or emotion automatically. Assistant/user must visually review generated reel. No additional paid AI QA service.

Each run retains raw clips, prompts, manifest snapshot, production_ledger.json, interaction IDs, continuity report and final MP4, typically 90 days subject to GitHub retention settings. Ledger tracks attempted calls, confirmed generated seconds, reuse provenance, optional estimated cost, actual billing unknown, QA, delivery and failure. The GitHub artifact is per-run history, not a permanent centralized accounting database. Assistant records major run/delivery evidence in Auto_Recovery.md and checks previous manifests/ledgers for story duplication. Preserve original clips and avoid rerunning a past paid job. For a failed delivery, check Telegram and retained artifact before any resend or regeneration.

No new paid calls, model switch or separate test workflow is authorized by this integration.

### Telegram prerequisite transport hardening (2026-12-09)
V2 retries only the non-billable, read-only Telegram bot/channel permission preflight on ConnectionError or Timeout (maximum three attempts total, bounded 2s/4s backoff). Real API/permission failures stop immediately; exhausted transport attempts stop before Google generation. Logs identify the stage without printing request URLs/tokens, and the ledger records the stage. No paid Google submission or Telegram sendDocument retry is added. A fresh user-approved manual dispatch remains required.


## Permanent cinematic variable-shot directing and object continuity lock — 2026-12-10 IST

USER APPROVED for every new Pentatoon reel starting Reel 8. This supersedes the fixed three 10-second scenes, exact 30-second total and identical camera framing requirements in earlier active instructions; approved historical reels and their runners remain intact. Reel 7 remains the proven production-quality and one-dispatch baseline, not a fixed shot template. User supplies stories; preserve approved dialogue and creative decisions.

- Plan each story as a cinematic short with a clear hook, logical setup/escalation/payoff and brisk natural Hindi/Hinglish comedy. Target a final total of 30–40 seconds. Choose shot length individually by actual spoken words, movement, reaction and continuity: 3s reaction/quick insert, 5s very short dialogue or action, 8s medium dialogue/action, 10s longer dialogue/complex beat. These are default choices, not a forced sequence or count; use mixed durations whenever the story benefits, never pad a short beat to 10s or rush a line. Exact shot count and total are derived from the approved story. Each shot has local and cumulative timecodes; no overlap, unintended gaps or arbitrary slow motion.
- Direct movie-style planned camera cuts: establishing/wide and two-shot, individual medium or close-up for a speaker, reverse angle for listener reaction, object insert, action/reaction shot and final punchline. Select only the characters necessary on screen; for a solo shot use that character's approved original PNG plus the relevant approved environment reference if needed, not an unnecessary second character. Explicitly declare visible and off-screen cast, each reference role, framing, lens/angle, screen position, camera side/180-degree axis, gaze target and eyeline match. Off-screen partners remain in the world at their established positions; character speaks toward partner, never camera. Off-screen speech/reactions must be intentional, assigned, and timed. A planned cut changes framing, not physical identity, location, lighting, pose, object state or costume. Avoid accidental camera cuts inside a shot. Maintain same story geography and coherent screen directions; re-establish geography if changing the axis intentionally.
- Mandatory complete story prop/object inventory: identify every story-relevant item and fixed environmental element, exact appearance/color/size, initial position, orientation, visibility, owner/holder and hand, state, quantity and source. Explicitly establish each object before use; plan each pickup, release, transfer, opening, closing, movement, collision, disappearance from frame and reappearance with exact actor, target, time, path, hand, contact, resulting state and reaction. No unexplained spawning, vanishing, duplication, substitution, teleportation, scale/color change, hand switching or impossible interaction. Off-screen or occluded objects still retain world state. Preserve matching object positions/states between adjacent shots, even when not visible; restore correct object state in the next wider shot. Object close-ups and background crops must preserve the same environment. Use approved references within max three per shot; no extracted generated video frames or unapproved references. If extra shot-specific image creation is necessary, obtain approval for new original imagery and associated costs, pin it, and keep Google moderation intact. Never generate a real-person likeness or evade provider refusals.
- Every shot must include complete chronological micro-beats covering its whole duration: character, action, target, precise start/end, direction, posture, exact hand/foot movement, object contact, eye direction, facial expression, emotional intensity, body language, other characters' individual reactions, exact dialogue speaker/listener/text/delivery, mouth state, SFX/ambience and opening/closing world state. For every visible and relevant off-screen character specify what they do and do not do. Separate loud impact from dialogue; only assigned speaker moves lips; no copied/swapped actions, missing reactions, extra dialogue or unplanned characters. Use positive explicit blocking and explicit negatives; check prompt consistency and feasible duration before paid submission. Prompts must be highly specific, not contradictory or overloaded; actual model adherence is not guaranteed. Review visual identity, lip-sync, reaction, props and cut continuity manually; no automatic paid retries.
- Production contract for new stories: variable per-shot durations, dynamic shot count, per-shot references (one to three as required), planned framing and world-state continuity, object inventory and per-beat object states, duration-aware fingerprints/reuse/ledger/QA and FFmpeg assembly at 720x1280, 24 FPS, 9:16, exact planned total, original audio, watermark and Telegram sendDocument. Keep same Google Gemini Omni engine, 31-character roster, explicit one manual paid approval, no automatic retry/fallback or unnecessary test generations. Validate provider task/duration/reference compatibility for actual configured endpoint before spending; Google published examples document 3–15s and task-specific limits, with 3–10s within documented ranges (https://github.com/google/skills/blob/main/skills/cloud/gemini-api/references/media_generation.md; https://colab.research.google.com/github/GoogleCloudPlatform/generative-ai/blob/main/vision/getting-started/gemini_omni_1_2_flash_video_gen.ipynb). Actual configured account/path for 3s/5s or solo references has not been live-tested; do not claim production verification. If unsupported, stop and disclose, not silently revert to fixed 3x10s or change provider.
- IMPLEMENTATION GATE: existing generate_reel_v2.py enforces exactly three 10s scenes, two cast members, identical camera and fixed reference triplet; generate_test_reel.py currently restricts durations to 8/10s and uniform three-clip assembly. This checkpoint locks policy, not executable migration. Before offering Reel 8 or later paid workflow, implement and verify backward-compatible variable-shot runner/manifest and duration-aware assembly, per-shot reference mapping, object and boundary state checks, exact frame/audio length, dynamic cost/reuse bookkeeping and internal non-billable validation in the same approved production run. Preserve historical approved output/runner behavior; no paid calls or dispatch in this documentation checkpoint. No extra user-operated setup. No story supplied in this update; next action is new user story and complete compatible setup before Run workflow.

## Cinematic runner implementation (Reel 8 onward)
Use schema 3 per-shot seconds, visible/offscreen arrays, original reference pins, opening/closing world state, complete beats, dialogue turns, dynamic total and object inventory. New isolated generate_reel_cinematic.py and production_cinematic_shared.yml; old V2 untouched. Same manual approval, local PNG checks and synthetic FFmpeg validation before paid stage, exact frame/audio duration, planned hard cuts, watermark, Telegram Document and raw artifacts. See reels/reel_8_cinematic.json as first implementation. Runtime and provider acceptance remain pending until approved run; no claim of visual verification.


## Permanent identity, screen-side and motion camera anti-glitch lock — 2026-12-10 IST
USER requires for every new reel and authorized repair: pin each character's canonical name plus concise verified visual identifier (outfit/color/hairstyle) to their starting screen side, every action beat and dialogue speaker/listener. Explicit attacker, recipient, sole speaker, silent listener, negative role exclusions; no swapping, mirroring, crossing or costume exchange. Preserve world position and 180-degree camera axis across cuts; only story-approved deliberate movement may alter positions, and must be mapped explicitly. For running/chase/travel use actual ground-relative displacement, natural stride/foot contacts, dust as appropriate, dynamic dolly/pan/follow and visible coherent parallax of near/far landmarks; no treadmill foot loops or static chase framing. Plan movement direction so screen order and leader/chaser roles stay coherent. Match boundary pose, standing/fallen state, hand position, expression, dust/stars. Review generated output for these semantic defects; prompting cannot guarantee compliance, and no silent paid retries. Only defective shots may be regenerated when approved raw clips can be verified. Do not alter approved prior scenes or overwrite their history.

Reel 8 repair uses immutable source archive verification and the original cinematic runner. Future repairs must preserve the unchanged source fingerprint and approved raw bytes, and fail before Google if any provenance or QA check fails.
