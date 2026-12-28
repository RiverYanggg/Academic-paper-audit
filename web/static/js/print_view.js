// Printable / Save-to-PDF Report Sheet (#/jobs/:id/print).
import { api } from './api.js';
import { topbar } from './chrome.js';
import {
  CATEGORY_ZH, CERTAINTY_META, HARNESS_LABEL, MODE_LABEL, SEV_META, SEV_ORDER,
  TRIAGE_META, fmtDuration, h, render, set, when,
} from './dom.js';

export async function printView(jobId) {
  const nav = topbar('dashboard');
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
      h('div.row', { style: 'justify-content:space-between;align-items:flex-start' },
        h('div',
          h('p.sub.small', 'Academic Paper Audit · 投稿前可信度核查报告'),
          h('h1', j.title || j.filename || jobId)),
        h('span.badge.' + (findings.some(f => ['BLOCKER', 'HIGH'].includes(f.severity)) ? 'warn' : 'ok'),
          `共 ${findings.length} 条发现`)),

      h('table.meta-t',
        tr('文件名称', j.filename || '—', j.pages ? `（${j.pages} 页）` : ''),
        tr('文件 SHA-256', h('span.mono', j.pdf_sha256 || D.report?.inputs?.pdf || '—')),
        tr('核查模式', MODE_LABEL[j.mode] || j.mode || '—', j.online ? ' · 联网书目核验' : ' · 离线模式'),
        tr('AI Harness / 模型', HARNESS_LABEL[j.harness] || j.harness || '—', j.model ? ` (${j.model})` : ''),
        tr('完成时间与耗时', when(j.finished || D.report?.created || j.created), j.duration_sec != null ? ` · 耗时 ${fmtDuration(j.duration_sec)}` : '')),

      D.summary && [
        h('h2', '一、核查综述'),
        h('p', { style: 'line-height:1.7' }, D.summary),
      ],

      h('h2', `二、发现明细（${findings.length} 条）`),
      findings.length === 0
        ? h('p.sub', '本次未检出需要关注的问题。')
        : findings.map((f, idx) => {
            const sm = SEV_META[f.severity] || { label: f.severity_zh || f.severity, cls: f.severity };
            const cm = f.certainty ? CERTAINTY_META[f.certainty] : null;
            const trInfo = triage[f.fingerprint] || f.triage;
            const tm = trInfo?.status && trInfo.status !== 'open' ? TRIAGE_META[trInfo.status] : null;
            return h('section.print-card',
              h('div.row.wrap', { style: 'gap:.4rem;margin-bottom:.35rem' },
                h('span.faint.xs.num', `#${idx + 1}`),
                h('span.sv.' + sm.cls, f.severity_zh || sm.label),
                cm && h('span.badge.' + cm.cls, cm.label),
                f.impact && h('span.badge.muted', `影响:${f.impact}`),
                f.requires_correction && h('span.badge.bad', '需修正'),
                f.category && h('span.badge.muted', CATEGORY_ZH[f.category] || f.category),
                tm && h('span.badge.' + tm.cls, tm.label),
                h('span.grow'),
                h('span.sub.xs', f.location || '—')),
              h('h3', { style: 'margin-bottom:.35rem' }, f.title),
              f.evidence && h('p.small', { style: 'white-space:pre-wrap;color:var(--ink-2);margin-bottom:.35rem' }, f.evidence),
              f.benign && h('p.xs.sub', `合理解释：${f.benign}`),
              f.action && h('p.xs', { style: 'margin-top:.2rem' }, h('b', '建议：'), f.action),
              trInfo?.note && h('p.xs.sub', { style: 'margin-top:.25rem' }, `核对备注：${trInfo.note}`));
          }),

      calcs.length > 0 && [
        h('h2', `三、数据复算追溯（${calcs.length} 条）`),
        h('ol', { style: 'padding-left:1.3em;margin:.4rem 0 0;font-size:.9rem;line-height:1.6' },
          calcs.map(c => h('li', { style: 'margin-bottom:.4rem;white-space:pre-wrap' }, c))),
      ],

      h('h2', '四、覆盖范围、补查与缺口声明'),
      D.limitations && h('p.small', { style: 'margin-bottom:.5rem;white-space:pre-wrap' }, h('b', '局限与缺失材料：'), D.limitations),
      D.fallback && h('p.small', { style: 'margin-bottom:.65rem;white-space:pre-wrap' }, h('b', '主动补查记录：'), D.fallback),
      gaps.length > 0
        ? [
            h('p.small', { style: 'font-weight:600;margin-bottom:.35rem' }, `未执行或未查全检查项（${gaps.length}/${checks.length}）：`),
            h('table.meta-t',
              gaps.map(c => tr(`${c.name} (${c.status})`, c.note || '—'))),
          ]
        : h('p.sub.small', `全部 ${checks.length} 项检查均已完成（ok）。`),

      h('p.faint.xs.mono', { style: 'margin-top:1.5rem;padding-top:.8rem;border-top:1px solid var(--line)' },
        `Report SHA: ${(D.report?.sha || '—').slice(0, 16)} · Generated by Academic Paper Audit Studio`)
    )
  );

  return () => nav._cleanup?.();
}
