"""Reel 15: exactly 11 native Google clips, strictly max two original character references."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from asset_catalog import ROOT, CHARACTERS, BACKGROUNDS, validate_catalog
import generate_reel_delivery_engine as cin
import telegram_delivery
import reel_15_polish as polish

MANIFEST=ROOT/'reels/reel_15_cinematic.json'
DURATIONS=[5,3,5,7,7,5,8,8,8,6,6]
CAST=['bumbaga','solocholo','feyrinix','romanbhau','cobralee']
VISIBLE=[['bumbaga','solocholo'],['feyrinix'],['feyrinix'],['romanbhau','feyrinix'],['romanbhau','feyrinix'],['romanbhau'],['romanbhau','solocholo'],['romanbhau','bumbaga'],['romanbhau','bumbaga'],['romanbhau','solocholo'],['feyrinix','cobralee']]
EMPTY='Empty village background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.'
DIALOGUES=[
    [('bumbaga','Aaj nahi chhodunga tujhe sasur ke nati!')],
    [],
    [('feyrinix','Romanbhau! Are oh Romanbhau, suno Romanbhau!')],
    [('feyrinix','Romanbhau suno toh...'),('romanbhau','Ka hua re cartoon ki dukaan, itna chilla kahe raha hai?')],
    [('feyrinix','Udhar woh Bumbaga tohre bhai ko patak-patak ke maar raha!'),('romanbhau','Bumbaga, main aa raha hoon!')],
    [('romanbhau','Bumbaga, aaj main tujhe nahi chhodunga budbak!')],
    [('romanbhau','Solocholo chinta mat kar, main aa gaya hoon!')],
    [('bumbaga','Ka re Romanwa, tujhe bhi bahut hi charbi chadhi hai jo yahan maar khaane aa gaya? Hehehehe!')],
    [],
    [],
    [('cobralee','Aaj tuhar baje se Romanbhau ne apne bhai ko bacha liya!')]
]
require=cin.require
STORY=None
SUBMITTED=set()
ORIGINAL_GENERATE=cin.generate

def validate_story(path):
    require(Path(path).resolve()==MANIFEST,'Reel15 manifest only')
    validate_catalog()
    m=json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['reel']==15 and m['revision']==1 and m['status']=='approved_story_pending_paid_confirmation','Revision lock')
    require(m['cast']==CAST and len(CHARACTERS)==33 and set(CAST)<=set(CHARACTERS),'Roster lock')
    require(m['total_seconds']==68 and m['frames']==1632 and m['fps']==24 and m['resolution']=='720p' and m['aspect_ratio']=='9:16' and m['model']==cin.MODEL,'Format lock')
    require(m['reference_limit']==3 and m['background']=='backgrounds/village_bg3.png' and ROOT/m['background'] in BACKGROUNDS and m['watermark']=='assets/logo.png','Reference lock')
    require(m['reference_strategy']=='Direct original PNGs only, maximum two visible characters plus original background; no pair sheets','Direct reference strategy only')
    require(m['bgm']['path']=='bgm/cartoon_comedy_1.mp3' and m['bgm']['speed']==1 and m['bgm']['base_gain_db']==-19,'Music lock')
    require(m['production_hold']=={'active':False,'authorization':'new_reel15_fresh_manual_only','prior_billing_reconciled':False} and not m.get('reuse'),'Fresh manual only')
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
    require(t==68 and [w['id'] for w in windows]==['clip1_bounce1','clip1_bounce2','clip1_bounce3','clip9_slap','clip9_bounce'] and [w['scene'] for w in windows]==[1,1,1,9,9] and pp['zoom']==1.07 and pp['zoom_seconds']==0.15 and pp['target_lufs']==-14,'Impact/timeline lock')
    for w in windows:
        require(0<=w['search'][0]<w['planned']<w['search'][1]<=DURATIONS[w['scene']-1] and w['zoom'] is True,'Impact timing lock')
    require(m['telegram_delivery']['generated_images']==[] and m['telegram_delivery']['keyframe_fallback']==[{'scene':1,'offset_seconds':4.5},{'scene':4,'offset_seconds':5.5},{'scene':7,'offset_seconds':5.5},{'scene':11,'offset_seconds':4.5}],'Four native PNGs required')
    telegram_delivery.messages(m)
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
    print('REEL15_ELEVEN_SHOTS_TWO_CHARACTER_CAP_ASSET_PINS_METADATA_OK',flush=True)
    return STORY,plans

def generate_once(session,number,refs,prompt,output_dir,clip_seconds):
    require(STORY is not None and type(number) is int and 1<=number<=11 and number not in SUBMITTED and number==len(SUBMITTED)+1,'One new request per approved scene in order')
    s=STORY['scenes'][number-1]
    require(clip_seconds==s['seconds'] and prompt==s['prompt'] and refs==[ROOT/p for p in s['references']] and len(refs)<=3,'Paid payload scope lock')
    SUBMITTED.add(number)
    return ORIGINAL_GENERATE(session,number,refs,prompt,output_dir,clip_seconds)

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==DURATIONS and SUBMITTED==set(range(1,12)),'Exactly eleven completed scene requests required')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def fixture(durations):
    real=polish.assemble
    def with_frames(engine,story,paths,durations,final,logo):
        real(engine,story,paths,durations,final,logo)
        telegram_delivery.keyframe_mock_check(story,final,Path(final).parent)
    polish.assemble=with_frames
    try: polish.fixture_check(cin,STORY,durations)
    finally: polish.assemble=real

def main():
    if '--approve-paid' in sys.argv:
        require(os.getenv('REEL15_APPROVED')=='true','Fresh manual approval required')
    cin.plan=plan
    cin.payload=payload
    cin.generate=generate_once
    cin.assemble=assemble
    cin.local_assembly_check=fixture
    cin.main()

if __name__=='__main__':
    try: main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)))
        sys.exit(1)
