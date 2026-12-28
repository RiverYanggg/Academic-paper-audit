// Shared Top Navigation Bar + Secret-Safe Harness & Environment Health Popover.
import { Env, loadEnv, toast } from './api.js';
import { HARNESS_LABEL, h, set } from './dom.js';

export function topbar(activeNav = 'dashboard') {
  const pop = h('div.env-pop', { hidden: true, role: 'dialog', 'aria-label': '运行环境与 Harness 状态' });
  const pillDot = h('span.dot');
  const pillText = h('span', '检测环境…');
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
      pillText.textContent = '环境未连接';
      set(pop, h('p.sub.small', '无法获取环境状态，请检查服务是否正常。'));
      return;
    }
    const list = (info.harnesses || []).filter(x => x.id !== 'program_only');
    const ready = list.filter(x => x.available).length;
    pillDot.className = 'dot ' + (ready > 0 ? 'ok' : 'warn');
    pillText.textContent = `Harness ${ready}/${list.length} 可用`;

    const refreshBtn = h('button.linkbtn.xs', {
      type: 'button',
      onclick: async () => {
        refreshBtn.disabled = true;
        await refresh(true);
        refreshBtn.disabled = false;
        toast('已刷新环境状态');
      },
    }, '刷新');

    set(pop,
      h('h3', h('span', 'Harness 与本地检查环境'), refreshBtn),
      list.map(x => {
        const statusCls = x.available ? 'ok' : 'err';
        const statusLabel = x.available ? '就绪' : '不可用';
        return h('div.env-row',
          h('span.dot.' + statusCls),
          h('div',
            h('div.row', { style: 'gap:.35rem' },
              h('b', x.name || HARNESS_LABEL[x.id] || x.id),
              x.version && h('span.mono.faint.xs', String(x.version).slice(0, 24))),
            h('div.sub.xs',
              x.default_model ? `默认模型: ${x.default_model}` : '',
              x.requires_api_key ? ` · ${x.env_var || 'API Key'}: ${x.api_configured ? '已配置' : '未配置'}` : '',
              !x.available && x.note ? ` · ${x.note}` : '')),
          h('span.badge.' + (x.available ? 'ok' : 'bad'), statusLabel));
      }),
      h('div.env-sub-grid',
        h('div.env-mini', h('span.sub', '本地 DBLP'), h('b', info.dblp_available ? '已索引' : '未建库')),
        h('div.env-mini', h('span.sub', '撤稿索引'), h('b', info.retraction_count ? `${Number(info.retraction_count).toLocaleString()} 条` : '已内置')),
        h('div.env-mini', h('span.sub', '本地 OCR'), h('b', info.ocr_available ? '可用' : '未安装'))),
      h('p.faint.xs', { style: 'margin-top:0.55rem' }, '密钥仅在后端通过环境变量检测，前端不接收或展示任何密钥明文。'));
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

  const wrap = h('div.env-wrap', pillBtn, pop);
  if (Env.harnesses) paintEnv(Env.harnesses);
  refresh(false);

  const header = h('header.top',
    h('a.brand', { href: '#/' },
      h('img', { src: 'icon.svg', alt: '' }),
      'Academic Paper Audit',
      h('small', '论文可信度核查工作台')),
    h('nav', { 'aria-label': '主导航' },
      h('a' + (activeNav === 'dashboard' ? '.on' : ''), { href: '#/' }, '工作台'),
      h('a' + (activeNav === 'new' ? '.on' : ''), { href: '#/new' }, '新建核查')),
    h('span.grow'),
    wrap,
    activeNav !== 'new' && h('a.btn.pri.sm', { href: '#/new' }, '+ 新建核查'));

  header._cleanup = () => document.removeEventListener('click', onDocClick);
  return header;
}
