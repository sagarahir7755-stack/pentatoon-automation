"""ElevenLabs voices, measured edge-trimmed speech, explicit SFX and music."""
from __future__ import annotations
import os
import re
import time
import math
import tempfile
from pathlib import Path
from core.studio_common import ROOT,HZ,require,number,read_json,save_json,input_hash,file_hash,ff,duration,StudioError
from core.seedance_client import request
from core.voice_registry import resolve_voice,shared_voice_allowed
from core.cache_manager import SFXCache
import shutil

EMOTIONS=read_json(ROOT/'config/emotion_presets.json')
ENGLISH_NARRATORS={'eric','roger','brian','charlie','liam','george','adam','chris','harry','will','jessica','sarah','laura','lily','rachel','bill','daniel','callum'}


def voice_settings(scene):
    emotion=scene.get('emotion','normal')
    require(emotion in EMOTIONS['presets'],'Unknown emotion preset')
    override=scene.get('voice_override',{})
    require(isinstance(override,dict) and override.keys() <= EMOTIONS['defaults'].keys(),'Invalid voice_override')
    numeric={k:v for k,v in EMOTIONS['presets'][emotion].items() if k in EMOTIONS['defaults']}
    settings={**EMOTIONS['defaults'],**numeric,**override}
    require(all(number(settings[k],0,1) for k in ('stability','similarity_boost','style')) and
            type(settings['use_speaker_boost']) is bool,'Invalid voice setting values')
    return settings


def voice_quality_gate(scenes,registry,mode='full_paid',allow_auto_voices=False,live=None):
    missing=[]; chosen={}; ids={}
    catalog={v['voice_id']:v for v in live or []}
    for key in sorted({s['speaker'] for s in scenes if s.get('speaker')}):
        row=resolve_voice(registry,key)
        vid=row.get('voice_id','')
        require(re.fullmatch(r'[A-Za-z0-9]{20}',vid) is not None,f'config/voices.json: voices.{key}.voice_id missing')
        peers=ids.get(vid,[])
        require(not peers or shared_voice_allowed(registry,[*peers,key],vid),
                'Shared voice IDs require explicit approved Hindi profiles')
        ids.setdefault(vid,[]).append(key)
        approved=row.get('voice_lock')=='manual' or row.get('approved_for_hindi') is True
        if mode=='full_paid' and not allow_auto_voices and not approved:
            missing.append(f'voices.{key}.voice_lock / voices.{key}.voice_id ({row.get("voice_name","unknown")} [auto])')
        if live is not None:
            require(vid in catalog,
                    f'Configured voice unavailable on account: voices.{key}.voice_id={vid}')
            voice=catalog[vid]; disable=(voice.get('sharing') or {}).get('disable_at_unix')
            require(not voice.get('is_legacy') and not voice.get('is_retired') and
                    (disable is None or float(disable)>time.time()),f'Retired voice: voices.{key}.voice_id')
            require(((voice.get('fine_tuning') or {}).get('state') or {}).get('eleven_multilingual_v2')!='failed', 'Voice model tuning unavailable')
            if mode=='full_paid' and not allow_auto_voices and not approved and voice.get('name','').lower() in ENGLISH_NARRATORS:
                if not any(f'voices.{key}.' in item for item in missing): missing.append(f'voices.{key}.voice_lock / voices.{key}.voice_id')
        chosen[key]={**row,'voice_id':vid}
    require(not missing,'Unapproved automatic voices; lock approved Hindi/Indian voices in config/voices.json: '+ '; '.join(missing))
    return chosen


def list_voices(dest):
    """Exactly one GET /v1/voices, no voice additions, previews, TTS or video calls."""
    result=request('GET','https://api.elevenlabs.io/v1/voices',headers={'xi-api-key':os.environ['ELEVENLABS_API_KEY']})
    require(isinstance(result,dict) and isinstance(result.get('voices'),list),'Invalid voice catalog')
    rows=[]
    for v in result['voices']:
        sharing=v.get('sharing') or {}
        row={k:v.get(k) for k in ('voice_id','name','category','labels','verified_languages','is_legacy','is_retired')}
        row['retirement']={'disable_at_unix':sharing.get('disable_at_unix'),'notice_period':sharing.get('notice_period')}
        row['fine_tuning']=v.get('fine_tuning',{})
        # Plain JSON fields only; no arbitrary headers, sample URLs or account metadata.
        rows.append(row)
        print(__import__('json').dumps({k:row[k] for k in ('voice_id','name','category','labels','retirement')},ensure_ascii=False),flush=True)
    save_json(dest,{'voices':rows})
    return result['voices']


