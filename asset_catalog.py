"""Canonical Pentatoon asset catalog. Paths are verified against main; no network calls."""
from pathlib import Path
import random
import hashlib
import json

ROOT = Path(__file__).resolve().parent
ROSTER_MANIFEST = ROOT / "characters_manifest.json"
ROSTER = json.loads(ROSTER_MANIFEST.read_text(encoding="utf-8"))
CHARACTER_NAMES = [entry["name"] for entry in ROSTER["characters"]]
CHARACTER_HASHES = {entry["name"]: entry["git_blob"] for entry in ROSTER["characters"]}
CHARACTERS = {name: ROOT / "characters" / (name + ".png") for name in CHARACTER_NAMES}
BACKGROUNDS = tuple(ROOT / "backgrounds" / name for name in (
    "village_bg.png", "village_bg2.png", "village_bg3.png", "village_bg4.png",
    "village_bg5.png", "village_bg6.png", "village_bg7.png",
))
WATERMARK = ROOT / "assets" / "logo.png"

# Legacy spellings resolve to the corrected canonical filenames.
CHARACTER_ALIASES = {
    "ripimamli": "ripmami",
    "saminobrien": "seminobren",
    "solodholo": "solocholo",
    "bearbabu": "bearhabu",
    "jedlister": "jedister",
}

def character_path(name):
    key = name.lower().removesuffix(".png")
    key = CHARACTER_ALIASES.get(key, key)
    if key not in CHARACTERS:
        raise ValueError(f"Unknown character: {name}")
    return CHARACTERS[key]

def choose_background(*, filename=None, reel_number=None, previous=None, randomize=False):
    """Choose ONCE per reel. Explicit story choice wins; otherwise rotate or randomize."""
    if filename is not None:
        matches = [p for p in BACKGROUNDS if p.name == filename]
        if not matches:
            raise ValueError(f"Unknown background: {filename}")
        return matches[0]
    if randomize:
        pool = [p for p in BACKGROUNDS if p.name != previous]
        return random.choice(pool)
    if isinstance(reel_number, int) and reel_number >= 1:
        selected = BACKGROUNDS[(reel_number - 1) % len(BACKGROUNDS)]
        if selected.name == previous:
            selected = BACKGROUNDS[reel_number % len(BACKGROUNDS)]
        return selected
    raise ValueError("Provide a story background, positive reel_number, or randomize=True")

def reference_set(left, right, background):
    """Exactly two distinct characters and one approved original background."""
    refs = (character_path(left), character_path(right), background)
    if refs[0] == refs[1] or background not in BACKGROUNDS:
        raise ValueError("Need distinct approved characters and a catalog background")
    return refs

def validate_catalog():
    if ROSTER.get("schema_version") != 1 or ROSTER.get("kind") != "canonical_character_inventory":
        raise RuntimeError("Invalid canonical character inventory")
    if len(CHARACTERS) != len(CHARACTER_NAMES) or len(CHARACTERS) != ROSTER["character_count"] or len(BACKGROUNDS) != 7:
        raise RuntimeError("Approved roster count mismatch")
    actual_paths = {p.name for p in (ROOT / "characters").iterdir() if p.suffix.lower() == ".png"}
    expected_paths = {p.name for p in CHARACTERS.values()}
    if actual_paths != expected_paths:
        raise RuntimeError(f"Roster changed: added={sorted(actual_paths-expected_paths)}, missing={sorted(expected_paths-actual_paths)}; review and sync characters_manifest.json")
    for entry in ROSTER["characters"]:
        path = CHARACTERS[entry["name"]]
        if entry["path"] != path.relative_to(ROOT).as_posix():
            raise RuntimeError(f"Character inventory path mismatch: {entry['name']}")
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Missing or unsafe asset: {entry['path']}")
        data = path.read_bytes()
        if data[:8] != b"\x89PNG\r\n\x1a\n":
            raise RuntimeError(f"Invalid PNG: {entry['path']}")
        actual = hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()
        if len(data) != entry["size_bytes"] or actual != entry["git_blob"]:
            raise RuntimeError(f"Character file changed: {entry['path']}; review and sync characters_manifest.json")
    for path in (*BACKGROUNDS, WATERMARK):
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Missing or unsafe asset: {path.relative_to(ROOT)}")
        with path.open("rb") as source:
            if source.read(8) != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError(f"Invalid PNG: {path.relative_to(ROOT)}")
    print(f"Asset catalog OK: {len(CHARACTERS)} characters, {len(BACKGROUNDS)} backgrounds, 1 logo", flush=True)

if __name__ == "__main__":
    validate_catalog()
