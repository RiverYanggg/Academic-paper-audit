"""Render a portable development manual using Pandoc and aggregate counts only."""
import html
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'
source = DOCS / '开发文档.md'
md = source.read_text()
data = json.loads((DOCS / 'metrics.json').read_text())
groups = data['groups']
order = ['开发集', '留出集', '植入错误', '假引用专项', '对照组']


def ratio(x, n):
    return f'{x}/{n} · {x/n:.2%}' if n else '—'


def table(head, rows):
    line = lambda row: '| ' + ' | '.join(map(str, row)) + ' |'
    return '\n'.join([line(head), line(['---'] * len(head)), *map(line, rows)])


def total(rows):
    return list(map(sum, zip(*rows)))


def summary():
    combined = total(groups.values())
    rows = []
    for key in order + ['合计']:
        count, n, old, bare, current = groups.get(key, combined)
        rows.append([key, count, ratio(old, n), ratio(bare, n), ratio(current, n)])
    yield table(['组别', '篇数', '历史 Preflight', '裸 Codex', '分组最新'], rows)
    yield '### 按问题类别查看漏检'
    rows = []
    for k, (n, old, bare, now) in sorted(data['types'].items(), key=lambda t: t[1][3]-t[1][0]):
        rows.append([k, n, old, bare, ratio(now, n), n-now])
    yield table(['类别', '标注', '历史检出', '裸模型检出', '最新检出', '漏检'], rows)
    yield '### 纯程序假引用专项'
    kinds = {'nonexistent':'虚构文献', 'fake_authors':'虚构作者', 'altered_title':'篡改题名', 'wrong_id':'编号错配'}
    rows = []
    for k, name in kinds.items():
        counts = data['ref_types'][k]
        rows.append([name, sum(counts.values()), counts.get('BLOCKER', 0), counts.get('MEDIUM', 0)])
    rows.append(['合计', *total([r[1:] for r in rows])])
    yield table(['类型', '检出', 'BLOCKER', 'MEDIUM'], rows)
    parsed, size, hits, extra, low, *_ = data['references']
    yield (f'切出 {parsed}/{size} 条。未改动且已切出的书目中，额外中高等级提醒占 {ratio(extra,parsed-hits)}，'
           f'另有 {low} 条低等级提醒。额外提醒尚未逐一确认是否有误，不能并入 Agent 的误报分子。')
    yield '### 通读结果与可判定提醒'
    a, b = (data['non_special'][x] for x in ['基线', 'Skill'])
    n = combined[1]-groups['假引用专项'][1]
    yield (f'排除专项的 122 篇，裸 Codex 检出 {ratio(a[0],n)}，Skill 通读检出 {ratio(b[0],n)}。'
           f'可判定提醒中的误报占比分别为 {ratio(a[1],a[2])} 和 {ratio(b[1],b[2])}。'
           f'无法判定的提醒由 {a[3]} 条增至 {b[3]} 条，不能断言真实误报率下降。')
    rows = []
    for k in order + ['通读合计']:
        _, n, hits, fp, judged, unknown = data['reviews'].get(k,total(data['reviews'].values()))
        rows.append([k,ratio(hits,n),ratio(fp,judged),unknown])
    yield table(['组别', '通读检出', '误报 / 可判定提醒', '无法判定'], rows)


flow = '''```text
                 PDF · 文件摘要与页码
                        │
         ┌──────────────┴─────────────┐
    Agent 独立通读              Python 程序检查
    论证、图表、实验            signals.json
         └──────────┬─────────────────┤
              交叉核实与补查           │ 仅程序
              review.json             │
                    └──────┬──────────┘
                       export.py
             报告 / 提醒 / 定位 / 进度
```'''
for key, val in [('FLOW', flow), ('METRICS', '\n\n'.join(summary()))]:
    begin, end = '<!-- '+key+' -->', '<!-- /'+key+' -->'
    pattern = re.escape(begin)+'(?:.*?'+re.escape(end)+')?'
    md = re.sub(pattern,lambda _:begin+'\n\n'+val+'\n\n'+end,md,flags=re.S)
source.write_text(md)
doc = md.split('\n',1)[1]
doc = re.sub(r'<!-- FLOW -->.*?<!-- /FLOW -->','<!-- DIAGRAM -->',doc,flags=re.S)
toc = []
for i, title in enumerate(re.findall(r'^## (.+)$',doc,re.M),1):
    toc.append(f'<a href="#s{i}"><b>{i:02}</b> {html.escape(title[3:])}</a>')
    doc = doc.replace('## '+title+'\n','## '+title+' {#s'+str(i)+'}\n')
body = subprocess.check_output(['pandoc','-f','gfm+raw_html+attributes','-t','html5','--wrap=none','--syntax-highlighting=none'],
                               text=True,input=doc)
body = re.sub(r'<table>.*?</table>',lambda m:'<div class="scroll">'+m.group()+'</div>',body,flags=re.S)
body = re.sub(r'<h4[^>]*>(\d\d)　(.+?) · ([a-z._]+)</h4>\s*(<p>.*?</p>)',
              r'<details class="check" open><summary><b>\1</b> \2 <code>\3</code></summary>\4</details>',body,flags=re.S)
assert body.count('class="check"') == 21
assert '<!-- DIAGRAM -->' in body
body = body.replace('<!-- DIAGRAM -->',(ROOT/'tools/flow.html').read_text())
template = (ROOT/'tools/manual.html').read_text()
result = template.replace('<!-- TOC -->',''.join(toc)).replace('<!-- BODY -->',body)
for link in re.findall('href="([^"]+)"', result):
    if link.startswith('#'):
        assert f'id="{link[1:]}"' in result,link
    else:
        assert (DOCS/link).exists(),link
(DOCS/'开发文档.html').write_text(result)
