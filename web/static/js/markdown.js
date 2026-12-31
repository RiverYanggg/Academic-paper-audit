// Safe, 100% Pure-DOM Markdown Renderer for Preflight.
// Strictly uses document.createElement / document.createTextNode (ZERO innerHTML).
// Supports headings, paragraphs, lists (nested ul/ol), blockquotes, GFM tables,
// fenced code, inline bold/italic/code/strike, http/https links, clickable p.N links,
// and optional autoStructure for single-paragraph AI prose dumps.

function safeHttpUrl(raw) {
  const s = String(raw || '').trim();
  if (!/^https?:\/\//i.test(s)) return null;
  try {
    const u = new URL(s);
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return null;
    return u.href;
  } catch {
    return null;
  }
}

function el(tag, cls, ...kids) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  for (const k of kids) {
    if (k == null || k === false || k === '') continue;
    if (typeof k === 'string') node.appendChild(document.createTextNode(k));
    else node.appendChild(k);
  }
  return node;
}

// Safely break dense single-paragraph AI dumps into clean Markdown lists.
function autoStructureText(text) {
  const src = String(text || '').replace(/\r\n?/g, '\n').trim();
  if (!src || src.length < 50) return src;

  const outLines = [];
  for (const rawLine of src.split('\n')) {
    const line = rawLine.trim();
    if (!line || line.length < 50 || /^\s*(?:[-*•>\|#`])/.test(line)) {
      outLines.push(rawLine);
      continue;
    }

    // Pattern A: Inline numbered clauses: (1)...(2)... / （1）...（2）... / 1）...2）... / 1. ...; 2. ...
    const numRe = /(?:^|(?<=[\s。；;，,：:]))(?:\((\d+)\)|（(\d+)）|(\d+)）|(\d+)\.(?=\s))\s*/g;
    const hits = [];
    let m;
    while ((m = numRe.exec(line)) !== null) {
      const n = parseInt(m[1] || m[2] || m[3] || m[4], 10);
      if (n >= 1 && n <= 20) hits.push({ n, index: m.index, len: m[0].length });
    }
    // Require sequential sequence starting with 1 -> 2
    const seq = [];
    let expect = 1;
    for (const h of hits) {
      if (h.n === expect) {
        seq.push(h);
        expect++;
      }
    }
    if (seq.length >= 2) {
      const lead = line.slice(0, seq[0].index).trim().replace(/[：:;；]+$/, '');
      if (lead) outLines.push(lead, '');
      for (let i = 0; i < seq.length; i++) {
        const start = seq[i].index + seq[i].len;
        const end = i + 1 < seq.length ? seq[i + 1].index : line.length;
        const body = line.slice(start, end).trim().replace(/[；;]+$/, '');
        if (body) outLines.push(`${seq[i].n}. ${body}`);
      }
      outLines.push('');
      continue;
    }

    // Don't re-split already-formatted single numbered list lines
    if (/^\s*\d+[.)、）]\s+/.test(line)) {
      outLines.push(rawLine);
      continue;
    }

    // Pattern B: Semicolon-separated multi-clause formulas / observations (>= 3 clauses, >= 90 chars)
    if (line.length >= 90) {
      const parts = splitTopLevelSemicolons(line);
      if (parts.length >= 3) {
        const first = parts[0];
        const hasLeadColon = /[：:]\s*$/.test(first) || (first.length < 48 && !/[=≈<>±]/.test(first));
        if (hasLeadColon) {
          outLines.push(first.replace(/[：:]\s*$/, ''), '');
          for (let i = 1; i < parts.length; i++) outLines.push(`- ${parts[i]}`);
        } else {
          for (const p of parts) outLines.push(`- ${p}`);
        }
        outLines.push('');
        continue;
      }
    }

    outLines.push(rawLine);
  }
  return outLines.join('\n').trim();
}

function splitTopLevelSemicolons(line) {
  const parts = [];
  let buf = '';
  let depth = 0;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (ch === '(' || ch === '（' || ch === '[' || ch === '「') depth++;
    else if (ch === ')' || ch === '）' || ch === ']' || ch === '」') depth = Math.max(0, depth - 1);
    if (ch === '；' && depth === 0) {
      const trimmed = buf.trim();
      if (trimmed) parts.push(trimmed);
      buf = '';
    } else {
      buf += ch;
    }
  }
  const tail = buf.trim();
  if (tail) parts.push(tail);
  return parts;
}

