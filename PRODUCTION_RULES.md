# PENTATOON — Permanent Production Rules

Status: LOCKED by user on 2026-12-06 (IST), with 30-second production update. Historical Reel 1/2 outputs and explicit legacy recovery remain 24 seconds.
Applies to every future reel, production template, script, GitHub Actions workflow and daily automation. Do not weaken these rules or switch models without explicit user approval. Read alongside Auto_Recovery.md.

## 1. Approved production baseline
- Test Reel #1 polished run 47631752038: https://github.com/sagarahir7755-stack/pentatoon-automation/actions/runs/47631752038
- Verified final 720x1280, 24.000s, audio present, Telegram message_id=4. User approved it as upload-ready, including Scene 1 eye contact, Scene 3 costume, transitions and delivery; reused Scene 2 still had a brief camera glance (~0.5s, user-reported).
- Preserve approved creative decisions and existing code reliability. Do not regenerate this approved reel unless expressly requested.
- All future reels: standalone vertical 9:16, three 10-second scenes, 30-second output (0–10, 10–20, 20–30 seconds), vibrant stylized 3D fictional cartoon comedy, Hindi/regional desi dialogue, one consistent village background per reel, varied across reels, user-approved scripts and review before publishing.

## 2. Model and original reference policy
- Approved model: gemini-omni-1.2-flash via existing GEMINI_API_KEY. Any change of provider/model requires approval.
- Hard maximum 3 distinct approved original cartoon PNG references per scene. Current two-character template uses exactly three: two approved character PNGs and one of seven approved village background PNGs; Test Reel #1 retains its original village_bg.png.
- Never send extracted video frames, generated last frames, screenshots of prior output, or unapproved reference images. No fourth reference, no silent substitution or asset overwrite.
- Future cast/reference plans must fit this cap (with background); if a larger cast needs a different genuinely original asset strategy, obtain approval before building it. The current two-character template is not a general multi-character implementation.
- Use the same approved reference assets across the reel. Continuity is guided by original PNGs and matched boundary-pose prompts in the current production path. The requested exact previous-last-frame to next-first-frame conditioning is a future compatibility requirement, not enabled: run 47629882346 received a provider content_blocked response when using an extracted frame. Do not submit extracted frames for this existing pipeline. Any future start-frame mode must use eligible original content, respect provider decisions, preserve the reference cap, and be separately validated and approved; never retry or bypass a content refusal.

## 3. Permanent prompt locks — every scene, every frame
- EYE-CONTACT LOCK: Both characters face each other and maintain direct eye contact from 0.0s to 10.0s — NEVER look into the camera or break the fourth wall, even briefly. Exact mandatory prompt sentence for all clips: "Characters look directly at each other while talking and reacting; strictly NO looking at the camera, NO breaking the fourth wall." Use natural conversational 45-degree poses. For a future approved larger cast, characters look at their current conversation partner.
- COSTUME LOCK: Every character wears the complete approved reference outfit continuously from 0.0s to 10.0s. Preserve garment coverage, mask, colors, patterns, body proportions and design. Never remove or temporarily lose clothing or accessories. Pentabro specifically retains his full black/white/red patterned torso-covering singlet/bodysuit.
- Preserve fixed screen positions and camera framing, lighting and scale; no camera-facing speech, unintended character swaps, new characters, text or model-generated logos. Add the official watermark only during post-production.
- Speaker lock: only the speaking character moves lips; silent listeners keep mouths closed and react naturally. Maintain distinct character voice descriptions, exact approved dialogues, clear fast comedy timing, no overlapping dialogue. Do not modify user-approved lines without permission.
- Prompt locks guide generation; they do not guarantee eye contact, costume, voice or lip-sync compliance. Review actual clips before user upload.

## 4. Fictional character and provider safety
- Use genuinely original fictional parody names and designs, never real wrestler/person names, identifiable real-person likenesses, trademarks, official logos, copied music, or unauthorized voice imitation. Review proposed scripts and references for this before any paid call. Do not claim copyright or likeness clearance solely because art is cartoon or a name is fictional.
- Honor provider content restrictions. On content_blocked or similar safety refusal, stop and review eligibility; request provider feedback or obtain approval for genuinely original redesign. Do not disguise, obfuscate or otherwise attempt to bypass restrictions. No automatic retry.
- Original approved synthetic comedy stingers only; keep dialogue intelligible.

