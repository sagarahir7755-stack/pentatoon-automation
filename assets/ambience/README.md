# PentaToon outdoor ambience

The existing FFmpeg master generates a deterministic two-second pink-breeze loop at runtime when `village_outdoor_bed.wav` is absent here. The PCM loop is mono 32 kHz, under 150 KB, with a 250 ms wrapped crossfade and no paid calls. It is written to the run directory, preserved in the backup artifact, and mixed continuously at -32 dB with gentle speech sidechain ducking. It continues during BGM freeze-drops; only the BGM is hard-muted.
