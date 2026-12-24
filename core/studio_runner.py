"""v2 orchestration. Preserves asset, manual approval, provenance and Telegram gates."""
from __future__ import annotations
import argparse
from dataclasses import asdict
from copy import deepcopy
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
from core import legacy_seedance as legacy
from core.studio_common import *
from core.script_validator import validate_script,validate_retention,reel_limits
from core.camera_director import SHOTS
from core.motion_rules import speed_for
from core.prompt_compiler import compile_seedance_prompt
from core.seedance_client import FalClient,route,add_continuity,MODELS
from core.audio_engine import AudioEngine,voice_settings,voice_quality_gate,list_voices
from core.lipsync_engine import clip_timing,pad_lipsync_audio,lipsync_payload,hard_trim,SYNCS
from core.cache_manager import SceneCache,scene_input_hash
from core.ffmpeg_master import scene_audio,pace_scene,finish_scene,finish_reel,storyboard_card,storyboard_video
from core.qa_gate import run_qa

TEMPLATE='reels/template_seedance_reel.json'


def validate(manifest,registry,entries):
    table=legacy.voices(registry)
    m,warnings=validate_script(manifest,{k:v.get('voice_profile', v['public_name']) for k,v in table.items()})
    if m.get('require_distinct_hindi_voices'):
        chosen = voice_quality_gate(m['scenes'], registry, mode='full_paid', allow_auto_voices=False)
        from core.voice_registry import approved_hindi_profile
        require(all(approved_hindi_profile(row) for row in chosen.values())
                and len({row['voice_id'] for row in chosen.values()}) == len(chosen),
                'Every reel speaker requires a distinct manually locked Hindi voice')
    for title in m.get('telegram_titles',[]): legacy.clean_title(title)
    require(len(m.get('telegram_titles',[]))==3,'Exactly three clean titles required')
    music=m['bgm_config'];fallback=music.get('fallback',registry['fallback_bgm'])
    require(music['source'] in ('repository','elevenlabs') and fallback in entries and fallback.startswith('bgm/cartoon_comedy_'),'Invalid pinned comedy BGM')
    used={fallback};profiles=read_json(ROOT/'character_profiles.json')['characters']
    approved=set(m.get('explicitly_requested_characters',[]))
    require(approved<=legacy.SPECIAL,'Invalid character opt-in')
    for scene in m['scenes']:
        require(not (set(scene['cast']) & legacy.SPECIAL)-approved,'Explicit opt-in required for special character')
        bg='backgrounds/'+scene['background'].removeprefix('backgrounds/')
        require(bg in entries and bg.startswith('backgrounds/'),'Unknown background')
        scene['reference_specs']=[{'path':project_path(bg),'role':'background'}];used.add(bg)
        for key in scene['cast']:
            path=legacy.character_path(key)
            used.add(path.relative_to(ROOT).as_posix())
            identity=legacy.CHARACTER_CONTRAST_LOCKS.get(key,profiles.get(key,{}).get('visual_profile') or
                'Preserve the exact original legacy reference face, hair, complete costume, proportions and accessories')
            require('gandu' not in identity.casefold(),'Restricted name in identity profile')
            scene['reference_specs'].append({'path':path,'role':'character','slug':key,'identity':identity})
        voice_settings(scene);route(scene)
    require(m.get('asset_pins')=={key:entries[key]['sha256'] for key in used},'Asset pins must exactly cover used references and fallback BGM')
    return m,warnings


def binding(path,mode,manifest,allow_auto=False,regenerate=()):
    return {'mode':mode,'resume':os.getenv('RESUME_RUN_ID',''),'repo':os.getenv('GITHUB_REPOSITORY'),
            'run':os.getenv('GITHUB_RUN_ID'),'commit':os.getenv('GITHUB_SHA'),
            'manifest':file_hash(path),'registry':file_hash(ROOT/'config/voices.json'),
            'rules':legacy.RULES_BLOB,'reel_id':manifest['reel_id'],'allow_auto_voices':allow_auto,
            'regenerate':list(regenerate),
            # Gate includes source files; cache generation keys deliberately do not.
            'preflight_code':input_hash({str(p.relative_to(ROOT)):file_hash(p) for p in sorted((ROOT/'core').glob('*.py'))}),
            'preflight_config':input_hash({str(p.relative_to(ROOT)):file_hash(p) for p in sorted((ROOT/'config').glob('*.json'))}),
            'endpoint':os.getenv('FAL_MODEL_ENDPOINT') or MODELS['standard']}