## 5. Approved FFmpeg and reliability
- Preserve finite 48kHz stereo WAV/PCM normalization and Python stinger mixing. No amix/apad infinite stream or complex unbounded audio filters. Keep finite -t 10 and -t 30 (explicit legacy -t 8/-t 24), -nostdin -y, bounded subprocess and probe timeouts.
- Seamless stitching is the mandatory Reel 2+ quality goal. Prefer an invisible match cut when sampled boundary frames are sufficiently close; otherwise retain the proven four-frame (~0.167s) short dip and gentle audio ramps for review, not as proof of seamlessness. Never insert unnecessary black dips on matching joins. Preserve exact 30-second duration for new reels, finite PCM and original dialogue timing. Do not replace with overlapping crossfades that shorten or retime speech without explicit agreement and testing.
- Keep 720x1280 H.264/AAC, 24fps, exactly 30 seconds (720 frames), verify audio/video durations, keep original raw clips and artifacts; no duplicate paid generation when an approved reusable scene exists.
- PYTHONUNBUFFERED=1, explicit flushed logs, detailed HTTP error text with credentials/signed URLs redacted. Never disclose secrets.
- No automatic retries or redirects on paid generation POST requests; explicit timeout/poll limits, 180s local FFmpeg timeout, 30s ffprobe timeout, 90min workflow limit. Fail loudly and preserve outputs. Review failed jobs before a new manual dispatch.
- Use a non-billable local preflight before paid work; verify Telegram posting rights, approved inputs, and exact reference count. No paid calls, paid retries, or new paid services without explicit user approval for that run/scope. No scheduled generation until the user approves the schedule and spending policy.
- Send the final verified original MP4 to Telegram strictly as a FILE/DOCUMENT using Bot API sendDocument (multipart document), never sendVideo or an automatically compressed video message. Preserve rendered file bytes, resolution, audio and encoding quality; disable content-type detection and check the returned document and reported file size. Keep the conservative 49,000,000-byte upload cap and retain the original GitHub artifact on failure; never automatically lower quality to fit the cap or retry a potentially delivered file. User controls social publication; do not auto-post unless separately approved.

## 6. Workflow/template maintenance
- generate_test_reel.py is the proven two-character Test Reel #1 implementation and includes the permanent common prompt lock, approved reference selection and finite assembly. Do not reuse its old dialogue/asset IDs as if they were Reel #2.
- .github/workflows/test_reel.yml remains manual, with safe default preflight; historical resume modes are for Test Reel #1 artifacts only. Paid modes must be explicitly selected and approved.
- Every future production builder must import or reproduce these locked settings and pass a free preflight. Shared asset selection/validation is implemented in asset_catalog.py; 10-second reusable manifest runner generate_reel.py and manually gated production_30s.yml are implemented. Daily scheduler is not built or authorized.
- Update Auto_Recovery.md on every meaningful milestone, with commits, runs, errors, actual billing if known, approval and exact next action. Verify every write.

## Approved current asset inventory — updated 2026-12-09 IST
31 user-locked canonical character PNG filenames (all current committed PNGs, excluding .gitkeep). Exact Git blob hashes and sizes are recorded in `characters_manifest.json`; user reports Google approval, not a guarantee of provider acceptance for every request.
- `characters/bekli.png`
- `characters/bhindimortan.png`
- `characters/broklibadsha.png`
- `characters/chachachaboss.png`
- `characters/dutidutidomdom.png`
- `characters/eledin.png`
- `characters/gandurollins.png`
- `characters/gatar.png`
- `characters/goncheena.png`
- `characters/jakofattu.png`
- `characters/jedister.png`
- `characters/jogiuso.png`
- `characters/kenowins.png`
- `characters/khandarmaker.png`
- `characters/kodibhai.png`
- `characters/lokandkeys.png`
- `characters/menghusen.png`
- `characters/obadoba.png`
- `characters/pankwa.png`
- `characters/pentabro.png`
- `characters/pentingpappu.png`
- `characters/remistabhai.png`
- `characters/ripmami.png`
- `characters/rogiuso.png`
- `characters/romanbhau.png`
- `characters/safedsand.png`
- `characters/seminobren.png`
- `characters/solocholo.png`
- `characters/tiffinwali.png`
- `characters/tublestayar.png`
- `characters/vakuri.png`

