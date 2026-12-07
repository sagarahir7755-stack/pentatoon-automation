"""Reel 3 free-only preparation. No API requests, credentials or paid mode."""
import base64
import hashlib
import json
from PIL import Image, ImageChops
from asset_catalog import ROOT, WATERMARK, character_path, choose_background, validate_catalog
import generate_test_reel as core
from generate_reel import synthetic_preflight

OUT = ROOT / "output_reel_3_preflight"
MANIFEST = ROOT / "reels" / "reel_3_manifest.json"
GAP, MARGIN = 160, 48
WHITE = (255,255,255)

def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def read_rgb(path):
    with Image.open(path) as im:
        if im.format != "PNG" or im.mode != "RGB":
            raise ValueError(f"Expected original RGB PNG: {path.name}; no automatic conversion")
        im.load()
        return im.copy(), im.info.get("icc_profile"), im.info.get("gamma"), im.info.get("srgb")

def build_and_verify_sheet():
    left,right=character_path("jogiuso"),character_path("rogiuso")
    before={p.name:sha256(p) for p in (left,right)}
    a,pa,ga,sa=read_rgb(left)
    b,pb,gb,sb=read_rgb(right)
    if (pa,ga,sa)!=(pb,gb,sb):
        raise RuntimeError("Source color profiles differ; manual color-preserving review needed")
    width=a.width+b.width+GAP+2*MARGIN
    height=max(a.height,b.height)+2*MARGIN
    xy1=(MARGIN,MARGIN)
    xy2=(MARGIN+a.width+GAP,MARGIN)
    canvas=Image.new("RGB",(width,height),WHITE)
    canvas.paste(a,xy1)
    canvas.paste(b,xy2)
    target=OUT/"jogiuso_rogiuso_combined.png"
    options={"icc_profile":pa} if pa else {}
    if ga is not None or sa is not None:
        from PIL.PngImagePlugin import PngInfo
        import struct
        info=PngInfo()
        if ga is not None:
            info.add(b"gAMA",struct.pack(">I",round(ga*100000)))
        if sa is not None:
            info.add(b"sRGB",bytes([sa]))
        options["pnginfo"]=info
    canvas.save(target,format="PNG",**options)
    with Image.open(target) as final:
        final.load()
        assert final.mode=="RGB" and final.size==(width,height)
        assert final.info.get("icc_profile")==pa
        assert final.info.get("gamma")==ga and final.info.get("srgb")==sa
        for im,xy in ((a,xy1),(b,xy2)):
            crop=final.crop((xy[0],xy[1],xy[0]+im.width,xy[1]+im.height))
            if ImageChops.difference(crop,im).getbbox() is not None:
                raise RuntimeError("Source pixels changed")
        gap=final.crop((MARGIN+a.width,0,xy2[0],height))
        assert gap.getextrema()==((255,255),(255,255),(255,255))
    assert before=={p.name:sha256(p) for p in (left,right)}
    report={"sheet":target.name,"size":[width,height],"gap_px":GAP,"margin_px":MARGIN,
            "left":{"character":"jogiuso","source":str(left.relative_to(ROOT)),"size":list(a.size),"origin":list(xy1),"sha256":before[left.name]},
            "right":{"character":"rogiuso","source":str(right.relative_to(ROOT)),"size":list(b.size),"origin":list(xy2),"sha256":before[right.name]},
            "pixel_identical":True,"source_files_unchanged":True,"gap_is_plain_white":True,"sheet_sha256":sha256(target),
            "note":"Pixel/layout checks only, not model identity retention or provider acceptance."}
    (OUT/"sheet_validation.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    core.log("REEL3_SHEET_OK "+json.dumps(report))
    return target

def validate_prompts(sheet):
    m=json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert m["status"]=="preflight_only" and m["paid_authorized"] is False
    assert m["reel"]==3 and m["model"]==core.MODEL and m["clip_seconds"]==10 and m["scene_count"]==3
    assert m["aspect_ratio"]=="9:16" and m["resolution"]=="720p"
    assert m["cast"]==["obadoba","jogiuso","rogiuso"] and m["reference_strategy"]=="reel3_static_pair"
    assert m["sheet"]=={"left":"jogiuso","right":"rogiuso","gap_px":GAP,"margin_px":MARGIN,"background_rgb":list(WHITE)}
    assert m["background"]=="village_bg6.png" and m["watermark"]=="assets/logo.png"
    refs=[character_path("obadoba"),sheet,choose_background(filename=m["background"])]
    assert len(set(refs))==3
    for p in refs+[WATERMARK]:
        core.run("ffmpeg","-hide_banner","-loglevel","error","-xerror","-threads","1","-i",p,"-frames:v","1","-f","null","-")
    mapping=("Image A / Reference 1: Obadoba, screen LEFT. "
             "Image B / Reference 2: combined static sheet; LEFT member is Jogiuso, screen CENTER-RIGHT; "
             "RIGHT member is Rogiuso, screen FAR RIGHT. Separate identities, never merge or swap. "
             "Image C / Reference 3: original village_bg6, fixed background. "
             "Sheet layout is only for identity mapping, not final scene positions.")
    voices="Original voices: "+"; ".join(f"{n}: {v}" for n,v in m["voices"].items())+"."
    assert [s["number"] for s in m["scenes"]]==[1,2,3]
    assert [s["speaker"] for s in m["scenes"]]==["jogiuso","rogiuso","obadoba"]
    summaries=[]
    for s in m["scenes"]:
        assert '"'+s["dialogue"]+'"' in s["prompt"]
        prompt="\n".join((mapping,m["common_prompt"],core.EYE_CONTACT_RULE,core.CONTINUITY_RULE,voices,s["prompt"]))
        assert "strictly NO looking at the camera" in prompt and "10-second" in prompt
        body={"model":core.MODEL,"input":[core.image_part(p) for p in refs]+[{"type":"text","text":prompt}],
              "store":True,"background":False,
              "response_format":{"type":"video","duration":"10s","aspect_ratio":"9:16","resolution":"720p","delivery":"uri"}}
        assert [i["type"] for i in body["input"]]==["image","image","image","text"]
        for part,path in zip(body["input"][:3],refs):
            assert hashlib.sha256(base64.b64decode(part["data"],validate=True)).hexdigest()==sha256(path)
        (OUT/f"clip_{s['number']}_prompt.txt").write_text(prompt,encoding="utf-8")
        summaries.append({"clip":s["number"],"speaker":s["speaker"],"dialogue":s["dialogue"],"image_count":3,
                          "response_format":body["response_format"],"prompt_sha256":hashlib.sha256(prompt.encode()).hexdigest()})
    (OUT/"payload_validation.json").write_text(json.dumps({"references":[str(p.relative_to(ROOT)) for p in refs],"clips":summaries,"network_requests":0,"paid_authorized":False},ensure_ascii=False,indent=2),encoding="utf-8")
    (OUT/"manifest_snapshot.json").write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding="utf-8")
    core.log("REEL3_PAYLOAD_OK: all three prompts, exactly three image inputs, 10s; locally constructed only")

def main():
    validate_catalog()
    OUT.mkdir(parents=True,exist_ok=True)
    sheet=build_and_verify_sheet()
    validate_prompts(sheet)
    synthetic_preflight()
    core.log("REEL3_FREE_PREFLIGHT_OK: sheet pixel checks, local payloads and 30s synthetic stitching; paid execution disabled")

if __name__=="__main__":
    main()
