// 问问 AI: conversations about this paper and its audit. Page numbers in answers jump to the PDF.
import { api, busy, toast } from './api.js';
import { h, popMenu, renderMarkdown, set, when } from './dom.js';

export function createChat(id, { getData, getPage, goPage, goFinding }) {
  const path = `/jobs/${encodeURIComponent(id)}/chat`;
  let sessions = [];
  let sid = null;
  let messages = [];
  let available = true;
  let about = null;         // the finding being asked about
  let loaded = false;
  let dead = false;
  let timer = 0;
  let epoch = 0;            // answers to requests made before a switch are dropped

  const running = () => messages.at(-1)?.state === 'running';

  // ---------------------------------------------------------------- Sessions
  const current = h('button.pick', { type: 'button' });
  const menu = popMenu(current, close => sessions.map(s => h('div.sess' + (s.id === sid ? '.on' : ''),
    h('button.pop-item', { type: 'button', onclick: () => { close(); if (s.id !== sid) go(() => api(`${path}?session_id=${encodeURIComponent(s.id)}`)); } },
      h('span', s.title || '新对话'), h('time', when(s.updated || s.created))),
    h('button.icon-btn', { type: 'button', 'aria-label': '删除对话', onclick: () => { close(); go(() => api(`${path}/sessions/${encodeURIComponent(s.id)}`, undefined, 'DELETE')); } }, '×'))), { up: true });
  const fresh = h('button.btn.quiet.sm', { type: 'button', onclick: () => busy(fresh, () => go(() => api(path + '/sessions', {}), true)) }, '+ 新对话');
  const bar = h('div.chat-bar', menu.wrap, h('span.grow'), fresh);

  // ---------------------------------------------------------------- Composer
  const log = h('div.chat-log', { 'aria-live': 'polite' });
  const chip = h('div');
  const ta = h('textarea', { rows: 1, maxLength: 4000, placeholder: '问这篇论文或核查结果', 'aria-label': '提问' });
  const send = h('button.send', { type: 'button' });
  const el = h('div.pane.chat', { role: 'tabpanel', hidden: true }, bar, log, h('div.chat-box', chip, h('div.chat-in', ta, send)));

  const grow = () => {
    ta.style.height = 'auto';
    ta.style.height = Math.min(ta.scrollHeight, 150) + 'px';
    send.disabled = !available || (!running() && !ta.value.trim());
  };
  ta.oninput = grow;
  ta.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); ask(); } };
  send.onclick = () => (running() ? busy(send, () => go(() => api(path + '/stop', sid ? { session_id: sid } : {}))) : ask());

  const starters = () => (about
    ? ['这条会不会是误报？', '给出可直接替换的改写', '要确认它，我该查什么？']
    : ['最该先改哪几处？', '摘要里的数字都有依据吗？', '还有哪些没有查到？']);

  // ---------------------------------------------------------------- Painting
  function bubble(m, i) {
    if (m.role === 'user') return h('div.me', m.fp_title && h('button.link', { type: 'button', onclick: () => goFinding(m.fp) }, m.fp_title), h('p', m.text));
    if (m.state === 'running' && !m.text) return h('div.ai', h('p.sub', h('i.spin'), '正在思考'));
    if (['done', 'running'].includes(m.state)) return h('div.ai', renderMarkdown(m.text || '', { onPage: goPage, compact: true }));
    return h('div.ai', h('p.sub', m.text || '回答未完成'), messages[i - 1]?.role === 'user' && h('button.link', {
      type: 'button', onclick: () => { ta.value = messages[i - 1].text; grow(); ta.focus(); },
    }, '重新提问'));
  }

  function paint(stick) {
    const near = stick || log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    const cur = sessions.find(s => s.id === sid);
    bar.hidden = !available || (!messages.length && sessions.length < 2);
    current.textContent = cur?.title || '新对话';
    fresh.disabled = running() || !messages.length;
    ta.disabled = !available;
    el.classList.toggle('talking', messages.length > 0);
    set(chip, about && h('div.chat-about', h('span.grow', about.title), h('button.icon-btn', { type: 'button', 'aria-label': '取消关联', onclick: () => { about = null; paint(); } }, '×')));
    set(log, !available ? h('p.empty', '没有可用的引擎')
      : messages.length ? messages.map(bubble)
        : h('div.chat-start', starters().map(q => h('button', { type: 'button', onclick: () => ask(q) }, q))));
    send.textContent = running() ? '■' : '↑';
    send.setAttribute('aria-label', running() ? '停止' : '发送');
    grow();
    if (near) log.scrollTop = log.scrollHeight;
  }

  // ---------------------------------------------------------------- Requests
  function take(res) {
    sessions = res.sessions || sessions;
    sid = res.session_id || null;
    messages = res.messages || [];
    available = res.available ?? available;
    loaded = true;
  }

  async function go(request, focus = false) {
    const mine = ++epoch;
    clearTimeout(timer);
    try {
      const res = await request();
      if (dead || mine !== epoch) return;
      take(res);
      paint(true);
      poll();
      if (focus) ta.focus();
    } catch (e) {
      if (dead) return;
      toast(e.message, true);
      if (mine === epoch) poll();
    }
  }

  function poll() {
    clearTimeout(timer);
    if (dead || !running()) return;
    const mine = epoch;
    timer = setTimeout(async () => {
      const res = await api(`${path}?session_id=${encodeURIComponent(sid)}`).catch(() => null);
      if (dead || mine !== epoch) return;
      if (res) { take(res); paint(); }
      poll();
    }, 800);
  }

  async function ask(text) {
    const q = String(text ?? ta.value).trim();
    if (!q || running() || !available) return;
    const fp = about?.fingerprint;
    ta.value = '';
    grow();
    let sent = false;
    await go(async () => {
      const res = await api(path, { text: q, page: getPage(), ...(sid && { session_id: sid }), ...(fp && { fingerprint: fp }) });
      sent = true;
      about = null;
      return res;
    });
    if (!sent) { ta.value = q; grow(); }
  }

  return {
    el,
    async open(finding) {
      if (finding) about = finding;
      if (getData()?.chat_available === false) available = false;
      paint(true);
      if (!loaded) await go(() => api(path));
      if (available && matchMedia('(min-width:901px)').matches) ta.focus({ preventScroll: true });
    },
    destroy() { dead = true; clearTimeout(timer); menu.destroy(); },
  };
}