Seven background PNG paths:
- `backgrounds/village_bg.png`
- `backgrounds/village_bg2.png`
- `backgrounds/village_bg3.png`
- `backgrounds/village_bg4.png`
- `backgrounds/village_bg5.png`
- `backgrounds/village_bg6.png`
- `backgrounds/village_bg7.png`

Brand asset: `assets/logo.png`.
The remaining legacy spellings resolve only to current canonical names. Deleted bearhabu.png, bombista.png, edva.png, roktaklu.png, ortanwa.png and sinabhai.png are retired; never require them in future casting. pentingpappu.png is included in the current canonical roster by explicit user instruction. The deleted character PNGs and previously absent files are not required. No image content changed. Directory listing verifies file presence and nonzero size only. Character visual/originality checks, actual background dimensions and logo transparency/visible bounds require runtime/visual validation; do not promise legal or provider acceptance.

## Background variety and mandatory watermark
- Choose a story-appropriate background explicitly, or use rotation/random selection from the seven catalog backgrounds. Choose once before generation and keep the same background for all three scenes; never silently replace the approved background when resuming raw clips. Avoid immediate repeat when previous background is supplied. Persist the selected background in the future reel manifest; automated history/rotation scheduling not yet implemented.
- `characters_manifest.json` is the canonical roster and Git blob integrity inventory; `asset_catalog.py` loads it and supplies aliases, background chooser, and two-character reference selection. Validate catalog PNG signatures and readable logo before any paid generation. Test Reel #1 remains tied to its original approved cast, dialogue and background, not randomized.
- Mandatory `assets/logo.png` transparent PNG watermark on each NEW assembled reel: FFmpeg final-video-only overlay, preserve alpha/aspect ratio, maximum 96x96 px at 720x1280, upper-left interior x=48, y=180. This is a conservative starting safe-zone placement away from right-side actions and lower captions; app UI and artwork vary, so visually verify on Shorts/Reels before publishing. Do not embed the watermark in Gemini references or raw scenes. Preserve dialogue/audio unchanged by copying the audio stream. No logo animation, no duplicate watermark. The existing approved Reel #1 file remains unchanged.
- Non-billable preflight creates `output/watermark_preflight.mp4` as a synthetic branded preview for inspection; no Telegram message or paid request.

## Reel 2+ continuity and seamless stitching lock
- Each three-scene story must specify consistent opening/closing poses: scene 2 starts in scene 1's ending pose, scene 3 starts in scene 2's ending pose. Same camera height, lens, framing, lighting, background, screen positions, scale and costume; no teleporting, reset, artificial frozen opening, cutaway or fourth-wall break. Every clip must include the common continuity and eye-contact rules. Plan boundary poses for each new story instead of copying the old test story poses.
- Extract actual first/last selected frames locally for quality review. Save scene_N_first_qa.png, scene_N_last_qa.png and continuity_report.json. They are diagnostic artifacts, NEVER API inputs in the current pipeline. 64x64 RGB frame-difference score <=2 selects a tentative match cut; other joins retain the approved short dip and are flagged for manual review. Pixel similarity is only a heuristic, not semantic proof of correct poses or invisible cuts. Review actual boundary frames and playback before approving upload.
- Remove up to two duplicate sampled leading frames only when source video AND audio durations provide sufficient surplus above the configured 10 seconds and removed leading audio is near-silent. Apply the same seek to audio and video. Normalize excess source duration to ten seconds; flag residual leading/trailing duplicate samples instead of deleting speech or shortening the reel. Do not sacrifice dialogue or lip-sync to force a cut. Exact frozen-frame detection and frame-perfect visual matching remain subject to review.
- Existing finite audio normalization, short fallback dips, timeouts, no paid retries, logo, 30s validation and Telegram behavior remain intact. Free synthetic preflight additionally saves continuity_preflight.json for inspection. Current model remains Gemini Omni 1.2 Flash; do not switch to Veo 3.1 silently.

