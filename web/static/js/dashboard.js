// Unified Frictionless Home (#/):
// Direct Drag-Drop Hero + Smart Defaults + Collapsible Advanced Settings + 3-Card Demo Strip + Clean Audit History.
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
  const dropOverlay = h('div.drop-overlay', { hidden: true },
    h('div.drop-overlay-box',
      h('h2', { style: 'color:var(--brand)' }, '松开鼠标即可载入论文 PDF'),
      h('p.sub.small', { style: 'margin-top:.3rem' }, '支持 LaTeX / Word 导出与扫描件，最大 80 MB')));

  const page = h('main.page', heroBox, demoBox, histSection);
  render(nav, page, dropOverlay);

  // Page-wide drag-and-drop overlay
  let dragDepth = 0;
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
  const onWinDragEnter = e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
    dragDepth++;
    dropOverlay.hidden = false;
  };
  const onWinDragOver = e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    e.preventDefault();
  };
  const onWinDragLeave = e => {
    if (!e.dataTransfer?.types?.includes('Files')) return;
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dropOverlay.hidden = true;
  };
  const onWinDrop = e => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    dragDepth = 0;
    dropOverlay.hidden = true;
    acceptPdf(e.dataTransfer.files[0]);
  };
  window.addEventListener('dragenter', onWinDragEnter);
  window.addEventListener('dragover', onWinDragOver);
  window.addEventListener('dragleave', onWinDragLeave);
  window.addEventListener('drop', onWinDrop);
  cleanups.push(() => {
    window.removeEventListener('dragenter', onWinDragEnter);
    window.removeEventListener('dragover', onWinDragOver);
    window.removeEventListener('dragleave', onWinDragLeave);
    window.removeEventListener('drop', onWinDrop);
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
            h('div.grow', { style: 'min-width:0' },
              h('div.row', { style: 'gap:.4rem' },
                h('b.trunc', file.name),
                h('span.badge.ok', '已就绪')),
              h('div.sub.xs.num', { style: 'margin-top:.16rem' }, `${fmtBytes(file.size)} · 支持 LaTeX / Word / 扫描件`)),
            h('span.linkbtn', '更换文件'),
            h('button.btn.quiet.xs', {
              type: 'button',
              onclick: e => { e.preventDefault(); e.stopPropagation(); file = null; paintHero(); },
            }, '移除'))
        : h('div',
            h('div.drop-icon', '↑'),
            h('div', { style: 'font-weight:620;font-size:1.02rem' }, '拖拽待投稿论文 PDF 到此处，或点击选择文件'),
            h('p.sub.xs', { style: 'margin-top:.28rem' }, '支持 LaTeX / Word 导出及扫描版 PDF（最大 80 MB）· 可直接拖入页面任意位置'))
    );
    drop.ondragover = e => { e.preventDefault(); drop.classList.add('over'); };
    drop.ondragleave = () => drop.classList.remove('over');
    drop.ondrop = e => { e.preventDefault(); e.stopPropagation(); drop.classList.remove('over'); acceptPdf(e.dataTransfer?.files?.[0]); };

    const engineSummary = mode === 'full'
      ? `引擎：${humanHarness(harness, model)} · 联网查重：${effOnline ? '开' : '关'}`
      : mode === 'citation_only'
        ? '联网核验参考文献真实性'
        : `纯规则体检 · 联网查重：${effOnline ? '开' : '关'}`;

    const advDrawer = advOpen && h('div.adv-drawer',
      mode === 'full' && h('div.col', { style: 'gap:.48rem' },
        h('span.xs', { style: 'font-weight:620;color:var(--sub)' },
          readyList.length > 0 ? `选择 AI 审稿引擎（已检测到 ${readyList.length} 个可用）` : 'AI 审稿引擎'),
        readyList.length > 0
          ? h('div.engine-grid',
              readyList.map(x => {
                const sel = harness === x.id;
                const effM = sel ? (model || x.default_model) : x.default_model;
                const tip = `${x.name || x.id}${x.version ? ' · ' + x.version : ''}${x.note ? ' · ' + x.note : ''}`;
                return h('button.eng-card' + (sel ? '.sel' : ''), {
                  type: 'button',
                  title: tip,
                  onclick: () => { harness = x.id; model = x.default_model || ''; paintHero(); },
                },
                  h('div.row', { style: 'justify-content:space-between;width:100%' },
                    h('b', humanHarness(x.id, effM)),
                    h('span.dot.ok')));
              }))
          : h('div.note.warn.small', '未检测到已配置的 AI 引擎，当前仅支持「快速体检（仅规则）」或「仅查参考文献」。'),
        unavailList.length > 0 && h('details.unavail-engines',
          h('summary',
            `未就绪引擎 (${unavailList.length})：${unavailList.map(x => humanHarness(x.id, x.default_model)).join(' · ')} — 点击查看启用方式 ▾`),
          h('div.col', { style: 'gap:.32rem;margin-top:.42rem' },
            unavailList.map(x =>
              h('div.unavail-row',
                h('span.dot.err'),
                h('b.small', humanHarness(x.id, x.default_model)),
                h('span.sub.xs', x.note || '当前环境未启用')))))),
      h('div.adv-two',
        mode === 'full' && h('label.f',
          h('span', '指定模型（可选）'),
          h('input', {
            type: 'text',
            value: model,
            placeholder: curH?.default_model ? `默认：${curH.default_model}` : '留空使用默认模型',
            oninput: e => {
              model = e.target.value;
              const sm = heroBox.querySelector('.smart-meta');
              if (sm && mode === 'full') sm.textContent = `引擎：${humanHarness(harness, model)} · 联网查重：${effOnline ? '开' : '关'}`;
            },
          }),
          curH?.models?.length > 1 && h('div.chips', { style: 'margin-top:.38rem' },
            curH.models.map(m => h('button.chip' + (model === m ? '.on' : ''), {
              type: 'button',
              onclick: () => { model = m; paintHero(); },
            }, m)))),
        h('label.f',
          h('span', '自定义标题（可选）'),
          h('input', {
            type: 'text',
            value: customTitle,
            placeholder: '留空将自动从 PDF 首页提取标题',
            oninput: e => { customTitle = e.target.value; },
          }))),
      h('label.check.small',
        h('input', {
          type: 'checkbox',
          checked: !effOnline,
          disabled: mode === 'citation_only',
          onchange: e => { online = !e.target.checked; paintHero(); },
        }),
        h('span',
          h('b', { style: 'font-size:.88rem' }, '离线隐私模式（不向外部书目库发送参考文献标题）'),
          h('span.faint.xs', { style: 'display:block' },
            '默认开启联网参考文献核验（仅发送文献题名与作者元数据，绝不上传论文正文）；处理高度机密未公开稿件时可勾选离线模式。')))
    );

    set(heroBox,
      h('div.hero-head',
        h('h1', '投稿前论文可信度核查'),
        h('p', '自动核验表格复算、曲线噪声、图像复用、虚假引用与前后论证一致性，并在原文 PDF 上精准标出证据。')),
      drop,
      h('div.smart-bar',
        h('div.seg', { role: 'radiogroup', 'aria-label': '核查深度' },
          [
            ['full', '深度审稿（程序 + AI）', !anyAiReady],
            ['program_only', '快速体检（仅规则）', false],
            ['citation_only', '仅查参考文献', false],
          ].map(([k, label, dis]) =>
            h('button' + (mode === k ? '.on' : ''), {
              type: 'button',
              disabled: dis,
              title: dis ? '当前未检测到可用 AI 引擎，可使用快速体检' : '',
              onclick: () => {
                mode = k;
                if (k === 'citation_only') online = true;
                paintHero();
              },
            }, label))),
        h('span.smart-meta', engineSummary),
        h('button.btn.quiet.sm', {
          type: 'button',
          'aria-expanded': String(advOpen),
          onclick: () => { advOpen = !advOpen; paintHero(); },
        }, advOpen ? '收起设置 ▴' : '高级设置 ▾'),
        h('span.grow'),
        h('button.btn.pri.lg', {
          type: 'button',
          disabled: !readyToSubmit,
          onclick: e => doStartAudit(e.target),
        }, '开始核查')),
      advDrawer
    );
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
        h('h2', '一键体验典型样例', h('span.faint.xs', { style: 'font-weight:450' }, '无版权风险的合成演示论文')),
        h('button.linkbtn.xs', { type: 'button', onclick: openBenchmarkModal }, '浏览全部评测集与样例库 →')),
      h('div.demo-grid', examples.map(item => {
        const meta = EXAMPLE_META[item.id] || {};
        const title = item.title || meta.title || item.filename;
        const desc = item.description || meta.description || '内置可信度核查演示论文。';
        const tags = (Array.isArray(item.tags) && item.tags.length) ? item.tags : (meta.tags || []);
        const existing = jobs.find(j => j.benchmark_id === item.id && j.state === 'done');
        const badgeLabel = meta.badge || (item.id.includes('04_') ? '书目专项样例' : item.id.includes('03_') ? '规范对照样本' : '演示样例');

        return h('article.demo-card',
          h('div.row', { style: 'justify-content:space-between' },
            h('span.badge.' + (item.id.includes('03_') ? 'ok' : 'warn'), badgeLabel),
            item.pages && h('span.faint.xs.num', `${item.pages} 页`)),
          h('h3', title),
          h('p', desc),
          tags.length > 0 && h('div.demo-tags', tags.slice(0, 4).map(t => h('span.badge.muted', t))),
          h('div.demo-foot',
            existing
              ? [
                  h('a.btn.soft.sm', { href: '#/jobs/' + encodeURIComponent(existing.id) }, '查看已有报告'),
                  h('button.btn.quiet.sm', { type: 'button', onclick: e => runExample(item, e.target) }, '重新试跑'),
                ]
              : h('button.btn.soft.sm', { style: 'width:100%', type: 'button', onclick: e => runExample(item, e.target) }, '一键快速体验'))
        );
      }))
    );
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
        h('p', '在上方拖入一篇论文 PDF，或点击任意「典型样例」卡片即可快速体验完整核查流程。')));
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
      if ((c.LOW || 0) > 0) sevParts.push(h('span', `轻微 ${c.LOW}`));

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

      return h('article.job-row',
        h('div.job-main', {
          tabIndex: 0,
          role: 'link',
          onclick: () => { location.hash = openHref; },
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

        h('div.job-actions',
          h('a.btn.sm' + (running ? '' : '.soft'), { href: openHref }, running ? '查看进度' : '打开审阅'),
          moreMenu.wrap)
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
