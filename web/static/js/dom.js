// XSS-safe DOM helpers, canonical academic product vocabulary, custom popovers,
// inline+line-start evidence parser, and pure-DOM Markdown integration.
// All dynamic text flows exclusively through textContent / createTextNode.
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

// Custom Popover Menu (eliminates native <select> visual clashes in toolbars)
export function popMenu(triggerEl, buildFn, opts = {}) {
  const menu = h('div.pop-menu' + (opts.align === 'left' ? '.left' : '') + (opts.wide ? '.wide' : ''), {
    hidden: true,
    role: 'menu',
  });
  const wrap = h('div.pop-wrap', triggerEl, menu);
  let open = false;

  const close = () => {
    if (!open) return;
    open = false;
    menu.hidden = true;
    triggerEl.setAttribute('aria-expanded', 'false');
  };

  const toggle = e => {
    e?.stopPropagation();
    if (open) {
      close();
      return;
    }
    const content = buildFn(close);
    set(menu, content);
    open = true;
    menu.hidden = false;
    triggerEl.setAttribute('aria-expanded', 'true');
  };

  triggerEl.setAttribute('aria-haspopup', 'menu');
  triggerEl.setAttribute('aria-expanded', 'false');
  triggerEl.addEventListener('click', toggle);

  const onDoc = e => { if (open && !wrap.contains(e.target)) close(); };
  const onKey = e => { if (open && e.key === 'Escape') { e.stopPropagation(); close(); triggerEl.focus(); } };
  document.addEventListener('click', onDoc);
  document.addEventListener('keydown', onKey);

  const destroy = () => {
    document.removeEventListener('click', onDoc);
    document.removeEventListener('keydown', onKey);
  };
  wrap._cleanup = destroy;
  return { wrap, close, destroy };
}

// ------------------------------------------------------------------ Formatters
const two = n => String(n).padStart(2, '0');

export function when(ts) {
  if (!ts) return '—';
  let d;
  if (typeof ts === 'number') d = new Date(ts > 1e12 ? ts : ts * 1000);
  else d = new Date(String(ts).replace(/([+-]\d\d)(\d\d)$/, '$1:$2'));
  if (Number.isNaN(d.getTime())) return String(ts);
  const now = new Date();
  const sameDay = d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate();
  if (sameDay) return `今天 ${two(d.getHours())}:${two(d.getMinutes())}`;
  return `${two(d.getMonth() + 1)}-${two(d.getDate())} ${two(d.getHours())}:${two(d.getMinutes())}`;
}
export const fmtTime = when;

export function fmtDuration(sec) {
  if (sec == null || Number.isNaN(Number(sec))) return '';
  const s = Math.max(0, Math.round(Number(sec)));
  if (s === 0) return '';
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  const r = s % 60;
  return r ? `${m}m ${r}s` : `${m}m`;
}
export const fmtDur = fmtDuration;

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

// ------------------------------------------------------------------ Canonical Product Vocabulary
export const SEV_ORDER = { BLOCKER: 0, HIGH: 1, MEDIUM: 2, LOW: 3, INFO: 4 };
export const SEV_META = {
  BLOCKER: { label: '底线', short: '底线', en: 'BLOCKER', cls: 'BLOCKER' },
  HIGH: { label: '高危', short: '高危', en: 'HIGH', cls: 'HIGH' },
  MEDIUM: { label: '需核对', short: '需核对', en: 'MEDIUM', cls: 'MEDIUM' },
  LOW: { label: '轻微', short: '轻微', en: 'LOW', cls: 'LOW' },
  INFO: { label: '提示', short: '提示', en: 'INFO', cls: 'INFO' },
};
export const sevLabel = sev => SEV_META[sev]?.label || String(sev || '提示');

export const READINESS_META = {
  BLOCK: { label: '高危待修', cls: 'bad' },
  block: { label: '高危待修', cls: 'bad' },
  attention: { label: '高危待修', cls: 'bad' },
  REVIEW: { label: '需复核', cls: 'warn' },
  review: { label: '需复核', cls: 'warn' },
  INCOMPLETE: { label: '覆盖不全', cls: 'info' },
  incomplete: { label: '覆盖不全', cls: 'info' },
  PASS: { label: '可提交', cls: 'ok' },
  pass: { label: '可提交', cls: 'ok' },
  ready: { label: '可提交', cls: 'ok' },
  running: { label: '核查中', cls: 'info' },
  failed: { label: '核查异常', cls: 'bad' },
  cancelled: { label: '已取消', cls: 'muted' },
};

