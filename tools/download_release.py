"""Download and join checksum-verified release parts; does not execute models."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import shutil
import time
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = 'https://github.com/HELLOWORLDX-code/medical-ai-endoscopy-workstation/releases/download/open-source-20261204-privacy-reviewed/'


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def download_part(entry: dict, directory: Path) -> Path:
    name = entry['file']
    if Path(name).name != name or '/' in name or '\\' in name:
        raise RuntimeError('Unsafe release part name.')
    destination = directory / name
    if destination.exists() and destination.stat().st_size == entry['bytes'] and sha256(destination) == entry['sha256']:
        return destination
    partial = destination.with_name(name + '.partial')
    for attempt in range(4):
        try:
            with urlopen(Request(BASE_URL + name, headers={'User-Agent': 'checked-release-downloader'}), timeout=120) as response, partial.open('wb') as output:
                shutil.copyfileobj(response, output, length=1024 * 1024)
            if partial.stat().st_size != entry['bytes'] or sha256(partial) != entry['sha256']:
                raise RuntimeError('Part integrity mismatch: ' + name)
            partial.replace(destination)
            print('Verified ' + name, flush=True)
            return destination
        except Exception:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError('Download did not complete.')


def download_archive(name: str, output: Path) -> Path:
    manifest = json.loads((ROOT / 'models/download-parts.json').read_text(encoding='utf-8'))
    entries = {entry['file']: entry for entry in manifest['archives']}
    entry = entries[name]
    output.mkdir(parents=True, exist_ok=True)
    destination = output / name
    if destination.exists() and destination.stat().st_size == entry['bytes'] and sha256(destination) == entry['sha256']:
        return destination
    parts = output / '.parts' / name
    parts.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        paths = list(pool.map(lambda part: download_part(part, parts), entry['parts']))
    partial = destination.with_name(name + '.partial')
    with partial.open('wb') as target:
        for path in paths:
            with path.open('rb') as source:
                shutil.copyfileobj(source, target, length=4 * 1024 * 1024)
    if partial.stat().st_size != entry['bytes'] or sha256(partial) != entry['sha256']:
        raise RuntimeError('Combined archive integrity mismatch: ' + name)
    partial.replace(destination)
    print('Verified complete archive: ' + str(destination), flush=True)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--file', action='append', default=[])
    parser.add_argument('--windows', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'model-downloads')
    args = parser.parse_args()
    names = list(args.file)
    if args.windows:
        names.append('medical-ai-workstation-windows-portable.zip')
    if not names:
        parser.error('Choose --windows or --file ARCHIVE_NAME.')
    for name in names:
        download_archive(name, args.output)


if __name__ == '__main__':
    main()
