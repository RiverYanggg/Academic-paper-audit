// Editorial Review Panels (In-Place State Architecture + Pure-DOM Markdown):
// - buildExportMenu (custom popMenu)
// - openRetryModal (clean mode/engine cards, zero CLI jargon)
// - createFindingsPanel (collapsible 2-line summary w/ Markdown expand, single-row filter bar,
//   canonical severity pills, in-place card expand/collapse & 1-click triage pills)
// - createAuditDetailsPanel + summarizeCalculations + summarizeCoverage:
//   Unified progressive-disclosure「核查明细」panel (Top 2-KPI hero strip,
//   Section 1 需人工补查的盲区, Section 2 数值验算底稿, Section 3 完整检查清单与留档)
import { Env, api, busy, modal, toast } from './api.js';
import {
  CATEGORY_ZH, CERTAINTY_META, CHECK_ZH, MODE_LABEL, SEV_META, SEV_ORDER,
  TRIAGE_META, copyText, extractPageFromLocation, fmtDuration, h,
  humanApiHost, humanHarness, humanMode, popMenu, readinessMeta,
  renderEvidence, renderMarkdown, set, sevLabel, stripDevTokens,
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
  const noteOpenFps = new Set();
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
        [['', '全部'], ['open', '待处理'], ['resolved', '已解决'], ['dismissed', '忽略误报']].map(([k, zh]) =>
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

    const summaryBodyHost = h('div');
    const paintSummaryBody = () => {
      if (!summaryText) {
        set(summaryBodyHost);
        return;
      }
      if (!summaryExpanded) {
        set(summaryBodyHost, h('p.sum-text.clamped', summaryText));
      } else {
        set(summaryBodyHost, h('div.sum-text', renderMarkdown(summaryText, {
          onPage: p => actions.goPage(p),
          autoStructure: true,
          compact: true,
        })));
      }
    };
    paintSummaryBody();

    const toggleBtn = isLong
      ? h('button.linkbtn.xs', {
          type: 'button',
          onclick: () => {
            summaryExpanded = !summaryExpanded;
            paintSummaryBody();
            toggleBtn.textContent = summaryExpanded ? '收起 ▴' : '展开综述 ▾';
          },
        }, summaryExpanded ? '收起 ▴' : '展开综述 ▾')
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

    const rdTone = (D?.job?.counts?.BLOCKER || 0) > 0 ? 'BLOCK'
      : (D?.job?.counts?.HIGH || 0) > 0 ? 'HIGH'
      : 'PASS';
    sumBar.className = `sum-bar ${rdTone}`;
    set(sumBar,
      h('div.sum-head',
        h('span.badge.' + rd.cls, rd.label),
        h('b.small', '核查综述'),
        h('span.faint.xs.num', `共 ${all.length} 条`),
        h('span.grow'),
        toggleBtn),
      summaryBodyHost,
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
    const statedPage = extractPageFromLocation(f.location, f.page);
    const savedNote = tr.note || '';
    const draftNote = triageDrafts.has(fp) ? triageDrafts.get(fp) : savedNote;
    const onPage = p => actions.goPage(p);
    let noteOpen = noteOpenFps.has(fp);

    const saveTriageAction = async (nextStatus, nextNote, btn, closeEditor = false) => {
      await busy(btn, async () => {
        await actions.saveTriage(fp, nextStatus, nextNote);
        triageDrafts.delete(fp);
        if (closeEditor) {
          noteOpenFps.delete(fp);
          noteOpen = false;
          syncNoteUI();
        }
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
          saveTriageAction(curStatus, noteIn.value, saveNoteBtn, true);
        } else if (e.key === 'Escape') {
          e.stopPropagation();
          noteOpenFps.delete(fp);
          noteOpen = false;
          syncNoteUI();
        }
      },
    });
    const saveNoteBtn = h('button.btn.xs', {
      type: 'button',
      onclick: () => {
        const curStatus = getTriage(f).status || 'open';
        saveTriageAction(curStatus, noteIn.value, saveNoteBtn, true);
      },
    }, '保存');

    const noteEditorEl = h('div.tri-note-editor.row', { hidden: !noteOpen, style: 'gap:.38rem' }, noteIn, saveNoteBtn);
    const notePreviewEl = h('div.tri-note-preview', { hidden: noteOpen || !savedNote }, savedNote ? `备注：${savedNote}` : '');
    const noteToggleBtn = h('button.linkbtn.xs', {
      type: 'button',
      dataset: { noteToggle: fp },
      onclick: () => {
        noteOpen = !noteOpen;
        if (noteOpen) noteOpenFps.add(fp);
        else noteOpenFps.delete(fp);
        syncNoteUI();
        if (noteOpen) noteIn.focus();
      },
    }, savedNote ? '编辑备注' : '+ 备注');

    function syncNoteUI() {
      const curNote = getTriage(f).note || '';
      noteEditorEl.hidden = !noteOpen;
      notePreviewEl.hidden = noteOpen || !curNote;
      notePreviewEl.textContent = curNote ? `备注：${curNote}` : '';
      noteToggleBtn.textContent = noteOpen ? '收起备注' : (curNote ? '编辑备注' : '+ 备注');
    }

    // Zone 1: Clean 1-row action bar (max 2 locate chips + 问问 AI + 复制)
    const locButtons = (f.locate || []).length > 0
      ? (f.locate || []).slice(0, 2).map((l, li) =>
          h('button.chip', {
            type: 'button',
            onclick: () => actions.locateAt(f, li),
          }, l.role === 'fig' ? `定位图表 p.${l.page}` : l.role === 'b' ? `对照 p.${l.page}` : `定位 p.${l.page}`))
      : (statedPage
          ? [h('button.chip', { type: 'button', onclick: () => actions.locateAt(f, 0) }, `跳转 p.${statedPage}`)]
          : []);

    // Zone 2: Flat evidence surface (no bulky outer .ev-box) + concise suggestion + single collapsed drawer
    const evEl = renderEvidence(f.evidence, onPage, { foldLong: true });
    evEl.classList.remove('ev-box');
    evEl.classList.add('ev-flat');

    const checkZh = CHECK_ZH[f.check] || f.check_name || '';
    const hasMore = Boolean(f.benign || f.repro || f.location || checkZh);
    const moreDrawer = hasMore && h('details.iss-more',
      h('summary', '查看合理解释与技术来源 ▾'),
      h('div.iss-more-body',
        f.benign && h('div.ev-benign',
          h('b', '可能的合理解释：'),
          renderMarkdown(f.benign, { onPage, compact: true })),
        f.repro && h('div.col', { style: 'gap:.24rem' },
          h('div.row', { style: 'justify-content:space-between' },
            h('span.faint.xs', { style: 'font-weight:600' }, '复现命令 / 脚本'),
            h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(f.repro, toast, '已复制复现代码') }, '复制')),
          h('pre.repro-box', f.repro)),
        (f.location || checkZh) && h('div.faint.xs',
          f.location ? `位置：${f.location}` : '',
          f.location && checkZh ? ' · ' : '',
          checkZh ? `来源：${checkZh}` : ''))
    );

    // Zone 3: Minimal 1-row triage bar with hidden-by-default note input
    const triPills = h('div.tri-pills',
      [['open', '待处理', ''], ['resolved', '✓ 已解决', 'ok'], ['dismissed', '— 忽略误报', 'info']].map(([k, zh, tone]) =>
        h('button.tri-pill' + (tone ? '.' + tone : '') + (trSt === k ? '.on' : ''), {
          type: 'button',
          dataset: { tri: k },
          onclick: e => saveTriageAction(k, noteIn.value, e.target, false),
        }, zh))
    );

    return h('div.iss-b',
      h('div.iss-act-bar',
        locButtons,
        h('span.grow'),
        h('button.btn.soft.xs', { type: 'button', onclick: () => actions.askAbout(f) }, '问问 AI'),
        h('button.btn.quiet.xs', {
          type: 'button',
          onclick: () => copyText(
            `[${sevLabel(f.severity)}] ${f.title}\n位置：${f.location || '—'}\n证据：${f.evidence || '—'}${f.action ? '\n建议：' + f.action : ''}`,
            toast,
            '已复制问题详情'
          ),
        }, '复制')),
      evEl,
      f.action && h('div.ev-action',
        h('div.row', { style: 'justify-content:space-between;margin-bottom:.14rem' },
          h('b', { style: 'margin:0' }, '修改建议'),
          h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(f.action, toast, '已复制修改建议') }, '复制')),
        renderMarkdown(f.action, { onPage, compact: true })),
      moreDrawer,
      h('div.tri-row',
        h('div.row.wrap', { style: 'justify-content:space-between;gap:.4rem' },
          triPills,
          noteToggleBtn),
        notePreviewEl,
        noteEditorEl)
    );
  }

  function buildCard(f) {
    const fp = f.fingerprint;
    const tr = getTriage(f);
    const trSt = tr.status || 'open';
    const sm = SEV_META[f.severity] || { label: sevLabel(f.severity), cls: f.severity || 'INFO' };
    const catZh = f.category ? (CATEGORY_ZH[f.category] || f.category) : '';
    const locPages = [...new Set((f.locate || []).map(l => l.page))];
    const statedPage = extractPageFromLocation(f.location, f.page);
    const pageLabel = locPages.length ? `p.${locPages[0]}` : (statedPage ? `p.${statedPage}` : '全文');

    // Collapsed Line 2: clean category + optional 必改 (drop repetitive 已证实; show certainty only if 待核实)
    const metaTokens = [];
    if (catZh) metaTokens.push(catZh);
    if (f.certainty === 'uncertain') metaTokens.push('待核实');

    const triBadgeCls = trSt === 'resolved' ? 'badge badge-resolved' : trSt === 'dismissed' ? 'badge badge-dismissed' : 'badge muted';
    const triTag = h('span', {
      class: triBadgeCls,
      hidden: trSt === 'open',
    }, trSt === 'resolved' ? '✓ 已解决' : trSt === 'dismissed' ? '— 忽略误报' : '');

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
        (metaTokens.length > 0 || f.requires_correction) && h('div.iss-sub',
          metaTokens.length > 0 && h('span', metaTokens.join(' · ')),
          f.requires_correction && h('span', { style: 'color:var(--sev-blocker);font-weight:600' }, metaTokens.length ? '· 必改' : '必改'))),
      h('div.iss-right', triTag, h('span.iss-page', pageLabel))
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
      set(listEl, h('div.note.ok', '本次核查未检出需要关注的问题。未报问题不代表零风险，请查看「核查明细」确认检查范围与核查盲区。'));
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

  // Pure in-place triage update — instant unmistakable color transition, zero scroll jump
  function updateTriageInPlace(fp, trInfo) {
    if (!D) return;
    D.triage = { ...(D.triage || {}), [fp]: trInfo };
    const status = trInfo?.status || 'open';
    const note = trInfo?.note || '';
    const entry = cardMap.get(fp);
    if (entry) {
      entry.card.classList.toggle('resolved', status === 'resolved');
      entry.card.classList.toggle('dismissed', status === 'dismissed');
      entry.triTag.hidden = status === 'open';
      entry.triTag.className = status === 'resolved'
        ? 'badge badge-resolved'
        : status === 'dismissed'
          ? 'badge badge-dismissed'
          : 'badge muted';
      entry.triTag.textContent = status === 'resolved' ? '✓ 已解决' : status === 'dismissed' ? '— 忽略误报' : '';
      entry.card.querySelectorAll('.tri-pill').forEach(btn => {
        btn.classList.toggle('on', btn.dataset.tri === status);
      });
      const previewEl = entry.card.querySelector('.tri-note-preview');
      const editorEl = entry.card.querySelector('.tri-note-editor');
      const toggleBtn = entry.card.querySelector(`[data-note-toggle="${fp}"]`);
      const isEditorOpen = editorEl && !editorEl.hidden;
      if (previewEl) {
        previewEl.hidden = isEditorOpen || !note;
        previewEl.textContent = note ? `备注：${note}` : '';
      }
      if (toggleBtn && !isEditorOpen) {
        toggleBtn.textContent = note ? '编辑备注' : '+ 备注';
      }
    }
    if (state.triageF && state.triageF !== status) {
      rebuildList();
    }
  }

  function setCategoryFilter(cat) {
    const all = D?.findings || [];
    const hasCat = all.some(f => f.category === cat);
    state.sev = '';
    state.cert = '';
    state.onlyCorr = false;
    state.triageF = '';
    state.q = '';
    searchIn.value = '';
    state.cat = hasCat ? cat : '';
    renderSummary();
    syncFilterBtnLabel();
    renderActiveFilterChips();
    rebuildList();
    root.scrollTop = 0;
    return hasCat;
  }

  // Filter-safe reveal when clicking a highlight in the PDF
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
    setCategoryFilter,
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

