// Editorial Follow-up Q&A Chat linked to current job, finding chip, and PDF page jumps.
// Uses pure-DOM renderMarkdown for AI replies and incremental in-place streaming updates.
import { api, busy, toast } from './api.js';
import { SEV_META, h, renderMarkdown, set, sevLabel } from './dom.js';

export function createChat(jobId, { getData, getPage, goPage, goFinding }) {
  let messages = [];
  let available = true;
  let about = null;
  let loaded = false;
  let loadPromise = null;
  let dead = false;
  let timer = null;
  let lastSig = '';
  let renderedCount = 0;

  const log = h('div.chat-l', { tabIndex: 0, 'aria-live': 'polite' });
  const chipWrap = h('div');
  const ta = h('textarea', {
    rows: 1,
    maxLength: 4000,
    placeholder: '围绕这篇论文或核查发现提问（Enter 发送，Shift+Enter 换行）',
    'aria-label': '输入追问问题',
  });
  const sendBtn = h('button.send', { type: 'button', 'aria-label': '发送' }, '↑');
  const composer = h('div.chat-c',
    chipWrap,
    h('div.chat-i', ta, sendBtn),
    h('p.faint.xs', { style: 'margin-top:.36rem;text-align:center' }, 'AI 回答仅供参考，修改论文前请回到原文与原始数据亲自核实。'));
  const el = h('div.chat', log, composer);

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
        '本次核查有哪些未覆盖缺口需要我人工补查？',
      ];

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
            about = (getData()?.findings || []).find(f => f.fingerprint === prev.fp) || null;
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
      available && !isRunning() && (!messages.length || about) && !ta.value.trim() && h('div.chips', { style: 'margin-bottom:.48rem' },
        starterPrompts().map(q => h('button.chip', { type: 'button', onclick: () => send(q) }, q)))
    );

    sendBtn.textContent = isRunning() ? '■' : '↑';
    sendBtn.setAttribute('aria-label', isRunning() ? '停止生成' : '发送问题');
    sendBtn.classList.toggle('stop', isRunning());
    autoGrow();
  }

  function paint(stickBottom) {
    const nearBottom = stickBottom ?? (log.scrollHeight - log.scrollTop - log.clientHeight < 72);

    if (!available) {
      renderedCount = 0;
      set(log, h('div.chat-0',
        h('h2', '追问对话暂未启用'),
        h('p.sub.small', '当前环境未检测到可用的 AI 审稿引擎。请先在首页右上角「环境状态」中检查引擎配置后刷新页面。')));
      set(chipWrap);
      ta.disabled = true;
      autoGrow();
      return;
    }

    ta.disabled = false;

    if (!messages.length) {
      renderedCount = 0;
      set(log, h('div.chat-0',
        h('h2', about ? '想进一步探讨这条发现？' : '对核查结果有疑问？'),
        h('p.sub.small', '可以追问问题依据、修改建议或定位原文页码。回答中的 p.N / 第N页 可直接点击跳转左侧原文。')));
    } else {
      // Incremental in-place update when only the tail message changed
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
    messages = res?.messages || [];
    if (typeof res?.available === 'boolean') available = res.available;
    else if (typeof getData()?.chat_available === 'boolean') available = getData().chat_available;
    lastSig = JSON.stringify([available, messages]);
    loaded = true;
  };

  function poll() {
    clearTimeout(timer);
    if (dead || !isRunning()) return;
    timer = setTimeout(async () => {
      try {
        const res = await api(`/jobs/${encodeURIComponent(jobId)}/chat`);
        if (dead) return;
        const sig = JSON.stringify([res?.available, res?.messages || []]);
        if (sig !== lastSig) {
          ingest(res);
          paint(undefined);
        }
      } catch {
        // transient network hiccup
      }
      poll();
    }, 800);
  }

  async function send(textArg) {
    const q = String(textArg ?? ta.value).trim();
    if (!q || isRunning() || !available) return;
    const saved = ta.value;
    ta.value = '';
    autoGrow();
    try {
      const payload = { text: q, page: getPage?.() || 1 };
      if (about?.fingerprint) payload.fingerprint = about.fingerprint;
      const res = await api(`/jobs/${encodeURIComponent(jobId)}/chat`, payload);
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
        const res = await api(`/jobs/${encodeURIComponent(jobId)}/chat/stop`, {});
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
        const res = await api(`/jobs/${encodeURIComponent(jobId)}/chat`);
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
    },
  };
}
