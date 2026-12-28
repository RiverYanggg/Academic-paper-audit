// Editorial Review Panels (In-Place State Architecture — Zero Destructive Re-renders):
// - buildExportMenu (custom popMenu)
// - openRetryModal (clean mode/engine cards, zero CLI jargon)
// - createFindingsPanel (collapsible 2-line summary, single-row filter bar + popMenu,
//   canonical severity pills, in-place card expand/collapse & 1-click triage pills)
// - createCalculationsPanel (Pass/Mismatch auto-badged cards with target & page jump)
// - createCoveragePanel (coverage scorecard, gaps-first layout, collapsed passed checks)
import { Env, api, busy, modal, toast } from './api.js';
import {
  CATEGORY_ZH, CERTAINTY_META, CHECK_ZH, MODE_LABEL, SEV_META, SEV_ORDER,
  TRIAGE_META, copyText, extractPageFromLocation, fmtDuration, h,
  humanHarness, humanMode, linkPagesInline, popMenu, readinessMeta,
  renderEvidence, set, sevLabel,
} from './dom.js';

export function buildExportMenu(jobId) {
  const enc = encodeURIComponent(jobId);
  const trigger = h('button.btn.pri.sm', { type: 'button' }, '导出报告 ▾');
  const pm = popMenu(trigger, close => [
    h('a.pop-item', { href: `/api/jobs/${enc}/export?format=md`, download: '', onclick: close },
      h('span', 'Markdown 报告'), h('span.faint.xs', '.md')),
    h('a.pop-item', { href: `/api/jobs/${enc}/export?format=html`, download: '', onclick: close },
      h('span', '离线交互网页'), h('span.faint.xs', '.html')),
    h('a.pop-item', { href: `/api/jobs/${enc}/export?format=json`, download: '', onclick: close },
      h('span', '结构化数据'), h('span.faint.xs', '.json')),
    h('div.pop-div'),
    h('a.pop-item', { href: `#/jobs/${enc}/print`, onclick: close },
      h('span', '打印 / 存为 PDF'), h('span.faint.xs', '排版页')),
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
          harnesses.map(x =>
            h('button.chip' + (harness === x.id ? '.on' : ''), {
              type: 'button',
              disabled: !x.available,
              title: x.available ? (x.default_model || x.name) : (x.note || '当前环境未就绪'),
              onclick: () => {
                harness = x.id;
                model = x.default_model || '';
                paintForm();
              },
            }, humanHarness(x.id), !x.available && h('span.faint.xs', ' (不可用)'))))),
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

// ------------------------------------------------------------------ Findings Panel (In-Place Controller)
const SORT_LABELS = {
  severity: '按严重度',
  page: '按页码顺序',
  impact: '按结论影响',
};

export function createFindingsPanel(actions) {
  let D = null;
  let summaryExpanded = false;
  let visibleFps = [];
  const state = {
    sel: null,
    q: '',
    sev: '',
    cert: '',
    cat: '',
    onlyCorr: false,
    triageF: '',
    sort: 'severity',
  };
  const triageDrafts = new Map();
  const cardMap = new Map(); // fp -> { card, headBtn, triTag, finding }

  const getTriage = f => (D?.triage || {})[f.fingerprint] || f.triage || { status: 'open', note: '' };

  // Persistent top containers (mounted ONCE)
  const sumBar = h('div.sum-bar');
  const searchIn = h('input', {
    type: 'search',
    dataset: { k: 'f-q' },
    placeholder: '搜索问题、原文证据或页码… (/)',
    'aria-label': '搜索问题',
    oninput: e => {
      state.q = e.target.value;
      renderActiveFilterChips();
      rebuildList();
    },
  });

  const filterBtn = h('button.btn.sm', { type: 'button' }, '筛选 ▾');
  const sortBtn = h('button.btn.sm', { type: 'button' }, `${SORT_LABELS[state.sort]} ▾`);

  const secondaryFilterCount = () =>
    (state.cat ? 1 : 0) + (state.cert ? 1 : 0) + (state.triageF ? 1 : 0) + (state.onlyCorr ? 1 : 0);

  const syncFilterBtnLabel = () => {
    const n = secondaryFilterCount();
    filterBtn.textContent = n > 0 ? `筛选 (${n}) ▾` : '筛选 ▾';
    filterBtn.classList.toggle('soft', n > 0);
    sortBtn.textContent = `${SORT_LABELS[state.sort] || '排序'} ▾`;
  };

  const filterPop = popMenu(filterBtn, close => {
    const all = D?.findings || [];
    const cats = [...new Set(all.map(f => f.category).filter(Boolean))];
    const certs = ['confirmed', 'probable', 'uncertain'].filter(c => all.some(f => f.certainty === c));
    const reqCorrN = all.filter(f => f.requires_correction).length;

    const applyAndRefresh = fn => {
      fn();
      syncFilterBtnLabel();
      renderActiveFilterChips();
      rebuildList();
      close();
    };

    return [
      cats.length > 1 && [
        h('div.pop-head', '问题类别'),
        h('div.chips',
          h('button.chip' + (!state.cat ? '.on' : ''), {
            type: 'button',
            onclick: () => applyAndRefresh(() => { state.cat = ''; }),
          }, '全部'),
          cats.map(c =>
            h('button.chip' + (state.cat === c ? '.on' : ''), {
              type: 'button',
              onclick: () => applyAndRefresh(() => { state.cat = state.cat === c ? '' : c; }),
            }, `${CATEGORY_ZH[c] || c} ${all.filter(f => f.category === c).length}`))),
      ],
      certs.length > 0 && [
        h('div.pop-head', '证据确信度'),
        h('div.chips',
          h('button.chip' + (!state.cert ? '.on' : ''), {
            type: 'button',
            onclick: () => applyAndRefresh(() => { state.cert = ''; }),
          }, '全部'),
          certs.map(c => {
            const cm = CERTAINTY_META[c];
            return h('button.chip' + (state.cert === c ? '.on' : ''), {
              type: 'button',
              onclick: () => applyAndRefresh(() => { state.cert = state.cert === c ? '' : c; }),
            }, `${cm.label} ${all.filter(f => f.certainty === c).length}`);
          })),
      ],
      h('div.pop-head', '处理状态'),
      h('div.chips',
        [['', '全部'], ['open', '待处理'], ['resolved', '已解决'], ['dismissed', '误报忽略']].map(([k, zh]) =>
          h('button.chip' + (state.triageF === k ? '.on' : ''), {
            type: 'button',
            onclick: () => applyAndRefresh(() => { state.triageF = k; }),
          }, zh))),
      reqCorrN > 0 && [
        h('div.pop-div'),
        h('button.pop-item' + (state.onlyCorr ? '.active' : ''), {
          type: 'button',
          onclick: () => applyAndRefresh(() => { state.onlyCorr = !state.onlyCorr; }),
        }, h('span', `仅看必须修正项 (${reqCorrN})`), h('span', state.onlyCorr ? '✓' : '')),
      ],
      secondaryFilterCount() > 0 && [
        h('div.pop-div'),
        h('button.pop-item', {
          type: 'button',
          onclick: () => applyAndRefresh(() => {
            state.cat = '';
            state.cert = '';
            state.triageF = '';
            state.onlyCorr = false;
          }),
        }, h('span.sub', '重置筛选条件')),
      ],
    ];
  }, { align: 'right', wide: true });

  const sortPop = popMenu(sortBtn, close =>
    Object.entries(SORT_LABELS).map(([k, zh]) =>
      h('button.pop-item' + (state.sort === k ? '.active' : ''), {
        type: 'button',
        onclick: () => {
          state.sort = k;
          syncFilterBtnLabel();
          rebuildList();
          close();
        },
      }, h('span', zh), h('span', state.sort === k ? '✓' : '')))
  , { align: 'right' });

  const fltBar = h('div.flt-bar', searchIn, filterPop.wrap, sortPop.wrap);
  const activeFltsEl = h('div.active-flts', { hidden: true });
  const listEl = h('div.findings-list');
  const root = h('div.pane', { role: 'tabpanel' }, sumBar, fltBar, activeFltsEl, listEl);

  function renderSummary() {
    const all = D?.findings || [];
    const rd = readinessMeta(D?.job?.readiness, D?.job?.counts);
    const sevs = ['BLOCKER', 'HIGH', 'MEDIUM', 'LOW', 'INFO'].filter(s => all.some(f => f.severity === s));
    const countSev = s => all.filter(f => f.severity === s).length;
    const summaryText = String(D?.summary || '').trim();
    const isLong = summaryText.length > 78;

    const textEl = summaryText
      ? h('p.sum-text' + (summaryExpanded ? '' : '.clamped'), summaryText)
      : null;

    const toggleBtn = isLong
      ? h('button.linkbtn.xs', {
          type: 'button',
          onclick: () => {
            summaryExpanded = !summaryExpanded;
            textEl?.classList.toggle('clamped', !summaryExpanded);
            toggleBtn.textContent = summaryExpanded ? '收起 ▴' : '展开完整综述 ▾';
          },
        }, summaryExpanded ? '收起 ▴' : '展开完整综述 ▾')
      : null;

    const pillsWrap = all.length > 0
      ? h('div.sum-pills',
          h('button.sev-pill' + (!state.sev ? '.on' : ''), {
            type: 'button',
            dataset: { sev: '' },
            onclick: () => setSeverityFilter(''),
          }, `全部 ${all.length}`),
          sevs.map(s =>
            h(`button.sev-pill.${s}` + (state.sev === s ? '.on' : ''), {
              type: 'button',
              dataset: { sev: s },
              onclick: () => setSeverityFilter(state.sev === s ? '' : s),
            }, `${sevLabel(s)} ${countSev(s)}`)))
      : null;

    set(sumBar,
      h('div.sum-head',
        h('span.badge.' + rd.cls, rd.label),
        h('b.small', '核查综述'),
        h('span.faint.xs.num', `共 ${all.length} 条`),
        h('span.grow'),
        toggleBtn),
      textEl,
      pillsWrap
    );
  }

  function setSeverityFilter(nextSev) {
    state.sev = nextSev;
    sumBar.querySelectorAll('.sev-pill').forEach(btn => {
      btn.classList.toggle('on', (btn.dataset.sev || '') === state.sev);
    });
    rebuildList();
  }

  function renderActiveFilterChips() {
    const chips = [];
    if (state.cat) {
      chips.push(h('button.chip.on', {
        type: 'button',
        onclick: () => { state.cat = ''; syncFilterBtnLabel(); renderActiveFilterChips(); rebuildList(); },
      }, CATEGORY_ZH[state.cat] || state.cat, h('span.chip-x', '×')));
    }
    if (state.cert) {
      chips.push(h('button.chip.on', {
        type: 'button',
        onclick: () => { state.cert = ''; syncFilterBtnLabel(); renderActiveFilterChips(); rebuildList(); },
      }, CERTAINTY_META[state.cert]?.label || state.cert, h('span.chip-x', '×')));
    }
    if (state.triageF) {
      chips.push(h('button.chip.on', {
        type: 'button',
        onclick: () => { state.triageF = ''; syncFilterBtnLabel(); renderActiveFilterChips(); rebuildList(); },
      }, TRIAGE_META[state.triageF]?.label || state.triageF, h('span.chip-x', '×')));
    }
    if (state.onlyCorr) {
      chips.push(h('button.chip.on', {
        type: 'button',
        onclick: () => { state.onlyCorr = false; syncFilterBtnLabel(); renderActiveFilterChips(); rebuildList(); },
      }, '仅看必改', h('span.chip-x', '×')));
    }
    if (!chips.length) {
      activeFltsEl.hidden = true;
      set(activeFltsEl);
      return;
    }
    activeFltsEl.hidden = false;
    set(activeFltsEl,
      chips,
      h('button.linkbtn.xs', {
        type: 'button',
        onclick: () => {
          state.cat = '';
          state.cert = '';
          state.triageF = '';
          state.onlyCorr = false;
          syncFilterBtnLabel();
          renderActiveFilterChips();
          rebuildList();
        },
      }, '清空筛选'));
  }

  function matchesFilter(f) {
    if (state.sev && f.severity !== state.sev) return false;
    if (state.cert && f.certainty !== state.cert) return false;
    if (state.cat && f.category !== state.cat) return false;
    if (state.onlyCorr && !f.requires_correction) return false;
    const tr = getTriage(f).status || 'open';
    if (state.triageF && tr !== state.triageF) return false;
    const kw = state.q.trim().toLowerCase();
    if (!kw) return true;
    return [f.title, f.evidence, f.location, f.action, f.benign, f.check, f.check_name]
      .some(v => String(v || '').toLowerCase().includes(kw));
  }

  function buildExpandedBody(f) {
    const fp = f.fingerprint;
    const tr = getTriage(f);
    const trSt = tr.status || 'open';
    const idx = visibleFps.indexOf(fp);
    const statedPage = extractPageFromLocation(f.location, f.page);
    const draftNote = triageDrafts.has(fp) ? triageDrafts.get(fp) : (tr.note || '');

    const saveTriageAction = async (nextStatus, nextNote, btn) => {
      await busy(btn, async () => {
        await actions.saveTriage(fp, nextStatus, nextNote);
        triageDrafts.delete(fp);
      });
    };

    const noteIn = h('input.tri-note', {
      type: 'text',
      dataset: { k: 'tn:' + fp },
      value: draftNote,
      placeholder: '添加核对备注，按 Enter 保存…',
      'aria-label': '核对备注',
      oninput: e => triageDrafts.set(fp, e.target.value),
      onkeydown: e => {
        if (e.key === 'Enter') {
          e.preventDefault();
          const curStatus = getTriage(f).status || 'open';
          saveTriageAction(curStatus, noteIn.value, saveNoteBtn);
        }
      },
    });
    const saveNoteBtn = h('button.btn.xs', {
      type: 'button',
      onclick: () => {
        const curStatus = getTriage(f).status || 'open';
        saveTriageAction(curStatus, noteIn.value, saveNoteBtn);
      },
    }, '保存');

    const locButtons = (f.locate || []).length > 0
      ? (f.locate || []).map((l, li) =>
          h('button.chip', {
            type: 'button',
            onclick: () => actions.locateAt(f, li),
          }, l.role === 'fig' ? `定位图表 p.${l.page}` : l.role === 'b' ? `对照 p.${l.page}` : `定位 p.${l.page}`))
      : (statedPage
          ? [h('button.chip', { type: 'button', onclick: () => actions.locateAt(f, 0) }, `跳转 p.${statedPage}`)]
          : []);

    const prevNext = visibleFps.length > 1
      ? [
          h('button.btn.quiet.xs', {
            type: 'button',
            title: '上一条 (k)',
            disabled: idx <= 0,
            onclick: () => idx > 0 && actions.onSelect(visibleFps[idx - 1], true),
          }, '‹'),
          h('span.faint.xs.num', `${idx + 1}/${visibleFps.length}`),
          h('button.btn.quiet.xs', {
            type: 'button',
            title: '下一条 (j)',
            disabled: idx < 0 || idx >= visibleFps.length - 1,
            onclick: () => idx >= 0 && idx < visibleFps.length - 1 && actions.onSelect(visibleFps[idx + 1], true),
          }, '›'),
        ]
      : null;

    const triPills = h('div.tri-pills',
      [['open', '待处理', ''], ['resolved', '已解决', 'ok'], ['dismissed', '误报忽略', 'info']].map(([k, zh, tone]) =>
        h('button.tri-pill' + (tone ? '.' + tone : '') + (trSt === k ? '.on' : ''), {
          type: 'button',
          dataset: { tri: k },
          onclick: e => saveTriageAction(k, noteIn.value, e.target),
        }, zh))
    );

    const checkZh = CHECK_ZH[f.check] || f.check_name || '';

    return h('div.iss-b',
      h('div.iss-act-bar',
        locButtons,
        h('span.grow'),
        h('button.btn.soft.xs', { type: 'button', onclick: () => actions.askAbout(f) }, '追问 AI'),
        h('button.btn.quiet.xs', {
          type: 'button',
          onclick: () => copyText(
            `[${sevLabel(f.severity)}] ${f.title}\n位置：${f.location || '—'}\n证据：${f.evidence || '—'}${f.action ? '\n建议：' + f.action : ''}`,
            toast,
            '已复制问题详情'
          ),
        }, '复制'),
        prevNext),
      (f.location || checkZh) && h('div.faint.xs',
        f.location ? `位置：${f.location}` : '',
        f.location && checkZh ? ' · ' : '',
        checkZh),
      renderEvidence(f.evidence, p => actions.goPage(p)),
      f.repro && h('div.col', { style: 'gap:.28rem' },
        h('div.row', { style: 'justify-content:space-between' },
          h('span.faint.xs', { style: 'font-weight:600' }, '复现命令 / 脚本'),
          h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(f.repro, toast, '已复制复现代码') }, '复制')),
        h('pre.repro-box', f.repro)),
      f.action && h('div.ev-action',
        h('div.row', { style: 'justify-content:space-between;margin-bottom:.14rem' },
          h('b', { style: 'margin:0' }, '修改与核对建议'),
          h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(f.action, toast, '已复制修改建议') }, '复制')),
        h('div', f.action)),
      f.benign && h('p.ev-benign', h('b', '可能的合理解释：'), f.benign),
      h('div.tri-row',
        h('div.row.wrap', { style: 'justify-content:space-between' },
          h('span.faint.xs', { style: 'font-weight:600' }, '处置状态'),
          triPills),
        h('div.row', { style: 'gap:.38rem' }, noteIn, saveNoteBtn))
    );
  }

  function buildCard(f) {
    const fp = f.fingerprint;
    const tr = getTriage(f);
    const trSt = tr.status || 'open';
    const sm = SEV_META[f.severity] || { label: sevLabel(f.severity), cls: f.severity || 'INFO' };
    const cm = f.certainty ? CERTAINTY_META[f.certainty] : null;
    const catZh = f.category ? (CATEGORY_ZH[f.category] || f.category) : '';
    const locPages = [...new Set((f.locate || []).map(l => l.page))];
    const statedPage = extractPageFromLocation(f.location, f.page);
    const pageLabel = locPages.length ? `p.${locPages[0]}` : (statedPage ? `p.${statedPage}` : '全文');

    const metaTokens = [];
    if (cm) metaTokens.push(cm.label);
    if (catZh) metaTokens.push(catZh);
    if (metaTokens.length < 2 && f.requires_correction) metaTokens.push('需修正');

    const tm = TRIAGE_META[trSt];
    const triTag = h('span.badge.' + (tm?.cls || 'muted'), {
      hidden: trSt === 'open',
      style: 'font-size:.74rem;padding:.02rem .38rem',
    }, tm?.icon ? `${tm.icon} ${tm.label}` : (tm?.label || ''));

    const headBtn = h('button.iss-h', {
      type: 'button',
      'aria-expanded': 'false',
      onclick: () => {
        if (state.sel === fp) actions.onUnselect();
        else actions.onSelect(fp, true);
      },
    },
      h('span.sv.' + sm.cls, sevLabel(f.severity)),
      h('div',
        h('div.iss-title', f.title),
        h('div.iss-sub',
          metaTokens.length > 0 && h('span', metaTokens.join(' · ')),
          f.requires_correction && metaTokens.length >= 2 && h('span', { style: 'color:var(--sev-blocker);font-weight:600' }, '· 必改'),
          triTag)),
      h('span.iss-page', pageLabel)
    );

    const card = h(
      `article.iss.sev-${sm.cls}` + (trSt !== 'open' ? '.' + trSt : ''),
      { dataset: { fp } },
      headBtn
    );

    cardMap.set(fp, { card, headBtn, triTag, finding: f });
    return card;
  }

  function rebuildList() {
    const all = D?.findings || [];
    fltBar.hidden = all.length === 0;
    cardMap.clear();

    const filtered = all.filter(matchesFilter);
    const sorted = [...filtered].sort((a, b) => {
      if (state.sort === 'page') {
        const pa = a.locate?.[0]?.page || extractPageFromLocation(a.location, a.page) || 999;
        const pb = b.locate?.[0]?.page || extractPageFromLocation(b.location, b.page) || 999;
        return pa - pb || (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9);
      }
      if (state.sort === 'impact') {
        const imp = { HIGH: 0, MEDIUM: 1, LOW: 2 };
        return (imp[a.impact] ?? 9) - (imp[b.impact] ?? 9) || (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9);
      }
      return (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9)
        || (a.locate?.[0]?.page || 999) - (b.locate?.[0]?.page || 999);
    });

    visibleFps = sorted.map(f => f.fingerprint);

    if (all.length === 0) {
      set(listEl, h('div.note.ok', '本次核查未检出需要关注的问题。未报问题不代表零风险，请查看「覆盖」确认实际核查范围。'));
      actions.onStepState?.(-1, 0);
      return;
    }

    if (sorted.length === 0) {
      set(listEl,
        h('div.empty', { style: 'padding:2rem 1rem' },
          h('p.sub', '当前筛选条件下没有匹配的问题。'),
          h('p', { style: 'margin-top:.75rem' },
            h('button.btn.sm', {
              type: 'button',
              onclick: () => {
                state.q = '';
                searchIn.value = '';
                state.sev = '';
                state.cat = '';
                state.cert = '';
                state.onlyCorr = false;
                state.triageF = '';
                renderSummary();
                syncFilterBtnLabel();
                renderActiveFilterChips();
                rebuildList();
              },
            }, '清空全部筛选'))));
      actions.onStepState?.(-1, 0);
      return;
    }

    set(listEl, sorted.map(buildCard));

    // Re-expand active card in-place if still visible
    if (state.sel && cardMap.has(state.sel)) {
      const entry = cardMap.get(state.sel);
      entry.card.classList.add('sel');
      entry.headBtn.setAttribute('aria-expanded', 'true');
      entry.card.append(buildExpandedBody(entry.finding));
    }
    actions.onStepState?.(visibleFps.indexOf(state.sel), visibleFps.length);
  }

  // Pure in-place selection toggle — NEVER rebuilds summary, filter bar, or sibling cards
  function select(fp, scrollIntoView = false) {
    const prevFp = state.sel;
    if (prevFp && prevFp !== fp && cardMap.has(prevFp)) {
      const prev = cardMap.get(prevFp);
      prev.card.classList.remove('sel');
      prev.headBtn.setAttribute('aria-expanded', 'false');
      prev.card.querySelector('.iss-b')?.remove();
    }
    state.sel = fp || null;
    if (state.sel && cardMap.has(state.sel)) {
      const cur = cardMap.get(state.sel);
      cur.card.classList.add('sel');
      cur.headBtn.setAttribute('aria-expanded', 'true');
      if (!cur.card.querySelector('.iss-b')) {
        cur.card.append(buildExpandedBody(cur.finding));
      }
      if (scrollIntoView) {
        cur.card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      }
    }
    actions.onStepState?.(visibleFps.indexOf(state.sel), visibleFps.length);
  }

  // Pure in-place triage update — zero scroll jump, card stays open
  function updateTriageInPlace(fp, trInfo) {
    if (!D) return;
    D.triage = { ...(D.triage || {}), [fp]: trInfo };
    const status = trInfo?.status || 'open';
    const entry = cardMap.get(fp);
    if (entry) {
      entry.card.classList.toggle('resolved', status === 'resolved');
      entry.card.classList.toggle('dismissed', status === 'dismissed');
      const tm = TRIAGE_META[status];
      entry.triTag.hidden = status === 'open';
      entry.triTag.className = 'badge ' + (tm?.cls || 'muted');
      entry.triTag.textContent = tm?.icon ? `${tm.icon} ${tm.label}` : (tm?.label || '');
      entry.card.querySelectorAll('.tri-pill').forEach(btn => {
        btn.classList.toggle('on', btn.dataset.tri === status);
      });
    }
    // Only re-filter if active triage filter now excludes this item
    if (state.triageF && state.triageF !== status) {
      rebuildList();
    }
  }

  // Filter-safe reveal when clicking a highlight in the PDF:
  // only clears the specific conflicting filter(s) if hidden
  function revealForFinding(fp) {
    if (cardMap.has(fp)) {
      select(fp, true);
      return;
    }
    const target = (D?.findings || []).find(f => f.fingerprint === fp);
    if (!target) return;

    let adjusted = false;
    if (state.sev && target.severity !== state.sev) { state.sev = ''; adjusted = true; }
    if (state.cat && target.category !== state.cat) { state.cat = ''; adjusted = true; }
    if (state.cert && target.certainty !== state.cert) { state.cert = ''; adjusted = true; }
    if (state.onlyCorr && !target.requires_correction) { state.onlyCorr = false; adjusted = true; }
    const trSt = getTriage(target).status || 'open';
    if (state.triageF && trSt !== state.triageF) { state.triageF = ''; adjusted = true; }
    if (state.q.trim()) {
      const kw = state.q.trim().toLowerCase();
      const matchedQ = [target.title, target.evidence, target.location, target.action, target.benign, target.check, target.check_name]
        .some(v => String(v || '').toLowerCase().includes(kw));
      if (!matchedQ) {
        state.q = '';
        searchIn.value = '';
        adjusted = true;
      }
    }

    if (adjusted) {
      renderSummary();
      syncFilterBtnLabel();
      renderActiveFilterChips();
      rebuildList();
      toast('已调整筛选以定位所选问题');
    }
    select(fp, true);
  }

  function step(delta) {
    if (!visibleFps.length) return null;
    const idx = visibleFps.indexOf(state.sel);
    const nextIdx = delta > 0
      ? (idx < 0 ? 0 : Math.min(visibleFps.length - 1, idx + 1))
      : (idx <= 0 ? 0 : idx - 1);
    const fp = visibleFps[nextIdx];
    actions.onSelect(fp, true);
    return fp;
  }

  return {
    el: root,
    update(nextData) {
      D = nextData;
      const all = D?.findings || [];
      if (state.cat && !all.some(f => f.category === state.cat)) state.cat = '';
      if (state.sev && !all.some(f => f.severity === state.sev)) state.sev = '';
      if (state.cert && !all.some(f => f.certainty === state.cert)) state.cert = '';
      renderSummary();
      syncFilterBtnLabel();
      renderActiveFilterChips();
      rebuildList();
    },
    select,
    updateTriageInPlace,
    revealForFinding,
    step,
    focusSearch() { searchIn.focus(); },
    getVisibleFps: () => visibleFps,
    getSelected: () => state.sel,
    destroy() {
      filterPop.destroy();
      sortPop.destroy();
    },
  };
}

