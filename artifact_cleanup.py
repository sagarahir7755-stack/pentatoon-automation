"""New-reel-only cleanup of old generated media artifacts; no repository file changes."""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request

REPO = 'sagarahir7755-stack/pentatoon-automation'
OUTPUT = re.compile(r'^(?:final-reel-mp4|raw-clips-and-logs-backup|pentatoon-v2-\d+|pentatoon-reel-\d+(?:-[\w-]+)?)$')


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def reel_number(run):
    match = re.search(r'\bReel\s+(\d+)\b', run.get('name', ''), re.I)
    return int(match.group(1)) if match else None


def eligible(artifact, previous, current, new_reel, protected):
    owner = artifact.get('workflow_run') or {}
    number = reel_number(previous)
    return (artifact.get('id') not in protected
            and owner.get('id') == previous.get('id')
            and previous.get('id') != current.get('id')
            and previous.get('status') == 'completed'
            and number is not None and number < new_reel
            and bool(artifact.get('created_at'))
            and artifact['created_at'] < current['created_at']
            and OUTPUT.fullmatch(artifact.get('name', '')) is not None)


def cleanup(new_reel, protected):
    require(new_reel >= 17, 'Reel 16 and earlier are closed; new reels only')
    require(os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and os.environ.get('GITHUB_REF') == 'refs/heads/main'
            and os.environ.get('GITHUB_RUN_ATTEMPT') == '1', 'Fresh manual main run only')
    require(os.environ.get('GITHUB_REPOSITORY') == REPO, 'Wrong repository')
    run_id = int(os.environ['GITHUB_RUN_ID'])
    headers = {'Authorization': 'Bearer ' + os.environ['GITHUB_TOKEN'],
               'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}

    def api(path, method='GET'):
        req = urllib.request.Request('https://api.github.com/repos/' + REPO + path,
                                     headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=45) as response:
            if method == 'DELETE':
                require(response.status == 204, 'Unexpected delete response')
                return None
            return json.load(response)

    current = api(f'/actions/runs/{run_id}')
    require(current['id'] == run_id and reel_number(current) == new_reel,
            'Current workflow is not the approved new reel')
    inventory = []
    for page in range(1, 1001):
        batch = api(f'/actions/artifacts?per_page=100&page={page}')['artifacts']
        inventory.extend(batch)
        if len(batch) < 100:
            break
    else:
        raise RuntimeError('Artifact inventory pagination limit')
    cache = {}
    removed = 0
    for a in inventory:
        rid = (a.get('workflow_run') or {}).get('id')
        if not isinstance(rid, int) or rid == run_id or a.get('id') in protected:
            continue
        if OUTPUT.fullmatch(a.get('name', '')) is None:
            continue
        if rid not in cache:
            try:
                cache[rid] = api(f'/actions/runs/{rid}')
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
                cache[rid] = {}
        if not eligible(a, cache[rid], current, new_reel, protected):
            continue
        try:
            api(f'/actions/artifacts/{a["id"]}', 'DELETE')
            removed += 1
            print(f'OLD_REEL_OUTPUT_DELETED {a["id"]}', flush=True)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
    print(f'OLD_REEL_OUTPUT_CLEANUP_OK removed={removed}', flush=True)


def self_test():
    old = {'id': 1, 'name': 'Pentatoon Reel 16 production', 'status': 'completed'}
    current = {'id': 2, 'name': 'Pentatoon Reel 17 production', 'created_at': '2026-12-17T00:00:00Z'}
    artifact = {'id': 3, 'name': 'pentatoon-v2-1', 'workflow_run': {'id': 1}, 'created_at': '2026-12-16T00:00:00Z'}
    assert eligible(artifact, old, current, 17, set())
    assert not eligible(artifact, old, current, 17, {3})
    assert not eligible(artifact, dict(old, status='in_progress'), current, 17, set())
    assert not eligible(artifact, dict(old, name='Pentatoon Reel 17'), current, 17, set())
    assert not eligible(dict(artifact, name='unrelated-build'), old, current, 17, set())
    assert not eligible(artifact, dict(old, name='unknown'), current, 17, set())
    print('OLD_REEL_OUTPUT_CLEANUP_OFFLINE_OK')


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        self_test()
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument('--before-new-reel', type=int)
        parser.add_argument('--protect-artifact-id', type=int, action='append', default=[])
        # Historical Reel 16 workflows retain these arguments; deletion is retired there.
        parser.add_argument('--journal')
        parser.add_argument('--final-id', type=int)
        parser.add_argument('--backup-id', type=int)
        args = parser.parse_args()
        if args.before_new_reel is None:
            print('Legacy post-delivery cleanup retired; no artifacts deleted.')
        else:
            try:
                require(args.journal is None and args.final_id is None and args.backup_id is None,
                        'Do not mix old and new cleanup modes')
                cleanup(args.before_new_reel, set(args.protect_artifact_id))
            except Exception as exc:
                print(f'::warning::Old output cleanup incomplete ({type(exc).__name__}); inspect storage.', flush=True)
                sys.exit(1)
