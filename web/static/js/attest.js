// 作者自查 (author self-check), kept deliberately simple:
// one list of statements the first author ticks (or marks 不适用 with a reason),
// AI 参与环节 chips, and a sticky bar that walks: 还差 N 项 → 签署 → 打开报告.
import { api, busy, modal, toast } from './api.js';
import { h, set, when } from './dom.js';

const SIG_KEY = 'apaSignImage';

export function createAttestPanel(jobId, { showFindings, goIssues, onChange } = {}) {
  const enc = encodeURIComponent(jobId);
  let A = null;
  let loading = null;
  const drafts = new Map(); // item id -> note being typed
  const timers = new Map();

  const list = h('div.att-list');
  const bar = h('div.att-bar');
  const root = h('div.pane.att', { role: 'tabpanel' }, list, bar);

  async function save(body) {
    try {
      A = await api(`/jobs/${enc}/attest`, body);
      paint();
      onChange?.(A);
    } catch (e) {
      toast(e.message, true);
    }
  }

  function saveNote(id, now = false) {
    clearTimeout(timers.get(id));
    const run = () => {
      timers.delete(id);
      if (!drafts.has(id)) return;
      const note = drafts.get(id);
      drafts.delete(id);
      save({ answers: { [id]: { note } } });
    };
    if (now) run();
    else timers.set(id, setTimeout(run, 600));
  }

  const exportUrl = (fmt, inline = false) => `/api/jobs/${enc}/attest/export?format=${fmt}${inline ? '&inline=1' : ''}`;

  // ---------------------------------------------------------------- one item
  function itemEl(it) {
    const id = it.id;
    const v = it.answer.value;
    const yes = v === 'yes';
    const na = v === 'na';
    const r = it.related;
    const triageOpen = it.kind === 'triage' ? A.findings.open + (A.findings.verify_open || 0) : 0;
    const openText = [A.findings.open && `${A.findings.open} 个问题`, A.findings.verify_open && `${A.findings.verify_open} 项需你核实`].filter(Boolean).join('、');
    const note = drafts.has(id) ? drafts.get(id) : (it.answer.note || '');

    const box = h('button.att-box' + (yes ? '.on' : ''), {
      type: 'button',
      role: 'checkbox',
      'aria-checked': String(yes),
      disabled: !yes && triageOpen > 0,
      title: triageOpen > 0 && !yes ? '请先处理问题清单中的全部问题和需你核实的事项' : '',
      onclick: () => save({ answers: { [id]: { value: yes ? null : 'yes' } } }),
    });

    const noteIn = (placeholder, must) => h('input.att-note' + (must && !note.trim() ? '.need' : ''), {
      type: 'text',
      value: note,
      placeholder,
      maxLength: 1000,
      dataset: { k: 'n:' + id },
      oninput: e => { drafts.set(id, e.target.value); saveNote(id); },
      onblur: () => saveNote(id, true),
      onkeydown: e => { if (e.key === 'Enter') { e.preventDefault(); saveNote(id, true); } },
    });

    let extra = null;
    if (na) {
      extra = h('div.att-sub-row',
        h('span.att-na-tag', '不适用'),
        noteIn('理由（必填）', true),
        h('button.linkbtn.xs', { type: 'button', onclick: () => save({ answers: { [id]: { value: null } } }) }, '撤销'));
    } else if (yes && it.evidence) {
      extra = h('div.att-sub-row', noteIn(it.evidence + '（必填）', true));
    }

    let warn = null;
    if (triageOpen > 0) {
      warn = h('div.att-warn', `问题清单还有 ${openText} 未处理`,
        h('button.linkbtn.xs', { type: 'button', onclick: () => goIssues?.() }, '去处理 ›'));
    } else if (r && r.open > 0 && it.kind !== 'triage') {
      warn = h('div.att-warn', `自动核查有 ${r.open} 个相关问题未处理`,
        h('button.linkbtn.xs', { type: 'button', onclick: () => showFindings?.(r.checks) }, '查看 ›'));
    }

    return h('div.att-item' + (it.done ? '.done' : ''), { dataset: { item: id } },
      box,
      h('div.att-main',
        h('div.att-text', it.text, it.level === 'L0' && h('span.att-red', '红线')),
        extra,
        warn),
      !yes && !na && h('button.att-na-btn', {
        type: 'button',
        onclick: () => { save({ answers: { [id]: { value: 'na' } } }).then(() => root.querySelector(`[data-k="n:${id}"]`)?.focus()); },
      }, '不适用'));
  }

  // ---------------------------------------------------------------- AI stages
  function aiBlock() {
    const picked = new Set(A.ai_stages);
    const NONE = '未使用 AI';
    const toggle = s => {
      let next;
      if (s === NONE) next = picked.has(NONE) ? [] : [NONE];
      else next = picked.has(s) ? [...picked].filter(x => x !== s) : [...[...picked].filter(x => x !== NONE), s];
      save({ ai_stages: next });
    };
    return h('section.att-group',
      h('div.att-group-h', 'AI 参与了哪些环节', h('span', '多选，会写进报告的 AI 使用声明')),
      h('div.chips.att-chips', A.ai_stages_all.map(s => h('button.chip' + (picked.has(s) ? '.on' : ''), {
        type: 'button',
        'aria-pressed': String(picked.has(s)),
        onclick: () => toggle(s),
      }, s))));
  }

  // ---------------------------------------------------------------- signing (hand-drawn or uploaded)
  function openSign() {
    let image = '';      // final PNG data URL (from upload or "上次的签名")
    let mode = 'draw';   // 'draw' | 'image'
    const pad = createSignaturePad();
    const last = localStorage.getItem(SIG_KEY) || '';

    const preview = h('div.sig-preview');
    const area = h('div.sig-area');
    const fileIn = h('input', {
      type: 'file', accept: 'image/png,image/jpeg', hidden: true,
      onchange: async e => {
        const f = e.target.files?.[0];
        e.target.value = '';
        if (!f) return;
        try {
          image = await normalizeUpload(f);
          mode = 'image';
          paintArea();
        } catch (err) { toast(err.message, true); }
      },
    });
    const okBtn = h('button.btn.pri', { type: 'button', disabled: true }, '确认签署');
    const sync = () => { okBtn.disabled = mode === 'draw' ? pad.isEmpty() : !image; };
    pad.onChange = sync;

    const tabs = h('div.seg.sig-tabs');
    function paintArea() {
      set(tabs,
        h('button' + (mode === 'draw' ? '.on' : ''), { type: 'button', onclick: () => { mode = 'draw'; paintArea(); } }, '手写签名'),
        h('button' + (mode === 'image' ? '.on' : ''), { type: 'button', onclick: () => { mode = 'image'; paintArea(); } }, '上传电子签名'));
      if (mode === 'draw') {
        set(area, pad.el, h('div.sig-tools',
          h('span', '用鼠标、触控板或手写笔在框内签名'),
          last && h('button.linkbtn.xs', { type: 'button', onclick: () => { image = last; mode = 'image'; paintArea(); } }, '使用上次的签名'),
          h('button.linkbtn.xs', { type: 'button', onclick: () => pad.clear() }, '清除')));
        pad.mount();
      } else {
        set(preview, image ? h('img', { src: image, alt: '签名预览' }) : h('span', '支持 PNG / JPG，建议白底或透明底'));
        set(area,
          h('button.sig-drop' + (image ? '.has' : ''), { type: 'button', onclick: () => fileIn.click() }, preview),
          h('div.sig-tools',
            h('span', image ? '点击图片可重新选择' : ''),
            last && image !== last && h('button.linkbtn.xs', { type: 'button', onclick: () => { image = last; paintArea(); } }, '使用上次的签名'),
            h('button.linkbtn.xs', { type: 'button', onclick: () => fileIn.click() }, image ? '重新选择' : '选择图片')));
      }
      sync();
    }

    modal('签署自查清单',
      h('div.att-sign-body',
        h('p.att-statement', A.statement),
        A.conflicts.length > 0 && h('p.att-warn', `有 ${A.conflicts.length} 项在确认时仍有未处理的自动核查问题，会如实写入报告。`),
        h('div.sig-head', h('span', '签署人（第一作者）'), tabs),
        area,
        fileIn),
      close => {
        okBtn.onclick = e => busy(e.currentTarget, async () => {
          const img = mode === 'draw' ? pad.toDataURL() : image;
          if (!img) throw new Error('请先签名');
          A = await api(`/jobs/${enc}/attest/sign`, { image: img, confirm: true });
          try { localStorage.setItem(SIG_KEY, img); } catch { /* quota: ignore */ }
          close();
          paint();
          onChange?.(A);
          toast('已签署，可以打开自查报告');
        });
        return okBtn;
      });
    paintArea();
  }

  function nextProblem() {
    const p = A.problems.find(x => x.id !== 'REPORT');
    if (!p) return;
    const el = p.id === 'AI' ? root.querySelector('.att-chips') : root.querySelector(`[data-item="${p.id}"]`);
    if (!el) return;
    el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    el.classList.add('flash');
    setTimeout(() => el.classList.remove('flash'), 1200);
  }

  function paintBar() {
    const p = A.progress;
    const pct = Math.round((p.done / Math.max(1, p.total)) * 100);
    const meter = h('div.att-meter', h('i', { style: `width:${pct}%` }));
    if (A.sign_state === 'valid') {
      const s = A.sign;
      set(bar,
        s.image && h('img.att-bar-sig', { src: s.image, alt: '签名' }),
        h('div.att-bar-info', h('b.ok', '✓ 已签署'), h('span', `${when(s.ts)} · ${s.report_id}`)),
        h('a.linkbtn.xs', { href: exportUrl('md'), download: '' }, '下载 Markdown'),
        h('a.btn.pri.sm', { href: exportUrl('html', true), target: '_blank', rel: 'noopener' }, '打开报告'));
      return;
    }
    const stale = A.sign_state === 'stale';
    if (A.can_sign) {
      set(bar,
        h('div.att-bar-info', h('b', stale ? '内容有改动，需要重新签署' : '已全部完成'), meter),
        h('button.btn.pri.sm', { type: 'button', onclick: openSign }, stale ? '重新签署' : '签署'));
      return;
    }
    const left = A.problems.filter(x => x.id !== 'REPORT').length;
    const noReport = A.problems.some(x => x.id === 'REPORT');
    set(bar,
      h('div.att-bar-info',
        h('b', noReport ? '核查完成后才能签署' : `还差 ${left} 项`),
        h('span', `必选 ${p.done}/${p.total}` + (p.optional_total ? ` · 加分 ${p.optional_done}/${p.optional_total}` : '')),
        meter),
      !noReport && h('button.btn.sm', { type: 'button', onclick: nextProblem }, '下一项'));
  }

  // ---------------------------------------------------------------- paint (focus-preserving)
  function paint() {
    if (!A) return;
    const act = document.activeElement;
    const focusKey = root.contains(act) ? act.dataset?.k : null;
    const caret = focusKey ? act.selectionStart : null;
    const scroll = root.scrollTop;

    const req = A.items.filter(i => i.required);
    const opt = A.items.filter(i => !i.required);
    set(list,
      h('header.att-head',
        h('div.att-title', '作者自查'),
        h('p.att-intro', '自动核查只能看到 PDF。请逐条确认下面的事项，全部完成后签署，即可导出自查报告。')),
      A.sections.map(sec => {
        const items = req.filter(i => i.section === sec.id);
        return items.length ? h('section.att-group', h('div.att-group-h', sec.name), items.map(itemEl)) : null;
      }),
      aiBlock(),
      opt.length > 0 && h('section.att-group.opt',
        h('div.att-group-h', '加分项', h('span', '选做，不影响签署')),
        opt.map(itemEl)));
    paintBar();

    root.scrollTop = scroll;
    if (focusKey) {
      const el = root.querySelector(`[data-k="${CSS.escape(focusKey)}"]`);
      if (el) { el.focus({ preventScroll: true }); if (caret != null) el.setSelectionRange(caret, caret); }
    }
  }

  async function refresh() {
    if (loading) return loading;
    loading = (async () => {
      try {
        A = await api(`/jobs/${enc}/attest`);
        paint();
        onChange?.(A);
      } catch (e) {
        set(list, h('div.note.err.small', e.message));
      } finally {
        loading = null;
      }
    })();
    return loading;
  }

  set(list, h('div.skel', { style: 'height:120px' }));
  return { el: root, refresh, get: () => A, destroy() { timers.forEach(clearTimeout); } };
}