export function readinessMeta(key, counts) {
  const c = counts || {};
  if (key === 'attention' && counts && !(c.BLOCKER || 0) && !(c.HIGH || 0)) {
    return READINESS_META.REVIEW;
  }
  if (key && READINESS_META[key]) return READINESS_META[key];
  if ((c.BLOCKER || 0) > 0 || (c.HIGH || 0) > 0) return READINESS_META.BLOCK;
  if ((c.MEDIUM || 0) > 0 || (c.requires_correction || 0) > 0) return READINESS_META.REVIEW;
  if ((c.gaps || 0) > 0) return READINESS_META.INCOMPLETE;
  return READINESS_META.PASS;
}

export const CERTAINTY_META = {
  confirmed: { label: '已证实', cls: 'bad' },
  probable: { label: '较可能', cls: 'warn' },
  uncertain: { label: '待核实', cls: 'muted' },
};

export const TRIAGE_META = {
  open: { label: '待处理', cls: 'muted', icon: '' },
  resolved: { label: '已解决', cls: 'ok', icon: '✓' },
  dismissed: { label: '忽略误报', cls: 'info', icon: '—' },
};

export const STATE_META = {
  queued: { label: '准备启动', cls: 'queued' },
  running: { label: '核查中', cls: 'running' },
  done: { label: '已完成', cls: 'done' },
  failed: { label: '核查异常', cls: 'failed' },
  cancelled: { label: '已取消', cls: 'cancelled' },
};

export const MODE_LABEL = {
  full: '深度审稿',
  program_only: '快速体检',
  citation_only: '仅查参考文献',
};
export const humanMode = m => MODE_LABEL[m] || '深度审稿';

export const HARNESS_LABEL = {
  codex: 'Codex',
  antigravity: 'AntiGravity',
  claude: 'Claude Code',
  deepseek: 'DeepSeek',
  program_only: '规则引擎',
  precomputed: '预存报告',
};
export function humanHarness(id, model) {
  if (!id || id === 'program_only') return '规则引擎';
  if (id === 'precomputed') return model ? `AI 通读 (${model})` : '预存报告';
  const base = HARNESS_LABEL[id] || id;
  if (id === 'claude' && /deepseek/i.test(model || '')) return 'Claude Code · DeepSeek';
  return base;
}

export function humanSource(job) {
  if (!job) return null;
  const bid = String(job.benchmark_id || '');
  if (bid.startsWith('example:')) return '内置样例';
  if (bid === 'sample') return '合成样例';
  if (/^P\d+$/i.test(bid)) return `基准论文 ${bid.toUpperCase()}`;
  if (bid.startsWith('harness:')) return `基准报告 ${bid.split('/').pop() || ''}`.trim();
  if (job.source === 'precomputed') return '基准报告';
  return null;
}

export const CATEGORY_ZH = {
  citation: '参考文献',
  randomness: '曲线与随机数',
  numeric: '表格与统计',
  figure: '图像完整性',
  text: '正文与文本',
  logic: '论证与逻辑',
  code: '代码与数据',
  trace: '结果溯源',
};