// ------------------------------------------------------------------ Action-First Calculations Engine
const CALC_ACTION_HINTS = {
  curve: '核查作图脚本与原始训练日志，确认未误用仿真/占位数据，必要时使用真实实验日志重绘图表。',
  bold: '核对该列真实最优数值，修正错误的加粗标注，并同步复查正文“全面超越”类结论表述。',
  sum: '核查比例归一化与原始分组计数，确保互斥分布求和为 100%（或在表注说明非互斥口径）。',
  mean: '回查表格汇总脚本，修正表中均值，并同步更新摘要、正文及结论中的交叉引用数值。',
  ratio: '核对正文声称的加速比/变化倍率与实测数据口径，修正夸大或计算不一致的表述。',
  symbol: '统一符号表与正文/附录的记号定义，补齐未定义符号说明，避免同一符号多义复用。',
  formula: '补全公式/定理成立的边界前提条件，并复核边界取值下的推导严谨性。',
  numeric: '对照原始实验日志与制表脚本复核该项数值，并同步检查正文及图表中的引用。',
};

function extractCalcDiff(raw, kind) {
  const pills = [];
  if (kind === 'curve') {
    const seedM = raw.match(/np\.random\.seed\(\s*\d+\s*\)/i);
    if (seedM) pills.push({ label: '命中伪随机种子', val: seedM[0], delta: true });
    const rM = raw.match(/(?:Pearson\s*)?r\s*=\s*([+-]?0\.999\d*|[+-]?1\.0+)/i);
    if (rM) pills.push({ label: '二阶差分相关性', val: `r = ${rM[1]}`, delta: true });
    return pills;
  }

  // Isolate the specific anomalous clause (when semicolon-separated passing rows precede the failing row)
  const clauses = raw.split(/[；;]/).map(x => x.trim()).filter(Boolean);
  const focus = clauses.find(c => /(?:不符|不一致|错误加粗|错加粗|偏差\s*[+-]?\d|delta\s*=|矛盾|误算)/i.test(c)) || raw;

  if (kind === 'bold') {
    const boldM = focus.match(/(?:错误加粗|错加粗)\s*[^=，。；)]*?=\s*([+-]?\d+(?:\.\d+)?)/i);
    const bestM = focus.match(/max\s*=\s*([+-]?\d+(?:\.\d+)?)/i);
    const deltaM = focus.match(/(?:delta\s*=|偏差)\s*(?:[^=，。；)）]*=\s*)?([+-]?\d+(?:\.\d+)?)/i);
    if (boldM) pills.push({ label: '错误加粗', val: boldM[1], delta: false });
    if (bestM) pills.push({ label: '实算最优', val: bestM[1], delta: false });
    if (deltaM) pills.push({ label: '偏差', val: deltaM[1], delta: true });
    return pills;
  }

  const printM = focus.match(/(?:文中印为|印为|印)\s*([+-]?\d+(?:\.\d+)?(?:%|x|倍)?)/i);
  const printMutual = !printM && /印互斥分布/.test(focus);
  const calcM = focus.match(/(?:mean|sum|ratio)\([^)]*\)\s*=\s*(?:[^=，。；(（]*=\s*)?([+-]?\d+(?:\.\d+)?(?:%|x)?)/i)
    || focus.match(/实算\s*(?:max=)?([+-]?\d+(?:\.\d+)?(?:%|x)?)/i);
  const deltaM = focus.match(/(?:偏差|delta\s*=)\s*(?:[^=，。；)）]*=\s*)?([+-]?\d+(?:\.\d+)?(?:%|x)?)/i);

  if (printM) pills.push({ label: '原文印值', val: printM[1], delta: false });
  else if (printMutual) pills.push({ label: '原文口径', val: '互斥分布 (100%)', delta: false });
  if (calcM) pills.push({ label: '独立复算', val: calcM[1], delta: false });
  if (deltaM) pills.push({ label: '偏差', val: deltaM[1], delta: true });
  return pills;
}

