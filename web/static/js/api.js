// Fetch client, SSE subscription with automatic polling fallback, shared env cache, toast & confirm.
import { h } from './dom.js';

const Env = {
  harnesses: null,
  loadedAt: 0,
};

let onUnauthorized = null;
export function setUnauthorizedHandler(fn) {
  onUnauthorized = fn;
}

export function toast(msg, isError = false, action = null) {
  const root = document.getElementById('toasts');
  if (!root) return;
  const el = h('div.toast' + (isError ? '.bad' : ''), msg, action && h('button', { type: 'button', onclick: () => { el.remove(); action[1](); } }, action[0]));
  root.replaceChildren(el);          // one at a time: the latest
  setTimeout(() => el.remove(), isError || action ? 5500 : 2800);
}

export async function api(path, body = undefined, method = undefined) {
  const opts = {
    method: method || (body !== undefined ? 'POST' : 'GET'),
    headers: {},
    credentials: 'same-origin',
  };
  if (body instanceof FormData) {
    opts.body = body;
  } else if (body !== undefined) {
    opts.body = JSON.stringify(body);
    opts.headers['Content-Type'] = 'application/json';
  }
  let res;
  try {
    res = await fetch('/api' + path, opts);
  } catch {
    throw new Error('无法连接到后端服务，请确认服务仍在运行');
  }
  const text = await res.text();
  let data = {};
  if (text) {
    try { data = JSON.parse(text); } catch { data = { detail: text }; }
  }
  if (!res.ok) {
    if (res.status === 401 && !path.startsWith('/auth/')) {
      onUnauthorized?.();
    }
    let msg = `请求失败 (${res.status})`;
    if (typeof data.detail === 'string') msg = data.detail;
    else if (Array.isArray(data.detail) && data.detail.length) {
      const f = data.detail[0];
      const loc = Array.isArray(f?.loc) ? String(f.loc[f.loc.length - 1] || '') : '';
      msg = f?.msg ? `${loc ? loc + ': ' : ''}${f.msg}` : msg;
    } else if (data.error) msg = String(data.error);
    throw Object.assign(new Error(msg), { status: res.status, data });
  }
  return data;
}

export async function loadEnv(force = false) {
  if (!force && Env.harnesses && Date.now() - Env.loadedAt < 25000) return Env.harnesses;
  try {
    const info = await api(force ? '/harnesses?refresh=1' : '/harnesses');
    Env.harnesses = info;
    Env.loadedAt = Date.now();
    return info;
  } catch (e) {
    if (Env.harnesses) return Env.harnesses;
    throw e;
  }
}

export async function busy(btn, fn) {
  if (!btn) return fn();
  const prev = btn.disabled;
  btn.disabled = true;
  try {
    return await fn();
  } catch (e) {
    toast(e?.message || String(e), true);
  } finally {
    btn.disabled = prev;
  }
}

export function confirmBox(text, action) {
  return new Promise(resolve => {
    const d = h('dialog', h('p', text), h('div.row', h('span.grow'),
      h('button.btn', { type: 'button', onclick: () => d.close() }, '取消'),
      h('button.btn.pri', { type: 'button', onclick: () => d.close('yes') }, action)));
    d.addEventListener('close', () => { d.remove(); resolve(d.returnValue === 'yes'); });
    document.body.append(d);
    d.showModal();
  });
}

// Subscribe to SSE /api/jobs/{id}/events with graceful fallback to polling on disconnect/unsupported
export function subscribeJobEvents(jobId, { onProgress, onDone, onError, onPoll }) {
  let closed = false;
  let es = null;
  let pollTimer = null;
  let usePolling = false;

  const startPolling = () => {
    if (closed || usePolling) return;
    usePolling = true;
    const tick = async () => {
      if (closed) return;
      try { await onPoll?.(); } catch { /* ignore transient */ }
      if (!closed) pollTimer = setTimeout(tick, 2200);
    };
    pollTimer = setTimeout(tick, 1800);
  };

  if (typeof EventSource === 'undefined') {
    startPolling();
  } else {
    try {
      es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
      const parse = e => {
        try { return JSON.parse(e.data); } catch { return e.data; }
      };
      es.addEventListener('progress', e => !closed && onProgress?.(parse(e)));
      es.addEventListener('done', e => {
        if (closed) return;
        onDone?.(parse(e));
        close();
      });
      es.addEventListener('error', e => {
        if (closed) return;
        if (e?.data) {
          onError?.(parse(e));
          close();
          return;
        }
        // Network/EOF error -> fall back to polling cleanly
        es?.close();
        es = null;
        startPolling();
      });
      es.onmessage = e => !closed && onProgress?.(parse(e));
    } catch {
      startPolling();
    }
  }

  function close() {
    closed = true;
    es?.close();
    es = null;
    clearTimeout(pollTimer);
    pollTimer = null;
  }

  return close;
}