// ------------------------------------------------------------------ Calculations Panel
function parseCalcEntry(entry, idx) {
  const s = String(entry || '').trim();
  const isMismatch = /(不符|偏差|错误|矛盾|超出|少计|多计|错加粗|不一致|差异|mismatch|discrepanc|error)/i.test(s);
  const isMatch = !isMismatch && /(一致|相符|通过|无误|吻合|match|verified)/i.test(s);
  const page = extractPageFromLocation(s);
  // Extract crisp identifier before "(" / "（" / "：" / ":", falling back to Table/Figure/Section/Abstract token
  const beforeDelim = s.match(/^([^：:(（\n]{2,32}?)(?=\s*(?:\(|（|[：:]))/);
  const namedRef = s.match(/^(?:(?:Table|Fig\.?|Figure|Section|Sec\.?|Eq\.?|Equation|Algorithm|Appendix|表|图)\s*[A-Za-z0-9.-]+|Abstract|摘要)/i);
  const target = (beforeDelim ? beforeDelim[1] : (namedRef ? namedRef[0] : '')).trim() || `复算 #${idx + 1}`;
  return { raw: s, status: isMismatch ? 'mismatch' : (isMatch ? 'match' : 'neutral'), target, page };
}

export function createCalculationsPanel(actions) {
  let D = null;
  let filter = 'all'; // 'all' | 'mismatch' | 'match'
  const root = h('div.pane', { role: 'tabpanel' });

  function paint() {
    const calcs = D?.calculations || [];
    if (!calcs.length) {
      set(root,
        h('div.note', '本次核查未记录独立的数据复算清单（例如快速体检、仅查参考文献或论文不含数值汇总表）。'),
        h('p.sub.small', { style: 'margin-top:.6rem' }, '在深度审稿模式下，系统会逐表重算均值、比例之和与派生指标，并将结果展示于此。'));
      return;
    }

    const parsed = calcs.map(parseCalcEntry);
    const mismatchN = parsed.filter(x => x.status === 'mismatch').length;
    const matchN = parsed.filter(x => x.status === 'match').length;
    const shown = parsed.filter(x => filter === 'all' || x.status === filter);

    const summaryBar = h('div.row.wrap', { style: 'justify-content:space-between;margin-bottom:.6rem;gap:.45rem' },
      h('div.small.sub',
        `共 ${parsed.length} 项数据复算`,
        mismatchN > 0 ? ` · ${mismatchN} 项发现偏差` : '',
        matchN > 0 ? ` · ${matchN} 项复算一致` : ''),
      (mismatchN > 0 && matchN > 0) && h('div.chips',
        [['all', `全部 ${parsed.length}`], ['mismatch', `仅看偏差 ${mismatchN}`], ['match', `一致 ${matchN}`]].map(([k, zh]) =>
          h('button.chip' + (filter === k ? '.on' : ''), {
            type: 'button',
            onclick: () => { filter = k; paint(); },
          }, zh)))
    );

    set(root,
      summaryBar,
      shown.map((item, idx) => {
        const badge = item.status === 'mismatch'
          ? h('span.badge.bad', '✕ 复算不符')
          : item.status === 'match'
            ? h('span.badge.ok', '✓ 复算一致')
            : h('span.badge.info', `复算 #${idx + 1}`);

        return h('article.calc-card' + (item.status !== 'neutral' ? '.' + item.status : ''),
          h('div.calc-head',
            h('div.row.wrap', { style: 'gap:.4rem' },
              badge,
              h('b.small', item.target)),
            h('div.row', { style: 'gap:.45rem' },
              item.page && h('button.linkbtn.xs', { type: 'button', onclick: () => actions.goPage(item.page) }, `定位 p.${item.page}`),
              h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(item.raw, toast, '已复制复算记录') }, '复制'))),
          h('div.calc-body', linkPagesInline(item.raw, p => actions.goPage(p))));
      })
    );
  }

  return {
    el: root,
    update(nextData) {
      D = nextData;
      paint();
    },
  };
}

