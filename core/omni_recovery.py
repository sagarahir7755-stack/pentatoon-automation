"""Restore only known Omni outputs. A cache miss may incur spend, so fail closed."""
from __future__ import annotations

from io import BytesIO
import json
from pathlib import Path
import re
import shutil
import zipfile

from PIL import Image

from core.cache_manager import SceneCache
from core.omni_client import validate_clip
from core.studio_common import ff, file_hash, input_hash, require


class OmniCache(SceneCache):
    def restore_omni(self, archive_path, receipt):
        require(receipt["run"] == self.binding["resume"] and file_hash(archive_path) == receipt["sha256"],
                "Recovery archive digest or run mismatch")
        with zipfile.ZipFile(archive_path) as z:
            names = z.namelist()
            require(len(names) == len(set(names)) and z.getinfo("cache_manifest.json").file_size < 1_000_000,
                    "Invalid recovery index")
            old = json.loads(z.read("cache_manifest.json"))
            b = old["binding"]
            require(old["schema_version"] == 2 and b["engine"] == "omni" and
                    all(b[k] == self.binding[k] for k in ("repo", "reel_id")) and
                    b["run"] == receipt["run"] and b["commit"] == receipt["commit"] and
                    b["mode"] in ("single_scene_test", "full_paid"), "Recovery provenance mismatch")
            require("telegram_delivery.json" not in names or self.regenerate or b["mode"] != self.binding["mode"]
                    or self.binding["mode"] == "single_scene_test" and b["test"] != self.binding["test"],
                    "Delivery already attempted. Check prior run before repeating.")
            for name, row in old["stages"].items():
                require(re.fullmatch(r"scene_0(?:0[1-9]|[12][0-9]|30)/raw\.mp4", name) and
                        row["status"] in ("submitting", "failed", "done"), "Invalid recovery stage")
                if row["status"] != "done":
                    continue
                info = z.getinfo(name)
                require(0 < info.file_size < 200_000_000 and (info.external_attr >> 16) & 0o170000 != 0o120000,
                        "Unsafe recovery media")
                dest = self.root / name
                dest.parent.mkdir(exist_ok=True)
                with z.open(info) as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out)
                require(file_hash(dest) == row["sha256"], "Cached Omni digest mismatch")
                validate_clip(dest)
            self.data = dict(old, binding=self.binding, source=receipt)
            self._archive = archive_path
            self.flush()

    def raw(self, sid):
        return self.root / f"scene_{sid:03d}" / "raw.mp4"

    def _match_saved_frame(self, anchor):
        """FFmpeg versions can encode identical frames with different PNG compression.

        Restore the exact original encoding only for completed clips. The subsequent
        full key check still requires the historical file digest, prompt and all refs.
        """
        if not hasattr(self, "_archive"):
            return
        name = self.name(anchor)
        with zipfile.ZipFile(self._archive) as z:
            if name not in z.namelist() or not 0 < z.getinfo(name).file_size <= 16_000_000:
                return
            original = z.read(name)
        if original == anchor.read_bytes():
            return
        with Image.open(anchor, formats=["PNG"]) as new, Image.open(BytesIO(original), formats=["PNG"]) as old:
            if (new.size != old.size or old.mode != new.mode or old.mode not in ("RGB", "RGBA")
                    or old.is_animated or old.info != new.info or old.tobytes() != new.tobytes()):
                return
        anchor.write_bytes(original)

    def inputs(self, scene, model, resolution, previous=None):
        refs = list(scene["references"])
        if scene.get("continuity_from_prev"):
            require(previous and previous.is_file(), "A validated predecessor is required for continuity")
            anchor = previous.with_name("last.png")
            if scene.get("_v231") or scene.get("_viral_engaging"):
                from core.omni_master import _cut
                from core.omni_edit import write_anchor
                sid = scene["scene_id"] - 1
                prior = getattr(self, "_planned", {}).get(sid)
                require(prior and previous == self.raw(sid), "Plan the matching predecessor before anchoring")
                stage = self.data["stages"].get(self.name(previous))
                require(stage and stage["status"] == "done" and stage["sha256"] == file_hash(previous),
                        "Unverified continuity predecessor")
                scene["_anchor"] = write_anchor(previous, _cut(prior, previous), anchor)
            else:
                ff("-sseof", "-1", "-i", previous, "-vf", "reverse", "-frames:v", "1", anchor)
            refs.append(anchor)
        return refs, self._key(scene, refs, model, resolution, scene["prompt"])

    @staticmethod
    def _key(scene, refs, model, resolution, prompt):
        return input_hash({"model": model, "resolution": resolution, "aspect_ratio": "9:16",
                           "seconds": scene["seconds"], "prompt": prompt,
                           "references": [file_hash(p) for p in refs]})

    def plan(self, scenes, selected, model, resolution):
        """Resolve every cache conflict before the first charge, including linked repairs."""
        self._planned = {s["scene_id"]: s for s in scenes}
        needed = set(selected)
        for s in reversed(scenes):
            if s["scene_id"] in needed and s.get("continuity_from_prev"):
                needed.add(s["scene_id"] - 1)
        misses = set()
        for s in scenes:
            sid = s["scene_id"]
            if sid not in needed:
                continue
            # A second planning pass (for example an explicit repair) always
            # starts with the new compiler, never an archival prompt.
            if "_fresh_prompt" in s:
                s["prompt"] = s.pop("_fresh_prompt")
                s.pop("_input_review", None)
            path = self.raw(sid)
            path.parent.mkdir(exist_ok=True)
            prompt_file = path.parent / "prompt.txt"
            prompt_file.write_text(s["prompt"] + "\n", encoding="utf-8")
            if s.get("continuity_from_prev") and sid - 1 in misses:
                require(self.name(path) not in self.data["stages"] or sid in self.regenerate,
                        f"Select linked successor in regenerate_scenes (scene {sid}, follows {sid-1})")
                # The real frame hash is not known until the previous shot exists.
                if self.name(path) in self.data["stages"]:
                    self.lookup(path, self.data["stages"][self.name(path)]["key"])
                misses.add(sid)
                continue
            refs, key = self.inputs(s, model, resolution, self.raw(sid-1))
            saved = self.data["stages"].get(self.name(path))
            if (s.get("continuity_from_prev") and saved and saved["status"] == "done"
                    and sid not in self.regenerate and key != saved["key"]):
                self._match_saved_frame(refs[-1])
                if "_anchor" in s:
                    s["_anchor"]["sha256"] = file_hash(refs[-1])
                key = self._key(s, refs, model, resolution, s["prompt"])
            # Reconstruct each historical input, including the actual retained frame.
            # An exact match is evidence for an already completed RAW only.
            if saved and saved["status"] == "done" and sid not in self.regenerate and key != saved["key"]:
                for fmt in ("_frozen_prompt", "_previous_prompt"):
                    old = s.get(fmt)
                    if old and self._key(s, refs, model, resolution, old) == saved["key"]:
                        key = saved["key"]
                        s["_fresh_prompt"], s["prompt"] = s["prompt"], old
                        prompt_file.write_text(old + "\n", encoding="utf-8")
                        break
            self.scene(sid, key)
            row = self.lookup(path, key)
            if row is None:
                require(sid in selected, "Single-scene anchor unavailable. Resume its predecessor first.")
                misses.add(sid)
            else:
                require(row["status"] == "done", "Unresolved Omni stage")
                validate_clip(path)
        return misses
