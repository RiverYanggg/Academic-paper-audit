from pathlib import Path
import json,re,csv,collections
root=Path(__file__).resolve().parents[1]
rows=[]
for p in sorted((root/'results').glob('P*.json')):
 k=p.stem
 log=(root/'logs'/(k+'_review.log')).read_text()
 calls=re.findall(r'^/bin/[^\n]*?(?:\n(?!/bin/|exec$)[^\n]*)*? in /private/[^\n]*\n succeeded in [^\n]+:',log,re.M)
 proof=lambda word:sum(word in s for s in calls)
 result=json.loads(p.read_text())
 rows.append([k,result['model'],len(calls),log.count('name: academic-paper-audit'),proof('signals.json'),proof('python'),proof('pdftotext'),result['status'],result['elapsed_sec']])
print(len(rows),'Missing traces',[r[:5] for r in rows if not r[3] or not r[4]],'use',[sum(bool(x[i]) for x in rows) for i in range(2,7)])
with (root/'工具记录.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['盲号','模型','成功命令','技能正文出现','涉及程序结果','涉及Python','涉及pdftotext','通读状态','秒']);w.writerows(rows)
