// Home: one composer (PDF → mode → engine → start) and a collapsible history.
import { api, busy, confirmBox, loadEnv, toast } from './api.js';
import { Auth, userMenuControl } from './auth.js';
import { ENGINE, LEVELS, MODES, h, levelCounts, popMenu, render, set, when, wordmark } from './dom.js';

const MAX_BYTES = 80 * 1024 * 1024;
const store = {
  get: (k, d) => { try { return JSON.parse(localStorage.getItem('apa.' + k)) ?? d; } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem('apa.' + k, JSON.stringify(v)); } catch { /* private mode */ } },
};

export async function homeView() {
  let file = null;
  let jobs = [];
  let engines = [];
  let mode = store.get('mode', 'full');
  let engine = store.get('engine', '');
  let model = store.get('model', '');
  let timer = 0;
  let dead = false;
  const isAdmin = Boolean(Auth.state?.auth_enabled && Auth.state?.user?.role === 'admin');
  let scope = isAdmin ? store.get('scope', 'mine') : 'mine';
  const userMenu = userMenuControl();

  // ---------------------------------------------------------------- Composer
  const input = h('input', { type: 'file', accept: 'application/pdf,.pdf', onchange: () => accept(input.files?.[0]) });
  const dropText = h('span.drop-text');
  const clear = h('button.icon-btn', {
    type: 'button', 'aria-label': '移除文件', hidden: true,
    onclick: e => { e.preventDefault(); file = null; input.value = ''; paint(); },
  }, '×');
  const drop = h('label.drop', input, h('span.drop-mark', { 'aria-hidden': 'true' }), dropText, clear);

  const seg = h('div.seg', { role: 'radiogroup', 'aria-label': '核查范围' });
  const engineBtn = h('button.pick', { type: 'button' });
  const engineMenu = popMenu(engineBtn, close => [
    engines.map(x => {
      const models = [...new Set([x.default_model, ...(x.models || [])].filter(Boolean))];
      return h('section',
        h('div.pop-head', ENGINE[x.id] || x.name, !x.available && h('span', '未就绪')),
        (models.length ? models : ['']).map(m => h('button.pop-item' + (x.id === engine && m === model ? '.on' : ''), {
          type: 'button', disabled: !x.available, title: x.available ? '' : x.note || '',
          onclick: () => { engine = x.id; model = m; store.set('engine', engine); store.set('model', model); close(); paint(); },
        }, m || '默认模型')));
    }),
  ], { up: true });
  const start = h('button.btn.pri', { type: 'button', onclick: () => busy(start, submit) }, '开始');
  const composer = h('section.composer', drop, h('div.composer-bar', seg, engineMenu.wrap, h('span.grow'), start));

  const plane = h('span.plane', { 'aria-hidden': 'true' },
    h('img.plane-shadow', { src: 'img/plane-shadow.webp', alt: '' }),
    h('img.plane-body', { src: 'img/plane.webp', alt: '' }));

  // ---------------------------------------------------------------- History
  const histScope = isAdmin ? h('div.seg.hist-scope') : null;
  const histList = h('div.hist-list');
  const hist = h('details.hist', { open: store.get('history', true), hidden: !isAdmin },
    h('summary', '历史记录'),
    histScope,
    histList);
  hist.addEventListener('toggle', () => store.set('history', hist.open));

  render(
    userMenu && h('header.home-top', userMenu.el),
    h('main.home', h('h1.brand', wordmark(), plane), composer, hist));

  const current = () => engines.find(x => x.id === engine);

  function paint() {
    dropText.textContent = file ? file.name : '拖入或选择论文 PDF';
    drop.classList.toggle('has', Boolean(file));
    clear.hidden = !file;
    set(seg, Object.entries(MODES).filter(([k]) => k !== 'program_only').map(([k, label]) => h('button' + (mode === k ? '.on' : ''), {
      type: 'button', role: 'radio', 'aria-checked': String(mode === k),
      onclick: () => { mode = k; store.set('mode', k); paint(); },
    }, label)));
    engineMenu.wrap.hidden = mode !== 'full';
    const x = current();
    engineBtn.textContent = x?.available ? [ENGINE[x.id] || x.name, model].filter(Boolean).join(' · ') : engines.length ? '没有可用引擎' : '…';
    start.disabled = !file || (mode === 'full' && !x?.available);
  }

  function accept(f) {
    if (!f) return;
    if (!/\.pdf$/i.test(f.name) && f.type !== 'application/pdf') return toast('请选择 PDF 文件', true);
    if (f.size > MAX_BYTES) return toast('PDF 不能超过 80 MB', true);
    file = f;
    paint();
  }

  async function submit() {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('mode', mode);
    fd.append('harness', mode === 'full' ? engine : 'program_only');
    if (mode === 'full' && model) fd.append('model', model);
    // The plane takes off while the paper uploads, and comes back if that fails.
    const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
    plane.classList.add('go');
    try {
      const [job] = await Promise.all([api('/jobs', fd), new Promise(done => setTimeout(done, still ? 0 : 600))]);
      location.hash = '#/jobs/' + job.id;
    } catch (e) {
      plane.classList.remove('go');
      throw e;
    }
  }

  // ---------------------------------------------------------------- History rows
  function status(j) {
    if (j.state === 'queued') return h('span.sub', '排队中');
    if (j.state === 'running') return h('span.sub', h('i.spin'), '核查中');
    if (j.state === 'failed') return h('span.lv-high', '未完成');
    if (j.state === 'cancelled') return h('span.sub', '已取消');
    const c = levelCounts(j.counts);
    const parts = Object.entries({ ...LEVELS, none: '待核实' }).filter(([k]) => c[k]).map(([k, zh]) => h('span.count', h('i.dot.' + k, { title: zh }), c[k]));
    return parts.length ? h('span.counts', parts) : h('span.sub', j.counts?.total || j.counts?.verify ? '已处理完' : '无问题');
  }

  function paintHistory() {
    hist.hidden = !isAdmin && !jobs.length;
    if (histScope) {
      set(histScope, [['mine', '我的'], ['all', '全部成员']].map(([k, zh]) => h('button' + (scope === k ? '.on' : ''), {
        type: 'button',
        onclick: () => { if (scope !== k) { scope = k; store.set('scope', k); loadJobs(); } },
      }, zh)));
    }
    if (!jobs.length) {
      set(histList, isAdmin ? h('p.sub.xs.hist-empty', '暂无核查记录') : null);
      return;
    }
    set(histList, jobs.map(j => h('div.hist-row',
      h('a', { href: '#/jobs/' + j.id },
        h('span.hist-title', j.title || j.filename, scope === 'all' && j.owner_name && h('span.hist-owner', j.owner_name)),
        status(j),
        h('time', when(j.created))),
      h('button.icon-btn', {
        type: 'button', 'aria-label': '删除', title: '删除',
        onclick: async () => {
          if (!await confirmBox('删除这条记录？', '删除')) return;
          await api('/jobs/' + j.id, undefined, 'DELETE').catch(e => toast(e.message, true));
          loadJobs();
        },
      }, '×'))));
  }

  async function loadJobs() {
    clearTimeout(timer);
    try {
      const url = isAdmin && scope === 'all' ? '/jobs?scope=all' : '/jobs';
      const res = await api(url);
      if (dead) return;
      jobs = Array.isArray(res) ? res : res.jobs || [];
      paintHistory();
    } catch (e) {
      if (!dead) toast(e.message, true);
    }
    if (!dead && jobs.some(j => ['queued', 'running'].includes(j.state))) timer = setTimeout(loadJobs, 3000);
  }

  // The whole page accepts a dropped file. dragenter/dragleave are unreliable in Safari, so the
  // highlight follows dragover and expires on its own.
  let hide = 0;
  const over = e => {
    if (![...(e.dataTransfer?.types || [])].includes('Files')) return;
    e.preventDefault();
    drop.classList.add('over');
    clearTimeout(hide);
    hide = setTimeout(() => drop.classList.remove('over'), 700);
  };
  const dropped = e => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    drop.classList.remove('over');
    accept(e.dataTransfer.files[0]);
  };
  window.addEventListener('dragover', over);
  window.addEventListener('drop', dropped);

  paint();
  loadEnv().then(info => {
    if (dead) return;
    engines = (info.harnesses || []).filter(x => x.id !== 'program_only').sort((a, b) => Number(b.available) - Number(a.available));
    if (!current()?.available) {
      const x = engines.find(e => e.id === info.default_harness && e.available) || engines.find(e => e.available);
      engine = x?.id || '';
      model = x?.default_model || '';
    }
    paint();
  }).catch(e => toast(e.message, true));
  await loadJobs();

  return () => {
    dead = true;
    clearTimeout(timer);
    clearTimeout(hide);
    engineMenu.destroy();
    userMenu?.destroy();
    window.removeEventListener('dragover', over);
    window.removeEventListener('drop', dropped);
  };
}
