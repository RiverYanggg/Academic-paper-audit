// Waiting page: the paper being scanned on the left, the checklist ticking off on the right.
import { busy } from './api.js';
import { CHECK_ZH, GROUPS, clock, h, set } from './dom.js';

const DONE = new Set(['ok', 'partial', 'error', 'skipped']);

export function createProgress(id, { cancel }) {
  let D = null;
  let shown = 0;
  let sig = '';

  const page = h('img', { alt: '' });
  const paper = h('div.scan', page, h('i.beam'));
  const pct = h('b.num', '0');
  const bar = h('i');
  const time = h('span.sub.num');
  const list = h('ol.ticks');
  const stopBtn = h('button.btn.quiet', { type: 'button', onclick: () => busy(stopBtn, cancel) }, '取消');
  const title = h('h1');

  const el = h('main.waiting',
    paper,
    h('section.wait-main', title,
      h('div.wait-pct', h('span', pct, '%'), time),
      h('div.bar', { role: 'progressbar', 'aria-label': '核查进度' }, bar),
      list, stopBtn));

  // Turn to the next page every few seconds: the pages really are being read, in this order.
  const turnPage = () => {
    const n = D?.progress?.pages?.length || 0;
    if (!n) return;
    shown = (shown % n) + 1;
    const next = new Image();
    next.onload = () => { page.src = next.src; paper.classList.add('on'); };
    next.src = `/api/jobs/${encodeURIComponent(id)}/pages/${shown}.jpg`;
  };
  const pager = setInterval(turnPage, 3200);
  const tick = setInterval(() => {
    const t0 = D?.progress?.started || D?.job?.started;
    time.textContent = t0 && D.job.state === 'running' ? clock(Date.now() / 1000 - t0) : '';
  }, 1000);

  function rows() {
    const pg = D.progress || {};
    const steps = pg.steps || [];
    const stage = String(pg.stage || '');
    const past = s => ['render_pages', 'program_scan', 'agent_review', 'export', 'done'].indexOf(stage) > s;
    const out = [{ name: '解析论文', state: past(0) ? 'ok' : D.job.state === 'queued' ? 'wait' : 'run' }];
    // 参考文献核查 runs one group only; the other checks are out of scope, not incomplete.
    for (const [name, prefixes] of D.job.mode === 'citation_only' ? GROUPS.slice(0, 1) : GROUPS) {
      const mine = steps.filter(s => prefixes.some(p => s.id.startsWith(p)));
      if (!mine.length) { out.push({ name, state: 'wait' }); continue; }
      const done = mine.filter(s => DONE.has(s.state)).length;
      const running = mine.some(s => s.state === 'running');
      const state = done === mine.length ? (mine.some(s => s.state !== 'ok') ? 'part' : 'ok') : running || done ? 'run' : 'wait';
      out.push({
        name, state, n: mine.reduce((a, s) => a + (s.n || 0), 0), items: state === 'run' ? mine : [],
        tail: state === 'run' ? `${done}/${mine.length}` : '',
      });
    }
    if (D.job.mode === 'full' && D.job.harness !== 'program_only') {
      const end = pg.agent?.state === 'ok' ? 'ok' : 'part';
      const second = pg.agent?.pass === 2;
      out.push({ name: 'AI 通读全文', state: second ? 'ok' : past(2) ? end : pg.agent?.state === 'running' ? 'run' : 'wait' });
      out.push({ name: D.job.harness === 'codex' ? 'AI 查漏与核对' : 'AI 核对程序提醒', state: past(2) ? end : second ? 'run' : 'wait' });
    }
    out.push({ name: '生成报告', state: stage === 'done' ? 'ok' : stage === 'export' ? 'run' : 'wait' });
    return out;
  }

  const mark = state => h('i.mark.' + state, { 'aria-label': { ok: '完成', run: '进行中', wait: '等待', part: '部分完成' }[state] });

  return {
    el,
    update(next) {
      D = next;
      title.textContent = D.job.title || D.job.filename;
      const queued = D.job.state === 'queued';
      const p = queued ? 0 : Math.max(1, Math.min(99, D.progress?.percent || 1));
      pct.textContent = String(p);
      bar.style.width = p + '%';
      if (queued) time.textContent = D.job.queue_ahead ? `前面还有 ${D.job.queue_ahead} 篇` : '准备中';
      if (!shown) turnPage();
      const data = rows();
      const s = JSON.stringify(data);
      if (s === sig) return;
      const before = new Map([...list.children].map(li => [li.dataset.k, li.dataset.s]));
      sig = s;
      set(list, data.map(r => h('li.' + r.state + (before.has(r.name) && before.get(r.name) !== r.state ? '.fresh' : ''), { dataset: { k: r.name, s: r.state } },
        h('div.tick', mark(r.state), h('span.grow', r.name), r.n ? h('span.num', `${r.n} 处`) : r.tail && h('span.sub.num', r.tail)),
        r.items?.length > 0 && h('ul', r.items.map(x => h('li', mark(DONE.has(x.state) ? (x.state === 'ok' ? 'ok' : 'part') : x.state === 'running' ? 'run' : 'wait'),
          CHECK_ZH[x.id] || x.name))))));
    },
    destroy() { clearInterval(pager); clearInterval(tick); },
  };
}
