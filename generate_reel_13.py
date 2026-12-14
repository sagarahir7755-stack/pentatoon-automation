"""Reel 13: Golden Standard Google-only runner; credential-free plan and fixture."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from asset_catalog import ROOT, CHARACTERS, BACKGROUNDS, validate_catalog
import generate_reel_11_engine as cin
import reel_13_polish as polish

MANIFEST = ROOT / 'reels/reel_13_cinematic.json'
DURATIONS = [3, 5, 3, 8, 8, 8, 8, 8, 8]
CAST = ['pankwa', 'gandurollins', 'kejetayals']
VISIBLE = [['pankwa'], ['gandurollins'], ['pankwa'], ['pankwa','gandurollins'], ['pankwa','gandurollins'], ['pankwa','gandurollins'], ['pankwa','gandurollins'], ['gandurollins','kejetayals'], ['gandurollins','kejetayals']]
EMPTY = 'Empty background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.'
EMPTY_VILLAGE = 'Empty village background — STRICTLY ZERO extra people, ZERO random villagers, ZERO kids or bystanders in frame.'
STORY = None

def require(ok, message):
    if not ok:
        raise ValueError(message)

def validate_story(path):
    require(Path(path).resolve() == MANIFEST, 'Reel 13 manifest only')
    validate_catalog()
    m = json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['schema_version']==1 and m['reel']==13 and m['revision']==1 and m['status']=='approved_story_pending_paid_confirmation', 'Reel 13 revision mismatch')
    require(m['cast']==CAST and len(CHARACTERS)==33 and set(CAST)<=set(CHARACTERS), 'Roster mismatch')
    require(m['total_seconds']==59 and m['frames']==1416 and m['fps']==24 and m['resolution']=='720p' and m['aspect_ratio']=='9:16' and m['model']==cin.MODEL, 'Format mismatch')
    require(m['reference_limit']==3 and ROOT/m['background'] in BACKGROUNDS and m['watermark']=='assets/logo.png', 'Reference/background/logo mismatch')
    require(m['bgm']['path']=='bgm/cartoon_comedy_1.mp3' and m['bgm']['speed']==1 and m['bgm']['base_gain_db']==-22, 'BGM lock')
    require(m['production_hold']['active'] is False and m['production_hold']['authorization']=='new_reel13_fresh_manual_only' and not m.get('reuse'), 'Fresh manual only')
    expected={f'characters/{x}.png' for x in CAST}|{m['background'],m['watermark'],m['bgm']['path']}
    require(set(m['assets'])==expected, 'Asset inventory mismatch')
    for name, pins in m['assets'].items():
        p=ROOT/name
        require(p.is_file() and not p.is_symlink(), f'Missing asset {name}')
        data=p.read_bytes()
        blob=hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()
        head=subprocess.check_output(['git','rev-parse',f'HEAD:{name}'],cwd=ROOT,text=True,timeout=30).strip()
        require(len(data)==pins['size'] and hashlib.sha256(data).hexdigest()==pins['sha256'] and blob==head==pins['git_blob'],f'Asset pin mismatch: {name}')
    require([s['seconds'] for s in m['scenes']]==DURATIONS and [s['visible'] for s in m['scenes']]==VISIBLE, 'Timeline/cast mismatch')
    t=0
    for i,s in enumerate(m['scenes'],1):
        require(s['number']==i and s['start']==t and s['end']==t+s['seconds'], 'Timeline mismatch')
        require(set(s['offscreen'])==set(CAST)-set(s['visible']), 'Offscreen mismatch')
        require(s['references']==[f'characters/{x}.png' for x in s['visible']]+[m['background']] and len(s['references'])<=3, 'Reference order/cap mismatch')
        require(EMPTY in s['prompt'] and EMPTY_VILLAGE in s['prompt'] and 'no AI impact shake or punch zoom' in s['prompt'], 'Prompt safeguard missing')
        end=0
        for turn in s['dialogue_turns']:
            require(end<=turn['start']<turn['end']<=s['seconds'] and turn['speaker'] in s['visible'] and turn['text'] in s['prompt'], 'Dialogue mismatch')
            require(len(turn['text'].split())/(turn['end']-turn['start'])<=4.5,'Dialogue timing exceeds budget')
            end=turn['end']
        t=s['end']
    require(t==59 and [w['id'] for w in m['postprocess']['impact_windows']]==['clip6_slap','clip9_slap','clip9_slam'], 'Impact/timeline mismatch')
    expected_dialogues = [[],[["gandurollins","Pal pal na maane Tinku jiya, haan Tinku jiya!"]],[],[["pankwa","Oye sun budbak, tuhar baje se ham pichle shanivar ko kushti ka match haar gaye sasur ke nati!"]],[["gandurollins","Pankwa bhai ham ka kare, u sasuri gang bahut hi khatarnak thi samne, aisa patak-patak ke maarte hai baat hi na pucho!"]],[["pankwa","Sasure tuhar baje se meri reputation kharab ho gayi, aaj tujhe nahi chhodunga!"]],[["gandurollins","Ae koi bachao re, ye Pankwa pagla gaya!"],["pankwa","Ruk sasur ke nati!"]],[["gandurollins","Kejetayals bhai, hamka bachai lo bhai, ee Pankwa hamko maar-maar ke laal kar dega!"]],[["kejetayals","Hehehehe!"],["kejetayals","Le budbak, tu isi ke layak hai!"]]]
    require([[[x['speaker'],x['text']] for x in s['dialogue_turns']] for s in m['scenes']]==expected_dialogues, 'Exact dialogue lock mismatch')
    return m

def plan(path):
    global STORY
    STORY=validate_story(path)
    plans=[]
    for s in STORY['scenes']:
        refs=[ROOT/p for p in s['references']]
        body=cin.payload(refs,s['prompt'],s['seconds'])
        require(body['input'][-1]['text']==s['prompt'] and len(body['input'])<=4,'Provider prompt/reference mismatch')
        fp=cin.digest(cin.canonical({'prompt':s['prompt'],'refs':[{p.relative_to(ROOT).as_posix():cin.sha(p)} for p in refs],'format':body['response_format'],'runner':cin.sha(Path(__file__)),'engine':cin.sha(Path(cin.__file__))}))
        plans.append({'number':s['number'],'seconds':s['seconds'],'refs':refs,'prompt':s['prompt'],'fingerprint':fp,'has_dialogue':bool(s['dialogue_turns'])})
    print('REEL_13_PLAN_AND_PINS_OK',flush=True)
    return STORY,plans

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==DURATIONS,'Locked timeline')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def local_assembly_check(durations):
    polish.fixture_check(cin,STORY,durations)

def main():
    cin.plan=plan
    cin.assemble=assemble
    cin.local_assembly_check=local_assembly_check
    cin.main()

if __name__=='__main__':
    try:
        main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)))
        sys.exit(1)
