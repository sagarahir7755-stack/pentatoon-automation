# PentaToon reusable foley cache

The existing audio engine caches ElevenLabs SFX by the exact prompt, duration, model and output format. `record_scratch`, `whip_whoosh`, `comic_pop` and `footstep_dirt` can reuse identical authored prompts; cue timestamps are mixing inputs and do not change the SFX key. Different durations or generation settings do change it.

Generated MP3s and JSON receipts are runtime files, never Git commits. They are restored/saved by the manual workflow and mirrored under `build/seedance/sfx_cache/` inside `raw-clips-and-logs-backup`, including pending/refused receipts on partial failure. Verified resume archives import these receipts before speech/effects generation. Hash/decoder checks guard reuse. Pending or refused entries fail closed: no blind paid retries or cache clearing.
