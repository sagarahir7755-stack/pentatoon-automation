"""Stage journals with input-only keys, explicit repair and verified recovery."""
from __future__ import annotations
from pathlib import Path, PurePosixPath
import re
import shutil
import zipfile
from core.studio_common import require, read_json, save_json, file_hash, input_hash


def scene_input_hash(*, reference_hashes, compiled_prompt, tts_text, voice_id,
                     emotion_settings, seedance_tier, lipsync_mode, end_tail_sec,
                     duration=None, endpoint=None):
    # Deliberately no engine source, logging, QA code, master settings, or other scenes.
    return input_hash(dict(reference_hashes=reference_hashes, compiled_prompt=compiled_prompt,
                           tts_text=tts_text,voice_id=voice_id,emotion_settings=emotion_settings,
                           seedance_tier=seedance_tier,lipsync_mode=lipsync_mode,end_tail_sec=end_tail_sec,
                           duration=duration,endpoint=endpoint))


class SceneCache:
    def __init__(self, root, binding=None, regenerate=()):
        self.root = Path(root)
        self.root.mkdir(parents=True,exist_ok=True)
        self.path = self.root/'cache_manifest.json'
        self.binding = binding or {}
        self.regenerate = set(regenerate)
        self.replaced = set()
        self.data = {'schema_version':2,'binding':self.binding,'scenes':{},'stages':{}}
        if self.path.exists():
            self.data = read_json(self.path)
            require(self.data['schema_version'] == 2, 'Unsupported cache version')
            self.data['binding'] = self.binding
        self.flush()

    def flush(self):
        save_json(self.path,self.data)

    def scene(self, scene_id, generation_hash):
        key = str(scene_id)
        old = self.data['scenes'].get(key)
        if old and old['generation_hash'] != generation_hash:
            require(scene_id in self.regenerate, f'Scene {scene_id} inputs changed; select it in regenerate_scenes')
        self.data['scenes'][key] = {'generation_hash':generation_hash}
        self.flush()

    def name(self,path):
        return Path(path).relative_to(self.root).as_posix()

    def lookup(self,path,key):
        name = self.name(path); row = self.data['stages'].get(name)
        if not row:
            require(not Path(path).exists(),'Untracked cache output; inspect it before spending')
            return None
        require(row['status'] != 'submitting', 'Ambiguous prior charge: inspect provider before any resubmission')
        match = re.match(r'scene_(\d+)/',name)
        selected = bool(match and int(match[1]) in self.regenerate)
        if row['key'] != key or selected and name not in self.replaced:
            require(selected,'Saved generation input changed; explicit regenerate_scenes required')
            require(row['status'] in ('done','failed','fallback'),'Resolve outstanding queued request before repair')
            if Path(path).exists():
                archive = Path(path).with_name(Path(path).stem+'.previous.'+row['key'][:12]+Path(path).suffix)
                require(not archive.exists(),'Previous repair output already exists')
                Path(path).rename(archive)
            self.data['stages'].pop(name)
            self.replaced.add(name)
            self.flush()
            return None
        if row['status'] == 'done':
            require(Path(path).is_file() and not Path(path).is_symlink() and file_hash(path)==row['sha256'], 'Cached media integrity mismatch')
        require(row['status'] != 'failed','Provider refusal preserved; review before explicit manual repair')
        return row

    def mark(self,path,key,status,**details):
        if status == 'done': details['sha256'] = file_hash(path)
        self.data['stages'][self.name(path)] = dict(key=key,status=status,**details)
        self.flush()

    def restore(self, archive_path, receipt):
        require(file_hash(archive_path)==receipt['sha256'] and receipt['run']==self.binding['resume'], 'Wrong recovery archive')
        with zipfile.ZipFile(archive_path) as archive:
            names = archive.namelist()
            require(len(names)==len(set(names)), 'Duplicate recovery archive entries')
            require('cache_manifest.json' in names,'This archive predates studio v2; use its original v1 manifest/CLI for recovery')
            old = __import__('json').loads(archive.read('cache_manifest.json'))
            prior = old['binding']
            require(old.get('schema_version')==2 and prior['repo']==self.binding['repo'] and
                    prior['run']==receipt['run'] and prior['commit']==receipt['commit'] and
                    prior['mode'] in ('audio_preview','full_paid') and prior.get('reel_id')==self.binding.get('reel_id'), 'Recovery provenance mismatch')
            require('telegram_delivery.json' not in names or prior['mode'] != self.binding['mode'] or self.regenerate,
                    'Delivery already attempted; inspect original run before repeating')
            total=0
            for name,row in old['stages'].items():
                require(re.fullmatch(r'(?:music\.mp3|scene_[0-9]{3,}/(?:speech|effect_[0-9]+|seedance|synced)\.(?:mp3|mp4))',name), 'Unknown recovery path')
                require(row['status'] in ('done','queued','failed','fallback','submitting'), 'Unknown recovery state')
                if row['status']=='done':
                    info=archive.getinfo(name); total+=info.file_size
                    require(0<info.file_size<300_000_000 and total<2_000_000_000 and not (info.external_attr>>16)&0o170000==0o120000,'Invalid recovery media')
                    target=self.root/PurePosixPath(name)
                    target.parent.mkdir(parents=True,exist_ok=True)
                    with archive.open(name) as src,target.open('xb') as dst: shutil.copyfileobj(src,dst)
                    require(file_hash(target)==row['sha256'],'Recovery digest mismatch')
                    from core.studio_common import ff
                    ff('-i',target,'-f','null','-')
            for name,row in old.get('auxiliary',{}).items():
                require(re.fullmatch(r'scene_[0-9]{3,}/continuity\.png',name),'Unknown continuity asset')
                info=archive.getinfo(name)
                require(0<info.file_size<30_000_000,'Invalid continuity frame size')
                target=self.root/name;target.parent.mkdir(parents=True,exist_ok=True)
                with archive.open(name) as src,target.open('xb') as dst: shutil.copyfileobj(src,dst)
                require(file_hash(target)==row['sha256'],'Continuity frame hash mismatch')
            self.data = old
            self.data['source'] = receipt
            self.data['binding'] = self.binding
            self.flush()
