// Export dialog: sign here by hand or with an image, or export without a signature.
import { api, busy, toast } from './api.js';
import { h, set } from './dom.js';

const W = 960;       // canvas pixels; shown at half size
const H = 340;
const PEN = '#1d1d1f';

// Bounding box of everything drawn, or null for an empty pad.
function inkBox(cx) {
  const { width: w, height: ht } = cx.canvas;
  const { data } = cx.getImageData(0, 0, w, ht);
  let [x0, y0, x1, y1] = [w, ht, -1, -1];
  for (let y = 0; y < ht; y++) for (let x = 0; x < w; x++) {
    if (data[(y * w + x) * 4 + 3] > 40) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  }
  return x1 < 0 ? null : [x0, y0, x1 - x0 + 1, y1 - y0 + 1];
}

// A photo or scan of a signature: the paper becomes transparent, the ink stays.
function dropPaper(image) {
  const { data } = image;
  let clear = 0;
  const light = new Uint32Array(256);
  for (let i = 0; i < data.length; i += 4) {
    if (data[i + 3] < 250) clear++;
    light[Math.round(0.3 * data[i] + 0.59 * data[i + 1] + 0.11 * data[i + 2])]++;
  }
  if (clear > data.length / 4 * 0.05) return image;                       // already cut out
  let paper = 255;
  for (let seen = 0; paper > 0 && seen < data.length / 4 * 0.4; paper--) seen += light[paper];
  const hi = paper * 0.86;
  const lo = paper * 0.55;
  for (let i = 0; i < data.length; i += 4) {
    const l = 0.3 * data[i] + 0.59 * data[i + 1] + 0.11 * data[i + 2];
    data[i + 3] = Math.round(255 * Math.min(1, Math.max(0, (hi - l) / (hi - lo))));
  }
  return image;
}

