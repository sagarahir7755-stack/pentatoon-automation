"""Offline @pentatoon7 Flow finish. Only FFmpeg, ffprobe and the Python standard library."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FPS, HZ = 30, 48_000
SPF = HZ // FPS
BRIDGE = 5  # 166.67 ms, exactly 8,000 stereo sample frames
PAD = 0.12
SIX_END = 279  # hard picture out at 9.300 s
# Source seconds, before any silence trims. The thumps coincide with the landings.
IMPACTS = {5: 3.40, 13: 2.63}
DROPS = {6: 5.20, 13: 16.24}
POLISH = "highpass=f=80,acompressor=threshold=0.11:ratio=2:attack=12:release=160:knee=2.5"
VOICE = "loudnorm=I=-16:TP=-4:LRA=11"
MASTER = "loudnorm=I=-14:TP=-1.5:LRA=11"
STEREO = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def ff(*args):
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror", "-y", *args],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
    )
    if result.returncode:
        raise RuntimeError(result.stderr[-2400:])
    return result.stderr


def streams(path):
    data = subprocess.check_output(["ffprobe", "-v", "error", "-show_streams",
                                    "-of", "json", path])
    tracks = json.loads(data)["streams"]
    video = [s for s in tracks if s["codec_type"] == "video"]
    audio = [s for s in tracks if s["codec_type"] == "audio"]
    check(len(video) == len(audio) == 1, f"{path.name}: expected one picture and one sound track")
    return video[0], audio[0]


def pinned(name, rows):
    path = ROOT / name
    pin = next((r for r in rows if r["path"] == name), None)
    check(pin and path.is_file() and not path.is_symlink()
          and hashlib.sha256(path.read_bytes()).hexdigest() == pin["sha256"],
          f"Missing or changed studio asset: {name}")
    print(f"Verified {name}")
    return path


def ordered(directory):
    scenes = {}
    for path in directory.glob("scene_*.mp4"):
        match = re.fullmatch(r"scene_([0-9]+)\.mp4", path.name)
        check(match and path.is_file() and not path.is_symlink(), "Invalid scene asset")
        number = int(match[1])
        check(number not in scenes, f"Duplicate scene {number}")
        scenes[number] = path
    check(sorted(scenes) == list(range(1, 14)), "Expected exactly scenes 01 through 13")
    return [scenes[n] for n in sorted(scenes)]


@dataclass(frozen=True)
class Cut:
    path: Path
    number: int
    start: int   # inclusive source frame on the 30 fps grid
    stop: int    # exclusive
    offset: int  # first output frame
    audio_samples: int

    @property
    def frames(self):
        return self.stop - self.start

    def cue(self, source_sec, length):
        local = source_sec - self.start / FPS
        check(0 <= local <= self.frames / FPS - length,
              f"{self.path.name}: cue at {source_sec}s outside retained footage")
        return local


def silence_edges(log, length):
    """Only intervals touching an edge qualify. Never collapse an internal pause."""
    lead, tail = 0.0, length
    start = None
    for event, value in re.findall(r"silence_(start|end):\s*([0-9.eE+-]+)", log):
        when = float(value)
        if event == "start":
            start = when
        elif start is not None:
            if start <= 0.001:
                lead = when
            if when >= length - 0.001:
                tail = start
            start = None
    return (lead, tail) if lead < tail else (0.0, length)


def plan(directory):
    cuts = []
    offset = 0
    for n, path in enumerate(ordered(directory), 1):
        video, audio = streams(path)
        duration = float(video["duration"])
        sound = float(audio["duration"])
        check(abs(sound - duration) < 0.15 and abs(float(audio["start_time"])
              - float(video["start_time"])) < 1 / FPS, f"{path.name}: source A/V mismatch")
        log = ff("-i", path, "-vn", "-af", "silencedetect=n=-42dB:d=0.15", "-f", "null", "-")
        lead, tail = silence_edges(log, sound)
        first = max(0, math.floor((lead - PAD) * FPS))
        last = min(round(duration * FPS), math.ceil((tail + PAD) * FPS))
        if n == 6:
            # The final रे ends at ~9.53s. Cut picture at 9.30, let the syllable
            # ring into the verified quiet head of 07. Do not speed up either track.
            check(duration >= 9.3 and sound >= 9.67, "Scene 06 too short for the reviewed L-cut")
            last = SIX_END
        if n == 7:
            # Reserve 11 frames for the end of the word + padding, then 5 for the fade.
            first -= 11 + BRIDGE
            check(first >= 0, "Scene 07 lacks the reviewed quiet opening for the 06 L-cut")
        check(last - first >= FPS, f"{path.name}: less than one usable second")
        cut = Cut(path, n, first, last, offset, round(sound * HZ))
        print(f"{path.name}  source {first/FPS:.3f}–{last/FPS:.3f}s  "
              f"master {offset/FPS:.3f}s  {cut.frames} frames")
        if n in IMPACTS:
            cut.cue(IMPACTS[n], 0.25)
        if n in DROPS:
            cut.cue(DROPS[n], 0.8)
        cuts.append(cut)
        offset += cut.frames
    return cuts


def stats(log):
    measured = json.loads(log[log.rindex("{"):log.rindex("}") + 1])
    check(math.isfinite(float(measured["input_i"])), "No measurable program audio")
    return measured


def second_pass(target, values):
    return (f"{target}:measured_I={values['input_i']}:measured_TP={values['input_tp']}"
            f":measured_LRA={values['input_lra']}:measured_thresh={values['input_thresh']}"
            f":offset={values['target_offset']}:linear=true,{STEREO}")


def bridge_start(number):
    # Relative to the picture cut, in frames. Bias toward outgoing audio on
    # lines that reach the edge. A positive start is the longer 06 L-cut.
    if number == 6:
        return 11
    if number in (8, 11):
        return -1
    return -3 if number % 2 else -2


def voice_filter(cut):
    """Give each overlap its own handles. Every join removes exactly what it added."""
    n = cut.number
    left = bridge_start(n - 1) if n > 1 else 0
    right = bridge_start(n) + BRIDGE if n < 13 else 0
    begin, end = (cut.start + left) * SPF, (cut.stop + right) * SPF
    lo, hi = max(0, begin), min(cut.audio_samples, end)
    check(hi > lo, f"{cut.path.name}: empty audio")
    source = (f"{STEREO},atrim=start_sample={lo}:end_sample={hi},"
              f"asetpts=PTS-STARTPTS,{POLISH}")
    levels = stats(ff("-i", cut.path, "-vn", "-af",
                      f"{source},{VOICE}:print_format=json", "-f", "null", "-"))
    # Where a file has no more room tone, de-click its real edge before padding
    # just the missing handle. Never shift the voice relative to the picture.
    return (f"{source},{second_pass(VOICE, levels)},"
            f"afade=t=in:ns=192,afade=t=out:ss={hi-lo-240}:ns=240,"
            f"adelay={lo-begin}S:all=1,apad=whole_len={end-begin},"
            f"atrim=end_sample={end-begin},asetpts=N/SR/TB")


def inputs(cuts):
    return [arg for cut in cuts for arg in ("-threads", "1", "-i", cut.path)]


def mix(cuts, music, samples, work):
    graph = []
    current = "a0"
    for i, cut in enumerate(cuts):
        graph.append(f"[{i}:a]{voice_filter(cut)}[a{i}]")
        if i:
            graph.append(f"[{current}][a{i}]acrossfade=ns={BRIDGE*SPF}:c1=qsin:c2=qsin[j{i}]")
            current = f"j{i}"
    # Half dry / half compressed bounds music attenuation at ~-26 dB.
    # In dialogue gaps it gently returns to -20 dB. Only the music is frozen.
    graph += [
        f"[{current}]asplit=2[voice][key]",
        f"[{len(cuts)}:a]{STEREO},atrim=end_sample={samples},asetpts=N/SR/TB,volume=-20dB[bed]",
        "[bed][key]sidechaincompress=threshold=0.012:ratio=6:attack=8:release=320:mix=0.5[duck]",
    ]
    gates = []
    for cut in cuts:
        if cut.number in DROPS:
            t = cut.offset / FPS + cut.cue(DROPS[cut.number], 0.8)
            print(f"Scene {cut.number:02} music mute {t:.3f}–{t+0.8:.3f}s")
            # Sample-accurate 800 ms zero with 40 ms ramps OUTSIDE the window.
            gates.append(f"clip(max({t:.8f}-t,t-{t+0.8:.8f})/0.04,0,1)")
    graph += [
        f"[duck]aeval=exprs='val(ch)*{'*'.join(gates)}':c=same,"
        f"afade=t=in:d=0.12,afade=t=out:st={samples/HZ-0.4}:d=0.4[music]",
        "[voice][music]amix=inputs=2:duration=first:normalize=0[mix]",
    ]
    wav = work / "mix.wav"
    ff(*inputs(cuts), "-stream_loop", "-1", "-i", music, "-filter_complex", ";".join(graph),
       "-map", "[mix]", "-c:a", "pcm_f32le", "-ar", str(HZ), wav)
    measured = stats(ff("-i", wav, "-af", f"{MASTER}:print_format=json", "-f", "null", "-"))
    return wav, second_pass(MASTER, measured)


def picture(cut):
    chain = (f"fps={FPS},trim=start_frame={cut.start}:end_frame={cut.stop},setpts=PTS-STARTPTS,"
             "scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,"
             "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
             "eq=saturation=1.035:contrast=1.012,unsharp=5:5:0.28:3:3:0")
    if cut.number in IMPACTS:
        t = cut.cue(IMPACTS[cut.number], 0.25)
        # Move up to six pixels over mirrored margins, with no punch-in or black edges.
        print(f"Scene {cut.number:02} impact_shake {cut.offset/FPS+t:.3f}s for 0.25s")
        phase = f"(t-{t:.8f})"
        decay = f"between({phase},0,0.25)*(1-{phase}/0.25)"
        chain += (",pad=1096:1936:8:8,fillborders=left=8:right=8:top=8:bottom=8:mode=mirror,"
                  f"crop=1080:1920:x='8+4*{decay}*sin(61*{phase})':"
                  f"y='8+6*{decay}*cos(73*{phase})':exact=1")
    return chain


def render(cuts, logo, wav, audio_filter, samples, output):
    count = len(cuts)
    graph = [f"[{i}:v]{picture(c)}[v{i}]" for i, c in enumerate(cuts)]
    joined = "".join(f"[v{i}]" for i in range(count))
    # Several sources carry TWO stars, some right up to the raster edge.
    # Put a solid rounded charcoal backing under the transparent PNG, then
    # remove only the PNG's outer transparent margin and inset the mark 18px.
    graph += [
        f"{joined}concat=n={count}:v=1:a=0,setpts=N/({FPS}*TB)[edit]",
        "color=c=black:s=240x240:r=30:d=0.04,format=yuva420p,"
        "geq=lum='38-9*Y/H':cb=131:cr=128:a='255*clip(49-hypot(max(48-X,0),max(48-Y,0)),0,1)'[plate]",
        "[edit][plate]overlay=x=W-w:y=H-h:eof_action=repeat[backed]",
        f"[{count}:v]crop=3712:3712,scale=204:204:flags=lanczos,format=yuva420p[logo]",
        "[backed][logo]overlay=x=W-w-18:y=H-h-18:eof_action=repeat,format=yuv420p[video]",
        f"[{count+1}:a]{audio_filter},atrim=end_sample={samples},asetpts=N/SR/TB[audio]",
    ]
    ff(*inputs(cuts), "-i", logo, "-i", wav, "-filter_complex_threads", "3",
       "-filter_complex", ";".join(graph), "-map", "[video]", "-map", "[audio]",
       "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
       "-r", str(FPS), "-c:a", "aac", "-ar", str(HZ), "-b:a", "256k",
       "-movflags", "+faststart", "-metadata", "artist=@pentatoon7", output)


def verify(output, frames):
    v, a = streams(output)
    check((v["codec_name"], v["width"], v["height"], v["pix_fmt"], v["avg_frame_rate"])
          == ("h264", 1080, 1920, "yuv420p", "30/1"), "Wrong video format")
    check(int(v["nb_frames"]) == frames and abs(float(a["duration"]) - frames/FPS) < 1/FPS,
          "Master length or A/V sync mismatch")
    check((a["codec_name"], a["channels"], int(a["sample_rate"])) == ("aac", 2, HZ),
          "Wrong audio format")
    levels = stats(ff("-i", output, "-af", f"{MASTER}:print_format=json", "-f", "null", "-"))
    print(f"Master {frames} frames, {frames/FPS:.3f}s, {levels['input_i']} LUFS, "
          f"{levels['input_tp']} dBTP")
    check(abs(float(levels["input_i"]) + 14) <= 0.6 and float(levels["input_tp"]) <= -1.0,
          "Check decoded master loudness or peak before delivery")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--reel-id", default="doodh_ka_badla_01")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    check(re.fullmatch("[a-z0-9_]{1,64}", args.reel_id), "Invalid reel_id")
    logo = pinned("assets/logo.png", [json.loads((ROOT / "logo_manifest.json").read_text())["logo"]])
    music = pinned("bgm/cartoon_comedy_1.mp3", json.loads((ROOT / "bgm_manifest.json").read_text())["tracks"])
    cuts = plan(args.input_dir.resolve())
    frames = sum(c.frames for c in cuts)
    print(f"Plan: {frames} frames, {frames/FPS:.3f}s, 12 audio bridges, native foley only")
    if args.dry_run:
        return
    output = ROOT / "build" / "flow" / f"{args.reel_id}.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)
        wav, audio_filter = mix(cuts, music, frames * SPF, work)
        candidate = work / output.name
        render(cuts, logo, wav, audio_filter, frames * SPF, candidate)
        verify(candidate, frames)
        candidate.replace(output)
    print(f"PASS {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