export const CHECK_ZH = {
  'citation.placeholder': '参考文献占位符检查',
  'citation.verify': '参考文献联网真实性核验',
  'citation.retracted': '已撤稿文献比对',
  'randomness.prng_figure': '曲线伪随机数指纹检测',
  'randomness.shared_noise': '不同曲线共享噪声 / 克隆检测',
  'randomness.typed_digits': '手工键入数值痕迹检测',
  'figure.duplicate': '文内图像重复 / 裁剪复用检测',
  'figure.metadata': '图片元数据与修图痕迹检测',
  'figure.garbled_text': '插图异常乱码检测',
  'numeric.table_mean': '表格均值与汇总复算',
  'numeric.partition_sum': '比例与概率之和核验',
  'numeric.row_reuse': '表格重复行与异常方差检测',
  'numeric.bold_best': '表格加粗最优值一致性',
  'numeric.stat_recheck': '统计检验 p 值与 GRIM 复算',
  'numeric.abstract_trace': '摘要与正文数字一致性',
  'text.llm_residue': 'AI 对话残留文本检测',
  'text.hidden': '隐藏文字与提示注入检测',
  'text.placeholder': '正文占位符与未解析引用',
  'text.tortured': '异常同义词替换短语检测',
  'text.crossref': '图表编号与正文引用核对',
  'text.ai_disclosure': 'AI 辅助写作声明检查',
  'logic.agent': 'AI 独立通读与论证复核',
  'figure.gallery': '历史图库比对',
  'text.overlap': '跨论文文本查重',
  // Citation gap & verdict labels
  sources_down: '外部书目接口暂不可用',
  unverified_refs: '未匹配文献',
  unparsed_refs: '未解析条目',
  id_unchecked_refs: '未核验标识符',
  ok: '已核实',
  web: '联网匹配',
  missing: '未检出',
  altered: '疑似篡改',
  wrong_id: '编号错配',
  unparsed: '未能解析',
  authors: '作者不符',
  year: '年份不符',
  title: '标题不符',
  venue: '刊物不符',
  retracted: '已撤稿',
  unverified: '未核实',
};

export const EXAMPLE_META = {
  'example:01_fabricated_curves_and_citations': {
    title: '伪随机曲线与虚假引用演示稿',
    description: '包含克隆共享噪声曲线、表格百分比求和错误与虚构作者引用，适合体验多维度自动化取证。',
    tags: ['伪随机曲线', '共享噪声', '虚假引用', '表格算术'],
    badge: '高危取证样例',
  },
  'example:02_image_reuse_and_ai_residue': {
    title: '图像复用与 AI 生成残留演示稿',
    description: '包含文内图片重复裁剪、隐藏白色提示注入文字、AI 对话残留与未解析占位符。',
    tags: ['图像复用', '隐藏白字', 'AI 残留', '占位符'],
    badge: '图像与文本样例',
  },
  'example:03_clean_control_paper': {
    title: '规范论文对照样本',
    description: '数值、图表与真实文献均严谨一致的对照组论文，用于验证系统零高危误报表现。',
    tags: ['规范对照', '零高危误报'],
    badge: '规范对照样本',
  },
};

export function extractPageFromLocation(loc, fallbackPage) {
  if (typeof fallbackPage === 'number' && fallbackPage > 0) return fallbackPage;
  const m = String(loc || '').match(/(?:\bp\.?\s*|第\s*)(\d+)/i);
  return m ? parseInt(m[1], 10) : null;
}

export function linkPagesInline(text, onPage) {
  if (!onPage) return [String(text || '')];
  return String(text || '').split(/(\bp\.\s?\d+(?:[–-]\d+)?|第\s?\d+\s?页)/).map((seg, idx) => {
    if (!(idx % 2)) return seg;
    const m = seg.match(/\d+/);
    if (!m) return seg;
    return h('button.plink', { type: 'button', onclick: () => onPage(parseInt(m[0], 10)) }, seg);
  });
}

