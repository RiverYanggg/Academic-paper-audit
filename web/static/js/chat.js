// Multi-Session Editorial "问问 AI" Chat linked to current job, finding chip, and PDF page jumps.
// Features a clean 38px session switcher bar (.chat-bar) + "+ 新对话", pure-DOM renderMarkdown
// for AI replies, and race-safe incremental streaming updates.
import { api, busy, toast } from './api.js';
import { SEV_META, h, popMenu, renderMarkdown, set, sevLabel } from './dom.js';

function fmtShortTime(ts) {
  if (!ts) return '';
  const d = new Date(typeof ts === 'number' ? (ts > 1e12 ? ts : ts * 1000) : ts);
  if (Number.isNaN(d.getTime())) return '';
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  return `${hh}:${mm}`;
}

export function createChat(jobId, { getData, getPage, goPage, goFinding }) {
  const encJob = encodeURIComponent(jobId);
  let sessions = [];
  let activeSessionId = null;
  let messages = [];
  let available = true;
  let about = null;
  let loaded = false;
  let loadPromise = null;
  let dead = false;
  let timer = null;
  let lastSig = '';
  let renderedCount = 0;
  let reqEpoch = 0;

  // 38px Multi-Session Bar (.chat-bar)
  const sessLabelEl = h('span.chat-sess-label', '历史对话');
  const sessCountEl = h('span.faint.xs.num', { hidden: true });
  const sessTrigger = h('button.chat-sess-btn', {
    type: 'button',
    title: '切换或管理历史对话',
  }, sessLabelEl, sessCountEl, h('span.faint.xs', '▾'));

  const sessPop = popMenu(sessTrigger, close => {
    if (!sessions.length) {
      return h('div.sub.xs', { style: 'padding:.35rem .5rem' }, '暂无历史对话，发送首条问题将自动创建会话。');
    }
    return [
      h('div.pop-head', `历史会话 (${sessions.length})`),
      sessions.map(s => {
        const isCur = s.id === activeSessionId;
        const meta = [
          `${s.message_count || 0} 条`,
          fmtShortTime(s.updated || s.created),
        ].filter(Boolean).join(' · ');
        return h('div.chat-sess-row' + (isCur ? '.active' : ''),
          h('span.dot' + (isCur ? '.ok' : '')),
          h('button.chat-sess-main', {
            type: 'button',
            onclick: () => {
              close();
              if (s.id !== activeSessionId) switchSession(s.id);
            },
          },
            h('span.chat-sess-title', s.title || '新对话'),
            h('span.chat-sess-meta', meta)),
          h('button.chat-sess-del', {
            type: 'button',
            title: '删除此会话',
            'aria-label': `删除会话 ${s.title || '新对话'}`,
            onclick: e => {
              e.stopPropagation();
              deleteSession(s.id, close);
            },
          }, '×'));
      }),
    ];
  }, { align: 'left', wide: true });

  const newSessBtn = h('button.btn.soft.xs', {
    type: 'button',
    title: '开启一段全新的 AI 对话',
    onclick: () => createNewSession(),
  }, '+ 新对话');

  const sessionBar = h('div.chat-bar', { hidden: true }, sessPop.wrap, newSessBtn);

  const log = h('div.chat-l', { tabIndex: 0, 'aria-live': 'polite' });
  const chipWrap = h('div');
  const ta = h('textarea', {
    rows: 1,
    maxLength: 4000,
    placeholder: '输入问题，Enter 发送',
    'aria-label': '向 AI 提问',
  });
  const sendBtn = h('button.send', { type: 'button', 'aria-label': '发送' }, '↑');
  const composer = h('div.chat-c',
    chipWrap,
    h('div.chat-i', ta, sendBtn),
    h('p.faint.xs', { style: 'margin-top:.32rem;text-align:center' }, 'AI 回答仅供参考，请以原文和原始数据为准'));
  const el = h('div.chat', sessionBar, log, composer);

  const isRunning = () => messages.length > 0 && messages[messages.length - 1].state === 'running';

  const autoGrow = () => {
    ta.style.height = 'auto';
    ta.style.height = Math.min(ta.scrollHeight, 160) + 'px';
    sendBtn.disabled = !available || (!isRunning() && !ta.value.trim());
  };

  const starterPrompts = () => about
    ? [
        '这条发现会不会是误报？请结合原文重新核对',
        '如果确认有误，给出可直接替换原文的修改建议',
        '我应该回查哪些原始数据或代码来确认？',
      ]
    : [
        '哪几个高危问题最应该优先处理？',
        '摘要和正文表格里的关键数字是否全部一致？',
        '本次核查有哪些盲区需要我投稿前人工补查？',
      ];

  // The bar only appears once there is something to manage: a history to switch to, or a
  // conversation worth leaving for a fresh one.
  function paintSessionBar() {
    const cur = sessions.find(s => s.id === activeSessionId);
    const rawTitle = cur?.title || '当前对话';
    sessLabelEl.textContent = rawTitle.length > 18 ? rawTitle.slice(0, 18) + '…' : rawTitle;
    sessLabelEl.title = rawTitle;
    sessCountEl.hidden = sessions.length < 2;
    sessCountEl.textContent = sessions.length > 1 ? `共 ${sessions.length} 个` : '';
    sessPop.wrap.hidden = sessions.length < 2 && !messages.length;
    newSessBtn.hidden = !messages.length;
    sessionBar.hidden = !available || (sessPop.wrap.hidden && newSessBtn.hidden);
    newSessBtn.disabled = !available || isRunning();
  }

  function buildMessageNode(m, idx) {
    if (m.role === 'user') {
      return h('div.me',
        m.fp_title && h('button.chat-q', {
          type: 'button',
          onclick: () => goFinding?.(m.fp),
        }, `关联问题：${m.fp_title}`),
        h('div', m.text));
    }
    const node = h('div.ai');
    patchAssistantNode(node, m, idx);
    return node;
  }

  function patchAssistantNode(node, m, idx) {
    const bad = m.state === 'failed';
    node.className = 'ai' + (bad ? ' bad' : '');
    if (m.state === 'done') {
      set(node, renderMarkdown(m.text || '（无回复内容）', { onPage: goPage, compact: true }));
    } else if (m.state === 'running') {
      set(node,
        m.text ? renderMarkdown(m.text, { onPage: goPage, compact: true }) : null,
        (m.act || !m.text) && h('div.act', m.act || '正在查阅论文与核查报告…'));
    } else {
      set(node,
        h('p', m.text || '回答未能完成'),
        idx > 0 && messages[idx - 1]?.role === 'user' && h('button.linkbtn.small', {
          type: 'button',
          onclick: () => {
            const prev = messages[idx - 1];
            about = [...(getData()?.findings || []), ...(getData()?.verify_items || []), ...(getData()?.ai_excluded || [])].find(f => f.fingerprint === prev.fp) || null;
            ta.value = prev.text || '';
            paintComposer();
            autoGrow();
            ta.focus();
          },
        }, '重新提问'));
    }
  }

  function paintComposer() {
    const sm = about ? (SEV_META[about.severity] || { cls: about.severity || 'INFO' }) : null;
    set(chipWrap,
      about && h('div.chat-about',
        h('span.sv.' + sm.cls, sevLabel(about.severity)),
        h('span.t', about.title),
        h('button', {
          type: 'button',
          'aria-label': '取消关联问题',
          onclick: () => { about = null; paintComposer(); },
        }, '×')),
      available && !isRunning() && messages.length > 0 && about && !ta.value.trim() && h('div.chips', { style: 'margin-bottom:.48rem' },
        starterPrompts().map(q => h('button.chip', { type: 'button', onclick: () => send(q) }, q)))
    );

    sendBtn.textContent = isRunning() ? '■' : '↑';
    sendBtn.setAttribute('aria-label', isRunning() ? '停止生成' : '发送问题');
    sendBtn.classList.toggle('stop', isRunning());
    paintSessionBar();
    autoGrow();
  }

  function paint(stickBottom) {
    const nearBottom = stickBottom ?? (log.scrollHeight - log.scrollTop - log.clientHeight < 72);

    if (!available) {
      renderedCount = 0;
      set(log, h('div.chat-0',
        h('h2', '问问 AI 暂未启用'),
        h('p.sub.small', '没有检测到可用的 AI 引擎。可在页面右上角「审查引擎」中查看配置状态。')));
      set(chipWrap);
      ta.disabled = true;
      paintSessionBar();
      autoGrow();
      return;
    }

    ta.disabled = false;

    if (!messages.length) {
      renderedCount = 0;
      set(log, h('div.chat-0',
        h('h2', about ? '针对这条问题提问' : '对核查结果有疑问？'),
        h('p.sub.small', 'AI 能看到论文原文和本次核查报告。回答里的页码可点击跳转。'),
        h('div.chat-starters', starterPrompts().map(q =>
          h('button.chat-starter', { type: 'button', onclick: () => send(q) }, q)))));
    } else {
      const existingNodes = log.querySelectorAll(':scope > .me, :scope > .ai');
      if (renderedCount > 0 && existingNodes.length === renderedCount && messages.length >= renderedCount) {
        const lastIdx = renderedCount - 1;
        if (messages[lastIdx]?.role !== 'user') {
          patchAssistantNode(existingNodes[lastIdx], messages[lastIdx], lastIdx);
        }
        for (let i = renderedCount; i < messages.length; i++) {
          log.append(buildMessageNode(messages[i], i));
        }
        renderedCount = messages.length;
      } else {
        set(log, messages.map((m, idx) => buildMessageNode(m, idx)));
        renderedCount = messages.length;
      }
    }

    paintComposer();
    if (nearBottom) log.scrollTop = log.scrollHeight;
  }

  const ingest = res => {
    if (Array.isArray(res?.sessions)) sessions = res.sessions;
    if ('session_id' in (res || {})) activeSessionId = res.session_id || null;
    messages = res?.messages || [];
    if (typeof res?.available === 'boolean') available = res.available;
    else if (typeof getData()?.chat_available === 'boolean') available = getData().chat_available;
    lastSig = JSON.stringify([activeSessionId, available, messages]);
    loaded = true;
  };

  function poll() {
    clearTimeout(timer);
    if (dead || !isRunning()) return;
    const pollSid = activeSessionId;
    const epoch = reqEpoch;
    timer = setTimeout(async () => {
      try {
        const qs = pollSid ? `?session_id=${encodeURIComponent(pollSid)}` : '';
        const res = await api(`/jobs/${encJob}/chat${qs}`);
        if (dead || epoch !== reqEpoch || pollSid !== activeSessionId) return;
        const sig = JSON.stringify([res?.session_id || null, res?.available, res?.messages || []]);
        if (sig !== lastSig) {
          ingest(res);
          paint(undefined);
        }
      } catch {
        // transient network hiccup
      }
      if (!dead && epoch === reqEpoch && pollSid === activeSessionId) poll();
    }, 800);
  }

  async function switchSession(sid) {
    reqEpoch++;
    const epoch = reqEpoch;
    clearTimeout(timer);
    renderedCount = 0;
    activeSessionId = sid;
    about = null;
    paintSessionBar();
    try {
      const res = await api(`/jobs/${encJob}/chat?session_id=${encodeURIComponent(sid)}`);
      if (dead || epoch !== reqEpoch) return;
      ingest(res);
      paint(true);
      poll();
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function createNewSession() {
    if (isRunning() || !available) return;
    await busy(newSessBtn, async () => {
      reqEpoch++;
      const epoch = reqEpoch;
      clearTimeout(timer);
      const res = await api(`/jobs/${encJob}/chat/sessions`, {});
      if (dead || epoch !== reqEpoch) return;
      renderedCount = 0;
      about = null;
      ingest(res);
      paint(true);
      ta.focus({ preventScroll: true });
      toast('已开启新对话');
    });
  }

  async function deleteSession(sid, closeMenu) {
    try {
      reqEpoch++;
      const epoch = reqEpoch;
      clearTimeout(timer);
      const res = await api(`/jobs/${encJob}/chat/sessions/${encodeURIComponent(sid)}`, undefined, 'DELETE');
      if (dead || epoch !== reqEpoch) return;
      renderedCount = 0;
      about = null;
      ingest(res);
      closeMenu?.();
      paint(true);
      poll();
      toast('已删除对话');
    } catch (e) {
      toast(e.message, true);
    }
  }

  async function send(textArg) {
    const q = String(textArg ?? ta.value).trim();
    if (!q || isRunning() || !available) return;
    const saved = ta.value;
    ta.value = '';
    autoGrow();
    reqEpoch++;
    const epoch = reqEpoch;
    try {
      const payload = { text: q, page: getPage?.() || 1 };
      if (activeSessionId) payload.session_id = activeSessionId;
      if (about?.fingerprint) payload.fingerprint = about.fingerprint;
      const res = await api(`/jobs/${encJob}/chat`, payload);
      if (dead || epoch !== reqEpoch) return;
      about = null;
      ingest(res);
      paint(true);
      poll();
    } catch (e) {
      ta.value = saved || q;
      paintComposer();
      toast(e.message, true);
    }
  }

  sendBtn.onclick = () => {
    if (isRunning()) {
      busy(sendBtn, async () => {
        const body = activeSessionId ? { session_id: activeSessionId } : {};
        const res = await api(`/jobs/${encJob}/chat/stop`, body);
        ingest(res);
        paint(false);
      });
    } else {
      send();
    }
  };

  ta.oninput = () => {
    autoGrow();
    chipWrap.querySelector('.chips')?.toggleAttribute('hidden', !!ta.value.trim());
  };
  ta.onkeydown = e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
      e.preventDefault();
      send();
    }
  };

  async function ensureLoaded() {
    if (loaded) return;
    if (loadPromise) return loadPromise;
    loadPromise = (async () => {
      try {
        const res = await api(`/jobs/${encJob}/chat`);
        ingest(res);
      } catch (e) {
        available = false;
        toast(e.message, true);
      } finally {
        loadPromise = null;
      }
    })();
    return loadPromise;
  }

  return {
    el,
    async open(finding) {
      if (finding !== undefined) about = finding;
      paint(true);
      await ensureLoaded();
      paint(true);
      poll();
      if (available && matchMedia('(min-width:961px)').matches) {
        ta.focus({ preventScroll: true });
      }
    },
    async openWithPrompt(prefillText) {
      about = null;
      const text = String(prefillText || '').trim();
      if (text) ta.value = text;
      paint(true);
      autoGrow();
      if (available) {
        ta.focus({ preventScroll: true });
        if (ta.setSelectionRange) ta.setSelectionRange(ta.value.length, ta.value.length);
      }
      await ensureLoaded();
      if (available && text && !ta.value.trim()) ta.value = text;
      paint(true);
      poll();
      if (available) {
        ta.focus({ preventScroll: true });
        if (ta.setSelectionRange) ta.setSelectionRange(ta.value.length, ta.value.length);
      }
    },
    destroy() {
      dead = true;
      clearTimeout(timer);
      sessPop.destroy();
    },
  };
}
