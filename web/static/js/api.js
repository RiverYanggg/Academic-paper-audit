// Fetch client, SSE subscription with automatic polling fallback, shared env cache, toast & modal.
import { h } from './dom.js';

export const Env = {
  harnesses: null,
  loadedAt: 0,
  listeners: new Set(),
};

export function toast(msg, isError = false) {
  const root = document.getElementById('toasts');
  if (!root) return;
  const el = h('div.toast' + (isError ? '.bad' : ''), msg);
  root.append(el);
  setTimeout(() => el.remove(), isError ? 5500 : 2800);
}

export async function api(path, body = undefined, method = undefined) {
  const opts = {
    method: method || (body !== undefined ? 'POST' : 'GET'),
    headers: {},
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
    Env.listeners.forEach(fn => fn(info));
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

export function modal(title, body, actionsFn) {
  let d;
  const close = () => d?.close();
  const footer = h('div.row', { style: 'justify-content:flex-end;margin-top:1.2rem' },
    h('button.btn', { type: 'button', onclick: close }, '取消'),
    actionsFn ? actionsFn(close) : null);
  d = h('dialog',
    h('h2', { style: 'margin-bottom:0.85rem' }, title),
    body,
    footer);
  d.addEventListener('close', () => d.remove());
  document.body.append(d);
  d.showModal();
  return d;
}

// Subscribe to SSE /api/jobs/{id}/events with graceful fallback to polling on disconnect/unsupported
export function subscribeJobEvents(jobId, { onProgress, onLog, onFinding, onDone, onError, onPoll }) {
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
      es.addEventListener('log', e => !closed && onLog?.(parse(e)));
      es.addEventListener('finding', e => !closed && onFinding?.(parse(e)));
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
