"""Render a portable, presentation-grade development manual using Pandoc and aggregate counts only."""
import html
import json
import re
import subprocess
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'
source = DOCS / '开发文档.md'
md = source.read_text(encoding='utf-8')
data = json.loads((DOCS / 'metrics.json').read_text(encoding='utf-8'))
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
        count, n, _, _, current = groups.get(key, combined)
        rows.append([key, count, n or '—', ratio(current, n), n - current if n else '—'])
    yield table(['组别', '篇数', '已知问题', '检出', '未检出'], rows)
    yield '对照组没有已知问题，只用来观察误报。'
    yield '### 按问题类别'
    rows = []
    for k, (n, _, _, now) in sorted(data['types'].items(), key=lambda t: t[1][3] - t[1][0]):
        rows.append([k, n, ratio(now, n), n - now])
    yield table(['类别', '已知问题', '检出', '未检出'], rows)
    yield '### 假引用专项'
    kinds = {'nonexistent': '虚构文献', 'fake_authors': '虚构作者', 'altered_title': '篡改题名', 'wrong_id': '编号错配'}
    rows = []
    for k, name in kinds.items():
        counts = data['ref_types'][k]
        rows.append([name, sum(counts.values()), counts.get('BLOCKER', 0), counts.get('MEDIUM', 0)])
    rows.append(['合计', *total([r[1:] for r in rows])])
    yield table(['类型', '检出', 'BLOCKER', 'MEDIUM'], rows)
    parsed, size, hits, extra, low, *_ = data['references']
    yield (f'程序从 {size} 条参考文献中切出 {parsed} 条，植入的 {hits} 条全部检出。未改动的条目中，'
           f'{ratio(extra, parsed - hits)} 触发了中、高等级提醒，另有 {low} 条低等级提醒。这些额外提醒尚未逐一确认是否属实。')
    yield '### 提醒的误报情况'
    hits_a, fp_a, judged_a, unknown_a = data['non_special']['Skill']
    n = combined[1] - groups['假引用专项'][1]
    yield f'以下为 Agent 通读的 122 篇，不含假引用专项。通读检出 {ratio(hits_a, n)}。'
    rows = []
    for k in [k for k in order if k != '假引用专项']:
        _, _, _, fp, judged, unknown = data['reviews'][k]
        rows.append([k, ratio(fp, judged), unknown])
    rows.append(['合计', ratio(fp_a, judged_a), unknown_a])
    yield table(['组别', '误报 / 可判定提醒', '无法判定'], rows)


def calibrated(c):
    rows = [[k, n, ratio(x, n), n - x] for k, (x, n) in c['groups'].items()]
    rows.append(['合计', c['known'], ratio(c['detected'], c['known']), c['known'] - c['detected']])
    yield table(['组别', '已知问题', '检出', '未检出'], rows)
    rows = [[k, n, ratio(x, n), n - x] for k, (x, n) in sorted(c['types'].items(), key=lambda t: t[1][0] - t[1][1])]
    yield table(['类别', '已知问题', '检出', '未检出'], rows)


def alerts():
    rows = [[k, mode, n, f'{total / n:.1f}', ratio(bad, total - unknown), unknown]
            for k, modes in data['current']['alerts'].items() for mode, (n, total, bad, unknown) in modes.items()]
    yield table(['组别', '做法', '篇数', '每篇提醒', '误报 / 可判定提醒', '无法判定'], rows)


def check_misses():
    """The hand-written miss list must agree with the aggregate snapshot."""
    listed = Counter(re.findall(r'^\| P\d{3} \| ([^|]+?) \|', md.split('## 09 ')[1].split('\n## ')[0], re.M))
    expected = {k: v[0] - v[3] for k, v in data['types'].items() if v[0] > v[3]}
    assert listed == expected, f'miss list {dict(listed)} != metrics {expected}'


arch_md = '''```mermaid
flowchart TB
    subgraph L3["Layer 3 · 产品化 Web 工作台 (web/)"]
        UI["零构建 ES-Module SPA (web/static/)<br/>分栏 PDF 阅读 · 高亮定位 · Triage · 导出"]
        API["FastAPI + SSE 实时流 (web/app.py)<br/>SQLite WAL 队列 · 取消/重试 · 追问对话"]
        UI <--> API
    end
    subgraph L2["Layer 2 · 多 Harness 统一适配层 (harnesses/)"]
        AD["harnesses/adapters.py<br/>probe / run_audit / run_chat / 脱敏 / 超时恢复"]
        H1["Codex (codex exec)"]
        H2["AntiGravity (agy -p)"]
        H3["Claude Code + DeepSeek API"]
        H4["DeepSeek Harness (dsh)"]
        AD --> H1 & H2 & H3 & H4
    end
    subgraph L1["Layer 1 · 确定性核验与契约内核 (.agents/skills/)"]
        SK["SKILL.md + review.schema.json"]
        SC["scan.py (21 项常规程序检查)"]
        EX["export.py + locate.py + derived.py / entries.py"]
    end
    API --> AD
    AD --> SK & SC & EX
```'''

