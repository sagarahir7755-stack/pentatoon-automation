"""Credential-free asset and FFmpeg checks for the held 10-second audio test.
No generation endpoint, no Telegram access, no paid mode.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
M = json.loads((ROOT / "reels/fal_native_audio_test_10s.json").read_text())
def run(*args):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=180)
def ff(*args):
    return run("ffmpeg", "-hide_banner", "-nostdin", "-y", "-threads", "2", *args)
def validate_assets():
    assert M["production_hold"] is True and M["kind"] == "offline_test_plan"
    assert (M["duration"], M["resolution"], M["aspect_ratio"]) == (10, "720p", "9:16")
    assert len(M["assets"]) == 5
    for item in M["assets"]:
        p = ROOT / item["path"]
        assert p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(ROOT)
        raw = p.read_bytes()
        assert len(raw) == item["size_bytes"]
        assert hashlib.sha256(raw).hexdigest() == item["sha256"]
        assert hashlib.sha1(f"blob {len(raw)}\0".encode() + raw).hexdigest() == item["git_blob"]
        if p.suffix == ".png":
            assert raw.startswith(b"\x89PNG\r\n\x1a\n")
        ff("-v", "error", "-xerror", "-i", str(p), "-f", "null", "-")
    assert [d["side"] for d in M["dialogue"]] == ["LEFT", "RIGHT"]
    assert all(0 <= d["start"] < d["end"] <= 10 for d in M["dialogue"])
    assert M["dialogue"][0]["end"] <= M["dialogue"][1]["start"]
def fixture():
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        mixed = d / "mix.wav"
        final = d / "fixture.mp4"
        music = ROOT / M["assets"][3]["path"]
        logo = ROOT / M["assets"][4]["path"]
        # Synthetic tone only; not a generated or speech-quality test.
        ff("-f","lavfi","-i","sine=frequency=500:sample_rate=48000:duration=10",
           "-stream_loop","-1","-i",str(music),"-filter_complex_threads","1",
           "-filter_complex","[0:a]aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[voice][key];[1:a]aformat=sample_rates=48000:channel_layouts=stereo,atrim=duration=10,volume=-25dB,afade=t=out:st=9.7:d=0.3[bg];[bg][key]sidechaincompress=threshold=0.025:ratio=6:attack=20:release=250[duck];[voice][duck]amix=inputs=2:duration=first:normalize=0[out]",
           "-map","[out]","-t","10","-c:a","pcm_s16le",str(mixed))
        first = ff("-i",str(mixed),"-af","loudnorm=I=-14:TP=-1.5:LRA=7:print_format=json","-f","null","-")
        stats = json.loads(re.findall(r"\{[^{}]+\}", first.stderr, re.S)[-1])
        filt = "loudnorm=I=-14:TP=-1.5:LRA=7:linear=true:" + ":".join(
            f"{k}={stats[v]}" for k,v in [("measured_I","input_i"),("measured_TP","input_tp"),("measured_LRA","input_lra"),("measured_thresh","input_thresh"),("offset","target_offset")])
        ff("-f","lavfi","-i","color=c=gray:s=720x1280:r=24:d=10","-i",str(logo),"-i",str(mixed),
           "-filter_complex_threads","1","-filter_complex","[1:v]scale=108:-1[wm];[0:v][wm]overlay=24:100[v]",
           "-map","[v]","-map","2:a","-af",filt,"-ar","48000","-ac","2","-c:a","aac","-b:a","192k",
           "-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-r","24","-frames:v","240","-t","10","-movflags","+faststart",str(final))
        probe = json.loads(run("ffprobe","-v","error","-count_frames","-show_streams","-show_format","-of","json",str(final)).stdout)
        video = next(s for s in probe["streams"] if s["codec_type"] == "video")
        assert (video["width"],video["height"],int(video["nb_read_frames"])) == (720,1280,240)
        assert any(s["codec_type"] == "audio" for s in probe["streams"])
        assert abs(float(probe["format"]["duration"])-10) < 0.06
        result = ff("-i",str(final),"-af","loudnorm=I=-14:TP=-1.5:LRA=7:print_format=json","-f","null","-")
        actual = json.loads(re.findall(r"\{[^{}]+\}",result.stderr,re.S)[-1])
        assert abs(float(actual["input_i"])+14) <= 1 and float(actual["input_tp"]) <= -0.9, actual
        print("OFFLINE_FIXTURE_OK: 10s / 240 frames / audio / watermark / loudness", actual)
if __name__ == "__main__":
    validate_assets()
    fixture()
    print("VALIDATION ONLY — PAID HOLD — no generated video or Telegram delivery")
