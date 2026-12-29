// Home (#/): upload card (file → mode → start) with optional settings, sample papers, and audit history.
import { Env, api, busy, loadEnv, modal, toast } from './api.js';
import { openBenchmarkModal, topbar } from './chrome.js';
import {
  EXAMPLE_META, STATE_META, fmtBytes, fmtDuration, h, humanHarness, humanMode,
  humanSource, popMenu, readinessMeta, render, set, when,
} from './dom.js';

const MAX_BYTES = 80 * 1024 * 1024;

export async function dashboardView(opts = {}) {
  let jobs = [];
  let examples = [];
  let envInfo = Env.harnesses || null;

  // Hero Upload & Config State
  let file = null;
  let mode = 'full'; // 'full' | 'program_only' | 'citation_only'
  let harness = '';
  let model = '';
  let online = true;
  let customTitle = '';
  let advOpen = false;

  // History Filter State
  let histFilter = 'all'; // 'all' | 'running' | 'done' | 'failed'
  let histQuery = '';

  let dead = false;
  let pollTimer = null;
  let lastJobsSig = '';
  const cleanups = [];

  const nav = topbar();
  cleanups.push(() => nav._cleanup?.());

  const heroBox = h('section.hero-card');
  const demoBox = h('section');
  const histSection = h('section');
  const histBarWrap = h('div.hist-bar');
  const histListWrap = h('div');
  // While a file is dragged over the page, the whole viewport is the drop target: frame it, don't show a box
  // that looks like the only place to drop.
  const dropOverlay = h('div.drop-overlay', { hidden: true },
    h('div.drop-overlay-msg',
      h('b', '在页面任意位置松开，即可载入论文 PDF'),
      h('span', '支持 LaTeX / Word 导出与扫描件，最大 80 MB')));

  const page = h('main.page', heroBox, demoBox, histSection);
  render(nav, page, dropOverlay);

  // Page-wide drag-and-drop. Visibility follows dragover with a short timeout instead of counting
  // dragenter/dragleave, which browsers report inconsistently (Safari in particular).
  const acceptPdf = f => {
    if (!f) return;
    if (!/\.pdf$/i.test(f.name) && f.type !== 'application/pdf') {
      toast('仅支持 PDF 格式文件 (.pdf)', true);
      return;
    }
    if (f.size > MAX_BYTES) {
      toast('PDF 超过 80 MB 上限，请压缩图片后再试', true);
      return;
    }
    file = f;
    paintHero();
    toast(`已载入「${f.name}」，点击开始核查即可运行`);
  };
  let hideTimer = 0;
  const isFileDrag = e => Array.from(e.dataTransfer?.types || []).some(t => t === 'Files' || t === 'public.file-url' || t === 'application/x-moz-file');
  const hideOverlay = () => { clearTimeout(hideTimer); dropOverlay.hidden = true; };
  const onWinDragOver = e => {
    if (!isFileDrag(e)) return;
    e.preventDefault();
    if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
    dropOverlay.hidden = false;
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hideOverlay, 700);   // browsers repeat dragover only every ~350 ms while the mouse is still
  };
  const onWinDrop = e => {
    if (!isFileDrag(e) && !e.dataTransfer?.files?.length) return;
    e.preventDefault();
    hideOverlay();
    acceptPdf(e.dataTransfer?.files?.[0]);
  };
  window.addEventListener('dragenter', onWinDragOver);
  window.addEventListener('dragover', onWinDragOver);
  window.addEventListener('drop', onWinDrop);
  window.addEventListener('dragend', hideOverlay);
  cleanups.push(() => {
    hideOverlay();
    window.removeEventListener('dragenter', onWinDragOver);
    window.removeEventListener('dragover', onWinDragOver);
    window.removeEventListener('drop', onWinDrop);
    window.removeEventListener('dragend', hideOverlay);
  });

  const aiHarnesses = () => (envInfo?.harnesses || []).filter(x => x.id !== 'program_only');
  const pickDefaultHarness = () => {
    const list = aiHarnesses();
    const chosen = list.find(x => x.id === envInfo?.default_harness && x.available)
      || list.find(x => x.available)
      || list[0];
    if (chosen && !harness) {
      harness = chosen.id;
      model = chosen.default_model || '';
    }
    if (list.length && !list.some(x => x.available) && mode === 'full') {
      mode = 'program_only';
    }
  };

  // ------------------------------------------------------------------ Hero Upload Card
  const doStartAudit = async btn => {
    await busy(btn, async () => {
      if (!file) throw new Error('请先拖入或选择一篇论文 PDF');
      const fd = new FormData();
      fd.append('file', file);
      fd.append('mode', mode);
      fd.append('harness', mode === 'full' ? (harness || 'codex') : 'program_only');
      if (mode === 'full' && model.trim()) fd.append('model', model.trim());
      fd.append('online', (mode === 'citation_only' || online) ? '1' : '0');
      if (customTitle.trim()) fd.append('title', customTitle.trim());
      const r = await api('/jobs', fd);
      toast('核查已开始');
      location.hash = '#/jobs/' + encodeURIComponent(r.id);
    });
  };

  const MODES = [
    ['full', '深度审稿', '程序取证 + AI 通读全文，覆盖数值、图像、引用与论证逻辑，约 3–10 分钟'],
    ['program_only', '快速体检', '21 项程序化取证，不调用 AI，约 1 分钟'],
    ['citation_only', '只查参考文献', '核验每条参考文献是否真实存在、信息是否一致、是否已撤稿'],
  ];

  function paintHero() {
    const list = aiHarnesses();
    const readyList = list.filter(x => x.available);
    const unavailList = list.filter(x => !x.available);
    const curH = list.find(x => x.id === harness);
    const anyAiReady = readyList.length > 0;
    const effOnline = mode === 'citation_only' ? true : online;
    const readyToSubmit = !!file && (mode !== 'full' || !curH || curH.available);

    const fileInput = h('input', { type: 'file', accept: 'application/pdf,.pdf' });
    fileInput.onchange = () => acceptPdf(fileInput.files?.[0]);

    const drop = h('label.dropzone' + (file ? '.has' : ''), fileInput,
      file
        ? h('div.row',
            h('span.file-ic', 'PDF'),
            h('div.grow',
              h('b.trunc', { style: 'display:block' }, file.name),
              h('div.sub.xs.num', fmtBytes(file.size))),
            h('span.linkbtn.xs', '更换'),
            h('button.btn.quiet.xs', {
              type: 'button',
              onclick: e => { e.preventDefault(); e.stopPropagation(); file = null; paintHero(); },
            }, '移除'))
        : h('div',
            h('div.drop-icon', '↑'),
            h('div', { style: 'font-weight:620;font-size:1rem' }, '拖入论文 PDF，或点击选择'),
            h('p.sub.xs', { style: 'margin-top:.25rem' }, '支持 LaTeX / Word 导出及扫描件，最大 80 MB')));
    // The window-level handler accepts the drop; the box only highlights.
    drop.ondragover = () => drop.classList.add('over');
    drop.ondragleave = () => drop.classList.remove('over');
    drop.ondrop = () => drop.classList.remove('over');

    const modeDesc = MODES.find(([k]) => k === mode)?.[2] || '';
    const settingSummary = [
      mode === 'full' && `AI 引擎：${humanHarness(harness, model)}`,
      mode !== 'citation_only' && (effOnline ? '联网核验文献' : '离线模式'),
    ].filter(Boolean).join(' · ');

    const advDrawer = advOpen && h('div.adv-drawer',
      mode === 'full' && h('div.col', { style: 'gap:.45rem' },
        h('span.adv-label', 'AI 引擎'),
        readyList.length > 0
          ? h('div.engine-grid', readyList.map(x =>
              h('button.eng-card' + (harness === x.id ? '.sel' : ''), {
                type: 'button',
                title: [x.name || x.id, x.version, x.note].filter(Boolean).join(' · '),
                onclick: () => { harness = x.id; model = x.default_model || ''; paintHero(); },
              }, h('b', humanHarness(x.id, harness === x.id ? (model || x.default_model) : x.default_model)),
                 x.default_model && h('small', x.default_model))))
          : h('div.note.warn.small', '没有可用的 AI 引擎，目前只能使用「快速体检」或「只查参考文献」。'),
        unavailList.length > 0 && h('div.faint.xs', `未就绪：${unavailList.map(x => humanHarness(x.id, x.default_model)).join('、')}（右上角「审查引擎」可查看原因）`)),
      h('div.adv-two',
        mode === 'full' && h('label.f',
          h('span', '模型'),
          h('input', {
            type: 'text',
            value: model,
            placeholder: curH?.default_model ? `默认 ${curH.default_model}` : '使用默认模型',
            oninput: e => { model = e.target.value; },
          }),
          curH?.models?.length > 1 && h('div.chips', { style: 'margin-top:.38rem' },
            curH.models.map(m => h('button.chip' + (model === m ? '.on' : ''), {
              type: 'button',
              onclick: () => { model = m; paintHero(); },
            }, m)))),
        h('label.f',
          h('span', '报告标题'),
          h('input', {
            type: 'text',
            value: customTitle,
            placeholder: '默认取 PDF 首页标题',
            oninput: e => { customTitle = e.target.value; },
          }))),
      mode !== 'citation_only' && h('label.check.small',
        h('input', {
          type: 'checkbox',
          checked: !effOnline,
          onchange: e => { online = !e.target.checked; paintHero(); },
        }),
        h('span',
          h('b', '离线模式'),
          h('span.faint.xs', { style: 'display:block' },
            '默认会把参考文献的题名、作者发到学术数据库核对（不上传正文）。稿件高度保密时可勾选，但将无法核验文献真伪。'))));

    set(heroBox,
      h('div.hero-head',
        h('h1', '投稿前，先查一遍论文的可信度'),
        h('p', '自动复算表格数字、检测伪造曲线与图像复用、核验参考文献真伪，并在 PDF 原文上标出每处证据。')),
      drop,
      h('div.mode-row',
        h('div.seg', { role: 'radiogroup', 'aria-label': '核查方式' },
          MODES.map(([k, label]) => {
            const dis = k === 'full' && !anyAiReady;
            return h('button' + (mode === k ? '.on' : ''), {
              type: 'button',
              role: 'radio',
              'aria-checked': String(mode === k),
              disabled: dis,
              title: dis ? '没有可用的 AI 引擎' : '',
              onclick: () => { mode = k; paintHero(); },
            }, label);
          })),
        h('span.grow'),
        h('button.btn.pri.lg', {
          type: 'button',
          disabled: !readyToSubmit,
          title: file ? '' : '请先选择 PDF',
          onclick: e => doStartAudit(e.currentTarget),
        }, '开始核查')),
      h('div.mode-desc',
        h('span', modeDesc),
        settingSummary && h('span.faint', ' · ' + settingSummary),
        h('button.linkbtn.xs', {
          type: 'button',
          'aria-expanded': String(advOpen),
          onclick: () => { advOpen = !advOpen; paintHero(); },
        }, advOpen ? '收起设置' : '设置')),
      advDrawer);
  }

  // ------------------------------------------------------------------ Built-in Demo Strip (2x2 grid)
  const runExample = async (sample, btn) => {
    await busy(btn, async () => {
      const fd = new FormData();
      fd.append('benchmark_id', sample.id);
      fd.append('mode', 'program_only');
      fd.append('harness', 'program_only');
      fd.append('online', '1');
      const r = await api('/jobs', fd);
      toast(`已启动「${sample.title || sample.id}」快速体验`);
      location.hash = '#/jobs/' + encodeURIComponent(r.id);
    });
  };

  function paintDemos() {
    if (!examples.length) {
      set(demoBox);
      return;
    }
    set(demoBox,
      h('div.sec-head',
        h('h2', '没有论文？试试样例', h('span.faint.xs', { style: 'font-weight:450' }, '快速体检，约 1 分钟')),
        h('button.linkbtn.xs', { type: 'button', onclick: openBenchmarkModal }, '更多评测论文 →')),
      h('div.demo-grid', examples.map(item => {
        const meta = EXAMPLE_META[item.id] || {};
        const title = item.title || meta.title || item.filename;
        const desc = item.description || meta.description || '';
        const existing = jobs.find(j => j.benchmark_id === item.id && j.state === 'done');
        return h('article.demo-card',
          h('h3', title),
          h('p', desc),
          h('div.demo-foot',
            existing
              ? [
                  h('a.btn.soft.xs', { href: '#/jobs/' + encodeURIComponent(existing.id) }, '查看报告'),
                  h('button.linkbtn.xs', { type: 'button', onclick: e => runExample(item, e.currentTarget) }, '重新运行'),
                ]
              : h('button.btn.xs', { type: 'button', onclick: e => runExample(item, e.currentTarget) }, '运行样例')));
      })));
  }

  // ------------------------------------------------------------------ Clean Audit History
  let rowMenuCleanups = [];
  const clearRowMenus = () => {
    rowMenuCleanups.forEach(fn => fn());
    rowMenuCleanups = [];
  };
  cleanups.push(clearRowMenus);

  const confirmDelete = job => {
    modal('删除核查记录',
      h('div.col',
        h('p', `确定删除「${job.title || job.filename || job.id}」？`),
        h('p.sub.small', '将同时清理本次核查的报告、页面图与对话记录。')),
      close => h('button.btn.warn', {
        type: 'button',
        onclick: e => busy(e.target, async () => {
          await api(`/jobs/${encodeURIComponent(job.id)}`, undefined, 'DELETE');
          close();
          toast('已删除记录');
          await refreshJobs(true);
        }),
      }, '确认删除'));
  };

  const retryJob = async job => {
    try {
      await api(`/jobs/${encodeURIComponent(job.id)}/retry`, {});
      toast('已重新启动核查');
      await refreshJobs(true);
    } catch (e) {
      toast(e.message, true);
    }
  };

  const histSearchIn = h('input.hist-search', {
    type: 'search',
    placeholder: '搜索论文标题或文件名…',
    'aria-label': '搜索历史核查记录',
    oninput: e => { histQuery = e.target.value; paintHistoryList(); },
  });
  const histFilterPills = h('div.chips');

  set(histSection,
    h('div.sec-head', h('h2', '最近核查')),
    h('div.hist-bar', histFilterPills, histSearchIn),
    histListWrap
  );

  function paintHistoryFilters() {
    const runningN = jobs.filter(j => ['queued', 'running'].includes(j.state)).length;
    const doneN = jobs.filter(j => j.state === 'done').length;
    const errN = jobs.filter(j => ['failed', 'cancelled'].includes(j.state)).length;

    set(histFilterPills,
      [
        ['all', '全部', jobs.length],
        ['running', '进行中', runningN],
        ['done', '已完成', doneN],
        ['failed', '异常', errN],
      ].map(([k, label, n]) =>
        h('button.chip' + (histFilter === k ? '.on' : ''), {
          type: 'button',
          onclick: () => { histFilter = k; paintHistoryFilters(); paintHistoryList(); },
        }, `${label} ${n}`))
    );
  }

  function paintHistoryList() {
    clearRowMenus();
    if (!jobs.length) {
      set(histListWrap, h('div.card.empty',
        h('h3', '还没有核查记录'),
        h('p', '在上方拖入一篇论文 PDF，或运行一个样例看看效果。')));
      return;
    }

    const kw = histQuery.trim().toLowerCase();
    const filtered = jobs.filter(j => {
      if (histFilter === 'running' && !['queued', 'running'].includes(j.state)) return false;
      if (histFilter === 'done' && j.state !== 'done') return false;
      if (histFilter === 'failed' && !['failed', 'cancelled'].includes(j.state)) return false;
      if (!kw) return true;
      return [j.title, j.filename, j.benchmark_id, humanSource(j)]
        .some(v => String(v || '').toLowerCase().includes(kw));
    });

    if (!filtered.length) {
      set(histListWrap, h('div.card.empty',
        h('h3', '没有符合条件的记录'),
        h('p', '尝试清空搜索词或切换到其他状态筛选。')));
      return;
    }

    set(histListWrap, h('div.card.job-list', filtered.map(j => {
      const running = ['queued', 'running'].includes(j.state);
      const st = STATE_META[j.state] || { label: j.state, cls: '' };
      const rd = readinessMeta(j.readiness, j.counts);
      const srcLabel = humanSource(j);
      const c = j.counts || {};
      const dur = !running ? fmtDuration(j.duration_sec) : '';
      const openHref = '#/jobs/' + encodeURIComponent(j.id);

      const sevParts = [];
      if ((c.BLOCKER || 0) > 0) sevParts.push(h('span.s-bl', `底线 ${c.BLOCKER}`));
      if ((c.HIGH || 0) > 0) sevParts.push(h('span.s-hi', `高危 ${c.HIGH}`));
      if ((c.MEDIUM || 0) > 0) sevParts.push(h('span.s-md', `需核对 ${c.MEDIUM}`));
      if (!sevParts.length && (c.LOW || 0) > 0) sevParts.push(h('span', `轻微 ${c.LOW}`));

      const moreBtn = h('button.btn.quiet.sm.icon', { type: 'button', title: '更多操作', 'aria-label': '更多操作' }, '⋯');
      const moreMenu = popMenu(moreBtn, close => [
        running
          ? h('button.pop-item.danger', {
              type: 'button',
              onclick: async () => {
                close();
                await api(`/jobs/${encodeURIComponent(j.id)}/cancel`, {});
                toast('已取消任务');
                await refreshJobs(true);
              },
            }, '取消核查')
          : h('button.pop-item', {
              type: 'button',
              onclick: () => { close(); retryJob(j); },
            }, '重新核查'),
        h('div.pop-div'),
        h('button.pop-item.danger', {
          type: 'button',
          onclick: () => { close(); confirmDelete(j); },
        }, '删除记录'),
      ]);
      rowMenuCleanups.push(moreMenu.destroy);

      return h('article.job-row', { onclick: e => { if (!e.target.closest('.job-actions')) location.hash = openHref; } },
        h('div.job-main', {
          tabIndex: 0,
          role: 'link',
          onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); location.hash = openHref; } },
        },
          h('div.row', { style: 'gap:.4rem' },
            h('span.job-title', j.title || j.filename || `论文 ${j.id}`),
            srcLabel && h('span.badge.muted', srcLabel)),
          h('div.job-meta',
            j.pages ? h('span.num', `${j.pages} 页`) : null,
            h('span', humanMode(j.mode)),
            j.mode === 'full' && h('span', humanHarness(j.harness, j.model)),
            dur && h('span.num', dur),
            h('span.num', when(j.created)))),

        h('div.row', { style: 'gap:.6rem;justify-content:flex-end' },
          j.state === 'done'
            ? [
                sevParts.length > 0 && h('div.job-sev-line.num',
                  sevParts.flatMap((el, idx) => idx ? [h('span.faint', '·'), el] : [el])),
                h('span.badge.' + rd.cls, rd.label),
              ]
            : h('span.badge.' + (running ? 'info' : j.state === 'failed' ? 'bad' : 'muted'),
                h('span.dot.' + (running ? 'spin' : j.state === 'failed' ? 'err' : '')),
                running ? (j.queue_ahead > 0 ? `排队中 (前有 ${j.queue_ahead} 篇)` : st.label) : st.label)),

        h('div.job-actions', moreMenu.wrap)
      );
    })));
  }

  // ------------------------------------------------------------------ Data Loading
  async function refreshJobs(force = false) {
    try {
      const res = await api('/jobs');
      if (dead) return;
      const next = Array.isArray(res) ? res : (res.jobs || []);
      const sig = JSON.stringify(next);
      if (force || sig !== lastJobsSig) {
        lastJobsSig = sig;
        jobs = next;
        paintDemos();
        paintHistoryFilters();
        paintHistoryList();
      }
      clearTimeout(pollTimer);
      if (jobs.some(j => ['queued', 'running'].includes(j.state))) {
        pollTimer = setTimeout(() => refreshJobs(false), 3000);
      }
    } catch (e) {
      if (!dead && !jobs.length) {
        set(histListWrap, h('div.card.empty',
          h('h3', '无法加载历史记录'),
          h('p', e.message),
          h('p', { style: 'margin-top:.85rem' }, h('button.btn.sm', { type: 'button', onclick: () => refreshJobs(true) }, '重试'))));
      }
    }
  }

  paintHero();
  set(histListWrap, h('div.card', { style: 'padding:1.1rem' },
    h('div.skel', { style: 'height:46px;margin-bottom:8px' }),
    h('div.skel', { style: 'height:46px' })));

  await Promise.all([
    loadEnv(false).then(info => {
      if (dead) return;
      envInfo = info;
      pickDefaultHarness();
      paintHero();
    }).catch(() => null),
    api('/benchmarks').then(res => {
      if (dead) return;
      const all = Array.isArray(res) ? res : (res.samples || []);
      examples = all.filter(x => String(x.id || '').startsWith('example:'));
      paintDemos();
    }).catch(() => null),
    refreshJobs(true),
  ]);

  if (opts.openBenchmarks) openBenchmarkModal();

  return () => {
    dead = true;
    clearTimeout(pollTimer);
    cleanups.forEach(fn => fn());
  };
}
