// Report Tab Panels: Findings (filter/search/evidence/triage), Calculations, Coverage & Gaps,
// plus Retry-with-Harness modal & Export dropdown menu.
import { Env, api, busy, modal, toast } from './api.js';
import {
  CATEGORY_ZH, CERTAINTY_META, HARNESS_LABEL, MODE_LABEL, SEV_META, SEV_ORDER,
  TRIAGE_META, copyText, extractPageFromLocation, fmtDuration, h, linkPagesInline, renderEvidence, set,
} from './dom.js';

export function buildExportMenu(jobId) {
  const pop = h('div.menu-pop', { hidden: true, role: 'menu' });
  const btn = h('button.btn.sm', {
    type: 'button',
    'aria-haspopup': 'menu',
    'aria-expanded': 'false',
    onclick: e => {
      e.stopPropagation();
      const open = pop.hidden;
      pop.hidden = !open;
      btn.setAttribute('aria-expanded', String(open));
    },
  }, '导出报告 ▾');

  const close = () => { pop.hidden = true; btn.setAttribute('aria-expanded', 'false'); };
  const enc = encodeURIComponent(jobId);

  pop.append(
    h('a.menu-item', { href: `/api/jobs/${enc}/export?format=md`, download: '', onclick: close }, h('span', 'Markdown (.md)'), h('span.faint.xs', '文本')),
    h('a.menu-item', { href: `/api/jobs/${enc}/export?format=json`, download: '', onclick: close }, h('span', '结构化 JSON (.json)'), h('span.faint.xs', '机读')),
    h('a.menu-item', { href: `/api/jobs/${enc}/export?format=html`, download: '', onclick: close }, h('span', '离线网页 (.html)'), h('span.faint.xs', '单文件')),
    h('a.menu-item', { href: `#/jobs/${enc}/print`, onclick: close }, h('span', '打印 / 存为 PDF'), h('span.faint.xs', '排版页')),
    h('a.menu-item', { href: `/api/jobs/${enc}/paper.pdf`, download: '', onclick: close }, h('span', '下载原始 PDF'), h('span.faint.xs', 'PDF'))
  );

  const onDoc = e => { if (!pop.hidden && !wrap.contains(e.target)) close(); };
  document.addEventListener('click', onDoc);
  const wrap = h('div.menu-wrap', btn, pop);
  wrap._cleanup = () => document.removeEventListener('click', onDoc);
  return wrap;
}

export function openRetryModal(job, onSubmitted) {
  const harnesses = (Env.harnesses?.harnesses || []).filter(x => x.id !== 'program_only');
  let mode = job.mode || 'full';
  let harness = job.harness && job.harness !== 'program_only' ? job.harness : (harnesses.find(x => x.available)?.id || 'codex');
  let model = job.model || harnesses.find(x => x.id === harness)?.default_model || '';
  let online = job.online == null ? true : Boolean(job.online);

  const box = h('div.col', { style: 'gap:.85rem' });
  const paintForm = () => {
    const modeSel = h('select', {
      value: mode,
      onchange: e => { mode = e.target.value; if (mode === 'citation_only') online = true; paintForm(); },
    }, Object.entries(MODE_LABEL).map(([k, zh]) => h('option', { value: k, selected: mode === k }, zh)));

    const hSel = h('select', {
      value: harness,
      onchange: e => {
        harness = e.target.value;
        model = harnesses.find(x => x.id === harness)?.default_model || '';
        paintForm();
      },
    }, harnesses.map(x => h('option', { value: x.id, selected: harness === x.id, disabled: !x.available },
      `${x.name || HARNESS_LABEL[x.id] || x.id}${x.available ? '' : '（不可用）'}`)));

    const mIn = h('input', { type: 'text', value: model, placeholder: '留空使用默认模型', oninput: e => { model = e.target.value; } });
    const onCb = h('input', { type: 'checkbox', checked: mode === 'citation_only' ? true : online, disabled: mode === 'citation_only', onchange: e => { online = e.target.checked; } });

    set(box,
      h('p.sub.small', '可保持原配置重试，或切换至其他 AI Harness / 核查模式重新执行。'),
      h('label.f', h('span', '核查模式'), modeSel),
      mode === 'full' && h('label.f', h('span', 'AI Harness'), hSel),
      mode === 'full' && h('label.f', h('span', '模型覆盖（可选）'), mIn),
      h('label.check.small', onCb, h('span', '启用联网参考文献核验 (--online)'))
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
    }, '开始重新核查'));
}

