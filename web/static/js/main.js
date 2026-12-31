// Hash router: #/ home · #/jobs/:id one audit (running → result).
import { setUnauthorizedHandler } from './api.js';
import { Auth, loadAuth, loginView, setAuthChangeHandler } from './auth.js';
import { h, render } from './dom.js';
import { homeView } from './home.js';
import { jobView } from './job.js';

let cleanup = null;
let turn = 0;

setUnauthorizedHandler(() => {
  if (Auth.state?.auth_enabled && Auth.state.authenticated) {
    Auth.state = { ...Auth.state, authenticated: false, user: null };
    route();
  }
});
setAuthChangeHandler(() => route());

async function route() {
  const mine = ++turn;
  cleanup?.();
  cleanup = null;
  document.title = 'Preflight · 论文核查';
  const [head, id] = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  try {
    const st = await loadAuth();
    if (mine !== turn) return;
    if (st.auth_enabled && !st.authenticated) {
      cleanup = loginView(() => route());
      return;
    }
    const done = await (head === 'jobs' && id ? jobView(id) : homeView());
    if (mine === turn) cleanup = done;
    else done?.();                       // the user navigated on while this view was still loading
  } catch (e) {
    if (mine === turn) render(h('main.center', h('h1', '打不开这个页面'), h('p.sub', e.message), h('a.btn', { href: '#/' }, '返回')));
  }
}

window.addEventListener('hashchange', route);
route();
