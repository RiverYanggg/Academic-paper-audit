// Split-Pane Audit Workspace (#/jobs/:id[/:tab]):
// Left PDF Viewer + Draggable Splitter + Right Live Progress/Logs OR Tabbed Report Workspace.
import { api, busy, loadEnv, modal, subscribeJobEvents, toast } from './api.js';
import { createChat } from './chat.js';
import { HARNESS_LABEL, MODE_LABEL, SEV_META, SEV_ORDER, STATE_META, fmtDuration, h, render, set } from './dom.js';
import { buildExportMenu, openRetryModal, renderCalculationsPanel, renderCoveragePanel, renderFindingsPanel } from './panels.js';
import { createViewer } from './viewer.js';

const PIPELINE_STAGES = [
  ['render_pages', '渲染页面'],
  ['program_scan', '程序取证'],
  ['agent_review', 'AI 通读'],
  ['export', '生成报告'],
  ['done', '完成'],
];

function stageIndex(stage) {
  const s = String(stage || '').toLowerCase();
  if (s.includes('done') || s.includes('complete')) return 4;
  if (s.includes('export')) return 3;
  if (s.includes('agent') || s.includes('review') || s.includes('harness')) return 2;
  if (s.includes('scan') || s.includes('program') || s.includes('check')) return 1;
  return 0;
}