## New 30-second production core (Reel 3 onward)
- Default clip duration 10 seconds; exactly three clips and 30 seconds total. At 24fps, 240 frames per clip and 720 total; 48kHz stereo PCM 480000 sample frames per clip and 1440000 total. Generation request duration "10s", prompt 0.0–10.0s, joins at 10s/20s. Stingers relative to clip end. Preserve all locked reference, speaker, costume, eye-contact, watermark and document delivery rules.
- Google Gemini Omni 1.2 Flash supports 10-second generation per official Google documentation; project-specific live paid 10s execution has not yet been verified. Free preflight checks actual payload without network requests, asset decoding, both join types, exact frame/audio counts and real watermark. No paid generation without separate approval.
- For new reels use generate_reel.py and .github/workflows/production_30s.yml with user-approved JSON manifest under reels/ (reel >=3; approved cast, background, distinct fictional voices, three exact dialogues and scene prompts, planned boundary poses). Default preflight. No story invented or approved by the assistant. Explicit approval and first manual run required for paid mode. Legacy Reel 1/2 scripts and workflows retain explicit 8s to preserve historical artifacts and are not new production. Do not mix 8s and 10s source clips or regenerate legacy outputs without user approval.

## Reel 3 specific approved reference packing
- User-approved static Jogiuso-left/Rogiuso-right sheet uses unscaled original RGB PNG pixels with 160px white gap and 48px margins. Only Reel 3 explicitly verified reference strategy may use this sheet alongside original Obadoba and village_bg6. Shared payload builder reconstructs and verifies the exact sheet; no arbitrary composites or generated prior video frames. Maximum three image parts remains unchanged. No provider refusal bypass. Other reels retain existing reference policy unless separately approved.
- Reel 3 uses dedicated manual .github/workflows/reel_3.yml; default free and paid only on first workflow_dispatch with approve_paid checked. Free CI and paid path share validated payload builder. Keep user-approved Clip 3 two-part line, simultaneous comic action/speech; review pacing and actual visual continuity.

## Permanent GitHub operating responsibility — 2026-12-09 IST
- The locked 31-character roster above is the only active cast, unless explicitly revised by the user. See Auto_Recovery.md section 68 for the authoritative recovery checkpoint.
- Default new reel engine: Google AI/Gemini through the configured GEMINI_API_KEY and existing approved Gemini Omni model. No silent provider switch; keep ordinary moderation and separate paid approval.
- Assistant uses authenticated GitHub tools to inspect, set up story, prompts, assets, manifests, scripts and workflows, commit on main, verify readback and update recovery. User only reviews/authorizes and presses the fresh manual Run workflow button using the direct link and exact inputs supplied by the assistant. Check actual tool permissions rather than making unsupported access claims. Do not delegate available setup to the user.

## Mandatory scene-level directing and first-pass quality lock — 2026-12-09 IST

Applies to every new reel and every user-authorized revision. The objective is fast-paced, funny, movie-like 3D cartoon comedy with the best possible first paid generation, minimizing avoidable regeneration costs. The assistant must implement these instructions in the actual story manifest and each submitted scene prompt, not merely mention them in a summary. Existing approved historical reels remain unchanged.

### Dialogue, comedy and timing
- Default language is natural Hindi/Hinglish: clear, short, funny conversational lines, primarily Hindi, with occasional funny Bhojpuri, Bihari, Punjabi, Gujarati or other regional words/phrases that suit the character and joke. Do not make the whole dialogue regional by default. Respect exact user-approved lines and requested accents; never silently rewrite approved dialogue. Use distinct original voices, consistent pitch/tone/accent and clear Hindi pronunciation throughout the reel; no real-person voice imitation.
- Plan a fast hook, comedic setup, escalating exchange and punchline within three 10-second clips. Give the relevant cast meaningful speech turns and reactions as the story requires; do not force an unnecessary line into every character or overfill the available time. Read the lines against their actual time budgets before paid approval. Keep speech brisk but intelligible, no awkward dead pauses or rushed/clipped last words.
- Assign every spoken line to its exact character and intended listener; specify start/end time, delivery/emotion, gesture and exact wording. Only that character speaks and lip-syncs during the assigned turn. Other characters remain silent and react naturally; laughter or other audible reactions must be explicitly assigned and timed so they do not obscure speech. No simultaneous unintended speech, wrong voice, swapped lines, added words, narration or talking to the viewer.
- Place an action or impact only in its designated beat. Do not randomly interrupt a line with a slap, shout or loud effect. When the story calls for simultaneous speech and motion, explicitly identify speaker and actor and protect intelligibility. Use natural movement/reaction between spoken beats, not frozen waiting poses.

