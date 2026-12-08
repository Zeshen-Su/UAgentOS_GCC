"""Count tracked source inventory; comments count, data and documentation do not."""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = {'.py', '.c', '.h', '.cpp', '.hpp', '.sh', '.bash', '.ps1',
              '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx', '.S'}


def inventory(root: Path) -> dict:
    paths = subprocess.check_output(
        ['git', 'ls-files', '-z'], cwd=root
    ).decode('utf-8').split('\0')
    files = []
    hashes = {}
    modules = {}
    for name in sorted(filter(None, paths)):
        path = root / name
        if path.suffix not in EXTENSIONS or path.is_symlink():
            continue
        raw = path.read_bytes()
        lines = raw.decode('utf-8-sig').splitlines()
        digest = hashlib.sha256(raw).hexdigest()
        row = dict(path=name, physical_lines=len(lines),
                   nonblank_lines=sum(bool(line.strip()) for line in lines),
                   sha256=digest, duplicate_of=hashes.get(digest))
        files.append(row)
        hashes.setdefault(digest, name)
        group = modules.setdefault(name.split('/')[0],
                                   dict(files=0, physical_lines=0, nonblank_lines=0))
        group['files'] += 1
        for key in ('physical_lines', 'nonblank_lines'):
            group[key] += row[key]
    unique = [row for row in files if row['duplicate_of'] is None]
    return dict(
        definition='Tracked source physical lines; comments included; not monthly contribution.',
        modules=modules, files=files,
        total={key: sum(row[key] for row in files)
               for key in ('physical_lines', 'nonblank_lines')},
        exact_content_deduplicated={key: sum(row[key] for row in unique)
                                    for key in ('physical_lines', 'nonblank_lines')},
    )


if __name__ == '__main__':
    print(json.dumps(inventory(ROOT), ensure_ascii=False, indent=2))