// Inline parser: code -> md-link -> bare-url -> bold -> strike -> italic -> p.N page links
function appendPageLinkedText(parent, text, onPage) {
  if (!onPage) {
    parent.appendChild(document.createTextNode(text));
    return;
  }
  const parts = text.split(/(\bp\.\s?\d+(?:[–-]\d+)?|第\s?\d+\s?页)/);
  for (let i = 0; i < parts.length; i++) {
    const seg = parts[i];
    if (!seg) continue;
    if (i % 2 === 0) {
      parent.appendChild(document.createTextNode(seg));
    } else {
      const m = seg.match(/\d+/);
      if (m) {
        const btn = el('button', 'plink', seg);
        btn.type = 'button';
        const pnum = parseInt(m[0], 10);
        btn.addEventListener('click', () => onPage(pnum));
        parent.appendChild(btn);
      } else {
        parent.appendChild(document.createTextNode(seg));
      }
    }
  }
}

function appendInline(parent, text, onPage, depth = 0) {
  if (!text) return;
  if (depth > 4) {
    appendPageLinkedText(parent, text, onPage);
    return;
  }

  // Combined priority regex for inline tokens
  const tokenRe = /`([^`\n]+)`|\[([^\]\n]+)\]\(([^)\s]+)\)|(https?:\/\/[^\s<>()「」『』【】，。；、]+)|\*\*([^*\n]+?)\*\*|~~([^~\n]+?)~~|(?<![A-Za-z0-9_*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![A-Za-z0-9_*])/g;

  let last = 0;
  let m;
  while ((m = tokenRe.exec(text)) !== null) {
    if (m.index > last) {
      appendPageLinkedText(parent, text.slice(last, m.index), onPage);
    }

    if (m[1] !== undefined) {
      // Inline code (no page linking inside code)
      parent.appendChild(el('code', 'md-code', m[1]));
    } else if (m[2] !== undefined && m[3] !== undefined) {
      // Markdown [label](url)
      const href = safeHttpUrl(m[3]);
      if (href) {
        const a = el('a', 'md-a');
        a.href = href;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        appendInline(a, m[2], null, depth + 1);
        parent.appendChild(a);
      } else {
        appendPageLinkedText(parent, m[2], onPage);
      }
    } else if (m[4] !== undefined) {
      // Bare URL — strip trailing punctuation cleanly
      let rawUrl = m[4];
      let trailing = '';
      while (/[.,;:!?]$/.test(rawUrl)) {
        trailing = rawUrl.slice(-1) + trailing;
        rawUrl = rawUrl.slice(0, -1);
      }
      const href = safeHttpUrl(rawUrl);
      if (href) {
        const a = el('a', 'md-a', rawUrl);
        a.href = href;
        a.target = '_blank';
        a.rel = 'noopener noreferrer';
        parent.appendChild(a);
      } else {
        parent.appendChild(document.createTextNode(rawUrl));
      }
      if (trailing) parent.appendChild(document.createTextNode(trailing));
    } else if (m[5] !== undefined) {
      const strong = el('strong');
      appendInline(strong, m[5], onPage, depth + 1);
      parent.appendChild(strong);
    } else if (m[6] !== undefined) {
      const del = el('del');
      appendInline(del, m[6], onPage, depth + 1);
      parent.appendChild(del);
    } else if (m[7] !== undefined) {
      const em = el('em');
      appendInline(em, m[7], onPage, depth + 1);
      parent.appendChild(em);
    }
    last = m.index + m[0].length;
  }

  if (last < text.length) {
    appendPageLinkedText(parent, text.slice(last), onPage);
  }
}

function appendParagraphLines(p, lines, onPage) {
  for (let i = 0; i < lines.length; i++) {
    if (i > 0) p.appendChild(document.createElement('br'));
    appendInline(p, lines[i], onPage);
  }
}

const LIST_RE = /^(\s*)(?:([-*•])|(\d+)[.)、）])\s+(.*)$/;
const HR_RE = /^\s*(?:---+|\*\*\*+|___+)\s*$/;
const TABLE_SEP_RE = /^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$/;

function isTableRow(line) {
  return /^\s*\|.+\|\s*$/.test(line);
}

function parseTableCells(line) {
  return line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map(c => c.trim());
}

function parseBlocks(lines, container, onPage) {
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];

    // Blank line
    if (!line.trim()) {
      i++;
      continue;
    }

    // Fenced code block
    const fence = line.match(/^\s*```([\w+-]*)\s*$/);
    if (fence) {
      const buf = [];
      i++;
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) {
        buf.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const code = el('code', '', buf.join('\n'));
      const pre = el('pre', 'md-pre', code);
      container.appendChild(pre);
      continue;
    }

    // Horizontal rule
    if (HR_RE.test(line)) {
      container.appendChild(el('hr', 'md-hr'));
      i++;
      continue;
    }

    // Heading (# .. ######) mapped to card-scaled h4/h5
    const hm = line.match(/^\s*(#{1,6})\s+(.+?)\s*#*$/);
    if (hm) {
      const level = Math.min(hm[1].length, 4);
      const hNode = el(level <= 2 ? 'h4' : 'h5', `md-h md-h${level}`);
      appendInline(hNode, hm[2], onPage);
      container.appendChild(hNode);
      i++;
      continue;
    }

    // Blockquote
    if (/^\s*>\s?/.test(line)) {
      const inner = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        inner.push(lines[i].replace(/^\s*>\s?/, ''));
        i++;
      }
      const bq = el('blockquote', 'md-bq');
      parseBlocks(inner, bq, onPage);
      container.appendChild(bq);
      continue;
    }

    // GFM Table
    if (isTableRow(line) && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1])) {
      const headCells = parseTableCells(line);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && isTableRow(lines[i])) {
        bodyRows.push(parseTableCells(lines[i]));
        i++;
      }
      const table = el('table', 'md-table');
      const thead = el('thead');
      const htr = el('tr');
      for (const cell of headCells) {
        const th = el('th');
        appendInline(th, cell, onPage);
        htr.appendChild(th);
      }
      thead.appendChild(htr);
      table.appendChild(thead);

      if (bodyRows.length) {
        const tbody = el('tbody');
        for (const row of bodyRows) {
          const tr = el('tr');
          for (let c = 0; c < Math.max(headCells.length, row.length); c++) {
            const td = el('td');
            appendInline(td, row[c] || '', onPage);
            tr.appendChild(td);
          }
          tbody.appendChild(tr);
        }
        table.appendChild(tbody);
      }
      container.appendChild(el('div', 'md-tw', table));
      continue;
    }

    // Nested ul / ol list
    if (LIST_RE.test(line)) {
      const items = [];
      while (i < lines.length) {
        const lm = lines[i].match(LIST_RE);
        if (lm) {
          const indent = lm[1].replace(/\t/g, '  ').length;
          const ordered = lm[3] !== undefined;
          items.push({ indent, ordered, start: parseInt(lm[3], 10) || 1, lines: [lm[4]] });
          i++;
        } else if (items.length && /^\s{2,}\S/.test(lines[i]) && !/^\s*```/.test(lines[i])) {
          items[items.length - 1].lines.push(lines[i].trim());
          i++;
        } else {
          break;
        }
      }

      // Build nested list DOM using indent stack
      const stack = [];
      let rootList = null;
      for (const it of items) {
        const tag = it.ordered ? 'ol' : 'ul';
        const list = () => {
          const node = el(tag, it.ordered ? 'md-ol' : 'md-ul');
          if (it.ordered && it.start > 1) node.start = it.start; // items set apart by blank lines keep their numbers
          return node;
        };
        while (stack.length > 1 && it.indent < stack[stack.length - 1].indent) {
          stack.pop();
        }
        if (!stack.length) {
          rootList = list();
          stack.push({ indent: it.indent, list: rootList, lastLi: null });
        } else if (it.indent > stack[stack.length - 1].indent + 1 && stack[stack.length - 1].lastLi) {
          const sub = list();
          stack[stack.length - 1].lastLi.appendChild(sub);
          stack.push({ indent: it.indent, list: sub, lastLi: null });
        } else if (stack[stack.length - 1].list.tagName.toLowerCase() !== tag && stack.length === 1) {
          container.appendChild(rootList);
          rootList = list();
          stack[0] = { indent: it.indent, list: rootList, lastLi: null };
        }
        const li = el('li');
        appendParagraphLines(li, it.lines, onPage);
        stack[stack.length - 1].list.appendChild(li);
        stack[stack.length - 1].lastLi = li;
      }
      if (rootList) container.appendChild(rootList);
      continue;
    }

    // Paragraph (collect consecutive non-block lines)
    const pLines = [line.trim()];
    i++;
    while (i < lines.length) {
      const next = lines[i];
      if (!next.trim() || /^\s*(?:```|#{1,6}\s|>\s?)/.test(next) || HR_RE.test(next) || LIST_RE.test(next)
        || (isTableRow(next) && i + 1 < lines.length && TABLE_SEP_RE.test(lines[i + 1]))) {
        break;
      }
      pLines.push(next.trim());
      i++;
    }
    const p = el('p', 'md-p');
    appendParagraphLines(p, pLines, onPage);
    container.appendChild(p);
  }
}

export function renderMarkdown(src, { onPage = null, autoStructure = false, compact = false } = {}) {
  const root = el('div', compact ? 'md md-compact' : 'md');
  const raw = String(src || '').replace(/\r\n?/g, '\n').trim();
  if (!raw) return root;
  const prepared = autoStructure ? autoStructureText(raw) : raw;
  parseBlocks(prepared.split('\n'), root, onPage);
  return root;
}
