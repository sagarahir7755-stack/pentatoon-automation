"""Reel 12 approved static reference strategy; nonbillable validation and gated production."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from asset_catalog import ROOT, CHARACTERS, validate_catalog
from PIL import Image
import sys
import generate_reel_11_engine as cin
import reel_12_polish as polish

MANIFEST = ROOT/'reels/reel_12_cinematic.json'
DURATIONS = [3,5,8,8,8,5,8,8,5]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate_assets_and_story():
    validate_catalog()
    m = json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['status']=='reference_strategy_approved_preflight_required', 'Reel 12 approved manifest required')
    require(m['revision']==4, 'Pentabro Romanbhau revision 4 required')
    require(m['total_seconds']==58 and m['fps']==24 and m['resolution']=='720p' and m['aspect_ratio']=='9:16', 'Format mismatch')
    require(len(CHARACTERS)==22 and set(m['cast'])<=set(CHARACTERS), 'Roster mismatch')
    require(set(json.loads((ROOT/'character_profiles.json').read_text())['characters'])==set(CHARACTERS), 'Profile roster mismatch')
    require([s['seconds'] for s in m['scenes']]==DURATIONS, 'Duration mismatch')
    require(m['bgm']['path']=='bgm/cartoon_comedy_2.mp3' and m['bgm']['base_gain_db']==-25 and m['bgm']['speed']==1, 'BGM lock mismatch')
    expected = {f'characters/{x}.png' for x in m['cast']} | {m['background'],m['watermark'],m['bgm']['path']}
    require(set(m['assets'])==expected, 'Asset inventory mismatch')
    for name,pins in m['assets'].items():
        path = ROOT/name
        require(path.is_file() and not path.is_symlink(), f'Missing asset: {name}')
        data = path.read_bytes()
        require(len(data)==pins['size'] and hashlib.sha256(data).hexdigest()==pins['sha256'], f'Asset SHA-256 mismatch: {name}')
        actual_blob = subprocess.check_output(['git','hash-object','--no-filters',str(path)], cwd=ROOT, text=True, timeout=30).strip()
        committed_blob = subprocess.check_output(['git','rev-parse',f'HEAD:{name}'], cwd=ROOT, text=True, timeout=30).strip()
        require(actual_blob==pins['git_blob'] and committed_blob==pins['git_blob'], f'Git blob mismatch: {name}; expected={pins["git_blob"]}, worktree={actual_blob}, HEAD={committed_blob}')
        if name.endswith('.png'):
            require(data.startswith(b'\x89PNG\r\n\x1a\n'), f'PNG signature: {name}')
            subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-threads','1','-i',str(path),'-frames:v','1','-f','null','-'],check=True,timeout=30)
    t=0
    for i,s in enumerate(m['scenes'],1):
        require(s['number']==i and s['start']==t and s['end']==t+s['seconds'], 'Timeline mismatch')
        require(set(s['visible'])<=set(m['cast']), 'Unapproved cast')
        if i in (2,5,8):
            require(s['visible']==['pentabro','romanbhau','kodibhai'] and s['references']==[m['reference_strategy']['sheet_path'],'characters/kodibhai.png',m['background']], 'Approved reference packing mismatch')
        else:
            require(s['references']==[f'characters/{x}.png' for x in s['visible']]+[m['background']] and len(s['references'])<=3, 'Reference cap or ordering mismatch')
        end=0
        for turn in s['dialogue_turns']:
            require(end<=turn['start']<turn['end']<=s['seconds'] and turn['speaker'] in s['visible'], 'Dialogue timing or speaker mismatch')
            require(len(turn['text'].split())/(turn['end']-turn['start'])<=4.5, 'Dialogue exceeds brisk intelligibility budget')
            end=turn['end']
        t=s['end']
    require(t==58, 'Total duration mismatch')

    require(m['cast']==['pentabro','romanbhau','kodibhai','obadoba','seminobren'], 'Locked cast mismatch')
    require([s['visible'] for s in m['scenes']]==[m['cast'][:2],m['cast'][:3],m['cast'][:2],m['cast'][:2],m['cast'][:3],[m['cast'][2]],m['cast'][1:3],m['cast'][:3],m['cast'][3:]], 'Visible cast mismatch')
    require(m['reference_strategy']['status']=='user_approved_reel12_only' and m['reference_strategy']['scenes']==[2,5,8], 'Approval scope mismatch')
    require(m['reference_strategy']['source_paths']==['characters/pentabro.png','characters/romanbhau.png'], 'Pair source mismatch')
    require(m['reference_strategy']['sheet_path']=='output_production_v2/reel12_r4_reference_pair.png', 'Pair output mismatch')
    require(m['production_hold']['active'] is False and m['production_hold'].get('authorization') == 'user_approved_r4_fresh_manual_only', 'Fresh R4 manual authorization required')
    require(m['model']==cin.MODEL and m['reference_limit']==3 and m['frames']==1392,'Model or geometry mismatch')
    for s in m['scenes']:
        require(set(s['offscreen'])==set(m['cast'])-set(s['visible']), 'Offscreen cast mismatch')
        require(len(s['references'])<=3 and len(set(s['references']))==len(s['references']), 'Reference cap')
        require('DRAFT' not in s['prompt'] and all(turn['text'] in s['prompt'] for turn in s['dialogue_turns']), 'Exact dialogue missing in prompt')
    print('REEL_12_ORIGINAL_ASSETS_OK',flush=True)
    return m

STORY=None
SHEET=ROOT/'output_production_v2/reel12_r4_reference_pair.png'

def build_sheet():
    # Native decoded pixels; no resampling, masks, cropping or alterations.
    cin.OUT.mkdir(parents=True,exist_ok=True)
    with Image.open(CHARACTERS['pentabro']) as a, Image.open(CHARACTERS['romanbhau']) as b:
        a.load(); b.load()
        left,right=a.convert('RGBA'),b.convert('RGBA')
    w,h=left.width+right.width,max(left.height,right.height)
    require(w*h<=25_000_000,'Reference sheet too large')
    canvas=Image.new('RGBA',(w,h),(255,255,255,255))
    left_xy=(0,(h-left.height)//2)
    right_xy=(left.width,(h-right.height)//2)
    canvas.paste(left,left_xy); canvas.paste(right,right_xy)
    canvas.save(SHEET,format='PNG',compress_level=6)
    with Image.open(SHEET) as check:
        check.load()
        for source,(x,y) in ((left,left_xy),(right,right_xy)):
            require(check.crop((x,y,x+source.width,y+source.height)).tobytes()==source.tobytes(),'Pair sheet pixel mismatch')
    report={'width':w,'height':h,'sha256':hashlib.sha256(SHEET.read_bytes()).hexdigest(),'source_order':['pentabro','romanbhau'],'source_pixels_verified':True}
    (cin.OUT/'reel12_reference_sheet_report.json').write_text(json.dumps(report,indent=2))
    print('REEL_12_STATIC_PAIR_PIXELS_OK',flush=True)

def payload(refs,prompt,seconds):
    require(seconds in (3,5,8) and len(refs) in (2,3) and len(set(refs))==len(refs),'Invalid reference count or duration')
    require(refs[-1]==ROOT/STORY['background'],'Background mismatch')
    if SHEET in refs:
        require(refs==[SHEET,CHARACTERS['kodibhai'],ROOT/STORY['background']],'Unapproved composite usage')
    else:
        require(all(x in CHARACTERS.values() for x in refs[:-1]),'Original references only')
    require(all(x.is_file() and not x.is_symlink() for x in refs),'Missing reference')
    return {'model':cin.MODEL,'input':[cin.core.image_part(x) for x in refs]+[{'type':'text','text':prompt}],'store':True,'background':False,
        'response_format':{'type':'video','duration':f'{seconds}s','aspect_ratio':'9:16','resolution':'720p','delivery':'uri'}}

def plan(path):
    global STORY
    require(Path(path).resolve()==MANIFEST,'Reel 12 manifest only')
    STORY=validate_assets_and_story()
    build_sheet()
    plans=[]
    for s in STORY['scenes']:
        refs=[ROOT/name for name in s['references']]
        body=payload(refs,s['prompt'],s['seconds'])
        require(len(body['input'])<=4,'Provider reference cap')
        fingerprint=cin.digest(cin.canonical({'prompt':s['prompt'],'refs':[{'path':x.relative_to(ROOT).as_posix(),'sha256':cin.sha(x)} for x in refs],'format':body['response_format'],'runner':cin.sha(Path(__file__)),'engine':cin.sha(Path(cin.__file__))}))
        plans.append({'number':s['number'],'seconds':s['seconds'],'refs':refs,'prompt':s['prompt'],'fingerprint':fingerprint,'has_dialogue':bool(s['dialogue_turns'] or s['vocal_intervals'])})
    return STORY,plans

def assemble(paths,durations,final,logo=cin.WATERMARK):
    require(STORY is not None and list(durations)==DURATIONS,'Locked timeline')
    return polish.assemble(cin,STORY,paths,durations,Path(final),logo)

def local_assembly_check(durations):
    return polish.fixture_check(cin,STORY,durations)

def main():
    if '--approve-paid' in sys.argv:
        state=json.loads(MANIFEST.read_text(encoding='utf-8'))
        require(state.get('production_hold', {}).get('active') is False, 'PAID HOLD: reconcile prior provider outcome and billing before a fresh approved dispatch')
    cin.plan=plan
    cin.payload=payload
    cin.assemble=assemble
    cin.local_assembly_check=local_assembly_check
    # Revision 4 requires a fresh explicit manual main dispatch; this wrapper never dispatches itself.
    cin.main()

if __name__=='__main__':
    try:
        main()
    except Exception as e:
        cin.log('FAILED: '+cin.core.redact_api_error(str(e)))
        sys.exit(1)
