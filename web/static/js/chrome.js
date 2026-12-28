// Minimal 48px Calm Topbar + Secret-Safe Engine Status Popover + Benchmark Library Modal.
import { Env, api, busy, loadEnv, toast } from './api.js';
import { EXAMPLE_META, fmtBytes, h, humanHarness, set } from './dom.js';

export function openBenchmarkModal() {
  let samples = [];
  let query = '';
  let group = '';
  const listEl = h('div.bench-list', h('div.empty', { style: 'padding:2rem' }, h('p.sub', '正在加载评测集与样例库…')));
  const groupWrap = h('div.chips');

  const close = () => dlg.close();

  const launch = async (item, usePrecomputed, btn) => {
    await busy(btn, async () => {
      const fd = new FormData();
      fd.append('benchmark_id', item.id);
      if (usePrecomputed && item.has_precomputed) {
        fd.append('use_precomputed', '1');
        fd.append('mode', 'full');
        fd.append('harness', 'program_only');
        fd.append('online', '0');
      } else {
        const aiList = (Env.harnesses?.harnesses || []).filter(x => x.id !== 'program_only');
        const def = aiList.find(x => x.id === Env.harnesses?.default_harness && x.available) || aiList.find(x => x.available);
        fd.append('mode', def ? 'full' : 'program_only');
        fd.append('harness', def ? def.id : 'program_only');
        if (def?.default_model) fd.append('model', def.default_model);
        fd.append('online', '1');
      }
      const r = await api('/jobs', fd);
      close();
      toast(usePrecomputed ? '已打开预存核查报告' : '已开始核查该论文');
      location.hash = '#/jobs/' + encodeURIComponent(r.id);
    });
  };

  const paintList = () => {
    const kw = query.trim().toLowerCase();
    const filtered = samples.filter(x => {
      if (group && x.group !== group) return false;
      if (!kw) return true;
      return [x.id, x.title, x.filename, x.group, x.description].some(v => String(v || '').toLowerCase().includes(kw));
    });

    if (!filtered.length) {
      set(listEl, h('div.empty', { style: 'padding:2rem' }, h('p.sub.small', '没有匹配的评测论文或样例')));
      return;
    }

    set(listEl, filtered.slice(0, 160).map(item => {
      const exMeta = EXAMPLE_META[item.id];
      const title = exMeta?.title || item.title || item.filename || item.id;
      const badgeText = item.id.startsWith('example:') ? '演示样例' : item.id === 'sample' ? '合成样例' : item.id;
      return h('div.bench-item',
        h('div.grow', { style: 'min-width:0' },
          h('div.row.wrap', { style: 'gap:.35rem' },
            h('span.badge.muted.num', badgeText),
            item.group && h('span.faint.xs', item.group),
            item.has_precomputed && h('span.badge.info', '含预存报告')),
          h('div.small.trunc', { style: 'font-weight:580;margin-top:.16rem' }, title),
          h('div.faint.xs.num', `${item.pages ? item.pages + ' 页 · ' : ''}${fmtBytes(item.size_bytes)}`)),
        h('div.row', { style: 'gap:.35rem;flex:none' },
          item.has_precomputed && h('button.btn.soft.sm', {
            type: 'button',
            onclick: e => launch(item, true, e.target),
          }, '秒开报告'),
          h('button.btn.sm', {
            type: 'button',
            onclick: e => launch(item, false, e.target),
          }, '重新核查'))
      );
    }));
  };

  const paintGroups = () => {
    const groups = [...new Set(samples.map(x => x.group).filter(Boolean))];
    set(groupWrap,
      h('button.chip' + (!group ? '.on' : ''), { type: 'button', onclick: () => { group = ''; paintGroups(); paintList(); } }, `全部 ${samples.length}`),
      groups.map(g => h('button.chip' + (group === g ? '.on' : ''), {
        type: 'button',
        onclick: () => { group = group === g ? '' : g; paintGroups(); paintList(); },
      }, g))
    );
  };

  const searchIn = h('input', {
    type: 'search',
    placeholder: '搜索论文编号、标题或分组（如 P057、P083、演示样例）…',
    'aria-label': '搜索评测集与样例',
    oninput: e => { query = e.target.value; paintList(); },
  });

  const dlg = h('dialog.bench-modal',
    h('div.row', { style: 'justify-content:space-between;margin-bottom:.75rem' },
      h('div',
        h('h2', '评测集与样例库'),
        h('p.sub.xs', '支持秒开内置基准论文预存报告，或选取任意样例重新发起核查')),
      h('button.btn.quiet.sm', { type: 'button', onclick: close, 'aria-label': '关闭' }, '✕')),
    h('div.col', { style: 'gap:.5rem' }, searchIn, groupWrap),
    listEl,
    h('div.row', { style: 'justify-content:flex-end;margin-top:.85rem' },
      h('button.btn', { type: 'button', onclick: close }, '关闭'))
  );

  dlg.addEventListener('close', () => dlg.remove());
  document.body.append(dlg);
  dlg.showModal();
  searchIn.focus();

  api('/benchmarks')
    .then(res => {
      samples = Array.isArray(res) ? res : (res.samples || []);
      paintGroups();
      paintList();
    })
    .catch(err => {
      set(listEl, h('div.empty', { style: 'padding:2rem' }, h('p.sub', err.message)));
    });
}

