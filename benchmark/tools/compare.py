"""Read only final decisions, never pass labels to a reviewer."""
from local import *
import csv,html,collections,random,statistics
from collections import Counter
sys.path.insert(0,str(skill/'scripts'))
from export import export
def read(f):return json.loads((root/f).read_text())
def write(f,rows):
 with (root/f).open('w',encoding='utf-8-sig',newline='') as out:csv.writer(out).writerows(rows)
def ratio(a,b):return f'{a}/{b} · {a/b:.2%}' if b else '—'
def pp(a,b):return f'{100*(b-a):+.2f}' if None not in [a,b] else '—'
def frac(a,b):return a/b if b else None
def table(head,rows):
 return '<div><table><thead><tr>'+''.join('<th>'+s+'</th>' for s in head.split('|'))+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(str(s))+'</td>' for s in row)+'</tr>' for row in rows)+'</tbody></table></div>'
names=dict(dev='开发集',test='留出集',fake_refs='假引用专项',planted='植入错误',clean='对照组')
labels={x['错误编号']:x for x in csv.DictReader((root/'keys/labels/errors.csv').open(encoding='utf-8-sig'))}
history={x['item']:int(x['level']>=2) for s,mode in [('dev','试验版 2'),('test','深度审查'),('planted','深度审查')] for x in read(f'keys/results/judged_{s}.json') if x['arm']==mode}
def outcomes(k,pre):
 res=read(pre+'results/'+k+'.json')
 issues={i+1:f for i,f in enumerate(res['issues'])}
 G=read(pre+'grading/'+k+'_grade.json')['items'];V=read(pre+'grading/'+k+'_verify.json')['items']
 verdict={x['index']:x for x in V}
 assert set(verdict)=={j for j,x in issues.items() if x['severity'] in ('MEDIUM','HIGH')} and len(verdict)==len(V)
 hits={x['iid']:(int(x['index'] in verdict),x['index'],x['why']) for x in G}
 assert len(hits)==len(G) and all(0<=x['index']<=len(issues) for x in G)
 return hits,Counter(x['verdict'] for x in V),verdict,issues,res
def fp(v):
 a,b,u=v['wrong']+v['trivial'],v['correct'],v['cannot_tell']
 assert a+b+u==v.total()
 return a,a+b,u
check()
partial='preview' in sys.argv
papers=[];items=[];alerts=[];covered=Counter();models=Counter();gaps=Counter();active=0
for k,(g,pid) in sorted(read('keys/map.json').items()):
 if partial and not all((root/'grading'/f'{k}_{s}.json').exists() for s in ['grade','verify']):continue
 A,X,*_=outcomes(k,'baseline/')
 B,Y,V,F,result=outcomes(k,'')
 assert A.keys()==B.keys()=={i for i,x in labels.items() if x['论文编号']==pid}
 models[result['model']]+=1
 active+=int(result['commands']>0)
 sig=read('signals/'+k+'.json')
 for c in sig['checks']:
  if c['check']=='citation.verify':covered.update(c['stats'].get('verdicts',{}))
  if c['status']!='ok':gaps[(c['check'],c['status'])]+=1
 out=root/'web'/k
 if k in (root/'rerun.txt').read_text().split() or 'refresh' in sys.argv or not (out/'report.json').exists():export(root/'blind'/k/'paper.pdf',sig,result,out)
 assert len(read('web/'+k+'/live.json'))==len(V)
 papers.append((k,g,len(B),sum(x[0] for x in A.values()),sum(x[0] for x in B.values()),X,Y,result['fallback']))
 for i,(hit,j,why) in B.items():
  items.append((k,g,i,labels[i]['错误类型'],history[i],A[i][0],hit,j,labels[i]['错误描述'],why))
 for j,v in V.items():
  f=F[j];alerts.append((k,names[g],j,f['check'],f['severity'],f['page'],f['title'],f['evidence'],v['verdict'],v['why']))
