from pathlib import Path
import json,collections
root=Path(__file__).resolve().parents[1]
def read(p):return json.loads(p.read_text())
refs=[read(p) for p in (root/'refs').glob('P*.json')]
print('ref stats',len(refs),sum(x['stats'].get('references',0) for x in refs),collections.Counter(x['status'] for x in refs))
for folder in ['baseline','']:
 d=root/folder
 v=collections.Counter(y['verdict'] for p in (d/'grading').glob('P*_verify.json') for y in read(p)['items'])
 print(folder,v)
print('attempts',sum('confirm read signals' in x for x in (root/'logs/review.txt').read_text().splitlines()))
print('coverage',collections.Counter(read(p)['status'] for p in (root/'results').glob('*.json')))
print('grade results',len(list((root/'grading').glob('P*_grade.json'))))
print('verify results',len(list((root/'grading').glob('P*_verify.json'))))
print('pending',[p.stem for p in (root/'refs').glob('P*.json') if not (root/'results'/p.name).exists()])
