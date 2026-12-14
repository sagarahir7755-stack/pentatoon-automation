"""Credential-free canonical media integrity; no provider or Telegram calls."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import zlib

ROOT = Path(__file__).resolve().parent
PNG = b"\x89PNG\r\n\x1a\n"
LOGO_MANIFEST = ROOT / "logo_manifest.json"
REPAIR_SOURCE = {
    "backgrounds/village_bg4.png": ("2d8d9974902cd9ee73ef41d795c8118a273d98a4", 3346557, 3345953),
    "backgrounds/village_bg5.png": ("fedc64263b0717380668ccf9a28cf4c1a88acb0a", 2892424, 2891820),
    "backgrounds/village_bg6.png": ("fd8b22cdfbff35a4d36ee832aaddd376d29424bb", 2926620, 2926016),
    "backgrounds/village_bg7.png": ("c3f0e6cf55155e98f60a93ef27b83a55ea81be23", 3247626, 3247022),
}
def require(ok, message):
    if not ok:
        raise RuntimeError(message)

def read_json(name):
    return json.loads((ROOT / name).read_text(encoding="utf-8"))

def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

def pins(data):
    return dict(size_bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                git_blob=hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest())

def png_end(data, label):
    require(data[:8] == PNG, f"{label}: invalid PNG signature")
    pos = 8
    count = 0
    idat = False
    while pos + 12 <= len(data):
        n, kind = struct.unpack_from(">I4s", data, pos)
        end = pos + n + 12
        require(end <= len(data), f"{label}: truncated chunk {kind!r}")
        crc = struct.unpack_from(">I", data, end - 4)[0]
        require(zlib.crc32(data[pos+4:end-4]) & 0xffffffff == crc, f"{label}: bad CRC {kind!r}")
        if count == 0:
            require(kind == b"IHDR" and n == 13, f"{label}: invalid IHDR")
            w, h = struct.unpack_from(">II", data, pos + 8)
            require(w > 0 and h > 0, f"{label}: invalid geometry")
        if kind == b"IDAT":
            idat = True
        count += 1
        pos = end
        if kind == b"IEND":
            require(n == 0 and idat, f"{label}: invalid IEND or missing IDAT")
            return pos
    raise RuntimeError(f"{label}: no IEND")

def safe_file(rel):
    p = ROOT / rel
    require(p.is_file() and not p.is_symlink() and p.resolve().is_relative_to(ROOT),
            f"{rel}: missing or unsafe path")
    return p

def verify_pin(row):
    p = safe_file(row["path"])
    require(all(row[k] == v for k, v in pins(p.read_bytes()).items()),
            f"{row['path']}: pinned bytes differ; explicit review required")
    return p

def decode(p, video):
    args = ["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-threads", "1",
            "-i", str(p)]
    args += ["-frames:v", "1"] if video else ["-map", "0:a:0"]
    subprocess.run(args + ["-f", "null", "-"], check=True, timeout=120)
    print("DECODE_OK:", p.relative_to(ROOT), flush=True)

def check():
    from asset_catalog import validate_catalog, CHARACTERS, BACKGROUNDS, WATERMARK
    validate_catalog()
    logo = read_json("logo_manifest.json")
    require(logo.get("schema_version") == 1 and logo.get("kind") == "canonical_logo_inventory"
            and logo["logo"]["path"] == "assets/logo.png", "Invalid logo inventory")
    verify_pin(logo["logo"])
    for p in (*CHARACTERS.values(), *BACKGROUNDS, WATERMARK):
        data = safe_file(p.relative_to(ROOT)).read_bytes()
        end = png_end(data, str(p.relative_to(ROOT)))
        require(end == len(data), f"{p.relative_to(ROOT)}: {len(data)-end} bytes after IEND")
        decode(p, True)
    for row in read_json("bgm_manifest.json")["tracks"]:
        decode(verify_pin(row), False)
    print(f"APPROVED_MEDIA_DECODE_OK: {len(CHARACTERS)} characters, {len(BACKGROUNDS)} backgrounds, 1 logo, 3 BGM tracks", flush=True)

def repair():
    # This is a one-time migration, not a general automatic asset repinner.
    require(not LOGO_MANIFEST.exists(), "One-time repair already applied or logo manifest exists")
    inventory = read_json("backgrounds_manifest.json")
    rows = {row["path"]: row for row in inventory["backgrounds"]}
    staged = []
    for rel, (old_blob, old_size, clean_size) in REPAIR_SOURCE.items():
        p = verify_pin(rows[rel])
        data = p.read_bytes()
        require(rows[rel]["git_blob"] == old_blob and len(data) == old_size,
                f"{rel}: changed since explicit repair approval")
        end = png_end(data, rel)
        require(end == clean_size and len(data) - end == 604,
                f"{rel}: unexpected repair boundary")
        clean = data[:end]
        require(png_end(clean, rel) == len(clean), f"{rel}: invalid cleaned PNG")
        staged.append((p, clean, rows[rel], pins(clean)))
    logo = safe_file("assets/logo.png").read_bytes()
    logo_pin = pins(logo)
    require(logo_pin["git_blob"] == "4437211c459dadf8997d754d8f80e34cef343218"
            and len(logo) == 4982302 and png_end(logo, "assets/logo.png") == len(logo),
            "Logo changed since reviewed baseline")
    for p, clean, row, new in staged:
        p.write_bytes(clean)
        row.update(new)
        print("REPAIRED:", p.relative_to(ROOT), new, flush=True)
    inventory["source_commit"] = os.environ["GITHUB_SHA"]
    inventory["repair_note"] = "Only the 604 bytes after valid IEND removed from backgrounds 4-7; PNG chunk bytes unchanged."
    write_json(ROOT / "backgrounds_manifest.json", inventory)
    write_json(LOGO_MANIFEST, {"schema_version": 1, "kind": "canonical_logo_inventory",
        "source_commit": os.environ["GITHUB_SHA"], "logo": {"path": "assets/logo.png", **logo_pin}})
    # A failure leaves only a disposable runner worktree; workflow must not push.
    check()
    run = os.environ["GITHUB_RUN_ID"]
    lines = [
        "\n\n## 119. Canonical media integrity repair — 2026-12-14 IST",
        "- USER authorized repair of Background 4 and prevention across every canonical asset. Authenticated inspection also found exactly 604 bytes after valid IEND in Backgrounds 5, 6 and 7. All four original files matched their previous size, SHA-256 and Git blob pins. PNG signature and every chunk CRC validated; removed only bytes after IEND, with no recompression, resizing or pixel/chunk edits. Backgrounds 1–3, all 33 character PNGs, logo and all three MP3s remain byte-identical.",
        "- Credential-free GitHub Actions run " + run + " executed the repair and full canonical catalog/hash/profile checks, strict PNG signature/chunk CRC/IEND checks, and actual FFmpeg decode for every character, background, logo and full BGM stream before commit. No provider, paid generation, retry or Telegram calls. Run: https://github.com/sagarahir7755-stack/pentatoon-automation/actions/runs/" + run + " .",
        "- Corrected background pins (new Git blob / size / raw SHA-256):",
    ]
    for p, _, _, row in staged:
        lines.append(f"  - {p.relative_to(ROOT)}: {row['git_blob']} / {row['size_bytes']} / {row['sha256']}")
    lines += [
        "- New logo_manifest.json pins the unchanged watermark. Permanent asset_integrity.py --check is mandatory before any new story's paid credentials, including all canonical assets, not only selected references. Never silently auto-repin or repair future unapproved assets; reject changed/missing/extra files or malformed media; investigate and explicitly approve exact replacements, then synchronize canonical pins and scene pins. Run selected-reference and synthetic FFmpeg preflight as before. Historical story-specific pins and approved outputs remain immutable; create new manifests against current canonical bytes. Preserve Section 117 Golden Standard, Section 118 roster and all existing safety/approval rules. No guarantee of provider acceptance or error-free generation.",
        "- This checkpoint describes successful checks in the runner worktree; verify main commit and workflow conclusion independently after push.",
    ]
    for name in ("Auto_Recovery.md", "PRODUCTION_RULES.md"):
        with (ROOT / name).open("a", encoding="utf-8") as fp:
            fp.write("\n".join(lines) + "\n")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--repair-backgrounds", action="store_true")
    args = parser.parse_args()
    repair() if args.repair_backgrounds else check()