def require_manual(b,paid=True):
    require(b['repo']=='sagarahir7755-stack/pentatoon-automation' and
            os.getenv('GITHUB_EVENT_NAME')=='workflow_dispatch' and os.getenv('GITHUB_REF')=='refs/heads/main' and
            os.getenv('GITHUB_RUN_ATTEMPT')=='1' and b['run'] and
            b['commit']==run('git','-C',ROOT,'rev-parse','HEAD').stdout.decode().strip(),'Fresh manual main workflow required')
    if paid:require(os.getenv('REEL_PRO_APPROVED')=='true','Explicit approve_paid required')


def delivery_manifest(m,registry):
    import telegram_delivery_v21 as telegram
    cast=sorted({k for s in m['scenes'] for k in s['cast']})
    payload={'reel':21,'reel_id':m['reel_id'],'cast':cast,'final_dimensions':[1080,1920],
             'telegram_delivery':{'schema_version':2,'editorial_review':True,
             'public_names':{k:registry['voices'][k]['public_name'] for k in cast},
             'titles':dict(zip(telegram.PLATFORMS,m['telegram_titles']))}}
    telegram.minimal_titles(payload)
    return payload


def scene_author_key(scene):
    """Keep old resume hashes stable when no extended directing fields are used."""
    fields=('characters','background','background_crop_mode','screen_positions','speaker','dialogue','tts_text',
            'visual_prompt','action_type','shot_type','emotion','voice_override','video_tier','lipsync_mode',
            'continuity_from_prev','end_tail_sec','target_duration_sec','props','resolved_props','resolved_sfx','visual_beat','lighting_lock')
    optional=('seedance_tier','blocking_transition','active_motion','chase_mode','pursuers','runner','slapstick_mode','contact_prop')
    return input_hash({**{k:scene.get(k) for k in fields}, **{k:scene[k] for k in optional if k in scene}})


