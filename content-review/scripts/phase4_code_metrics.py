"""Count a reproducible runtime inventory without excluding new shared modules."""
import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT, text=True)


def runtime(path):
    p = Path(path)
    return (path.startswith(('backend/', 'frontend/src/'))
            and p.suffix in {'.py', '.js', '.jsx'}
            and not any(part in {'venv', '.venv', 'node_modules', '__pycache__'} for part in p.parts)
            and not p.name.startswith(('test_', 'verify_')) and '.test.' not in p.name)


def inventory(ref):
    files = git('ls-tree', '-r', '--name-only', ref).splitlines() if ref else [
        str(p.relative_to(ROOT)) for folder in ('backend', 'frontend/src')
        for p in (ROOT / folder).rglob('*') if p.is_file()]
    counts = {}
    for path in sorted(filter(runtime, files)):
        source = git('show', f'{ref}:{path}') if ref else (ROOT / path).read_text()
        lines = source.splitlines()
        counts[path] = {'physical': len(lines), 'nonblank': sum(bool(line.strip()) for line in lines)}
    return {'files': counts, 'physical': sum(x['physical'] for x in counts.values()),
            'nonblank': sum(x['nonblank'] for x in counts.values())}


if __name__ == '__main__':
    print(json.dumps({ref or 'working': inventory(ref) for ref in ('03a5674^', '03a5674', '1553b4b', None)},
                     ensure_ascii=False, indent=2))
