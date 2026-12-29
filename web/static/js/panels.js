// Review panels: export menu, retry modal, findings list (问题清单) and audit details (核查明细).
import { Env, api, busy, modal, toast } from './api.js';
import {
  CATEGORY_ZH, CHECK_ZH, MODE_LABEL, SEV_META, SEV_ORDER, TRIAGE_META,
  copyText, extractPageFromLocation, h, humanApiHost, humanHarness, humanMode,
  popMenu, readinessMeta, renderEvidence, renderMarkdown, set, sevLabel, stripDevTokens,
} from './dom.js';

export function buildExportMenu(jobId, { getAttest, goAttest } = {}) {
  const enc = encodeURIComponent(jobId);
  const trigger = h('button.btn.pri.sm', { type: 'button' }, '导出报告 ▾');
  const pm = popMenu(trigger, close => [
    getAttest?.()?.sign_state === 'valid'
      ? h('a.pop-item.pop-final', { href: `/api/jobs/${enc}/attest/export?format=html&inline=1`, target: '_blank', rel: 'noopener', onclick: close },
        h('span', h('b', '最终报告'), h('br'), h('span.faint.xs', '核查结果 + 作者自查 + 签名')), h('span.faint.xs', '打开'))
      : h('button.pop-item.pop-final', { type: 'button', onclick: () => { close(); goAttest?.(); } },
        h('span', h('b', '最终报告'), h('br'), h('span.faint.xs', '需先完成作者自查并签署')), h('span.faint.xs', '去签署 ›')),
    getAttest?.()?.sign_state === 'valid' && h('a.pop-item', { href: `/api/jobs/${enc}/attest/export?format=md`, download: '', onclick: close },
      h('span', '最终报告 Markdown'), h('span.faint.xs', '.md')),
    h('div.pop-div'),
    h('div.pop-head', '仅自动核查结果'),
    h('a.pop-item', { href: `/api/jobs/${enc}/export?format=md`, download: '', onclick: close },
      h('span', 'Markdown 报告'), h('span.faint.xs', '.md')),
    h('a.pop-item', { href: `/api/jobs/${enc}/export?format=html`, download: '', onclick: close },
      h('span', '离线交互网页'), h('span.faint.xs', '.html')),
    h('a.pop-item', { href: `/api/jobs/${enc}/export?format=json`, download: '', onclick: close },
      h('span', '结构化数据'), h('span.faint.xs', '.json')),
    h('div.pop-div'),
    getAttest?.()?.sign_state === 'valid'
      ? h('a.pop-item', { href: `/api/jobs/${enc}/attest/export?format=html&inline=1&print=1`, target: '_blank', rel: 'noopener', onclick: close },
        h('span', '打印 / 存为 PDF'), h('span.faint.xs', '含自查与签名'))
      : h('a.pop-item', { href: `#/jobs/${enc}/print`, onclick: close },
        h('span', '打印 / 存为 PDF'), h('span.faint.xs', '仅核查结果')),
    h('a.pop-item', { href: `/api/jobs/${enc}/paper.pdf`, download: '', onclick: close },
      h('span', '下载原始论文 PDF'), h('span.faint.xs', 'PDF')),
  ], { align: 'right' });
  return pm;
}

export function openRetryModal(job, onSubmitted) {
  const harnesses = (Env.harnesses?.harnesses || []).filter(x => x.id !== 'program_only');
  let mode = job.mode || 'full';
  let harness = job.harness && !['program_only', 'precomputed'].includes(job.harness)
    ? job.harness
    : (harnesses.find(x => x.available)?.id || 'codex');
  let model = job.model || harnesses.find(x => x.id === harness)?.default_model || '';
  let online = job.online == null ? true : Boolean(job.online);

  const box = h('div.col', { style: 'gap:.85rem' });
  const paintForm = () => {
    const curH = harnesses.find(x => x.id === harness);
    set(box,
      h('p.sub.small', '可沿用当前配置重新执行，或切换审稿模式与 AI 引擎。'),
      h('div.col', { style: 'gap:.35rem' },
        h('span.small', { style: 'font-weight:600;color:var(--ink-2)' }, '审稿模式'),
        h('div.seg',
          Object.entries(MODE_LABEL).map(([k, zh]) =>
            h('button' + (mode === k ? '.on' : ''), {
              type: 'button',
              onclick: () => {
                mode = k;
                if (k === 'citation_only') online = true;
                paintForm();
              },
            }, zh)))),
      mode === 'full' && harnesses.length > 0 && h('div.col', { style: 'gap:.38rem' },
        h('span.small', { style: 'font-weight:600;color:var(--ink-2)' }, 'AI 审稿引擎'),
        h('div.chips',
          [...harnesses].sort((a, b) => Number(b.available) - Number(a.available)).map(x => {
            const effM = harness === x.id ? (model || x.default_model) : x.default_model;
            return h('button.chip' + (harness === x.id ? '.on' : ''), {
              type: 'button',
              disabled: !x.available,
              title: x.note || (x.available ? (x.default_model || x.name) : '当前环境未就绪'),
              onclick: () => {
                harness = x.id;
                model = x.default_model || '';
                paintForm();
              },
            }, humanHarness(x.id, effM), !x.available && h('span.faint.xs', ' (未就绪)'));
          }))),
      mode === 'full' && h('label.f',
        h('span', '模型选择（可选）'),
        h('input', {
          type: 'text',
          value: model,
          placeholder: curH?.default_model ? `默认：${curH.default_model}` : '留空使用默认模型',
          oninput: e => { model = e.target.value; },
        }),
        curH?.models?.length > 0 && h('div.chips', { style: 'margin-top:.38rem' },
          curH.models.map(m =>
            h('button.chip' + (model === m ? '.on' : ''), {
              type: 'button',
              onclick: () => { model = m; paintForm(); },
            }, m)))),
      h('label.check.small',
        h('input', {
          type: 'checkbox',
          checked: mode === 'citation_only' ? true : online,
          disabled: mode === 'citation_only',
          onchange: e => { online = e.target.checked; },
        }),
        h('span', '联网核验参考文献真实性（仅发送文献标题与编号，不上传正文）'))
    );
  };
  paintForm();

  modal('重新核查 / 切换引擎', box, close =>
    h('button.btn.pri', {
      type: 'button',
      onclick: e => busy(e.target, async () => {
        const body = {
          mode,
          harness: mode === 'full' ? harness : 'program_only',
          model: mode === 'full' ? model.trim() : '',
          online: mode === 'citation_only' ? true : online,
        };
        await api(`/jobs/${encodeURIComponent(job.id)}/retry`, body);
        close();
        toast('已重新加入核查队列');
        onSubmitted?.();
      }),
    }, `开始${humanMode(mode)}`));
}

