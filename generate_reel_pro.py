"""New Reel 17+ runner. Requires a committed, user-approved story manifest."""
import json
import os
import re
import sys
from pathlib import Path
from asset_catalog import ROOT, CHARACTERS, BACKGROUNDS, WATERMARK, validate_catalog
import generate_reel_pro_engine as cin
import reel_17_retention as retention
import reel_17_polish as polish
import reel_16_speed as speed
import telegram_delivery_v21 as delivery
import pentatoon_v2_extensions as ext
PACKED={}

STORY=None
SUBMITTED=set()
ORIGINAL_GENERATE=cin.generate
EMPTY='Empty village background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.'


def plan(path):
    global STORY
    p=Path(path).resolve()
    cin.require(p.is_relative_to(ROOT/'reels') and p.is_file(),'Committed story manifest required')
    m=json.loads(p.read_text(encoding='utf-8'))
    cin.require(m['reel']>=17 and m['revision']>=1 and m['status']=='approved_story_pending_paid_confirmation','Approved Reel 17+ only')
    cin.require(m['production_hold']['active'] is False and m['production_hold']['authorization']==f"new_reel{m['reel']}_r{m['revision']}_manual_only",'Manual story authorization required')
    validate_catalog()
    cast=m['cast']; bg=ROOT/m['background']
    cin.require(len(CHARACTERS)==33 and len(cast)==len(set(cast)) and set(cast)<=set(CHARACTERS),'Roster lock')
    cin.require(bg in BACKGROUNDS and m['watermark']=='assets/logo.png' and m['model']==cin.MODEL and m['fps']==24 and m['resolution']=='720p' and m['aspect_ratio']=='9:16' and m['native_dimensions']==[720,1280] and m['final_dimensions']==[1080,1920],'Format/asset lock')
    gain=m['bgm']['base_gain_db']
    cin.require(m['bgm']['path'] in ext.TRACKS and m['bgm']['speed']==1 and (-26<=gain<=-24 if m['reel']>=18 else -19<=gain<=-18),'BGM lock')
    expected={f'characters/{x}.png' for x in cast}|{m['background'],m['watermark'],m['bgm']['path']}
    cin.require(set(m['assets'])==expected,'Exact asset inventory')
    for name,pin in m['assets'].items():
        f=ROOT/name
        cin.require(f.is_file() and not f.is_symlink() and f.stat().st_size==pin['size'] and cin.sha(f)==pin['sha256'] and cin.git_blob(f)==pin['git_blob'],'Asset pin '+name)
    # Reel 18+ effective prompts become the exact plan, snapshot and cache inputs.
    # Never alter historical Reel 17 prompt bytes or packed references.
    if m['reel']>=18:
        ext.validate_quality18(m,CHARACTERS)
    PACKED.clear()
    plans=[]; t=0; STORY=m
    for i,s in enumerate(m['scenes'],1):
        d=s['seconds']; vis=s['visible']; prompt=s['prompt']
        cin.require(s['number']==i and s['start']==t and s['end']==t+d and type(d) is int and d in (3,5,6,7,8,10),'Native timeline lock')
        cin.require(1<=len(vis)<=4 and len(set(vis))==len(vis) and set(vis)<=set(cast) and set(s['offscreen'])==set(cast)-set(vis),'Cast/offscreen lock')
        refs=[CHARACTERS[x] for x in vis]+[bg]
        cin.require(s['references']==[x.relative_to(ROOT).as_posix() for x in refs] and EMPTY in prompt and 'no AI impact shake or punch zoom' in prompt and not re.search(r'\b(hulk|avengers|marvel|superhero)\b',prompt,re.I),'Direct reference/prompt lock')
        end=0
        for turn in s['dialogue_turns']:
            cin.require(end<=turn['start']<turn['end']<=d and turn['speaker'] in vis and turn['text'] in prompt and len(turn['text'].split())/(turn['end']-turn['start'])<=4.5,'Dialogue timing/ownership lock')
            end=turn['end']
        for event in s.get('vocal_intervals',[])+s.get('impact_intervals',[]):
            cin.require(0<=event['start']<event['end']<=d,'Event timing lock')
        ext.validate(s,CHARACTERS)
        refs=ext.pack_quality18(s,CHARACTERS,bg,ROOT) if m['reel']>=18 else ext.pack(s,CHARACTERS,bg,ROOT)
        PACKED[i]=refs
        body=payload(refs,prompt,d)
        fp=cin.digest(cin.canonical({'prompt':prompt,'refs':[{'path':r.relative_to(ROOT).as_posix(),'sha256':cin.sha(r)} for r in refs],'format':body['response_format'],'runner':cin.sha(Path(__file__)),'engine':cin.sha(Path(cin.__file__))}))
        plans.append({'number':i,'seconds':d,'refs':refs,'prompt':prompt,'fingerprint':fp,'has_dialogue':bool(s['dialogue_turns'] or s.get('vocal_intervals'))})
        t+=d
    cin.require(t==m['native_total_seconds'],'Native duration lock')
    pp=m['postprocess']
    cin.require(pp['zoom']==1.07 and pp['target_lufs']==-14 and pp['visual_filter']=='scale=1080:1920:flags=lanczos,cas=0.35,eq=contrast=1.04:saturation=1.06,setsar=1' and pp['watermark_xy']==[72,270] and pp['max_logo_dimensions']==[144,144] and pp['encoder']=={'codec':'libx264','crf':17,'preset':'medium','pix_fmt':'yuv420p','movflags':'+faststart'},'Cinematic polish lock')
    ids=set()
    for w in pp['impact_windows']:
        cin.require(w['id'] not in ids and 1<=w['scene']<=len(plans) and 0<=w['search'][0]<w['planned']<w['search'][1]<=plans[w['scene']-1]['seconds'],'Impact windows lock')
        ids.add(w['id'])
    retention.validate(m)
    rendered,_=speed.render_story(m)
    if m['reel']<21:
        cin.require(m['telegram_delivery']['generated_images']==[] and len(delivery.keyframe_plan(m))==4,'Four native keyframes only')
    else:
        for scene in rendered['scenes']:
            for event in scene['dialogue_turns']+scene.get('vocal_intervals',[]):
                cin.require(scene['seconds']-event['end']>=retention.required_tail(event)-1e-7,'Retimed reaction tail too short')
    delivery.messages(m); delivery.messages(rendered)
    print('REEL_PRO_PLAN_OK: no provider requests',flush=True)
    return m,plans