export function topbar() {
  const pop = h('div.env-pop', { hidden: true, role: 'dialog', 'aria-label': '审查引擎状态' },
    h('p.sub.small', '正在检测审查引擎…'));
  const pillDot = h('span.dot');
  const pillText = h('span', '检测引擎…');
  const pillBtn = h('button.env-pill', {
    type: 'button',
    'aria-expanded': 'false',
    'aria-haspopup': 'dialog',
    onclick: e => {
      e.stopPropagation();
      const open = pop.hidden;
      pop.hidden = !open;
      pillBtn.setAttribute('aria-expanded', String(open));
      if (open) refresh(true);
    },
  }, pillDot, pillText, h('span.faint.xs', '▾'));

  const paintEnv = info => {
    if (!info) {
      pillDot.className = 'dot err';
      pillText.textContent = '服务连接异常';
      set(pop, h('p.sub.small', '无法连接后端服务，请确认本地服务已启动。'));
      return;
    }
    const list = (info.harnesses || []).filter(x => x.id !== 'program_only');
    const sortedList = [...list].sort((a, b) => Number(b.available) - Number(a.available));
    const ready = list.filter(x => x.available).length;
    pillDot.className = 'dot ' + (ready > 0 ? 'ok' : 'warn');
    pillText.textContent = ready > 0 ? `审查引擎就绪 (${ready})` : '仅规则体检可用';

    const refreshBtn = h('button.linkbtn.xs', {
      type: 'button',
      onclick: async () => {
        refreshBtn.disabled = true;
        await refresh(true);
        refreshBtn.disabled = false;
        toast('已刷新引擎状态');
      },
    }, '刷新');

    set(pop,
      h('div.row', { style: 'justify-content:space-between;margin-bottom:.45rem' },
        h('h3', '审查引擎状态'),
        refreshBtn),
      sortedList.map(x => h('div.env-row',
        h('span.dot.' + (x.available ? 'ok' : 'err')),
        h('div',
          h('b', humanHarness(x.id, x.default_model)),
          h('div.faint.xs', x.note || (x.available ? (x.default_model ? `默认：${x.default_model}` : '可用于深度审稿') : '当前环境未启用'))),
        h('span.badge.' + (x.available ? 'ok' : 'muted'), x.available ? '就绪' : '未启用'))),
      h('div.env-row',
        h('span.dot.' + (info.ocr_available ? 'ok' : 'warn')),
        h('div', h('b', '扫描件文字识别'), h('div.faint.xs', info.ocr_available ? '支持纯图与扫描版 PDF 辅助读取' : '未安装本地 OCR 组件')),
        h('span.badge.' + (info.ocr_available ? 'ok' : 'muted'), info.ocr_available ? '可用' : '未安装')),
      h('details.env-tech',
        h('summary', '技术详情'),
        h('div.col', { style: 'gap:.3rem;margin-top:.45rem' },
          h('div', `撤稿库记录：${info.retraction_count ? Number(info.retraction_count).toLocaleString() + ' 条' : '已内置'}`),
          h('div', `本地书目索引：${info.dblp_available ? '已启用本地加速' : '使用在线学术数据库查询'}`),
          list.map(x => h('div.faint',
            `${x.name || x.id}: ${x.version || '—'}${x.requires_api_key ? ` · 密钥${x.api_configured ? '已配置' : '未配置'}` : ''}`)),
          h('div.faint', '所有 API 密钥仅存于服务端环境变量，浏览器端不可见。')))
    );
  };

  const refresh = async (force = false) => {
    try {
      const info = await loadEnv(force);
      paintEnv(info);
    } catch {
      paintEnv(null);
    }
  };

  const onDocClick = e => {
    if (!pop.hidden && !wrap.contains(e.target)) {
      pop.hidden = true;
      pillBtn.setAttribute('aria-expanded', 'false');
    }
  };
  document.addEventListener('click', onDocClick);

  const wrap = h('div.pop-wrap', pillBtn, pop);
  if (Env.harnesses) paintEnv(Env.harnesses);
  refresh(false);

  const header = h('header.top',
    h('a.brand', { href: '#/' },
      h('img', { src: 'icon.svg', alt: '' }),
      '论文可信度核查',
      h('span.brand-sub', 'Academic Paper Audit')),
    h('span.grow'),
    h('button.btn.quiet.sm', { type: 'button', onclick: openBenchmarkModal }, '评测集与样例库'),
    wrap);

  header._cleanup = () => document.removeEventListener('click', onDocClick);
  return header;
}
