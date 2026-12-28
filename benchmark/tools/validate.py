"""Validate every export using the original product's reader when run from that project's directory."""
from pathlib import Path
import json,sys
sys.path.insert(0,str(Path.cwd()))
from preflight import report,gate,context
root=Path(__file__).resolve().parents[1]
total=located=0
papers=list((root/'web').glob('P*'))
assert len(papers)==132
extra=list((root/'web-refs').glob('P*'))
assert len(extra)==10
for d in papers+extra:
 p=context.Project.load(root/'blind'/d.name/'paper.pdf',scope='pdf',workdir=d)
 r=report.load(p)
 if d in extra:
  assert not r['llm']
  raw=json.loads((root/'fullrefs'/(d.name+'.json')).read_text())
  assert {f['fingerprint'] for c in r['checks'] for f in c['findings']}=={f['fingerprint'] for c in raw['checks'] for f in c['findings']}
 assert gate.report_digest(r)==r['sha'] and gate.policy(p)==r['policy']
 assert p.paper.sha256==r['inputs']['pdf']
 for k in ('created','title','version','llm','checks'):assert k in r
 boxes=json.loads((d/'locate.json').read_text())
 live=json.loads((d/'live.json').read_text())
 steps=json.loads((d/'progress.json').read_text())['steps']
 assert len(steps)==len(r['checks'])-1
 F=[x for c in r['checks'] for x in c['findings'] if x['severity'] in ('MEDIUM','HIGH','BLOCKER')]
 assert len(live)==len(F)==len({x['fingerprint'] for x in F})
 for x in F:
  for k in ('fingerprint','check','category','severity','severity_zh','title','evidence','location','benign','action'):assert k in x
  total+=1;located+=bool(boxes[x['fingerprint']])
print(len(papers)+len(extra),'valid product reports',located,'of',total,'have locations')
