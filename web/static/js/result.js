// Result page: the PDF on the left; 问题清单, 核查明细 and 问问 AI on the right.
import { api, busy, toast } from './api.js';
import {
  CHECK_INFO, CHECK_ZH, GROUPS, LEVELS, clean, copyText, evidenceParts, h, levelOf as severityOf, pageOf, quoted, renderMarkdown, set, splitPoints,
} from './dom.js';
import { createChat } from './chat.js';
import { openExport } from './export.js';
import { createViewer } from './viewer.js';

// 待核实 is a level of its own: the audit could not settle it, so the reader has to look.
const KINDS = { ...LEVELS, none: '待核实' };
const levelOf = f => (f.kind === 'verify' ? 'none' : severityOf(f));

export function createResult(id, { reload }) {
  const path = '/jobs/' + encodeURIComponent(id);
  let D = null;
  let tab = 'issues';
  let sel = null;
  let lv = '';             // level filter
  const cards = new Map(); // fingerprint -> { el, f }
  const drafts = new Map(); // fingerprint -> { mode: 'note' | 'reason', text }: an editor left open
  const unfolded = new Set(); // groups the reader opened
  let order = [];

  const viewer = createViewer(id, {
    onPickFinding: (fp, li) => { show('issues'); select(fp, { scrollCard: true }); viewer.markActive(fp, li); },
    onModeChange: m => { body.dataset.m = m; paintMobile(); },
  });

  // ---------------------------------------------------------------- Header
  const title = h('h1');
  const exportBtn = h('button.btn.pri.sm', {
    type: 'button',
    onclick: () => busy(exportBtn, async () => { await keepDrafts(); await openExport({ path, state: () => D.sign_state, onState: x => { D.sign_state = x; } }); }),
  }, '导出');
  const mobile = h('div.seg.only-narrow');
  const head = h('header.bar-top', h('a.icon-btn', { href: '#/', 'aria-label': '返回' }, '‹'), title, mobile, exportBtn);

  // ---------------------------------------------------------------- Layout
  const tabs = h('div.tabs', { role: 'tablist' });
  const issues = h('div.pane', { role: 'tabpanel' });
  const checks = h('div.pane', { role: 'tabpanel', hidden: true });
  const chat = createChat(id, {
    getData: () => D,
    getPage: () => viewer.page(),
    goPage: p => viewer.goToPage(p, true),
    goFinding: fp => { show('issues'); select(fp, { scrollPdf: true, scrollCard: true }); },
  });
  const split = h('div.split', { role: 'separator', 'aria-orientation': 'vertical' });
  const body = h('div.cols', { dataset: { m: 'side' } }, viewer.el, split, h('aside.side', tabs, issues, checks, chat.el));
  const el = h('div.work', head, body);

  split.onpointerdown = e => {
    split.setPointerCapture(e.pointerId);
    split.onpointermove = m => body.style.setProperty('--side', Math.round(Math.min(innerWidth * 0.6, Math.max(340, innerWidth - m.clientX))) + 'px');
  };
  split.onpointerup = split.onpointercancel = () => { split.onpointermove = null; };

  const paintMobile = () => set(mobile, [['side', '结果'], ['pdf', '原文']].map(([m, zh]) => h('button' + (body.dataset.m === m ? '.on' : ''), {
    type: 'button', onclick: () => { body.dataset.m = m; paintMobile(); },
  }, zh)));

  function show(next = tab) {
    tab = next;
    issues.hidden = tab !== 'issues';
    checks.hidden = tab !== 'checks';
    chat.el.hidden = tab !== 'chat';
    set(tabs, [['issues', '问题清单', all().filter(isOpen).length], ['checks', '核查明细', 0], ['chat', '问问 AI', 0]].map(([k, zh, n]) => h('button', {
      type: 'button', role: 'tab', 'aria-selected': String(tab === k), onclick: () => { show(k); if (k === 'chat') chat.open(); },
    }, zh, n > 0 && h('span', n))));
  }

  // ---------------------------------------------------------------- 问题清单
  const statusOf = f => D.triage?.[f.fingerprint]?.status || f.triage?.status || 'open';

  const noteOf = f => D.triage?.[f.fingerprint]?.note || '';
  const isOpen = f => statusOf(f) === 'open';
  const all = () => [...D.findings, ...(D.verify_items || [])];
  const label = f => (statusOf(f) === 'dismissed' ? '误报' : isOpen(f) ? '' : f.kind === 'verify' ? '已核实' : '已处理');
  let saving = Promise.resolve();      // saves run one after another, in the order they were made

  function save(f, status, note) {
    const next = saving.then(async () => {
      if (status === statusOf(f) && note === noteOf(f)) return;
      D.triage = (await api(path + '/triage', { fingerprint: f.fingerprint, status, note })).triage;
      if (D.sign_state === 'valid') D.sign_state = 'stale';
    });
    saving = next.catch(() => {});
    return next;
  }

  // Every number on the page counts what is still open, so one decision updates all of them together.
  function refresh() {
    viewer.setHandled(all().filter(f => !isOpen(f)).map(f => f.fingerprint));
    paintIssues();
    paintChecks();
    show();
  }

  async function mark(f, status, note = noteOf(f)) {
    const was = [statusOf(f), noteOf(f)];
    const next = order[order.indexOf(f.fingerprint) + 1];
    await save(f, status, note);
    drafts.delete(f.fingerprint);
    const node = cards.get(f.fingerprint)?.el;
    if (node?.animate && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      node.style.overflow = 'hidden';
      await node.animate([{ height: node.offsetHeight + 'px', opacity: 1 }, { height: 0, opacity: 0 }], { duration: 220, easing: 'ease' }).finished.catch(() => {});
    }
    if (sel === f.fingerprint) select(null);
    if (lv && !all().some(x => isOpen(x) && levelOf(x) === lv)) lv = '';      // that level is finished: back to the whole list
    refresh();
    if (tab === 'issues') cards.get(next)?.el.firstChild.focus({ preventScroll: true });
    if (status !== 'open') toast(status === 'dismissed' ? '已标为误报' : label(f), false, ['撤销', () => save(f, ...was).then(refresh).catch(e => toast(e.message, true))]);
  }

  // Notes still being written go into the report too.
  async function keepDrafts() {
    let kept = false;
    for (const [fp, d] of [...drafts]) {
      const f = all().find(x => x.fingerprint === fp);
      if (!f || d.mode !== 'note') continue;
      await save(f, statusOf(f), d.text.trim());
      drafts.delete(fp);
      kept = true;
    }
    await saving;
    if (kept) paintIssues();
  }

  // Foot of a card: a row of actions, or in its place one small editor, for a note or for why it is a false alarm.
  function handling(f) {
    const box = h('div.handle');
    const btn = (cls, zh, fn) => { const b = h('button' + cls, { type: 'button', onclick: () => busy(b, async () => fn()) }, zh); return b; };

    function editor(mode, text) {
      const reason = mode === 'reason';
      const rejected = statusOf(f) === 'dismissed';
      const keep = () => { drafts.set(f.fingerprint, { mode, text: ta.value }); ok.disabled = reason && !ta.value.trim(); fit(); };
      const fit = () => { ta.style.height = 'auto'; ta.style.height = ta.scrollHeight + 'px'; };
      const done = () => { drafts.delete(f.fingerprint); paint(); };
      const ok = btn('.on', reason && !rejected ? '标为误报' : '保存', async () => {
        const note = ta.value.trim();
        if (reason && !rejected) return mark(f, 'dismissed', note);
        await save(f, statusOf(f), note);
        return done();
      });
      const ta = h('textarea', {
        rows: 2, maxLength: 2000, value: text, 'aria-label': reason ? '误报理由' : '备注',
        placeholder: reason ? '为什么不是问题？' : '例如：已请合作者核对原始数据', oninput: keep,
        onkeydown: e => {
          if (e.key === 'Escape') { e.stopPropagation(); done(); }
          if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); if (!ok.disabled) ok.click(); }
        },
      });
      const hints = reason && !text && h('div.hints', ['原文无误', '文中已有说明', '识别有误'].map(t => h('button', {
        type: 'button', onclick: () => { ta.value = t; keep(); ta.focus(); },
      }, t)));
      set(box, h('div.editor', ta, hints, h('div.acts', h('span.grow'), btn('', '取消', done), ok)));
      keep();
      requestAnimationFrame(() => { fit(); ta.focus({ preventScroll: true }); ta.setSelectionRange(ta.value.length, ta.value.length); });
    }

    function paint() {
      const st = statusOf(f);
      const note = noteOf(f);
      const mode = st === 'dismissed' ? 'reason' : 'note';
      const write = () => editor(mode, note);
      set(box,
        note && h('div.fix', h('b', mode === 'reason' ? '误报理由' : '备注'), h('button.note', { type: 'button', title: '修改', onclick: write }, note)),
        h('div.acts',
          st !== 'open' ? btn('', '移回清单', () => mark(f, 'open'))
            : [btn('', f.kind === 'verify' ? '已核实' : '已处理', () => mark(f, 'resolved')), f.kind !== 'verify' && btn('', '误报', () => editor('reason', note))],
          h('span.grow'),
          !note && btn('.plain', '备注', write),
          D.chat_available !== false && btn('.plain', '问 AI', () => { show('chat'); chat.open(f); })));
    }

    const d = drafts.get(f.fingerprint);
    if (d) editor(d.mode, d.text);
    else paint();
    return box;
  }

  function detail(f) {
    const onPage = p => viewer.goToPage(p, true);
    const locs = f.locate || [];
    const squash = t => String(t || '').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
    return h('div.card-body',
      evidenceParts(f.evidence).map(p => {
        if (!p.quote) return renderMarkdown(clean(p.text), { onPage, compact: true });
        const q = squash(p.text);
        const li = locs.findIndex(l => l.text && !l.cont && (squash(l.text).startsWith(q.slice(0, 60)) || q.startsWith(squash(l.text).slice(0, 60))));
        return li < 0 ? h('blockquote', quoted(p.text)) : h('blockquote.jump', { role: 'button', tabIndex: 0, onclick: () => viewer.locateFinding(f, li) }, quoted(p.text));
      }),
      f.action && h('div.fix', h('b', '建议'), renderMarkdown(clean(f.action), { onPage, compact: true })),
      f.bibtex && h('div.acts', h('button.btn.sm.plain', { type: 'button', title: '由书目库的登记记录生成，提交前请核对', onclick: async () => { await copyText(f.bibtex); toast('已复制 BibTeX'); } }, '复制 BibTeX')),
      handling(f));
  }

  function card(f) {
    const page = pageOf(f);
    const toggle = () => (sel === f.fingerprint ? select(null) : select(f.fingerprint, { scrollPdf: true }));
    const level = levelOf(f);
    const node = h('article.card', { dataset: { st: statusOf(f) } },
      h('button.card-head', { type: 'button', 'aria-expanded': 'false', onclick: toggle },
        h('i.dot.' + level, { title: KINDS[level] }), h('span.grow', f.title), page && h('span.sub.num', `p.${page}`)));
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
    if (fp && !cards.has(fp)) { lv = ''; paintIssues(); }
    sel = cards.has(fp) ? fp : null;
    viewer.setSelected(sel, Boolean(sel));
    const cur = cards.get(sel);
    if (!cur) return;
    cur.el.classList.add('sel');
    cur.el.firstChild.setAttribute('aria-expanded', 'true');
    if (!cur.el.querySelector('.card-body')) cur.el.append(detail(cur.f));
    const group = cur.el.closest('details');
    if (group) group.open = true;
    if (scrollCard) cur.el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    if (scrollPdf) viewer.locateFinding(cur.f, 0, { stay: matchMedia('(max-width:900px)').matches });
  }

  function fold(name, items, open = false) {
    if (!items.length) return null;
    return h('details.fold', { open: open || unfolded.has(name) }, h('summary', { onclick: remember(name) }, name, h('span', items.length)), items);
  }
  const remember = name => e => unfolded[e.currentTarget.parentElement.open ? 'delete' : 'add'](name);

  function paintIssues() {
    cards.clear();
    const items = all();
    const mine = items.filter(f => !lv || levelOf(f) === lv);
    const rank = Object.keys(KINDS);
    const list = mine.filter(isOpen).sort((a, b) => rank.indexOf(levelOf(a)) - rank.indexOf(levelOf(b)));
    // The summary stays put: a level that is finished shows 0 instead of disappearing.
    const chips = rank.filter(k => items.some(f => levelOf(f) === k)).map(k => {
      const n = items.filter(f => isOpen(f) && levelOf(f) === k).length;
      return h('button' + (lv === k ? '.on' : '') + (n ? '' : '.zero'), {
        type: 'button', 'aria-pressed': String(lv === k), onclick: () => { lv = lv === k ? '' : k; paintIssues(); },
      }, h('i.dot.' + k), KINDS[k], h('b', String(n)));
    });
    const by = st => mine.filter(f => statusOf(f) === st).map(card);
    set(issues, chips.length > 0 && h('div.filters', chips),
      list.length ? list.map(card) : items.length ? h('div.all-done', h('i.mark.ok'), '都处理完了') : h('p.empty.clear', '未发现问题'),
      fold('已处理', by('resolved'), Boolean(lv) && !list.length),
      fold('误报', by('dismissed'), Boolean(lv) && !list.length));
    order = list.map(f => f.fingerprint);
    const keep = cards.has(sel) ? sel : null;
    sel = null;
    select(keep);
  }

  const openCard = fp => { lv = ''; paintIssues(); show('issues'); select(fp, { scrollPdf: true, scrollCard: true }); };

  // ---------------------------------------------------------------- 核查明细
  // One finding inside a check: its state now, and the way to its card.
  const jump = f => h('button.jump-row', { type: 'button', dataset: { st: statusOf(f) }, onclick: () => openCard(f.fingerprint) },
    h('i.dot.' + levelOf(f)), h('span.grow', f.title), h('span.sub.num', label(f) || (pageOf(f) ? `p.${pageOf(f)}` : '')));

  function paintChecks() {
    const items = all();
    const tally = { ok: 0, hit: 0, part: 0 };
    const row = c => {
      const mine = items.filter(f => f.check === c.check);
      const live = mine.filter(isOpen);
      const done = c.status === 'ok';          // handling its findings does not complete a check that never finished
      const worst = Object.keys(KINDS).find(k => live.some(f => levelOf(f) === k));
      tally[worst ? 'hit' : done ? 'ok' : 'part']++;
      const state = live.length ? `${live.length} 处` : !done ? '未完成' : mine.length ? (mine.some(f => statusOf(f) === 'resolved') ? '已处理' : '误报') : '';
      const [what, key, unit] = CHECK_INFO[c.check] || [];
      const n = c.stats?.[key];
      const note = c.check !== 'logic.agent' && clean(c.note);
      return h('details.check', { open: unfolded.has(c.check) },
        h('summary', { onclick: remember(c.check) }, h('i.mark.' + (worst ? 'hit.' + worst : done ? 'ok' : 'part')), h('span.grow', CHECK_ZH[c.check] || c.name), h('span.sub.num', state)),
        mine.length ? mine.map(jump) : h('p', what, n > 0 ? `本次检查 ${n} ${unit}。` : n === 0 && c.status === 'ok' ? `这篇论文没有可检查的${unit.slice(1)}。` : ''),
        note && h('p', note));
    };
    const groups = [...GROUPS, ['AI 通读', ['logic.']]].map(([name, pre]) => [name, D.checks.filter(c => pre.some(p => c.check.startsWith(p))).map(row)]).filter(([, x]) => x.length);

    const CALC = { mismatch: ['part', '不符'], uncertain: ['wait', '存疑'], consistent: ['ok', ''] };
    const calcs = (D.calculations || []).map((c, i) => {
      const o = c && typeof c === 'object' ? c : { target: `复算 ${i + 1}`, detail: String(c || ''), status: 'consistent' };
      const f = items.find(x => x.fingerprint === D.calc_links?.[i]?.fp);
      const [m, zh] = f && !isOpen(f) ? ['ok', label(f)] : CALC[o.status] || CALC.consistent;
      const text = [o.printed && `原文 ${o.printed}`, o.computed && `复算 ${o.computed}`, o.detail].filter(Boolean).join('\n\n');
      return [f ? 0 : 1, h('details.check', h('summary', h('i.mark.' + m), h('span.grow', o.target || `复算 ${i + 1}`), h('span.sub', zh)),
        renderMarkdown(clean(text), { onPage: p => viewer.goToPage(p, true), compact: true }),
        f && h('button.link', { type: 'button', onclick: () => openCard(f.fingerprint) }, '在问题清单中查看'))];
    }).sort((a, b) => a[0] - b[0]).map(x => x[1]);
    const excluded = (D.ai_excluded || []).map(f => {
      const back = h('button.link', { type: 'button', onclick: () => busy(back, async () => { await api(path + '/triage', { fingerprint: f.fingerprint, status: 'open', note: '' }); await reload(); }) }, '恢复');
      return h('details.check', h('summary', h('span.grow', f.title)), f.ai_reason && h('p.sub', clean(f.ai_reason)), back);
    });
    const limits = splitPoints(D.limitations);
    set(checks, h('p.tally', [tally.ok && `${tally.ok} 项通过`, tally.hit && `${tally.hit} 项待处理`, tally.part && `${tally.part} 项未完成`].filter(Boolean).join('　')),
      groups.map(([name, rows]) => h('section.group', h('h2', name), rows)),
      fold('数值复算', calcs), fold('已排除', excluded), fold('未覆盖', limits.map(t => h('p.limit', t))));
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
      viewer.setFindings(all(), sel);
      refresh();
    },
    destroy() { document.removeEventListener('keydown', onKey); document.getElementById('toasts')?.replaceChildren(); chat.destroy(); viewer.destroy(); },
  };
}