### Explicit character-by-character direction — every clip
- Before authoring, map the exact canonical PNG references to stable character names, reference order, screen sides, relative height/scale, outfits, accessories, voices and the chosen background. Keep the locked reference limit and existing provider restrictions; no extracted/generated video frames as references.
- Break each 10-second clip into small, chronological, non-conflicting beats with local timestamps (and corresponding final-reel offset). For EVERY beat specify WHO performs WHAT, toward WHOM, where, when, how, and how each other visible character reacts. Do not rely on ambiguous pronouns, generic 'they fight', or let the generator invent who performs the action. For each running, walking, dodging, turning, gesture, harmless cartoon slap/patak, dialogue, prop interaction or other story event, identify the actor, intended target/direction, path, starting pose, movement, end pose, and any intended result. Explicitly tell non-acting characters what to do instead. Never allow another character to duplicate, take over, reverse or swap an assigned activity.
- Give each listener/observer a story-motivated reaction for every significant dialogue or action beat: e.g. amusement/laughter, sadness, anger, fear, shock, confusion, suspicion, thinking, embarrassment or surprise. Specify the particular character, expression, eye direction, brows, mouth, body language, intensity, timing and transition that fit the scene. Do not use a generic smile for all situations or have all characters copy the same reaction.
- Keep motion lively and readable: quick purposeful footwork, body movement, expressions, gestures and comic timing appropriate to the story. No static hand-waving-only scenes, slow empty pauses or needless action that crowds dialogue. Slapstick must remain stylized, harmless and non-graphic; when required, assign short loud synchronized cartoon slap/thud/dham sounds, dust puffs and spinning stars to the exact visible impact and correct reacting character. No gratuitous effects or copied IP.

### Identity, appearance, gaze and continuity locks
- Maintain the complete approved reference outfit from 0.0 to 10.0 seconds, and across all clips: garment coverage, colors, patterns, accessories, hair, facial identity, body proportions and scale. No temporary missing garment, outfit/color change, morphing, face swap, duplicate character, disappearing character, extra limbs/fingers, detached/fused body parts, flicker, deformation, sudden prop appearance/disappearance or other unwanted visual glitch. Specify relevant visible outfit details accurately from the references; do not invent a costume.
- Exact mandatory gaze sentence: "Characters look directly at each other while talking and reacting; strictly NO looking at the camera, NO breaking the fourth wall." Direct each character's gaze toward the intended conversation partner or story-relevant action target. Never deliver dialogue to the camera, even briefly. Natural inward-facing conversational staging; any movement must be explicitly motivated by the story.
- Establish opening and closing state for each character: screen position, depth/scale, body orientation, foot placement, hand/prop state, gaze, expression and any residual effect. Keep same environment, lighting and planned camera/framing. Only planned continuous movement may alter screen position; no unexplained side switch, teleport, jump, reset, sudden camera change or spatial discontinuity.
- The opening state of Clip 2 must reproduce the closing state of Clip 1, and Clip 3 must reproduce Clip 2's closing state. Write the same concrete boundary-state description into both adjacent prompts; do not just say 'same continuity'. Keep established costume/voice/identity through the join. Use existing continuity-aware FFmpeg stitching and review boundary frames; do not feed extracted frames into the provider.
- Describe sound, camera, action, exact speaker assignments and reactions in a consistent prompt structure. Use chronological directions with sufficient micro-detail to resolve ambiguity, not contradictory or impossible instructions.

### Required pre-paid scene checklist and final delivery
For each scene, the assistant must document and inspect the following in the manifest/prompt before giving the paid Run workflow link:
1. Scene number, 10-second local timeline, story purpose and final-reel time range.
2. Exact cast/reference mapping, fixed background, identity/costume and voice locks.
3. Concrete per-character opening state.
4. Timed beats: assigned speaker and exact dialogue; assigned actor, target, movement and sound/visual effect; separate response for each other visible character; no conflicts, overlap or accidental camera gaze.
5. Concrete per-character closing state matching next opening state (where applicable), with feasible movement and speech timing.
6. Explicit anti-glitch/negative constraints, native audio clarity, fast comic rhythm and correct story-specific expressions.
7. Check the complete provider-bound prompts, three-reference cap, hashes, current roster, payload, 3 x 10s duration, FFmpeg/watermark and Telegram Document delivery setup in free local preflight before paid dispatch. If dialogue timing or actor mapping is inconsistent, correct the plan before spending.
- Maintain existing manual paid approval, no automatic paid retry, normal provider moderation and artifact retention. Inspect actual generated outputs for exact dialogue, speaker/action attribution, timing, reactions, costume, identity, gaze, continuity, audio and technical validity before declaring them upload-ready. Deliver the assembled 30-second watermarked MP4 as Telegram sendDocument, not compressed sendVideo, using the existing verified pipeline; final upload approval remains with the user.
- Prompt precision and preflight reduce avoidable bugs but cannot guarantee a glitch-free first generation or perfect lip-sync/continuity. Report actual defects honestly; do not silently regenerate paid clips. This is a mandatory creative/QA procedure, not a claim that an automated semantic video checker has been implemented.

