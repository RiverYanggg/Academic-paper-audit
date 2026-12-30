// One audit: waiting page while it runs, result page once the report exists.
import { api, busy, subscribeJobEvents } from './api.js';
import { h, render } from './dom.js';
import { createProgress } from './progress.js';
import { createResult } from './result.js';

export async function jobView(id) {
  const path = '/jobs/' + encodeURIComponent(id);
  let D = null;
  let view = null;          // the mounted progress or result view
  let kind = '';
  let stop = null;
  let dead = false;

  const mount = (next, make) => {
    if (kind !== next) {
      view?.destroy?.();
      view = make();
      kind = next;
      render(view.el);
    }
    view.update(D);
  };

  function failed() {
    const j = D.job;
    const retry = h('button.btn.pri', { type: 'button', onclick: () => busy(retry, async () => { await api(path + '/retry', {}); await load(); }) }, '重试');
    const keep = j.has_signals && h('button.btn', {
      type: 'button', onclick: () => busy(keep, async () => { await api(path + '/fallback-export', {}); await load(); }),
    }, '查看已完成部分');
    return {
      el: h('main.center',
        h('h1', j.state === 'cancelled' ? '已取消' : '核查未完成'),
        j.state !== 'cancelled' && j.error && h('p.sub', j.error),
        h('div.row', h('a.btn', { href: '#/' }, '返回'), keep, retry)),
      update() {},
    };
  }

  function paint() {
    const j = D.job;
    document.title = j.title || j.filename;
    if (['queued', 'running'].includes(j.state)) {
      mount('progress', () => createProgress(id, { cancel: async () => { await api(path + '/cancel', {}); await load(); } }));
      listen();
      return;
    }
    stop?.();
    stop = null;
    if (D.report) mount('result', () => createResult(id, { reload: load }));
    else { kind = ''; mount('failed', failed); }
  }

  function listen() {
    if (stop) return;
    stop = subscribeJobEvents(id, {
      onProgress: p => {
        if (dead || !D) return;
        D = { ...D, job: { ...D.job, ...p?.job }, progress: { ...D.progress, ...p?.progress } };
        if (kind === 'progress') view.update(D);
      },
      onDone: load,
      onError: load,
      onPoll: load,
    });
  }

  async function load() {
    const next = await api(path);
    if (dead) return;
    D = next;
    paint();
  }

  await load();
  return () => { dead = true; stop?.(); view?.destroy?.(); };
}