def assemble(m,registry,root,cache,*,fixture=False,preview=False,sfx_cache_root=None):
    engine=AudioEngine(cache,registry,fixture,sfx_cache_root=sfx_cache_root)
    fal=None if fixture or preview else FalClient(cache)
    plans=[]
    # Check author generation changes before a missing/new audio stage can incur a charge.
    for scene in m['scenes']:
        author_key=scene_author_key(scene)
        old=cache.data.get('author_inputs',{}).get(str(scene['scene_id']))
        require(not old or old==author_key or scene['scene_id'] in cache.regenerate,
                f'Scene {scene["scene_id"]} generation inputs changed; select regenerate_scenes before spending')
        cache.data.setdefault('author_inputs',{})[str(scene['scene_id'])]=author_key
    cache.flush()
    # Measure ALL real speech and resolve ALL timing before spending on any video.
    for scene in m['scenes']:
        folder=root/f'scene_{scene["scene_id"]:03d}';folder.mkdir(exist_ok=True)
        voice,active=engine.speech(scene,folder)
        timing=clip_timing(scene,active)
        validate_retention(scene,timing.rendered_sec)
        effects=engine.effects(scene,folder,timing)
        plans.append((scene,folder,voice,timing,effects))
    total=sum(p[3].rendered_sec for p in plans)
    low, high = reel_limits(m)[1]
    require(low<=total<=high,f'Measured reel outside {low}–{high} seconds; revise lines/scene targets before Seedance')
    music=engine.music(m,root,total)
    clips=[];previous=None
    for scene,folder,voice,timing,effects in plans:
        refs=scene['reference_specs']
        if scene['continuity_from_prev'] and previous and not preview:
            frame=folder/'continuity.png'
            bridge_key=input_hash([file_hash(previous[0]),previous[1]])
            row=cache.data.get('auxiliary',{}).get(cache.name(frame))
            if row and row.get('source_key')==bridge_key and scene['scene_id'] not in cache.regenerate:
                require(file_hash(frame)==row['sha256'],'Changed continuity guide')
                refs=[*refs,{'path':frame,'role':'continuity'}]
                note='restored original continuity guide'
            else:
                refs,note=add_continuity(refs,previous[0],frame,trim_end=previous[1])
                if frame.exists():
                    cache.data.setdefault('auxiliary',{})[cache.name(frame)]={'sha256':file_hash(frame),'source_key':bridge_key}
                    cache.flush()
            save_json(folder/'bridge.json',{'note':note,'source_sha256':file_hash(previous[0])})
        descriptors=[{**r,'url':str(r['path'])} for r in refs]
        prompt=compile_seedance_prompt(scene,[r['url'] for r in descriptors],descriptors,timing)
        vid=registry['voices'][scene['speaker']]['voice_id'] if scene.get('speaker') else None
        key=scene_input_hash(reference_hashes=[file_hash(r['path']) for r in refs],compiled_prompt=prompt,
             tts_text=scene.get('tts_text',''),voice_id=vid,emotion_settings=voice_settings(scene) if vid else {},
             seedance_tier=route(scene),lipsync_mode=scene['lipsync_mode'],end_tail_sec=timing.end_tail_sec,
             duration=timing.provider_duration,endpoint=route(scene))
        # Preview has no generated continuity frame. Paid stage keys remain independently verifiable.
        if not preview:cache.scene(scene['scene_id'],key)
        save_json(folder/'compiled_prompt.json',{'prompt':prompt,'reference_slots':[
            {'role':r['role'],'sha256':file_hash(r['path'])} for r in refs],'endpoint':route(scene)})
        save_json(folder/'timing.json',asdict(timing)|{'rendered_sec':timing.rendered_sec})
        if preview:
            card=storyboard_card(scene,refs,timing,folder)
            source=storyboard_video(card,timing,folder/'storyboard_source.mp4')
        elif fixture:
            source=folder/'synthetic.mp4'
            ff('-f','lavfi','-i',f'testsrc2=s=720x1280:r=30:d={timing.provider_duration}',
               '-c:v','libx264','-threads',2,'-preset','ultrafast',source)
        else:
            source=fal.generate(scene,refs,timing,folder)
            if scene['lipsync_mode']!='off' and voice:
                padded=pad_lipsync_audio(voice,folder/'lipsync_input.wav',timing)
                endpoint=SYNCS[scene['lipsync_mode']]
                sync_key=input_hash([endpoint,file_hash(source),file_hash(padded),scene['cast'],scene['speaker']])
                raw=source
                source=fal.job(endpoint,lambda:lipsync_payload(scene,fal.upload(raw),fal.upload(padded)),folder/'synced.mp4',sync_key)
        if not fixture and not preview and (scene['action_type']=='slapstick' or scene.get('active_motion')):
            from types import SimpleNamespace
            at=scene.get('visual_beat',{}).get('at_sec')
            require(number(at,0,timing.native_trim_sec),'Slapstick needs a declared contact timestamp')
            evidence=legacy.motion_evidence(source,SimpleNamespace(at=at))
            save_json(folder/'motion_evidence.json',evidence)
            if not evidence['confirmed']:
                # Preserve the proven rule: do not score a contact that has no motion evidence.
                effects=[]
                scene=deepcopy(scene)
                scene['camera_fx']=[c for c in scene['camera_fx'] if c['type']!='impact_shake']
                print(f'Scene {scene["scene_id"]}: uncertain impact omitted; visual review required',flush=True)
        native_audio=scene_audio(scene,timing,voice,effects,music,folder)
        trimmed=hard_trim(source,native_audio,folder/'trimmed.mkv',timing)
        # Bridge extracts from the audio-locked clean trim, before camera FX or watermark.
        previous=(source,timing.native_trim_sec)
        paced=pace_scene(trimmed,scene,timing,folder/'paced.mov',fixture=fixture or preview)
        clips.append(finish_scene(paced,folder/'scene.mp4'))
    timings=[p[3] for p in plans]
    final,light=finish_reel(clips,m['scenes'],timings,root,ROOT/'assets/logo.png' if m.get('watermark',True) else None,
                            fixture=fixture or preview,preview=preview,cinema_finish=m.get('cinema_finish',True),
                            programs=[folder/'program_paced.wav' for _,folder,*_ in plans],
                            voice_keys=[folder/'dialogue_paced.wav' for _,folder,*_ in plans])
    report=run_qa(m['scenes'],clips,final,root,storyboard=preview,light=light)
    if not preview:
        # Stable old output filename remains a byte-identical full-HD compatibility alias.
        shutil.copyfile(final,root/'polish_1080.mp4')
    return final,report


