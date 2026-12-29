// Hash SPA Router for Academic Paper Audit Studio.
import { dashboardView } from './dashboard.js';
import { h, render } from './dom.js';
import { printView } from './print_view.js';
import { submitView } from './submit.js';
import { workspaceView } from './workspace.js';

let cleanup = null;

async function route() {
  cleanup?.();
  cleanup = null;
  const parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  const [head, id, sub] = parts;
  document.title = '论文可信度核查 · Academic Paper Audit';

  try {
    if (head === 'new') {
      cleanup = await submitView(id);
    } else if (head === 'jobs' && id) {
      cleanup = sub === 'print' ? await printView(id) : await workspaceView(id, sub || 'findings');
    } else {
      cleanup = await dashboardView();
    }
  } catch (e) {
    render(
      h('main.page',
        h('div.card.empty',
          h('h2', '页面加载出错'),
          h('p.sub', e?.message || String(e)),
          h('p', { style: 'margin-top:1.2rem' }, h('a.btn.pri', { href: '#/' }, '返回核查工作台'))))
    );
  }
}

// A file dropped outside an upload area must not make the browser open it and leave the app. The home page
// registers its own handlers later (they run after these and accept the drop there).
const isFileDrag = e => Array.from(e.dataTransfer?.types || []).some(t => t === 'Files' || t === 'public.file-url' || t === 'application/x-moz-file');
addEventListener('dragover', e => { if (isFileDrag(e)) { e.preventDefault(); e.dataTransfer.dropEffect = 'none'; } });
addEventListener('drop', e => { if (isFileDrag(e) || e.dataTransfer?.files?.length) e.preventDefault(); });

addEventListener('hashchange', route);
route();
