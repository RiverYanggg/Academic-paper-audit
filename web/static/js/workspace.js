// Split-Pane Audit Workspace (#/jobs/:id[/:tab]):
// - Mounted ONCE: slim header, continuous-scroll PDF on the left, and a right pane with
//   three tabs (问题清单 · 核查明细 · 问问 AI) whose panels are toggled in place.
// - Calm dynamic Running stepper (4 steps for full, 3 for rule/citation) with
//   accurate queue_ahead copy, collapsed raw logs, and in-place SSE patching.
import { api, busy, loadEnv, modal, subscribeJobEvents, toast } from './api.js';
import { createAttestPanel } from './attest.js';
import { createChat } from './chat.js';
import {
  CHECK_ZH, SEV_META, SEV_ORDER, STATE_META, fmtDuration, h,
  humanHarness, humanMode, humanSource, popMenu, readinessMeta,
  render, set, sevLabel,
} from './dom.js';
import {
  buildExportMenu, createAuditDetailsPanel, createFindingsPanel,
  openRetryModal,
} from './panels.js';
import { createViewer } from './viewer.js';

function pipelineSteps(mode) {
  if (mode === 'full') {
    return [
      ['render', '渲染页面'],
      ['scan', '规则取证'],
      ['agent', 'AI 深度通读'],
      ['export', '生成报告'],
    ];
  }
  return [
    ['render', '渲染页面'],
    ['scan', '规则取证'],
    ['export', '生成报告'],
  ];
}

function stageStepIndex(stage, mode) {
  const s = String(stage || '').toLowerCase();
  const isFull = mode === 'full';
  if (s.includes('done') || s.includes('complete')) return isFull ? 4 : 3;
  if (s.includes('export')) return isFull ? 3 : 2;
  if (s.includes('agent') || s.includes('review') || s.includes('harness')) return isFull ? 2 : 1;
  if (s.includes('scan') || s.includes('program') || s.includes('check')) return 1;
  return 0;
}

function humanStageLabel(stage) {
  const s = String(stage || '').toLowerCase();
  if (s.includes('export')) return '正在汇总生成审阅报告';
  if (s.includes('agent') || s.includes('review') || s.includes('harness')) return 'AI 正在深度通读与复算';
  if (s.includes('scan') || s.includes('program') || s.includes('check')) return '正在执行程序规则取证';
  if (s.includes('render')) return '正在解析并渲染论文页面';
  return '正在启动核查任务';
}

function normalizeTab(raw) {
  if (raw === 'chat') return 'chat';
  if (raw === 'attest') return 'attest';
  if (raw === 'details' || raw === 'calculations' || raw === 'coverage') return 'details';
  return 'issues';
}

