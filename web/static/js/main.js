// Hash router: #/ home · #/jobs/:id one audit (running → result).
import { h, render } from './dom.js';
import { homeView } from './home.js';
import { jobView } from './job.js';

let cleanup = null;
let turn = 0;

async function route() {
  const mine = ++turn;
  cleanup?.();
  cleanup = null;
  document.title = '论文核查';
  const [head, id] = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  try {
    const done = await (head === 'jobs' && id ? jobView(id) : homeView());
    if (mine === turn) cleanup = done;
    else done?.();                       // the user navigated on while this view was still loading
  } catch (e) {
    if (mine === turn) render(h('main.center', h('h1', '打不开这个页面'), h('p.sub', e.message), h('a.btn', { href: '#/' }, '返回')));
  }
}

window.addEventListener('hashchange', route);
route();