export function stripDevTokens(text) {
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

const API_HOST_NAMES = {
  'api.openalex.org': 'OpenAlex',
  'api.semanticscholar.org': 'Semantic Scholar',
  'api.crossref.org': 'Crossref',
  'export.arxiv.org': 'arXiv',
  'arxiv.org': 'arXiv',
  'dblp.org': 'DBLP',
  'dblp.uni-trier.de': 'DBLP',
};

export function humanApiHost(host) {
  const clean = String(host || '').trim().toLowerCase().replace(/^https?:\/\//, '').split('/')[0];
  if (!clean) return '外部学术数据库';
  if (API_HOST_NAMES[clean]) return API_HOST_NAMES[clean];
  for (const [k, v] of Object.entries(API_HOST_NAMES)) {
    if (clean.includes(k)) return v;
  }
  return clean.replace(/^api\./, '');
}

// Upgraded Evidence Parser: extracts BOTH line-start and inline 原文「...」, 对照「...」, 重算：...
// and renders remaining narrative via pure-DOM renderMarkdown(..., { onPage, compact: true }).
// Supports (text, onPage, { foldLong, flat }) as well as legacy (text, key, onPage).
export function renderEvidence(text, arg2, arg3) {
  let key = null;
  let onPage = null;
  let opts = {};
  if (typeof arg2 === 'function') {
    onPage = arg2;
    if (arg3 && typeof arg3 === 'object') opts = arg3;
  } else if (typeof arg2 === 'string') {
    key = arg2;
    if (typeof arg3 === 'function') onPage = arg3;
    else if (arg3 && typeof arg3 === 'object') opts = arg3;
  } else if (arg2 && typeof arg2 === 'object') {
    opts = arg2;
  }
  const foldLong = Boolean(opts.foldLong);
  const flat = opts.flat !== undefined ? Boolean(opts.flat) : foldLong;

  const src = String(text || '').trim();
  if (!src) return h('p.sub.small', '暂无补充证据文本');

  const quotes = [];
  const calcs = [];
  const narrativeLines = [];

  // 1. Extract inline or line-start 原文「...」 / 对照「...」 blocks
  const remaining = src.replace(/(原文|对照)「([\s\S]*?)」/g, (_, kind, body) => {
    const clean = body.trim();
    if (clean) quotes.push({ kind: kind === '原文' ? 'quote' : 'ref', label: kind, body: clean });
    return '\n';
  });

  // 2. Separate explicit 重算/复算 lines while preserving Markdown blocks (lists/tables/code)
  for (const rawLine of remaining.split('\n')) {
    const trimmed = rawLine.trim();
    if (!trimmed) {
      if (narrativeLines.length && narrativeLines[narrativeLines.length - 1] !== '') narrativeLines.push('');
      continue;
    }
    const cm = trimmed.match(/^(?:重算|复算|计算)\s*[:：]\s*(.+)$/);
    if (cm) {
      calcs.push(cm[1].trim());
      continue;
    }
    const inlineCalc = trimmed.match(/^(.+?[。；;])\s*(?:重算|复算)\s*[:：]\s*(.+)$/);
    if (inlineCalc) {
      narrativeLines.push(inlineCalc[1].trim());
      calcs.push(inlineCalc[2].trim());
      continue;
    }
    narrativeLines.push(rawLine);
  }

  const narrativeText = narrativeLines.join('\n').trim();
  let narrativeEl = null;
  if (narrativeText) {
    if (foldLong && narrativeText.length > 160) {
      const cutAt = (() => {
        const sub = narrativeText.slice(0, 145);
        const brk = Math.max(sub.lastIndexOf('。'), sub.lastIndexOf('；'), sub.lastIndexOf('\n'), sub.lastIndexOf('. '));
        return brk >= 55 ? brk + 1 : 130;
      })();
      const shortText = narrativeText.slice(0, cutAt).trim() + (cutAt < narrativeText.length ? '…' : '');
      const slot = h('div');
      let expanded = false;
      const paintNarr = () => {
        const toggleBtn = h('button.linkbtn.ev-fold-btn', {
          type: 'button',
          onclick: () => { expanded = !expanded; paintNarr(); },
        }, expanded ? '收起依据 ▴' : '展开完整依据 ▾');
        set(slot,
          renderMarkdown(expanded ? narrativeText : shortText, { onPage, compact: true, autoStructure: expanded }),
          toggleBtn);
      };
      paintNarr();
      narrativeEl = slot;
    } else {
      narrativeEl = renderMarkdown(narrativeText, { onPage, compact: true, autoStructure: true });
    }
  }

  const containerTag = flat ? 'div.ev-flat' : 'div.ev-box.ev-stack';
  return h(containerTag, key ? { dataset: { sk: 'ev:' + key } } : {},
    quotes.map(q =>
      h(q.kind === 'quote' ? 'div.ev-quote' : 'div.ev-ref',
        h('span.ev-lb', q.label),
        h('span', linkPagesInline(q.body, onPage)))),
    calcs.map(c =>
      h('div.ev-calc',
        h('span.ev-lb', '复算'),
        h('code', c))),
    narrativeEl
  );
}

// Backward-compatible Markdown helper wrapping renderMarkdown
export function md(src, onPage) {
  return renderMarkdown(src, { onPage });
}
