"""Stable PentaToon CLI. v2 manifests use the modular studio; v1 commands remain compatible."""
from __future__ import annotations
import json
import logging
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path: sys.path.insert(0,str(ROOT))
# Preserve historical imports for offline integrations without executing a provider.
from core.legacy_seedance import *  # noqa: F401,F403


def main():
    args=sys.argv[1:]
    path='reels/template_seedance_reel.json'
    for i,arg in enumerate(args):
        if arg in ('--manifest','--manifest-path') and i+1<len(args):path=args[i+1]
        elif arg.startswith(('--manifest=','--manifest-path=')):path=arg.split('=',1)[1]
    if '--list-voices' in args or os.getenv('RUN_MODE')=='list_voices' or json.loads((ROOT/path).read_text()).get('schema_version')==2:
        from core.studio_runner import main as studio_main
        studio_main()
    else:
        # Historical manifests retain their proven timing and schema, with current rules pin.
        from core.legacy_seedance import run as legacy_run
        legacy_run()


if __name__=='__main__':
    logging.disable(logging.CRITICAL)
    try:main()
    except Exception as exc:
        from core.studio_common import StudioError
        print('Stopped safely:',str(exc) if isinstance(exc,(StudioError,Invalid)) else type(exc).__name__,file=sys.stderr,flush=True)
        sys.exit(1)
