// XSS-safe DOM helpers, shared vocabulary and text helpers. Dynamic text only ever becomes text nodes.
import { renderMarkdown } from './markdown.js';

export { renderMarkdown };

export const h = (tag, attrs, ...kids) => {
  const [t, ...cls] = tag.split('.');
  const el = document.createElement(t || 'div');
  if (cls.length) el.className = cls.join(' ');
  if (attrs && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) {
    kids.unshift(attrs);
    attrs = null;
  }
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'class') el.className = (el.className ? el.className + ' ' : '') + v;
    else if (k === 'dataset' && typeof v === 'object') {
      for (const [dk, dv] of Object.entries(v)) if (dv != null) el.dataset[dk] = String(dv);
    } else if (k in el && !['list', 'form', 'style'].includes(k)) el[k] = v;
    else el.setAttribute(k, String(v));
  }
  return put(el, kids, true);
};

export function put(el, kids, add = false) {
  const flat = [kids].flat(9).filter(x => x != null && x !== false && x !== '');
  if (add) el.append(...flat);
  else el.replaceChildren(...flat);
  return el;
}

export const appEl = () => document.getElementById('app');
export const set = (el, ...kids) => put(el, kids, false);
export const render = (...kids) => put(appEl(), kids, false);

// A button with a small menu. `buildFn(close)` runs on every opening, so entries are always current.
export function popMenu(trigger, buildFn, { up = false } = {}) {
  const menu = h('div.pop' + (up ? '.left' : ''), { hidden: true });
  const wrap = h('div.pop-wrap', trigger, menu);
  const close = () => { menu.hidden = true; trigger.setAttribute('aria-expanded', 'false'); };
  trigger.setAttribute('aria-expanded', 'false');
  trigger.addEventListener('click', () => {
    if (!menu.hidden) return close();
    set(menu, buildFn(close));
    menu.hidden = false;
    trigger.setAttribute('aria-expanded', 'true');
  });
  const onDoc = e => { if (!menu.hidden && !wrap.contains(e.target)) close(); };
  const onKey = e => { if (e.key === 'Escape' && !menu.hidden) { e.stopPropagation(); close(); trigger.focus(); } };
  document.addEventListener('click', onDoc);
  document.addEventListener('keydown', onKey, true);
  return { wrap, destroy() { document.removeEventListener('click', onDoc); document.removeEventListener('keydown', onKey, true); } };
}

// ------------------------------------------------------------------ Formatters
const two = n => String(n).padStart(2, '0');
export function when(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  const same = d.toDateString() === new Date().toDateString();
  return same ? `${two(d.getHours())}:${two(d.getMinutes())}` : `${d.getMonth() + 1}月${d.getDate()}日`;
}
export const clock = sec => { const s = Math.max(0, Math.floor(sec)); return `${Math.floor(s / 60)}:${two(s % 60)}`; };

// ------------------------------------------------------------------ Vocabulary
export const MODES = { full: '全文核查', citation_only: '参考文献核查', program_only: '程序检查' };
export const ENGINE = { codex: 'Codex', antigravity: 'AntiGravity', claude: 'Claude Code', deepseek: 'DeepSeek' };
export const GROUPS = [['参考文献', ['citation.']], ['表格与统计', ['numeric.']], ['图表与曲线', ['randomness.', 'figure.']], ['正文', ['text.']]];

// Five internal severities are shown as three levels.
export const LEVELS = { high: '严重', mid: '一般', low: '轻微' };
const LEVEL_OF = { BLOCKER: 'high', HIGH: 'high', MEDIUM: 'mid' };
export const levelOf = f => LEVEL_OF[f.severity] || 'low';
export const levelCounts = ({ open: c = {} } = {}) => ({ high: (c.BLOCKER || 0) + (c.HIGH || 0), mid: c.MEDIUM || 0, low: (c.LOW || 0) + (c.INFO || 0) });
export const SEV_ORDER = { BLOCKER: 0, HIGH: 1, MEDIUM: 2, LOW: 3, INFO: 4 };

export const CHECK_ZH = {
  'citation.placeholder': '文献占位符',
  'citation.verify': '文献真实性',
  'citation.retracted': '撤稿文献',
  'randomness.prng_figure': '伪随机曲线',
  'randomness.shared_noise': '曲线共享噪声',
  'randomness.typed_digits': '手工键入数值',
  'figure.duplicate': '图像重复',
  'figure.metadata': '图片元数据',
  'figure.garbled_text': '插图乱码',
  'numeric.table_mean': '表格均值',
  'numeric.partition_sum': '比例之和',
  'numeric.row_reuse': '重复行与方差',
  'numeric.bold_best': '最优值加粗',
  'numeric.stat_recheck': '统计检验',
  'numeric.abstract_trace': '摘要数字',
  'text.llm_residue': 'AI 对话残留',
  'text.hidden': '隐藏文字',
  'text.placeholder': '正文占位符',
  'text.tortured': '异常替换短语',
  'text.crossref': '图表引用',
  'text.ai_disclosure': 'AI 使用声明',
  'logic.agent': 'AI 通读',
};