// ------------------------------------------------------------------ signature pad
function createSignaturePad() {
  const canvas = h('canvas.sig-canvas', { 'aria-label': '手写签名区域' });
  const el = h('div.sig-pad', canvas, h('div.sig-line'));
  let ctx = null;
  let dpr = 1;
  let strokes = [];  // [[{x,y}]] in CSS px, kept so a resize can redraw
  let cur = null;
  const api = { el, onChange: null };

  function setup() {
    const r = canvas.getBoundingClientRect();
    if (!r.width) return false;
    dpr = Math.max(1, window.devicePixelRatio || 1);
    canvas.width = Math.round(r.width * dpr);
    canvas.height = Math.round(r.height * dpr);
    ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.strokeStyle = '#111a15';
    ctx.lineWidth = 2.6;
    strokes.forEach(drawStroke);
    return true;
  }

  function drawStroke(pts) {
    if (!pts.length) return;
    ctx.beginPath();
    ctx.moveTo(pts[0].x, pts[0].y);
    if (pts.length === 1) ctx.lineTo(pts[0].x + 0.1, pts[0].y + 0.1);
    for (let i = 1; i < pts.length - 1; i++) {
      const mx = (pts[i].x + pts[i + 1].x) / 2;
      const my = (pts[i].y + pts[i + 1].y) / 2;
      ctx.quadraticCurveTo(pts[i].x, pts[i].y, mx, my);
    }
    if (pts.length > 1) ctx.lineTo(pts[pts.length - 1].x, pts[pts.length - 1].y);
    ctx.stroke();
  }

  function redraw() {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    strokes.forEach(drawStroke);
  }

  const pos = e => {
    const r = canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  canvas.addEventListener('pointerdown', e => {
    if (!ctx && !setup()) return;
    e.preventDefault();
    try { canvas.setPointerCapture(e.pointerId); } catch { /* synthetic or inactive pointer */ }
    cur = [pos(e)];
    strokes.push(cur);
    redraw();
  });
  canvas.addEventListener('pointermove', e => {
    if (!cur) return;
    const co = e.getCoalescedEvents?.() || [];
    const evs = co.length ? co : [e];
    for (const ev of evs) cur.push(pos(ev));
    redraw();
  });
  const end = () => {
    if (!cur) return;
    cur = null;
    api.onChange?.();
  };
  canvas.addEventListener('pointerup', end);
  canvas.addEventListener('pointercancel', end);

  api.mount = () => requestAnimationFrame(() => setup());
  api.clear = () => { strokes = []; if (ctx) redraw(); api.onChange?.(); };
  api.isEmpty = () => !strokes.some(s => s.length);
  // Crop to the ink (plus padding) and scale to a fixed height, transparent PNG.
  api.toDataURL = () => {
    if (api.isEmpty()) return '';
    const pts = strokes.flat();
    const pad = 8;
    const x0 = Math.min(...pts.map(p => p.x)) - pad;
    const y0 = Math.min(...pts.map(p => p.y)) - pad;
    const w = Math.max(...pts.map(p => p.x)) + pad - x0;
    const hgt = Math.max(...pts.map(p => p.y)) + pad - y0;
    const scale = Math.min(3, 160 / hgt, 900 / w);
    const out = document.createElement('canvas');
    out.width = Math.max(1, Math.round(w * scale));
    out.height = Math.max(1, Math.round(hgt * scale));
    const c = out.getContext('2d');
    c.setTransform(scale, 0, 0, scale, -x0 * scale, -y0 * scale);
    c.lineCap = 'round';
    c.lineJoin = 'round';
    c.strokeStyle = '#111a15';
    c.lineWidth = 2.6;
    const saved = ctx;
    ctx = c;
    strokes.forEach(drawStroke);
    ctx = saved;
    return out.toDataURL('image/png');
  };
  return api;
}

// Re-encode an uploaded signature to a bounded PNG (drops metadata, caps size).
async function normalizeUpload(file) {
  if (!/^image\/(png|jpeg)$/.test(file.type)) throw new Error('仅支持 PNG 或 JPG 图片');
  if (file.size > 8 * 1024 * 1024) throw new Error('图片过大，请选择 8 MB 以内的图片');
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise((resolve, reject) => {
      const im = new Image();
      im.onload = () => resolve(im);
      im.onerror = () => reject(new Error('图片无法读取'));
      im.src = url;
    });
    const scale = Math.min(1, 900 / img.naturalWidth, 300 / img.naturalHeight);
    const c = document.createElement('canvas');
    c.width = Math.max(1, Math.round(img.naturalWidth * scale));
    c.height = Math.max(1, Math.round(img.naturalHeight * scale));
    c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    const out = c.toDataURL('image/png');
    if (out.length > 520000) throw new Error('签名图片过大，请裁剪后再上传');
    return out;
  } finally {
    URL.revokeObjectURL(url);
  }
}
