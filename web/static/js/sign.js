// Handwritten signature dialog. The strokes are cropped and saved as a small PNG.
import { busy } from './api.js';
import { h } from './dom.js';

export function openSign({ signed, save, clear }) {
  const W = 480;
  const H = 180;
  const dpr = 2;
  const cv = h('canvas', { width: W * dpr, height: H * dpr, 'aria-label': '签名区' });
  const cx = cv.getContext('2d');
  cx.scale(dpr, dpr);
  Object.assign(cx, { lineWidth: 2.4, lineCap: 'round', lineJoin: 'round', strokeStyle: '#1d1d1f' });
  let last = null;
  let box = null;

  const at = e => { const r = cv.getBoundingClientRect(); return [((e.clientX - r.left) / r.width) * W, ((e.clientY - r.top) / r.height) * H]; };
  const line = p => {
    cx.beginPath();
    cx.moveTo(...last);
    cx.lineTo(...p);
    cx.stroke();
    last = p;
    box = box ? [Math.min(box[0], p[0]), Math.min(box[1], p[1]), Math.max(box[2], p[0]), Math.max(box[3], p[1])] : [...p, ...p];
    ok.disabled = false;
  };
  cv.onpointerdown = e => { cv.setPointerCapture(e.pointerId); last = at(e); line(last); };
  cv.onpointermove = e => { if (last) line(at(e)); };
  cv.onpointerup = cv.onpointercancel = () => { last = null; };

  const crop = () => {
    const pad = 6;
    const x = Math.max(0, box[0] - pad), y = Math.max(0, box[1] - pad);
    const w = Math.min(W, box[2] + pad) - x, ht = Math.min(H, box[3] + pad) - y;
    const out = h('canvas', { width: Math.round(w * dpr), height: Math.round(ht * dpr) });
    out.getContext('2d').drawImage(cv, x * dpr, y * dpr, w * dpr, ht * dpr, 0, 0, out.width, out.height);
    return out.toDataURL('image/png');
  };

  const wipe = h('button.btn.quiet', { type: 'button', onclick: () => { cx.clearRect(0, 0, W, H); box = null; ok.disabled = true; } }, '重写');
  const undo = signed && h('button.btn.quiet', { type: 'button', onclick: () => busy(undo, async () => { await clear(); d.close(); }) }, '撤销签字');
  const ok = h('button.btn.pri', { type: 'button', disabled: true, onclick: () => busy(ok, async () => { await save(crop()); d.close(); }) }, '确认');
  const d = h('dialog.sign', h('h2', '签字'), cv, h('div.row', undo, wipe, h('span.grow'),
    h('button.btn', { type: 'button', onclick: () => d.close() }, '取消'), ok));
  d.addEventListener('close', () => d.remove());
  document.body.append(d);
  d.showModal();
}