// ------------------------------------------------------------------ Findings Panel
// Layout: verdict card (结论 + 处理进度 + 严重度筛选) → search/filter row → cards.
// A collapsed card = severity · title · category · page. Expanding it shows, in reading order:
// 证据 → 修改建议 → 可能的合理解释(折叠) → one footer row (处置 · 备注 · 问 AI · 复制).
const SORT_LABELS = { severity: '按严重度', page: '按页码' };
const TRIAGE_OPTS = [['open', '待处理'], ['resolved', '已解决'], ['dismissed', '误报']];
// 需你核实 cards: same three states, worded for "please check this" rather than "this is wrong".
const VERIFY_OPTS = [['open', '待核实'], ['resolved', '已修改'], ['dismissed', '核实无误']];
const cardKind = f => (f.kind === 'verify' ? 'verify' : f.ai_excluded && !f.triage?.updated ? 'excluded' : 'issue');
const triOpts = f => (cardKind(f) === 'verify' ? VERIFY_OPTS : TRIAGE_OPTS);
const triLabel = (f, st) => (st === 'open' ? '' : (triOpts(f).find(([k]) => k === st) || [])[1] || '');

const findingPage = f => f.locate?.[0]?.page || extractPageFromLocation(f.location, f.page) || null;

export function createFindingsPanel(actions) {
  let D = null;
  let summaryExpanded = false;
  let visibleFps = [];
  const state = { sel: null, q: '', sev: '', cat: '', check: '', triageF: '', sort: 'severity' };
  const triageDrafts = new Map();
  const cardMap = new Map(); // fp -> { card, headBtn, triTag, finding }

  const getTriage = f => (D?.triage || {})[f.fingerprint] || f.triage || { status: 'open', note: '' };
  const triageOf = f => getTriage(f).status || 'open';

  const verdictEl = h('div.verdict');
  const searchIn = h('input', {
    type: 'search',
    placeholder: '搜索问题、证据或页码  /',
    'aria-label': '搜索问题',
    oninput: e => { state.q = e.target.value; rebuildList(); },
  });
  const filterBtn = h('button.btn.sm', { type: 'button' }, '筛选');

  const refreshAll = () => { paintVerdict(); syncFilterBtn(); paintActiveChips(); rebuildList(); };
  const secondaryCount = () => (state.cat ? 1 : 0) + (state.triageF ? 1 : 0) + (state.check ? 1 : 0) + (state.sort !== 'severity' ? 1 : 0);
  const syncFilterBtn = () => {
    const n = secondaryCount();
    filterBtn.textContent = n ? `筛选 · ${n}` : '筛选';
    filterBtn.classList.toggle('soft', n > 0);
  };

  const filterPop = popMenu(filterBtn, close => {
    const all = D?.findings || [];
    const cats = [...new Set(all.map(f => f.category).filter(Boolean))];
    const apply = fn => { fn(); refreshAll(); close(); };
    const chipRow = (cur, opts, setFn) => h('div.chips', opts.map(([k, zh]) =>
      h('button.chip' + (cur === k ? '.on' : ''), { type: 'button', onclick: () => apply(() => setFn(k)) }, zh)));
    return [
      cats.length > 1 && [
        h('div.pop-head', '类别'),
        chipRow(state.cat, [['', '全部'], ...cats.map(c => [c, `${CATEGORY_ZH[c] || c} ${all.filter(f => f.category === c).length}`])], k => { state.cat = k; }),
      ],
      h('div.pop-head', '处理状态'),
      chipRow(state.triageF, [['', '全部'], ...TRIAGE_OPTS.map(([k, zh]) => [k, `${zh} ${all.filter(f => triageOf(f) === k).length}`])], k => { state.triageF = k; }),
      h('div.pop-head', '排序'),
      chipRow(state.sort, Object.entries(SORT_LABELS), k => { state.sort = k; }),
    ];
  }, { align: 'right', wide: true });

  const fltBar = h('div.flt-bar', searchIn, filterPop.wrap);
  const activeFltsEl = h('div.active-flts', { hidden: true });
  const listEl = h('div.findings-list');
  const verifyEl = h('div.verify-wrap');
  const confirmEl = h('div.confirm-wrap');
  const root = h('div.pane', { role: 'tabpanel' }, verdictEl, fltBar, activeFltsEl, listEl, verifyEl, confirmEl);
  const verifyItems = () => D?.verify_items || [];
  const excludedItems = () => D?.ai_excluded || [];
  const byFp = fp => [...(D?.findings || []), ...verifyItems(), ...excludedItems()].find(f => f.fingerprint === fp);
  let confirmCount = 0;

  const filtersActive = () => Boolean(state.sev || state.cat || state.check || state.triageF || state.q.trim());
  function paintConfirm() {
    if (!D || filtersActive()) { set(verifyEl); set(confirmEl); return []; }
    const vs = verifyItems();
    const open = vs.filter(f => triageOf(f) === 'open').length;
    set(verifyEl, vs.length > 0 && h('section.list-sec',
      h('div.list-sec-head',
        h('span.list-sec-title', '需你核实'),
        h('span.list-sec-meta' + (open ? '.warn' : ''), open ? `${open} 项待核实` : `${vs.length} 项已全部核实`)),
      h('p.fold-hint', '程序和 AI 没能确证的具体内容，不算问题，但请你逐条核对后标记结果。'),
      vs.map(buildCard)));
    const ex = excludedItems();
    set(confirmEl,
      buildConfirmSection(D, actions).el,
      ex.length > 0 && foldSection('excluded', {
        title: 'AI 复核后排除',
        meta: `${ex.length} 条程序报警 · 未计入问题`,
        defaultOpen: false,
      },
        h('p.fold-hint', '程序规则报出、AI 逐条复核后判为误报的条目。点开查看 AI 的理由；你不同意的话，可以恢复到问题清单。'),
        ex.map(buildCard)));
    return vs.map(f => f.fingerprint);
  }

  function paintVerdict() {
    const all = D?.findings || [];
    const rd = readinessMeta(D?.job?.readiness, D?.job?.counts);
    const handled = all.filter(f => triageOf(f) !== 'open').length;
    const summaryText = String(D?.summary || '').trim();
    const c = D?.job?.counts || {};
    const tone = (c.BLOCKER || 0) > 0 ? 'BLOCK' : (c.HIGH || 0) > 0 ? 'HIGH' : (c.MEDIUM || 0) > 0 ? 'MID' : 'PASS';
    verdictEl.className = 'verdict ' + tone;

    const textHost = h('div.verdict-text' + (summaryExpanded ? '' : '.clamped'),
      summaryExpanded
        ? renderMarkdown(summaryText, { onPage: p => actions.goPage(p), autoStructure: true, compact: true })
        : summaryText);
    const toggle = summaryText.length > 90 && h('button.linkbtn.xs', {
      type: 'button',
      onclick: () => { summaryExpanded = !summaryExpanded; paintVerdict(); },
    }, summaryExpanded ? '收起' : '展开');

    const sevs = ['BLOCKER', 'HIGH', 'MEDIUM', 'LOW', 'INFO'].filter(s => all.some(f => f.severity === s));
    const cov = summarizeCoverage(D);
    confirmCount = buildConfirmSection(D, actions).count;
    // Section index: every place that needs the author, with how much is left. Click to jump.
    const vs = verifyItems();
    const vOpen = vs.filter(f => triageOf(f) === 'open').length;
    const ex = excludedItems();
    const jump = el => { if (filtersActive()) { resetFilters(); refreshAll(); } el?.scrollIntoView({ block: 'start', behavior: 'smooth' }); };
    const navItem = (label, value, tone, onclick, title) => h('button.sec-nav-item' + (tone ? '.' + tone : ''), { type: 'button', onclick, title },
      h('span.sec-nav-label', label), h('span.sec-nav-val', value));
    const nav = (vs.length || ex.length || confirmCount) > 0 && h('div.sec-nav',
      all.length > 0 && navItem('问题', `${handled}/${all.length}`, handled < all.length ? 'todo' : 'done', () => jump(listEl), '已处理 / 总数'),
      vs.length > 0 && navItem('需你核实', `${vs.length - vOpen}/${vs.length}`, vOpen ? 'todo' : 'done', () => jump(verifyEl), '已核实 / 总数'),
      confirmCount > 0 && navItem('还需你确认', `${confirmCount} 条`, '', () => {
        const el = confirmEl.querySelector('details[data-fold="confirm"]');
        if (el) el.open = true;
        jump(el);
      }, '没跑完整的检查和材料局限，需自行核对'),
      ex.length > 0 && navItem('AI 已排除', `${ex.length} 条`, 'muted', () => revealExcluded(), '程序报出、AI 复核后判为误报，未计入问题'));
    const covLine = cov.checks.length > 0 && h('div.verdict-cov',
      h('span', cov.gapCount ? `${cov.checks.length} 项检查，${cov.gapCount} 项未完整覆盖` : `${cov.checks.length} 项检查全部完成`),
      h('button.linkbtn.xs', { type: 'button', onclick: () => actions.openDetails?.() }, '查看核查明细 ›'));
    set(verdictEl,
      h('div.verdict-head',
        h('span.badge.' + rd.cls, rd.label),
        h('b', all.length ? `${all.length} 个问题` : '未发现问题'),
        all.length > 0 && !nav && h('span.verdict-progress', { title: '已解决或标为误报的问题' },
          h('span.mini-bar', h('i', { style: `width:${Math.round((handled / all.length) * 100)}%` })),
          `已处理 ${handled}/${all.length}`)),
      summaryText && h('div.verdict-body', textHost, toggle),
      sevs.length > 1 && h('div.sum-pills',
        h('button.sev-pill' + (!state.sev ? '.on' : ''), { type: 'button', onclick: () => setSev('') }, `全部 ${all.length}`),
        sevs.map(s => h(`button.sev-pill.${s}` + (state.sev === s ? '.on' : ''), {
          type: 'button',
          onclick: () => setSev(state.sev === s ? '' : s),
        }, `${sevLabel(s)} ${all.filter(f => f.severity === s).length}`))),
      nav,
      covLine);
  }

  function setSev(s) { state.sev = s; paintVerdict(); rebuildList(); }

  function paintActiveChips() {
    const chip = (label, clear) => h('button.chip.on', { type: 'button', onclick: () => { clear(); refreshAll(); } }, label, h('span.chip-x', '×'));
    const chips = [
      state.check && chip(state.check.length === 1 ? `检查项：${CHECK_ZH[state.check[0]] || state.check[0]}` : `相关检查：${state.check.length} 项`, () => { state.check = ''; }),
      state.cat && chip(CATEGORY_ZH[state.cat] || state.cat, () => { state.cat = ''; }),
      state.triageF && chip(TRIAGE_META[state.triageF]?.label || state.triageF, () => { state.triageF = ''; }),
      state.sort !== 'severity' && chip(SORT_LABELS[state.sort], () => { state.sort = 'severity'; }),
    ].filter(Boolean);
    activeFltsEl.hidden = !chips.length;
    set(activeFltsEl, chips);
  }

  const searchHay = f => [f.title, f.evidence, f.location, f.action, f.benign, f.check_name, findingPage(f) ? `p.${findingPage(f)}` : '']
    .join('\n').toLowerCase();

  function matchesFilter(f) {
    if (state.sev && f.severity !== state.sev) return false;
    if (state.cat && f.category !== state.cat) return false;
    if (state.check && !state.check.includes(f.check)) return false;
    if (state.triageF && triageOf(f) !== state.triageF) return false;
    const kw = state.q.trim().toLowerCase();
    return !kw || searchHay(f).includes(kw);
  }

  function buildExpandedBody(f) {
    const fp = f.fingerprint;
    const onPage = p => actions.goPage(p);
    const tr = getTriage(f);
    const savedNote = tr.note || '';
    let noteOpen = false;

    const save = async (status, note, btn) => {
      await busy(btn, async () => {
        await actions.saveTriage(fp, status, note);
        triageDrafts.delete(fp);
      });
    };

    // Evidence: 原文/对照 quotes + narrative (long narrative folded)
    const evEl = renderEvidence(f.evidence, onPage, { foldLong: true });

    // Extra location chips only when a finding spans several places (single location = click card)
    const locs = (f.locate || []).slice(0, 10);
    const locName = l => (l.cont ? '接上' : l.role === 'fig' ? '图表' : l.role === 'b' ? '对照' : '原文');
    const locRow = (locs.length > 1 || (locs[0] && locs[0].conf === 'approx')) && h('div.iss-locs',
      h('span.faint.xs', '原文位置'),
      locs.map((l, li) => h('button.loc-chip' + (l.conf ? `.c-${l.conf}` : ''), {
        type: 'button',
        title: l.text ? `“${l.text.slice(0, 160)}”` : '',
        dataset: { li },
        onclick: () => actions.locateAt(f, li),
      }, `p.${l.page} ${locName(l)}${l.conf === 'approx' ? '（近似）' : l.conf === 'region' && l.role !== 'fig' ? '（范围）' : ''}`)));

    // Each quoted passage jumps to its own position
    const squash = t => String(t || '').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '');
    evEl.querySelectorAll?.('.ev-quote, .ev-ref').forEach(el => {
      const body = squash(el.lastElementChild?.textContent);
      const li = body ? locs.findIndex(l => l.text && !l.cont && (squash(l.text).startsWith(body.slice(0, 60)) || body.startsWith(squash(l.text).slice(0, 60)))) : -1;
      if (li < 0) return;
      el.classList.add('jump');
      el.title = `在 PDF 中定位（p.${locs[li].page}）`;
      el.addEventListener('click', e => {
        if (e.target.closest('.plink') || String(window.getSelection?.() || '')) return;
        actions.locateAt(f, li);
      });
    });

    const benign = (f.benign || f.repro) && h('details.iss-more',
      h('summary', '可能的合理解释'),
      h('div.iss-more-body',
        f.benign && renderMarkdown(f.benign, { onPage, compact: true }),
        f.repro && h('pre.repro-box', f.repro)));

    // Footer: triage segmented + note + ask + copy
    const kind = cardKind(f);
    const triSeg = kind !== 'excluded' && h('div.tri-seg', triOpts(f).map(([k, zh]) =>
      h('button' + (triageOf(f) === k ? '.on' : '') + `.t-${k}`, {
        type: 'button',
        dataset: { tri: k },
        onclick: e => save(k, getTriage(f).note || '', e.currentTarget),
      }, zh)));

    const noteIn = h('input.tri-note', {
      type: 'text',
      value: triageDrafts.has(fp) ? triageDrafts.get(fp) : savedNote,
      placeholder: '写点备注，Enter 保存',
      'aria-label': '备注',
      oninput: e => triageDrafts.set(fp, e.target.value),
      onkeydown: e => {
        if (e.key === 'Enter') { e.preventDefault(); save(triageOf(f), noteIn.value, noteIn).then(() => toggleNote(false)); }
        if (e.key === 'Escape') { e.stopPropagation(); toggleNote(false); }
      },
    });
    const noteEditor = h('div.tri-note-editor', { hidden: true }, noteIn);
    const notePreview = h('div.tri-note-preview', { hidden: !savedNote }, savedNote);
    const noteBtn = h('button.btn.quiet.xs', { type: 'button', dataset: { noteToggle: fp }, onclick: () => toggleNote(!noteOpen) }, savedNote ? '编辑备注' : '备注');
    function toggleNote(open) {
      noteOpen = open;
      noteEditor.hidden = !open;
      const cur = getTriage(f).note || '';
      notePreview.hidden = open || !cur;
      notePreview.textContent = cur;
      if (open) noteIn.focus();
    }

    const copyAll = () => copyText(
      `[${sevLabel(f.severity)}] ${f.title}\n位置：${f.location || '—'}\n证据：${f.evidence || '—'}${f.action ? '\n建议：' + f.action : ''}`,
      toast, '已复制');

    const aiNote = f.ai_excluded && h('div.iss-ai-note',
      h('b', kind === 'excluded' ? 'AI 复核：' : 'AI 复核曾判为误报：'),
      f.ai_reason ? renderMarkdown(stripDevTokens(f.ai_reason), { onPage, compact: true }) : '理由见核查明细 › 留档 › AI 主动补查说明。');
    return h('div.iss-b',
      aiNote,
      locRow,
      evEl,
      f.action && h('div.ev-action', h('b', kind === 'verify' ? '怎么核实' : '修改建议'), renderMarkdown(f.action, { onPage, compact: true })),
      benign,
      notePreview,
      noteEditor,
      h('div.iss-foot',
        triSeg,
        kind === 'excluded' && h('button.btn.soft.xs', {
          type: 'button',
          onclick: e => busy(e.currentTarget, () => actions.restoreExcluded?.(fp)),
        }, '仍是问题，恢复到清单'),
        h('span.grow'),
        f.verify_type === 'ref' && h('button.btn.quiet.xs', { type: 'button', onclick: () => actions.openRetry?.() }, '重新核查'),
        kind !== 'excluded' && noteBtn,
        h('button.btn.quiet.xs', { type: 'button', onclick: copyAll }, '复制'),
        h('button.btn.soft.xs', { type: 'button', onclick: () => actions.askAbout(f) }, '问 AI')));
  }

  function buildCard(f) {
    const fp = f.fingerprint;
    const st = triageOf(f);
    const sm = SEV_META[f.severity] || { cls: f.severity || 'INFO' };
    const page = findingPage(f);
    const kind = cardKind(f);
    const meta = kind === 'verify'
      ? [f.verify_type === 'calc' ? 'AI 复算存疑' : '参考文献未核验']
      : [f.category && (CATEGORY_ZH[f.category] || f.category), f.certainty === 'uncertain' && kind === 'issue' && '待核实',
         kind === 'excluded' && `程序原判「${sevLabel(f.severity)}」，AI 复核为误报`, kind === 'issue' && f.ai_excluded && '你恢复的程序报警', f.calc_only && 'AI 复算不符'].filter(Boolean);

    const triTag = h('span.tri-tag', { hidden: st === 'open', dataset: { st } }, triLabel(f, st));
    const headBtn = h('button.iss-h', {
      type: 'button',
      'aria-expanded': 'false',
      onclick: () => (state.sel === fp ? actions.onUnselect() : actions.onSelect(fp, true)),
    },
      kind === 'verify' ? h('span.sv.VERIFY', '待核实')
        : kind === 'excluded' ? h('span.sv.EXCLUDED', { title: `程序原判：${sevLabel(f.severity)}` }, '已排除')
        : h('span.sv.' + sm.cls, sevLabel(f.severity)),
      h('div',
        h('div.iss-title', f.title),
        meta.length > 0 && h('div.iss-sub', meta.join(' · '))),
      h('div.iss-right', triTag, h('span.iss-page', page ? `p.${page}` : '全文')));

    const card = h(`article.iss.sev-${kind === 'verify' ? 'VERIFY' : sm.cls}.k-${kind}` + (st !== 'open' && kind !== 'excluded' ? '.' + st : ''), { dataset: { fp } }, headBtn);
    cardMap.set(fp, { card, headBtn, triTag, finding: f });
    return card;
  }

  function rebuildList() {
    const all = D?.findings || [];
    fltBar.hidden = all.length < 4;
    cardMap.clear();

    const sevCmp = (a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9);
    const pgCmp = (a, b) => (findingPage(a) || 999) - (findingPage(b) || 999);
    const sorted = all.filter(matchesFilter).sort((a, b) =>
      state.sort === 'page' ? pgCmp(a, b) || sevCmp(a, b) : sevCmp(a, b) || pgCmp(a, b));
    visibleFps = sorted.map(f => f.fingerprint);

    if (!all.length) {
      set(listEl, h('div.empty-mini',
        h('b', '本次核查未发现需要关注的问题'),
        h('p', '没有发现不等于零风险，请看下方「还需你确认」的内容。')));
      actions.onStepState?.(-1, 0);
      visibleFps = [...visibleFps, ...paintConfirm()];
      return;
    }
    if (!sorted.length) {
      set(listEl, h('div.empty-mini',
        h('p', '当前筛选下没有问题'),
        h('button.btn.sm', {
          type: 'button',
          onclick: () => { Object.assign(state, { q: '', sev: '', cat: '', check: '', triageF: '' }); searchIn.value = ''; refreshAll(); },
        }, '清空筛选')));
      actions.onStepState?.(-1, 0);
      visibleFps = [...visibleFps, ...paintConfirm()];
      return;
    }

    const others = !filtersActive() && (verifyItems().length || excludedItems().length || buildConfirmSection(D, actions).count);
    const handled = all.filter(f => triageOf(f) !== 'open').length;
    set(listEl,
      others && h('div.list-sec-head',
        h('span.list-sec-title', '问题'),
        h('span.list-sec-meta' + (handled < all.length ? '.warn' : ''), handled < all.length ? `${all.length - handled} 个待处理` : `${all.length} 个已全部处理`)),
      sorted.map(buildCard));
    visibleFps = [...visibleFps, ...paintConfirm()];
    if (state.sel && cardMap.has(state.sel)) {
      const e = cardMap.get(state.sel);
      e.card.classList.add('sel');
      e.headBtn.setAttribute('aria-expanded', 'true');
      e.card.append(buildExpandedBody(e.finding));
    }
    actions.onStepState?.(visibleFps.indexOf(state.sel), visibleFps.length);
  }

  function select(fp, scrollIntoView = false) {
    const prev = state.sel && cardMap.get(state.sel);
    if (prev && state.sel !== fp) {
      prev.card.classList.remove('sel');
      prev.headBtn.setAttribute('aria-expanded', 'false');
      prev.card.querySelector('.iss-b')?.remove();
    }
    state.sel = fp || null;
    const cur = state.sel && cardMap.get(state.sel);
    if (cur) {
      cur.card.classList.add('sel');
      cur.headBtn.setAttribute('aria-expanded', 'true');
      if (!cur.card.querySelector('.iss-b')) cur.card.append(buildExpandedBody(cur.finding));
      if (scrollIntoView) cur.card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
    actions.onStepState?.(visibleFps.indexOf(state.sel), visibleFps.length);
  }

  function updateTriageInPlace(fp, trInfo) {
    if (!D) return;
    D.triage = { ...(D.triage || {}), [fp]: trInfo };
    const status = trInfo?.status || 'open';
    const note = trInfo?.note || '';
    const e = cardMap.get(fp);
    if (e) {
      e.card.classList.toggle('resolved', status === 'resolved');
      e.card.classList.toggle('dismissed', status === 'dismissed');
      e.triTag.hidden = status === 'open';
      e.triTag.dataset.st = status;
      e.triTag.textContent = triLabel(e.finding, status);
      e.card.querySelectorAll('.tri-seg button').forEach(b => b.classList.toggle('on', b.dataset.tri === status));
      const pv = e.card.querySelector('.tri-note-preview');
      const ed = e.card.querySelector('.tri-note-editor');
      if (pv) { pv.textContent = note; pv.hidden = !note || (ed && !ed.hidden); }
      const nb = e.card.querySelector(`[data-note-toggle="${fp}"]`);
      if (nb) nb.textContent = note ? '编辑备注' : '备注';
    }
    paintVerdict();
    if (state.triageF && state.triageF !== status) rebuildList();
    else {
      const setMeta = (host, items, todo, done) => {
        const m = host.querySelector(':scope > .list-sec-head .list-sec-meta, :scope > section > .list-sec-head .list-sec-meta');
        const open = items.filter(f => triageOf(f) === 'open').length;
        if (m) { m.textContent = open ? `${open} ${todo}` : `${items.length} ${done}`; m.classList.toggle('warn', open > 0); }
      };
      setMeta(listEl, D.findings || [], '个待处理', '个已全部处理');
      setMeta(verifyEl, verifyItems(), '项待核实', '项已全部核实');
    }
  }

  function resetFilters() {
    Object.assign(state, { sev: '', cat: '', check: '', triageF: '', q: '' });
    searchIn.value = '';
  }

  function revealExcluded(fp) {
    resetFilters();
    refreshAll();
    const el = confirmEl.querySelector('details[data-fold="excluded"]');
    if (!el) return;
    el.open = true;
    if (fp && cardMap.has(fp)) actions.onSelect(fp, true);
    else el.scrollIntoView({ block: 'start', behavior: 'smooth' });
  }

  function setCheckFilter(checkIds) {
    resetFilters();
    const ids = [checkIds].flat().filter(Boolean);
    state.check = (D?.findings || []).some(f => ids.includes(f.check)) ? ids : '';
    refreshAll();
    root.scrollTop = 0;
    return Boolean(state.check);
  }

  function revealForFinding(fp) {
    if (!cardMap.has(fp)) {
      const target = byFp(fp);
      if (!target) return;
      if (target.kind === 'verify' || target.ai_excluded || !matchesFilter(target)) {
        resetFilters();
        refreshAll();
        toast('已清空筛选以显示所选问题');
      }
    }
    const fold = cardMap.get(fp)?.card.closest('details.fold');
    if (fold) fold.open = true;
    select(fp, true);
  }

  function step(delta) {
    if (!visibleFps.length) return null;
    const idx = visibleFps.indexOf(state.sel);
    const next = delta > 0 ? (idx < 0 ? 0 : Math.min(visibleFps.length - 1, idx + 1)) : Math.max(0, idx - 1);
    actions.onSelect(visibleFps[next], true);
    return visibleFps[next];
  }

  return {
    el: root,
    update(nextData) {
      D = nextData;
      const all = D?.findings || [];
      if (state.cat && !all.some(f => f.category === state.cat)) state.cat = '';
      if (state.sev && !all.some(f => f.severity === state.sev)) state.sev = '';
      if (state.check && !all.some(f => state.check.includes(f.check))) state.check = '';
      refreshAll();
    },
    select,
    updateTriageInPlace,
    setCheckFilter,
    revealForFinding,
    revealExcluded,
    find: byFp,
    step,
    focusSearch() { searchIn.focus(); },
    getVisibleFps: () => visibleFps,
    getSelected: () => state.sel,
    destroy() { filterPop.destroy(); },
  };
}

