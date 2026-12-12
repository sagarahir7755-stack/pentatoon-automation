"""Fail-closed Reel 12 draft validation. No provider or Telegram calls."""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

from asset_catalog import ROOT, CHARACTERS, validate_catalog
from reel_12_audio import fixture

MANIFEST = ROOT/'reels/reel_12_cinematic.json'
DURATIONS = [3,5,8,8,8,5,8,8,5]


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate():
    validate_catalog()
    m = json.loads(MANIFEST.read_text(encoding='utf-8'))
    require(m['status']=='blocked_reference_strategy_approval', 'Draft status changed; separate reviewed production implementation required')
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
        require(hashlib.sha1(f'blob {len(data)}\0'.encode()+data).hexdigest()==pins['git_blob'], f'Git blob mismatch: {name}')
        if name.endswith('.png'):
            require(data.startswith(b'\x89PNG\r\n\x1a\n'), f'PNG signature: {name}')
            subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-threads','1','-i',str(path),'-frames:v','1','-f','null','-'],check=True,timeout=30)
    t=0
    for i,s in enumerate(m['scenes'],1):
        require(s['number']==i and s['start']==t and s['end']==t+s['seconds'], 'Timeline mismatch')
        require(set(s['visible'])<=set(m['cast']), 'Unapproved cast')
        if i in (2,5,8):
            require(len(s['visible'])==3 and s['references'] is None, 'Three-character reference hold bypassed')
        else:
            require(s['references']==[f'characters/{x}.png' for x in s['visible']]+[m['background']] and len(s['references'])<=3, 'Reference cap or ordering mismatch')
        end=0
        for turn in s['dialogue_turns']:
            require(end<=turn['start']<turn['end']<=s['seconds'] and turn['speaker'] in s['visible'], 'Dialogue timing or speaker mismatch')
            require(len(turn['text'].split())/(turn['end']-turn['start'])<=4.5, 'Dialogue exceeds brisk intelligibility budget')
            end=turn['end']
        t=s['end']
    require(t==58, 'Total duration mismatch')
    print('REEL_12_DRAFT_ASSET_SHA256_OK; production HOLD remains active',flush=True)
    work=ROOT/'output_reel_12_preflight'
    work.mkdir(exist_ok=True)
    report=fixture(ROOT/m['bgm']['path'],work)
    (work/'audio_fixture_report.json').write_text(json.dumps(report,indent=2))
    print('REEL_12_DRAFT_PREFLIGHT_OK: not a production approval',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--validate-only',action='store_true',required=True)
    parser.parse_args()
    validate()
