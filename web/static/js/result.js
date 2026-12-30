// Result page: the PDF on the left; 问题清单 and 核查明细 on the right.
import { api, busy, confirmBox, toast } from './api.js';
import {
  CHECK_ZH, GROUPS, LEVELS, clean, evidenceParts, h, levelOf, pageOf, popMenu, renderMarkdown, set, splitPoints,
} from './dom.js';
import { openSign } from './sign.js';
import { createViewer } from './viewer.js';

export function createResult(id, { reload }) {
  const path = '/jobs/' + encodeURIComponent(id);
  let D = null;
  let tab = 'issues';
  let sel = null;
  let lv = '';             // level filter
  let check = '';          // check filter, set from 核查明细
  const cards = new Map(); // fingerprint -> { el, f }
  let order = [];

  const viewer = createViewer(id, {
    onPickFinding: (fp, li) => { show('issues'); select(fp, { scrollCard: true }); viewer.markActive(fp, li); },
    onModeChange: m => { body.dataset.m = m; paintMobile(); },
  });

  // ---------------------------------------------------------------- Header
  const title = h('h1');
  const exportBtn = h('button.btn.pri.sm', { type: 'button' }, '导出');
  const menu = popMenu(exportBtn, close => {
    const url = q => `/api${path}/export?${q}`;
    return [
      h('button.pop-item', { type: 'button', onclick: () => { close(); sign(); } }, D.sign_state === 'valid' ? '已签字' : D.sign_state === 'stale' ? '重新签字' : '签字'),
      h('div.pop-line'),
      h('button.pop-item', { type: 'button', onclick: () => { close(); pdf(url('format=pdf'), url('format=html&inline=1&print=1')); } }, 'PDF'),
      h('a.pop-item', { href: url('format=html'), download: '', onclick: close }, 'HTML'),
    ];
  });
  const mobile = h('div.seg.only-narrow');
  const head = h('header.bar-top', h('a.icon-btn', { href: '#/', 'aria-label': '返回' }, '‹'), title, mobile, menu.wrap);

  const pdf = (href, fallback) => busy(exportBtn, async () => {
    const res = await fetch(href);
    if (res.status === 501) { window.open(fallback, '_blank', 'noopener'); return; }   // no browser to print with: use this one
    if (!res.ok) throw new Error('导出失败');
    const name = decodeURIComponent((res.headers.get('content-disposition') || '').split("''")[1] || '核查报告.pdf');
    const a = h('a', { href: URL.createObjectURL(await res.blob()), download: name });
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  });

  const sign = () => openSign({
    signed: D.sign_state === 'valid',
    save: async image => { D.sign_state = (await api(path + '/sign', { image })).sign_state; toast('已签字'); },
    clear: async () => { D.sign_state = (await api(path + '/sign', undefined, 'DELETE')).sign_state; toast('已撤销签字'); },
  });

  // ---------------------------------------------------------------- Layout
  const tabs = h('div.tabs', { role: 'tablist' });
  const issues = h('div.pane', { role: 'tabpanel' });
  const checks = h('div.pane', { role: 'tabpanel', hidden: true });
  const split = h('div.split', { role: 'separator', 'aria-orientation': 'vertical' });
  const body = h('div.cols', { dataset: { m: 'side' } }, viewer.el, split, h('aside.side', tabs, issues, checks));
  const el = h('div.work', head, body);

  split.onpointerdown = e => {
    split.setPointerCapture(e.pointerId);
    split.onpointermove = m => body.style.setProperty('--side', Math.round(Math.min(innerWidth * 0.6, Math.max(340, innerWidth - m.clientX))) + 'px');
  };
  split.onpointerup = split.onpointercancel = () => { split.onpointermove = null; };

  const paintMobile = () => set(mobile, [['side', '结果'], ['pdf', '原文']].map(([m, zh]) => h('button' + (body.dataset.m === m ? '.on' : ''), {
    type: 'button', onclick: () => { body.dataset.m = m; paintMobile(); },
  }, zh)));

  function show(next) {
    tab = next;
    issues.hidden = tab !== 'issues';
    checks.hidden = tab !== 'checks';
    set(tabs, [['issues', '问题清单', D.findings.length], ['checks', '核查明细', 0]].map(([k, zh, n]) => h('button', {
      type: 'button', role: 'tab', 'aria-selected': String(tab === k), onclick: () => show(k),
    }, zh, n > 0 && h('span', n))));
  }

  // ---------------------------------------------------------------- 问题清单
  const statusOf = f => D.triage?.[f.fingerprint]?.status || f.triage?.status || 'open';

  async function mark(f, status) {
    const res = await api(path + '/triage', { fingerprint: f.fingerprint, status, note: D.triage?.[f.fingerprint]?.note || '' });
    D.triage = res.triage;
    if (D.sign_state === 'valid') D.sign_state = 'stale';
    const c = cards.get(f.fingerprint);
    c.el.dataset.st = status;
    paintActions(c.el.querySelector('.acts'), f);
  }

  function paintActions(box, f) {
    const cur = statusOf(f);
    set(box, [['resolved', f.kind === 'verify' ? '已核实' : '已处理'], ['dismissed', '误报']]
      .filter(([k]) => !(f.kind === 'verify' && k === 'dismissed'))
      .map(([k, zh]) => {
        const b = h('button' + (cur === k ? '.on' : ''), { type: 'button', 'aria-pressed': String(cur === k), onclick: () => busy(b, () => mark(f, cur === k ? 'open' : k)) }, zh);
        return b;
      }));
  }

  function detail(f) {
    const onPage = p => viewer.goToPage(p, true);
    const locs = f.locate || [];
    const squash = t => String(t || '').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
    const acts = h('div.acts');
    paintActions(acts, f);
    return h('div.card-body',
      evidenceParts(f.evidence).map(p => {
        if (!p.quote) return renderMarkdown(clean(p.text), { onPage, compact: true });
        const q = squash(p.text);
        const li = locs.findIndex(l => l.text && !l.cont && (squash(l.text).startsWith(q.slice(0, 60)) || q.startsWith(squash(l.text).slice(0, 60))));
        return li < 0 ? h('blockquote', p.text) : h('blockquote.jump', { role: 'button', tabIndex: 0, onclick: () => viewer.locateFinding(f, li) }, p.text);
      }),
      f.action && h('div.fix', h('b', '建议'), renderMarkdown(clean(f.action), { onPage, compact: true })),
      acts);
  }

  function card(f) {
    const page = pageOf(f);
    const toggle = () => (sel === f.fingerprint ? select(null) : select(f.fingerprint, { scrollPdf: true }));
    const level = f.kind === 'verify' ? 'none' : levelOf(f);
    const node = h('article.card', { dataset: { st: statusOf(f) } },
      h('button.card-head', { type: 'button', 'aria-expanded': 'false', onclick: toggle },
        h('i.dot.' + level, { title: LEVELS[level] || '待核实' }), h('span.grow', f.title), page && h('span.sub.num', `p.${page}`)));
    cards.set(f.fingerprint, { el: node, f });
    return node;
  }

  function select(fp, { scrollPdf = false, scrollCard = false } = {}) {
    const prev = cards.get(sel);
    if (prev && sel !== fp) {
      prev.el.classList.remove('sel');
      prev.el.firstChild.setAttribute('aria-expanded', 'false');
      prev.el.querySelector('.card-body')?.remove();
    }
    if (fp && !cards.has(fp)) { lv = ''; check = ''; paintIssues(); }
    sel = cards.has(fp) ? fp : null;
    viewer.setSelected(sel, Boolean(sel));
    const cur = cards.get(sel);
    if (!cur) return;
    cur.el.classList.add('sel');
    cur.el.firstChild.setAttribute('aria-expanded', 'true');
    if (!cur.el.querySelector('.card-body')) cur.el.append(detail(cur.f));
    const fold = cur.el.closest('details');
    if (fold) fold.open = true;
    if (scrollCard) cur.el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    if (scrollPdf) viewer.locateFinding(cur.f, 0, { stay: matchMedia('(max-width:900px)').matches });
  }

  function paintIssues() {
    cards.clear();
    const all = D.findings;
    const list = all.filter(f => (!lv || levelOf(f) === lv) && (!check || f.check === check));
    const present = Object.keys(LEVELS).filter(k => all.some(f => levelOf(f) === k));
    const chip = (on, label, fn) => h('button' + (on ? '.on' : ''), { type: 'button', 'aria-pressed': String(on), onclick: fn }, label);
    const filters = (present.length > 1 || check) && h('div.filters',
      check ? chip(true, [CHECK_ZH[check] || check, ' ×'], () => { check = ''; paintIssues(); })
        : present.map(k => chip(lv === k, [h('i.dot.' + k), LEVELS[k], ' ', all.filter(f => levelOf(f) === k).length], () => { lv = lv === k ? '' : k; paintIssues(); })));
    const verify = !lv && !check ? D.verify_items || [] : [];
    set(issues, filters,
      list.length ? list.map(card) : h('p.empty', '未发现问题'),
      verify.length > 0 && h('details.fold', h('summary', '待核实', h('span', verify.length)), verify.map(card)));
    order = [...list, ...verify].map(f => f.fingerprint);
    const keep = cards.has(sel) ? sel : null;
    sel = null;
    select(keep);
  }

  // ---------------------------------------------------------------- 核查明细
  function paintChecks() {
    const row = c => {
      const n = D.findings.filter(f => f.check === c.check).length;
      const ok = c.status === 'ok';
      const note = !ok && c.check !== 'logic.agent' ? clean(c.note) : '';
      const line = [h('i.mark.' + (ok ? 'ok' : 'part')), h('span.grow', CHECK_ZH[c.check] || c.name),
        n ? h('button.link.num', { type: 'button', onclick: e => { e.preventDefault(); select(null); check = c.check; lv = ''; paintIssues(); show('issues'); issues.scrollTop = 0; } }, `${n} 处`)
          : !ok && h('span.sub', '未完成')];
      return note ? h('details.check', h('summary', line), h('p.sub', note)) : h('div.check', line);
    };
    const groups = [...GROUPS, ['AI 通读', ['logic.']]].map(([name, pre]) => [name, D.checks.filter(c => pre.some(p => c.check.startsWith(p)))]).filter(([, x]) => x.length);

    const CALC = { mismatch: ['part', '不符'], uncertain: ['wait', '存疑'], consistent: ['ok', ''] };
    const calcs = (D.calculations || []).map((c, i) => {
      const o = c && typeof c === 'object' ? c : { target: `复算 ${i + 1}`, detail: String(c || ''), status: 'consistent' };
      const [m, zh] = CALC[o.status] || CALC.consistent;
      const text = [o.printed && `原文 ${o.printed}`, o.computed && `复算 ${o.computed}`, o.detail].filter(Boolean).join('\n\n');
      return h('details.check', h('summary', h('i.mark.' + m), h('span.grow', o.target || `复算 ${i + 1}`), zh && h('span.sub', zh)),
        renderMarkdown(clean(text), { onPage: p => viewer.goToPage(p, true), compact: true }));
    });
    const excluded = (D.ai_excluded || []).map(f => {
      const back = h('button.link', { type: 'button', onclick: () => busy(back, async () => { await api(path + '/triage', { fingerprint: f.fingerprint, status: 'open', note: '' }); await reload(); }) }, '恢复');
      return h('details.check', h('summary', h('span.grow', f.title)), f.ai_reason && h('p.sub', clean(f.ai_reason)), back);
    });
    const limits = splitPoints(D.limitations);
    const fold = (name, items) => items.length > 0 && h('details.fold', h('summary', name, h('span', items.length)), items);
    const again = D.checks.some(c => c.status !== 'ok' && c.check !== 'logic.agent') && h('button.btn.quiet', {
      type: 'button',
      onclick: async () => {
        if (!await confirmBox('重新核查会替换当前结果。', '重新核查')) return;
        await busy(again, async () => { await api(path + '/retry', {}); await reload(); });
      },
    }, '重新核查');
    set(checks, groups.map(([name, items]) => h('section.group', h('h2', name), items.map(row))),
      fold('数值复算', calcs), fold('已排除', excluded), fold('未覆盖', limits.map(t => h('p.limit', t))), again);
  }

  // ---------------------------------------------------------------- Keyboard
  const onKey = e => {
    if (document.querySelector('dialog[open]')) return;
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'f') {
      if (viewer.findFocused()) return;          // pressed again: let the browser's own find open
      e.preventDefault();
      viewer.openFind();
      return;
    }
    if (e.metaKey || e.ctrlKey || e.altKey || /INPUT|TEXTAREA/.test(e.target.tagName)) return;
    if (e.key === 'Escape' && sel) select(null);
    if ((e.key === 'j' || e.key === 'k') && order.length) {
      const i = order.indexOf(sel);
      show('issues');
      select(order[Math.min(order.length - 1, Math.max(0, i + (e.key === 'j' ? 1 : -1)))], { scrollPdf: true, scrollCard: true });
    }
  };
  document.addEventListener('keydown', onKey);
  paintMobile();

  return {
    el,
    update(next) {
      D = next;
      title.textContent = D.job.title || D.job.filename;
      viewer.setPages(D.progress?.pages || []);
      viewer.setFindings(D.findings, sel, D.verify_items || []);
      paintIssues();
      paintChecks();
      show(tab);
    },
    destroy() { document.removeEventListener('keydown', onKey); menu.destroy(); viewer.destroy(); },
  };
}
