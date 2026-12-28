import re,json,sys
from pathlib import Path
from collections import Counter
r=Path(__file__).resolve().parents[1]
attempts=Counter()
for line in (r/'logs/review.txt').read_text().splitlines():
 if 'confirm read signals' in line:attempts[line.split()[1]]+=1
for k,n in attempts.items():
 dest=r/'results'/(k+'.json')
 if dest.exists() or n<2:continue
 log=(r/'logs'/(k+'_review.log')).read_text()
 calls=re.findall(r'^/bin/.*? in /private/[^\n]*\n succeeded in [^\n]+:',log,re.M|re.S)
 proof=[s for s in calls if 'signals.json' in s and re.search(r'cat |jq |json.load|read_text|open\(',s)]
 print(k,len(calls),len(proof))
 if not proof:continue
 obj=json.loads(log.strip().splitlines()[-1])
 assert 'issues' in obj and 'fallback' in obj
 obj.update(model=re.search(r'^model: (.+)',log,re.M)[1],commands=len(calls),elapsed_sec=round((r/'logs'/(k+'_review.log')).stat().st_mtime-(r/'signals'/(k+'.json')).stat().st_mtime,1))
 if 'recover' in sys.argv:
  dest.with_suffix('.tmp').write_text(json.dumps(obj,ensure_ascii=False,indent=2))
  dest.with_suffix('.tmp').replace(dest)