def preflight(m,registry,b,pins_only=False):
    import telegram_delivery_v21 as telegram
    require(not pins_only,'Studio v2 full preflight requires local assets; legacy --git-pins-only remains available for v1')
    workflow=(ROOT/'.github/workflows/pentatoon_seedance_core.yml').read_text()
    import yaml
    data=yaml.safe_load(workflow)
    trigger=data.get('on',data.get(True))
    require(set(trigger)=={'workflow_dispatch'},'Core workflow must be manual-only')
    inputs=trigger['workflow_dispatch']['inputs']
    require(inputs['approve_paid']['default'] is False and inputs['allow_auto_voices']['default'] is False and
            inputs['run_mode']['default']=='dry_run','Unsafe workflow defaults')
    if os.getenv('GITHUB_ACTIONS')=='true':require(not any(os.getenv(k) for k in legacy.PROVIDER_KEYS+legacy.DELIVERY_KEYS),'Preflight must be credential-free')
    with tempfile.TemporaryDirectory(prefix='pentatoon_studio_v2_') as tmp:
        root=Path(tmp);cache=SceneCache(root)
        try:
            final,report=assemble(deepcopy(m),registry,root,cache,fixture=True)
            telegram.minimal_mock_check(delivery_manifest(m,registry),final,root)
        finally:
            # Keep review evidence even when the offline fixture itself trips QA.
            for filename in ('qa_report.json','qa_contact_sheet.jpg','audio_qa.json','cover_frame.jpg'):
                if (root/filename).is_file():shutil.copyfile(root/filename,BUILD/('fixture_'+filename))
    save_json(BUILD/'preflight.json',b)
    lines=['|Scene|Shot|Tier|Lip-sync|Crop|','|---|---|---|---|---|']
    lines += [f'|{s["scene_id"]}|{s["shot_type"]}|{route(s)}|{s["lipsync_mode"]}|{s["background_crop_mode"]}|' for s in m['scenes']]
    (BUILD/'shot_plan.md').write_text('\n'.join(lines)+'\n')
    print('OFFLINE FULL PREFLIGHT PASS — local FFmpeg, media QA, contact sheet and mock Telegram; no API requests',flush=True)


