# Reel 3 — Duplicate Copies vs Obadoba

Status: User-approved Clip 3 split and combined sheet; manual production configured; new free validation pending. No paid calls initiated.

## Format and references
- Gemini Omni 1.2 Flash, three 10s clips, exact 30s vertical 9:16, 720x1280, 24fps.
- Original assets: characters/obadoba.png, characters/jogiuso.png, characters/rogiuso.png, backgrounds/village_bg6.png, post-production assets/logo.png.
- Proposed three-input strategy: reference 1 original Obadoba PNG, reference 2 a newly composed static two-character sheet of the unchanged original Jogiuso and Rogiuso PNGs side by side (no new generated frame or identity modification), reference 3 original village_bg6.png. Static sheet approved and builder implemented; model compatibility remains unproven; do not send 4 inputs or bypass provider restrictions. Existing production runner supports only two individual characters; dedicated free-only runner validates the composite and constructs proposed payloads locally; paid path remains disabled. If provider refuses, stop.
- Screen blocking: Obadoba left, Jogiuso center-right, Rogiuso far right, in a medium-wide fixed eye-level three-shot with room for exaggerated action. Proposed original voices: Obadoba deep dry bass, Jogiuso mischievous quick higher-pitched Hindi/Bhojpuri, Rogiuso punchy slightly nasal Hindi/Bhojpuri. No real-person voice imitation.
- Watermark once in post, x48 y180, max 96px at 720x1280; original MP4 Telegram sendDocument.

## Shared prompt for all three clips
One uninterrupted 10-second vertical 9:16 stylized original fictional 3D animated village wrestling comedy, fixed medium-wide three-shot, same exact village_bg6 environment, light, camera, scale and costumes. Reference 1 Obadoba on screen left; reference 2 two distinct original characters Jogiuso (left member of sheet, screen center-right) and Rogiuso (right member of sheet, screen far right); reference 3 village background. Preserve every character identity, clothing and distinct proportions; no swaps, duplicates or extra people. Characters look directly at each other while talking and reacting; strictly NO looking at the camera, NO breaking the fourth wall. Maintain eye contact with current opponent, natural inward-facing angles. Same screen marks and boundary poses at clip joins; movement only as scripted, no teleporting, resetting, freezing or changing camera. Only designated speaker moves lips during speech; named characters may laugh only after the line finishes where scripted. Exact approved words, distinct original voices, quick intelligible delivery, no overlapping dialogue. Harmless exaggerated cartoon wrestling and slapstick, elastic comic physics, no blood, injury, realistic impact or distress. No real-person likenesses, names, trademarks, copied music, text, logo or narration. Natural village ambience, short original comic sound cues only, no distracting music. Finish action and line within ten seconds.

## Clip 1 (0–10s) — The roast
Opening: Obadoba left, arms relaxed, unimpressed; Jogiuso center-right and Rogiuso far right, facing him.
0–7.5s: ONLY Jogiuso says:
"Oye Obadoba, hamne suna hai ki tu sasura pehalwan ko aise patakta hai ki aadmi uthta nahi, uth jata hai!"
7.5–10s: Jogiuso and Rogiuso laugh toward each other and Obadoba. A quick exaggerated air-slap gag between the two friends (cartoon whoosh and playful head bob, no harmful contact); Obadoba remains unimpressed. Boundary A: all on original marks, Jogiuso lowering hand, Rogiuso puffing chest, Obadoba stern with arms relaxed, everyone facing opponents. No abrupt reset.

## Clip 2 (10–20s) — Big threat
Opening: match boundary A. Rogiuso swagger, playful open-palm air gesture toward Obadoba while staying on marks; Jogiuso silently smirks and Obadoba listens sternly. ONLY Rogiuso says:
"Tu apni power kahin aur dikhana samjha Obadoba, hamse panga na laiyo warna maar-maar ke kaale se peela kar denge tujhe, samjha budbak?!"
Finish line and gesture before end. Boundary B: Obadoba left shifts weight forward and raises brows, hands relaxed; Jogiuso center-right, Rogiuso far right lower their hands, facing Obadoba. No new movement after boundary other than natural breathing.

## Clip 3 (20–30s) — approved action-dialogue split
Opening: exactly match boundary B from Clip 2: Obadoba left, weight forward and raised brows, hands relaxed; Jogiuso center-right and Rogiuso far right facing Obadoba, hands lowered. Keep the same fixed medium-wide camera, background, lighting and outfits. ONLY Obadoba speaks. 0–4s: Obadoba looks at the opponents, begins a short mocking laugh and speaks WHILE lifting both in an exaggerated cartoon wrestling gag, not after speaking. Part 1, exact words:
"Hehehe... Oye suno duplicate copies! Aajkal main waise hi bada pareshan hoon..."
4–10s: Obadoba continues speaking DURING the comic patak and soft bounce action; no pause waiting for the action to finish. Part 2, exact words:
"...toh zyada uljho mat, warna patak ke itna maarunga ki koi pehchan nahi payega kaun Jogi aur kaun Rogi!"
Brisk clear expressive delivery; complete both parts within 10 seconds, with overlapping physical action rather than simultaneous speakers. Jogiuso and Rogiuso remain separate, silent and surprised; end with both bewildered but unharmed. Exaggerated non-graphic slapstick, elastic cartoon physics, soft comic impact and dust puff, no realistic injury or fighting technique. Obadoba looks toward his opponents; nobody looks at the camera. No added dialogue, extra characters or camera cuts.

## Execution and approval
1. Integrated run 47683624274 passed all 42 approved PNGs, including the three chosen characters, village_bg6 (941x1672), logo (5016x5016 RGBA), 10s payload, 30s/720 frames/48k stereo synthetic output and legacy regression. Fresh Reel 3 asset verification preflight triggered by draft commit, no paid API.
2. Obtain user approval of reference-sheet strategy and Clip 3 dialogue choice. Build only static composite of original assets and explicit three-character mode; verify exact 3 inputs and roles, original asset provenance, local prompt and payload, no generated last-frame inputs. Inspect reference sheet and original character designs for eligibility; no guarantee of provider acceptance.
3. After explicit paid approval and manual dispatch, sequentially generate 3 × 10s, no retries, save raw clips and local QA frames. Stop on provider refusal. Review lip-sync, exact lines, roles, costumes, action and continuity. No extra paid retries.
4. FFmpeg exact 30s, 720 frames, 48k stereo; safe duplicate trim, direct match cut when suitable, short fallback dip if mismatch with manual review; no generated frames sent to API. Add logo once; send original document to Telegram, retain artifacts. No social auto-post.

## Approved free setup
- generate_reel_3.py and reels/reel_3_manifest.json: exact source pixel comparisons, no resize/crop/recolor, 160px gap and 48px margins. Explicit mapping compiled in all three prompts. No model calls. Paid runner remains disabled. Original 47-word Clip 3 line unchanged; no shortening approved. User must accept timing risk or approve a shorter line before paid execution.

## Current execution (supersedes draft-only instructions above)
- Run 47783858868 passed pixel equality, 2304x1632 sheet with 160px gap, three local payloads and 30s assembly. The new split dialogue replaces prior long text. Shared payload builder explicitly supports only the verified Reel 3 static sheet as an exception to the original two-character references, with no arbitrary composites. No generated frame references. Free push preflight runs updated actual payload builder before manual generation. After green, user opens Pentatoon Reel 3 workflow, branch main, mode omni-approved, approve_paid checked, then Run workflow. No other inputs. No automatic paid calls/retries. Timing and identity consistency still require actual output review.
