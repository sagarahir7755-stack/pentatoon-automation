"""Canonical Pentatoon asset catalog. Paths are verified against main; no network calls."""
from pathlib import Path
import random

ROOT = Path(__file__).resolve().parent
CHARACTER_NAMES = ["bearhabu","bekli","bhindimortan","bombista","broklibadsha","chachachaboss","dutidutidomdom","edva","eledin","gandurollins","gatar","goncheena","jakofattu","jedister","jogiuso","kenowins","khandarmaker","kodibhai","lokandkeys","menghusen","obadoba","pankwa","pentabro","remistabhai","ripmami","rogiuso","roktaklu","romanbhau","safedsand","seminobren","solocholo","tiffinwali","tublestayar","vakuri"]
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
    if len(CHARACTERS) != 34 or len(BACKGROUNDS) != 7:
        raise RuntimeError('Approved roster count mismatch')
    # Extra files on disk are intentionally not eligible references.
    for path in (*CHARACTERS.values(), *BACKGROUNDS, WATERMARK):
        if path.is_symlink() or not path.is_file():
            raise RuntimeError(f"Missing or unsafe asset: {path.relative_to(ROOT)}")
        with path.open("rb") as source:
            if source.read(8) != b"\x89PNG\r\n\x1a\n":
                raise RuntimeError(f"Invalid PNG: {path.relative_to(ROOT)}")
    print(f"Asset catalog OK: {len(CHARACTERS)} characters, {len(BACKGROUNDS)} backgrounds, 1 logo", flush=True)

if __name__ == "__main__":
    validate_catalog()