## Permanent single-dispatch production workflow — 2026-12-09 IST

For each new user-approved story or explicitly authorized revision, the assistant must complete the entire GitHub production setup in one coordinated pass. The user should receive one direct, ready-to-run paid-production workflow link, not a sequence of test links.

- Recover the current repository, locked roster and all scene-level directing requirements first. Reuse the proven Google/Gemini, asset validation, FFmpeg/watermark and Telegram Document production components. Do not rebuild the pipeline for each story or invent an alternative provider.
- Prepare the complete story, exact dialogues, reference mapping and pins, timed per-character action/reaction beats, opening/closing states, anti-glitch prompts and required manifest/runner changes together. Review the complete plan and code, commit the coherent set to main, verify the readback and record the exact workflow link and revision in Auto_Recovery.md. Avoid unnecessary intermediate commits, synthetic test runs, repeated trial-and-error workflows and separate user-facing setup steps.
- For each new reel, use a single story-specific manual workflow_dispatch entry point with the approved manifest fixed by the assistant, or an equivalent existing direct production entry point with all story inputs prepared. Prefer a clearly named per-reel workflow with only explicit paid approval required (approve_paid=true); when an existing workflow requires a mode, select omni-approved. User presses Run workflow on main once after authorizing the paid run. Never tell the user to paste code, construct prompts, configure manifests, select an unknown file, run a separate preflight workflow, or rerun an old paid job.
- New story-specific workflows are manual-only by default: no push/schedule trigger merely because a story manifest or prompt changed. Do not launch separate test generations, paid sample clips, redundant standalone free preflight jobs, or unrelated regression workflows as a routine step. Preserve historical workflows and previously approved artifacts. Existing independently configured repository checks may still run when shared infrastructure changes; do not misrepresent them as paid generation.
- Keep essential zero-cost checks inside the same production workflow, before exposing credentials to paid generation or submitting any generation request: syntax, exact approved manifest/roster/hash/reference mapping, dialogue and actor/timing review, model payload, output settings, required dependencies/assets and relevant local FFmpeg checks. Reuse validated shared components rather than repeating needless synthetic renders. Confirm Telegram posting rights in the production run before spending. A failed prerequisite stops the run without paid calls. These local safeguards are not test video generations and require no second user click.
- With explicit paid approval, continue directly within that same run to the three intended 10-second Google clips, validate each result, assemble exactly 30 seconds, apply the locked watermark, retain artifacts and send the original MP4 via Telegram sendDocument. No separate test-generation stage and no automatic paid retries/fallbacks. Stop on a provider refusal or technical failure and preserve evidence; seek new authorization before any further paid attempt.
- Follow all section 69 creative constraints and review actual generated results. First-pass quality is the objective, not a guarantee. Report defects honestly, do not claim output quality from local checks, and never silently regenerate.
- This single-dispatch rule supersedes earlier instructions that routinely requested a separate preflight workflow or separate user action before production. It does not remove essential non-billable prerequisite validation, normal provider moderation, explicit paid approval or existing historical workflows.

Implementation note: no new reel has been requested in this checkpoint. This is the permanent setup/dispatch policy for future story-specific workflows; existing generation code and historical workflow definitions are left intact.

## V2 production improvements — 2026-12-09 IST
- For new Reel 6+ use generate_reel_v2.py and production_v2_shared.yml via a story-specific manual wrapper as documented in PRODUCTION_V2.md. Preserve historical runners. Character profiles, multiple timed turns, explicit action/reaction beat schema, selective approved same-reel raw clip reuse, local technical QA and per-run cost/history ledger are mandatory in future V2 setups. No extra paid service or automatic retries. Semantic QA and actual billing remain separately verified. No separate test workflow required.