if not partial:assert len(papers)==132 and len(items)==len(labels)==len({x[2] for x in items})==279
def count(tag,rows):
 n=len(rows);h,a,b=[sum(x[i] for x in rows) for i in (4,5,6)]
 return [tag,ratio(h,n),ratio(a,n),ratio(b,n),pp(frac(a,n),frac(b,n)),sum(x[6]>x[5] for x in rows),sum(x[6]<x[5] for x in rows)]
rec=[];precision=[]
for g,name in list(names.items())+[(None,'合计')]:
 rows=[x for x in papers if not g or x[1]==g]
 rec.append(count(name,[x for x in items if not g or x[1]==g]))
 (a,m,u),(b,n,v)=[fp(sum((x[i] for x in rows),Counter())) for i in (5,6)]
 precision.append([name,len(rows),ratio(a,m),ratio(b,n),pp(frac(a,m),frac(b,n)),u,v,ratio(b+v,n+v)])
print(rec,precision,models,active,covered,gaps,flush=True)
if partial:sys.exit()
write('通读逐篇.csv',[['盲号','组别','标注','基线检出','Skill检出','基线误报','基线可判','基线未知','Skill误报','Skill可判','Skill未知','补查情况']]+[[k,names[g],n,a,b,*fp(x),*fp(y),gap] for k,g,n,a,b,x,y,gap in papers])
write('通读逐项.csv',[['盲号','组别','标注号','类别','历史Preflight','基线Codex','Skill','匹配序号','标注','理由']]+items)
write('提醒复核.csv',[['盲号','组别','编号','检查项','级别','页码','标题','依据','复核','理由']]+alerts)
types=[count(t,[x for x in items if x[3]==t]) for t,_ in Counter(x[3] for x in items).most_common()]
rng=random.Random(132);ds=[];fs=[]
for _ in range(5000):
 rows=rng.choices(papers,k=len(papers))
 ds.append(sum(x[4]-x[3] for x in rows)/sum(x[2] for x in rows))
 (a,m,_),(b,n,_)=[fp(sum((x[i] for x in rows),Counter())) for i in (5,6)]
 fs.append(b/n-a/m)
def ci(l):return f'{sorted(l)[125]*100:+.2f} 至 {sorted(l)[4874]*100:+.2f}'
h='分组|历史 Preflight|基线 Codex|Skill 通读|相对基线变化（百分点）|新增|丢失'
bycat=[]
for name in sorted({x[3].split('.')[0] for x in alerts}):
 vals=Counter(x[8] for x in alerts if x[3].split('.')[0]==name)
 a,b,u=fp(vals)
 bycat.append([name,b+u,vals['correct'],vals['wrong'],vals['trivial'],u,ratio(a,b)])
unknown={(x[0],x[2]) for x in alerts if x[8]=='cannot_tell'}
identified={(x[0],x[7]) for x in items if x[6]}
curve=[]
for k,g,i,t,hist,old,new,j,desc,why in items:
 if t!='曲线造假':continue
 where=labels[i]['位置']
 import re
 candidates=[f for c in read('signals/'+k+'.json')['checks'] if c['check'].startswith('randomness.') for f in c['findings'] if re.search(re.escape(where)+r'(?!\d)',f['location'])]
 curve.append([k,where,'、'.join(f['check'] for f in candidates) or '未匹配',old,new,j])
