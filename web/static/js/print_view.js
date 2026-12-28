// Printable / Save-to-PDF Report Sheet (#/jobs/:id/print) with canonical product labels.
import { api } from './api.js';
import { topbar } from './chrome.js';
import {
  CATEGORY_ZH, CERTAINTY_META, CHECK_ZH, SEV_META, SEV_ORDER, TRIAGE_META,
  fmtDuration, h, humanHarness, humanMode, readinessMeta, render, set, sevLabel, when,
} from './dom.js';

export async function printView(jobId) {
  const nav = topbar();
  const wrap = h('main.print-wrap');
  render(nav, wrap);

  set(wrap, h('div.card', { style: 'padding:2rem' }, h('div.skel', { style: 'height:120px' })));

  const D = await api(`/jobs/${encodeURIComponent(jobId)}`);
  const j = D.job || {};
  const enc = encodeURIComponent(jobId);
  const findings = [...(D.findings || [])].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9));
  const calcs = D.calculations || [];
  const checks = D.checks || [];
  const gaps = checks.filter(c => c.status !== 'ok');
  const triage = D.triage || {};
  const rd = readinessMeta(j.readiness, j.counts);
  const dur = fmtDuration(j.duration_sec);

  document.title = `核查报告 · ${j.title || j.filename || jobId}`;

  const tr = (k, ...v) => h('tr', h('th', k), h('td', v));

  set(wrap,
    h('div.row.wrap.noprint', { style: 'margin-bottom:1rem' },
      h('a.btn.quiet.sm', { href: '#/jobs/' + enc }, '← 返回审阅工作台'),
      h('span.grow'),
      h('a.btn.sm', { href: `/api/jobs/${enc}/export?format=md`, download: '' }, '下载 Markdown'),
      h('a.btn.sm', { href: `/api/jobs/${enc}/export?format=json`, download: '' }, '下载 JSON'),
      h('a.btn.sm', { href: `/api/jobs/${enc}/export?format=html`, download: '' }, '下载离线 HTML'),
      h('button.btn.pri.sm', { type: 'button', onclick: () => window.print() }, '打印 / 存为 PDF')),

    h('article.sheet',
      h('div.row', { style: 'justify-content:space-between;align-items:flex-start;gap:1rem' },
        h('div',
          h('p.sub.small', 'Academic Paper Audit · 投稿前可信度核查报告'),
          h('h1', j.title || j.filename || jobId)),
        h('span.badge.' + rd.cls, rd.label)),

      h('table.meta-t',
        tr('文件名称', j.filename || '—', j.pages ? `（${j.pages} 页）` : ''),
        tr('文件指纹', h('span.mono', (j.pdf_sha256 || D.report?.inputs?.pdf || '—').slice(0, 32))),
        tr('核查方式', humanMode(j.mode), j.online ? ' · 联网核验参考文献' : ' · 离线隐私模式'),
        tr('审稿引擎', humanHarness(j.harness, j.model), j.model ? ` (${j.model})` : ''),
        tr('完成时间', when(j.finished || D.report?.created || j.created), dur ? ` · 耗时 ${dur}` : '')),

      D.summary && [
        h('h2', '一、核查综述'),
        h('p', { style: 'line-height:1.7' }, D.summary),
      ],

      h('h2', `二、问题明细（共 ${findings.length} 条）`),
      findings.length === 0
        ? h('p.sub', '本次未检出需要关注的问题。')
        : findings.map((f, idx) => {
            const sm = SEV_META[f.severity] || { label: sevLabel(f.severity), cls: f.severity || 'INFO' };
            const cm = f.certainty ? CERTAINTY_META[f.certainty] : null;
            const trInfo = triage[f.fingerprint] || f.triage;
            const tm = trInfo?.status && trInfo.status !== 'open' ? TRIAGE_META[trInfo.status] : null;
            return h(`section.print-card.sev-${sm.cls}`,
              h('div.row.wrap', { style: 'gap:.38rem;margin-bottom:.32rem' },
                h('span.faint.xs.num', `#${idx + 1}`),
                h('span.sv.' + sm.cls, sm.label),
                cm && h('span.badge.' + cm.cls, cm.label),
                f.category && h('span.badge.muted', CATEGORY_ZH[f.category] || f.category),
                tm && h('span.badge.' + tm.cls, tm.label),
                h('span.grow'),
                h('span.sub.xs', f.location || '—')),
              h('h3', { style: 'margin-bottom:.32rem' }, f.title),
              f.evidence && h('p.small', { style: 'white-space:pre-wrap;color:var(--ink-2);margin-bottom:.34rem' }, f.evidence),
              f.action && h('p.xs', { style: 'margin-top:.2rem;color:#0a4835' }, h('b', '修改建议：'), f.action),
              f.benign && h('p.xs.sub', { style: 'margin-top:.18rem' }, `可能的合理解释：${f.benign}`),
              trInfo?.note && h('p.xs.sub', { style: 'margin-top:.22rem' }, `核对备注：${trInfo.note}`));
          }),

      calcs.length > 0 && [
        h('h2', `三、数据复算追溯（${calcs.length} 条）`),
        h('ol', { style: 'padding-left:1.3em;margin:.4rem 0 0;font-size:.9rem;line-height:1.62' },
          calcs.map(c => h('li', { style: 'margin-bottom:.42rem;white-space:pre-wrap' }, c))),
      ],

      h('h2', '四、覆盖范围与缺口说明'),
      D.limitations && h('p.small', { style: 'margin-bottom:.5rem;white-space:pre-wrap' }, h('b', '覆盖局限与缺失材料：'), D.limitations),
      D.fallback && h('p.small', { style: 'margin-bottom:.65rem;white-space:pre-wrap' }, h('b', '主动补查记录：'), D.fallback),
      gaps.length > 0
        ? [
            h('p.small', { style: 'font-weight:600;margin-bottom:.35rem' }, `未执行或未查全项（${gaps.length}/${checks.length}）：`),
            h('table.meta-t',
              gaps.map(c => tr(CHECK_ZH[c.check] || c.name || c.check, c.note || '未覆盖'))),
          ]
        : h('p.sub.small', `全部 ${checks.length} 项检查均已完整覆盖。`),

      h('p.faint.xs.mono', { style: 'margin-top:1.5rem;padding-top:.8rem;border-top:1px solid var(--line)' },
        `Report ${(D.report?.sha || '—').slice(0, 16)} · Academic Paper Audit Studio`)
    )
  );

  return () => nav._cleanup?.();
}
