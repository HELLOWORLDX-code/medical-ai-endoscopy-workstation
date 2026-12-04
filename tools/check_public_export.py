"""Check the publication tree for local data, secrets and oversized Git files."""
from __future__ import annotations

from pathlib import Path
import argparse
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SECRET = re.compile(r'\b(?:sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{24,}|github_pat_[A-Za-z0-9_]{24,}|AIza[A-Za-z0-9_-]{30,}|AKIA[A-Z0-9]{16})\b|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----')
PROFILE = re.compile(r'(?i)(?:[a-z]:[\\/]+Users[\\/]+|/(?:home|Users)/)([\w.-][^\\/\s\"\'<>|?*`)]*)')
GENERIC_USERS = {'public', 'default', 'user', 'username', 'doctor', 'runneradmin', 'runner', 'root', '...', 'redacted'}
DENIED = {'.sqlite', '.sqlite3', '.db', '.pem', '.key', '.pfx', '.joblib', '.pt', '.pth', '.pdiparams'}
TEXT = {'.py', '.pyw', '.json', '.ts', '.tsx', '.js', '.mjs', '.cjs', '.rs', '.md', '.ps1', '.txt', '.toml', '.yml', '.yaml', '.lock', '.html', '.css', '.svg', '.ini', '.csv', '.cmd', '.bat', '.vbs', '.nsh'}


def text_issues(text: str) -> list[str]:
    issues = []
    if SECRET.search(text):
        issues.append('potential credential; value intentionally hidden')
    if any(match.group(1).lower() not in GENERIC_USERS for match in PROFILE.finditer(text)):
        issues.append('hard-coded private user profile; value intentionally hidden')
    return issues


def commit_issues(data: bytes) -> list[str]:
    issues = []
    for match in re.finditer(rb'(?m)^(?:author|committer) ([^\r\n]+) <([^<>\r\n]+)> ', data):
        name, email = match.group(1), match.group(2).lower()
        if not email.endswith(b'@users.noreply.github.com'):
            issues.append('non-anonymous commit email; value intentionally hidden')
        elif b'helloworldx-code@users.noreply.github.com' in email and name.lower() != b'helloworldx-code':
            issues.append('maintainer commit name differs from approved account alias; value hidden')
    return issues


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true', help='Also inspect all reachable Git history.')
    args = parser.parse_args()
    result = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, check=True)
    paths = [ROOT / item.decode('utf-8') for item in result.stdout.split(b'\x00') if item]
    errors = []
    for path in paths:
        relative = path.relative_to(ROOT).as_posix()
        if path.suffix.lower() in DENIED or path.name.startswith('.env'):
            errors.append((relative, 'local data or credential file'))
        if path.stat().st_size >= 100 * 1024**2:
            errors.append((relative, 'exceeds normal GitHub file limit'))
        if path.suffix.lower() in TEXT:
            try:
                text = path.read_text(encoding='utf-8-sig')
            except UnicodeDecodeError:
                if relative.startswith('third_party/'):
                    text = path.read_bytes().decode('latin-1')
                else:
                    errors.append((relative, 'unexpected text encoding'))
                    continue
            errors.extend((relative, reason) for reason in text_issues(text))
    history_blobs = 0
    if args.history:
        objects = subprocess.check_output(['git', 'rev-list', '--objects', '--all'], cwd=ROOT).splitlines()
        names = {}
        for line in objects:
            oid, _, name = line.partition(b' ')
            names[oid] = name.decode('utf-8', errors='replace')
        result = subprocess.run(['git', 'cat-file', '--batch'], cwd=ROOT, input=b'\n'.join(names) + b'\n', capture_output=True, check=True)
        import io
        stream = io.BytesIO(result.stdout)
        while header := stream.readline():
            oid, kind, size = header.strip().split(b' ')
            data = stream.read(int(size))
            stream.read(1)
            if kind == b'commit':
                errors.extend(('history/' + oid.decode()[:12], reason) for reason in commit_issues(data))
            if kind != b'blob':
                continue
            history_blobs += 1
            relative = names[oid]
            if Path(relative).suffix.lower() in TEXT:
                content = data.decode('utf-8-sig', errors='replace')
                errors.extend(('history/' + oid.decode()[:12] + '/' + relative, reason) for reason in text_issues(content))
    for path, reason in errors:
        print(f'FAIL {path}: {reason}')
    print(f'Publication scan: {len(paths)} tracked files; {history_blobs} history blobs; {len(errors)} findings.')
    if errors:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