// ------------------------------------------------------------------ Calculations (AI 复算底稿)
// Structured entries carry {target, status, detail, page}; legacy reports carry plain strings,
// which are classified with a conservative keyword heuristic.
function classifyCalculation(entry, idx) {
  if (entry && typeof entry === 'object') {
    const raw = String(entry.status || 'consistent').trim().toLowerCase();
    const detail = String(entry.detail || entry.formula || entry.text || '').trim();
    return {
      idx,
      target: String(entry.target || '').trim() || `复算 #${idx + 1}`,
      status: raw === 'mismatch' ? 'anomaly' : raw === 'uncertain' ? 'uncertain' : 'pass',
      page: Number(entry.page) > 0 ? Number(entry.page) : extractPageFromLocation(detail),
      detail,
    };
  }
  const detail = String(entry || '').trim();
  const head = detail.match(/^([^：:(（\n]{2,40}?)(?=\s*(?:\(|（|[：:]))/);
  const target = (head ? head[1] : '').trim() || `复算 #${idx + 1}`;
  const scrubbed = detail
    .replace(/(?:在|满足|落于|属于)[^，。；]*?(?:舍入|精度)?(?:误差|容差)[^，。；]*?(?:内|一致)/g, '')
    .replace(/无(?:不符|不一致|误差|偏差|错误|矛盾)|并无(?:不符|不一致|矛盾|错误)|未发现[^，。；]*?(?:不符|不一致|矛盾|异常|错误)|不构成[^，。；]*?(?:不符|矛盾|错误)|与\s*signals\.json[^）)]*一致/gi, '');
  let status = 'pass';
  const curveForgery = /np\.random\.seed|伪随机|共享噪声|克隆曲线|(?:Pearson\s*)?r\s*=\s*[+-]?0\.999/i.test(detail);
  if (curveForgery || /(?:不符|不一致|错误加粗|错加粗|误算|矛盾|少计|多计|偏差\s*[+-]?\d|delta\s*=\s*-?\d|全文无定义|而非有效|mismatch|discrepanc)/i.test(scrubbed)) status = 'anomaly';
  else if (/(?:存疑|无法(?:复算|核验|确证)|缺少原始|精度不足)/.test(scrubbed)) status = 'uncertain';
  return { idx, target, status, page: extractPageFromLocation(detail), detail };
}

export function summarizeCalculations(calcs) {
  const items = (Array.isArray(calcs) ? calcs : []).map(classifyCalculation);
  return {
    total: items.length,
    items,
    anomalies: items.filter(x => x.status === 'anomaly'),
    uncertains: items.filter(x => x.status === 'uncertain'),
    passed: items.filter(x => x.status === 'pass'),
  };
}

// ------------------------------------------------------------------ Coverage
const RETIRED_CHECKS = new Set(['figure.gallery', 'text.overlap']);
const CHECK_GROUPS = [
  ['参考文献', c => c.startsWith('citation.')],
  ['表格与统计', c => c.startsWith('numeric.')],
  ['图表与曲线', c => c.startsWith('randomness.') || c.startsWith('figure.')],
  ['正文与文本', c => c.startsWith('text.')],
  ['AI 通读', c => c.startsWith('logic.')],
];
const STATUS_META = {
  ok: { icon: '✓', label: '已完成', cls: 'ok' },
  partial: { icon: '!', label: '部分完成', cls: 'partial' },
  skipped: { icon: '–', label: '未执行', cls: 'skipped' },
  error: { icon: '✕', label: '出错', cls: 'error' },
};

// Split a numbered / multi-line limitation paragraph into clean bullet items.
function splitPoints(text) {
  const s = stripDevTokens(text || '').trim();
  if (!s) return [];
  const parts = s.split(/\n+|(?:^|\s|[；;。：:])(?=\d{1,2}(?:[、)）]|\.(?!\d)))/).map(x => x.replace(/^\s*\d{1,2}(?:[、)）]|\.(?!\d))\s*/, '').trim()).filter(Boolean);
  return parts.length ? parts : [s];
}

