"""Offline @pentatoon7 Ultra-Pro Cinema Master. Requires only FFmpeg, ffprobe and Python."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from itertools import groupby
import json
import math
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FPS, HZ = 30, 48_000
SPF = HZ // FPS
DOODH_TAG = "raw-doodh-reel-01"
LADDU_TAG = "raw-shahi-laddu-reel-01"
# Source in/out (exclusive) and pitch-preserving playback rate.
LADDU_EDITS = ((0, 9.35, 1), (0.15, 17.55, 1.06), (0.15, 17.35, 1.05),
               (0.45, 8.95, 1), (0, 9.15, 1))
# All creative events use local seconds on the paced shot.
LADDU_SFX = {
    1: ((0.05, "whoosh.mp3", -13), (5.25, "slip.mp3", -14), (7.20, "pop.mp3", -13)),
    2: ((9.90, "vine_boom.mp3", -18),),
    3: ((3.70, "whistle_up.mp3", -14), (13.50, "record_scratch.mp3", -13),
        (13.50, "vine_boom.mp3", -18)),
    4: ((4.80, "pop.mp3", -13),),
    5: ((0.15, "slap_pop.mp3", -12), (0.85, "spin_whistle.mp3", -14),
        (1.60, "whoosh.mp3", -13), (8.85, "comic_stinger.mp3", -13)),
}
LADDU_BRIDGE = round(0.18 * HZ)
LADDU_CROSSFADE = 0.18
LADDU_MASTER = "loudnorm=I=-14:TP=-1.0:LRA=11"
BRIDGE = round(0.15 * HZ)  # 7,200 samples, not rounded to a whole video frame
SIX_CARRY = 11 * SPF
PAD = 0.12
SIX_END = 279  # hard picture out at 9.300 s
# Cue keys always refer to source filenames, even when playback order changes.
IMPACTS = {5: 3.40, 13: 2.63}
DROPS = {6: 5.20, 13: 16.24}
DROP_SAMPLES = round(0.8 * HZ)
COMEDY = "bgm/cartoon_comedy_1.mp3"
ALTERNATE = "bgm/cartoon_comedy_2.mp3"
CHASE = "bgm/cartoon_chase_1.mp3"
# (Source seconds before edge trims, file, dB relative to the -16 LUFS voice).
# Start each file ahead of its transient, especially the whistles and dusty stop.
SFX = {
    2: ((0.00, "whoosh.mp3", -13),),
    3: ((3.12, "bonk.mp3", -14),),
    4: ((2.35, "pop.mp3", -13),),
    5: ((0.59, "slap_pop.mp3", -11), (1.10, "spin_whistle.mp3", -14),
        (2.06, "whistle_up.mp3", -14), (IMPACTS[5] - 0.06, "boing.mp3", -12)),
    6: ((0.40, "pop.mp3", -12), (5.15, "record_scratch.mp3", -12)),
    7: ((0.53, "whoosh.mp3", -14),),
    9: ((7.08, "whoosh.mp3", -13),),
    10: ((0.00, "whoosh.mp3", -13),),
    12: ((1.11, "whoosh.mp3", -13), (2.18, "slip.mp3", -14),
         (2.98, "vine_boom.mp3", -13)),
    13: ((0.67, "slap_pop.mp3", -11), (1.10, "spin_whistle.mp3", -14),
         (2.10, "whistle_down.mp3", -14), (IMPACTS[13] - 0.06, "boing.mp3", -13),
         (16.99, "comic_stinger.mp3", -12)),
}
POLISH = "highpass=f=80,acompressor=threshold=0.11:ratio=2:attack=12:release=160:knee=2.5"
VOICE = "loudnorm=I=-16:TP=-4:LRA=11"
MASTER = "loudnorm=I=-14:TP=-1.5:LRA=11"
# Leave a small margin for AAC intersample peaks without changing the mix gain.
AAC_GUARD = "alimiter=limit=0.82:attack=5:release=50:level=0:latency=1"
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


def ordered(directory, release_tag=None):
    scenes = {}
    for path in directory.glob("scene_*.mp4"):
        match = re.fullmatch(r"scene_([0-9]+)\.mp4", path.name)
        check(match and path.is_file() and not path.is_symlink(), "Invalid scene asset")
        number = int(match[1])
        check(number not in scenes, f"Duplicate scene {number}")
        scenes[number] = path
    if release_tag == LADDU_TAG:
        check(sorted(scenes) == list(range(1, 6)) and
              all(path.name == f"scene_{n:02}.mp4" for n, path in scenes.items()),
              "Expected exactly scene_01.mp4 through scene_05.mp4")
        return [scenes[n] for n in sorted(scenes)]
    check(sorted(scenes) == list(range(1, 14)), "Expected exactly scenes 01 through 13")
    order = sorted(scenes)
    if release_tag == DOODH_TAG:
        order[10:12] = [12, 11]
    return [scenes[n] for n in order]


@dataclass(frozen=True)
class Cut:
    path: Path
    number: int  # source file number, never the playback index
    start: int   # inclusive source frame on the 30 fps grid
    stop: int    # exclusive
    offset: int  # first output frame
    audio_samples: int

    edit: tuple | None = None  # explicit source trim for Shahi Laddu

    @property
    def frames(self):
        return self.stop - self.start

    def cue(self, source_sec, length):
        local = source_sec - self.start / FPS
        check(0 <= local <= self.frames / FPS - length,
              f"{self.path.name}: cue at {source_sec}s outside retained footage")
        return local

    def sample_at(self, source_sec, length=0):
        if self.edit:
            # Laddu timestamps are on the trimmed, speed-adjusted clip, not source media.
            check(0 <= source_sec <= self.frames / FPS - length + 1/FPS,
                  f'{self.path.name}: local cue {source_sec}s exceeds shot')
            return self.offset * SPF + round(source_sec * HZ)
        return self.offset * SPF + round(self.cue(source_sec, length) * HZ)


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


def plan(directory, release_tag=None):
    cuts = []
    offset = 0
    elapsed = 0.0
    for path in ordered(directory, release_tag):
        n = int(path.stem.split("_")[1])
        video, audio = streams(path)
        duration = float(video["duration"])
        sound = float(audio["duration"])
        check(abs(sound - duration) < 0.15 and abs(float(audio["start_time"])
              - float(video["start_time"])) < 1 / FPS, f"{path.name}: source A/V mismatch")
        if release_tag == LADDU_TAG:
            edit = LADDU_EDITS[n-1]
            begin, end, rate = edit
            check(min(duration, sound) >= end, f"{path.name} too short for {end}s trim")
            elapsed += (end - begin) / rate
            # Round cumulative boundaries once to keep total error below half a frame.
            stop = round(elapsed * FPS)
            cuts.append(Cut(path, n, 0, stop-offset, offset, round(sound*HZ), edit))
            print(f"{path.name} {begin:.2f}–{end:.2f} at {rate}x -> {offset/FPS:.3f}s")
            offset = stop
            continue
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
            # Round the reserved picture handle up, never the audio crossfade.
            first -= math.ceil((SIX_CARRY + BRIDGE) / SPF)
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
    # Relative to the picture cut, in samples. Bias toward outgoing audio on
    # lines that reach the edge. A positive start is the longer 06 L-cut.
    if number == 6:
        return SIX_CARRY
    if number in (4, 8, 10, 11):
        return -SPF
    return (-3 if number % 2 else -2) * SPF


def voice_filter(cut, left, right):
    """Give each overlap its own handles. Every join removes exactly what it added."""
    begin, end = cut.start * SPF + left, cut.stop * SPF + right
    lo, hi = max(0, begin), min(cut.audio_samples, end)
    check(hi > lo, f"{cut.path.name}: empty audio")
    source = (f"{STEREO},atrim=start_sample={lo}:end_sample={hi},"
              f"asetpts=PTS-STARTPTS,{POLISH}")
    levels = stats(ff("-i", cut.path, "-vn", "-af",
                      f"{source},{VOICE}:print_format=json", "-f", "null", "-"))
    # Where a file has no more room tone, de-click its real edge before padding
    # just the missing handle. Never shift the voice relative to the picture.
    return (f"{source},{second_pass(VOICE, levels)},asetpts=N/SR/TB,"
            f"afade=t=in:ns=192,afade=t=out:ss={hi-lo-240}:ns=240,"
            f"adelay={lo-begin}S:all=1,apad=whole_len={end-begin},"
            f"atrim=end_sample={end-begin},asetpts=N/SR/TB")


def inputs(cuts):
    return [arg for cut in cuts for arg in ("-threads", "1", "-i", cut.path)]


def audio_assets(laddu=False):
    """Decode every mandatory asset, including on a dry run. No silent substitutes."""
    tracks = json.loads((ROOT / "bgm_manifest.json").read_text())["tracks"]
    names = (COMEDY, CHASE) if laddu else (COMEDY, ALTERNATE, CHASE)
    music = {name: pinned(name, tracks) for name in names}
    for name, path in music.items():
        try:
            ff("-i", path, "-map", "0:a:0", "-f", "null", "-")
        except RuntimeError as exc:
            raise ValueError(f"Cannot decode BGM {name}: {exc}") from exc

    effects = {}
    sheet = LADDU_SFX if laddu else SFX
    for name in sorted({name for rows in sheet.values() for _, name, _ in rows}):
        path = ROOT / "assets" / "sfx" / name
        check(path.is_file() and not path.is_symlink(), f"Missing required SFX: assets/sfx/{name}")
        try:
            # Measure before delaying. An absolute volume cut would leave a boom
            # much louder than a pop. Pad only the meter input for short files.
            log = ff("-i", path, "-map", "0:a:0", "-af",
                     f"{STEREO},apad=whole_dur=0.5,{VOICE}:print_format=json", "-f", "null", "-")
            effects[name] = path, float(stats(log)["input_i"])
        except (RuntimeError, ValueError) as exc:
            raise ValueError(f"Cannot measure SFX assets/sfx/{name}: {exc}") from exc
        print(f"Verified assets/sfx/{name}")
    return music, effects


def music_for(cut):
    if cut.number in (10, 12):  # sprint and run-in, before the stationary confrontation
        return CHASE
    if cut.number in (7, 8, 9):
        return ALTERNATE
    return COMEDY


def music_spans(cuts):
    if cuts[0].edit:
        switch = round(5.30 * HZ)
        last = cuts[-1].offset * SPF
        yield CHASE, 0, switch
        yield COMEDY, switch, last - switch
        yield CHASE, last + round(1.20 * HZ), round((9.15 - 1.20) * HZ)
        return
    # Crossfade only when the score changes, never restart on every dialogue cut.
    for name, group in groupby(cuts, key=music_for):
        shots = list(group)
        yield name, shots[0].offset * SPF, sum(c.frames for c in shots) * SPF


def effect_cues(cuts):
    for cut in cuts:
        for seconds, name, relative_db in (LADDU_SFX if cut.edit else SFX).get(cut.number, ()):
            yield cut.sample_at(seconds), name, relative_db


def laddu_voice(cut, left, right):
    begin, end, rate = cut.edit
    # Independent handles keep sync. Scene 04 audio ends by 9.04, before the pop.
    # Scene 05 starts at source zero, so pad its missing pre-roll only.
    desired_lo = round(begin * HZ + left * rate)
    desired_hi = round(end * HZ + right * rate)
    lo = max(0, desired_lo)
    hi = min(cut.audio_samples, desired_hi)
    check(hi > lo, f'{cut.path.name}: empty handled audio')
    pad = max(0, round(-desired_lo / rate))
    size = cut.frames * SPF - left + right
    source = (f"{STEREO},atrim=start_sample={lo}:end_sample={hi},asetpts=N/SR/TB,"
              f"atempo={rate},{POLISH}")
    levels = stats(ff("-i", cut.path, "-vn", "-af",
                      f"{source},{VOICE}:print_format=json", "-f", "null", "-"))
    return (f"{source},{second_pass(VOICE, levels)},adelay={pad}S:all=1,"
            f"apad=whole_len={size},atrim=end_sample={size},asetpts=N/SR/TB")


def ambience():
    for path in sorted((ROOT / "assets/ambience").glob("*")):
        if (path.is_file() and not path.is_symlink() and
                path.suffix.lower() in {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus"}):
            try:
                ff("-i", path, "-map", "0:a:0", "-f", "null", "-")
                return path
            except RuntimeError:
                print(f"Skipping unreadable ambience {path.name}")
    print("No usable ambience, skipping optional bed")


def mix(cuts, music, effects, samples, work):
    graph = []
    current = "a0"
    laddu = bool(cuts[0].edit)
    bridge = LADDU_BRIDGE if laddu else BRIDGE
    joins = [-bridge // 2 if laddu else bridge_start(c.number) for c in cuts[:-1]]
    voice = laddu_voice if laddu else voice_filter
    for i, cut in enumerate(cuts):
        left = joins[i - 1] if i else 0
        right = joins[i] + bridge if i < len(joins) else 0
        graph.append(f"[{i}:a]{voice(cut, left, right)}[a{i}]")
        if i:
            graph.append(f"[{current}][a{i}]acrossfade=ns={bridge}:c1=qsin:c2=qsin[j{i}]")
            current = f"j{i}"

    args = inputs(cuts)
    spans = list(music_spans(cuts))
    bed = "b0"
    for i, (name, start, length) in enumerate(spans):
        if laddu:
            args.extend(["-stream_loop", "-1", "-i", music[name]])
            graph.append(f"[{len(cuts)+i}:a]{STEREO},atrim=end_sample={length},asetpts=N/SR/TB,"
                         f"afade=t=in:d=0.03,afade=t=out:st={length/HZ-0.03}:d=0.03,"
                         f"adelay={start}S:all=1[b{i}]")
            continue
        # 150 ms handles on each side keep the music change centred on the cut.
        # Read at the reel playhead so a returning track doesn't repeat its intro.
        lo = start - (BRIDGE if i else 0)
        # Keep the final handle too, so the detector can drain its last buffer.
        hi = start + length + BRIDGE
        args.extend(["-stream_loop", "-1", "-i", music[name]])
        graph.append(f"[{len(cuts)+i}:a]{STEREO},atrim=start_sample={lo}:end_sample={hi},"
                     f"asetpts=N/SR/TB[b{i}]")
        if i:
            graph.append(f"[{bed}][b{i}]acrossfade=ns={2*BRIDGE}:c1=qsin:c2=qsin[score{i}]")
            bed = f"score{i}"

    if laddu:
        # Overlap score regions by 180 ms with equal-power ramps rather than
        # cutting between independently faded tracks at the same instant.
        switch_1 = spans[0][2] / HZ
        switch_2 = spans[2][1] / HZ
        graph.append(f'[b0]afade=t=out:st={switch_1-0.09:.6f}:d=0.18[score0]')
        graph.append(f'[b1]afade=t=in:st={switch_1-0.09:.6f}:d=0.18,'
                     f'afade=t=out:st={switch_2-0.09:.6f}:d=0.18[score1]')
        graph.append(f'[b2]afade=t=in:st={switch_2-0.09:.6f}:d=0.18[score2]')
        graph.append(f'[score0][score1][score2]amix=inputs=3:normalize=0:'
                     f'duration=longest,atrim=end_sample={samples}[score]')
        bed = 'score'
    # Half dry / half compressed bounds the bed near -26 dB under dialogue.
    # It returns to -20 dB in pauses. Only dialogue drives the detector.
    graph += [
        # Feed full frame-sized blocks so a short resampler tail cannot end the key early.
        f"[{current}]asetnsamples=n={SPF}:p=0,asplit=2[voice][detector]",
        f"[detector]apad=pad_len={BRIDGE}[key]",
        f"[{bed}]volume=-20dB[bed]",
        "[bed][key]sidechaincompress=threshold=0.012:ratio=6:attack=8:release=320:mix=0.5,"
        f"atrim=end_sample={samples}[duck]",
    ]
    gates = []
    for cut in cuts:
        if laddu:
            if cut.number == 3:
                start = cut.sample_at(13.40, 0.90)
                stop = cut.sample_at(14.30)
                gates.append(f"clip(max({start}-n,n-{stop-1})/1920,0,1)")
                print(f'Scene 03 bgm_freeze_drop {start/HZ:.3f}s for 0.900s')
            continue
        if cut.number in DROPS:
            start = cut.sample_at(DROPS[cut.number], DROP_SAMPLES / HZ)
            # Exactly 38,400 muted samples. The 40 ms ramps sit outside the drop.
            gates.append(f"clip(max({start}-n,n-{start+DROP_SAMPLES-1})/1920,0,1)")
            print(f"Scene {cut.number:02} bgm_freeze_drop {start/HZ:.3f}s for 0.8s")
    gate_expr = '*'.join(gates) if gates else '1'
    graph.append(f"[duck]aeval=exprs='val(ch)*{gate_expr}':c=same,"
                 f"afade=t=in:d=0.12,afade=t=out:st={samples/HZ-0.4}:d=0.4[music]")

    layers = ["[voice]", "[music]"]
    for i, (start, name, relative_db) in enumerate(effect_cues(cuts)):
        path, measured = effects[name]
        gain = -16 + relative_db - measured
        args.extend(["-i", path])
        label = f"[fx{i}]"
        graph.append(f"[{len(cuts)+len(spans)+i}:a]{STEREO},asetpts=N/SR/TB,"
                     f"volume={gain:.2f}dB,adelay={start}S:all=1{label}")
        layers.append(label)
    if laddu:
        path = ambience()
        if path:
            args.extend(["-stream_loop", "-1", "-i", path])
            graph.append(f"[{len(cuts)+len(spans)+len(layers)-2}:a]{STEREO},"
                         f"atrim=end_sample={samples},volume=-34dB[ambient]")
            layers.append("[ambient]")
    # Avoid amix's default level reduction. The voice timeline sets the exact end.
    fade = f",afade=t=out:st={samples/HZ-0.20}:d=0.20" if laddu else ""
    graph.append(f"{''.join(layers)}amix=inputs={len(layers)}:duration=first:normalize=0{fade}[mix]")
    wav = work / "mix.wav"
    ff(*args, "-filter_complex", ";".join(graph), "-map", "[mix]",
       "-c:a", "pcm_f32le", "-ar", str(HZ), wav)
    target = LADDU_MASTER if laddu else MASTER
    measured = stats(ff("-i", wav, "-af", f"{target}:print_format=json", "-f", "null", "-"))
    return wav, second_pass(target, measured)


def laddu_picture(cut):
    begin, end, rate = cut.edit
    chain = (f"trim=start={begin}:end={end},settb=AVTB,setpts=(PTS-STARTPTS)/{rate},"
             f"fps={FPS},tpad=stop_mode=clone:stop_duration=0.15,trim=end_frame={cut.frames},"
             "scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos,"
             "pad=1080:1920:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
             "eq=contrast=1.04:saturation=1.08,unsharp=5:5:0.5")
    if cut.number in (3, 4):
        start, stop, amount = (13.50, 15.00, 0.10) if cut.number == 3 else (4.80, 6.20, 0.08)
        zoom = f"1+{amount}*pow(sin(PI*clip((t-{start})/{stop-start:.3f},0,1)),2)"
        chain += (f",scale=w='2*floor(540*({zoom}))':h='2*floor(960*({zoom}))':"
                  "eval=frame:flags=lanczos,crop=1080:1920,setsar=1")
    elif cut.number == 5:
        decay = "between(t,0.15,0.55)*(0.55-t)/0.4"
        chain += (",pad=1096:1936:8:8,fillborders=left=8:right=8:top=8:bottom=8:mode=mirror,"
                  f"crop=1080:1920:x='8+5*{decay}*sin(61*(t-0.15))':"
                  f"y='8+7*{decay}*cos(73*(t-0.15))':exact=1")
    return chain


def picture(cut):
    if cut.edit:
        return laddu_picture(cut)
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
    # Scale the full transparent studio PNG. Only its own alpha covers the picture.
    graph += [
        f"{joined}concat=n={count}:v=1:a=0,setpts=N/({FPS}*TB)[edit]",
        f"[{count}:v]format=rgba,scale=216:-2:flags=lanczos,format=rgba[logo]",
        "[edit][logo]overlay=x=W-w-18:y=H-h-18:eof_action=repeat:alpha=straight,format=yuv420p[video]",
        f"[{count+1}:a]{audio_filter},{AAC_GUARD},atrim=end_sample={samples},asetpts=N/SR/TB[audio]",
    ]
    ff(*inputs(cuts), "-i", logo, "-i", wav, "-filter_complex_threads", "3",
       "-filter_complex", ";".join(graph), "-map", "[video]", "-map", "[audio]",
       "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
       "-r", str(FPS), "-c:a", "aac", "-ar", str(HZ), "-b:a", "256k",
       "-movflags", "+faststart", "-metadata", "artist=@pentatoon7", output)


def verify(output, frames, peak_limit=-1.5):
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
    check(abs(float(levels["input_i"]) + 14) <= 0.6 and float(levels["input_tp"]) <= peak_limit,
          "Check decoded master loudness or peak before delivery")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", required=True, type=Path)
    parser.add_argument("--reel-id", default="doodh_ka_badla_01")
    parser.add_argument("--release-tag", default=DOODH_TAG)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    check(re.fullmatch("[a-z0-9_]{1,64}", args.reel_id), "Invalid reel_id")
    logo = pinned("assets/logo.png", [json.loads((ROOT / "logo_manifest.json").read_text())["logo"]])
    laddu = args.release_tag == LADDU_TAG
    music, effects = audio_assets(laddu)
    cuts = plan(args.input_dir.resolve(), args.release_tag)
    frames = sum(c.frames for c in cuts)
    for name, start, length in music_spans(cuts):
        print(f"BGM {name} {start/HZ:.3f}–{(start+length)/HZ:.3f}s")
    for start, name, relative_db in effect_cues(cuts):
        print(f"SFX {name} at {start/HZ:.3f}s, {relative_db} dB relative to voice")
    bridge = LADDU_BRIDGE if laddu else BRIDGE
    print(f"Plan: {frames} frames, {frames/FPS:.3f}s, {len(cuts)-1} bridges at {bridge/HZ:.3f}s")
    if args.dry_run:
        return
    output = ROOT / "build" / "flow" / f"{args.reel_id}.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as folder:
        work = Path(folder)
        wav, audio_filter = mix(cuts, music, effects, frames * SPF, work)
        candidate = work / output.name
        render(cuts, logo, wav, audio_filter, frames * SPF, candidate)
        verify(candidate, frames, -1.0 if laddu else -1.5)
        candidate.replace(output)
    print(f"PASS {output.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
