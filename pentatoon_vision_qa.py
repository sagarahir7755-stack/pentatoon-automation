"""Reel 18+ advisory frame QA. Local sampling only; remote model is not enabled."""
import base64
import json
import os
import subprocess
from pathlib import Path

VISION_MODEL_CANDIDATE = 'gemini-3.6-flash'
VISION_ENDPOINT = 'https://generativelanguage.googleapis.com/v1beta/interactions'
CHECKS = ('height_ratio','camera_stare','identity_bleed','missing_character')

def inspection_request(scene, samples, reference_paths, locks):
    """Prepare the documented image+text request; intentionally never send it."""
    expected={who:locks[who] for who in scene['visible']}
    instruction=("Inspect two frames of an original fictional cartoon clip against the labelled reference images. "
                 "Return JSON only: height_ratio (number or null: shortest visible standing adult / tallest, "
                 "only if both full standing bodies on the same plane are measurable; null for close-up, action or occlusion), "
                 "camera_stare, identity_bleed, missing_character (each true, false or null if uncertain). "
                 "Flag only visible evidence; do not infer missing people from an approved OTS crop. "
                 "Compare face, clothing, tattoos, gloves and expected cast; ignore background and watermark. "
                 "Expected cast/locks: "+json.dumps(expected,ensure_ascii=False)+
                 ". Approved framing: "+scene['continuity']['shot']+
                 ". Fourth wall explicitly allowed: "+str(scene.get('allow_fourth_wall') is True))
    parts=[{'type':'text','text':instruction}]
    def attach(path):
        return {'type':'image','mime_type':'image/png','data':base64.b64encode(Path(path).read_bytes()).decode('ascii')}
    for who in scene['visible']:
        parts.extend([{'type':'text','text':'Original reference: '+who},attach(reference_paths[who])])
    for i,p in enumerate(samples,1):
        parts.extend([{'type':'text','text':f'Rendered sample {i}'},attach(p)])
    return {'model':VISION_MODEL_CANDIDATE,'input':parts,'store':False,'background':False}

def flag_observations(data, allow_fourth_wall=False):
    """Strictly interpret observations; uncertainty is not a pass."""
    if not isinstance(data,dict): data={}
    ratio=data.get('height_ratio')
    height=('FLAG' if ratio<.85 or ratio>1.15 else 'OK') if type(ratio) in (int,float) and 0<ratio<float('inf') else 'NOT_EVALUATED'
    flags={'height_ratio':height}
    for k in CHECKS[1:]:
        v=data.get(k)
        flags[k]='FLAG' if v is True else 'OK' if v is False else 'NOT_EVALUATED'
    if allow_fourth_wall and flags['camera_stare']=='FLAG': flags['camera_stare']='ALLOWED'
    return flags

def report(final, rendered, work, inspector=None):
    """Sample two frames at 25% and 75% of each rendered clip, before delivery.
    No automatic remote inspector, retry, generation or delivery decision.
    """
    work=Path(work); folder=work/'vision_qa_frames'; folder.mkdir(parents=True,exist_ok=True)
    rows=[]
    for scene in rendered['scenes']:
        n=scene['number']; frames=[]; error=None
        try:
            for i,fraction in enumerate((.25,.75),1):
                offset=scene['start']+scene['seconds']*fraction
                p=folder/f'clip_{n:03d}_sample_{i}.png'
                if p.exists() or p.is_symlink(): raise ValueError('QA sample already exists')
                subprocess.run(['ffmpeg','-nostdin','-v','error','-xerror','-ss',f'{offset:.6f}','-i',str(final),
                                '-frames:v','1','-vf','scale=540:960:flags=lanczos','-threads','1','-n',str(p)],
                               check=True,timeout=45,capture_output=True)
                from PIL import Image
                with Image.open(p) as im: im.verify()
                frames.append(p)
            observations=inspector(scene,frames) if inspector is not None else None
        except Exception as exc:
            observations=None; error=type(exc).__name__
        flags=flag_observations(observations,scene.get('allow_fourth_wall') is True)
        rows.append({'clip':n,'cast':scene['visible'],'samples':[p.relative_to(work).as_posix() for p in frames],
                     'flags':flags,'error':error,'status':'ADVISORY_FLAG' if 'FLAG' in flags.values() else
                     'MANUAL_REVIEW_REQUIRED' if 'NOT_EVALUATED' in flags.values() else 'ADVISORY_OK'})
    result={'mode':'advisory_only','remote_model_enabled':False,'candidate_model':VISION_MODEL_CANDIDATE,
            'rows':rows,'note':'Two samples cannot prove full-clip consistency. No automatic retries. No remote model verified.'}
    (work/'vision_qa_report.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    lines=['## Reel visual QA — advisory only',
           'Remote vision disabled; unevaluated checks require manual review. No automatic regeneration.',
           '| Clip | Expected cast | Samples | Height ratio | Lens stare | Identity bleed | Missing cast | Status |',
           '|---:|---|---:|---|---|---|---|---|']
    for r in rows:
        lines.append('| '+ ' | '.join([str(r['clip']),', '.join(r['cast']),str(len(r['samples'])),
                     *(r['flags'][k] for k in CHECKS),r['status']])+' |')
    summary=os.getenv('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a',encoding='utf-8') as f: f.write('\n'+'\n'.join(lines)+'\n')
    return result