flow_md = '''```mermaid
flowchart TD
    PDF["PDF 输入 (上传 / 基准快选)<br/>SHA-256 校验 · 渲染 p1..pN.jpg"]
    PDF --> A["路径 A · Agent 独立通读<br/>Codex / AntiGravity / Claude / DSH"]
    PDF --> B["路径 B · 确定性程序核验 (scan.py)<br/>21 项检查 → signals.json"]
    B -->|"复核程序候选 + 补查缺口"| A
    A -->|"Codex：第二个会话只查漏"| A
    A -->|"review.json (schema 校验)"| E["export.py + locate.py<br/>report / live / locate / progress"]
    B -->|"纯程序模式 (免模型密钥)"| E
    E --> W["Web 工作台 (SSE / PDF 高亮 / Triage / Q&A)"]
    E --> O["离线导出 (Markdown / JSON / HTML / PDF)"]
```'''

check_misses()
replacements = [
    ('ARCH', arch_md),
    ('FLOW', flow_md),
    ('CURRENT', '\n\n'.join([*calibrated(data['current']), *alerts()])),
    ('CALIBRATED', '\n\n'.join(calibrated(data['calibrated']))),
    ('METRICS', '\n\n'.join(summary())),
]
for key, val in replacements:
    begin, end = '<!-- ' + key + ' -->', '<!-- /' + key + ' -->'
    if begin in md:
        pattern = re.escape(begin) + '(?:.*?' + re.escape(end) + ')?'
        md = re.sub(pattern, lambda _, b=begin, v=val, e=end: b + '\n\n' + v + '\n\n' + e, md, flags=re.S)
source.write_text(md, encoding='utf-8')

doc = md.split('\n', 1)[1]
doc = re.sub(r'<!-- ARCH -->.*?<!-- /ARCH -->', '<!-- DIAGRAM_ARCH -->', doc, flags=re.S)
doc = re.sub(r'<!-- FLOW -->.*?<!-- /FLOW -->', '<!-- DIAGRAM_FLOW -->', doc, flags=re.S)
doc = re.sub(r'<!-- E2E_VIZ -->.*?<!-- /E2E_VIZ -->', '<!-- DIAGRAM_E2E -->', doc, flags=re.S)
doc = re.sub(r'<!-- CURRENT -->(.*?)<!-- /CURRENT -->', r'<div class="metrics-wrap">\n\1\n</div>', doc, flags=re.S)
doc = re.sub(r'<!-- CALIBRATED -->(.*?)<!-- /CALIBRATED -->', r'<div class="metrics-wrap">\n\1\n</div>', doc, flags=re.S)
doc = re.sub(r'<!-- METRICS -->(.*?)<!-- /METRICS -->', r'<div class="metrics-wrap">\n\1\n</div>', doc, flags=re.S)

toc = []
for i, title in enumerate(re.findall(r'^## (.+)$', doc, re.M), 1):
    label = re.sub(r'^\d{2}\s+', '', title)
    toc.append(f'<a href="#s{i}"><b>{i:02}</b> {html.escape(label)}</a>')
    doc = doc.replace('## ' + title + '\n', '## ' + title + ' {#s' + str(i) + '}\n', 1)

body = subprocess.check_output(
    ['pandoc', '-f', 'gfm+raw_html+attributes', '-t', 'html5', '--wrap=none', '--syntax-highlighting=none'],
    text=True,
    input=doc,
)
body = re.sub(r'<table>.*?</table>', lambda m: '<div class="scroll">' + m.group() + '</div>', body, flags=re.S)
body = re.sub(
    r'<h4[^>]*>(\d\d)　(.+?) · ([a-z._]+)</h4>\s*(<p>.*?</p>)',
    r'<details class="check" open><summary><b>\1</b> \2 <code>\3</code></summary>\4</details>',
    body,
    flags=re.S,
)
assert body.count('class="check"') == 21, f'expected 21 check cards, got {body.count("class=\"check\"")}'
for marker, fname in [
    ('<!-- DIAGRAM_ARCH -->', 'arch.html'),
    ('<!-- DIAGRAM_FLOW -->', 'flow.html'),
    ('<!-- DIAGRAM_E2E -->', 'e2e_viz.html'),
]:
    assert marker in body, f'missing marker {marker}'
    body = body.replace(marker, (ROOT / 'tools' / fname).read_text(encoding='utf-8'))

template = (ROOT / 'tools/manual.html').read_text(encoding='utf-8')
result = template.replace('<!-- TOC -->', ''.join(toc)).replace('<!-- BODY -->', body)

for link in re.findall(r'href="([^"]+)"', result):
    if link.startswith('#'):
        assert f'id="{link[1:]}"' in result, f'broken anchor: {link}'
    elif link.startswith(('http://', 'https://')):
        continue
    else:
        assert (DOCS / link).exists(), f'broken relative link: {link}'

(DOCS / '开发文档.html').write_text(result, encoding='utf-8')
print(f'Built {DOCS / "开发文档.html"} ({len(result):,} bytes, {len(toc)} sections, 21 check cards)')
