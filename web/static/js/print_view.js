// Printable / Save-to-PDF Report Sheet (#/jobs/:id/print) with pure-DOM Markdown & canonical labels.
import { api } from './api.js';
import { topbar } from './chrome.js';
import {
  CATEGORY_ZH, CERTAINTY_META, CHECK_ZH, SEV_META, SEV_ORDER, TRIAGE_META,
  fmtDuration, h, humanHarness, humanMode, readinessMeta, render, renderEvidence,
  renderMarkdown, set, sevLabel, stripDevTokens, when,
} from './dom.js';

export async function printView(jobId) {
  const nav = topbar();
  const wrap = h('main.print-wrap');
  render(nav, wrap);

  set(wrap, h('div.card', { style: 'padding:2rem' }, h('div.skel', { style: 'height:120px' })));

  const [D, AT] = await Promise.all([
    api(`/jobs/${encodeURIComponent(jobId)}`),
    api(`/jobs/${encodeURIComponent(jobId)}/attest`).catch(() => null),
  ]);
  const j = D.job || {};
  const enc = encodeURIComponent(jobId);
  const findings = [...(D.findings || [])].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9));
  const calcs = D.calculations || [];
  const RETIRED_CHECKS = new Set(['figure.gallery', 'text.overlap']);
  const checks = (D.checks || []).filter(c => !RETIRED_CHECKS.has(c.check));
  const gaps = checks.filter(c => c.status !== 'ok');
  const triage = D.triage || {};
  const rd = readinessMeta(j.readiness, j.counts);
  const dur = fmtDuration(j.duration_sec);

  document.title = `核查报告 · ${j.title || j.filename || jobId}`;

  const tr = (k, ...v) => h('tr', h('th', k), h('td', v));

  const signed = AT?.sign_state === 'valid';
  set(wrap,
    h('div.print-attest.noprint' + (signed ? '.ok' : ''),
      signed
        ? [h('span', '作者自查已签署。要导出含自查清单与签名的 PDF，请打印最终报告。'),
           h('a.btn.pri.sm', { href: `/api/jobs/${enc}/attest/export?format=html&inline=1&print=1`, target: '_blank', rel: 'noopener' }, '打印最终报告')]
        : [h('span', '此页只含自动核查结果，不含作者自查清单与签名。完成作者自查并签署后，可打印最终报告。'),
           h('a.btn.sm', { href: `#/jobs/${enc}/attest` }, '去作者自查 ›')]),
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
        renderMarkdown(D.summary, { autoStructure: true }),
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
              h('h3', { style: 'margin-bottom:.38rem' }, f.title),
              f.evidence && h('div', { style: 'margin-bottom:.42rem' }, renderEvidence(f.evidence)),
              f.action && h('div.ev-action', { style: 'margin-bottom:.32rem' },
                h('b', '修改建议'),
                renderMarkdown(f.action, { compact: true })),
              f.benign && h('div.ev-benign',
                h('b', '可能的合理解释：'),
                renderMarkdown(f.benign, { compact: true })),
              trInfo?.note && h('p.xs.sub', { style: 'margin-top:.28rem' }, `核对备注：${trInfo.note}`));
          }),

      calcs.length > 0 && [
        h('h2', `三、数值验算底稿（${calcs.length} 项）`),
        h('div.col', { style: 'gap:.55rem;margin-top:.45rem' },
          calcs.map((c, idx) => {
            if (c && typeof c === 'object') {
              const stMap = { consistent: ['一致', 'ok'], mismatch: ['不符', 'bad'], uncertain: ['存疑', 'warn'] };
              const [stZh, stCls] = stMap[c.status] || ['一致', 'ok'];
              const metaBits = [
                c.printed && `原文=${c.printed}`,
                c.computed && `验算=${c.computed}`,
                c.diff && `偏差=${c.diff}`,
              ].filter(Boolean).join(' · ');
              return h('div.print-card',
                h('div.row.wrap', { style: 'gap:.4rem;margin-bottom:.25rem' },
                  h('span.badge.' + stCls, stZh),
                  h('b.small', c.target || `验算 #${idx + 1}`),
                  c.page && h('span.faint.xs', `p.${c.page}`),
                  metaBits && h('span.xs.mono', metaBits)),
                renderMarkdown(c.detail || '', { autoStructure: true, compact: true }),
                c.action && h('p.xs.sub', { style: 'margin-top:.25rem' }, `建议：${c.action}`));
            }
            return h('div.print-card',
              h('div.xs.faint.num', { style: 'margin-bottom:.25rem;font-weight:600' }, `验算 #${idx + 1}`),
              renderMarkdown(c, { autoStructure: true, compact: true }));
          })),
      ],

      h('h2', '四、检查范围与核查盲区'),
      D.limitations && h('div', { style: 'margin-bottom:.65rem' },
        h('h3', { style: 'margin-bottom:.25rem' }, '需人工补查的盲区与缺失材料'),
        renderMarkdown(stripDevTokens(D.limitations), { autoStructure: true, compact: true })),
      D.fallback && h('div', { style: 'margin-bottom:.75rem' },
        h('h3', { style: 'margin-bottom:.25rem' }, 'AI 主动补查记录'),
        renderMarkdown(stripDevTokens(D.fallback), { autoStructure: true, compact: true })),
      gaps.length > 0
        ? [
            h('p.small', { style: 'font-weight:600;margin-bottom:.35rem' }, `未执行或未查全项（${gaps.length}/${checks.length}）：`),
            h('table.meta-t',
              gaps.map(c => tr(CHECK_ZH[c.check] || c.name || c.check, renderMarkdown(stripDevTokens(c.note || '未覆盖'), { compact: true })))),
          ]
        : h('p.sub.small', `全部 ${checks.length} 项检查均已完整覆盖。`),

      h('p.faint.xs.mono', { style: 'margin-top:1.5rem;padding-top:.8rem;border-top:1px solid var(--line)' },
        `Report ${(D.report?.sha || '—').slice(0, 16)} · Academic Paper Audit Studio`)
    )
  );

  return () => nav._cleanup?.();
}
