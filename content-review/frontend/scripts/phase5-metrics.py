"""Count the complete frontend inventory and production assets, without rewriting them."""
import gzip,json,sys
from pathlib import Path
root=Path(__file__).resolve().parents[2]
dist=Path(sys.argv[1])
files=[]
for p in sorted((root/'frontend/src').rglob('*')):
    if p.suffix not in {'.js','.jsx','.css'} or '.test.' in p.name: continue
    b=p.read_bytes(); lines=b.decode().splitlines()
    files.append(dict(path=str(p.relative_to(root)),kind='css' if p.suffix=='.css' else 'js',lines=len(lines),nonempty=sum(bool(x.strip()) for x in lines),bytes=len(b)))
assets=[]
for p in sorted((dist/'assets').glob('*')):
    if p.suffix in {'.js','.css'}:
        b=p.read_bytes(); assets.append(dict(file=p.name,kind=p.suffix[1:],bytes=len(b),gzip=len(gzip.compress(b,mtime=0))))
result = dict(source=files,assets=assets,totals={k:{m:sum(f[m] for f in files if f['kind']==k) for m in ['lines','nonempty','bytes']} for k in ['js','css']})
if len(sys.argv) > 2:
    cold = json.loads(Path(sys.argv[2]).read_text())['cold']
    names = {Path(r['name']).name for r in cold[0]['resources'] if r['name'].endswith('.js')}
    initial = [a for a in assets if a['file'] in names]
    assert {a['file'] for a in initial} == names, 'Runtime assets must match this production build'
    result['initialRuntimeJs'] = dict(files=sorted(names), bytes=sum(a['bytes'] for a in initial), gzip=sum(a['gzip'] for a in initial))
    result['coldLoads'] = cold
print(json.dumps(result, indent=2))