def main(argv=None):
    parser=argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('--manifest','--manifest-path',default=TEMPLATE)
    parser.add_argument('--run-mode',choices=('dry_run','list_voices','audio_preview','full_paid'),default=os.getenv('RUN_MODE','dry_run'))
    parser.add_argument('--allow-auto-voices',action='store_true',default=os.getenv('ALLOW_AUTO_VOICES','false').lower()=='true')
    parser.add_argument('--regenerate-scenes','--regenerate_scenes',default=os.getenv('REGENERATE_SCENES',''))
    parser.add_argument('--git-pins-only',action='store_true')
    mode=parser.add_mutually_exclusive_group()
    for flag in ('--dry-run','--approve-paid','--check-delivery','--deliver-artifact','--list-voices'):mode.add_argument(flag,action='store_true')
    args=parser.parse_args(argv)
    BUILD.mkdir(parents=True,exist_ok=True)
    require(BUILD.resolve()==BUILD,'Unsafe build directory')
    require(legacy.integrity.pins((ROOT/'PRODUCTION_RULES.md').read_bytes())['git_blob']==legacy.RULES_BLOB,'Rules blob pin mismatch')
    if args.list_voices or args.run_mode=='list_voices' and not args.dry_run:
        b={'repo':os.getenv('GITHUB_REPOSITORY'),'run':os.getenv('GITHUB_RUN_ID'),'commit':os.getenv('GITHUB_SHA')}
        require_manual(b,paid=False)
        list_voices(BUILD/'available_voices.json')
        return
    require(re.fullmatch(r'reels/[A-Za-z0-9_-]+\.json',args.manifest),'Use committed reels/ JSON path')
    path=project_path(args.manifest);manifest=read_json(path);registry=read_json(ROOT/'config/voices.json')
    resume=os.getenv('RESUME_RUN_ID','')
    require(not resume or re.fullmatch(r'[1-9][0-9]{0,19}',resume),'Invalid resume_run_id')
    text=args.regenerate_scenes.strip();ids=[]
    if text:
        require(resume and re.fullmatch(r'[1-9][0-9]*(?: *, *[1-9][0-9]*)*',text),'regenerate_scenes requires resume_run_id and scene IDs')
        ids=[int(x) for x in text.split(',')]
        require(len(ids)==len(set(ids)) and set(ids)<={s['scene_id'] for s in manifest['scenes']},'Invalid repair selection')
    b=binding(path,args.run_mode,manifest,args.allow_auto_voices,ids)
    entries=legacy.inventory(False)
    m,warnings=validate(manifest,registry,entries)
    # A regenerated continuity input changes its downstream paid scene inputs.
    for s in m['scenes']:
        if s['continuity_from_prev'] and s['scene_id']-1 in ids:
            require(s['scene_id'] in ids,'Explicitly include linked successor in regenerate_scenes: '+str(s['scene_id']))
    for warning in warnings:print('WARNING:',warning)
    if args.dry_run or args.run_mode=='dry_run' and not (args.approve_paid or args.check_delivery or args.deliver_artifact):
        preflight(m,registry,b,args.git_pins_only)
        return
    require(args.run_mode in ('audio_preview','full_paid'),'Select a production mode')
    require_manual(b)
    require(read_json(BUILD/'preflight.json')==b,'Missing or stale full preflight')
    require(run('git','-C',ROOT,'rev-parse','HEAD:'+args.manifest).stdout.decode().strip()==legacy.integrity.pins(path.read_bytes())['git_blob'],'Manifest differs from committed story')
    preview=args.run_mode=='audio_preview';output=BUILD/('audio-preview.mp4' if preview else 'final.mp4')
    if args.deliver_artifact:
        import telegram_delivery_v21 as telegram
        require(read_json(BUILD/'verified.json')==dict(b,final=file_hash(output)),'Unverified/changed final artifact')
        require(read_json(BUILD/'qa_report.json')['pass'],'QA failed')
        url=telegram.artifact_download_url(os.getenv('FINAL_ARTIFACT_URL'),b['repo'],b['run'])
        # Preserve the exact four-text delivery contract for both studio masters and review previews.
        telegram.deliver(delivery_manifest(m,registry),output,BUILD,os.environ['TELEGRAM_TOKEN'],os.environ['TELEGRAM_CHAT_ID'],artifact_url=url)
        return
    voice_quality_gate(m['scenes'],registry,args.run_mode,args.allow_auto_voices)
    if args.check_delivery:
        legacy.telegram_rights();save_json(BUILD/'permissions.json',b);return
    require(args.approve_paid,'--approve-paid required')
    require(read_json(BUILD/'permissions.json')==b,'Delivery preflight missing')
    legacy.check_secrets(('ELEVENLABS_API_KEY',) if preview else legacy.PROVIDER_KEYS)
    live=list_voices(BUILD/'available_voices.json')
    voice_quality_gate(m['scenes'],registry,args.run_mode,args.allow_auto_voices,live)
    (BUILD/'submitted.lock').touch(exist_ok=False)
    cache=SceneCache(BUILD,b,ids)
    if resume:cache.restore(ROOT/'build/resume.zip',read_json(ROOT/'build/resume.json'))
    shutil.copyfile(path,BUILD/'manifest.json')
    final,report=assemble(m,registry,BUILD,cache,preview=preview)
    save_json(BUILD/'verified.json',dict(b,final=file_hash(final)))
    print('Studio render and technical QA PASS',flush=True)
