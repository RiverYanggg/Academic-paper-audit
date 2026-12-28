// XSS-safe DOM helpers, lightweight Markdown renderer, and academic audit formatters.
// All dynamic strings flow through textContent (never innerHTML).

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

const two = n => String(n).padStart(2, '0');

export function when(ts) {
  if (!ts) return '—';
  let d;
  if (typeof ts === 'number') {
    d = new Date(ts > 1e12 ? ts : ts * 1000);
  } else {
    d = new Date(String(ts).replace(/([+-]\d\d)(\d\d)$/, '$1:$2'));
  }
  if (Number.isNaN(d.getTime())) return String(ts);
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}`;
}

export function fmtDuration(sec) {
  if (sec == null || Number.isNaN(Number(sec))) return '—';
  const s = Math.max(0, Math.round(Number(sec)));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  return r ? `${m}m ${r}s` : `${m}m`;
}

export function fmtBytes(bytes) {
  if (!bytes || bytes <= 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1048576).toFixed(2)} MB`;
}

export async function copyText(text, toastFn, okMsg = '已复制到剪贴板') {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const t = h('textarea', { value: text, style: 'position:fixed;opacity:0;pointer-events:none' });
    document.body.append(t);
    t.select();
    document.execCommand('copy');
    t.remove();
  }
  toastFn?.(okMsg);
}

export const SEV_ORDER = { BLOCKER: 0, HIGH: 1, MEDIUM: 2, LOW: 3, INFO: 4 };
export const SEV_META = {
  BLOCKER: { label: '底线', en: 'BLOCKER', cls: 'BLOCKER' },
  HIGH: { label: '高危', en: 'HIGH', cls: 'HIGH' },
  MEDIUM: { label: '需核对', en: 'MEDIUM', cls: 'MEDIUM' },
  LOW: { label: '轻微', en: 'LOW', cls: 'LOW' },
  INFO: { label: '提示', en: 'INFO', cls: 'INFO' },
};

export const CERTAINTY_META = {
  confirmed: { label: '已证实', cls: 'bad' },
  probable: { label: '较可能', cls: 'warn' },
  uncertain: { label: '待核实', cls: 'muted' },
};

export const TRIAGE_META = {
  open: { label: '待处理', cls: 'muted' },
  resolved: { label: '已解决', cls: 'ok' },
  dismissed: { label: '已忽略', cls: 'info' },
};

export const MODE_LABEL = {
  full: '完整核查 (程序 + AI)',
  program_only: '仅程序扫描',
  citation_only: '仅引用核验',
};

export const HARNESS_LABEL = {
  codex: 'Codex',
  antigravity: 'AntiGravity',
  claude: 'Claude Code',
  deepseek: 'DeepSeek Harness',
  program_only: '纯程序检查',
  precomputed: '预计算报告',
};

export const CATEGORY_ZH = {
  citation: '参考文献',
  randomness: '曲线与随机数',
  numeric: '表格与统计',
  figure: '图像完整性',
  text: '正文与文本风险',
  logic: '论证与逻辑',
  code: '代码与数据',
  trace: '结果溯源',
};

export const STATE_META = {
  queued: { label: '排队中', cls: 'queued' },
  running: { label: '核查中', cls: 'running' },
  done: { label: '已完成', cls: 'done' },
  failed: { label: '失败', cls: 'failed' },
  cancelled: { label: '已取消', cls: 'cancelled' },
};

export function extractPageFromLocation(loc, fallbackPage) {
  if (typeof fallbackPage === 'number' && fallbackPage > 0) return fallbackPage;
  const m = String(loc || '').match(/(?:\bp\.?\s*|第\s*)(\d+)/i);
  return m ? parseInt(m[1], 10) : null;
}