function classifyCalculation(entry, idx) {
  // 1. Structured LLM output (preferred): trust explicit status without fragile regex guessing
  if (entry && typeof entry === 'object') {
    const rawSt = String(entry.status || 'consistent').trim().toLowerCase();
    const status = rawSt === 'mismatch' ? 'anomaly'
      : rawSt === 'uncertain' ? 'uncertain'
      : 'pass';
    const detail = String(entry.detail || entry.formula || entry.text || '').trim();
    const page = Number(entry.page) > 0 ? Number(entry.page) : extractPageFromLocation(detail);
    const target = String(entry.target || '').trim() || `复算 #${idx + 1}`;
    const kind = String(entry.kind || 'numeric').trim();
    const diffPills = [];
    if (entry.printed) diffPills.push({ label: '原文印值', val: String(entry.printed), delta: false });
    if (entry.computed) diffPills.push({ label: '独立复算', val: String(entry.computed), delta: false });
    if (entry.diff) diffPills.push({ label: '偏差', val: String(entry.diff), delta: true });
    if (!diffPills.length && status === 'anomaly') {
      diffPills.push(...extractCalcDiff(detail, kind));
    }
    const defaultHint = status === 'uncertain'
      ? '请结合原始实验数据或补充材料进一步核实该项口径与精度。'
      : (status === 'anomaly' ? (CALC_ACTION_HINTS[kind] || CALC_ACTION_HINTS.numeric) : '');
    return {
      raw: detail || target,
      target,
      page,
      status,
      kind: status === 'pass' ? 'pass' : kind,
      diffPills,
      actionHint: String(entry.action || '').trim() || defaultHint,
      structured: true,
    };
  }

  // 2. Legacy plain-string fallback (backwards compatibility with older reports)
  const raw = String(entry || '').trim();
  const page = extractPageFromLocation(raw);

  // Extract crisp identifier before "(" / "（" / "：" / ":"
  const beforeDelim = raw.match(/^([^：:(（\n]{2,32}?)(?=\s*(?:\(|（|[：:]))/);
  const namedRef = raw.match(/^(?:(?:Table|Fig\.?|Figure|Section|Sec\.?|Eq\.?|Equation|Algorithm|Appendix|表|图)\s*[A-Za-z0-9.-]+|Abstract|摘要)/i);
  const target = (beforeDelim ? beforeDelim[1] : (namedRef ? namedRef[0] : '')).trim() || `复算 #${idx + 1}`;

  // Curve fabrication / shared-noise signatures (even if trailing text says "与 signals.json 一致")
  if (/np\.random\.seed|伪随机|共享噪声|克隆曲线|(?:Pearson\s*)?r\s*=\s*[+-]?0\.999/i.test(raw)) {
    return {
      raw,
      target,
      page,
      status: 'anomaly',
      kind: 'curve',
      diffPills: extractCalcDiff(raw, 'curve'),
      actionHint: CALC_ACTION_HINTS.curve,
    };
  }

  // Scrub benign rounding, negations, and neutral verification phrases before anomaly detection
  const scrubbed = raw
    .replace(/[（(][^（）()]*?(?:(?:在|满足|落于|属于)[^（）()]*?(?:舍入|精度)?(?:误差|容差)[^（）()]*?(?:内|一致)|computed before rounding)[^（）()]*?[）)]/gi, '')
    .replace(/(?:在|满足|落于|属于)[^，。；]*?(?:舍入|精度)?(?:误差|容差)[^，。；]*?(?:内|一致)/g, '')
    .replace(/跨表差值核验|差值核验|差值复算|差值绝对值|对应差值|无(?:不符|不一致|误差|偏差|错误|矛盾)|并无(?:不符|不一致|矛盾|错误)|未发现[^，。；]*?(?:不符|不一致|矛盾|异常|错误)|不构成[^，。；]*?(?:不符|矛盾|错误)|computed before rounding|与\s*signals\.json[^）)]*一致/gi, '');

  const hasExplicitMismatch = /(?:不符|不一致|错误加粗|错加粗|误算|矛盾|少计|多计|超出|伪造|偏差\s*[+-]?\d|delta\s*=\s*-?\d|遗漏[^，。；]{0,16}前提|而非有效|全文无定义|实际记为|mismatch|discrepanc)/i.test(scrubbed);

  if (hasExplicitMismatch) {
    let kind = 'numeric';
    if (/加粗/.test(raw)) kind = 'bold';
    else if (/加速比|ratio|倍率|降幅/i.test(raw)) kind = 'ratio';
    else if (/求和|互斥|分布|总和|sum\(/i.test(raw)) kind = 'sum';
    else if (/均值|平均|mean\(/i.test(raw)) kind = 'mean';
    else if (/符号|记为|无定义/.test(raw)) kind = 'symbol';
    else if (/式\s*\(|公式|前提|下界/.test(raw)) kind = 'formula';

    return {
      raw,
      target,
      page,
      status: 'anomaly',
      kind,
      diffPills: extractCalcDiff(raw, kind),
      actionHint: CALC_ACTION_HINTS[kind] || CALC_ACTION_HINTS.numeric,
    };
  }

  if (/(?:存疑|无法(?:复算|核验|确证)|缺少原始|精度不足)/i.test(scrubbed)) {
    return {
      raw,
      target,
      page,
      status: 'uncertain',
      kind: 'numeric',
      diffPills: [],
      actionHint: '请结合原始实验数据或补充材料进一步核实该项口径与精度。',
    };
  }

  return {
    raw,
    target,
    page,
    status: 'pass',
    kind: 'pass',
    diffPills: [],
    actionHint: '',
  };
}

export function summarizeCalculations(calcs) {
  const list = Array.isArray(calcs) ? calcs : [];
  const items = list.map(classifyCalculation);
  const anomalies = items.filter(x => x.status === 'anomaly');
  const uncertains = items.filter(x => x.status === 'uncertain');
  const passed = items.filter(x => x.status === 'pass');
  return { total: items.length, items, anomalies, uncertains, passed };
}

// ------------------------------------------------------------------ Coverage Summary Engine
const RETIRED_CHECKS = new Set(['figure.gallery', 'text.overlap']);

const CHECK_GROUPS = [
  ['参考文献', c => c.startsWith('citation.')],
  ['表格与统计', c => c.startsWith('numeric.')],
  ['图表与曲线', c => c.startsWith('randomness.') || c.startsWith('figure.')],
  ['正文与逻辑', c => c.startsWith('text.') || c.startsWith('logic.')],
];

function buildGapGuidance(check) {
  const id = check.check || '';
  const note = stripDevTokens(check.note || '');
  if (id === 'citation.verify' || id === 'citation.retracted') {
    if (/离线/.test(note)) {
      return {
        title: '离线模式下未执行参考文献联网核验',
        detail: note || '本次以离线模式运行，未向外部学术数据库核对参考文献真实性。',
        action: '建议开启「联网参考文献核验」重新核查，或人工抽查关键引文的作者、年份与 arXiv/DOI 编号。',
        cta: 'retry',
      };
    }
    if (/粘连|切开|切分|未能解析/.test(note)) {
      return {
        title: '部分参考文献版式粘连，未能完全自动切分',
        detail: note,
        action: '提交前请手动核对参考文献页粘连条目，或导出规范 .bib 文件对照作者与年份。',
        cta: 'ai',
      };
    }
    return {
      title: `${CHECK_ZH[id] || check.name || '参考文献核验'}未完全覆盖`,
      detail: note || '部分文献因接口限流或格式异常未能完成自动查证。',
      action: '请核对下方未匹配条目，或稍后开启联网模式重跑。',
      cta: 'ai',
    };
  }
  return {
    title: `${CHECK_ZH[id] || check.name || '核查项'}未完全覆盖`,
    detail: note || '该项检查仅部分完成或执行受限。',
    action: '请结合论文原稿与原始实验材料进行人工复核。',
    cta: 'ai',
  };
}

export function summarizeCoverage(D) {
  const checks = (D?.checks || []).filter(c => !RETIRED_CHECKS.has(c?.check));
  const okChecks = checks.filter(c => c.status === 'ok');
  const rawActionable = checks.filter(c => c.status !== 'ok');

  const citCheck = checks.find(c => c.check === 'citation.verify');
  const citStats = citCheck?.stats || {};
  const citUnresolved = (citStats.unverified_refs?.length || 0)
    + (citStats.unparsed_refs?.length || 0)
    + (citStats.id_unchecked_refs?.length || 0);

  // Deduplicate identical notes (e.g. citation.retracted duplicating citation.verify's glued-ref warning,
  // or logic.agent.note duplicating D.limitations)
  const limClean = stripDevTokens(D?.limitations || '');
  const gapCards = [];
  const seenNotes = new Set();

  for (const c of rawActionable) {
    const cleanNote = stripDevTokens(c.note || '');
    if (c.check === 'logic.agent' && limClean && cleanNote && limClean.slice(0, 60) === cleanNote.slice(0, 60)) {
      continue;
    }
    if (cleanNote && seenNotes.has(cleanNote)) continue;
    if (cleanNote) seenNotes.add(cleanNote);
    gapCards.push({ id: c.check, ...buildGapGuidance(c) });
  }

  if (limClean) {
    gapCards.push({
      id: 'limitations',
      title: '需您自行核对的材料边界与局限',
      detail: limClean,
      action: '以上内容超出单份 PDF 文件可见范围，投稿前请对照原始训练日志、源码与补充材料逐项确认。',
      cta: 'ai',
    });
  }

  // Actionable badge count for the「核查明细」tab:
  // counts ONLY required non-ok checks (deduped) + unresolved citation gaps.
  const requiredNonOk = [];
  const reqNotes = new Set();
  for (const c of rawActionable) {
    if (!c.required) continue;
    const cn = stripDevTokens(c.note || '');
    if (cn && reqNotes.has(cn)) continue;
    if (cn) reqNotes.add(cn);
    requiredNonOk.push(c);
  }
  const actionableCount = requiredNonOk.length + (requiredNonOk.some(c => c.check === 'citation.verify') ? 0 : (citUnresolved > 0 ? 1 : 0));

  return {
    totalChecks: checks.length,
    okChecks,
    gapCards,
    actionableCount,
    citCheck,
    citStats,
    fallbackText: stripDevTokens(D?.fallback || ''),
  };
}

function formatSourceDownName(entry) {
  const s = String(entry || '').trim();
  if (!s) return '';
  if (/[\u4e00-\u9fa5]/.test(s)) return s;
  return humanApiHost(s);
}

// ------------------------------------------------------------------ Unified「核查明细」Panel (Plan B)
export function createAuditDetailsPanel(actions) {
  let D = null;
  const root = h('div.pane.det-root', { role: 'tabpanel' });

  const renderRefList = (key, items, badgeCls) => {
    if (!Array.isArray(items) || !items.length) return null;
    const label = CHECK_ZH[key] || key;
    return h('details', { style: 'margin-top:.45rem' },
      h('summary', { style: 'cursor:pointer;font-size:.84rem;font-weight:600' },
        h('span.badge.' + badgeCls, { style: 'margin-right:.38rem' }, String(items.length)),
        label),
      items.map(r => {
        const txt = typeof r === 'string'
          ? r
          : `${r.label || (r.idx != null ? `[${r.idx}]` : '')} ${r.raw || r.title || JSON.stringify(r)}`.trim();
        return h('div.ref-item', txt);
      }));
  };

  const renderPassedCalcRows = (items, onPage) =>
    items.map(item => {
      const cleanRaw = stripDevTokens(item.raw);
      const preview = cleanRaw.replace(/^[^：:(（\n]{2,32}(?:\s*[（(][^）)]*[）)])?\s*[：:]?\s*/, '').slice(0, 64);
      return h('details.calc-pass-row',
        h('summary',
          h('span.calc-target', { style: 'font-size:.85rem;white-space:nowrap' }, item.target),
          h('span.calc-pass-preview', preview + (cleanRaw.length > 64 ? '…' : '')),
          item.page && h('button.linkbtn.xs', {
            type: 'button',
            onclick: e => { e.preventDefault(); e.stopPropagation(); onPage(item.page); },
          }, `p.${item.page}`)),
        h('div.calc-pass-body',
          renderMarkdown(cleanRaw, { onPage, autoStructure: true, compact: true }),
          h('div.row', { style: 'justify-content:flex-end;margin-top:.38rem' },
            h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(item.raw, toast, '已复制验算记录') }, '复制算式'))));
    });

  function paint() {
    if (!D) return;
    const cov = summarizeCoverage(D);
    const calcSum = summarizeCalculations(D.calculations || []);
    const onPage = p => actions.goPage(p);
    const hasGaps = cov.actionableCount > 0;
    const attentionCalcs = [...calcSum.anomalies, ...calcSum.uncertains];

    // ------------------------------------------------------------ Top Executive Strip (.det-hero)
    const scopeTile = h('div.det-kpi',
      h('div.det-kpi-label', '检查范围'),
      h('div.det-kpi-val.num',
        h('span', `已查 ${cov.okChecks.length}/${cov.totalChecks} 项`),
        hasGaps
          ? h('span.badge.warn', `${cov.actionableCount} 项需人工补查`)
          : h('span.badge.ok', '已完整覆盖 ✓'))
    );

    const calcPill = calcSum.anomalies.length > 0
      ? h('span.badge.bad', `${calcSum.anomalies.length} 项不符`)
      : calcSum.uncertains.length > 0
        ? h('span.badge.warn', `${calcSum.uncertains.length} 项存疑`)
        : calcSum.total > 0
          ? h('span.badge.ok', '全部一致 ✓')
          : h('span.badge.muted', '无需重算');

    const calcTile = h('div.det-kpi',
      h('div.det-kpi-label', '数值验算'),
      h('div.det-kpi-val.num',
        h('span', calcSum.total > 0 ? `重算 ${calcSum.total} 项` : '无汇总表'),
        calcPill)
    );

    const heroEl = h('section.det-hero',
      h('div.det-kpis', scopeTile, calcTile),
      h('p.det-guide', hasGaps
        ? '异常均已汇总至「问题清单」，此处优先列出需人工补查的盲区与验算底稿。'
        : '异常均已汇总至「问题清单」，此处留存检查盲区、验算底稿与留档清单。')
    );

    // ------------------------------------------------------------ Section 1: 需人工补查的盲区 / 材料边界
    const checkGaps = cov.gapCards.filter(g => g.id !== 'limitations');
    const limitCard = cov.gapCards.find(g => g.id === 'limitations');
    const showSec1 = checkGaps.length > 0 || Boolean(limitCard) || Boolean(cov.fallbackText);
    const limitPointCount = limitCard
      ? Math.max(1, (limitCard.detail.match(/(?:^|\n|[；;])\s*\d+[.、)）]/g) || []).length || limitCard.detail.split('\n').filter(Boolean).length)
      : 0;

    const sec1 = showSec1 && h('section.det-sec',
      h('div.det-sec-head',
        h('h3.det-sec-title', checkGaps.length > 0 ? '需人工补查的盲区' : '材料边界与补查说明'),
        checkGaps.length > 0 && h('span.det-sec-meta', `${checkGaps.length} 项`)),
      checkGaps.map(g => {
        const aiPrompt = `请针对核查盲区「${g.title}」给我一份可操作的人工自查清单，说明投稿前应优先核对哪些具体内容：\n\n${g.detail.slice(0, 320)}`;
        return h('article.cov-gap-card',
          h('div.cov-gap-head',
            h('b', g.title),
            g.cta === 'retry'
              ? h('button.btn.soft.xs', { type: 'button', onclick: () => actions.openRetry?.() }, '开启联网重跑')
              : h('button.btn.soft.xs', { type: 'button', onclick: () => actions.askWithPrompt?.(aiPrompt) }, '问问 AI')),
          renderMarkdown(g.detail, { onPage, autoStructure: true, compact: true }),
          h('div.cov-gap-action',
            h('b', '建议：'),
            h('span', g.action))
        );
      }),
      limitCard && h('details.cov-limit-card',
        h('summary',
          h('div.cov-limit-head',
            h('b', `材料边界与核查局限（${limitPointCount} 条说明）`),
            h('div.row', { style: 'gap:.45rem;flex:none' },
              h('button.btn.soft.xs', {
                type: 'button',
                onclick: e => {
                  e.preventDefault();
                  e.stopPropagation();
                  actions.askWithPrompt?.(`请结合这份论文的材料边界与核查局限，帮我整理一份投稿前人工自查清单：\n\n${limitCard.detail.slice(0, 320)}`);
                },
              }, '问问 AI'),
              h('span.faint.xs', '展开详情 ▾'))),
          h('div.cov-limit-preview', '缺少原始日志、代码或补充材料等外部数据，投稿前请自行核对')),
        h('div.cov-limit-body',
          renderMarkdown(limitCard.detail, { onPage, autoStructure: true, compact: true }))),
      cov.fallbackText && h('details.cov-fallback',
        h('summary', '✓ AI 已主动补查部分盲区 — 点击展开 ▾'),
        h('div.cov-fallback-body',
          renderMarkdown(cov.fallbackText, { onPage, autoStructure: true, compact: true })))
    );

    // ------------------------------------------------------------ Section 2: 数值验算底稿
    let calcContent;
    if (attentionCalcs.length > 0) {
      const noteText = calcSum.anomalies.length > 0
        ? `以下 ${calcSum.anomalies.length} 项与原文不符${calcSum.uncertains.length ? `（另有 ${calcSum.uncertains.length} 项存疑）` : ''}（已同步列入「问题清单」）`
        : `以下 ${calcSum.uncertains.length} 项因缺少原始数据或精度不足而存疑`;
      calcContent = [
        h('p.det-sec-note', noteText),
        attentionCalcs.map(item => {
          const isUncertain = item.status === 'uncertain';
          const cleanRaw = stripDevTokens(item.raw);
          const collapseTrace = item.diffPills.length > 0 && cleanRaw.length > 100;
          const prompt = `请针对「${item.target}${item.page ? ` (p.${item.page})` : ''}」的数值验算${isUncertain ? '存疑' : '不符'}进一步核实：原文印值与独立验算偏差的具体原因是什么？我应该如何修正或补充说明？\n\n验算记录：${cleanRaw.slice(0, 360)}`;
          return h('article.calc-card.' + (isUncertain ? 'uncertain' : 'anomaly'),
            h('div.calc-head',
              h('div.row.wrap', { style: 'gap:.4rem' },
                h('span.calc-status.' + (isUncertain ? 'warn' : 'bad'), isUncertain ? '? 验算存疑' : '✕ 验算不符'),
                h('span.calc-target', item.target)),
              h('div.row', { style: 'gap:.42rem' },
                item.page && h('button.linkbtn.xs', { type: 'button', onclick: () => onPage(item.page) }, `定位 p.${item.page}`),
                h('button.btn.soft.xs', { type: 'button', onclick: () => actions.askWithPrompt?.(prompt) }, '问问 AI'),
                !collapseTrace && h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(item.raw, toast, '已复制验算记录') }, '复制'))),
            item.diffPills.length > 0 && h('div.calc-diff-strip',
              item.diffPills.map((p, pIdx) => [
                pIdx > 0 && !p.delta && h('span.calc-diff-arrow', '→'),
                h('span.calc-diff-item' + (p.delta ? '.delta' : ''),
                  h('span', p.label),
                  h('b', p.val)),
              ])),
            item.actionHint && h('div.calc-action-line',
              h('b', '建议：'),
              h('span', item.actionHint)),
            collapseTrace
              ? h('details.calc-trace',
                  h('summary', '查看完整验算过程 ▾'),
                  h('div.calc-trace-body',
                    renderMarkdown(cleanRaw, { onPage, autoStructure: true, compact: true }),
                    h('div.row', { style: 'justify-content:flex-end;margin-top:.32rem' },
                      h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(item.raw, toast, '已复制验算记录') }, '复制算式'))))
              : h('div.calc-body', renderMarkdown(cleanRaw, { onPage, autoStructure: true, compact: true }))
          );
        }),
        calcSum.passed.length > 0 && h('details.calc-passed-group',
          h('summary',
            h('span', `✓ 其余 ${calcSum.passed.length} 项数值验算均与原文一致 — 点击查看验算过程`),
            h('span.faint.xs', '展开 ▾')),
          renderPassedCalcRows(calcSum.passed, onPage)),
      ];
    } else if (calcSum.total > 0) {
      // Single calm collapsed line when all calculations pass
      calcContent = h('details.calc-passed-group', { style: 'margin-top:0' },
        h('summary',
          h('span', `✓ 全部 ${calcSum.total} 项数值验算均与原文一致 — 点击查看验算过程`),
          h('span.faint.xs', '展开 ▾')),
        renderPassedCalcRows(calcSum.passed, onPage));
    } else {
      calcContent = h('p.det-sec-note', '本论文未涉及需独立重算的汇总表格或派生数值。');
    }

    const sec2Meta = calcSum.anomalies.length > 0
      ? `${calcSum.anomalies.length} 项不符`
      : calcSum.uncertains.length > 0
        ? `${calcSum.uncertains.length} 项存疑`
        : calcSum.total > 0
          ? `${calcSum.total} 项一致`
          : '';

    const sec2 = h('section.det-sec',
      h('div.det-sec-head',
        h('h3.det-sec-title', '数值验算底稿'),
        sec2Meta && h('span.det-sec-meta', sec2Meta)),
      calcContent
    );

    // ------------------------------------------------------------ Section 3: 完整检查清单与留档
    const cs = cov.citStats;
    const hasCit = cov.citCheck && (cs.references != null || cs.verdicts || cs.sources_down?.length);
    let citStrip = null;
    if (hasCit) {
      const verdicts = cs.verdicts || {};
      const okCount = (verdicts.ok || 0) + (verdicts.web || 0);
      const anomalyCount = Object.entries(verdicts)
        .filter(([k]) => !['ok', 'web'].includes(k))
        .reduce((acc, [, v]) => acc + Number(v || 0), 0);
      const downHuman = (cs.sources_down || []).map(formatSourceDownName).filter(Boolean);
      const hasCitFindings = (D.findings || []).some(f => f.category === 'citation');

      citStrip = h('div.cov-cit-strip', { style: 'margin-bottom:0' },
        h('div.cov-cit-row',
          h('div.row.wrap', { style: 'gap:.38rem' },
            h('b', `参考文献联网核验${cs.references != null ? `（${cs.references} 条）` : ''}`),
            okCount > 0 && h('span.badge.ok.num', `已核实 ${okCount}`),
            anomalyCount > 0 && h('span.badge.warn.num', `需关注 ${anomalyCount}`)),
          (hasCitFindings || anomalyCount > 0) && h('button.linkbtn.xs', {
            type: 'button',
            onclick: () => actions.jumpToCitationIssues?.(),
          }, '去问题清单看文献问题 →')),
        downHuman.length > 0 && h('p.faint.xs',
          `部分外部库本次未响应或未配置：${downHuman.join('、')}（未命中不代表文献不存在）。`),
        renderRefList('unverified_refs', cs.unverified_refs, 'warn'),
        renderRefList('unparsed_refs', cs.unparsed_refs, 'warn'),
        renderRefList('id_unchecked_refs', cs.id_unchecked_refs, 'info')
      );
    }

    const passedGroups = CHECK_GROUPS.map(([groupTitle, matchFn]) => {
      const items = cov.okChecks.filter(c => matchFn(c.check || ''));
      return items.length ? { groupTitle, items } : null;
    }).filter(Boolean);
    const matchedIds = new Set(passedGroups.flatMap(g => g.items.map(c => c.check)));
    const otherOk = cov.okChecks.filter(c => !matchedIds.has(c.check));
    if (otherOk.length) passedGroups.push({ groupTitle: '其他核查', items: otherOk });

    const passedEl = cov.okChecks.length > 0 && h('details.cov-passed',
      h('summary', `✓ 已自动完成的检查项（${cov.okChecks.length} 项）▾`),
      h('div.col', { style: 'gap:.55rem;margin-top:.5rem' },
        passedGroups.map(g =>
          h('div.cov-group',
            h('div.cov-group-title', `${g.groupTitle} (${g.items.length})`),
            g.items.map(c => {
              const label = CHECK_ZH[c.check] || c.name || '已完成检查项';
              const cleanNote = stripDevTokens(c.note || '');
              return h('div.tick-row',
                h('i.tick-icon.ok', '✓'),
                h('div',
                  h('span', label),
                  cleanNote && h('div.sub.xs', { style: 'margin-top:.12rem' }, cleanNote)),
                h('div.faint.xs.num', { style: 'white-space:nowrap;text-align:right' },
                  c.finding_count > 0 ? `${c.finding_count} 处发现` : '',
                  c.seconds > 0 ? h('div', fmtDuration(c.seconds)) : null));
            }))))
    );

    const logEl = D.log_tail?.length > 0 && h('details.log-details',
      h('summary', h('span.grow', '查看底层执行日志'), h('span.faint.xs', '展开 ▾')),
      h('pre.log-box', Array.isArray(D.log_tail) ? D.log_tail.join('\n') : String(D.log_tail)));

    const sec3 = h('section.det-sec',
      h('div.det-sec-head',
        h('h3.det-sec-title', '完整检查清单与留档'),
        cov.totalChecks > 0 && h('span.det-sec-meta', `共 ${cov.totalChecks} 项`)),
      citStrip,
      passedEl,
      logEl
    );

    set(root, heroEl, sec1, sec2, sec3);
  }

  return {
    el: root,
    update(nextData) {
      D = nextData;
      paint();
    },
  };
}