print('curve',curve,'unknown matched',len(unknown&identified),'categories',bycat,'CI',ci(ds),ci(fs))
from current import combine
intro=combine(items,papers,read,write,ratio,table,root,export)
page=f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>132 篇论文 · Skill 复测</title>
<style>body{{max-width:1150px;margin:auto;padding:4vw;background:#f4f6f5;color:#183634;font:16px/1.75 system-ui}}h1{{font-size:clamp(27px,4vw,45px)}}h2{{margin-top:42px}}div{{overflow:auto;border-radius:12px;background:white}}table{{border-collapse:collapse;width:100%;white-space:nowrap;font-size:14px;font-variant-numeric:tabular-nums}}th,td{{padding:12px;text-align:right;border-bottom:1px solid #e3ebe7}}td:first-child,th:first-child{{text-align:left}}th{{background:#15493e;color:white}}td:nth-child(4){{font-weight:bold;background:#e1f2e8}}a{{color:#116459}} small{{color:#44665d}}</style>
{intro}
<p>检出率从 <b>{rec[-1][2]}</b> 变为 <b>{rec[-1][3]}</b>。已判定提醒中的误报占比从 <b>{precision[-1][2]}</b> 变为 <b>{precision[-1][3]}</b>。</p>
<h2>已标注问题的检出率</h2>{table(h,rec)}
<p>同一处具体错误被中、高等级提醒指出才算命中。新增与丢失按同一标注配对。对照组无阳性标注。历史列沿用整篇预检结果，开发集为试验版 2，其余有标注组为深度审查，不混入定向检索。</p>
<h2>中高等级提醒的误报占比</h2>{table('分组|篇数|基线 Codex|Skill 通读|变化（百分点）|基线未知|本次未知|本次未知全算误报',precision)}
<p>独立 Codex 会话只看原文、相关页图和提醒。误读、算错、琐碎提醒计入分子，无法判定的提醒从分母排除。最右列给出保守上界。外部文献与随机数证据经常需要原文以外的材料。此处衡量提醒质量，缺少完整真阴性，不能据此计算统计学假阳性率。对照组仍可能有未标注问题。</p>
<h2>哪些提醒无法判定？</h2>{table('提交类别|中高等级|成立|误读或错误|琐碎|无法判断|误报占比',bycat)}
<p>按 Agent 提交的检查项归类，logic 含自主发现。{len(unknown)} 条无法判断的提醒中有 {len(unknown&identified)} 条被另一轮判分匹配到已知标注。两轮回答的问题不同，判分员可以看到标注，复核员只能看到论文和提醒。此处不根据标注事后修改复核结果。</p>
<h2>按问题类型</h2>{table(h,types)}
<h2>曲线证据是否保留？</h2>{table('盲号|已标注图号|对应程序信号|基线命中|本次命中|提醒序号',curve)}
<p>程序列按同篇同图号匹配，最终命中还要求独立判分确认具体异常。prng_figure 为伪随机数指纹，shared_noise 为共享噪声。匹配只说明数列特征，不能确定作者意图。</p>
<h2>如何解读变化</h2><p>以论文为单位配对重抽 5,000 次，检出率差的 95% 百分位区间为 {ci(ds)} 个百分点，误报占比差为 {ci(fs)} 个百分点。区间只反映论文抽样变化，未涵盖模型波动、标注偏差或评审误差。</p>
<p>全部输入通过哈希检查。模型 {html.escape(str(dict(models)))}，推理强度 medium。{active} 篇日志记录了工具调用。新方案同时改变技能、程序证据、书目查询和工具访问，无法单独推断哪种改动导致了差异。复用了开发时见过的样本，结果仅说明这批论文的表现。判分和复核均由模型完成，未作人工裁决。</p>
<h2>程序覆盖与缺口</h2><p>书目程序返回的各类计数为 {html.escape(str(dict(covered)))}。wrong_id 为附加标记。沿用的 125 篇使用约 125 秒启动预算。本轮 7 篇重新运行完整书目检查，取消单篇启动预算，允许 Agent 查询公开书目。未配置跨论文历史图库和查重库。</p>{table('程序项|状态|篇数',[[k,s,n] for (k,s),n in gaps.most_common()])}
<h2>逐篇证据</h2><p>选择盲号查看产品报告，查看原文请在本地打开 blind/盲号/paper.pdf。</p>'''+ '　'.join(f'<a href="web/{k}/report.json">{k}</a>' for k,*_ in papers)+'</html>'
(root/'评审对比.html').write_text(page)
