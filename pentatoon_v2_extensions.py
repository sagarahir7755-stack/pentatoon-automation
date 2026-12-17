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


# Reel 18+ quality locks. Historical Reel 17 packing/prompt bytes stay unchanged.
import json
import re

CHARACTER_CONTRAST_LOCKS = {
    "bekli": {
        "outfit": "Black long-sleeved high-neck cross-laced top, black shorts with yellow studded side stripes, fishnet tights, black/yellow knee pads and black lace-up boots",
        "skin": "Covered torso and arms, small original chest cutout; no added tattoos",
        "hands": "Black wristbands, black nail polish, bare fingers",
        "face": "Long vivid orange wavy hair with small side braids, angular brows, dark eye makeup",
        "exclude": "NO masculine beard, red gloves, grey zipper vest or borrowed tattoos"
    },
    "broklibadsha": {
        "outfit": "Black athletic shorts with white angular stripes, black lace-up boots",
        "skin": "Bare massive torso with large central dark mountain/lightning chest marking; no Roman arm tattoo",
        "hands": "Black padded fingerless gloves on both hands",
        "face": "Blond topknot and shaved sides, thick full blond beard, broad angry brow and jaw",
        "exclude": "NO Roman long dark hair, red glove, cargo pants, or grey zippered vest"
    },
    "bumbaga": {
        "outfit": "Large, stocky muscular build; black braided hair with red beads, black angular face paint, short goatee, red/black bead necklace; dark geometric markings on torso, arms and one lower leg; black elbow sleeves, asymmetric white and black wrist wraps, black cropped trousers with red motifs, black open-toed foot wraps.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "chachacha": {
        "outfit": "Broad muscular build, long highlighted brown hair, brown beard, stern brows; black trunks with silver skull-like geometric crest, black elbow and knee pads, white hand wraps, tall black lace-up boots.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "cobralee": {
        "outfit": "Red, white and gold flame-pattern mask with exposed mouth; matching long open coat with raised collar, gold shoulder trim, red lining, matching trunks, knee pads and white/red/gold tall boots; preserve complete mask and coat.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "eddie": {
        "outfit": "Short swept light-brown hair, thick light-brown beard, blue eyes; black stylized arm markings; white elbow sleeves with red details, white long trousers with red/black graphics and maple-leaf motifs, white/red knee pads and red/black/white lace-up boots.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "eleraat": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "feyrinix": {
        "outfit": "Silver and black angular full-head mask with lime accents, red forehead emblem and open mouth, small dark chin marking; black geometric chest and arm markings; black/silver long tights, white waistband and wrist wraps, black elbow sleeve, black/silver patterned knee pads and boots.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "fonchheena": {
        "outfit": "Black cap, silver pendant, blue denim cargo shorts, black knee pads, lime-laced black shoes",
        "skin": "Preserve reference torso exposure and markings",
        "hands": "Black wristbands",
        "face": "Brown eyes, short dark stubble, warm smile",
        "exclude": "NO long hair, red gloves, grey zipper vest or borrowed tattoos"
    },
    "gandurollins": {
        "outfit": "Fully clothed grey-black zippered vest, matching grey-black pants, knee pads and boots",
        "skin": "Bare arms, no tribal tattoos; torso covered",
        "hands": "Black-grey striped wristbands, bare fingers",
        "face": "Long wavy dark hair, narrower smiling face and trimmed beard",
        "exclude": "NO bare torso, NO tribal tattoos, NO red gloves, NO Roman heavy jaw or beard"
    },
    "gatar": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "jakofattu": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "jogiuso": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "kejetayals": {
        "outfit": "Shoulder-length swept brown hair, trimmed brown beard, blue eyes; blue sleeveless open vest with white/black stripes and star motif, matching blue gloves, elbow sleeves and tights, black knee pads, blue/black shin guards with white lightning marks and black lace-up boots.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "kenowins": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "kodibhai": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "lofi": {
        "outfit": "Smiling dark-skinned muscular character with short black locs tipped blond, short beard, black upper-arm marking; bright turquoise/pink/yellow/orange sleeveless hooded vest with one white shoulder piece, matching tropical-pattern tights, black elbow pads, white wrist tape, pink knee pads and colorful lace-up boots.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "lokandkeys": {
        "outfit": "White low-cut singlet with gold/teal geometric trim, matching short trunks, black-gold pads and boots",
        "skin": "Exposed chest within singlet, retain reference skin and markings",
        "hands": "White hand wraps, black elbow sleeves",
        "face": "Short dense dark curls, close beard, broad stern face",
        "exclude": "NO Roman long hair, red glove, Rollins grey vest"
    },
    "menghusen": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "obadoba": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "pankwa": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "pentabro": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "pentingpappu": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "rogiuso": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "romanbhau": {
        "outfit": "SHIRTLESS bare chest, black cargo trousers, belt and boots",
        "skin": "Right-arm and right-chest geometric tribal tattoo",
        "hands": "Bright red right fingerless glove, black left wrist guard",
        "face": "Long dark hair, heavy beard, strong brows, wider square jaw",
        "exclude": "NO grey vest, zipper, straps or tank top anywhere on chest; NO Rollins face"
    },
    "rudolph": {
        "outfit": "Long wavy swept light-brown hair, clean-shaven smiling face, blue eyes; black wrist wraps, black long tights with hot-pink and silver trim, lightning and wing-like motifs, silver side studs, black/pink lace-up boots with white laces.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "safedsaand": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "sandyviper": {
        "outfit": "Black trunks with red/silver angular S emblem, black knee pads and boots",
        "skin": "Bare torso; geometric markings on both arms and one torso side",
        "hands": "Black wrist wraps",
        "face": "Close-cropped brown hair, raised brows, crooked smile",
        "exclude": "NO long hair, red gloves, zipper vest or borrowed markings"
    },
    "seminobren": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "solocholo": {
        "outfit": "Exact outfit and accessories of own pinned PNG; no borrowed garment",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "taklubos": {
        "outfit": "Bald muscular character, wide emphatic expression, dark geometric marking over one shoulder/chest and small opposite upper-arm marking; black trunks with silver horned motif, black elbow/knee pads, white wrist tape on one wrist and tall black lace-up boots.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    },
    "tinbambroz": {
        "outfit": "Black ribbed tank top, dark blue jeans, black eyelet belt, dark boots",
        "skin": "Tank-covered torso, preserve original exposed skin",
        "hands": "White hand wraps with dark edges",
        "face": "Tousled brown hair, light stubble",
        "exclude": "NO grey zipper vest, red glove, Roman beard, or miniature body"
    },
    "zombista": {
        "outfit": "Bald muscular character with short dark beard; extensive dark geometric arm, torso and one lower-leg markings; plain black trunks, black elbow and knee pads, red/black/white lace-up boots.",
        "skin": "Match own reference torso coverage and exact tattoo placement; do not invent or transfer markings",
        "hands": "Match own reference gloves, wraps and wrist tape only",
        "face": "Match own reference hair, beard, brow, jaw and face shape independently",
        "exclude": "NO facial features, garments, gloves, tattoos or accessories from any other character"
    }
}
FLAT_GROUND = ("All characters stand side-by-side on the exact same horizontal ground plane "
               "at identical 1:1 adult head height; ZERO depth shrinking, ZERO miniature center character.")
STAGE_RANK = {'far-left':0,'LEFT':1,'mid-left':2,'CENTER':3,'mid-right':4,'RIGHT':5,'far-right':6}
ALIASES = {'gandurollins':('rollinwa','rollins','rollin'), 'romanbhau':('romanwa','roman','roman bhau'),
           'tinbambroz':('bambroz','bambrozwa','bambroz bhai'), 'lokandkeys':('lokandkeys','kizbhai','kiz bhai')}
BG_ANGLES = ('CENTER_WIDE','LEFT_TREE_CROP','RIGHT_FENCE_CROP','SOFT_BOKEH_MCU')
TRACKS = ('bgm/cartoon_comedy_1.mp3','bgm/cartoon_comedy_2.mp3','bgm/cartoon_chase_1.mp3')

def subject_crop(path, box=None):
    """Tight alpha crop, or explicitly reviewed crown-to-boot box for opaque PNGs."""
    from PIL import Image
    with Image.open(path) as src:
        im=src.convert('RGBA')
    alpha=im.getchannel('A')
    bounds=alpha.getbbox()
    require(bounds is not None,'Empty character reference')
    if alpha.getextrema()[0] == 255:
        require(isinstance(box,(list,tuple)) and len(box)==4 and all(type(v) is int for v in box),
                'Opaque reference requires reviewed subject_boxes crown-to-boot bounds: '+str(path))
        l,t,r,b=box
        require(0<=l<r<=im.width and 0<=t<b<=im.height,'Invalid reviewed subject box')
        bounds=tuple(box)
    else:
        require(box is None or tuple(box)==bounds,'Transparent reference box must match alpha bounds')
    return im.crop(bounds)

def equal_height_sheet(paths, boxes=None):
    from PIL import Image
    require(2<=len(paths)<=4,'Equal sheet needs two to four characters')
    boxes=boxes or [None]*len(paths)
    require(len(boxes)==len(paths),'Subject box count mismatch')
    images=[subject_crop(p,b) for p,b in zip(paths,boxes)]
    width=1080//len(images); baseline=1500
    height=min(1150,*(int((width-16)*im.height/im.width) for im in images))
    require(height>=1,'Invalid normalized height')
    sheet=Image.new('RGB',(1080,1920),(245,245,245))
    for i,im in enumerate(images):
        w=max(1,round(im.width*height/im.height))
        im=im.resize((w,height),Image.Resampling.LANCZOS)
        # Resampling can erase extremely thin alpha extrema. Do not claim exact alignment if it did.
        require(im.getchannel('A').getbbox()[1::2]==(0,height),'Resized alpha lost crown or boot edge')
        sheet.paste(im,(i*width+(width-w)//2,baseline-height),im)
    return sheet,height,baseline

def derived_png(image, root, folder, key):
    dest=root/'output_production_v2'/folder/(key+'.png')
    dest.parent.mkdir(parents=True,exist_ok=True)
    # Deterministic bytes; never overwrite an unrelated existing derivative.
    import io
    buf=io.BytesIO(); image.save(buf,format='PNG')
    data=buf.getvalue()
    if dest.exists() or dest.is_symlink():
        require(dest.is_file() and not dest.is_symlink() and dest.read_bytes()==data,'Derived PNG collision')
    else:
        with dest.open('xb') as f: f.write(data)
    return dest

def background_crop(bg, mode, root):
    from PIL import Image, ImageFilter
    require(mode in BG_ANGLES,'Invalid background angle')
    with Image.open(bg) as src:
        im=src.convert('RGB')
    # Crops preserve the source geography/axis; they are not new 3D viewpoints.
    w,h=im.size
    # Pinned masters are 941x1672 or 940x1672 (near 9:16, not exact).
    require(abs(w/h-9/16)<.02,'Background must be approximately 9:16')
    factors={'CENTER_WIDE':(1.0,.5,.5),'LEFT_TREE_CROP':(.8,0,.5),
             'RIGHT_FENCE_CROP':(.8,1,.5),'SOFT_BOKEH_MCU':(.7,.5,.35)}
    scale,x,y=factors[mode]; unit=min(w//9,h//16); u=max(1,int(unit*scale))
    cw,ch=u*9,u*16; l=round((w-cw)*x); t=round((h-ch)*y)
    im=im.crop((l,t,l+cw,t+ch)).resize((unit*9,unit*16),Image.Resampling.LANCZOS)
    if mode=='SOFT_BOKEH_MCU': im=im.filter(ImageFilter.GaussianBlur(max(1,w/180)))
    key=hashlib.sha256(b'pentatoon-bg-crop-v1\0'+mode.encode()+b'\0'+Path(bg).read_bytes()).hexdigest()
    return derived_png(im,root,'background_anchors',key)

def pack_quality18(scene, roster, bg, root):
    refs=[roster[x] for x in scene['visible']]
    derived=background_crop(bg,scene['background_angle'],root)
    if len(refs)<=2: return refs+[derived]
    ordered=sorted(scene['visible'],key=lambda x:SLOTS.index(scene['continuity']['sides'][x]))
    boxes=[scene.get('subject_boxes',{}).get(x) for x in ordered]
    refs=[roster[x] for x in ordered]
    sheet,_,_=equal_height_sheet(refs,boxes)
    key=hashlib.sha256(b'pentatoon-equal-height-v2\0'+json.dumps(boxes).encode()+b'\0'+b''.join(hashlib.sha256(Path(p).read_bytes()).digest() for p in refs)).hexdigest()
    return [derived_png(sheet,root,'composite_anchors',key),derived]

def contrast_prompt(scene):
    tags=[]
    for who in scene['visible']:
        require(who in CHARACTER_CONTRAST_LOCKS,'Missing visual lock: '+who)
        lock=CHARACTER_CONTRAST_LOCKS[who]
        side=scene['continuity']['sides'][who]
        tags.append(side+' '+who+': '+'; '.join(lock.values()))
    return 'Identity isolation (each character only its own reference): '+' | '.join(tags)+'.'

def addressed(turn, roster):
    """Conservative vocative detection, plus explicit addressee metadata."""
    text=turn['text'].casefold()
    targets=set()
    explicit=turn.get('addressee')
    if explicit is not None:
        require(explicit in roster and explicit!=turn['speaker'],'Invalid dialogue addressee')
        targets.add(explicit)
    for who in roster:
        if who==turn['speaker']: continue
        for alias in (who,*ALIASES.get(who,())):
            token=r'(?<!\w)'+re.escape(alias.casefold())+r'(?!\w)'
            if re.search(r'(?:^|(?:are|arre|oye|sun|ae|o)\s+)'+token+r'(?=\s|[,!?]|$)',text) or re.search(token+r'\s+(?:bhai|bhau|ji)\b|'+token+r'\s*[,!]',text):
                targets.add(who)
    return targets

def validate_quality18(story, roster):
    require(set(roster)==set(CHARACTER_CONTRAST_LOCKS),'Visual lock registry must match canonical roster')
    scenes=story['scenes']; cast=set(story['cast']); previous_angle=None; stages={}
    for i,s in enumerate(scenes):
        visible=set(s['visible']); prompt=s['prompt']; c=s['continuity']
        stage=s.get('stage_positions',{})
        require(isinstance(stage,dict) and set(stage)<=cast and all(v in STAGE_RANK for v in stage.values()) and len(set(stage.values()))==len(stage),'Invalid stage_positions')
        for who,slot in stage.items():
            k=(c['stage'],who)
            require(k not in stages or stages[k]==slot,'Inconsistent stage_positions after cutaway')
            stages[k]=slot
            if who in visible:
                actual=c['sides'][who]
                # Canonical stage LEFT/CENTER/RIGHT survives group-to-solo reframing.
                compatible={'LEFT':('far-left','mid-left'),'CENTER':('mid-left','mid-right'),
                            'RIGHT':('mid-right','far-right')}
                require(slot==actual or (len(visible)>2 and actual in compatible.get(slot,())) or
                        (len(visible)<=2 and slot in compatible.get(actual,()) and actual!='CENTER'),
                        'stage_positions contradicts continuity')
        require(set(s.get('subject_boxes',{}))<=visible,'Subject box for nonvisible character')
        require(s.get('composite_layout') in (None,'equal_adult_baseline'),'Unsupported Reel 18+ composite layout')
        targets=set()
        for turn in s['dialogue_turns']:
            found=addressed(turn,roster)
            require(found<=cast,'Addressed character outside approved story cast')
            targets|=found
            for who in found-visible:
                adjacent=[scenes[j] for j in (i-1,i+1) if 0<=j<len(scenes)]
                require(s.get('offscreen_addressed_ok') is True and any(who in a['visible'] and a['continuity']['kind']=='reaction' and a.get('reacts_to_scene')==s['number'] for a in adjacent),'Addressed character absent without adjacent reaction: '+who)
        if len(visible)==1 and (s['dialogue_turns'] or c['kind']=='reaction'):
            require('eyeline_target' in s,'Solo dialogue/reaction must declare eyeline_target (null for true monologue)')
            who=next(iter(visible)); target=s['eyeline_target']
            require(not targets or targets=={target},'Solo address must match eyeline_target')
            if target is not None:
                require(target!=who and target in stage and who in stage,'Solo eyeline requires speaker and target stage_positions')
                direction='screen-RIGHT' if STAGE_RANK[stage[who]]<STAGE_RANK[stage[target]] else 'screen-LEFT'
                require(s.get('eyeline_direction')==direction,'Solo eyeline direction contradicts stage_positions: '+who)
                opposite='left' if direction=='screen-RIGHT' else 'right'
                require(not re.search(r'(?:face[sd]?|look(?:s|ing)?|gaze[sd]?|eyes|off-camera|profile|3/4)[^.;,]{0,30}\b(?:screen[- ]?)?'+opposite+r'\b',prompt,re.I),'Prompt contains contradictory solo eyeline')
                require(direction.casefold() in prompt.casefold(),'Actual prompt must contain eyeline_direction')
            else:
                require(s.get('eyeline_direction') is None,'Monologue cannot have a character-directed eyeline without target')
        if s.get('allow_fourth_wall') is not True:
            require(not re.search(r'\b(?:look(?:s|ing)?|stare[sd]?|gaze[sd]?|face[sd]?)\s+(?:directly\s+)?(?:at|into|toward)\s+(?:the\s+)?(?:camera|lens)\b',re.sub(r'\b(?:no|never|do not|must not)\s+[^.;,]{0,70}', '',prompt,flags=re.I),re.I),'Direct camera eye contact forbidden')
        mode=s.get('background_angle')
        require(mode in BG_ANGLES,'Reel 18+ requires approved background_angle')
        require(mode!=previous_angle,'Consecutive static background framing repeated')
        previous_angle=mode
        # Preserve the exact approved dialogue; prevent repeat instructions in the generated prompt.
        s['prompt']=prompt+'\n'+contrast_prompt(s)
        if len(visible)>1:
            s['prompt']+='\n'+FLAT_GROUND+' This is standing-height guidance; preserve approved falling/running poses.'
        s['prompt']+='\nBackground crop '+mode+': same village geography, lighting and screen axis; no mirror. Speak each approved dialogue turn exactly once, in order, with ZERO duplicate words or lines beyond the approved text; no ad-lib.'
    return True