def trim_speech(source,dest):
    """Trim both edges only; keep internal pauses and consonant attacks/tails."""
    start='silenceremove=start_periods=1:start_duration=0.012:start_threshold=-52dB:start_silence=0.015:detection=rms:window=0.010'
    # silenceremove consumes the 12ms confirmation window from start_silence;
    # retain 72ms here so the decoded trailing breath is a full 60ms.
    tail=start.replace('start_silence=0.015','start_silence=0.072')
    ff('-i',source,'-vn','-af',f'aresample={HZ},aformat=channel_layouts=mono,{start},areverse,{tail},areverse,asetpts=N/SR/TB',
       '-c:a','pcm_s16le','-ar',HZ,'-ac',1,dest)
    active=duration(dest)
    require(active>.08,'No usable speech after edge trim')
    return active


def normalize_dialogue(source,dest):
    """Match short dialogue to -16 LUFS without exposing a partial destination."""
    from core.ffmpeg_master import loudness
    dest=Path(dest)
    require(dest.suffix.lower() in ('.mp3','.wav'),'Unsupported dialogue output format')
    dest.parent.mkdir(parents=True,exist_ok=True)
    samples=round(duration(source)*HZ)
    lock=f'aresample={HZ},aformat=channel_layouts=mono,apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB'
    codec=['-c:a','libmp3lame','-ar','44100','-ac','1'] if dest.suffix.lower()=='.mp3' else ['-c:a','pcm_s16le','-ar',str(HZ),'-ac','1']
    fallback='loudnorm=I=-16:TP=-1.5:LRA=11'
    filters=[]
    try:
        measured=loudness(source,target=-16)
        require(all(math.isfinite(float(measured[k])) for k in ('input_i','input_tp','input_lra','input_thresh','target_offset')),'Nonfinite dialogue measurements')
        filters.append(('two-pass',('loudnorm=I=-16:TP=-1.0:LRA=7:linear=true:measured_I={input_i}:measured_TP={input_tp}:'
                     'measured_LRA={input_lra}:measured_thresh={input_thresh}:offset={target_offset}').format(**measured)))
    except (StudioError,ValueError,KeyError) as exc:
        print(f'Dialogue two-pass analysis failed; using single-pass: {str(exc)[-1800:]}',flush=True)
    filters.extend([('single-pass',fallback),
                    ('compressed single-pass','acompressor=threshold=-20dB:ratio=8:attack=0.1:release=120,'+fallback),
                    ('short-peak recovery','acompressor=threshold=-35dB:ratio=20:attack=0.01:release=10,'+fallback)])
    best=None
    with tempfile.TemporaryDirectory(prefix='.dialogue-',dir=dest.parent) as scratch:
        def attempt(label,graph):
            nonlocal best
            temporary=Path(scratch)/f'trial_{len(list(Path(scratch).iterdir()))}{dest.suffix}'
            try:
                ff('-i',source,'-vn','-af',graph+','+lock,*codec,temporary)
                after=loudness(temporary,target=-16)
                level,peak=float(after['input_i']),float(after['input_tp'])
                score=abs(level+16)+4*max(0.,peak+1.)
                if best is None or score<best[0]:best=(score,temporary,after,graph)
                if -17<=level<=-15:
                    os.replace(temporary,dest)
                    return after
                print(f'Dialogue {label} measured {level:.2f} LUFS, {peak:.2f} dBTP; retrying target -16 LUFS',flush=True)
            except (StudioError,ValueError,KeyError) as exc:
                # studio_common.ff includes the sanitized final 1800 characters of FFmpeg stderr.
                print(f'Dialogue {label} failed; FFmpeg stderr tail: {str(exc)[-1800:]}',flush=True)
            return None

        for label,graph in filters:
            result=attempt(label,graph)
            if result is not None:return result
        if best is None:
            raise StudioError('Dialogue loudness matching failed: no decodable non-silent output')
        # Two measured, clamped boosts maximum; protect transients before encoding.
        gain=0.
        base=best[3]
        for iteration in range(2):
            gain=max(-12.,min(12.,gain+max(-6.,min(6.,-16.-float(best[2]['input_i'])))))
            graph=(base+f',volume={gain:.3f}dB,aresample=192000,'
                   'alimiter=limit=0.80:level=false:latency=true')
            result=attempt(f'limited boost {iteration+1}',graph)
            if result is not None:return result
        after=best[2]
        print(f'WARN Dialogue loudness matching failed: {float(after["input_i"]):.2f} LUFS, '
              f'{float(after["input_tp"]):.2f} dBTP (target -16 LUFS)',flush=True)
        os.replace(best[1],dest)
        return after