export function extractPageFromLocation(loc, fallbackPage) {
  if (typeof fallbackPage === 'number' && fallbackPage > 0) return fallbackPage;
  const m = String(loc || '').match(/(?:\bp\.?\s*|第\s*)(\d+)/i);
  return m ? parseInt(m[1], 10) : null;
}

export const pageOf = f => f.locate?.[0]?.page || extractPageFromLocation(f.location, f.page);

export function clean(text) {
  let s = String(text || '');
  // Remove parenthetical dev config hints like （tex:） / (gallery:) / (data:) / (--online)
  s = s.replace(/[（(]\s*(?:tex|gallery|data|logs|code|pdf|cache)\s*[:：][^）)]*[）)]/gi, '');
  s = s.replace(/[（(]\s*--[a-z0-9_-]+(?:\s+[^\s）)]+)?\s*[）)]/gi, '');
  // Clean standalone technical file / flag names
  s = s.replace(/\bsignals\.json\b/gi, '程序扫描结果');
  s = s.replace(/\breview\.json\b/gi, 'AI 审读结果');
  s = s.replace(/\bpreflight\.yaml\b/gi, '项目配置');
  s = s.replace(/(?<!\S)(?:--online|--only\s+citation)(?!\S)/gi, '');
  // Replace raw dot-delimited check IDs (e.g. citation.verify, numeric.table_mean) with friendly Chinese
  for (const [cid, zh] of Object.entries(CHECK_ZH)) {
    if (!cid.includes('.')) continue;
    const escaped = cid.replace(/\./g, '\\.');
    s = s.replace(new RegExp(`\\b${escaped}\\b`, 'g'), zh);
  }
  // Clean orphaned empty parens and duplicate spaces/punctuation
  s = s.replace(/[（(]\s*[）)]/g, '');
  s = s.replace(/\s{2,}/g, ' ').replace(/([，。；：])\s*([，。；])/g, '$1').trim();
  return s;
}

// 原文「…」 / 对照「…」 are quotes from the paper; everything else is explanation.
export function evidenceParts(text) {
  const src = String(text || '');
  const out = [];
  let at = 0;
  const push = t => { const s = t.replace(/^[\s，。；;、]+|[\s，；;、]+$/g, ''); if (s) out.push({ text: s }); };
  for (const m of src.matchAll(/(?:原文|对照)\s*[:：]?\s*「([\s\S]*?)」/g)) {
    push(src.slice(at, m.index));
    if (m[1].trim()) out.push({ quote: true, text: m[1].trim() });
    at = m.index + m[0].length;
  }
  push(src.slice(at));
  return out;
}

export function splitPoints(text) {
  return clean(text).split(/\n+|(?:^|\s|(?<=[；;。：:]))(?=\d{1,2}(?:[、)）]|\.(?!\d)))/)
    .map(x => x.replace(/^\s*\d{1,2}(?:[、)）]|\.(?!\d))\s*/, '').trim()).filter(Boolean);
}

// Passages the authors left unfinished (XX.X%, Section ??, [TODO …]) are quoted as they stand, and marked.
const UNFINISHED = /X{2,}\.X+\s?%?|X{2,}\s?%|(?<![A-Za-z])X{3,}(?![A-Za-z])|\?{2,}|\[(?:TODO|TBD|FIXME|CITE|cite|REF|ref)\b[^\]]*\]|\b(?:TODO|TBD|FIXME)\b|[Ll]orem ipsum/g;
export function quoted(text) {
  const s = String(text).normalize('NFC').replace(/[\u2f00-\u2fdf\ufb00-\ufb06\u{1d400}-\u{1d7ff}]/gu, c => c.normalize('NFKC'))
    .replace(/[\u200b-\u200f\u2060-\u2064\ufeff\u00ad]/g, '').replace(/(?:[\ue000-\uf8ff\ufffd]|\(cid:\d+\))+/g, '[符号]');
  const out = [];
  let at = 0;
  for (const m of s.matchAll(UNFINISHED)) {
    out.push(s.slice(at, m.index), h('mark', { title: '论文原稿中未写完的内容' }, m[0]));
    at = m.index + m[0].length;
  }
  return [...out, s.slice(at)];
}