export function summarizeCoverage(D) {
  const checks = (D?.checks || []).filter(c => !RETIRED_CHECKS.has(c?.check));
  const limitText = stripDevTokens(D?.limitations || '');
  const gaps = checks.filter(c => c.status !== 'ok');
  return {
    checks,
    gaps,
    gapCount: gaps.length,
    okCount: checks.length - gaps.length,
    limitPoints: splitPoints(D?.limitations),
    limitText,
    citCheck: checks.find(c => c.check === 'citation.verify'),
    fallbackText: stripDevTokens(D?.fallback || ''),
  };
}

function formatSourceDownName(entry) {
  const s = String(entry || '').trim();
  if (!s) return '';
  return /[\u4e00-\u9fa5]/.test(s) ? s : humanApiHost(s);
}

function gapAdvice(c, online) {
  const note = stripDevTokens(c.note || '');
  const st = c.stats || {};
  const unv = st.unverified_refs || [];
  const idu = st.id_unchecked_refs || [];
  if (c.check === 'citation.verify' && (unv.length || idu.length)) {
    const down = (st.sources_down || []).filter(x => !/未安装/.test(x)).map(formatSourceDownName).filter(Boolean);
    const parts = [
      unv.length && `${unv.length} 条文献因数据源${down.length ? `（${down.join('、')}）` : ''}不可用没能核验，真伪待定`,
      idu.length && `${idu.length} 条文献的 arXiv 编号没能核对`,
    ].filter(Boolean);
    return { text: parts.join('；') + '。这些文献已逐条列在上方「需你核实」；稍后重新核查通常即可补上。', cta: 'retry' };
  }
  if (c.check?.startsWith('citation.') && (c.status === 'skipped' || /离线/.test(note)) && online === false) {
    return { text: '本次为离线模式，未联网核对参考文献真实性。', cta: 'retry' };
  }
  return { text: note || '该项只完成了一部分，建议人工复核。', cta: 'ai' };
}

