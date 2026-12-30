// Continuous-scroll PDF pages with highlight overlays, page/zoom control and find-in-paper.
import { SEV_ORDER, extractPageFromLocation, h, set } from './dom.js';

export function createViewer(jobId, { onPickFinding, onModeChange } = {}) {
  let pages = []; // [[w, h], ...]
  let lastPagesSig = null;
  let handled = new Set();
  let findings = [];
  let others = [];
  let lastFindingsSig = null;
  let selectedFp = null;
  let zoom = 1;
  let activePage = 1;
  let bannerTimer = null;
  let pageObserver = null;
  const toPdf = () => { if (matchMedia('(max-width:900px)').matches) onModeChange?.('pdf'); };   // one pane at a time
  const visibleRatios = new Map();
  const hlByFp = new Map(); // fingerprint -> HTMLElement[]

  const banner = h('div.pdf-banner', { hidden: true, role: 'status' });
  const scrollBox = h('div.pdf-scroll', { tabIndex: 0, 'aria-label': '论文 PDF 原文阅读区' });
  let inner = h('div.pdf-in');

  // Floating hover tooltip for .hl overlays
  const tipEl = h('div.hl-tip', { hidden: true, role: 'tooltip' });

  const hideTip = () => { tipEl.hidden = true; };
  const positionTip = e => {
    if (tipEl.hidden) return;
    const pad = 12;
    const w = tipEl.offsetWidth || 220;
    const ht = tipEl.offsetHeight || 40;
    let x = e.clientX + 14;
    let y = e.clientY - ht - 10;
    if (x + w + pad > window.innerWidth) x = Math.max(pad, window.innerWidth - w - pad);
    if (y < pad) y = Math.min(window.innerHeight - ht - pad, e.clientY + 18);
    tipEl.style.left = `${Math.round(x)}px`;
    tipEl.style.top = `${Math.round(y)}px`;
  };
  const showTip = (text, e) => {
    tipEl.textContent = text;
    tipEl.hidden = false;
    positionTip(e);
  };

  // Floating bottom zoom capsule (hidden until pages are rendered)
  const pgIn = h('input.pg-in', { type: 'text', inputMode: 'numeric', 'aria-label': '当前页码', value: '1' });
  const pgTot = h('span.sub.xs.num', '/ 1');
  const zoomPctBtn = h('button.btn.quiet.xs.num', {
    type: 'button',
    title: '恢复适合宽度 (100%)',
    onclick: () => setZoom(1),
  }, '100%');

  // ---------------------------------------------------------------- Find in PDF (⌘F / Ctrl+F)
  // Pages are images, so the browser cannot search them; the server searches the original PDF text and
  // returns normalized rects that are drawn like issue highlights.
  const modKey = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent) ? '⌘' : 'Ctrl+';
  const find = { q: '', hits: [], cur: -1, seq: 0, timer: 0, truncated: false };
  const findIn = h('input.find-in', {
    type: 'search',
    placeholder: '在论文中查找',
    'aria-label': '在论文中查找',
    autocomplete: 'off',
    spellcheck: false,
    oninput: () => { clearTimeout(find.timer); find.timer = setTimeout(runFind, 220); },
    onkeydown: e => {
      if (e.key === 'Enter') { e.preventDefault(); if (find.q !== findIn.value.trim()) runFind(); else stepFind(e.shiftKey ? -1 : 1); }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeFind(); }
    },
  });
  const findCount = h('span.find-count.num', '');
  const findSnip = h('div.find-snip', { hidden: true });
  const findPrev = h('button.btn.quiet.xs', { type: 'button', title: '上一个 (Shift+Enter)', 'aria-label': '上一个', onclick: () => stepFind(-1) }, '↑');
  const findNext = h('button.btn.quiet.xs', { type: 'button', title: '下一个 (Enter)', 'aria-label': '下一个', onclick: () => stepFind(1) }, '↓');
  const findBar = h('div.find-bar', { hidden: true, role: 'search' },
    h('div.find-row',
      findIn, findCount, findPrev, findNext,
      h('button.btn.quiet.xs', { type: 'button', title: '关闭 (Esc)', 'aria-label': '关闭查找', onclick: () => closeFind() }, '×')),
    findSnip);

  function paintFindMarks() {
    scrollBox.querySelectorAll('.shl').forEach(el => el.remove());
    find.hits.forEach((hit, i) => {
      const pgEl = scrollBox.querySelector('#pg-' + hit.page);
      if (!pgEl) return;
      for (const [x0, y0, x1, y1] of hit.rects || [hit.rect]) {
        pgEl.append(h('div.shl' + (i === find.cur ? '.cur' : ''), {
          dataset: { i },
          style: `left:${x0 * 100}%;top:${y0 * 100}%;width:${Math.max(0.3, (x1 - x0) * 100)}%;height:${Math.max(0.4, (y1 - y0) * 100)}%`,
        }));
      }
    });
  }

  function paintFindStatus() {
    const n = find.hits.length;
    findCount.textContent = !find.q ? '' : n ? `${find.cur + 1}/${n}${find.truncated ? '+' : ''}` : '无结果';
    findCount.classList.toggle('none', Boolean(find.q) && !n);
    findPrev.disabled = findNext.disabled = n < 2;
    const hit = find.hits[find.cur];
    findSnip.hidden = !hit;
    if (hit) {
      const s = hit.snippet || '';
      const i = s.toLowerCase().indexOf(find.q.toLowerCase());
      set(findSnip, h('b.num', `p.${hit.page}`), ' ',
        i < 0 ? s : [s.slice(0, i), h('mark', s.slice(i, i + find.q.length)), s.slice(i + find.q.length)]);
    }
  }

  function showFindHit(i) {
    if (!find.hits.length) return;
    find.cur = (i + find.hits.length) % find.hits.length;
    scrollBox.querySelectorAll('.shl.cur').forEach(el => el.classList.remove('cur'));
    scrollBox.querySelectorAll(`.shl[data-i="${find.cur}"]`).forEach(el => el.classList.add('cur'));
    const hit = find.hits[find.cur];
    const pgEl = scrollBox.querySelector('#pg-' + hit.page);
    if (pgEl) {
      toPdf();
      const top = pgEl.offsetTop + hit.rect[1] * pgEl.offsetHeight - scrollBox.clientHeight * 0.3;
      const left = pgEl.offsetLeft + hit.rect[0] * pgEl.offsetWidth - scrollBox.clientWidth * 0.3;
      scrollBox.scrollTo({ top: Math.max(0, top), left: zoom > 1 ? Math.max(0, left) : 0, behavior: 'smooth' });
      syncPagerUI(hit.page);
    }
    paintFindStatus();
  }

  const stepFind = d => showFindHit(find.cur + d);

  async function runFind() {
    clearTimeout(find.timer);
    const q = findIn.value.trim();
    const seq = ++find.seq;
    find.q = q;
    if (!q) { find.hits = []; find.cur = -1; paintFindMarks(); paintFindStatus(); return; }
    findCount.textContent = '…';
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/search?q=${encodeURIComponent(q)}`, { credentials: 'same-origin' });
      const data = await res.json();
      if (seq !== find.seq) return;
      find.hits = Array.isArray(data.hits) ? data.hits : [];
      find.truncated = Boolean(data.truncated);
      // start from the first hit at or after the page being read
      const from = find.hits.findIndex(x => x.page >= activePage);
      find.cur = find.hits.length ? (from < 0 ? 0 : from) : -1;
      paintFindMarks();
      if (find.hits.length) showFindHit(find.cur); else paintFindStatus();
    } catch {
      if (seq === find.seq) { findCount.textContent = '查找失败'; }
    }
  }

  function openFind(prefill = '') {
    findBar.hidden = false;
    const sel = prefill || String(window.getSelection?.() || '').trim();
    if (sel && sel.length <= 100 && !sel.includes('\n')) findIn.value = sel;
    findIn.focus();
    findIn.select();
    if (findIn.value.trim() && findIn.value.trim() !== find.q) runFind();
  }

  function closeFind() {
    findBar.hidden = true;
    find.seq++;
    find.q = '';
    find.hits = [];
    find.cur = -1;
    paintFindMarks();
    paintFindStatus();
    scrollBox.focus({ preventScroll: true });
  }

  const zoomBar = h('div.zoom-bar', { hidden: true },
    h('button.btn.quiet.xs', { type: 'button', title: '上一页 (←)', 'aria-label': '上一页', onclick: () => goToPage(activePage - 1) }, '‹'),
    pgIn,
    pgTot,
    h('button.btn.quiet.xs', { type: 'button', title: '下一页 (→)', 'aria-label': '下一页', onclick: () => goToPage(activePage + 1) }, '›'),
    h('i.zsep'),
    h('button.btn.quiet.xs', { type: 'button', title: '缩小', 'aria-label': '缩小', onclick: () => setZoom(zoom / 1.18) }, '−'),
    zoomPctBtn,
    h('button.btn.quiet.xs', { type: 'button', title: '放大', 'aria-label': '放大', onclick: () => setZoom(zoom * 1.18) }, '＋'),
    h('i.zsep'),
    h('button.btn.quiet.xs', { type: 'button', title: `查找 (${modKey}F)`, onclick: () => openFind() }, '查找')
  );

  const shell = h('section.pdf-shell', banner, findBar, scrollBox, zoomBar, tipEl);

  const computeCurPageFromScroll = () => {
    if (!pages.length) return 1;
    const y = scrollBox.scrollTop + scrollBox.clientHeight * 0.35;
    let cur = 1;
    scrollBox.querySelectorAll('.pg').forEach((el, idx) => {
      if (el.offsetTop <= y) cur = idx + 1;
    });
    return cur;
  };

  const syncPagerUI = pageNum => {
    activePage = Math.min(Math.max(1, pageNum || 1), pages.length || 1);
    pgTot.textContent = `/ ${pages.length || 1}`;
    if (document.activeElement !== pgIn) pgIn.value = String(activePage);
  };

  let scrollRaf = 0;
  scrollBox.addEventListener('scroll', () => {
    hideTip();
    if (!scrollRaf) {
      scrollRaf = requestAnimationFrame(() => {
        scrollRaf = 0;
        if (!pageObserver) syncPagerUI(computeCurPageFromScroll());
      });
    }
  }, { passive: true });

  const setupPageObserver = () => {
    pageObserver?.disconnect();
    pageObserver = null;
    visibleRatios.clear();
    if (!pages.length || typeof IntersectionObserver === 'undefined') return;

    pageObserver = new IntersectionObserver(entries => {
      for (const entry of entries) {
        const p = Number(entry.target.dataset.page);
        if (!p) continue;
        if (entry.isIntersecting) visibleRatios.set(p, entry.intersectionRatio);
        else visibleRatios.delete(p);
      }
      if (visibleRatios.size > 0) {
        let bestP = activePage;
        let bestRatio = -1;
        for (const [p, ratio] of visibleRatios.entries()) {
          if (ratio > bestRatio || (ratio === bestRatio && p < bestP)) {
            bestRatio = ratio;
            bestP = p;
          }
        }
        syncPagerUI(bestP);
      }
    }, {
      root: scrollBox,
      threshold: [0.1, 0.25, 0.5, 0.75, 0.95],
    });

    scrollBox.querySelectorAll('.pg').forEach(el => pageObserver.observe(el));
  };

  const hideBanner = () => { banner.hidden = true; clearTimeout(bannerTimer); };
  const showBanner = msg => {
    clearTimeout(bannerTimer);
    banner.hidden = false;
    banner.textContent = msg;
    bannerTimer = setTimeout(hideBanner, 2600);
  };

  const goToPage = (n, flash = false, stay = false) => {
    if (!pages.length) return;
    const target = Math.min(pages.length, Math.max(1, parseInt(n, 10) || 1));
    const el = scrollBox.querySelector('#pg-' + target);
    if (!el) return;
    if (!stay) toPdf();
    scrollBox.scrollTo({ top: Math.max(0, el.offsetTop - 12), behavior: 'smooth' });
    syncPagerUI(target);
    if (flash) {
      el.classList.remove('flash');
      void el.offsetWidth;
      el.classList.add('flash');
      setTimeout(() => el.classList.remove('flash'), 1400);
    }
  };

  pgIn.onkeydown = e => {
    if (e.key === 'Enter') { e.preventDefault(); goToPage(pgIn.value, true); pgIn.blur(); }
  };
  pgIn.onblur = () => {
    const v = parseInt(pgIn.value, 10);
    if (v && v !== activePage) goToPage(v, false);
    else syncPagerUI(activePage);
  };

  const setZoom = nextZ => {
    zoom = Math.min(3, Math.max(0.55, nextZ));
    // Keep the evidence being looked at where it is on screen
    const box = scrollBox.getBoundingClientRect();
    const mid = el => { const b = el.getBoundingClientRect(); return [b.left + b.width / 2, b.top + b.height / 2]; };
    const marks = [...scrollBox.querySelectorAll('.hl.hl-act')];
    const mark = marks.find(el => el.classList.contains('hl-key')) || marks[0];
    const was = mark && mid(mark);
    const held = was && was[1] > box.top && was[1] < box.bottom;
    const ratio = scrollBox.scrollTop / (scrollBox.scrollHeight || 1);
    inner.style.width = zoom === 1 ? '' : `${Math.round(100 * zoom)}%`;
    inner.style.maxWidth = zoom === 1 ? '960px' : 'none';
    zoomPctBtn.textContent = zoom === 1 ? '适合' : `${Math.round(zoom * 100)}%`;
    scrollBox.scrollTop = ratio * scrollBox.scrollHeight;
    if (held) {
      const now = mid(mark);
      scrollBox.scrollTop += now[1] - was[1];
      scrollBox.scrollLeft += zoom > 1 ? now[0] - (box.left + scrollBox.clientWidth / 2) : 0;
    }
  };

  function renderLoadingSkeleton() {
    zoomBar.hidden = true;
    set(scrollBox, h('div.pdf-skel'));
  }

  function drawPages(nextPages) {
    const prevCount = pages.length;
    const keepTop = prevCount ? scrollBox.scrollTop : 0;
    pages = nextPages || [];
    if (!pages.length) {
      pageObserver?.disconnect();
      pageObserver = null;
      hlByFp.clear();
      renderLoadingSkeleton();
      return;
    }

    zoomBar.hidden = false;
    const style = zoom === 1 ? 'max-width:960px' : `width:${Math.round(100 * zoom)}%;max-width:none`;
    inner = h('div.pdf-in', { style },
      pages.map(([w, ht], idx) =>
        h('div.pg', {
          id: 'pg-' + (idx + 1),
          dataset: { page: idx + 1 },
          style: `aspect-ratio:${w || 612}/${ht || 792}`,
        },
          h('img', {
            src: `/api/jobs/${encodeURIComponent(jobId)}/pages/${idx + 1}.jpg`,
            loading: idx < 3 ? 'eager' : 'lazy',
            alt: `第 ${idx + 1} 页`,
          }),
          h('span.pg-num.num', `${idx + 1} / ${pages.length}`))));

    scrollBox.replaceChildren(inner);
    if (keepTop) scrollBox.scrollTop = keepTop;
    setupPageObserver();
    mountMarks();
    paintFindMarks();
    syncPagerUI(activePage);
  }

  // Mount .hl overlays ONCE per findings/pages update; never called on selection toggle
  function mountMarks() {
    scrollBox.querySelectorAll('.hl').forEach(el => el.remove());
    hlByFp.clear();
    if (!pages.length || !(findings.length || others.length)) return;

    // Assign human #1..N numbers in severity order, draw lowest severity first so BLOCKER/HIGH sit on top
    const byPriority = [...findings].sort((a, b) =>
      (SEV_ORDER[a.severity] ?? 9) - (SEV_ORDER[b.severity] ?? 9)
      || (a.locate?.[0]?.page || 999) - (b.locate?.[0]?.page || 999)
    );
    const numByFp = new Map(byPriority.map((f, idx) => [f.fingerprint, idx + 1]));
    const drawOrder = [...others, ...[...byPriority].reverse()];

    for (const f of drawOrder) {
      const fp = f.fingerprint;
      const isSel = fp === selectedFp;
      const num = numByFp.get(fp);
      const shortTitle = String(f.title || '').length > 44
        ? String(f.title).slice(0, 44) + '…'
        : String(f.title || '');
      const tipText = shortTitle;
      const bucket = [];

      (f.locate || []).forEach((loc, li) => {
        const pgEl = scrollBox.querySelector('#pg-' + loc.page);
        if (!pgEl) return;
        const add = ([x0, y0, x1, y1], extra) => {
          const cls = [
            'hl',
            f.severity || 'MEDIUM',
            loc.role === 'fig' ? 'fig' : '',
            loc.role === 'b' ? 'role-b' : '',
            loc.conf ? 'c-' + loc.conf : '',
            extra,
            num && !handled.has(fp) ? '' : 'hl-other',
            isSel ? 'sel' : '',
          ].filter(Boolean).join(' ');
          const tip = tipText;

          const hlEl = h('div', {
            class: cls,
            role: 'button',
            tabIndex: extra ? -1 : 0,
            dataset: { fp, li },
            'aria-label': tip,
            style: `left:${x0 * 100}%;top:${y0 * 100}%;width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%`,
            onmouseenter: e => showTip(tip, e),
            onmousemove: positionTip,
            onmouseleave: hideTip,
            onclick: e => {
              e.stopPropagation();
              hideTip();
              onPickFinding?.(fp, li);
            },
            onkeydown: e => {
              if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                hideTip();
                onPickFinding?.(fp, li);
              }
            },
          });
          pgEl.append(hlEl);
          bucket.push(hlEl);
        };
        for (const r of loc.rects || []) add(r, '');
        for (const r of loc.focus || []) add(r, 'hl-key');
      });
      if (bucket.length) hlByFp.set(fp, bucket);
    }
  }

  // Findings already dealt with keep no mark on the page unless their card is open
  function setHandled(fps) {
    handled = new Set(fps);
    for (const f of findings) for (const el of hlByFp.get(f.fingerprint) || []) el.classList.toggle('hl-other', handled.has(f.fingerprint));
  }

  // Pure in-place selection toggle — NEVER destroys or recreates .hl DOM nodes
  function setSelected(nextFp, triggerPulse = false) {
    if (selectedFp && selectedFp !== nextFp) {
      for (const el of hlByFp.get(selectedFp) || []) {
        el.classList.remove('sel', 'pulse', 'hl-act');
      }
    }
    selectedFp = nextFp || null;
    scrollBox.classList.toggle('focusing', !!hlByFp.get(selectedFp)?.length);
    if (selectedFp) {
      for (const el of hlByFp.get(selectedFp) || []) {
        el.classList.add('sel');
        if (triggerPulse) {
          el.classList.remove('pulse');
          void el.offsetWidth;
          el.classList.add('pulse');
        }
      }
    }
  }

  // Of a finding's several evidence positions, the one being looked at
  const markActive = (fp, li) => {
    for (const el of hlByFp.get(fp) || []) el.classList.toggle('hl-act', Number(el.dataset.li) === li);
  };

  // Bring one evidence position into view: the key fragment when known, otherwise its first line.
  // Pages have a fixed aspect ratio, so this is exact even before the page image has loaded.
  function locateFinding(finding, locIndex = 0, { stay = false } = {}) {
    hideBanner();
    if (!finding) return false;
    setSelected(finding.fingerprint, true);

    const locs = finding.locate || [];
    const li = locs[locIndex] ? locIndex : 0;
    const loc = locs[li];
    if (loc && loc.page && loc.rects?.length) {
      const pgEl = scrollBox.querySelector('#pg-' + loc.page);
      if (pgEl) {
        if (!stay) toPdf();
        markActive(finding.fingerprint, li);
        const [x0, y0, x1, y1] = (loc.focus?.length ? loc.focus : loc.rects)[0];
        const box = scrollBox.getBoundingClientRect();
        const pg = pgEl.getBoundingClientRect();
        const tall = (y1 - y0) * pg.height;
        const lead = Math.max(24, Math.min(scrollBox.clientHeight * 0.3, (scrollBox.clientHeight - tall) / 2));
        const top = scrollBox.scrollTop + pg.top - box.top + y0 * pg.height - lead;
        const midX = scrollBox.scrollLeft + pg.left - box.left + ((x0 + x1) / 2) * pg.width;
        scrollBox.scrollTo({
          top: Math.max(0, top),
          left: zoom > 1 ? Math.max(0, midX - scrollBox.clientWidth / 2) : 0,
          // Nearby: glide, so the reader keeps their bearings. Far away: jump, a long scroll only delays.
          behavior: Math.abs(top - scrollBox.scrollTop) < scrollBox.clientHeight * 2 ? 'smooth' : 'auto',
        });
        syncPagerUI(loc.page);
        if (loc.conf === 'approx') showBanner('近似位置');
        return true;
      }
    }
    const fallbackPage = extractPageFromLocation(finding.location, finding.page);
    if (fallbackPage && pages.length) {
      goToPage(fallbackPage, true, stay);
      showBanner(`只定位到第 ${fallbackPage} 页`);
      return true;
    }
    showBanner('针对全文，无具体位置');
    return false;
  }

  renderLoadingSkeleton();

  return {
    el: shell,
    curPage: () => activePage,
    goToPage,
    setPages(nextPages) {
      const normalized = Array.isArray(nextPages) ? nextPages : [];
      const sig = JSON.stringify(normalized);
      if (sig === lastPagesSig) return;
      lastPagesSig = sig;
      drawPages(normalized);
    },
    // `more`: cards that are not issues (to verify, ruled out by AI); marked on the page only while selected
    setFindings(nextFindings, selFp, more = []) {
      const list = Array.isArray(nextFindings) ? nextFindings : [];
      const known = new Set(list.map(f => f.fingerprint));
      others = more.filter(f => !known.has(f.fingerprint));
      const sig = JSON.stringify([...list, ...others].map(f => [f.fingerprint, f.severity, f.locate || []]));
      findings = list;
      if (sig !== lastFindingsSig) {
        lastFindingsSig = sig;
        selectedFp = selFp || null;
        mountMarks();
            setSelected(selectedFp, false);
      } else {
        setSelected(selFp, false);
      }
    },
    setSelected,
    markActive,
    locateFinding,
    openFind,
    page: () => activePage,
    setHandled,
    findOpen: () => !findBar.hidden,
    findFocused: () => document.activeElement === findIn,
    destroy() {
      clearTimeout(bannerTimer);
      pageObserver?.disconnect();
      pageObserver = null;
    },
  };
}
