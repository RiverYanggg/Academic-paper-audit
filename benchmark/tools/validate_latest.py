"""Cross-check every reported denominator and link, including standalone reference evidence."""
from pathlib import Path
import csv,json,re
from collections import Counter
root=Path(__file__).resolve().parents[1]
def rows(file):
    with (root/(file+'.csv')).open(encoding='utf-8-sig') as f:return list(csv.reader(f))[1:]
def read(file):return json.loads((root/file).read_text())
per_paper=rows('逐篇对比')
all_items=rows('逐项判分')
assert len(per_paper)==132 and len(all_items)==len(set(r[2] for r in all_items))==279
for r in per_paper:
    items=[x for x in all_items if x[0]==r[0]]
    assert len(items)==int(r[2])
    assert [sum(int(x[i]) for x in items) for i in range(4,7)]==list(map(int,r[3:6]))
for r in rows('专项逐项'):
    k=r[0]
    if r[4]=='1':assert r[8] in [x['fingerprint'] for x in read(f'web-refs/{k}/live.json')]
for k in (root/'rerun.txt').read_text().split():
    res=read(f'results/{k}.json')
    assert res['calculations']
    assert all(not (x['certainty']=='confirmed' and x['requires_correction'] and x['severity']=='LOW') for x in res['issues'])
    assert res['calculations']==read(f'web/{k}/report.json')['checks'][-1]['stats']['calculations']
for k in ('web','web-refs'):
    for f in (root/k).glob('P*/locate.json'):
        pages=json.loads((f.parent/'progress.json').read_text())['pages']
        for bb in json.loads(f.read_text()).values():
            for b in bb:assert 1<=b['page']<=len(pages) and all(0<=x<=1 for rect in b['rects'] for x in rect)
links=re.findall(r'href="([^"]+)"',(root/'评审对比.html').read_text())
assert len(links)>=142 and all((root/p).exists() for p in links)
print('verified',len(links),'links',Counter(row[-1] for row in all_items))