// ------------------------------------------------------------------ Collapsible sections
// Open/closed state is remembered per section key across repaints and reloads.
const FOLD_KEY = 'apaFold';
const foldState = (() => { try { return JSON.parse(localStorage.getItem(FOLD_KEY) || '{}'); } catch { return {}; } })();
function foldSection(key, { title, meta, metaTone = '', defaultOpen = true, extra = null }, ...body) {
  const open = key in foldState ? foldState[key] : defaultOpen;
  const el = h('details.fold', { open, dataset: { fold: key } },
    h('summary.fold-head',
      h('span.fold-title', title),
      meta && h('span.fold-meta' + (metaTone ? '.' + metaTone : ''), meta),
      h('span.grow'),
      extra),
    h('div.fold-body', body));
  el.addEventListener('toggle', () => {
    foldState[key] = el.open;
    try { localStorage.setItem(FOLD_KEY, JSON.stringify(foldState)); } catch { /* ignore */ }
  });
  return el;
}

// 「还需你确认」: incomplete checks + what the AI could not verify from the PDF alone.
// Lives at the end of 问题清单 so that every to-do sits in one place.
export function buildConfirmSection(D, actions) {
  const cov = summarizeCoverage(D);
  const onPage = p => actions.goPage(p);
  const gaps = cov.gaps.filter(c => !(c.check === 'logic.agent' && cov.limitPoints.length));
  const gapRows = gaps.map(c => {
    const adv = gapAdvice(c, D.job?.online);
    const name = CHECK_ZH[c.check] || c.name || c.check;
    return h('div.todo-row',
      h('i.st-icon.' + (STATUS_META[c.status]?.cls || 'partial'), STATUS_META[c.status]?.icon || '!'),
      h('div.grow',
        h('div.todo-name', name),
        h('div.todo-desc', adv.text)),
      adv.cta === 'retry'
        ? h('button.btn.soft.xs', { type: 'button', onclick: () => actions.openRetry?.() }, '重新核查')
        : h('button.btn.quiet.xs', {
            type: 'button',
            onclick: () => actions.askWithPrompt?.(`「${name}」这项检查没有完整覆盖（${adv.text}）。投稿前我应该如何人工补查？请给出具体步骤。`),
          }, '问 AI'));
  });
  const limitBlock = cov.limitPoints.length > 0 && h('div.todo-limit',
    h('div.row',
      h('div.todo-name.grow', 'AI 无法从 PDF 核验的内容'),
      h('button.btn.quiet.xs', {
        type: 'button',
        onclick: () => actions.askWithPrompt?.(`根据本次核查的局限说明，帮我整理一份投稿前的人工自查清单：\n\n${cov.limitText.slice(0, 600)}`),
      }, '生成自查清单')),
    h('ul.todo-points', cov.limitPoints.map(p => h('li', renderMarkdown(p, { onPage, compact: true })))));

  const count = gaps.length + cov.limitPoints.length;
  if (!count) return { count: 0, el: null };
  return {
    count,
    el: foldSection('confirm', {
      title: '还需你确认',
      meta: [gaps.length && `${gaps.length} 项检查未完整覆盖`, limitBlock && `${cov.limitPoints.length} 条材料局限`].filter(Boolean).join(' · '),
      metaTone: gaps.length ? 'warn' : '',
      defaultOpen: true,
    },
    h('p.fold-hint', '程序和 AI 没能替你查到的部分，投稿前请自行核对。'),
    gapRows.length > 0 && h('div.todo-list', gapRows),
    limitBlock),
  };
}