// Parse structured evidence containing 原文「...」, 对照「...」, 重算：...
export function renderEvidence(text, key, onPage) {
  const src = String(text || '');
  if (!src.trim()) return h('p.sub.small', '无额外文字证据');
  const lines = src.split('\n');
  const blocks = [];
  const rest = [];
  let i = 0;

  while (i < lines.length) {
    const l = lines[i];
    if (/^(原文|对照)「/.test(l)) {
      const kind = l.startsWith('原文') ? 'a' : 'b';
      const label = kind === 'a' ? '原文' : '对照';
      let buf = l.slice(3);
      while (!buf.endsWith('」') && i + 1 < lines.length) buf += '\n' + lines[++i];
      if (buf.endsWith('」')) buf = buf.slice(0, -1);
      blocks.push(h(`div.ev-q.${kind}`, h('span.ev-lb', label), h('div', buf)));
      i++;
      continue;
    }
    if (l.startsWith('重算：') || l.startsWith('复算：')) {
      blocks.push(h('div.ev-calc', h('span.ev-lb', '重算'), h('code', l.slice(3).trim())));
      i++;
      continue;
    }
    if (l.trim()) rest.push(h('p.ev-p', onPage ? linkPagesInline(l, onPage) : l));
    i++;
  }
  return h('div.ev-box', key ? { dataset: { sk: 'ev:' + key } } : {}, blocks, rest);
}

export function linkPagesInline(text, onPage) {
  if (!onPage) return [text];
  return String(text || '').split(/(\bp\.\s?\d+(?:[–-]\d+)?|第\s?\d+\s?页)/).map((seg, idx) => {
    if (!(idx % 2)) return seg;
    const m = seg.match(/\d+/);
    if (!m) return seg;
    return h('button.plink', { type: 'button', onclick: () => onPage(parseInt(m[0], 10)) }, seg);
  });
}

// Lightweight XSS-safe Markdown renderer with clickable p.N / 第N页 links
export function md(src, onPage) {
  const inline = t => String(t).split(/(\*\*[^*\n]+\*\*|`[^`\n]+`|\bp\.\s?\d+(?:[–-]\d+)?|第\s?\d+\s?页)/).map((s, idx) => {
    if (!(idx % 2)) return s;
    if (s.startsWith('**')) return h('strong', inline(s.slice(2, -2)));
    if (s.startsWith('`')) return h('code', s.slice(1, -1));
    const m = s.match(/\d+/);
    if (onPage && m) return h('button.plink', { type: 'button', onclick: () => onPage(parseInt(m[0], 10)) }, s);
    return s;
  });

  const out = [];
  const L = String(src || '').split('\n');
  let i = 0;
  while (i < L.length) {
    const l = L[i];
    if (/^\s*```/.test(l)) {
      const b = [];
      while (++i < L.length && !/^\s*```/.test(L[i])) b.push(L[i]);
      i++;
      out.push(h('pre', b.join('\n')));
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(l)) {
      const R = [];
      while (i < L.length && /^\s*\|.*\|\s*$/.test(L[i])) {
        R.push(L[i++].trim().slice(1, -1).split('|').map(c => c.trim()));
      }
      const B = R.filter(r => !r.every(c => /^:?-+:?$/.test(c)));
      out.push(h('div.tw', h('table', B.map((r, k) => h('tr', r.map(c => h(k || B.length === R.length ? 'td' : 'th', inline(c))))))));
      continue;
    }
    const li = /^(\s*)([-*•]|\d+[.)、])\s+/;
    if (li.test(l)) {
      const ol = /^\s*\d/.test(l);
      const K = [];
      while (i < L.length && (li.test(L[i]) || (/^\s{2,}\S/.test(L[i]) && K.length))) {
        const m = L[i].match(li);
        if (m) K.push([m[1].length > 1, L[i].slice(m[0].length)]);
        else K[K.length - 1][1] += ' ' + L[i].trim();
        i++;
      }
      out.push(h(ol ? 'ol' : 'ul', K.map(([indent, txt]) => h('li' + (indent ? '.d' : ''), inline(txt)))));
      continue;
    }
    if (/^>\s?/.test(l)) {
      const b = [];
      while (i < L.length && /^>\s?/.test(L[i])) b.push(L[i++].replace(/^>\s?/, ''));
      out.push(h('blockquote', inline(b.join('\n'))));
      continue;
    }
    if (/^#{1,5}\s/.test(l)) {
      out.push(h('h4', inline(l.replace(/^#+\s/, ''))));
      i++;
      continue;
    }
    if (!l.trim() || /^\s*(---+|\*\*\*+)\s*$/.test(l)) {
      i++;
      continue;
    }
    const b = [l];
    while (++i < L.length && L[i].trim() && !/^\s*(```|\||#{1,5}\s|>|[-*•]\s|\d+[.)、]\s)/.test(L[i])) b.push(L[i]);
    out.push(h('p', inline(b.join('\n'))));
  }
  return out;
}
