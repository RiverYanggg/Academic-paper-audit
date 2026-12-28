"""Combine per-item scores only. The two evaluation modes have distinct denominators for false alarms."""
from score_refs import score
from collections import Counter
def combine(items,papers,read,write,ratio,table,root,export):
    rr,stats,extra=score()
    refs={x[2]:x for x in rr}
    active=set((root/'rerun.txt').read_text().split())
    assert len(active)==7
    for pid,k,*_ in stats:
        if not (root/'web-refs'/k/'report.json').exists():
            export(root/'blind'/k/'paper.pdf',read(f'fullrefs/{k}.json'),None,root/'web-refs'/k)
    rows=[]
    for k,g,i,t,h,a,b,j,desc,why in items:
        if g=='fake_refs':
            x=refs[i]
            b,j,why=x[4],x[8],x[7] or '没有匹配到相应的书目异常'
            src='纯程序书目'
        else:src='本轮通读' if k in active else '沿用通读'
        rows.append([k,g,i,t,h,a,b,j,desc,why,src])
    assert len(rows)==279 and len({x[2] for x in rows})==279
    write('逐项判分.csv',[['盲号','组别','标注号','类别','历史Preflight','裸Codex','最新检出','提醒序号或指纹','标注','理由','来源']]+rows)
    names=dict(dev='开发集',test='留出集',fake_refs='假引用专项',planted='植入错误',clean='对照组')
    overview=[]
    for g,name in list(names.items())+[(None,'合计')]:
        group=[x for x in rows if g is None or x[1]==g]
        n=len(group)
        overview.append([name,*[ratio(sum(x[j] for x in group),n) for j in (4,5,6)],'纯程序' if g=='fake_refs' else '7 篇重审 + 4 篇沿用' if g=='planted' else '沿用' if g else '分组汇总'])
    bypaper=[['盲号','组别','总数','历史Preflight','裸Codex','最新检出','来源','通读复核误报','通读可判','通读未知','程序额外中高等级条目']]
    for k,g,n,a,b,x,y,_ in papers:
        selected=[r for r in rows if r[0]==k]
        fields=[sum(r[j] for r in selected) for j in (4,5,6)]
        alarms=[y['wrong']+y['trivial'],y.total()-y['cannot_tell'],y['cannot_tell']]
        if g=='fake_refs':alarms=['','','',next(z[6] for z in stats if z[1]==k)]
        else:alarms.append('')
        bypaper.append([k,names[g],n,*fields,'纯程序书目' if g=='fake_refs' else '本轮通读' if k in active else '沿用通读',*alarms])
    write('逐篇对比.csv',bypaper)
    classes={'nonexistent':'虚构文献','fake_authors':'虚构作者','altered_title':'篡改题名','wrong_id':'编号错配'}
    bytype=[]
    for key,name in classes.items():
        sub=[x for x in rr if x[3]==key]
        bytype.append([name,ratio(sum(x[4] for x in sub),len(sub)),*[sum(x[4] and x[5]==v for x in sub) for v in ('BLOCKER','HIGH','MEDIUM')]])
    total=sum(z[2] for z in stats);additional=sum(z[6] for z in stats)
    p=[r for r in rows if r[0] in active]
    q=[r for r in rows if r[1]!='fake_refs']
    Y=sum((r[6] for r in papers if r[1]!='fake_refs'),Counter())
    X=sum((r[5] for r in papers if r[1]!='fake_refs'),Counter())
    def rate(v):return ratio(v['wrong']+v['trivial'],v.total()-v['cannot_tell'])
    print('Main',overview,'rechecked',sum(x[6] for x in p),len(p),'non-special',sum(x[6] for x in q),len(q),X,Y,'refs',stats,bytype)
    print('planted misses',[(x[2],x[7],x[9]) for x in rows if x[1]=='planted' and not x[6]])
    planted=sum((r[6] for r in papers if r[1]=='planted'),Counter())
    flags=[]
    matched={(row[0],row[7]):row[2] for row in rows if row[6] and row[1]=='planted'}
    for k,g,*_ in papers:
        if g!='planted':continue
        findings=read(f'results/{k}.json')['issues']
        for v in read(f'grading/{k}_verify.json')['items']:
            if v['verdict'] in ('wrong','trivial'):
                j=v['index']
                flags.append([k,matched.get((k,j),'无'),findings[j-1]['title'],v['verdict'],v['why']])
    page=f"""<small>针对性复测　·　7 篇重新通读　·　10 篇纯程序查引　·　115 篇沿用</small>
<h1>论文核查结果与专项复测</h1>
<p>按各组最新结果汇总，已知问题检出 <b>{overview[-1][3]}</b>。本轮按旧漏检挑选论文，未重做全量盲测。假引用专项直接采用程序判定，其余组采用通读后保留的中高等级提醒。此数值不能代表全新样本的预期表现。</p>
<a href="逐篇对比.csv">逐篇对比</a>　<a href="逐项判分.csv">逐项判分</a>　<a href="专项逐项.csv">书目证据</a>　<a href="专项额外提醒.csv">额外提醒</a>　<a href="工具记录.csv">工具记录</a>
<h2>最新检出率</h2>{table('分组|历史 Preflight 整篇|裸 Codex|最新结果|最新结果来源',overview)}
<p>7 篇重审论文内全部标注均重新评分，命中 {ratio(sum(x[6] for x in p),len(p))}。其余 4 篇植入组论文使用上轮结果。历史列为原系统整篇评测，和本次单独运行的书目程序属于不同流程。</p>
<h2>植入组 · 判分与复核</h2>
<p>植入组可判定提醒的误报占比为 {rate(planted)}，另有 {planted['cannot_tell']} 条无法判定。判分检查有没有指出被植入的改动，独立复核判断原文是否足以要求作者修正。两者可能有分歧，保留两轮原始结论。</p>
<section style="white-space:normal">{''.join('<p><b>'+k+' · '+i+' · '+v+'</b> '+__import__('html').escape(t)+'<br>'+__import__('html').escape(w)+'</p>' for k,i,t,v,w in flags)}</section>
<h2>假引用专项 · 纯 Python</h2>{table('异常|命中|BLOCKER|HIGH|MEDIUM',bytype)}
<p>10 篇匿名 PDF 先全量核验，结束后按题名、作者、异常类型和等级匹配标注。无模型参与此项判分。共切出 {total} 条，原始标注共 {sum(z[3] for z in stats)} 条。未改动的已切出书目中，有 {ratio(additional,total-40)} 触发额外中高等级提醒，另有 {sum(z[7] for z in stats)} 条低等级提醒。额外提醒尚未逐一确认为误报。该比例以未改动条目为分母，不能和通读提醒误报占比混算。</p>
{table('论文|盲号|切出|总数|状态|命中|额外中高|额外低|未核实|未核编号|未解析',stats)}
<p>纯程序报告　"""+'　'.join(f'<a href="web-refs/{r[1]}/report.json">{r[0]}</a>' for r in stats)+f"""</p>
<h2>同口径误报复核 · 排除 10 篇专项</h2>
<p>其余 122 篇通读检出 {ratio(sum(x[6] for x in q),len(q))}。按可判定的中高等级提醒计，裸 Codex 误报占比 {rate(X)}，Skill 为 {rate(Y)}。无法判断的提醒分别是 {X['cannot_tell']} 和 {Y['cannot_tell']} 条。没有完整真阴性标注，不能据此推算统计学假阳性率。</p>
<hr><h2>附录 · 全部 132 篇的 Agent 通读口径</h2><p>为保持评审方式可比，本附录的 10 篇假引用仍用上次 Agent 通读记录，不用专项程序分数替代。以下误报、分类、配对区间与产品报告都对应通读口径。<a href="通读逐项.csv">通读判分</a>　<a href="通读逐篇.csv">通读逐篇</a>　<a href="提醒复核.csv">提醒复核</a></p>"""
    return page