def payload(refs,prompt,seconds):
    cin.require(STORY is not None and type(seconds) is int and seconds in (3,5,6,7,8,10) and 2<=len(refs)<=3 and len(set(refs))==len(refs),'Request scope')
    if STORY['reel']>=18:
        cin.require(refs in PACKED.values(),'Only validated deterministic packed references')
    else:
        cin.require(refs[-1]==ROOT/STORY['background'] and (all(p in CHARACTERS.values() for p in refs[:-1]) or refs in PACKED.values()),'Original references only')
    return {'model':cin.MODEL,'input':[cin.core.image_part(p) for p in refs]+[{'type':'text','text':prompt}],'store':True,'background':False,'response_format':{'type':'video','duration':f'{seconds}s','aspect_ratio':'9:16','resolution':'720p','delivery':'uri'}}


def generate(session,number,refs,prompt,output_dir,seconds):
    cin.require(STORY is not None and 1<=number<=len(STORY['scenes']) and number not in SUBMITTED,'One submission per scene')
    s=STORY['scenes'][number-1]
    cin.require(prompt==s['prompt'] and seconds==s['seconds'] and refs==PACKED[number],'Paid request scope')
    SUBMITTED.add(number)
    path=ORIGINAL_GENERATE(session,number,refs,prompt,output_dir,seconds)
    v=next(x for x in cin.core.inspect(path)['streams'] if x['codec_type']=='video')
    cin.require((v['width'],v['height'])==(720,1280),'Native geometry mismatch; no retry')
    return path


def assemble(paths,durations,final):
    return polish.assemble(cin,STORY,paths,durations,Path(final),WATERMARK)


def fixture(durations):
    return polish.fixture_check(cin,STORY,durations,delivery)


def main():
    if '--approve-paid' in sys.argv:
        cin.require(os.getenv('REEL_PRO_APPROVED')=='true','Fresh manual approval required')
    cin.plan=plan; cin.payload=payload; cin.generate=generate
    cin.assemble=assemble; cin.local_assembly_check=fixture; cin.delivery=delivery
    cin.main()


if __name__=='__main__':
    try: main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)).replace(os.getenv('GITHUB_TOKEN') or '\0','[REDACTED]'))
        sys.exit(1)
