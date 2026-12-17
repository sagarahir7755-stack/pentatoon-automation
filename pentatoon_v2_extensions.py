"""Opt-in local extensions. No network or provider calls."""
from pathlib import Path
import hashlib
import math

DURATIONS=(3,5,6,7,8,10)
SHOTS={'REACTION_SOLO':1,'REACTION_DOUBLE':2,'GROUP_3_4':(3,4)}
ZOOMS={'DIALOGUE_BREATH','REACTION_ZOOM_IN','REACTION_ZOOM_OUT','FIGHT_COMEDY_ZOOM'}
SLOTS=('far-left','mid-left','mid-right','far-right')

def require(ok,msg):
    if not ok: raise ValueError(msg)

def validate(scene, roster):
    vis=scene['visible']; n=len(vis); shot=scene.get('shot_type'); mode=scene.get('camera_zoom_mode')
    require(1<=n<=4 and len(set(vis))==n and set(vis)<=set(roster),'Invalid cast: use 1–4 distinct current roster characters')
    require(shot is None or shot in SHOTS,'Invalid shot_type')
    require(mode is None or mode in ZOOMS,'Invalid camera_zoom_mode')
    if shot in ('REACTION_SOLO','REACTION_DOUBLE'):
        require(n==SHOTS[shot],'Reaction cast count mismatch')
    if n>2 or shot=='GROUP_3_4':
        require(n in (3,4) and shot=='GROUP_3_4','Group requires GROUP_3_4 and 3–4 characters')
        c=scene['continuity']; slots=c['sides']; prompt=scene['prompt'].lower()
        require(set(slots)==set(vis) and len(set(slots.values()))==n and set(slots.values())<=set(SLOTS),'Group needs distinct staggered stage slots')
        require('staggered' in prompt and 'no overlap' in prompt and '9:16' in prompt and 'max-1 active speaker' in prompt,'Group prompt must specify staggered 9:16, no overlap, max-1 active speaker')
        require(c['kind'] in ('dialogue','reaction','other') and not scene.get('impact_intervals'),'Group clips cannot contain fights or chase')
        end=0
        for turn in scene['dialogue_turns']:
            require(end<=turn['start']<turn['end'] and turn['speaker'] in vis,'Group speakers overlap')
            end=turn['end']
            for who in vis:
                if who!=turn['speaker']:
                    require(f'{who.lower()} listens silently with mouth firmly closed and reactive eyebrows' in prompt,'Missing group listener lock: '+who)
        if not scene['dialogue_turns']:
            require('mouths firmly closed' in prompt,'Silent group requires closed mouths')
    require(scene['seconds'] in DURATIONS,'Unsupported native duration')
    reaction_window(scene)
    return True

def reaction_duration(target):
    require(2.5<=target<=3.2,'Reaction target must be 2.5–3.2s')
    return next(d for d in DURATIONS if d>=target)

def reaction_window(scene):
    if 'trim_target_seconds' not in scene: return None
    target=scene['trim_target_seconds']; d=scene['seconds']
    require(scene.get('shot_type') in ('REACTION_SOLO','REACTION_DOUBLE','GROUP_3_4'),'Trim requires reaction shot type')
    require(d==reaction_duration(target),'Set native seconds to '+str(reaction_duration(target))+' for this target')
    require(not scene.get('dialogue_turns') and not scene.get('vocal_intervals') and not scene.get('impact_intervals'),'Reaction trim must be silent and impact-free')
    start=round(scene.get('trim_start_seconds',0)*24); count=round(target*24)
    require(start>=0 and start+count<=d*24,'Reaction trim outside native clip')
    return start,start+count

def parts(scene, existing):
    window=reaction_window(scene)
    if window is None: return existing
    require(all(b-a==c for a,b,c in existing),'Reaction trim cannot combine with action retiming')
    a,b=window
    return [(a,b,b-a)]

def pack(scene, roster, bg, root):
    validate(scene,roster)
    refs=[roster[x] for x in scene['visible']]
    if len(refs)<=2: return refs+[bg]
    from PIL import Image, ImageOps
    ordered=sorted(scene['visible'],key=lambda x:SLOTS.index(scene['continuity']['sides'][x]))
    if scene.get('composite_layout') == 'equal_adult_baseline':
        require(len(ordered)==3 and set(ordered)=={'gandurollins','tinbambroz','romanbhau'},'Equal adult layout cast mismatch')
        key=hashlib.sha256(b'pentatoon-equal-baseline-v1'+b''.join(Path(roster[x]).read_bytes() for x in ordered)).hexdigest()
        folder=root/'output_production_v2'/'composite_anchors'; folder.mkdir(parents=True,exist_ok=True)
        dest=folder/(key+'.png')
        sheet=Image.new('RGB',(1080,1920),(235,235,235))
        images=[]
        for x in ordered:
            with Image.open(roster[x]) as src:
                im=src.convert('RGBA')
                box=im.getbbox()
                require(box is not None,'Empty character reference')
                images.append(im.crop(box))
        ratios=[.95 if x=='tinbambroz' else 1.0 for x in ordered]
        height=min(1150,*(344*im.height/im.width/r for im,r in zip(images,ratios)))
        for i,(im,r) in enumerate(zip(images,ratios)):
            h=round(height*r)
            im=im.resize((round(im.width*h/im.height),h),Image.Resampling.LANCZOS)
            sheet.paste(im,(i*360+(360-im.width)//2,1500-h),im)
        sheet.save(dest)
        return [dest,bg]
    key=hashlib.sha256(b'pentatoon-composite-v2'+b''.join(Path(roster[x]).read_bytes() for x in ordered)).hexdigest()
    folder=root/'output_production_v2'/'composite_anchors'; folder.mkdir(parents=True,exist_ok=True)
    dest=folder/(key+'.png')
    sheet=Image.new('RGB',(1080,1920),(235,235,235))
    width=1080//len(ordered)
    for i,x in enumerate(ordered):
        with Image.open(roster[x]) as src:
            im=ImageOps.contain(src.convert('RGBA'),(width-16,1150),Image.Resampling.LANCZOS)
            y=320+(i%2)*150
            sheet.paste(im,(i*width+(width-im.width)//2,y),im)
    sheet.save(dest)
    return [dest,bg]

def zoom_filter(scene,frames,index,hits=()):
    mode=scene.get('camera_zoom_mode')
    if mode is None: return None
    require(mode in ZOOMS,'Invalid camera_zoom_mode')
    p=f'min(1,on/{max(1,frames-1)})'
    if mode=='DIALOGUE_BREATH': z=f'1+0.045*{p}' if index%2 else f'1.045-0.045*{p}'
    elif mode=='REACTION_ZOOM_IN': z=f'1+0.20*(1-pow(1-min(1,on/8),3))'
    elif mode=='REACTION_ZOOM_OUT': z=f'1+0.20*pow(1-{p},2)'
    else:
        # Existing hit filter supplies 7% punch, shake and flash; extra pullback only on confirmed hits.
        terms=[f'if(gte(on,{round(t*24)}),0.10*max(0,1-(on-{round(t*24)})/12),0)' for t in hits]
        z='1+max('+','.join(terms+['0'])+')' if terms else '1'
        if len(terms)>1: z='1+'+ '+'.join(terms)
        z=f'min(1.10,{z})'
    return f",scale=1440:2560,zoompan=z='{z}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s=720x1280:fps=24,setsar=1"
