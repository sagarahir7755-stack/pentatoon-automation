"""Stage journals with input-only keys, explicit repair and verified recovery."""
from __future__ import annotations
from pathlib import Path, PurePosixPath
import re
import shutil
import zipfile
from core.studio_common import require, read_json, save_json, file_hash, input_hash


class SFXCache:
    """Cross-run prompt/parameter cache; ambiguous charges are never resubmitted."""
    def __init__(self, root, backup=None):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        require(not self.root.is_symlink(),'Unsafe SFX cache directory')
        self.backup=None
        if backup:
            target=Path(backup);target.mkdir(parents=True,exist_ok=True)
            self.merge(target)
            self.backup=target
            self.export()

    @staticmethod
    def key(body):
        return input_hash({'route':'sound-generation','body':body,'output_format':'mp3_44100_128'})

    def record(self, key):
        path=self.root/(key+'.json')
        if not path.exists():return None
        require(not path.is_symlink(),'Unsafe SFX cache record')
        row=read_json(path)
        require(row.get('schema_version')==1 and row.get('key')==key and self.key(row['body'])==key
                and row.get('status') in ('done','submitting','failed'), 'Invalid SFX cache record')
        return row

    def lookup(self, body):
        key=self.key(body);row=self.record(key)
        if not row:return None
        require(row['status']=='done','SFX charge/refusal preserved; review before any manual cache repair')
        path=self.root/(key+'.mp3')
        require(path.is_file() and not path.is_symlink() and file_hash(path)==row.get('sha256'),'SFX cache integrity mismatch')
        from core.studio_common import ff
        ff('-i',path,'-f','null','-')
        self.export()
        return path

    def mark(self, body, status, source=None):
        key=self.key(body)
        row={'schema_version':1,'key':key,'body':body,'status':status}
        if status=='done':
            dest=self.root/(key+'.mp3')
            require(source is not None and Path(source).is_file(),'Missing completed SFX')
            if dest.exists():require(file_hash(dest)==file_hash(source),'Conflicting SFX cache result')
            else:shutil.copyfile(source,dest)
            row['sha256']=file_hash(dest)
        save_json(self.root/(key+'.json'),row)
        self.export()

    def export(self):
        if not self.backup:return
        for path in self.root.iterdir():
            if re.fullmatch(r'[0-9a-f]{64}\.(?:json|mp3)',path.name):
                require(not path.is_symlink(),'Unsafe SFX cache member')
                shutil.copyfile(path,self.backup/path.name)

    def merge(self, source):
        """Only completed, verified same-repo recovery receipts or saved journals."""
        source=Path(source)
        for path in source.glob('*.json'):
            require(re.fullmatch(r'[0-9a-f]{64}\.json',path.name) and not path.is_symlink(),'Unsafe restored SFX path')
            row=read_json(path);key=path.stem
            require(row.get('schema_version')==1 and row.get('key')==key and self.key(row['body'])==key
                    and row.get('status') in ('done','submitting','failed'),'Invalid restored SFX receipt')
            old=self.record(key)
            if row['status']=='done':
                media=source/(key+'.mp3')
                require(media.is_file() and not media.is_symlink() and file_hash(media)==row.get('sha256'),'Restored SFX digest mismatch')
                self.mark(row['body'],'done',media)
            elif old is None:
                save_json(self.root/path.name,row)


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
            for name in names:
                if not name.startswith('sfx_cache/'):continue
                require(re.fullmatch(r'sfx_cache/[0-9a-f]{64}\.(?:json|mp3)',name),'Unknown SFX recovery path')
                info=archive.getinfo(name)
                require(0<info.file_size<5_000_000 and not (info.external_attr>>16)&0o170000==0o120000,'Invalid SFX recovery file')
                total+=info.file_size;require(total<2_000_000_000,'Recovery archive too large')
                target=self.root/name;target.parent.mkdir(parents=True,exist_ok=True)
                with archive.open(name) as src,target.open('xb') as dst:shutil.copyfileobj(src,dst)
            self.data = old
            self.data['source'] = receipt
            self.data['binding'] = self.binding
            self.flush()
