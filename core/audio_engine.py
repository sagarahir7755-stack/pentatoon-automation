"""ElevenLabs voices, measured edge-trimmed speech, explicit SFX and music."""
from __future__ import annotations
import os
import re
import time
from pathlib import Path
from core.studio_common import ROOT,HZ,require,number,read_json,save_json,input_hash,file_hash,ff,duration,StudioError
from core.seedance_client import request
from core.voice_registry import resolve_voice,shared_voice_allowed

EMOTIONS=read_json(ROOT/'config/emotion_presets.json')
ENGLISH_NARRATORS={'eric','roger','brian','charlie','liam','george','adam','chris','harry','will','jessica','sarah','laura','lily','rachel','bill','daniel','callum'}


def voice_settings(scene):
    emotion=scene.get('emotion','normal')
    require(emotion in EMOTIONS['presets'],'Unknown emotion preset')
    override=scene.get('voice_override',{})
    require(isinstance(override,dict) and override.keys() <= EMOTIONS['defaults'].keys(),'Invalid voice_override')
    settings={**EMOTIONS['defaults'],**EMOTIONS['presets'][emotion],**override}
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
            require(vid in catalog,f'Configured voice unavailable on account: voices.{key}.voice_id')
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
    tail=start.replace('start_silence=0.015','start_silence=0.040')
    ff('-i',source,'-vn','-af',f'aresample={HZ},aformat=channel_layouts=mono,{start},areverse,{tail},areverse,asetpts=N/SR/TB',
       '-c:a','pcm_s16le','-ar',HZ,'-ac',1,dest)
    active=duration(dest)
    require(active>.08,'No usable speech after edge trim')
    return active


class AudioEngine:
    def __init__(self,cache,registry,fixture=False):
        self.cache=cache;self.registry=registry;self.fixture=fixture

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
        active=trim_speech(source,clean)
        save_json(folder/'speech_measurement.json',{'active_speech_sec':active,'raw_sha256':file_hash(source),
                                                   'clean_sha256':file_hash(clean),'opening_lead_sec':.15})
        return clean,active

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
                self.synthesize('sound-generation',{'text':cue['sfx_prompt'],'duration_seconds':length,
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