export async function workspaceView(jobId, initialTab = 'issues') {
  let D = null;
  let tab = normalizeTab(initialTab);
  let mobileMode = 'side'; // 'side' | 'pdf'
  let dead = false;
  let stopEvents = null;
  let tickTimer = null;
  let lastHeadSig = '';
  let exportMenu = null;
  let moreMenu = null;

  // ------------------------------------------------------------------ Mount Skeleton ONCE
  const backLink = h('a.btn.quiet.sm', { href: '#/', 'aria-label': '返回工作台' }, '← 返回');
  const titleEl = h('div.ws-title', '加载中…');
  const metaEl = h('div.ws-meta');
  const headInfo = h('div.grow', { style: 'min-width:0' }, titleEl, metaEl);
  const mobileSwitch = h('div.seg.mtabs');
  const headActions = h('div.ws-actions');
  const head = h('header.ws-head', backLink, headInfo, mobileSwitch, headActions);

  const splitter = h('div.splitter', {
    role: 'separator',
    'aria-orientation': 'vertical',
    title: '拖动调整左右栏宽，双击恢复默认',
  });

  const viewer = createViewer(jobId, {
    onModeChange: m => { mobileMode = m; body.dataset.m = m; paintMobileSwitch(); },
    onPickFinding: (fp, li = 0) => {
      mobileMode = 'side';
      body.dataset.m = 'side';
      paintMobileSwitch();
      if (['queued', 'running'].includes(D?.job?.state)) {
        viewer.setSelected(fp, true);
        viewer.markActive(fp, li);
        runningCtrl.highlightLive(fp);
        return;
      }
      if (tab !== 'issues') switchTab('issues');
      findingsPanel.revealForFinding(fp);
      viewer.setSelected(fp, true);
      viewer.markActive(fp, li);
    },
    onStepFinding: delta => {
      if (tab !== 'issues') switchTab('issues');
      findingsPanel.step(delta);
    },
  });

  // Right pane tabs: 问题清单 · 核查明细 · 问问 AI
  const findingsBadge = h('i', '0');
  const detailsBadge = h('i', { hidden: true });
  const mkTab = (key, label, badge) => h('button', {
    type: 'button',
    role: 'tab',
    'aria-selected': String(tab === key),
    onclick: () => switchTab(key),
  }, label, badge);
  const findingsBtn = mkTab('issues', '问题清单', findingsBadge);
  const detailsBtn = mkTab('details', '核查明细', detailsBadge);
  const chatBtn = mkTab('chat', '问问 AI');
  const attestBadge = h('i', { hidden: true });
  const attestBtn = mkTab('attest', '作者自查', attestBadge);

  const tabBtns = new Map([
    ['issues', findingsBtn],
    ['details', detailsBtn],
    ['chat', chatBtn],
    ['attest', attestBtn],
  ]);

  const tabBar = h('div.ws-tabbar', { role: 'tablist', hidden: true }, findingsBtn, detailsBtn, chatBtn, attestBtn);

  const askWithPrompt = promptText => {
    switchTab('chat', true);
    chat.openWithPrompt(promptText);
  };

  const showCheckFindings = checkId => {
    switchTab('issues');
    if (!findingsPanel.setCheckFilter(checkId)) toast('该检查项没有对应的问题');
  };

  const showFinding = fp => {
    switchTab('issues');
    findingsPanel.revealForFinding(fp);
    const f = findingsPanel.find(fp);
    if (f) { viewer.setSelected(fp, true); viewer.locateFinding(f, 0); }
  };
  const showExcluded = fp => { switchTab('issues'); findingsPanel.revealExcluded(fp); };
  const restoreExcluded = async fp => {
    await api(`/jobs/${encodeURIComponent(jobId)}/triage`, { fingerprint: fp, status: 'open', note: '' });
    await loadFull(true);
    if (attestLoaded) attestPanel.refresh();
    toast('已恢复到问题清单');
  };

  const attestPanel = createAttestPanel(jobId, {
    goIssues: () => switchTab('issues'),
    showFindings: checks => showCheckFindings(checks),
    onChange: syncAttestBadge,
  });
  let attestLoaded = false;

  function syncAttestBadge(A) {
    if (!A) return;
    const valid = A.sign_state === 'valid';
    attestBadge.hidden = false;
    attestBadge.textContent = valid ? '已签' : A.sign_state === 'stale' ? '需重签' : `${A.progress.done}/${A.progress.total}`;
    attestBadge.className = valid ? 'ok' : A.sign_state === 'stale' ? 'warn' : '';
  }

  const openRetry = () => {
    if (D?.job) openRetryModal(D.job, () => loadFull());
  };

  // Pre-mounted panels inside .side-body (3 report panes: issues, details, chat)
  const findingsPanel = createFindingsPanel({
    goPage: p => viewer.goToPage(p, true),
    locateAt: (f, li) => viewer.locateFinding(f, li),
    onSelect: (fp, scrollPdf) => {
      findingsPanel.select(fp, false);
      viewer.setSelected(fp, true);
      if (scrollPdf) {
        const f = findingsPanel.find(fp);
        if (f) viewer.locateFinding(f, 0);
      }
    },
    onUnselect: () => {
      findingsPanel.select(null, false);
      viewer.setSelected(null, false);
    },
    onStepState: (curIdx, total) => viewer.setStepState(curIdx, total),
    openRetry: () => openRetry(),
    askWithPrompt: t => askWithPrompt(t),
    restoreExcluded,
    openDetails: () => switchTab('details'),
    askAbout: f => {
      switchTab('chat', true);
      chat.open(f);
    },
    saveTriage: async (fp, status, note) => {
      const res = await api(`/jobs/${encodeURIComponent(jobId)}/triage`, { fingerprint: fp, status, note });
      const nextTr = res.triage?.[fp] || { status, note };
      if (D) D.triage = res.triage || { ...(D.triage || {}), [fp]: nextTr };
      findingsPanel.updateTriageInPlace(fp, nextTr);
      if (attestLoaded) attestPanel.refresh();
      toast('处置状态已保存');
    },
  });

  const detailsPanel = createAuditDetailsPanel({
    goPage: p => viewer.goToPage(p, true),
    showCheckFindings,
    showExcluded,
    showFinding,
    openRetry,
    askWithPrompt,
  });

  const chat = createChat(jobId, {
    getData: () => D,
    getPage: () => viewer.curPage(),
    goPage: p => viewer.goToPage(p, true),
    goFinding: fp => {
      if (findingsPanel.find(fp)) {
        switchTab('issues');
        findingsPanel.revealForFinding(fp);
        const f = findingsPanel.find(fp);
        if (f) viewer.locateFinding(f, 0);
      } else {
        toast('未在当前报告中找到该条目');
      }
    },
  });

  // Persistent Calm Running View (in-place SSE updates, collapsed raw log by default)
  const runningCtrl = createRunningController({
    onPickLive: f => {
      viewer.locateFinding(f, 0);
      runningCtrl.highlightLive(f.fingerprint);
    },
  });

  const failedPane = h('div.pane', { hidden: true });
  const loadingPane = h('div.pane',
    h('div.skel', { style: 'height:76px;margin-bottom:12px' }),
    h('div.skel', { style: 'height:34px;margin-bottom:14px' }),
    h('div.skel', { style: 'height:84px;margin-bottom:10px' }),
    h('div.skel', { style: 'height:84px' })
  );

  findingsPanel.el.hidden = true;
  detailsPanel.el.hidden = true;
  chat.el.hidden = true;
  attestPanel.el.hidden = true;
  runningCtrl.el.hidden = true;

  const sideBody = h('div.side-body',
    loadingPane,
    runningCtrl.el,
    failedPane,
    findingsPanel.el,
    detailsPanel.el,
    chat.el,
    attestPanel.el
  );

  const side = h('aside.side-pane', tabBar, sideBody);
  const body = h('div.ws-body', { dataset: { m: mobileMode } }, viewer.el, splitter, side);
  render(h('div.ws', head, body));

  // ------------------------------------------------------------------ Resizable Splitter
  const savedW = parseInt(localStorage.apaSideW || '', 10);
  if (savedW >= 360 && matchMedia('(min-width:961px)').matches) {
    body.style.setProperty('--side-w', Math.min(savedW, Math.round(innerWidth * 0.62)) + 'px');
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
    const w = Math.round(Math.min(Math.min(820, innerWidth * 0.62), Math.max(360, drag.w + (drag.x - e.clientX))));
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

  // ------------------------------------------------------------------ Tab & Mode Switching
  function paintMobileSwitch() {
    set(mobileSwitch,
      [['side', '核查报告'], ['pdf', '论文原文']].map(([m, zh]) =>
        h('button' + (mobileMode === m ? '.on' : ''), {
          type: 'button',
          onclick: () => { mobileMode = m; body.dataset.m = m; paintMobileSwitch(); },
        }, zh)));
  }
  paintMobileSwitch();

  function switchTab(next, skipChatOpen = false) {
    tab = normalizeTab(next);
    const suffix = tab === 'issues' ? '' : '/' + tab;
    history.replaceState(null, '', `#/jobs/${encodeURIComponent(jobId)}${suffix}`);
    for (const [k, btn] of tabBtns.entries()) {
      btn.setAttribute('aria-selected', String(k === tab));
    }
    findingsPanel.el.hidden = tab !== 'issues';
    detailsPanel.el.hidden = tab !== 'details';
    chat.el.hidden = tab !== 'chat';
    attestPanel.el.hidden = tab !== 'attest';
    if (tab === 'chat' && !skipChatOpen) chat.open();
    if (tab === 'attest' || !attestLoaded) { attestLoaded = true; attestPanel.refresh(); }
  }

  const confirmDelete = () => {
    modal('删除本次核查',
      h('p.sub', `确定删除「${D?.job?.title || D?.job?.filename || jobId}」及其核查报告？此操作不可撤销。`),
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

  // ------------------------------------------------------------------ Header Update (In-Place)
  function syncHeader() {
    if (!D) return;
    const j = D.job || {};
    const running = ['queued', 'running'].includes(j.state);
    const hasReport = Boolean(D.report || j.has_report);
    const title = j.title || j.filename || `任务 ${jobId}`;

    document.title = `${title} · 论文可信度核查`;
    titleEl.textContent = title;
    titleEl.title = title;

    const metaParts = [humanMode(j.mode)];
    if (j.harness && j.harness !== 'program_only') metaParts.push(humanHarness(j.harness, j.model));
    if (j.pages) metaParts.push(`${j.pages} 页`);
    const dur = !running ? fmtDuration(j.duration_sec) : '';
    if (dur) metaParts.push(dur);
    const src = humanSource(j);

    set(metaEl,
      h('span', metaParts.join(' · ')),
      src && h('span.badge.muted', { style: 'font-size:.74rem;padding:.02rem .38rem' }, src),
      j.scanned_warning && h('span.badge.warn', { style: 'font-size:.74rem;padding:.02rem .38rem' }, '扫描件')
    );

    const headSig = JSON.stringify([j.state, j.readiness, hasReport, j.counts?.HIGH, j.counts?.BLOCKER]);
    if (headSig === lastHeadSig) return;
    lastHeadSig = headSig;

    exportMenu?.destroy();
    exportMenu = hasReport ? buildExportMenu(jobId, { getAttest: () => attestPanel.get(), goAttest: () => switchTab('attest') }) : null;

    moreMenu?.destroy();
    const moreBtn = h('button.btn.quiet.sm', {
      type: 'button',
      title: '更多操作',
      'aria-label': '更多操作',
      style: 'padding:0 .5rem;font-size:1.05rem',
    }, '⋯');
    moreMenu = popMenu(moreBtn, close => [
      !running && h('button.pop-item', {
        type: 'button',
        onclick: () => { close(); openRetry(); },
      }, h('span', '重新核查 / 切换引擎')),
      !running && h('div.pop-div'),
      h('button.pop-item.danger', {
        type: 'button',
        onclick: () => { close(); confirmDelete(); },
      }, h('span', '删除本次核查')),
    ], { align: 'right' });

    const statusPill = running
      ? h('span.badge.info', h('span.dot.spin'), STATE_META[j.state]?.label || '核查中')
      : hasReport
        ? (() => {
            const rd = readinessMeta(j.readiness, j.counts);
            return h('span.badge.' + rd.cls, rd.label);
          })()
        : h('span.badge.' + (j.state === 'failed' ? 'bad' : 'muted'), STATE_META[j.state]?.label || j.state);

    set(headActions,
      statusPill,
      exportMenu?.wrap,
      running
        ? h('button.btn.warn.sm', {
            type: 'button',
            onclick: e => busy(e.target, async () => {
              await api(`/jobs/${encodeURIComponent(jobId)}/cancel`, {});
              toast('已发送取消指令');
              await loadFull();
            }),
          }, '取消任务')
        : (!hasReport && h('button.btn.pri.sm', {
            type: 'button',
            onclick: openRetry,
          }, '重新核查')),
      moreMenu.wrap
    );
  }

  // ------------------------------------------------------------------ Side Mode Sync
  function renderFailedView() {
    const j = D.job || {};
    const logs = Array.isArray(D.log_tail) ? D.log_tail.join('\n') : String(D.log_tail || '');
    const isCancel = j.state === 'cancelled';

    set(failedPane,
      h('div.col', { style: 'gap:.85rem' },
        h('div.note.' + (isCancel ? 'warn' : 'err'),
          h('h2', { style: 'margin-bottom:.32rem' }, isCancel ? '核查任务已取消' : '本次核查未能完整完成'),
          h('p.small', { style: 'white-space:pre-wrap' },
            j.error || (isCancel ? '任务在完成前被手动停止。' : '运行过程中遇到异常，可重试或切换其他审稿引擎。'))),
        h('div.row.wrap',
          h('button.btn.pri', { type: 'button', onclick: openRetry }, '重试 / 切换引擎'),
          j.has_signals && h('button.btn.soft', {
            type: 'button',
            onclick: e => busy(e.target, async () => {
              await api(`/jobs/${encodeURIComponent(jobId)}/fallback-export`, {});
              toast('已生成程序扫描报告');
              await loadFull();
            }),
          }, '仅导出程序扫描结果')),
        j.has_signals && h('p.sub.xs', '提示：程序规则取证已完成。若 AI 通读因限流或超时中断，可直接导出已检出的书目、数值与图像问题。'),
        h('details.log-details',
          h('summary', h('span.grow', '查看底层执行日志'), h('span.faint.xs', '展开 ▾')),
          h('pre.log-box', logs || '暂无日志输出'))
      )
    );
  }

  function syncTabBadges() {
    const findings = D?.findings || [];
    const blockerN = findings.filter(f => f.severity === 'BLOCKER').length;
    const highN = findings.filter(f => f.severity === 'HIGH').length;
    findingsBadge.textContent = String(findings.length);
    findingsBadge.className = blockerN > 0 ? 'bad' : highN > 0 ? 'warn' : 'ok';

    // To-dos (incl. incomplete checks) now live in 问题清单, so 核查明细 carries no alert badge.
    detailsBadge.hidden = true;
  }

  function syncSide() {
    if (!D) return;
    loadingPane.hidden = true;
    const j = D.job || {};
    const running = ['queued', 'running'].includes(j.state);
    const hasReport = Boolean(D.report || j.has_report);

    if (running) {
      tabBar.hidden = true;
      failedPane.hidden = true;
      findingsPanel.el.hidden = true;
      detailsPanel.el.hidden = true;
      chat.el.hidden = true;
      attestPanel.el.hidden = true;
      runningCtrl.el.hidden = false;
      runningCtrl.update(D);
      return;
    }

    runningCtrl.el.hidden = true;

    if (!hasReport) {
      tabBar.hidden = true;
      findingsPanel.el.hidden = true;
      detailsPanel.el.hidden = true;
      chat.el.hidden = true;
      attestPanel.el.hidden = true;
      failedPane.hidden = false;
      renderFailedView();
      return;
    }

    failedPane.hidden = true;
    tabBar.hidden = false;
    syncTabBadges();

    findingsPanel.update(D);
    detailsPanel.update(D);
    switchTab(tab);
  }

  // ------------------------------------------------------------------ Live Stream (In-Place)
  function connectLiveStream() {
    stopEvents?.();
    stopEvents = null;
    clearInterval(tickTimer);
    tickTimer = null;

    if (!D || !['queued', 'running'].includes(D.job?.state)) return;

    tickTimer = setInterval(() => {
      const started = D?.progress?.started || D?.job?.started || D?.job?.created;
      if (started) runningCtrl.setElapsed(Math.max(0, Math.floor(Date.now() / 1000 - started)));
    }, 1000);

    stopEvents = subscribeJobEvents(jobId, {
      onProgress: payload => {
        if (dead || !D) return;
        if (payload?.job) D.job = { ...D.job, ...payload.job };
        if (payload?.progress) D.progress = { ...D.progress, ...payload.progress };
        viewer.setPages(D.progress?.pages || []);
        syncHeader();
        runningCtrl.update(D);
      },
      onLog: payload => {
        if (dead || !D) return;
        const lines = Array.isArray(payload?.lines) ? payload.lines : (payload?.line ? [payload.line] : []);
        if (lines.length) {
          D.log_tail = [...(Array.isArray(D.log_tail) ? D.log_tail : []), ...lines].slice(-250);
          runningCtrl.appendLogs(D.log_tail);
        }
      },
      onFinding: payload => {
        if (dead || !D) return;
        if (Array.isArray(payload?.live)) {
          D.live = payload.live;
          viewer.setFindings(D.live, null);
          runningCtrl.updateLive(D.live);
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
      viewer.setFindings(D.findings || D.live || [], findingsPanel.getSelected(), [...(D.verify_items || []), ...(D.ai_excluded || [])]);
      syncHeader();
      syncSide();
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
        titleEl.textContent = '无法加载核查任务';
        loadingPane.hidden = true;
        failedPane.hidden = false;
        set(failedPane, h('div.note.err', h('h2', '加载任务失败'), h('p.small', e.message)));
      }
    }
  }

  // Global keyboard shortcuts
  const onKeyDown = e => {
    if (!D || document.querySelector('dialog[open]')) return;
    // ⌘F / Ctrl+F searches the paper (pages are images the browser cannot search). Pressing it again while the
    // PDF search box is focused falls through to the browser's own find, e.g. for the right-hand panel.
    if ((e.metaKey || e.ctrlKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === 'f' && D.progress?.pages?.length) {
      if (viewer.findOpen() && viewer.findFocused()) return;
      e.preventDefault();
      viewer.openFind();
      return;
    }
    if (/INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
    if (e.key === 'Escape' && findingsPanel.getSelected()) {
      findingsPanel.select(null, false);
      viewer.setSelected(null, false);
      return;
    }
    if (e.key === 'ArrowLeft') { e.preventDefault(); viewer.goToPage(viewer.curPage() - 1); return; }
    if (e.key === 'ArrowRight') { e.preventDefault(); viewer.goToPage(viewer.curPage() + 1); return; }
    if (e.key === '/' && tab === 'issues' && !findingsPanel.el.hidden) {
      e.preventDefault();
      findingsPanel.focusSearch();
      return;
    }
    if ((e.key === 'j' || e.key === 'k') && tab === 'issues' && !findingsPanel.el.hidden) {
      e.preventDefault();
      findingsPanel.step(e.key === 'j' ? 1 : -1);
    }
  };
  document.addEventListener('keydown', onKeyDown);

  loadEnv(false).catch(() => null);
  await loadFull();

  return () => {
    dead = true;
    stopEvents?.();
    clearInterval(tickTimer);
    exportMenu?.destroy();
    moreMenu?.destroy();
    findingsPanel.destroy();
    attestPanel.destroy();
    viewer.destroy();
    chat.destroy();
    document.removeEventListener('keydown', onKeyDown);
  };
}

// ------------------------------------------------------------------ Calm In-Place Running Controller
function createRunningController({ onPickLive }) {
  let lastStepsSig = '';
  let lastLiveSig = '';
  let lastStepperMode = '';
  let selLiveFp = null;

  const titleEl = h('h2.grow', '正在启动核查任务…');
  const timerEl = h('span.sub.small.num', '');
  const barFill = h('i', { style: 'width:5%' });
  const subEl = h('p.sub.xs', { style: 'margin-top:.4rem' }, '正在准备运行环境，请稍候…');
  const stepperEl = h('div.stepper');
  const runCard = h('div.run-card',
    h('div.row', { style: 'align-items:baseline' }, titleEl, timerEl),
    h('div.bar', { style: 'margin:.58rem 0 0' }, barFill),
    subEl,
    stepperEl
  );

  const checkDot = h('span.dot.spin');
  const checkTitle = h('span.grow', '程序规则取证');
  const checkListEl = h('div', { style: 'margin-top:.45rem' });
  const checkBox = h('details.log-details', { open: true, hidden: true },
    h('summary', checkDot, checkTitle, h('span.faint.xs', '收起 / 展开')),
    checkListEl
  );

  const liveHeading = h('h3', { style: 'margin:.95rem 0 .4rem', hidden: true });
  const liveListEl = h('div');

  const logPre = h('pre.log-box', '等待进程输出日志…');
  const logBox = h('details.log-details', { open: false },
    h('summary', h('span.grow', '查看底层日志'), h('span.faint.xs', '展开 ▾')),
    logPre
  );

  const root = h('div.pane', runCard, checkBox, liveHeading, liveListEl, logBox);

  function setElapsed(sec) {
    timerEl.textContent = fmtDuration(sec) || '0s';
  }

  function appendLogs(logTail) {
    const text = Array.isArray(logTail) ? logTail.join('\n') : String(logTail || '');
    const stick = logBox.open && (logPre.scrollHeight - logPre.scrollTop - logPre.clientHeight < 48);
    logPre.textContent = text || '等待进程输出日志…';
    if (stick) logPre.scrollTop = logPre.scrollHeight;
  }

  function updateLive(live) {
    const list = Array.isArray(live) ? live : [];
    const sig = JSON.stringify(list.map(f => [f.fingerprint, f.severity, f.title]));
    if (sig === lastLiveSig) return;
    lastLiveSig = sig;

    if (!list.length) {
      liveHeading.hidden = true;
      set(liveListEl);
      return;
    }
    liveHeading.hidden = false;
    liveHeading.textContent = `已初步发现 (${list.length})`;
    const sorted = [...list].sort((a, b) => (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9));
    set(liveListEl,
      sorted.map(f => {
        const sm = SEV_META[f.severity] || { cls: f.severity || 'INFO' };
        return h(`article.iss.sev-${sm.cls}` + (selLiveFp === f.fingerprint ? '.sel' : ''), { dataset: { fp: f.fingerprint } },
          h('button.iss-h', {
            type: 'button',
            onclick: () => onPickLive?.(f),
          },
            h('span.sv.' + sm.cls, sevLabel(f.severity)),
            h('div.iss-title', f.title),
            h('span.iss-page', f.locate?.[0]?.page ? `p.${f.locate[0].page}` : '')));
      })
    );
  }

  function highlightLive(fp) {
    selLiveFp = fp;
    liveListEl.querySelectorAll('.iss').forEach(el => {
      el.classList.toggle('sel', el.dataset.fp === fp);
    });
  }

  function update(D) {
    const j = D.job || {};
    const pg = D.progress || {};
    const mode = j.mode || 'full';
    const stages = pipelineSteps(mode);
    const activeStage = pg.stage || j.stage || (j.state === 'queued' ? 'queued' : 'render');
    const curIdx = j.state === 'queued' ? -1 : stageStepIndex(activeStage, mode);
    const steps = pg.steps || [];
    const doneSteps = steps.filter(s => s.state && s.state !== 'wait' && s.state !== 'running').length;

    const queueAhead = Number(j.queue_ahead || 0);
    if (j.state === 'queued') {
      titleEl.textContent = queueAhead > 0 ? '排队等待执行…' : '正在启动核查任务…';
      subEl.textContent = queueAhead > 0
        ? `前方还有 ${queueAhead} 篇任务排队，轮到后将自动开始核查。`
        : '正在分配检查引擎并解析 PDF，通常几秒内开始。';
    } else {
      titleEl.textContent = `正在执行${humanMode(mode)}`;
      const stageText = humanStageLabel(activeStage);
      subEl.textContent = pg.agent?.act
        ? `${stageText} · ${pg.agent.act}`
        : `${stageText} · 左侧页面就绪后可随时预览原文。`;
    }

    const totalStages = Math.max(1, stages.length - 1);
    const pct = typeof pg.percent === 'number'
      ? Math.max(4, Math.min(99, pg.percent))
      : (j.state === 'queued' ? 5 : Math.max(8, Math.min(95, (curIdx / totalStages) * 80 + (steps.length ? (doneSteps / steps.length) * 18 : 0))));
    barFill.style.width = `${pct}%`;

    const started = pg.started || j.started || j.created;
    if (started) setElapsed(Math.max(0, Math.floor(Date.now() / 1000 - started)));

    if (lastStepperMode !== mode) {
      lastStepperMode = mode;
      set(stepperEl, stages.map(([, label], idx) => h('div.step-node', `${idx + 1}. ${label}`)));
    }
    stepperEl.querySelectorAll('.step-node').forEach((node, idx) => {
      node.classList.toggle('done', idx < curIdx);
      node.classList.toggle('now', idx === curIdx);
    });

    if (steps.length > 0) {
      checkBox.hidden = false;
      checkDot.className = 'dot ' + (doneSteps === steps.length ? 'ok' : 'spin');
      checkTitle.textContent = `程序规则取证 (${doneSteps}/${steps.length})`;
      const sSig = JSON.stringify(steps);
      if (sSig !== lastStepsSig) {
        lastStepsSig = sSig;
        set(checkListEl, steps.map(s => {
          const ic = { ok: '✓', partial: '△', error: '✕', skipped: '–', running: '…', wait: '○' }[s.state] || '○';
          const label = CHECK_ZH[s.id] || s.name || s.id;
          return h('div.tick-row',
            h('i.tick-icon.' + (s.state || 'skipped'), ic),
            h('div', h('span', label), s.note && h('span.sub.xs', ` · ${s.note}`)),
            h('span.faint.xs.num', s.n > 0 ? `${s.n} 处` : ''));
        }));
      }
    } else {
      checkBox.hidden = true;
    }

    updateLive(D.live || []);
    appendLogs(D.log_tail);
  }

  return { el: root, update, appendLogs, updateLive, highlightLive, setElapsed };
}
