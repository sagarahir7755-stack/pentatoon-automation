# Reel 4 — fal.ai candidate: offline preflight only

Status: provider production HOLD; no credentials, paid mode, submission, or external asset uploads in this implementation.

- Candidate model: kling/v4/reference-to-video. API documentation: https://fal.ai/models/kling/v4/reference-to-video/api
- The earlier Google refusal involved a different reference pair. Current reference names match the canonical roster; fal remains offline only and no character references are sent externally. Exact individual trigger of the earlier refusal remains unknown.
- Preserve the approved dialogue and story from reels/reel_4_manifest.json; the separate manifest records the hold and has no approved provider reference paths.
- Offline check uses reserved example.invalid URLs and synthetic color clips, not character images. It checks schema shape locally, exact dialogue integrity, the existing finite PCM/FFmpeg continuity and watermark assembly. This is not live fal model schema or moderation validation.
- Workflow contains no FAL_KEY, Gemini or Telegram credentials and no paid mode. No provider upload, polling, generation or Telegram call is implemented.
- After genuinely original independent references are approved or provider feedback resolves the eligibility issue, separately review provider terms, implement guarded production for eligible content and obtain explicit paid approval for Clip 1 first. No automatic fallback or retry.
- Preserve 3x10s, 720x1280, 24fps, no camera look, costumes, fixed background, original voices, exact Bhojpuri-Hindi dialogue, harmless slapstick, native impact SFX/stars, local final watermark and Telegram document delivery in future eligible production. Native dialogue and actual continuity still require visual/audio review.

Run: Actions > Pentatoon Reel 4 fal Offline Preflight > Run workflow > main. The workflow also triggers on its own files' changes. No provider cost; GitHub runner minutes may count toward plan limits.