export async function openExport({ path, state, onState }) {
  let format = 'pdf';
  let saved = null;         // signature stored on the server and still shown
  let dirty = false;        // the pad holds something new
  if (state() !== 'none') saved = (await api(path + '/sign')).image;

  const cv = h('canvas', { width: W, height: H, 'aria-label': '签字区' });
  const cx = cv.getContext('2d', { willReadFrequently: true });
  Object.assign(cx, { lineWidth: 5, lineCap: 'round', lineJoin: 'round', strokeStyle: PEN });
  const shown = h('img', { alt: '已有签字', hidden: true });
  const hint = h('span.pad-hint', '在此签字');
  const file = h('input', { type: 'file', accept: 'image/*', hidden: true, onchange: () => load(file.files?.[0]) });
  const pick = h('button.link', { type: 'button', onclick: () => file.click() }, '导入签名');
  const wipe = h('button.link', { type: 'button', onclick: () => { saved = null; dirty = false; cx.clearRect(0, 0, W, H); paint(); } }, '清除');
  const pad = h('div.pad', cv, shown, hint);
  const note = h('span.sub');
  const seg = h('div.seg');
  const plainBtn = h('button.btn', { type: 'button', onclick: () => run(plainBtn, false) }, '直接导出');
  const signBtn = h('button.btn.pri', { type: 'button', onclick: () => run(signBtn, true) });
  const x = h('button.icon-btn', { type: 'button', 'aria-label': '关闭', onclick: () => d.close() }, '×');
  const d = h('dialog.export', { 'aria-label': '导出报告' },
    h('div.row', h('h2.grow', { tabIndex: -1, autofocus: true }, '导出报告'), seg, x),
    pad, h('div.row.pad-row', note, h('span.grow'), wipe, pick, file),
    h('div.row', h('span.grow'), plainBtn, signBtn));

  function paint() {
    const valid = Boolean(saved) && state() === 'valid';
    shown.hidden = !saved;
    if (saved) shown.src = saved;
    cv.hidden = Boolean(saved);
    hint.hidden = Boolean(saved) || dirty;
    wipe.hidden = !saved && !dirty;
    note.textContent = saved && !valid ? '结果有改动，需重新确认' : '签字即确认已核对所列问题';
    plainBtn.hidden = valid;
    signBtn.textContent = valid ? '导出' : '签字并导出';
    signBtn.disabled = !saved && !dirty;
    set(seg, [['pdf', 'PDF'], ['html', 'HTML']].map(([k, zh]) => h('button' + (format === k ? '.on' : ''), {
      type: 'button', 'aria-pressed': String(format === k), onclick: () => { format = k; paint(); },
    }, zh)));
  }

  // ---------------------------------------------------------------- Pen and image
  let last = null;
  const at = e => { const r = cv.getBoundingClientRect(); return [((e.clientX - r.left) / r.width) * W, ((e.clientY - r.top) / r.height) * H]; };
  const line = p => { cx.beginPath(); cx.moveTo(...last); cx.lineTo(...p); cx.stroke(); last = p; };
  cv.onpointerdown = e => { cv.setPointerCapture(e.pointerId); last = at(e); line(last); if (!dirty) { dirty = true; paint(); } };
  cv.onpointermove = e => { if (last) for (const m of e.getCoalescedEvents?.() || [e]) line(at(m)); };
  cv.onpointerup = cv.onpointercancel = () => { last = null; };

  async function load(f) {
    file.value = '';
    if (!f) return;
    const url = URL.createObjectURL(f);
    try {
      const img = new Image();
      img.src = url;
      await img.decode();
      const big = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
      const tmp = h('canvas', { width: Math.max(1, Math.round(img.naturalWidth * big)), height: Math.max(1, Math.round(img.naturalHeight * big)) });
      const tx = tmp.getContext('2d', { willReadFrequently: true });
      tx.drawImage(img, 0, 0, tmp.width, tmp.height);
      tx.putImageData(dropPaper(tx.getImageData(0, 0, tmp.width, tmp.height)), 0, 0);
      const b = inkBox(tx);
      if (!b) { toast('图片中没有识别到签名', true); return; }
      const k = Math.min(W * 0.62 / b[2], H * 0.62 / b[3]);
      cx.clearRect(0, 0, W, H);
      cx.drawImage(tmp, ...b, (W - b[2] * k) / 2, H * 0.44 - b[3] * k / 2, b[2] * k, b[3] * k);
      saved = null;
      dirty = true;
    } catch {
      toast('无法读取这张图片，请使用 PNG 或 JPG', true);
    } finally {
      URL.revokeObjectURL(url);
      paint();
    }
  }
  pad.ondragover = e => { e.preventDefault(); e.stopPropagation(); pad.classList.add('over'); };
  pad.ondragleave = () => pad.classList.remove('over');
  pad.ondrop = e => { e.preventDefault(); e.stopPropagation(); pad.classList.remove('over'); load(e.dataTransfer.files?.[0]); };

  function image() {
    if (saved) return saved;
    const b = inkBox(cx);
    if (!b) throw new Error('请先签字');
    const out = h('canvas', { width: b[2], height: b[3] });
    out.getContext('2d').drawImage(cv, ...b, 0, 0, b[2], b[3]);
    return out.toDataURL('image/png');
  }

  // ---------------------------------------------------------------- Export
  const run = (btn, sign) => busy(btn, async () => {
    const label = btn.textContent;
    const other = btn === signBtn ? plainBtn : signBtn;
    const was = other.disabled;
    other.disabled = true;
    try {
      if (sign && !(saved && state() === 'valid')) onState((await api(path + '/sign', { image: image() })).sign_state);
      if (!sign && !saved && state() !== 'none') onState((await api(path + '/sign', undefined, 'DELETE')).sign_state);   // cleared above
      btn.textContent = '正在生成…';
      await download(`/api${path}/export?format=${format}`, `/api${path}/export?format=html&inline=1&print=1`);
      d.close();
    } finally {
      btn.textContent = label;
      other.disabled = was;
    }
  });

  d.addEventListener('close', () => d.remove());
  document.body.append(d);
  paint();
  d.showModal();
}

async function download(href, printPage) {
  const res = await fetch(href);
  if (res.status === 501) { window.open(printPage, '_blank', 'noopener'); return; }      // nothing here can make a PDF: print from this browser
  if (!res.ok) throw new Error('导出失败，请重试');
  const name = decodeURIComponent((res.headers.get('content-disposition') || '').split("''")[1] || '核查报告');
  const a = h('a', { href: URL.createObjectURL(await res.blob()), download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  toast('已导出');
}