export async function workspaceView(jobId, initialTab = 'findings') {
  let D = null;
  let tab = ['findings', 'calculations', 'coverage', 'chat'].includes(initialTab) ? initialTab : 'findings';
  let mobileMode = 'side'; // 'side' | 'pdf'
  let dead = false;
  let stopEvents = null;
  let tickTimer = null;
  let exportMenu = null;
  let visibleFps = [];
  let openSteps = true;
  let openLogs = true;

  const filterState = {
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

  const head = h('header.ws-h');
  const side = h('aside.side-pane');
  const splitter = h('div.splitter', {
    role: 'separator',
    'aria-orientation': 'vertical',
    title: '拖动调整左右栏宽，双击恢复默认',
  });

  const viewer = createViewer(jobId, {
    onModeChange: m => { mobileMode = m; body.dataset.m = m; paintHead(); },
    onPickFinding: fp => {
      mobileMode = 'side';
      body.dataset.m = 'side';
      setTab('findings');
      filterState.q = '';
      filterState.sev = '';
      filterState.cat = '';
      filterState.cert = '';
      filterState.onlyCorr = false;
      filterState.triageF = '';
      pick(fp, false);
    },
  });

  const body = h('div.ws-b', { dataset: { m: mobileMode } }, viewer.el, splitter, side);
  render(h('div.ws', head, body));

  // Resizable splitter with persisted width
  const savedW = parseInt(localStorage.apaSideW || '', 10);
  if (savedW >= 360 && matchMedia('(min-width:961px)').matches) {
    body.style.setProperty('--side-w', Math.min(savedW, Math.round(innerWidth * 0.64)) + 'px');
  }
  let drag = null;
  splitter.onpointerdown = e => {
    if (!matchMedia('(min-width:961px)').matches) return;
    drag = { x: e.clientX, w: side.getBoundingClientRect().width };
    splitter.setPointerCapture(e.pointerId);
    splitter.classList.add('on');
    document.body.style.userSelect = 'none';
  };
  splitter.onpointermove = e => {
    if (!drag) return;
    const w = Math.round(Math.min(Math.min(820, innerWidth * 0.64), Math.max(360, drag.w + (drag.x - e.clientX))));
    body.style.setProperty('--side-w', w + 'px');
  };
  const endDrag = () => {
    if (!drag) return;
    drag = null;
    splitter.classList.remove('on');
    document.body.style.userSelect = '';
    const v = parseInt(body.style.getPropertyValue('--side-w'), 10);
    if (v) localStorage.apaSideW = String(v);
  };
  splitter.onpointerup = endDrag;
  splitter.onpointercancel = endDrag;
  splitter.ondblclick = () => {
    body.style.removeProperty('--side-w');
    localStorage.removeItem('apaSideW');
    toast('已恢复默认栏宽');
  };

  const setTab = next => {
    tab = next;
    const suffix = tab === 'findings' ? '' : '/' + tab;
    history.replaceState(null, '', `#/jobs/${encodeURIComponent(jobId)}${suffix}`);
  };

  const chat = createChat(jobId, {
    getData: () => D,
    getPage: () => viewer.curPage(),
    goPage: p => viewer.goToPage(p, true),
    goFinding: fp => {
      if ((D?.findings || []).some(f => f.fingerprint === fp)) {
        setTab('findings');
        pick(fp, true);
      } else {
        toast('未在当前报告中找到该条目');
      }
    },
  });

  const activeFindings = () => D?.findings || D?.live || [];

  function pick(fp, scrollPdf = true) {
    filterState.sel = fp;
    viewer.setSelected(fp);
    paintSide();
    side.querySelector(`[data-fp="${fp}"]`)?.scrollIntoView({ block: 'nearest' });
    if (scrollPdf) {
      const f = activeFindings().find(x => x.fingerprint === fp);
      if (f) viewer.locateFinding(f, 0);
    }
  }

  function unpick() {
    filterState.sel = null;
    viewer.setSelected(null);
    paintSide();
  }

  const confirmDelete = () => {
    modal('删除本次核查',
      h('p.sub', `确定删除「${D?.job?.title || D?.job?.filename || jobId}」及其产物？`),
      close => h('button.btn.warn', {
        type: 'button',
        onclick: e => busy(e.target, async () => {
          await api(`/jobs/${encodeURIComponent(jobId)}`, undefined, 'DELETE');
          close();
          toast('已删除');
          location.hash = '#/';
        }),
      }, '确认删除'));
  };

  function paintHead() {
    if (!D) {
      set(head, h('a.btn.quiet.sm', { href: '#/' }, '← 工作台'), h('span.sub', '加载中…'));
      return;
    }
    const j = D.job || {};
    const st = STATE_META[j.state] || { label: j.state || '', cls: '' };
    const running = ['queued', 'running'].includes(j.state);
    document.title = `${j.title || j.filename || jobId} - Academic Paper Audit`;

    exportMenu?._cleanup?.();
    exportMenu = (D.report || j.has_report) ? buildExportMenu(jobId) : null;

    set(head,
      h('a.btn.quiet.sm', { href: '#/', 'aria-label': '返回工作台' }, '← 工作台'),
      h('div.grow', { style: 'min-width:0' },
        h('h1', { title: j.title || j.filename || jobId }, j.title || j.filename || `任务 ${jobId}`),
        h('div.ws-sub',
          h('span.badge.muted', HARNESS_LABEL[j.harness] || j.harness || '—'),
          j.model && h('span.mono', j.model),
          h('span', MODE_LABEL[j.mode] || j.mode || ''),
          j.online ? h('span', '联网书目') : h('span', '离线'),
          j.duration_sec != null && !running && h('span.num', `耗时 ${fmtDuration(j.duration_sec)}`),
          j.scanned_warning && h('span.badge.warn', '扫描件提示'))),
      h('div.seg.mtabs',
        [['side', '核查报告'], ['pdf', '论文原文']].map(([m, zh]) =>
          h('button' + (body.dataset.m === m ? '.on' : ''), {
            type: 'button',
            onclick: () => { mobileMode = m; body.dataset.m = m; paintHead(); },
          }, zh))),
      h('span.job-state.' + st.cls,
        h('span.dot.' + (running ? 'spin' : j.state === 'done' ? 'ok' : j.state === 'failed' ? 'err' : '')),
        st.label),
      exportMenu,
      running
        ? h('button.btn.warn.sm', {
            type: 'button',
            onclick: e => busy(e.target, async () => {
              await api(`/jobs/${encodeURIComponent(jobId)}/cancel`, {});
              toast('已发送取消指令');
              await loadFull();
            }),
          }, '取消任务')
        : h('button.btn.sm.wide', {
            type: 'button',
            onclick: () => openRetryModal(j, () => loadFull()),
          }, '重试 / 切换引擎'),
      h('button.btn.quiet.sm.wide', { type: 'button', onclick: confirmDelete }, '删除')
    );
  }

  function renderRunningPane() {
    const j = D.job || {};
    const pg = D.progress || {};
    const steps = pg.steps || [];
    const doneSteps = steps.filter(s => s.state && s.state !== 'wait' && s.state !== 'running').length;
    const activeStage = pg.stage || j.stage || (j.state === 'queued' ? 'queued' : 'render_pages');
    const curIdx = j.state === 'queued' ? -1 : stageIndex(activeStage);
    const pct = typeof pg.percent === 'number'
      ? Math.max(3, Math.min(99, pg.percent))
      : (j.state === 'queued' ? 4 : Math.max(6, Math.min(95, (curIdx / 4) * 85 + (steps.length ? (doneSteps / steps.length) * 15 : 0))));

    const started = pg.started || j.started || j.created;
    const elapsed = started ? Math.max(0, Math.floor(Date.now() / 1000 - started)) : 0;
    const logs = Array.isArray(D.log_tail) ? D.log_tail.join('\n') : String(D.log_tail || '');
    const live = D.live || [];

    return h('div.pane',
      h('div.row', { style: 'align-items:baseline' },
        h('h2.grow', j.state === 'queued' ? '排队等待执行…' : '正在执行论文核查'),
        h('span.sub.small.num.live-timer', fmtDuration(elapsed))),
      h('div.bar', { style: 'margin:.65rem 0 .45rem' }, h('i', { style: `width:${pct}%` })),
      h('p.sub.xs',
        j.state === 'queued'
          ? '前面还有任务在执行，轮到后将自动启动。页面会通过 SSE 实时更新。'
          : `当前阶段：${activeStage}${pg.agent?.act ? ' · ' + pg.agent.act : ''} · 可在左侧同步翻阅论文。`),
      h('div.stepper',
        PIPELINE_STAGES.map(([key, label], idx) => {
          const cls = idx < curIdx ? '.done' : idx === curIdx ? '.now' : '';
          return h('div.step-node' + cls, `${idx + 1}. ${label}`);
        })),
      steps.length > 0 && h('details.stage-box', {
        open: openSteps,
        ontoggle: e => { openSteps = e.target.open; },
      },
        h('summary',
          h('span.dot.' + (doneSteps === steps.length ? 'ok' : 'spin')),
          h('span.grow', `程序确定性检查 (${doneSteps}/${steps.length})`),
          h('span.faint.xs', openSteps ? '收起' : '展开')),
        h('div', { style: 'margin-top:.5rem' },
          steps.map(s => {
            const ic = { ok: '✓', partial: '△', error: '✕', skipped: '–', running: '…', wait: '○' }[s.state] || '○';
            return h('div.tick-row',
              h('i.tick-icon.' + (s.state || 'skipped'), ic),
              h('div', h('span', s.name || s.id), s.note && h('span.sub.xs', ` · ${s.note}`)),
              h('span.faint.xs.num', s.n > 0 ? `${s.n} 处` : ''));
          }))),
      h('details.stage-box', {
        open: openLogs,
        ontoggle: e => { openLogs = e.target.open; },
      },
        h('summary',
          h('span.grow', '实时执行日志'),
          h('span.faint.xs', openLogs ? '收起' : '展开')),
        h('pre.log-box', { dataset: { sk: 'live-log' } }, logs || '等待进程输出日志…')),
      live.length > 0 && [
        h('h3', { style: 'margin:1.1rem 0 .45rem' }, `已发现问题预览 (${live.length})`),
        [...live].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9)).map(f => {
          const on = filterState.sel === f.fingerprint;
          const sm = SEV_META[f.severity] || { label: f.severity_zh || f.severity, cls: f.severity };
          return h('article.iss' + (on ? '.sel' : ''), { dataset: { fp: f.fingerprint } },
            h('button.iss-h', {
              type: 'button',
              onclick: () => on ? unpick() : pick(f.fingerprint, true),
            },
              h('span.sv.' + sm.cls, f.severity_zh || sm.label),
              h('b', f.title),
              h('span.iss-loc', f.locate?.[0]?.page ? `p.${f.locate[0].page}` : (f.location || '').slice(0, 12))));
        }),
      ]
    );
  }

  function renderFailedPane() {
    const j = D.job || {};
    const logs = Array.isArray(D.log_tail) ? D.log_tail.join('\n') : String(D.log_tail || '');
    const isCancel = j.state === 'cancelled';

    return h('div.pane.col', { style: 'gap:.9rem' },
      h('div.note.' + (isCancel ? 'warn' : 'err'),
        h('h2', { style: 'margin-bottom:.35rem' }, isCancel ? '核查任务已取消' : '核查未能完整完成'),
        h('p.small', { style: 'white-space:pre-wrap' }, j.error || (isCancel ? '任务在完成前被手动停止。' : '运行过程中遇到异常，请展开下方日志查看详情。'))),
      h('div.row.wrap',
        h('button.btn.pri', {
          type: 'button',
          onclick: () => openRetryModal(j, () => loadFull()),
        }, '重试 / 切换 Harness'),
        j.has_signals && h('button.btn.soft', {
          type: 'button',
          onclick: e => busy(e.target, async () => {
            await api(`/jobs/${encodeURIComponent(jobId)}/fallback-export`, {});
            toast('已导出程序扫描结果');
            await loadFull();
          }),
        }, '仅导出程序扫描结果 (Fallback Export)')),
      j.has_signals && h('p.sub.xs', '提示：程序确定性取证 (signals.json) 已成功生成。若 AI 阶段因限流、超时或格式问题中断，可一键导出程序扫描报告查看已检出的书目/数值/图像问题。'),
      h('details.stage-box', { open: true },
        h('summary', '查看执行日志尾部'),
        h('pre.log-box', logs || '暂无日志输出'))
    );
  }

  function paintSide() {
    if (!D) {
      set(side, h('div.pane', h('div.skel', { style: 'height:80px;margin-bottom:12px' }), h('div.skel', { style: 'height:120px' })));
      return;
    }
    const j = D.job || {};
    const running = ['queued', 'running'].includes(j.state);
    if (running) {
      const keepPane = side.querySelector('.pane')?.scrollTop || 0;
      const logEl = side.querySelector('.log-box');
      const stickLog = !logEl || (logEl.scrollHeight - logEl.scrollTop - logEl.clientHeight < 40);
      set(side, renderRunningPane());
      side.dataset.tab = '__running__';
      const p = side.querySelector('.pane');
      if (p && keepPane) p.scrollTop = keepPane;
      const newLog = side.querySelector('.log-box');
      if (newLog && stickLog) newLog.scrollTop = newLog.scrollHeight;
      return;
    }
    if (!D.report && !j.has_report) {
      set(side, renderFailedPane());
      side.dataset.tab = '__failed__';
      return;
    }

    const prevPane = side.querySelector('.pane');
    const keepTop = side.dataset.tab === tab ? (prevPane?.scrollTop || 0) : 0;
    const focusKey = side.contains(document.activeElement) ? document.activeElement?.dataset?.k : null;
    const focusPos = focusKey ? document.activeElement?.selectionStart : null;

    const findingsN = (D.findings || []).length;
    const highN = (D.findings || []).filter(f => ['BLOCKER', 'HIGH'].includes(f.severity)).length;
    const calcsN = (D.calculations || []).length;
    const gapsN = (D.checks || []).filter(c => c.status !== 'ok').length;

    const TABS = [
      ['findings', '问题与证据', findingsN, highN > 0 ? 'warn' : 'ok'],
      ['calculations', '数据复算', calcsN, ''],
      ['coverage', '覆盖与缺口', gapsN, gapsN > 0 ? 'warn' : 'ok'],
      ['chat', '追问对话', null, ''],
    ];

    const tabBar = h('div.tabs', { role: 'tablist' },
      TABS.map(([k, zh, n, cls]) =>
        h('button', {
          type: 'button',
          role: 'tab',
          'aria-selected': String(tab === k),
          onclick: () => {
            setTab(k);
            paintSide();
            if (k === 'chat') chat.open();
          },
        }, zh, n != null ? h('i' + (cls ? '.' + cls : ''), String(n)) : null)));

    if (tab === 'chat') {
      if (side.lastChild === chat.el) side.firstChild.replaceWith(tabBar);
      else {
        set(side, tabBar, chat.el);
        chat.open();
      }
      side.dataset.tab = 'chat';
      return;
    }

    const panelActions = {
      redraw: () => paintSide(),
      pick: (fp, scrollPdf) => pick(fp, scrollPdf),
      unpick: () => unpick(),
      locateAt: (f, li) => viewer.locateFinding(f, li),
      goPage: p => viewer.goToPage(p, true),
      setVisibleFps: fps => { visibleFps = fps; },
      triageDrafts,
      askAbout: f => {
        setTab('chat');
        paintSide();
        chat.open(f);
      },
      saveTriage: async (fp, status, note) => {
        const res = await api(`/jobs/${encodeURIComponent(jobId)}/triage`, { fingerprint: fp, status, note });
        D.triage = res.triage || { ...(D.triage || {}), [fp]: { status, note } };
        toast('处置状态已保存');
        paintSide();
      },
    };

    const content = tab === 'findings'
      ? renderFindingsPanel(D, filterState, panelActions)
      : tab === 'calculations'
        ? renderCalculationsPanel(D, panelActions)
        : renderCoveragePanel(D, panelActions);

    set(side, tabBar, h('div.pane', { role: 'tabpanel' }, content));
    side.dataset.tab = tab;

    const p = side.querySelector('.pane');
    if (p && keepTop) p.scrollTop = keepTop;
    if (focusKey) {
      const el = side.querySelector(`[data-k="${focusKey}"]`);
      if (el) {
        el.focus({ preventScroll: true });
        if (typeof focusPos === 'number' && el.setSelectionRange) el.setSelectionRange(focusPos, focusPos);
      }
    }
  }

  function connectLiveStream() {
    stopEvents?.();
    stopEvents = null;
    clearInterval(tickTimer);
    tickTimer = null;

    if (!D || !['queued', 'running'].includes(D.job?.state)) return;

    tickTimer = setInterval(() => {
      const el = side.querySelector('.live-timer');
      const started = D?.progress?.started || D?.job?.started || D?.job?.created;
      if (el && started) el.textContent = fmtDuration(Math.max(0, Math.floor(Date.now() / 1000 - started)));
    }, 1000);

    stopEvents = subscribeJobEvents(jobId, {
      onProgress: payload => {
        if (dead || !D) return;
        if (payload?.job) D.job = { ...D.job, ...payload.job };
        if (payload?.progress) D.progress = { ...D.progress, ...payload.progress };
        viewer.setPages(D.progress?.pages || []);
        paintHead();
        paintSide();
      },
      onLog: payload => {
        if (dead || !D) return;
        const lines = Array.isArray(payload?.lines) ? payload.lines : (payload?.line ? [payload.line] : []);
        if (lines.length) {
          D.log_tail = [...(Array.isArray(D.log_tail) ? D.log_tail : []), ...lines].slice(-250);
          paintSide();
        }
      },
      onFinding: payload => {
        if (dead || !D) return;
        if (Array.isArray(payload?.live)) {
          D.live = payload.live;
          viewer.setFindings(D.live, filterState.sel);
          paintSide();
        }
      },
      onDone: () => { if (!dead) loadFull(); },
      onError: () => { if (!dead) loadFull(); },
      onPoll: () => loadFull(true),
    });
  }

  async function loadFull(silent = false) {
    try {
      const next = await api(`/jobs/${encodeURIComponent(jobId)}`);
      if (dead) return;
      D = next;
      viewer.setPages(D.progress?.pages || []);
      viewer.setFindings(D.findings || D.live || [], filterState.sel);
      paintHead();
      paintSide();
      if (['queued', 'running'].includes(D.job?.state)) {
        if (!stopEvents) connectLiveStream();
      } else {
        stopEvents?.();
        stopEvents = null;
        clearInterval(tickTimer);
        tickTimer = null;
      }
    } catch (e) {
      if (!silent && !dead) {
        set(head, h('a.btn.quiet.sm', { href: '#/' }, '← 返回工作台'));
        set(side, h('div.pane', h('div.note.err', h('h2', '加载任务失败'), h('p', e.message))));
      }
    }
  }

  // Global keyboard shortcuts
  const onKeyDown = e => {
    if (!D || document.querySelector('dialog')) return;
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === 'Escape' && filterState.sel) {
      unpick();
      return;
    }
    if (e.key === 'ArrowLeft') { e.preventDefault(); viewer.goToPage(viewer.curPage() - 1); return; }
    if (e.key === 'ArrowRight') { e.preventDefault(); viewer.goToPage(viewer.curPage() + 1); return; }
    if (e.key === '/' && tab === 'findings') {
      e.preventDefault();
      side.querySelector('input[data-k="f-q"]')?.focus();
      return;
    }
    if ((e.key === 'j' || e.key === 'k') && tab === 'findings' && visibleFps.length) {
      const idx = visibleFps.indexOf(filterState.sel);
      const nextIdx = e.key === 'j'
        ? Math.min(visibleFps.length - 1, idx + 1)
        : Math.max(0, idx <= 0 ? 0 : idx - 1);
      pick(visibleFps[nextIdx], true);
    }
  };
  document.addEventListener('keydown', onKeyDown);

  loadEnv(false).catch(() => null);
  await loadFull();

  return () => {
    dead = true;
    stopEvents?.();
    clearInterval(tickTimer);
    exportMenu?._cleanup?.();
    viewer.destroy();
    chat.destroy();
    document.removeEventListener('keydown', onKeyDown);
  };
}