// ------------------------------------------------------------------ Findings Panel
export function renderFindingsPanel(D, state, actions) {
  const all = D.findings || [];
  const triageMap = D.triage || {};
  const getTriage = f => triageMap[f.fingerprint] || f.triage || { status: 'open', note: '' };

  const cats = [...new Set(all.map(f => f.category).filter(Boolean))];
  const sevs = ['BLOCKER', 'HIGH', 'MEDIUM', 'LOW', 'INFO'].filter(s => all.some(f => f.severity === s));
  const certs = ['confirmed', 'probable', 'uncertain'].filter(c => all.some(f => f.certainty === c));

  if (state.cat && !cats.includes(state.cat)) state.cat = '';
  if (state.sev && !sevs.includes(state.sev)) state.sev = '';
  if (state.cert && !certs.includes(state.cert)) state.cert = '';

  const kw = state.q.trim().toLowerCase();
  const filtered = all.filter(f => {
    if (state.sev && f.severity !== state.sev) return false;
    if (state.cert && f.certainty !== state.cert) return false;
    if (state.cat && f.category !== state.cat) return false;
    if (state.onlyCorr && !f.requires_correction) return false;
    const tr = getTriage(f).status || 'open';
    if (state.triageF && tr !== state.triageF) return false;
    if (!kw) return true;
    return [f.title, f.evidence, f.location, f.action, f.benign, f.check, f.check_name]
      .some(v => String(v || '').toLowerCase().includes(kw));
  });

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

  actions.setVisibleFps(sorted.map(f => f.fingerprint));

  const countSev = s => all.filter(f => f.severity === s).length;
  const reqCorrN = all.filter(f => f.requires_correction).length;
  const blockerN = countSev('BLOCKER');
  const highN = countSev('HIGH');
  const sumCls = blockerN > 0 ? '.blocker' : highN > 0 ? '.high' : '';

  const summaryEl = h('div.summary-box' + sumCls,
    h('div.row.wrap',
      h('b', D.summary ? '核查综述' : '核查汇总'),
      h('span.grow'),
      h('span.faint.xs.num', `共 ${all.length} 条发现`)),
    D.summary && h('p.small', { style: 'margin-top:.38rem;line-height:1.6' }, D.summary),
    h('div.summary-stats',
      blockerN > 0 && h('span.sv.BLOCKER', `底线 ${blockerN}`),
      highN > 0 && h('span.sv.HIGH', `高危 ${highN}`),
      countSev('MEDIUM') > 0 && h('span.sv.MEDIUM', `需核对 ${countSev('MEDIUM')}`),
      countSev('LOW') > 0 && h('span.sv.LOW', `轻微 ${countSev('LOW')}`),
      reqCorrN > 0 && h('span.badge.bad', `需修正 ${reqCorrN}`),
      certs.map(c => {
        const cm = CERTAINTY_META[c];
        const n = all.filter(f => f.certainty === c).length;
        return cm && n ? h('span.badge.' + cm.cls, `${cm.label} ${n}`) : null;
      }))
  );

  const filterEl = all.length > 0 && h('div.filter-bar',
    h('div.row.wrap',
      h('input', {
        type: 'search',
        dataset: { k: 'f-q' },
        value: state.q,
        placeholder: '搜索问题标题、原文证据、位置或建议… (快捷键 /)',
        'aria-label': '搜索发现',
        style: 'flex:1 1 190px;padding:.35rem .68rem;font-size:.87rem',
        oninput: e => { state.q = e.target.value; actions.redraw(); },
      }),
      h('select', {
        style: 'width:auto;padding:.34rem .55rem;font-size:.84rem',
        'aria-label': '排序方式',
        value: state.sort,
        onchange: e => { state.sort = e.target.value; actions.redraw(); },
      },
        h('option', { value: 'severity', selected: state.sort === 'severity' }, '按严重度'),
        h('option', { value: 'page', selected: state.sort === 'page' }, '按页码'),
        h('option', { value: 'impact', selected: state.sort === 'impact' }, '按结论影响'))
    ),
    sevs.length > 1 && h('div.chips',
      h('button.chip' + (!state.sev ? '.on' : ''), { type: 'button', onclick: () => { state.sev = ''; actions.redraw(); } }, `全部级别 ${all.length}`),
      sevs.map(s => {
        const sm = SEV_META[s] || { label: s };
        return h(`button.chip.sev-${s}` + (state.sev === s ? '.on' : ''), {
          type: 'button',
          onclick: () => { state.sev = state.sev === s ? '' : s; actions.redraw(); },
        }, `${sm.label} ${countSev(s)}`);
      }),
      reqCorrN > 0 && h('button.chip' + (state.onlyCorr ? '.on' : ''), {
        type: 'button',
        onclick: () => { state.onlyCorr = !state.onlyCorr; actions.redraw(); },
      }, `仅需修正 ${reqCorrN}`)
    ),
    h('div.chips',
      cats.length > 1 && [
        h('button.chip' + (!state.cat ? '.on' : ''), { type: 'button', onclick: () => { state.cat = ''; actions.redraw(); } }, '全部分类'),
        cats.map(c => h('button.chip' + (state.cat === c ? '.on' : ''), {
          type: 'button',
          onclick: () => { state.cat = state.cat === c ? '' : c; actions.redraw(); },
        }, `${CATEGORY_ZH[c] || D.categories?.[c] || c} ${all.filter(f => f.category === c).length}`)),
      ],
      certs.length > 0 && certs.map(c => {
        const cm = CERTAINTY_META[c];
        return h('button.chip' + (state.cert === c ? '.on' : ''), {
          type: 'button',
          onclick: () => { state.cert = state.cert === c ? '' : c; actions.redraw(); },
        }, `${cm.label} ${all.filter(f => f.certainty === c).length}`);
      }),
      h('select', {
        style: 'width:auto;margin-left:auto;padding:.18rem .5rem;font-size:.8rem;border-radius:999px',
        'aria-label': '按处理状态筛选',
        value: state.triageF,
        onchange: e => { state.triageF = e.target.value; actions.redraw(); },
      },
        h('option', { value: '' }, '全部处置状态'),
        h('option', { value: 'open', selected: state.triageF === 'open' }, '待处理'),
        h('option', { value: 'resolved', selected: state.triageF === 'resolved' }, '已解决'),
        h('option', { value: 'dismissed', selected: state.triageF === 'dismissed' }, '已忽略'))
    )
  );

  const renderCard = f => {
    const fp = f.fingerprint;
    const on = state.sel === fp;
    const tr = getTriage(f);
    const trSt = tr.status || 'open';
    const sm = SEV_META[f.severity] || { label: f.severity_zh || f.severity, cls: f.severity };
    const cm = f.certainty ? CERTAINTY_META[f.certainty] : null;
    const tm = TRIAGE_META[trSt];
    const locPages = [...new Set((f.locate || []).map(l => l.page))];
    const statedPage = extractPageFromLocation(f.location, f.page);
    const pageLabel = locPages.length ? `p.${locPages[0]}` : (statedPage ? `p.${statedPage}` : (f.location || '').slice(0, 14));
    const idx = sorted.findIndex(x => x.fingerprint === fp);

    const card = h('article.iss' + (on ? '.sel' : '') + (trSt !== 'open' ? '.' + trSt : ''), { dataset: { fp } },
      h('button.iss-h', {
        type: 'button',
        'aria-expanded': String(on),
        onclick: () => on ? actions.unpick() : actions.pick(fp, true),
      },
        h('span.sv.' + sm.cls, f.severity_zh || sm.label),
        h('div',
          h('b', f.title),
          h('div.iss-badges',
            cm && h('span.badge.' + cm.cls, cm.label),
            f.impact && h('span.badge.muted', `影响:${f.impact}`),
            f.requires_correction && h('span.badge.bad', '需修正'),
            f.category && h('span.badge.muted', CATEGORY_ZH[f.category] || f.category),
            trSt !== 'open' && tm && h('span.badge.' + tm.cls, tm.label))),
        h('span.iss-loc.num', pageLabel || '全文'))
    );

    if (!on) return card;

    // Draft note persisted in actions.triageDrafts
    const draftNote = actions.triageDrafts.has(fp) ? actions.triageDrafts.get(fp) : (tr.note || '');
    const saveTriage = async (nextStatus, nextNote, btn) => {
      await busy(btn, async () => {
        await actions.saveTriage(fp, nextStatus, nextNote);
        actions.triageDrafts.delete(fp);
      });
    };

    const navBar = sorted.length > 1 && h('div.row', { style: 'justify-content:space-between;padding-bottom:.35rem;border-bottom:1px solid var(--line-2)' },
      h('button.btn.quiet.xs', { type: 'button', disabled: idx <= 0, onclick: () => actions.pick(sorted[idx - 1].fingerprint, true) }, '← 上一条 (k)'),
      h('span.faint.xs.num', `${idx + 1} / ${sorted.length}`),
      h('button.btn.quiet.xs', { type: 'button', disabled: idx >= sorted.length - 1, onclick: () => actions.pick(sorted[idx + 1].fingerprint, true) }, '下一条 (j) →'));

    const locBar = h('div.row.wrap', { style: 'gap:.35rem' },
      (f.locate || []).length > 0
        ? (f.locate || []).map((l, li) =>
            h('button.chip', {
              type: 'button',
              onclick: () => actions.locateAt(f, li),
            }, `定位第 ${l.page} 页${l.role === 'fig' ? ' (图表)' : l.role === 'b' ? ' (对照)' : ''}`))
        : (statedPage
            ? h('button.chip', { type: 'button', onclick: () => actions.locateAt(f, 0) }, `跳转第 ${statedPage} 页`)
            : null),
      f.location && h('span.sub.xs', `位置：${f.location}`),
      f.check_name && h('span.faint.xs', `· ${f.check_name}`)
    );

    const noteIn = h('input', {
      type: 'text',
      dataset: { k: 'tn:' + fp },
      value: draftNote,
      placeholder: '添加核对备注（如修改位置、误报原因等）…',
      'aria-label': '处置备注',
      style: 'padding:.32rem .6rem;font-size:.84rem',
      oninput: e => actions.triageDrafts.set(fp, e.target.value),
      onkeydown: e => { if (e.key === 'Enter') { e.preventDefault(); saveTriage(trSt, noteIn.value); } },
    });

    card.append(h('div.iss-b',
      navBar,
      locBar,
      renderEvidence(f.evidence, fp, p => actions.goPage(p)),
      f.repro && h('div.col', { style: 'gap:.3rem' },
        h('div.row', { style: 'justify-content:space-between' },
          h('span.xs', { style: 'font-weight:600;color:var(--sub)' }, '复现命令 / 脚本'),
          h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(f.repro, toast, '已复制复现代码') }, '复制')),
        h('pre.repro-box', f.repro)),
      f.benign && h('p.kv-box', h('b', '可能的合理解释'), f.benign),
      f.action && h('p.kv-box', h('b', '修改与核对建议'), f.action),
      h('div.row.wrap', { style: 'gap:.4rem' },
        h('button.btn.soft.xs', { type: 'button', onclick: () => actions.askAbout(f) }, '追问 AI'),
        f.action && h('button.btn.quiet.xs', { type: 'button', onclick: () => copyText(f.action, toast, '已复制修改建议') }, '复制建议'),
        h('button.btn.quiet.xs', { type: 'button', onclick: () => copyText(`[${f.severity}] ${f.title}\n位置: ${f.location}\n证据: ${f.evidence}`, toast, '已复制问题详情') }, '复制全文')),
      h('div.triage-box',
        h('div.row.wrap', { style: 'justify-content:space-between' },
          h('span.xs', { style: 'font-weight:600;color:var(--sub)' }, '核对处置状态'),
          h('div.seg',
            [['open', '待处理'], ['resolved', '已解决'], ['dismissed', '已忽略']].map(([k, zh]) =>
              h('button' + (trSt === k ? '.on' : ''), {
                type: 'button',
                onclick: e => saveTriage(k, noteIn.value, e.target),
              }, zh)))),
        h('div.row',
          noteIn,
          h('button.btn.sm', { type: 'button', onclick: e => saveTriage(trSt, noteIn.value, e.target) }, '保存备注')))
    ));
    return card;
  };

  return [
    summaryEl,
    filterEl,
    all.length === 0
      ? h('div.note.ok', '本次核查未检出需要关注的问题。请注意：未报问题不代表零风险，请务必查看「覆盖与缺口」确认实际覆盖范围。')
      : sorted.length === 0
        ? h('div.empty', { style: 'padding:2.2rem 1rem' },
            h('p.sub', '当前筛选条件下没有匹配的问题。'),
            h('p', { style: 'margin-top:.7rem' }, h('button.btn.sm', {
              type: 'button',
              onclick: () => { state.q = ''; state.sev = ''; state.cat = ''; state.cert = ''; state.onlyCorr = false; state.triageF = ''; actions.redraw(); },
            }, '清空筛选')))
        : sorted.map(renderCard),
  ];
}

