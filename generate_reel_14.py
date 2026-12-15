"""Reel 14: original-pixel reference packing, explicit manual approval, Google-only."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from PIL import Image
from asset_catalog import ROOT, CHARACTERS, BACKGROUNDS, validate_catalog
import generate_reel_delivery_engine as cin
import telegram_delivery
import reel_14_polish as polish

MANIFEST = ROOT/'reels/reel_14_cinematic.json'
DURATIONS = [5,3,5,6,11,8,8,8,8,8]
CAST = ['solocholo','jakofattu','gandurollins','pankwa','romanbhau']
PACKED = {4,6,8,9}
SHEET = ROOT/'output_production_v2/reel14_reference_pair.png'
STORY = None
EMPTY = 'Empty village background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.'
require = cin.require

def validate_story(path):
    require(Path(path).resolve()==MANIFEST,'Reel 14 manifest only')
    validate_catalog()
    m=json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['reel']==14 and m['revision']==1 and m['status']=='prepared_pending_explicit_manual_approval','Revision lock')
    require(m['cast']==CAST and len(CHARACTERS)==33 and set(CAST)<=set(CHARACTERS),'Roster lock')
    require(m['total_seconds']==70 and m['frames']==1680 and m['fps']==24 and m['resolution']=='720p' and m['aspect_ratio']=='9:16' and m['model']==cin.MODEL,'Format lock')
    require(m['reference_limit']==3 and ROOT/m['background'] in BACKGROUNDS and m['watermark']=='assets/logo.png','Reference lock')
    require(m['bgm']['path']=='bgm/cartoon_comedy_2.mp3' and m['bgm']['speed']==1 and m['bgm']['base_gain_db']==-19,'Music lock')
    require(m['production_hold']['active'] is False and m['production_hold']['authorization']=='explicit_manual_approval_70s_and_pair_sheet_only' and not m.get('reuse'),'Manual only')
    require(m['reference_strategy']=={'status':'requires_explicit_reel14_manual_approval','scenes':[4,6,8,9],'source_paths':['characters/solocholo.png','characters/jakofattu.png'],'sheet_path':SHEET.relative_to(ROOT).as_posix()},'Reference approval scope')
    expected={f'characters/{x}.png' for x in CAST}|{m['background'],m['watermark'],m['bgm']['path']}
    require(set(m['assets'])==expected,'Asset inventory')
    for name,pin in m['assets'].items():
        p=ROOT/name
        require(p.is_file() and not p.is_symlink(),'Missing asset '+name)
        raw=p.read_bytes()
        blob=hashlib.sha1(f'blob {len(raw)}\0'.encode()+raw).hexdigest()
        head=subprocess.check_output(['git','rev-parse',f'HEAD:{name}'],cwd=ROOT,text=True,timeout=30).strip()
        require(len(raw)==pin['size'] and hashlib.sha256(raw).hexdigest()==pin['sha256'] and blob==head==pin['git_blob'],'Asset pin '+name)
    expected_visible=[CAST[:2],[CAST[2]],CAST[:2],CAST[:3],CAST[1:3],CAST[:3],CAST[1:3],CAST[:3],CAST[:3],CAST[3:]]
    require([s['seconds'] for s in m['scenes']]==DURATIONS and [s['visible'] for s in m['scenes']]==expected_visible,'Timeline/cast lock')
    t=0
    for i,s in enumerate(m['scenes'],1):
        require(s['number']==i and s['start']==t and s['end']==t+s['seconds'],'Timecode lock')
        require(set(s['offscreen'])==set(CAST)-set(s['visible']),'Offscreen lock')
        refs=([m['reference_strategy']['sheet_path'],'characters/gandurollins.png'] if i in PACKED else [f'characters/{x}.png' for x in s['visible']])+[m['background']]
        require(s['references']==refs and len(refs)<=3,'Reference lock')
        require(EMPTY in s['prompt'] and 'no AI impact shake or punch zoom' in s['prompt'],'Prompt safeguard')
        end=0
        for turn in s['dialogue_turns']:
            require(end<=turn['start']<turn['end']<=s['seconds'] and turn['speaker'] in s['visible'] and turn['text'] in s['prompt'],'Dialogue lock')
            require(len(turn['text'].split())/(turn['end']-turn['start'])<=4.5,'Dialogue timing exceeds budget')
            end=turn['end']
        t=s['end']
    require(t==70 and [w['id'] for w in m['postprocess']['impact_windows']]==['clip8_solo_slap','clip8_jako_slap'],'Impact/timeline lock')
    telegram_delivery.messages(m)
    return m

def build_sheet():
    cin.OUT.mkdir(parents=True,exist_ok=True)
    with Image.open(CHARACTERS[CAST[0]]) as a, Image.open(CHARACTERS[CAST[1]]) as b:
        a.load(); b.load()
        left,right=a.convert('RGBA'),b.convert('RGBA')
    w,h=left.width+right.width,max(left.height,right.height)
    require(w*h<=25_000_000,'Sheet too large')
    canvas=Image.new('RGBA',(w,h),(255,255,255,255))
    xy=[(0,(h-left.height)//2),(left.width,(h-right.height)//2)]
    for src,pos in zip([left,right],xy): canvas.paste(src,pos)
    canvas.save(SHEET,format='PNG',compress_level=6)
    with Image.open(SHEET) as check:
        check.load()
        for src,(x,y) in zip([left,right],xy):
            require(check.crop((x,y,x+src.width,y+src.height)).tobytes()==src.tobytes(),'Original pixels changed')
    (cin.OUT/'reel14_reference_sheet_report.json').write_text(json.dumps({'source_order':CAST[:2],'source_pixels_verified':True,'sha256':hashlib.sha256(SHEET.read_bytes()).hexdigest(),'size':[w,h]},indent=2))
    print('REEL_14_STATIC_PAIR_PIXELS_OK',flush=True)

def payload(refs,prompt,seconds):
    require(type(seconds) is int and seconds in (3,5,6,8,11) and len(refs) in (2,3) and len(set(refs))==len(refs),'Reference/duration cap')
    require(refs[-1]==ROOT/STORY['background'],'Background lock')
    if SHEET in refs: require(refs==[SHEET,CHARACTERS[CAST[2]],ROOT/STORY['background']],'Pair scope')
    else: require(all(x in CHARACTERS.values() for x in refs[:-1]),'Original PNGs only')
    require(all(x.is_file() and not x.is_symlink() for x in refs),'Reference missing')
    return {'model':cin.MODEL,'input':[cin.core.image_part(x) for x in refs]+[{'type':'text','text':prompt}],'store':True,'background':False,'response_format':{'type':'video','duration':f'{seconds}s','aspect_ratio':'9:16','resolution':'720p','delivery':'uri'}}

def plan(path):
    global STORY
    STORY=validate_story(path)
    build_sheet()
    plans=[]
    for s in STORY['scenes']:
        refs=[ROOT/p for p in s['references']]
        body=payload(refs,s['prompt'],s['seconds'])
        require(len(body['input'])<=4 and body['input'][-1]['text']==s['prompt'],'Payload lock')
        fp=cin.digest(cin.canonical({'prompt':s['prompt'],'refs':[{'path':p.relative_to(ROOT).as_posix(),'sha256':cin.sha(p)} for p in refs],'format':body['response_format'],'runner':cin.sha(Path(__file__)),'engine':cin.sha(Path(cin.__file__))}))
        plans.append({'number':s['number'],'seconds':s['seconds'],'refs':refs,'prompt':s['prompt'],'fingerprint':fp,'has_dialogue':bool(s['dialogue_turns'] or s['vocal_intervals'])})
    print('REEL_14_PLAN_PINS_METADATA_OK',flush=True)
    return STORY,plans

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==DURATIONS,'Timeline lock')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def local_assembly_check(durations):
    return polish.fixture_check(cin,STORY,durations)

def main():
    if '--approve-paid' in sys.argv:
        require(os.getenv('REEL14_APPROVE_70S_PAIR')=='true','Explicit manual approval of 70s and pair sheet required')
    cin.plan=plan
    cin.payload=payload
    cin.assemble=assemble
    cin.local_assembly_check=local_assembly_check
    cin.main()

if __name__=='__main__':
    try: main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)))
        sys.exit(1)
