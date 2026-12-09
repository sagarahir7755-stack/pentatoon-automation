# PENTATOON V2 — single-click production integration

Use for new Reel 6 onward. Historical runners and approved reels remain intact. No new generation is triggered by adding this module.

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
