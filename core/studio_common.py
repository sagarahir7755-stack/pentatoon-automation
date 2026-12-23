"""Bounded local primitives shared by the studio; no provider clients imported here."""
from __future__ import annotations
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
FPS, HZ = 30, 48000
BUILD = ROOT / 'build/seedance'

class StudioError(ValueError):
    """A bounded, public validation error."""


def require(ok, message):
    if not ok:
        raise StudioError(message)


def number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def read_json(path):
    def pairs(items):
        require(len(dict(items)) == len(items), 'Duplicate JSON keys')
        return dict(items)
    return json.loads(Path(path).read_text(encoding='utf-8'), object_pairs_hook=pairs)


def save_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    tmp.replace(path)


def file_hash(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def input_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def run(*args, timeout=240):
    result = subprocess.run([str(x) for x in args], capture_output=True, timeout=timeout,
                            env={k: os.environ[k] for k in ('PATH', 'LANG', 'HOME') if k in os.environ})
    if result.returncode:
        # Commands use local files only. Never include provider headers or environment.
        raise StudioError(f'{Path(str(args[0])).name} failed: ' + result.stderr.decode(errors='replace')[-1800:])
    return result


def ff(*args, report=False):
    return run('ffmpeg', '-nostdin', '-y', '-hide_banner', '-nostats', '-loglevel',
               'info' if report else 'error', '-filter_complex_threads', '2', '-filter_threads', '2', *args)


def probe(path):
    return json.loads(run('ffprobe', '-v', 'error', '-show_streams', '-show_format',
                          '-of', 'json', path, timeout=30).stdout)


def duration(path):
    value = float(probe(path)['format']['duration'])
    require(number(value, .001, 1200), 'Invalid media duration')
    return value


def project_path(value):
    path = ROOT / value
    require(not path.is_symlink() and path.is_file() and path.resolve().is_relative_to(ROOT),
            'Missing or unsafe project asset: ' + str(value))
    return path