// ------------------------------------------------------------------ Coverage & Gaps Panel
export function createCoveragePanel(actions) {
  let D = null;
  const root = h('div.pane', { role: 'tabpanel' });

  const tickIcon = st => ({ ok: '✓', partial: '△', error: '✕', skipped: '–' }[st] || '○');

  const renderCheck = c => {
    const label = CHECK_ZH[c.check] || c.name || c.check;
    return h('div.tick-row',
      h('i.tick-icon.' + (c.status || 'skipped'), tickIcon(c.status)),
      h('div',
        h('div.row.wrap', { style: 'gap:.35rem' },
          h('b', { title: c.check }, label),
          c.required && c.status !== 'ok' && h('span.badge.warn', '关键项未查全')),
        c.note && h('div.sub.xs', { style: 'margin-top:.16rem;line-height:1.5' }, c.note)),
      h('div.faint.xs.num', { style: 'white-space:nowrap;text-align:right' },
        c.finding_count > 0 ? `${c.finding_count} 处发现` : '',
        c.seconds > 0 ? h('div', fmtDuration(c.seconds)) : null)
    );
  };

  const renderRefList = (key, items, badgeCls) => {
    if (!Array.isArray(items) || !items.length) return null;
    const label = CHECK_ZH[key] || key;
    return h('details', { style: 'margin-top:.5rem' },
      h('summary', { style: 'cursor:pointer;font-size:.86rem;font-weight:600' },
        h('span.badge.' + badgeCls, { style: 'margin-right:.4rem' }, String(items.length)),
        label),
      items.map(r => {
        const txt = typeof r === 'string'
          ? r
          : `${r.label || (r.idx != null ? `[${r.idx}]` : '')} ${r.raw || r.title || JSON.stringify(r)}`.trim();
        return h('div.ref-item', txt);
      }));
  };

  function paint() {
    if (!D) return;
    const checks = D.checks || [];
    const bad = checks.filter(c => c.status === 'error' || c.status === 'partial');
    const skipped = checks.filter(c => c.status === 'skipped');
    const ok = checks.filter(c => c.status === 'ok');
    const gapTotal = bad.length + skipped.length;
    const pct = checks.length ? Math.round((ok.length / checks.length) * 100) : 0;

    const citCheck = checks.find(c => c.check === 'citation.verify');
    const citStats = citCheck?.stats || {};
    const hasCitDetail = citCheck && (
      citStats.references != null
      || citStats.sources_down?.length
      || citStats.unverified_refs?.length
      || citStats.unparsed_refs?.length
      || citStats.id_unchecked_refs?.length
    );

    const scoreCard = checks.length > 0 && h('div.cov-score',
      h('div.grow',
        h('div.row', { style: 'gap:.5rem;margin-bottom:.35rem' },
          h('b', `已完成 ${ok.length} / ${checks.length} 项检查`),
          gapTotal > 0
            ? h('span.badge.warn', `${gapTotal} 项未覆盖`)
            : h('span.badge.ok', '全部覆盖')),
        h('div.bar', h('i', { style: `width:${pct}%` }))),
      h('span.faint.small.num', `${pct}%`)
    );

    const citCard = hasCitDetail && h('section.cit-card',
      h('div.row.wrap', { style: 'justify-content:space-between;margin-bottom:.42rem' },
        h('h3', CHECK_ZH['citation.verify'] || '参考文献核验详情'),
        citStats.references != null && h('span.sub.xs.num', `共解析 ${citStats.references} 条`)),
      citStats.verdicts && h('div.chips', { style: 'margin-bottom:.45rem' },
        Object.entries(citStats.verdicts).map(([k, v]) =>
          h('span.badge.muted.num', `${CHECK_ZH[k] || k}: ${v}`))),
      citStats.sources_down?.length > 0 && h('div.note.warn.xs', { style: 'margin-bottom:.45rem' },
        `${CHECK_ZH.sources_down}：${citStats.sources_down.join('、')}（接口限流不代表文献不存在，请人工核对）`),
      renderRefList('unverified_refs', citStats.unverified_refs, 'warn'),
      renderRefList('unparsed_refs', citStats.unparsed_refs, 'warn'),
      renderRefList('id_unchecked_refs', citStats.id_unchecked_refs, 'info')
    );

    set(root,
      scoreCard,
      D.limitations && h('div.note.warn', { style: 'margin-bottom:.7rem' },
        h('b', { style: 'display:block;margin-bottom:.2rem' }, '核查局限与缺失材料'),
        h('div', { style: 'white-space:pre-wrap' }, linkPagesInline(D.limitations, p => actions.goPage(p)))),
      D.fallback && h('div.note.info', { style: 'margin-bottom:.75rem' },
        h('b', { style: 'display:block;margin-bottom:.2rem' }, 'AI 主动补查记录'),
        h('div', { style: 'white-space:pre-wrap' }, linkPagesInline(D.fallback, p => actions.goPage(p)))),
      bad.length > 0 && h('section', { style: 'margin-bottom:.95rem' },
        h('h3', { style: 'margin-bottom:.3rem;color:var(--sev-high)' }, `未查全 / 异常检查 (${bad.length})`),
        bad.map(renderCheck)),
      skipped.length > 0 && h('section', { style: 'margin-bottom:.95rem' },
        h('h3', { style: 'margin-bottom:.3rem;color:var(--sub)' }, `未执行 / 跳过检查 (${skipped.length})`),
        skipped.map(renderCheck)),
      citCard,
      ok.length > 0 && h('details.cov-passed',
        h('summary', `查看全部 ${ok.length} 项已完成检查 ▾`),
        h('div', { style: 'margin-top:.45rem' }, ok.map(renderCheck))),
      h('div.note.small', { style: 'margin-top:.9rem' },
        h('b', { style: 'display:block;margin-bottom:.22rem' }, '单文件核查边界说明'),
        h('ul', { style: 'margin:0;padding-left:1.25em' },
          [
            '本工具仅分析提交的 PDF 原稿，无法直接验证未附上的原始实验日志、训练代码与补充材料。',
            '未执行或未查全的项目绝不视作“通过”，请结合上述缺口清单人工复核。',
            '跨论文查重与微观图像细微拼接建议配合专业查重与图像取证工具使用。',
          ].map(t => h('li', t)))),
      D.log_tail?.length > 0 && h('details.log-details',
        h('summary', h('span.grow', '查看底层执行日志'), h('span.faint.xs', '展开 ▾')),
        h('pre.log-box', Array.isArray(D.log_tail) ? D.log_tail.join('\n') : String(D.log_tail)))
    );
  }

  return {
    el: root,
    update(nextData) {
      D = nextData;
      paint();
    },
  };
}
