"""Reel 16: exactly 10 native Google clips, strictly max two original character references."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from asset_catalog import ROOT, CHARACTERS, BACKGROUNDS, validate_catalog
import generate_reel_delivery_engine as cin
import telegram_delivery
import reel_16_polish as polish
import reel_16_speed as speed
from types import SimpleNamespace

MANIFEST=ROOT/'reels/reel_16_zombista.json'
DURATIONS=[5,5,6,7,6,8,8,7,7,6]
CAST=['zombista','safedsaand','taklubos']
VISIBLE=[['zombista','safedsaand'],['taklubos'],['taklubos','zombista'],['taklubos','zombista'],['taklubos','zombista'],['taklubos','zombista'],['taklubos','zombista'],['taklubos'],['taklubos','zombista'],['taklubos','zombista']]
EMPTY='Empty village background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.'
DIALOGUES=[
    [("zombista","Aaj tujhe nahi chhodunga Safedsaand!")],
    [],
    [("taklubos","Zombista bhai, tum ee Safedsaandwa ko itna kyun patak rahe ho?")],
    [("zombista","Ee sasura Safedsaand ka kal mere saamne kushti ka match tha, aur ee budbak kushti ka match ladne aaya hi nahi!")],
    [("taklubos","Kyun, aisa ka ho gaya ki yeh aaya nahi? Dar gaya ka tumse yeh?")],
    [("zombista","Nai, ee sasura match ke time hamri biwi ke saath mela ghoomne bhaag gaya tha!"),("taklubos","Ka baat kar rahe Zombista bhai! Hehehehe!")],
    [("zombista","Oye Taklubos, tu sasura bahut hi maze le raha isme! Ruk batata hoon tujhe!")],
    [("taklubos","Ruk, tujhe abhi batata hoon Zombista!")],
    [("zombista","Ae maaf karde re bhai Taklubos, galti ho gayi re! Ae koi bachao re!")],
    [("taklubos","Ruk sasur ke nati, abhi batata hoon tujhe!")]
]
require=cin.require
STORY=None
SUBMITTED=set()
ORIGINAL_GENERATE=cin.generate

def validate_story(path):
    require(Path(path).resolve()==MANIFEST,'Reel16 manifest only')
    validate_catalog()
    m=json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['reel']==16 and m['revision']==2 and m['status']=='approved_story_pending_paid_confirmation','Revision lock')
    require(m['cast']==CAST and len(CHARACTERS)==33 and set(CAST)<=set(CHARACTERS),'Roster lock')
    require(m['native_total_seconds']==65 and m['total_seconds']==61 and m['frames']==1464 and m['native_dimensions']==[720,1280] and m['final_dimensions']==[1080,1920] and m['fps']==24 and m['resolution']=='720p' and m['aspect_ratio']=='9:16' and m['model']==cin.MODEL,'Format lock')
    require(m['reference_limit']==3 and m['background']=='backgrounds/village_bg3.png' and ROOT/m['background'] in BACKGROUNDS and m['watermark']=='assets/logo.png','Reference lock')
    require(m['reference_strategy']=='Direct original PNGs only, maximum two visible characters plus original background; no pair sheets','Direct reference strategy only')
    require(m['bgm']['path']=='bgm/cartoon_comedy_2.mp3' and m['bgm']['speed']==1 and m['bgm']['base_gain_db']==-19,'Music lock')
    require(m['production_hold']=={'active':False,'authorization':'new_reel16_r2_zombista_manual_only','prior_billing_reconciled':False} and not m.get('reuse'),'Fresh manual only')
    expected={f'characters/{x}.png' for x in CAST}|{m['background'],m['watermark'],m['bgm']['path']}
    require(set(m['assets'])==expected,'Asset inventory')
    for name,pin in m['assets'].items():
        p=ROOT/name
        require(p.is_file() and not p.is_symlink(),'Missing asset '+name)
        raw=p.read_bytes()
        blob=hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw).hexdigest()
        head=subprocess.check_output(['git','rev-parse',f'HEAD:{name}'],cwd=ROOT,text=True,timeout=30).strip()
        require(len(raw)==pin['size'] and hashlib.sha256(raw).hexdigest()==pin['sha256'] and blob==head==pin['git_blob'],'Asset pin '+name)
    require([s['seconds'] for s in m['scenes']]==DURATIONS and [s['visible'] for s in m['scenes']]==VISIBLE,'Timeline/cast lock')
    require(m['assets']['characters/zombista.png']['sha256']=='3d09377b7e260642a9c6393d52b9509c3395d94cd48d01babb8e3152bbf3e7c4','Zombista exact pin')
    require(hashlib.sha256(MANIFEST.read_bytes()).hexdigest()=='8c153d99b29a5a7f92474d95ab56c040851f4788290131dbe0d0ce2f09818de2','Exact approved Zombista R2 manifest and prompt lock; prior cast forbidden')
    require(all('characters/safedsaand.png' not in s['references'] for s in m['scenes'][1:]),'Safedsaand scene1 only')
    t=0
    for i,s in enumerate(m['scenes'],1):
        require(s['number']==i and s['start']==t and s['end']==t+s['seconds'],'Timecode lock')
        require(1<=len(s['visible'])<=2 and len(set(s['visible']))==len(s['visible']) and set(s['offscreen'])==set(CAST)-set(s['visible']),'Maximum two visible characters; offscreen lock')
        require(s['references']==[f'characters/{x}.png' for x in s['visible']]+[m['background']] and len(s['references'])<=3,'Direct PNG reference lock')
        require(EMPTY in s['prompt'] and 'no AI impact shake or punch zoom' in s['prompt'] and ('Exactly TWO distinct visible characters' if len(s['visible'])==2 else 'Exactly ONE visible character') in s['prompt'],'Prompt safeguard')
        require([(a['speaker'],a['text']) for a in s['dialogue_turns']]==DIALOGUES[i-1],'Exact dialogue lock')
        end=0
        for turn in s['dialogue_turns']:
            require(end<=turn['start']<turn['end']<=s['seconds'] and turn['speaker'] in s['visible'] and turn['text'] in s['prompt'],'Dialogue lock')
            require(len(turn['text'].split())/(turn['end']-turn['start'])<=4.5,'Dialogue timing exceeds budget')
            end=turn['end']
        for interval in s['vocal_intervals']+s['impact_intervals']:
            require(0<=interval['start']<interval['end']<=s['seconds'],'Event timing lock')
        t=s['end']
    pp=m['postprocess']; windows=pp['impact_windows']
    require(t==65 and [w['id'] for w in windows]==['clip1_bounce1','clip1_bounce2','clip1_bounce3','clip7_slap','clip7_bounce'] and [w['scene'] for w in windows]==[1,1,1,7,7] and pp['zoom']==1.07 and pp['zoom_seconds']==0.15 and pp['target_lufs']==-14,'Impact/timeline lock')
    for w in windows:
        require(0<=w['search'][0]<w['planned']<w['search'][1]<=DURATIONS[w['scene']-1] and w['zoom'] is True,'Impact timing lock')
    require(m['telegram_delivery']['generated_images']==[] and m['telegram_delivery']['keyframe_fallback']==[{'scene':2,'offset_seconds':3.5},{'scene':4,'offset_seconds':4.5},{'scene':6,'offset_seconds':6.5},{'scene':9,'offset_seconds':4}],'Four native PNGs required')
    require(pp['action_speed_segments']=={'1':[{'start_frame':0,'end_frame':78,'output_frames':60}],'7':[{'start_frame':108,'end_frame':134,'output_frames':20},{'start_frame':144,'end_frame':170,'output_frames':20}],'9':[{'start_frame':0,'end_frame':168,'output_frames':134}],'10':[{'start_frame':0,'end_frame':144,'output_frames':112}]},'Exact speed plan')
    require(pp['running_pan']=={'9':{'zoom':1.06,'direction':'right'},'10':{'zoom':1.06,'direction':'right'}},'Running pan lock')
    require(pp['visual_filter']=='scale=1080:1920:flags=lanczos,cas=0.35,eq=contrast=1.04:saturation=1.06,setsar=1' and pp['watermark_xy']==[72,270] and pp['max_logo_dimensions']==[144,144] and pp['encoder']=={'codec':'libx264','crf':17,'preset':'medium','pix_fmt':'yuv420p','movflags':'+faststart'},'Full HD visual lock')
    for n in (9,10):
        s=m['scenes'][n-1]
        require('High-speed lateral tracking/dolly camera moving rapidly alongside the sprinter' in s['prompt'] and 'STRICTLY NO' in s['prompt'].upper() and 'treadmill effect' in s['prompt'],'Continuous camera displacement required')
    rendered,maps=speed.render_story(m)
    require([sum(c for a,b,c in maps[n]) for n in range(1,11)]==[102,120,144,168,144,192,180,168,134,112],'Rendered frame plan')
    telegram_delivery.messages(m)
    telegram_delivery.messages(rendered)
    return m

def payload(refs,prompt,seconds):
    require(type(seconds) is int and seconds in (3,5,6,7,8) and 2<=len(refs)<=3 and len(set(refs))==len(refs),'Reference/duration cap')
    require(STORY is not None and refs[-1]==ROOT/STORY['background'] and all(x in CHARACTERS.values() for x in refs[:-1]),'Original character PNGs and locked background only')
    require(all(x.is_file() and not x.is_symlink() for x in refs),'Missing reference')
    return {'model':cin.MODEL,'input':[cin.core.image_part(x) for x in refs]+[{'type':'text','text':prompt}],'store':True,'background':False,'response_format':{'type':'video','duration':f'{seconds}s','aspect_ratio':'9:16','resolution':'720p','delivery':'uri'}}

def plan(path):
    global STORY
    STORY=validate_story(path)
    plans=[]
    for s in STORY['scenes']:
        refs=[ROOT/p for p in s['references']]
        body=payload(refs,s['prompt'],s['seconds'])
        require(len(body['input'])==len(refs)+1 and len(body['input'])<=4 and body['input'][-1]['text']==s['prompt'],'Payload lock')
        fp=cin.digest(cin.canonical({'prompt':s['prompt'],'refs':[{'path':p.relative_to(ROOT).as_posix(),'sha256':cin.sha(p)} for p in refs],'format':body['response_format'],'runner':cin.sha(Path(__file__)),'engine':cin.sha(Path(cin.__file__))}))
        plans.append({'number':s['number'],'seconds':s['seconds'],'refs':refs,'prompt':s['prompt'],'fingerprint':fp,'has_dialogue':bool(s['dialogue_turns'] or s['vocal_intervals'])})
    print('REEL16_R2_ZOMBISTA_TEN_SHOTS_TWO_CHARACTER_CAP_ASSET_PINS_METADATA_OK',flush=True)
    return STORY,plans

def generate_once(session,number,refs,prompt,output_dir,clip_seconds):
    require(STORY is not None and type(number) is int and 1<=number<=10 and number not in SUBMITTED and number==len(SUBMITTED)+1,'One new request per approved scene in order')
    s=STORY['scenes'][number-1]
    require(clip_seconds==s['seconds'] and prompt==s['prompt'] and refs==[ROOT/p for p in s['references']] and len(refs)<=3,'Paid payload scope lock')
    SUBMITTED.add(number)
    path=ORIGINAL_GENERATE(session,number,refs,prompt,output_dir,clip_seconds)
    v=next(x for x in cin.core.inspect(path)['streams'] if x['codec_type']=='video')
    require((v['width'],v['height'])==(720,1280),'Native raw geometry mismatch; no paid retry')
    return path

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==DURATIONS and SUBMITTED==set(range(1,11)),'Exactly ten completed scene requests required')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def fixture(durations):
    polish.fixture_check(cin,STORY,durations,telegram_delivery)

def deliver_rendered(m,final,out,token,chat):
    rendered,_=speed.render_story(m)
    return telegram_delivery.deliver(rendered,final,out,token,chat)

def main():
    if '--approve-paid' in sys.argv:
        require(os.getenv('REEL16_R2_APPROVED')=='true','Fresh manual approval required')
    cin.plan=plan
    cin.payload=payload
    cin.generate=generate_once
    cin.assemble=assemble
    cin.local_assembly_check=fixture
    cin.delivery=SimpleNamespace(messages=telegram_delivery.messages,deliver=deliver_rendered)
    cin.main()

if __name__=='__main__':
    try: main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)))
        sys.exit(1)