class AudioEngine:
    def __init__(self,cache,registry,fixture=False,sfx_cache_root=None):
        self.cache=cache;self.registry=registry;self.fixture=fixture
        self.sfx_cache_root=Path(sfx_cache_root) if sfx_cache_root is not None else ROOT/'assets/sfx_cache'

    def synthesize(self,route,body,path,music=False):
        key=input_hash([route,body,'mp3_44100_128'])
        old=self.cache.lookup(path,key)
        if old: return old['status']=='done'
        self.cache.mark(path,key,'submitting')
        try:
            ok=request('POST','https://api.elevenlabs.io/v1/'+route+'?output_format=mp3_44100_128',
                       headers={'xi-api-key':os.environ['ELEVENLABS_API_KEY'],'Accept':'audio/mpeg'},
                       payload=body,target=path,music=music)
        except StudioError as exc:
            if 'Provider refused HTTP' in str(exc): self.cache.mark(path,key,'failed')
            raise
        if ok:
            ff('-i',path,'-f','null','-')
            require(duration(path)>0,'Empty generated audio')
        self.cache.mark(path,key,'done' if ok else 'fallback')
        return bool(ok)

    def speech(self,scene,folder):
        if not scene.get('speaker'):return None,0.
        source=folder/'speech.mp3'
        if self.fixture:
            seconds=max(1.8,len(scene['tts_text'].split())/3.2)
            ff('-f','lavfi','-i',f'sine=frequency=510:sample_rate={HZ}:duration={seconds}',
               '-af','afade=t=in:d=0.01,afade=t=out:st='+str(seconds-.04)+':d=0.04','-c:a','libmp3lame',source)
        else:
            row=resolve_voice(self.registry,scene['speaker'])
            self.synthesize('text-to-speech/'+row['voice_id'],{'model_id':'eleven_multilingual_v2',
                'text':scene['tts_text'],'voice_settings':voice_settings(scene)},source)
        clean=folder/'speech_clean.wav'
        trim_speech(source,clean)
        matched=folder/'speech_matched.wav'
        match=normalize_dialogue(clean,matched)
        active=duration(matched)
        save_json(folder/'speech_measurement.json',{'active_speech_sec':active,'raw_sha256':file_hash(source),
                   'clean_sha256':file_hash(clean),'matched_sha256':file_hash(matched),'dialogue_LUFS':float(match['input_i']),
                   'trailing_breath_sec':.060,'opening_lead_sec':.15})
        return matched,active

    def cached_effect(self, body, path):
        """Reuse disk foley before considering a billable sound-generation request."""
        shared=SFXCache(self.sfx_cache_root,self.cache.root/'sfx_cache')
        stage_key=input_hash(['sound-generation',body,'mp3_44100_128'])
        old=self.cache.lookup(path,stage_key)
        if old:
            require(old['status']=='done','SFX stage must be complete')
            shared.mark(body,'done',path)
            return
        hit=shared.lookup(body)
        if hit:
            shutil.copyfile(hit,path)
            self.cache.mark(path,stage_key,'done',sfx_cache_key=shared.key(body))
            return
        shared.mark(body,'submitting')
        try:self.synthesize('sound-generation',body,path)
        except StudioError as exc:
            if 'Provider refused HTTP' in str(exc):shared.mark(body,'failed')
            raise
        shared.mark(body,'done',path)

    def effects(self,scene,folder,timing):
        effects=[]
        for i,cue in enumerate(scene.get('resolved_sfx',[])):
            at=timing.speech_end_sec+.04 if cue['at_sec']=='post_dialogue' else float(cue['at_sec'])
            length=float(cue.get('duration_sec',.5))
            require(at+length <= timing.native_trim_sec+.001, 'SFX would be clipped; declare end_tail_sec/target_duration_sec')
            path=folder/f'effect_{i}.mp3'
            if self.fixture:
                ff('-f','lavfi','-i',f'sine=frequency={1000+i*150}:sample_rate={HZ}:duration={length}',
                   '-af',f'afade=t=out:st={length-.05}:d=0.05',path)
            else:
                self.cached_effect({'text':cue['sfx_prompt'],'duration_seconds':length,
                     'model_id':'eleven_text_to_sound_v2'},path)
            effects.append(dict(path=path,at_sec=at,duration_sec=length,freeze_drop=cue.get('freeze_drop',False)))
        return effects

    def music(self,manifest,root,seconds):
        config=manifest['bgm_config'];fallback=ROOT/config.get('fallback',self.registry['fallback_bgm'])
        if self.fixture:
            out=root/'fixture_music.wav'
            ff('-f','lavfi','-i',f'sine=frequency=212:sample_rate={HZ}:duration={max(4,seconds)}','-ac',2,out)
            return out
        if config['source']=='repository':return fallback
        path=root/'music.mp3'
        body={'text':config.get('bgm_prompt',self.registry['bgm_prompt']),
              'duration_seconds':30,'loop':True,'model_id':'eleven_text_to_sound_v2'}
        return path if self.synthesize('sound-generation',body,path,music=True) else fallback
