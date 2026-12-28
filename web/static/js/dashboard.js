// Dashboard view (#/): KPI strip, search + multi-filter job list, live polling, quick actions.
import { Env, api, busy, loadEnv, modal, toast } from './api.js';
import { topbar } from './chrome.js';
import { HARNESS_LABEL, MODE_LABEL, STATE_META, fmtDuration, h, render, set, when } from './dom.js';

const READINESS_MAP = {
  ready: { label: '可提交', cls: 'ok' },
  pass: { label: '可提交', cls: 'ok' },
  review: { label: '需复核', cls: 'warn' },
  attention: { label: '需修正', cls: 'warn' },
  block: { label: '存在高危/底线', cls: 'bad' },
  incomplete: { label: '存在覆盖缺口', cls: 'info' },
};

export async function dashboardView() {
  let jobs = [];
  let q = '';
  let stateF = 'all';
  let harnessF = '';
  let modeF = '';
  let dead = false;
  let timer = null;
  let lastSig = '';
  const nav = topbar('dashboard');

  const root = h('main.page');
  render(nav, root);

  const paintSkeleton = () => {
    set(root,
      h('div.row.wrap', h('h1.grow', '核查工作台'), h('a.btn.pri', { href: '#/new' }, '+ 新建核查')),
      h('div.kpi-grid', [1, 2, 3, 4].map(() => h('div.kpi', h('div.skel', { style: 'height:14px;width:45%' }), h('div.skel', { style: 'height:28px;width:35%;margin-top:10px' })))),
      h('div.card', { style: 'padding:1.2rem' }, h('div.skel', { style: 'height:56px;margin-bottom:10px' }), h('div.skel', { style: 'height:56px' }))
    );
  };
  paintSkeleton();

  const confirmDelete = job => {
    modal('删除核查记录',
      h('div.col',
        h('p', `确定删除「${job.title || job.filename || job.id}」？`),
        h('p.sub.small', '将同时清理本次核查的报告、页面图与对话记录（不会影响原始 benchmark 文件）。')),
      close => h('button.btn.warn', {
        type: 'button',
        onclick: e => busy(e.target, async () => {
          await api(`/jobs/${encodeURIComponent(job.id)}`, undefined, 'DELETE');
          close();
          toast('已删除');
          await refresh(true);
        }),
      }, '确认删除'));
  };

  const paint = () => {
    const keepFocus = document.activeElement?.dataset?.k === 'dash-q';
    const selPos = keepFocus ? document.activeElement.selectionStart : null;

    const kw = q.trim().toLowerCase();
    const match = j => {
      if (stateF === 'running' && !['queued', 'running'].includes(j.state)) return false;
      if (stateF === 'done' && j.state !== 'done') return false;
      if (stateF === 'failed' && !['failed', 'cancelled'].includes(j.state)) return false;
      if (harnessF && j.harness !== harnessF) return false;
      if (modeF && j.mode !== modeF) return false;
      if (!kw) return true;
      return [j.title, j.filename, j.id, j.benchmark_id, j.harness, j.model]
        .some(v => String(v || '').toLowerCase().includes(kw));
    };

    const filtered = jobs.filter(match);
    const runningN = jobs.filter(j => ['queued', 'running'].includes(j.state)).length;
    const highN = jobs.reduce((acc, j) => acc + (j.counts?.HIGH || 0) + (j.counts?.BLOCKER || 0), 0);
    const reqCorrN = jobs.reduce((acc, j) => acc + (j.counts?.requires_correction || 0), 0);
    const availHarnesses = (Env.harnesses?.harnesses || []).filter(x => x.id !== 'program_only' && x.available).length;
    const totalHarnesses = (Env.harnesses?.harnesses || []).filter(x => x.id !== 'program_only').length || 4;
    const usedHarnesses = [...new Set(jobs.map(j => j.harness).filter(Boolean))];

    const kpis = h('div.kpi-grid',
      h('div.kpi',
        h('div.kpi-label', '累计核查任务'),
        h('div.kpi-val', String(jobs.length)),
        h('div.kpi-sub', `已完成 ${jobs.filter(j => j.state === 'done').length} 篇`)),
      h('div.kpi',
        h('div.kpi-label', '队列 / 进行中'),
        h('div.kpi-val.brand', String(runningN)),
        h('div.kpi-sub', runningN ? '实时轮询状态中' : '当前无运行任务')),
      h('div.kpi',
        h('div.kpi-label', '高危 / 需修正项'),
        h('div.kpi-val.high', String(reqCorrN || highN)),
        h('div.kpi-sub', `底线+高危 ${highN} 条 · 需修正 ${reqCorrN} 条`)),
      h('div.kpi',
        h('div.kpi-label', '可用 AI Harness'),
        h('div.kpi-val', `${availHarnesses}/${totalHarnesses}`),
        h('div.kpi-sub', Env.harnesses?.dblp_available ? '本地 DBLP 已就绪' : '可在线或离线扫描'))
    );

    const toolbar = h('div.toolbar',
      h('div.chips',
        [['all', '全部', jobs.length],
         ['running', '进行中', runningN],
         ['done', '已完成', jobs.filter(j => j.state === 'done').length],
         ['failed', '失败 / 取消', jobs.filter(j => ['failed', 'cancelled'].includes(j.state)).length]
        ].map(([k, zh, n]) =>
          h('button.chip' + (stateF === k ? '.on' : ''), {
            type: 'button',
            onclick: () => { stateF = k; paint(); },
          }, `${zh} ${n}`)),
        usedHarnesses.length > 1 && h('select', {
          style: 'width:auto;padding:.24rem .6rem;font-size:.83rem;border-radius:999px',
          'aria-label': '按 Harness 筛选',
          value: harnessF,
          onchange: e => { harnessF = e.target.value; paint(); },
        },
          h('option', { value: '' }, '全部 Harness'),
          usedHarnesses.map(id => h('option', { value: id, selected: harnessF === id }, HARNESS_LABEL[id] || id))),
        h('select', {
          style: 'width:auto;padding:.24rem .6rem;font-size:.83rem;border-radius:999px',
          'aria-label': '按核查模式筛选',
          value: modeF,
          onchange: e => { modeF = e.target.value; paint(); },
        },
          h('option', { value: '' }, '全部模式'),
          Object.entries(MODE_LABEL).map(([k, zh]) => h('option', { value: k, selected: modeF === k }, zh)))
      ),
      h('input.search-in', {
        type: 'search',
        dataset: { k: 'dash-q' },
        value: q,
        placeholder: '搜索论文标题、文件名、编号或模型…',
        'aria-label': '搜索核查任务',
        oninput: e => { q = e.target.value; paint(); },
      })
    );

    const jobRow = j => {
      const st = STATE_META[j.state] || { label: j.state, cls: '' };
      const c = j.counts || {};
      const rd = READINESS_MAP[String(j.readiness || '').toLowerCase()];
      const running = ['queued', 'running'].includes(j.state);
      const openJob = () => { location.hash = '#/jobs/' + encodeURIComponent(j.id); };

      return h('article.job-row',
        h('div.job-main', {
          tabIndex: 0,
          role: 'link',
          onclick: openJob,
          onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openJob(); } },
        },
          h('div.row.wrap', { style: 'gap:.4rem' },
            h('span.job-title', j.title || j.filename || `任务 ${j.id}`),
            j.benchmark_id && h('span.badge.purple', j.benchmark_id === 'sample' ? '样例' : j.benchmark_id),
            j.source === 'precomputed' && h('span.badge.info', '预计算导入')),
          h('div.job-meta',
            h('span', HARNESS_LABEL[j.harness] || j.harness || '—'),
            j.model && h('span.mono', j.model),
            h('span', MODE_LABEL[j.mode] || j.mode || '完整核查'),
            j.pages ? h('span.num', `${j.pages} 页`) : null,
            j.online ? h('span', '联网书目') : h('span', '离线'),
            h('span.num', when(j.created)),
            j.duration_sec != null && !running && h('span.num', `耗时 ${fmtDuration(j.duration_sec)}`)),
          h('div.job-counts',
            j.state === 'done' && rd && h('span.badge.' + rd.cls, rd.label),
            (c.BLOCKER || 0) > 0 && h('span.sv.BLOCKER', `底线 ${c.BLOCKER}`),
            (c.HIGH || 0) > 0 && h('span.sv.HIGH', `高危 ${c.HIGH}`),
            (c.MEDIUM || 0) > 0 && h('span.sv.MEDIUM', `需核对 ${c.MEDIUM}`),
            (c.LOW || 0) > 0 && h('span.sv.LOW', `轻微 ${c.LOW}`),
            (c.requires_correction || 0) > 0 && h('span.badge.bad', `需修正 ${c.requires_correction}`),
            (c.gaps || 0) > 0 && h('span.badge.warn', `覆盖缺口 ${c.gaps}`),
            j.scanned_warning && h('span.badge.warn', '扫描件提示'),
            j.state === 'failed' && j.error && h('span.badge.bad', String(j.error).slice(0, 48)))
        ),
        h('div.job-state.' + st.cls,
          h('span.dot.' + (running ? 'spin' : j.state === 'done' ? 'ok' : j.state === 'failed' ? 'err' : '')),
          running && j.stage ? `${st.label} · ${j.stage}` : st.label),
        h('div.job-actions',
          h('a.btn.sm', { href: '#/jobs/' + encodeURIComponent(j.id) }, running ? '查看进度' : '打开报告'),
          running && h('button.btn.warn.sm', {
            type: 'button',
            onclick: e => busy(e.target, async () => {
              await api(`/jobs/${encodeURIComponent(j.id)}/cancel`, {});
              toast('已请求取消任务');
              await refresh(true);
            }),
          }, '取消'),
          ['failed', 'cancelled'].includes(j.state) && h('button.btn.soft.sm', {
            type: 'button',
            onclick: e => busy(e.target, async () => {
              await api(`/jobs/${encodeURIComponent(j.id)}/retry`, {});
              toast('已重新加入队列');
              await refresh(true);
            }),
          }, '重试'),
          h('button.btn.quiet.sm', {
            type: 'button',
            title: '删除记录',
            'aria-label': '删除记录',
            onclick: () => confirmDelete(j),
          }, '删除'))
      );
    };

    const listEl = jobs.length
      ? (filtered.length
          ? h('div.card.job-list', filtered.map(jobRow))
          : h('div.card.empty',
              h('h2', '没有匹配的核查记录'),
              h('p', '请尝试清空关键词或重置状态、Harness、模式筛选条件。'),
              h('p', { style: 'margin-top:1rem' }, h('button.btn.sm', {
                type: 'button',
                onclick: () => { q = ''; stateF = 'all'; harnessF = ''; modeF = ''; paint(); },
              }, '重置筛选'))))
      : h('div.card.empty',
          h('h2', '开始您的第一次论文可信度核查'),
          h('p', '上传待投稿的 PDF 论文，或从内置评测集与合成样例快速启动。支持 Codex、AntiGravity、Claude Code (DeepSeek) 与 DeepSeek Harness 多引擎核查，并生成带原文高亮、复算追溯与覆盖缺口的完整报告。'),
          h('div.row.wrap', { style: 'justify-content:center;margin-top:1.3rem' },
            h('a.btn.pri', { href: '#/new' }, '上传论文 PDF / 选择评测样例'),
            h('button.btn', {
              type: 'button',
              onclick: e => busy(e.target, async () => {
                const fd = new FormData();
                fd.append('benchmark_id', 'sample');
                fd.append('mode', 'program_only');
                fd.append('harness', 'program_only');
                fd.append('online', '0');
                const r = await api('/jobs', fd);
                location.hash = '#/jobs/' + encodeURIComponent(r.id);
              }),
            }, '一键离线试跑合成样例')));

    set(root,
      h('div.row.wrap',
        h('div.grow',
          h('h1', '论文可信度核查工作台'),
          h('p.sub.small', '投稿前自动化取证、多引擎 AI 通读、原文定位高亮与覆盖缺口审计')),
        h('a.btn.pri', { href: '#/new' }, '+ 新建核查')),
      kpis,
      jobs.length ? toolbar : null,
      listEl
    );

    if (keepFocus) {
      const inp = root.querySelector('input[data-k="dash-q"]');
      if (inp) {
        inp.focus({ preventScroll: true });
        if (selPos != null) inp.setSelectionRange(selPos, selPos);
      }
    }
  };

  const refresh = async (force = false) => {
    try {
      const [res] = await Promise.all([api('/jobs'), loadEnv(false).catch(() => null)]);
      if (dead) return;
      const next = Array.isArray(res) ? res : (res.jobs || []);
      const sig = JSON.stringify(next) + '|' + (Env.harnesses?.harnesses?.length || 0);
      if (force || sig !== lastSig) {
        lastSig = sig;
        jobs = next;
        paint();
      }
      clearTimeout(timer);
      if (jobs.some(j => ['queued', 'running'].includes(j.state))) {
        timer = setTimeout(() => refresh(false), 3200);
      }
    } catch (e) {
      if (!dead && !jobs.length) {
        set(root, h('div.card.empty',
          h('h2', '加载任务列表失败'),
          h('p.sub', e.message),
          h('p', { style: 'margin-top:1rem' }, h('button.btn.pri', { type: 'button', onclick: () => refresh(true) }, '重试'))));
      }
    }
  };

  await refresh(true);
  return () => {
    dead = true;
    clearTimeout(timer);
    nav._cleanup?.();
  };
}