// ------------------------------------------------------------------ 核查明细 Panel
// Reference material only (to-dos live in 问题清单), as collapsible sections:
//   检查清单 (grouped by category; "N 个问题 ›" jumps to the filtered list) ·
//   AI 数值复算 (one row per recheck) · 留档 (AI 补查说明、运行日志).
export function createAuditDetailsPanel(actions) {
  let D = null;
  const root = h('div.pane.det', { role: 'tabpanel' });

  const refList = (label, items) => {
    if (!Array.isArray(items) || !items.length) return null;
    return h('details.det-refs',
      h('summary', `${label} ${items.length} 条`),
      items.map(r => h('div.ref-item', typeof r === 'string'
        ? r
        : `${r.label || (r.idx != null ? `[${r.idx}]` : '')} ${r.raw || r.title || ''}`.trim())));
  };

  function citationExtra(c) {
    const s = c.stats || {};
    const v = s.verdicts || {};
    const ok = (v.ok || 0) + (v.web || 0);
    const unv = v.unverified || 0;
    const unp = v.unparsed || 0;
    const flagged = Object.entries(v).filter(([k]) => !['ok', 'web', 'unverified', 'unparsed', 'wrong_id'].includes(k)).reduce((a, [, n]) => a + Number(n || 0), 0);
    const down = (s.sources_down || []).filter(x => !/未安装/.test(x)).map(formatSourceDownName).filter(Boolean);
    if (s.references == null && !ok && !flagged) return null;
    const inList = (D.findings || []).filter(f => f.check === c.check);
    const dropped = (D.ai_excluded || []).filter(f => f.check === c.check);
    const hitRow = (f, ex) => h('div.cit-hit',
      h('span.cit-tag' + (ex ? '.ex' : ''), ex ? 'AI 复核为误报' : sevLabel(f.severity)),
      h('span.grow', [f.location, f.title].filter(Boolean).join(' · ')),
      ex
        ? h('button.linkbtn.xs', { type: 'button', onclick: () => actions.showExcluded?.(f.fingerprint) }, '看理由 ›')
        : h('button.linkbtn.xs', { type: 'button', onclick: () => actions.showCheckFindings?.(c.check) }, '去处理 ›'));
    return h('div.det-cit',
      h('div', [
        s.references != null && `共 ${s.references} 条文献`,
        ok > 0 && `已核实 ${ok}`,
        flagged > 0 && `程序报警 ${flagged}`,
        unv > 0 && `未能核验 ${unv}`,
        unp > 0 && `未能解析 ${unp}`,
      ].filter(Boolean).join(' · ')),
      (inList.length || dropped.length) > 0 && h('div.cit-hits', inList.map(f => hitRow(f, false)), dropped.map(f => hitRow(f, true))),
      down.length > 0 && h('div.faint', unv
        ? `${down.join('、')} 没有响应，其中 ${unv} 条因此未能核验（未核验不代表文献不存在，请稍后重新核查）。`
        : `${down.join('、')} 没有响应，已改用其他数据库完成核对，不影响结果。`),
      refList('未能核验的文献', s.unverified_refs),
      refList('未能解析的条目', s.unparsed_refs),
      refList('未核对 arXiv 编号的文献', s.id_unchecked_refs));
  }

  function paint() {
    if (!D) return;
    const cov = summarizeCoverage(D);
    const calc = summarizeCalculations(D.calculations || []);
    const findings = D.findings || [];
    const onPage = p => actions.goPage(p);

    // ---- Header: coverage in one sentence + expand/collapse all
    const toggleAll = open => root.querySelectorAll('details.fold').forEach(d => { d.open = open; });
    const head = h('div.det-head',
      h('div.row',
        h('div.det-head-title.grow', cov.gapCount ? `${cov.checks.length} 项检查，${cov.gapCount} 项未完整覆盖` : `${cov.checks.length} 项检查全部完成`),
        h('button.linkbtn.xs', { type: 'button', onclick: () => toggleAll(true) }, '全部展开'),
        h('button.linkbtn.xs', { type: 'button', onclick: () => toggleAll(false) }, '全部收起')),
      h('span.det-bar', cov.checks.map(c => h('i.' + (STATUS_META[c.status]?.cls || 'skipped'), { title: CHECK_ZH[c.check] || c.name || c.check }))),
      h('p.det-head-sub', '本次核查的范围与过程记录。需要你处理的内容都在「问题清单」里。'));

    // ---- Section 2: 检查清单
    const groups = CHECK_GROUPS.map(([title, fn]) => [title, cov.checks.filter(c => fn(c.check || ''))]).filter(([, items]) => items.length);
    const grouped = new Set(groups.flatMap(([, items]) => items.map(c => c.check)));
    const rest = cov.checks.filter(c => !grouped.has(c.check));
    if (rest.length) groups.push(['其他', rest]);

    const dropped = cid => (D.ai_excluded || []).filter(f => f.check === cid).length;
    const checkRow = c => {
      const sm = STATUS_META[c.status] || STATUS_META.skipped;
      const n = findings.filter(f => f.check === c.check).length;
      const ex = dropped(c.check);
      const note = c.check === 'logic.agent' ? '' : stripDevTokens(c.note || '');
      return h('div.chk-row',
        h('i.st-icon.' + sm.cls, sm.icon),
        h('div.grow',
          h('div', CHECK_ZH[c.check] || c.name || c.check),
          note && h('div.chk-note', { title: note }, note),
          c.check === 'citation.verify' && citationExtra(c)),
        n > 0
          ? h('button.chk-hit', { type: 'button', onclick: () => actions.showCheckFindings?.(c.check) }, `${n} 个问题 ›`)
          : ex && c.status === 'ok'
            ? h('button.chk-hit.muted', { type: 'button', onclick: () => actions.showExcluded?.() }, `${ex} 条已排除 ›`)
            : h('span.chk-state.' + sm.cls, c.status === 'ok' ? '无问题' : sm.label));
    };

    // Groups with a finding or an incomplete check open by default; clean groups fold to one line.
    const totalHits = findings.filter(f => cov.checks.some(c => c.check === f.check)).length;
    const sec2 = foldSection('checks', {
      title: '检查清单',
      meta: [`${cov.checks.length} 项`, totalHits && `${totalHits} 个问题`, cov.gapCount && `${cov.gapCount} 项受限`].filter(Boolean).join(' · '),
    },
      groups.map(([title, items]) => {
        const hits = items.reduce((n, c) => n + findings.filter(f => f.check === c.check).length, 0);
        const limited = items.filter(c => c.status !== 'ok').length;
        const exN = items.reduce((n, c) => n + dropped(c.check), 0);
        const tail = [
          `${items.length} 项`,
          hits ? `${hits} 个问题` : '',
          limited ? `${limited} 项受限` : '',
          exN ? `${exN} 条报警经 AI 排除` : '',
          !hits && !limited && !exN ? '全部无问题' : '',
        ].filter(Boolean).join(' · ');
        return h('details.chk-group', { open: Boolean(hits || limited) },
          h('summary.chk-group-title',
            h('span.grow', title),
            h('span.chk-group-tail' + (hits || limited ? '.warn' : ''), tail)),
          items.map(checkRow));
      }));

    // ---- Section 3: AI 数值复算
    const order = { anomaly: 0, uncertain: 1, pass: 2 };
    const calcItems = [...calc.items].sort((a, b) => order[a.status] - order[b.status]);
    const CALC_META = { anomaly: ['✕', '不符', 'error'], uncertain: ['?', '存疑', 'partial'], pass: ['✓', '一致', 'ok'] };
    const linkedAll = items => items.length > 0 && items.every(it => (D.calc_links || [])[it.idx]);
    const sec3 = calc.total > 0 && foldSection('calcs', {
      title: 'AI 数值复算',
      meta: [
        `${calc.total} 项`,
        calc.anomalies.length && `${calc.anomalies.length} 不符${linkedAll(calc.anomalies) ? '（已计入上方问题，不另算）' : ''}`,
        calc.uncertains.length && `${calc.uncertains.length} 存疑${linkedAll(calc.uncertains) ? '（见「需你核实」）' : ''}`,
      ].filter(Boolean).join(' · '),
      metaTone: calc.anomalies.length ? 'warn' : '',
    },
      h('p.fold-hint', 'AI 独立重算表格、比例与摘要数字的过程记录，点开查看计算过程。「不符」是问题清单里对应问题的计算依据，不是额外的问题；「存疑」列在「需你核实」。点右侧按钮可跳到对应卡片。'),
      h('div.calc-list', calcItems.map(it => {
        const [icon, label, cls] = CALC_META[it.status];
        const link = (D.calc_links || [])[it.idx];
        return h('details.calc-row',
          h('summary',
            h('i.st-icon.' + cls, icon),
            h('span.calc-target', it.target),
            h('span.grow'),
            it.page && h('button.linkbtn.xs', { type: 'button', onclick: e => { e.preventDefault(); onPage(it.page); } }, `p.${it.page}`),
            link
              ? h('button.chk-hit' + (link.kind === 'verify' ? '.muted' : ''), {
                  type: 'button',
                  onclick: e => { e.preventDefault(); actions.showFinding?.(link.fp); },
                }, link.kind === 'verify' ? '存疑 · 去核实 ›' : '不符 · 见问题 ›')
              : h('span.chk-state.' + cls, label)),
          h('div.calc-detail', renderMarkdown(stripDevTokens(it.detail), { onPage, autoStructure: true, compact: true })));
      })));

    // ---- 留档
    const logs = Array.isArray(D.log_tail) ? D.log_tail.join('\n') : String(D.log_tail || '');
    const archive = (cov.fallbackText || logs) && foldSection('archive', { title: '留档', meta: 'AI 补查说明 · 运行日志', defaultOpen: false },
      cov.fallbackText && h('details.arch-row',
        h('summary', 'AI 主动补查说明'),
        h('div.arch-body', renderMarkdown(cov.fallbackText, { onPage, autoStructure: true, compact: true }))),
      logs && h('details.arch-row',
        h('summary', '运行日志'),
        h('pre.log-box', logs)));

    set(root, head, sec2, sec3, archive);
  }

  return {
    el: root,
    update(next) { D = next; paint(); },
  };
}
