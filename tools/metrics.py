"""Aggregate local benchmark outputs. Only counts and category names leave benchmark/."""
import csv
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / 'benchmark'


def read(name):
    with (SOURCE / (name + '.csv')).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def sums(rows, *fields):
    return [sum(int(r[k] or 0) for r in rows) for k in fields]


def grouped(rows, key, *columns):
    return {k: [len(part), *sums(part, *columns)] for k in sorted({r[key] for r in rows})
            for part in [[r for r in rows if r[key] == k]]}


papers, items, refs, targets, agent = map(read, ['逐篇对比', '逐项判分', '专项逐篇', '专项逐项', '通读逐篇'])
assert len(papers) == len(agent) == len({x['盲号'] for x in papers})
assert len(items) == len({x['标注号'] for x in items})
for row in papers:
    part = [x for x in items if x['盲号'] == row['盲号']]
    assert len(part) == int(row['总数'])
    fields = ['历史Preflight', '裸Codex', '最新检出']
    assert sums(part, *fields) == sums([row], *fields)
    other, = [r for r in agent if r['盲号'] == row['盲号']]
    assert row['组别'] == other['组别']
    if row['组别'] != '假引用专项':
        assert row['最新检出'] == other['Skill检出']
    else:
        matched, = [r for r in refs if r['盲号'] == row['盲号']]
        assert row['最新检出'] == matched['命中']
        assert int(matched['命中']) == sum(int(x['检出']) for x in targets if x['盲号'] == row['盲号'])
assert sum(int(r['最新检出']) for r in papers) == sum(int(r['最新检出']) for r in items)
other = [r for r in agent if r['组别'] != '假引用专项']
snapshot = dict(
    groups=grouped(papers, '组别', '总数', '历史Preflight', '裸Codex', '最新检出'),
    types=grouped(items, '类别', '历史Preflight', '裸Codex', '最新检出'),
    sources=grouped(items, '来源', '最新检出'),
    papers_by_source=dict(Counter(p['来源'] for p in papers)),
    reviews=grouped(agent, '组别', '标注', 'Skill检出', 'Skill误报', 'Skill可判', 'Skill未知'),
    non_special={k: sums(other, k+'检出', k+'误报', k+'可判', k+'未知') for k in ['基线','Skill']},
    references=sums(refs, '解析','参考总数','命中','额外中高等级条目','额外低等级条目','未核实','未核编号','未解析'),
    ref_types={k:dict(Counter(x['等级'] for x in targets if x['类型']==k and x['检出']=='1'))
               for k in sorted({x['类型'] for x in targets})},
    ref_status=dict(Counter(x['状态'] for x in refs)))
path = ROOT/'docs/metrics.json'
old = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
snapshot |= {k: old[k] for k in ('calibrated', 'current') if k in old}      # written by benchmark/tools/rescore.py and ab.py
path.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False,sort_keys=True)+'\n')
