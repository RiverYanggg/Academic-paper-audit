// Split-pane PDF page reader with finding-density strip, zoom, page jumper,
// bounding-box highlight overlays (.hl), and graceful page-only jump banner.
import { modal } from './api.js';
import { SEV_ORDER, extractPageFromLocation, h, set } from './dom.js';

export function createViewer(jobId, { onPickFinding, onModeChange }) {
  let pages = []; // [[w, h], ...]
  let findings = [];
  let selectedFp = null;
  let zoom = 1;
  let bannerTimer = null;

  const strip = h('div.pg-strip', { 'aria-label': '页面问题分布导览' });
  const banner = h('div.pdf-banner', { hidden: true, role: 'status' });
  const scrollBox = h('div.pdf-scroll', { tabIndex: 0, 'aria-label': '论文 PDF 页面预览' });
  let inner = h('div.pdf-in');

  const pgIn = h('input.pg-in', { type: 'text', inputMode: 'numeric', 'aria-label': '跳转页码', value: '1' });
  const pgTot = h('span.sub.xs.num', '/ 1');

  const curPage = () => {
    const y = scrollBox.scrollTop + scrollBox.clientHeight * 0.35;
    let cur = 1;
    scrollBox.querySelectorAll('.pg').forEach((el, idx) => {
      if (el.offsetTop <= y) cur = idx + 1;
    });
    return cur;
  };

  const syncPager = () => {
    pgTot.textContent = '/ ' + (pages.length || 1);
    const cp = pages.length ? curPage() : 1;
    if (document.activeElement !== pgIn) pgIn.value = String(cp);
    strip.querySelectorAll('.pg-pill').forEach(p => {
      p.classList.toggle('cur', Number(p.dataset.p) === cp);
    });
  };

  let scrollRaf = 0;
  scrollBox.addEventListener('scroll', () => {
    if (!scrollRaf) scrollRaf = requestAnimationFrame(() => { scrollRaf = 0; syncPager(); });
  }, { passive: true });

  const hideBanner = () => { banner.hidden = true; clearTimeout(bannerTimer); };
  const showBanner = msg => {
    clearTimeout(bannerTimer);
    banner.hidden = false;
    set(banner, h('span', msg), h('button.btn.quiet.xs', { type: 'button', onclick: hideBanner }, '关闭'));
    bannerTimer = setTimeout(hideBanner, 6000);
  };

  const goToPage = (n, flash = false) => {
    const total = pages.length || 1;
    const target = Math.min(total, Math.max(1, parseInt(n, 10) || 1));
    const el = scrollBox.querySelector('#pg-' + target);
    if (!el) return;
    if (matchMedia('(max-width:960px)').matches) onModeChange?.('pdf');
    scrollBox.scrollTo({ top: Math.max(0, el.offsetTop - 12), behavior: 'smooth' });
    pgIn.value = String(target);
    if (flash) {
      el.classList.add('flash');
      setTimeout(() => el.classList.remove('flash'), 1400);
    }
    syncPager();
  };

  pgIn.onkeydown = e => {
    if (e.key === 'Enter') { e.preventDefault(); goToPage(pgIn.value, true); pgIn.blur(); }
  };
  pgIn.onblur = () => {
    const v = parseInt(pgIn.value, 10);
    if (v) goToPage(v, false);
    else syncPager();
  };

  const setZoom = nextZ => {
    zoom = Math.min(3, Math.max(0.55, nextZ));
    const ratio = scrollBox.scrollTop / (scrollBox.scrollHeight || 1);
    inner.style.width = zoom === 1 ? '' : `${Math.round(100 * zoom)}%`;
    inner.style.maxWidth = zoom === 1 ? '980px' : 'none';
    scrollBox.scrollTop = ratio * scrollBox.scrollHeight;
  };

  const showShortcuts = () => {
    modal('快捷键说明',
      h('div.sc-grid',
        [
          ['j / k', '切换下一条 / 上一条问题'],
          ['← / →', 'PDF 上一页 / 下一页'],
          ['/', '聚焦问题搜索框'],
          ['Esc', '收起当前展开的问题'],
          ['双击分栏线', '恢复默认左右栏宽'],
        ].map(([k, desc]) => [h('kbd', k), h('span.sub.small', desc)])),
      close => h('button.btn.pri', { type: 'button', onclick: close }, '知道了'));
  };

  const zoomBar = h('div.zoom-bar',
    h('button.btn.quiet.xs', { type: 'button', title: '上一页 (←)', 'aria-label': '上一页', onclick: () => goToPage(curPage() - 1) }, '‹'),
    pgIn,
    pgTot,
    h('button.btn.quiet.xs', { type: 'button', title: '下一页 (→)', 'aria-label': '下一页', onclick: () => goToPage(curPage() + 1) }, '›'),
    h('i.zsep'),
    h('button.btn.quiet.xs', { type: 'button', title: '缩小', 'aria-label': '缩小', onclick: () => setZoom(zoom / 1.18) }, '−'),
    h('button.btn.quiet.xs', { type: 'button', title: '适合宽度', onclick: () => setZoom(1) }, '适合'),
    h('button.btn.quiet.xs', { type: 'button', title: '放大', 'aria-label': '放大', onclick: () => setZoom(zoom * 1.18) }, '＋'),
    h('i.zsep'),
    h('button.btn.quiet.xs', { type: 'button', title: '快捷键', 'aria-label': '快捷键说明', onclick: showShortcuts }, '?')
  );

  const shell = h('section.pdf-shell', strip, banner, scrollBox, zoomBar);

  function paintStrip() {
    if (!pages.length) {
      strip.hidden = true;
      return;
    }
    // Aggregate findings by page (from locate boxes or stated location page)
    const perPage = new Map();
    for (const f of findings) {
      const fPages = new Set();
      for (const l of f.locate || []) if (l.page) fPages.add(Number(l.page));
      if (!fPages.size) {
        const p = extractPageFromLocation(f.location, f.page);
        if (p) fPages.add(p);
      }
      for (const p of fPages) {
        const cur = perPage.get(p) || { count: 0, topSev: 'INFO' };
        cur.count += 1;
        if ((SEV_ORDER[f.severity] ?? 9) < (SEV_ORDER[cur.topSev] ?? 9)) cur.topSev = f.severity;
        perPage.set(p, cur);
      }
    }
    if (!perPage.size) {
      strip.hidden = true;
      return;
    }
    strip.hidden = false;
    const sorted = [...perPage.entries()].sort((a, b) => a[0] - b[0]);
    set(strip,
      h('span.faint.xs', { style: 'white-space:nowrap;margin-right:.2rem' }, '问题页码:'),
      sorted.map(([p, info]) =>
        h('button.pg-pill', {
          type: 'button',
          dataset: { p },
          title: `第 ${p} 页：${info.count} 条发现`,
          onclick: () => goToPage(p, true),
        },
          h('span.pdot.' + info.topSev),
          `p.${p}`,
          info.count > 1 && h('span.faint', `(${info.count})`))));
    syncPager();
  }

  function drawPages(nextPages) {
    const prevCount = pages.length;
    const keepTop = prevCount ? scrollBox.scrollTop : 0;
    pages = nextPages || [];
    if (!pages.length) {
      scrollBox.replaceChildren(h('div.empty', { style: 'padding-top:5rem' },
        h('h3', '正在渲染论文页面…'),
        h('p.sub.small', '渲染完成后即可在此对照原文并点击定位高亮。')));
      paintStrip();
      syncPager();
      return;
    }
    const style = zoom === 1 ? 'max-width:980px' : `width:${Math.round(100 * zoom)}%;max-width:none`;
    inner = h('div.pdf-in', { style },
      pages.map(([w, ht], idx) =>
        h('div.pg', { id: 'pg-' + (idx + 1), style: `aspect-ratio:${w || 612}/${ht || 792}` },
          h('img', {
            src: `/api/jobs/${encodeURIComponent(jobId)}/pages/${idx + 1}.jpg`,
            loading: idx < 3 ? 'eager' : 'lazy',
            alt: `第 ${idx + 1} 页`,
          }),
          h('span.pg-num.num', `${idx + 1} / ${pages.length}`))));
    scrollBox.replaceChildren(inner);
    if (keepTop) scrollBox.scrollTop = keepTop;
    paintMarks();
    paintStrip();
    syncPager();
  }

  function paintMarks() {
    scrollBox.querySelectorAll('.hl').forEach(el => el.remove());
    // Draw lowest severity first so higher severity / selected stays on top
    const ordered = [...findings].sort((a, b) => (SEV_ORDER[b.severity] ?? 9) - (SEV_ORDER[a.severity] ?? 9));
    for (const f of ordered) {
      const isSel = f.fingerprint === selectedFp;
      for (const loc of f.locate || []) {
        const pgEl = scrollBox.querySelector('#pg-' + loc.page);
        if (!pgEl) continue;
        for (const [x0, y0, x1, y1] of loc.rects || []) {
          const cls = [
            'hl',
            f.severity || 'MEDIUM',
            loc.role === 'fig' ? 'fig' : '',
            loc.role === 'b' ? 'role-b' : '',
            isSel ? 'sel' : '',
          ].filter(Boolean).join(' ');
          pgEl.append(h('div', {
            class: cls,
            title: `[${f.severity_zh || f.severity}] ${f.title}`,
            style: `left:${x0 * 100}%;top:${y0 * 100}%;width:${Math.max(0.5, (x1 - x0) * 100)}%;height:${Math.max(0.5, (y1 - y0) * 100)}%`,
            onclick: e => {
              e.stopPropagation();
              onPickFinding?.(f.fingerprint);
            },
          }));
        }
      }
    }
  }

  function locateFinding(finding, locIndex = 0) {
    hideBanner();
    const locs = finding?.locate || [];
    const loc = locs[locIndex] || locs[0];
    if (loc && loc.page && loc.rects?.length) {
      const pgEl = scrollBox.querySelector('#pg-' + loc.page);
      if (pgEl) {
        if (matchMedia('(max-width:960px)').matches) onModeChange?.('pdf');
        const top = pgEl.offsetTop + loc.rects[0][1] * pgEl.offsetHeight - scrollBox.clientHeight * 0.25;
        scrollBox.scrollTo({ top: Math.max(0, top), behavior: 'smooth' });
        syncPager();
        return true;
      }
    }
    const fallbackPage = extractPageFromLocation(finding?.location, finding?.page);
    if (fallbackPage && pages.length) {
      goToPage(fallbackPage, true);
      showBanner(`无法精确定位高亮框，已为您跳转至第 ${fallbackPage} 页（${finding.location || '原文参考位置'}）`);
      return true;
    }
    return false;
  }

  return {
    el: shell,
    curPage,
    goToPage,
    setPages(nextPages) {
      if (JSON.stringify(nextPages || []) !== JSON.stringify(pages)) {
        drawPages(nextPages || []);
      }
    },
    setFindings(nextFindings, selFp) {
      findings = nextFindings || [];
      selectedFp = selFp;
      paintMarks();
      paintStrip();
    },
    setSelected(selFp) {
      selectedFp = selFp;
      paintMarks();
    },
    locateFinding,
    destroy() {
      clearTimeout(bannerTimer);
    },
  };
}
