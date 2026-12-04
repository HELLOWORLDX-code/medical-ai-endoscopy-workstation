"""Restore verified public release weights without unpickling them."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = 'HELLOWORLDX-code/medical-ai-endoscopy-workstation'


def sha256(path: Path) -> str:
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, action='append', default=[])
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--all', action='store_true', help='Restore all public historical checkpoints as well.')
    args = parser.parse_args()
    if not args.archive and not args.download:
        parser.error('Supply --download or one or more --archive paths.')
    manifest = json.loads((ROOT / 'models/manifest.json').read_text(encoding='utf-8'))
    release = json.loads((ROOT / 'models/release-assets.json').read_text(encoding='utf-8'))
    models = {entry['file']: entry for entry in manifest['files']}
    assets = {entry['file']: entry for entry in release['assets']}
    archives = list(args.archive)
    if args.download:
        names = [name for name in assets if name.startswith('models-complete-')] if args.all else ['models-runtime.zip']
        target = ROOT / 'model-downloads'
        target.mkdir(exist_ok=True)
        for name in names:
            path = target / name
            if not path.exists() or sha256(path) != assets[name]['sha256']:
                print(f'Downloading {name}', flush=True)
                subprocess.run([sys.executable, str(ROOT / 'tools/download_release.py'), '--file', name, '--output', str(target)], check=True)
                if sha256(path) != assets[name]['sha256']:
                    raise RuntimeError(f'Archive checksum mismatch: {name}')
            archives.append(path)
    restored = set()
    for path in archives:
        asset = assets.get(path.name)
        if asset is None or sha256(path) != asset['sha256']:
            raise RuntimeError(f'Unrecognized or changed release archive: {path.name}')
        with zipfile.ZipFile(path) as archive:
            for name in asset['model_files']:
                entry = models[name]
                if entry.get('archive_only'):
                    print(f'Skipping non-model historical placeholder: {name}')
                    continue
                targets = list(entry['restore_targets'])
                if args.all:
                    targets.append('models/archive/' + name)
                for relative in targets:
                    destination = (ROOT / relative).resolve()
                    if not destination.is_relative_to(ROOT.resolve()):
                        raise RuntimeError('A model target escapes the repository.')
                    if destination.exists() and sha256(destination) == entry['sha256']:
                        continue
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    partial = destination.with_name(destination.name + '.partial')
                    with archive.open('model-vault/' + name) as source, partial.open('wb') as target:
                        shutil.copyfileobj(source, target, length=1024 * 1024)
                    if partial.stat().st_size != entry['bytes'] or sha256(partial) != entry['sha256']:
                        partial.unlink(missing_ok=True)
                        raise RuntimeError(f'Model checksum mismatch: {name}')
                    partial.replace(destination)
                restored.add(name)
    expected = {name for name, entry in models.items() if not entry.get('archive_only')} if args.all else {name for name, entry in models.items() if entry['restore_targets']}
    if expected - restored:
        raise RuntimeError(f'Missing {len(expected - restored)} required model entries; supply the remaining archives.')
    print(f'Verified {len(restored)} model files; restored matching runtime targets.')


if __name__ == '__main__':
    main()