// ------------------------------------------------------------------ Calculations Panel
export function renderCalculationsPanel(D, actions) {
  const calcs = D.calculations || [];
  if (!calcs.length) {
    return h('div.col',
      h('div.note', '本次核查未记录独立的数据复算清单（例如纯程序模式、仅书目模式或该论文无数值表格复算记录）。'),
      h('p.sub.small', '在完整 AI 通读模式下，Agent 会按 review.schema.json 的 calculations 字段记录每张表和派生量的复算算式、向量与核对结果。'));
  }

  return [
    h('div.note.ok', { style: 'margin-bottom:.75rem' },
      `共记录 ${calcs.length} 条可追溯的数据复算过程。点击文中的页码（如 p.5 / 第5页）可直接跳转左侧原文对照核验。`),
    calcs.map((entry, idx) =>
      h('article.calc-card',
        h('div.calc-card-h',
          h('span.badge.info.num', `复算 #${idx + 1}`),
          h('button.linkbtn.xs', { type: 'button', onclick: () => copyText(entry, toast, '已复制复算记录') }, '复制')),
        h('div.calc-body', linkPagesInline(entry, p => actions.goPage(p)))))
  ];
}

// ------------------------------------------------------------------ Coverage & Gaps Panel
export function renderCoveragePanel(D, actions) {
  const checks = D.checks || [];
  const citCheck = checks.find(c => c.check === 'citation.verify');
  const citStats = citCheck?.stats || {};

  const bad = checks.filter(c => c.status === 'error' || c.status === 'partial');
  const skipped = checks.filter(c => c.status === 'skipped');
  const ok = checks.filter(c => c.status === 'ok');

  const tickIcon = st => ({ ok: '✓', partial: '△', error: '✕', skipped: '–' }[st] || '○');
  const renderCheck = c => h('div.tick-row',
    h('i.tick-icon.' + (c.status || 'skipped'), tickIcon(c.status)),
    h('div',
      h('div.row.wrap', { style: 'gap:.35rem' },
        h('b', c.name || c.check),
        h('span.mono.faint.xs', c.check),
        c.required && c.status !== 'ok' && h('span.badge.warn', '关键项未查全')),
      c.note && h('div.sub.xs', { style: 'margin-top:.18rem;line-height:1.5' }, c.note)),
    h('div.faint.xs.num', { style: 'white-space:nowrap;text-align:right' },
      c.finding_count > 0 ? `${c.finding_count} 条发现` : (c.stats?.candidates > 0 ? `候选 ${c.stats.candidates}` : ''),
      c.seconds > 0 ? h('div', fmtDuration(c.seconds)) : null)
  );

  const renderRefList = (title, items, badgeCls) => {
    if (!Array.isArray(items) || !items.length) return null;
    return h('details', { style: 'margin-top:.55rem' },
      h('summary', { style: 'cursor:pointer;font-size:.85rem;font-weight:600' },
        h('span.badge.' + badgeCls, { style: 'margin-right:.4rem' }, String(items.length)),
        title),
      items.map(r => {
        const txt = typeof r === 'string' ? r : `${r.label || (r.idx != null ? `[${r.idx}]` : '')} ${r.raw || r.title || JSON.stringify(r)}`.trim();
        return h('div.ref-item', txt);
      }));
  };

  const citSection = citCheck && (citStats.references != null || citStats.sources_down?.length || citStats.unverified_refs?.length || citStats.unparsed_refs?.length || citStats.id_unchecked_refs?.length)
    ? h('section.cit-box',
        h('div.row.wrap', { style: 'justify-content:space-between;margin-bottom:.45rem' },
          h('h3', '参考文献核验详情 (citation.verify)'),
          citStats.references != null && h('span.sub.xs.num', `共解析 ${citStats.references} 条`)),
        citStats.verdicts && h('div.chips', { style: 'margin-bottom:.45rem' },
          Object.entries(citStats.verdicts).map(([k, v]) => h('span.badge.muted.num', `${k}: ${v}`))),
        citStats.sources_down?.length > 0 && h('div.note.warn.xs', { style: 'margin-bottom:.45rem' },
          `部分外部书目接口不可用或限流：${citStats.sources_down.join('、')}（查询失败不等于文献不存在，需人工交叉核对）`),
        renderRefList('未核实条目 (unverified_refs)', citStats.unverified_refs, 'warn'),
        renderRefList('未能解析条目 (unparsed_refs)', citStats.unparsed_refs, 'warn'),
        renderRefList('标识符未核查条目 (id_unchecked_refs)', citStats.id_unchecked_refs, 'info'))
    : null;

  return [
    D.limitations && h('div.note.warn', { style: 'margin-bottom:.75rem' },
      h('b', { style: 'display:block;margin-bottom:.22rem' }, '覆盖局限与缺失材料 (Limitations)'),
      h('div', { style: 'white-space:pre-wrap' }, D.limitations)),
    D.fallback && h('div.note.info', { style: 'margin-bottom:.85rem' },
      h('b', { style: 'display:block;margin-bottom:.22rem' }, '主动接管与补查记录 (Fallback)'),
      h('div', { style: 'white-space:pre-wrap' }, D.fallback)),
    citSection,
    bad.length > 0 && h('section', { style: 'margin-bottom:1.1rem' },
      h('h3', { style: 'margin-bottom:.35rem;color:var(--sev-high)' }, `未查全 / 出错检查 (${bad.length})`),
      bad.map(renderCheck)),
    skipped.length > 0 && h('section', { style: 'margin-bottom:1.1rem' },
      h('h3', { style: 'margin-bottom:.35rem;color:var(--sub)' }, `未执行 / 跳过检查 (${skipped.length})`),
      skipped.map(renderCheck)),
    ok.length > 0 && h('section', { style: 'margin-bottom:1.1rem' },
      h('h3', { style: 'margin-bottom:.35rem;color:var(--brand)' }, `已完成检查 (${ok.length})`),
      ok.map(renderCheck)),
    h('div.note.small',
      h('b', { style: 'display:block;margin-bottom:.25rem' }, 'PDF 单文件核查边界声明'),
      h('ul', { style: 'margin:0;padding-left:1.25em' },
        [
          '本工具仅分析提交的 PDF 文件，无法直接验证原始实验数据、训练代码、日志或未附上的补充附录。',
          '检查项显示 skipped / partial / error 时绝不视作“通过”，需按上述缺口清单人工补查。',
          '与外部已发表论文的跨文查重、显微/Western blot 局部细微拼接请配合专业查重与图像取证工具。',
        ].map(t => h('li', t)))),
    D.log_tail?.length > 0 && h('details.stage-box', { style: 'margin-top:1rem' },
      h('summary', '查看执行日志尾部'),
      h('pre.log-box', Array.isArray(D.log_tail) ? D.log_tail.join('\n') : String(D.log_tail)))
  ];
}
