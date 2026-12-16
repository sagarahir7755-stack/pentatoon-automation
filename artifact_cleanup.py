"""Delete older repository artifacts only after successful delivery and replacement upload."""
import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

NAMES = {'final-reel-mp4', 'raw-clips-and-logs-backup'}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def eligible(artifact, current_id, current_created, run_status):
    owner = artifact.get('workflow_run') or {}
    run_id = owner.get('id')
    return (isinstance(run_id, int) and run_id != current_id
            and bool(artifact.get('created_at'))
            and artifact['created_at'] < current_created
            and run_status == 'completed')


def cleanup(journal, final_id, backup_id):
    require(os.environ.get('GITHUB_EVENT_NAME') == 'workflow_dispatch'
            and os.environ.get('GITHUB_REF') == 'refs/heads/main'
            and os.environ.get('GITHUB_RUN_ATTEMPT') == '1', 'Manual main run only')
    repo = os.environ['GITHUB_REPOSITORY']
    require(repo == 'sagarahir7755-stack/pentatoon-automation', 'Wrong repository')
    run_id = int(os.environ['GITHUB_RUN_ID'])
    token = os.environ['GITHUB_TOKEN']
    entries = json.loads(Path(journal).read_text(encoding='utf-8'))
    require(len(entries) == 11 and all(e.get('status') == 'confirmed' for e in entries), 'Complete delivery required')
    require([e.get('step') for e in entries] == ['image_1','image_2','image_3','image_4','A','B','C',entries[7].get('step'),'D','E','F'] and entries[7].get('step') in ('video','video_artifact_notice'), 'Delivery order mismatch')
    base = 'https://api.github.com/repos/' + repo
    headers = {'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}

    def api(path, method='GET'):
        req = urllib.request.Request(base + path, headers=headers, method=method)
        with urllib.request.urlopen(req, timeout=45) as response:
            if method == 'DELETE':
                require(response.status == 204, 'Unexpected delete response')
                return None
            return json.load(response)

    current = api(f'/actions/runs/{run_id}')
    current_created = current['created_at']
    require(final_id != backup_id, 'Distinct replacement artifacts required')
    for aid, name in [(final_id, 'final-reel-mp4'), (backup_id, 'raw-clips-and-logs-backup')]:
        a = api(f'/actions/artifacts/{aid}')
        require(a['id'] == aid and a['name'] == name and not a['expired']
                and a['size_in_bytes'] > 0 and (a.get('workflow_run') or {}).get('id') == run_id
                and re.fullmatch(r'sha256:[0-9a-f]{64}', a.get('digest') or ''), 'Replacement upload not verified')
    # Snapshot all pages before deleting so page offsets cannot shift.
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
        if not eligible(a, run_id, current_created, 'completed') or a['id'] in (final_id, backup_id):
            continue
        if rid not in cache:
            cache[rid] = api(f'/actions/runs/{rid}')['status']
        if not eligible(a, run_id, current_created, cache[rid]):
            continue
        try:
            api(f'/actions/artifacts/{a["id"]}', 'DELETE')
            removed += 1
            print(f'OLD_ARTIFACT_DELETED {a["id"]}', flush=True)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise RuntimeError(f'Artifact cleanup HTTP {exc.code}; stopped') from None
    print(f'ARTIFACT_CLEANUP_OK removed={removed}; current split artifacts preserved', flush=True)


def self_test():
    old = {'workflow_run': {'id': 1}, 'created_at': '2026-12-15T00:00:00Z'}
    assert eligible(old, 2, '2026-12-16T00:00:00Z', 'completed')
    assert not eligible(old, 1, '2026-12-16T00:00:00Z', 'completed')
    assert not eligible(old, 2, '2026-12-16T00:00:00Z', 'in_progress')
    assert not eligible(old, 2, '2026-12-14T00:00:00Z', 'completed')
    assert not eligible({'created_at': old['created_at']}, 2, '2026-12-16T00:00:00Z', 'completed')
    print('CLEANUP_ELIGIBILITY_OFFLINE_OK')


if __name__ == '__main__':
    if sys.argv[1:] == ['--self-test']:
        self_test()
    else:
        parser = argparse.ArgumentParser()
        parser.add_argument('--journal', required=True)
        parser.add_argument('--final-id', required=True, type=int)
        parser.add_argument('--backup-id', required=True, type=int)
        args = parser.parse_args()
        try:
            cleanup(args.journal, args.final_id, args.backup_id)
        except Exception as exc:
            # Do not print secrets, HTTP response bodies or signed URLs.
            print(f'::warning::Artifact cleanup incomplete ({type(exc).__name__}); inspect remaining storage.', flush=True)
            sys.exit(1)
