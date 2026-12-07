// A PDF as something to read aloud: its text layer in reading order, cut into sentences that each know where
// they sit on the page. Pure over pdf.js's text items (no DOM), so it runs under node against a real paper.
// Design: DESIGN.md → Reading a document aloud.
import { itemRect, keyOf } from "./pdf.js";

const MAX_PAGES = 400;
const SMALL = 0.86;          // of the body size: footnotes, captions, table cells
const SUP = /^(?:[\d,*†‡§\s–-]{1,6}|[a-z])$/;
const HYPHEN = /[-­‐]/;
const REFS = /^(references|bibliography|works cited|literature cited|reference list|notes)$/i;

const median = (xs) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)] || 0;

function mode(weights) {
  let best = null;
  for (const [k, w] of weights) if (!best || w > best[1]) best = [k, w];
  return best ? best[0] : null;
}

// Consecutive items on one baseline, close together, are a line. Geometry decides, not pdf.js's hasEOL.
function linesOf(items, vp) {
  const lines = [];
  let cur = null;
  items.forEach((it, i) => {
    const [a, b] = it.transform;
    if (Math.abs(b) > Math.abs(a)) return;          // sideways text is a watermark
    if (!it.str.trim()) { if (cur && it.str) cur.parts.push(i); return; }
    const h = it.height || 0;
    if (h < 3) return;                                // hidden production marks
    const [x, y] = vp.convertToViewportPoint(it.transform[4], it.transform[5]);
    const w = it.width || 0;
    const tall = cur ? Math.max(cur.h, h) : h;
    const raised = cur && h < 0.8 * cur.h && Math.abs(y - cur.y) < cur.h;
    const sameRow = cur && Math.abs(y - cur.y) < 0.6 * tall;
    const near = cur && x - cur.x1 < 2.5 * tall && x > cur.x1 - 1.5 * tall;
    if (cur && (sameRow || raised) && near) {
      cur.parts.push(i);
      cur.x1 = Math.max(cur.x1, x + w);
      if (raised && SUP.test(it.str)) cur.sup.add(i);
      else if (h > cur.h) { cur.h = h; cur.y = y; }
    } else {
      cur = { parts: [i], sup: new Set(), x0: x, x1: x + w, y, h };
      lines.push(cur);
    }
  });
  for (const l of lines) {
    const fonts = new Map();
    l.text = "";
    for (const i of l.parts) {
      const it = items[i];
      l.text += it.str;
      if (!l.sup.has(i)) fonts.set(it.fontName, (fonts.get(it.fontName) || 0) + it.str.trim().length);
    }
    l.text = l.text.replace(/\s+/g, " ").trim();
    l.font = mode(fonts);
    l.top = l.y - l.h;
    l.bottom = l.y + 0.25 * l.h;
  }
  return lines.filter((l) => l.h >= 4 && /[\p{L}\p{N}]/u.test(l.text));
}

// Recursive XY-cut: a clear gutter splits left from right, else clear bands split top from bottom.
function order(lines) {
  if (lines.length < 2) return lines;
  const hMed = median(lines.map((l) => l.h));
  const xs = lines.map((l) => [l.x0, l.x1]).sort((p, q) => p[0] - q[0]);
  let reach = xs[0][1];
  let cut = null;
  for (const [x0, x1] of xs.slice(1)) {
    const gap = x0 - reach;
    if (gap >= Math.max(8, hMed) && (!cut || gap > cut.gap)) cut = { at: (x0 + reach) / 2, gap };
    reach = Math.max(reach, x1);
  }
  if (cut) {
    const left = lines.filter((l) => l.x1 <= cut.at);
    const right = lines.filter((l) => l.x0 >= cut.at);
    if (left.length >= 2 && right.length >= 2) return [...order(left), ...order(right)];
  }
  const rows = [...lines].sort((p, q) => (Math.abs(p.top - q.top) < 0.5 * hMed ? p.x0 - q.x0 : p.top - q.top));
  const bands = [[rows[0]]];
  let bottom = rows[0].bottom;
  for (const l of rows.slice(1)) {
    if (l.top - bottom >= 0.9 * hMed) bands.push([l]); else bands.at(-1).push(l);
    bottom = Math.max(bottom, l.bottom);
  }
  return bands.length > 1 ? bands.flatMap(order) : rows;
}

const signature = (t) => t.toLowerCase().replace(/\d+/g, "#").replace(/\s+/g, " ").trim();

// Running heads, page numbers and download stamps: what repeats page after page, mostly in the margins.
function markFurniture(pages) {
  const n = pages.length;
  const edge = new Map();
  const any = new Map();
  const marginal = (pg, l) => l.bottom < 0.1 * pg.vp.height || l.top > 0.9 * pg.vp.height;
  for (const pg of pages) {
    const seenEdge = new Set();
    const seenAny = new Set();
    for (const l of pg.lines) {
      const s = signature(l.text);
      seenAny.add(s);
      if (marginal(pg, l)) seenEdge.add(s);
    }
    for (const s of seenEdge) edge.set(s, (edge.get(s) || 0) + 1);
    for (const s of seenAny) any.set(s, (any.get(s) || 0) + 1);
  }
  const edgeMin = Math.max(2, Math.ceil(0.15 * n));
  const anyMin = Math.max(3, Math.ceil(0.5 * n));
  for (const pg of pages) {
    for (const l of pg.lines) {
      const s = signature(l.text);
      l.furniture = (marginal(pg, l) && (edge.get(s) >= edgeMin || /^(page )?#( of #)?$/.test(s)))
        || (n >= 4 && any.get(s) >= anyMin);
    }
  }
}

// Every page's lines, classified and in reading order. One pass over the document, kept for both skip settings.
export async function loadPages(doc) {
  const pages = [];
  for (let p = 1; p <= Math.min(doc.numPages, MAX_PAGES); p++) {
    const page = await doc.getPage(p);
    const vp = page.getViewport({ scale: 1 });
    const content = await page.getTextContent();
    const items = content.items.filter((it) => typeof it.str === "string");
    pages.push({ n: p, vp, items, lines: linesOf(items, vp) });
  }
  markFurniture(pages);
  const sizes = new Map();
  const body = [];
  for (const pg of pages) {
    for (const l of pg.lines) {
      if (l.furniture) continue;
      const k = Math.round(l.h * 2) / 2;
      sizes.set(k, (sizes.get(k) || 0) + l.text.length);
      body.push(l);
    }
  }
  const size = mode(sizes) || 10;
  const fonts = new Map();
  for (const l of body) if (Math.abs(l.h - size) < 0.3) fonts.set(l.font, (fonts.get(l.font) || 0) + l.text.length);
  const font = mode(fonts);
  for (const pg of pages) {
    for (const l of pg.lines) l.small = l.h <= SMALL * size;
    pg.flow = order(pg.lines.filter((l) => !l.furniture));
  }
  return { pages, size, font };
}

// Does a sentence have to end between these two lines? A heading has no full stop to say so.
function breaks(prev, next, samePage) {
  if (Math.abs(next.h - prev.h) > 0.08 * Math.max(next.h, prev.h)) return true;
  const overlap = Math.min(prev.x1, next.x1) - Math.max(prev.x0, next.x0) > 0;
  if (samePage && overlap && next.top - prev.bottom > 0.9 * prev.h) return true;
  return prev.font !== next.font && !HYPHEN.test(prev.text.at(-1)) && /^["“‘(]?[\p{Lu}\p{N}]/u.test(next.text);
}

const LEAD = /^(?:(?:see also|see|e\.g\.,?|cf\.|also|but see|for example,?)\s+)*/i;
const YEAR = /\b(?:1[6-9]|20)\d\d[a-z]?\b/;

function isCitation(inner) {
  const s = inner.replace(LEAD, "");
  if (/^pp?\.\s*[\d–-]+$/.test(s)) return true;
  if (/^(?:1[6-9]|20)\d\d[a-z]?(?:[,:]\s*(?:pp?\.\s*)?[\d–-]+)?$/.test(s)) return true;
  return /^\p{Lu}/u.test(s) && YEAR.test(s);
}

// Ranges of `text` that are inline citations: (Lyon 2003; Marx 2016), (2021, p. 695), [12], [3–5].
export function citationRanges(text) {
  const out = [];
  for (const m of text.matchAll(/\s?\(([^()\n]{1,220})\)/g)) {
    if (isCitation(m[1].trim())) out.push([m.index, m.index + m[0].length]);
  }
  for (const m of text.matchAll(/\s?\[\d{1,3}(?:\s?[,–-]\s?\d{1,3})*\]/g)) out.push([m.index, m.index + m[0].length]);
  return out.sort((p, q) => p[0] - q[0]);
}

const ABBR = /(?:^|[\s(“"])(?:e\.g|i\.e|et al|cf|vs|viz|figs?|eqs?|nos?|vol|pp?|ch|sec|dr|mr|mrs|ms|prof|st|jr|sr|inc|ltd|co|u\.s|u\.k|approx|ca|eds?|trans|rev|stat|cir|ct|supp|art|para|\p{Lu})\.$/iu;
const LONG = 900;

// [start, end) of each sentence. A newline always ends one; a full stop does unless it closes an abbreviation.
export function sentenceRanges(text) {
  const out = [];
  const push = (a, b) => {
    while (a < b && /\s/.test(text[a])) a++;
    while (b > a && /\s/.test(text[b - 1])) b--;
    if (b > a && /[\p{L}\p{N}]/u.test(text.slice(a, b))) out.push([a, b]);
  };
  // A table or list with no full stops still has to come out in speakable pieces.
  const pushCapped = (a, b) => {
    while (b - a > LONG) {
      const window = text.slice(a + LONG / 2, a + LONG);
      const at = Math.max(window.lastIndexOf("; "), window.lastIndexOf(", "), window.lastIndexOf(" "));
      const cut = at > 0 ? a + LONG / 2 + at + 1 : a + LONG;
      push(a, cut);
      a = cut;
    }
    push(a, b);
  };
  let start = 0;
  for (const m of text.matchAll(/\n|[.!?]+["”’')\]]*\s+(?=["“‘(\[]?[\p{Lu}\p{N}])/gu)) {
    const end = m.index + m[0].length;
    if (m[0] !== "\n" && m[0][0] === "." && ABBR.test(text.slice(Math.max(start, m.index - 12), m.index + 1))) continue;
    pushCapped(start, end);
    start = end;
  }
  pushCapped(start, text.length);
  return out;
}

// The document as one string in reading order, each character tied back to its text item.
// `skip` leaves out small print, inline citations, footnote marks and everything from the reference list on.
export function buildText(loaded, { skip }) {
  const { pages, size, font } = loaded;
  let flow = pages.flatMap((pg, p) => pg.flow.map((line) => ({ line, p })));
  if (skip) {
    flow = flow.filter(({ line }) => !line.small);
    const refs = flow.findIndex(({ line }, i) => i > 0.4 * flow.length && REFS.test(line.text));
    if (refs > 0) flow = flow.slice(0, refs);
  }
  const chars = [];
  const cp = [];
  const ci = [];
  const cc = [];
  const headings = [];
  let title = -2;
  const emit = (ch, p, i, c) => { chars.push(ch); cp.push(p); ci.push(i); cc.push(c); };
  const pop = () => { chars.pop(); cp.pop(); ci.pop(); cc.pop(); };
  flow.forEach(({ line, p }, k) => {
    const prev = flow[k - 1];
    const next = flow[k + 1];
    const before = !prev || breaks(prev.line, line, prev.p === p);
    if (chars.length) {
      const first = pages[p].items[line.parts[0]].str.trimStart()[0] || "";
      if (before) emit("\n", p, -1, 0);
      else if (HYPHEN.test(chars.at(-1)) && /\p{L}/u.test(chars.at(-2) || "") && /\p{Ll}/u.test(first)) pop();
      else emit(" ", p, -1, 0);
    }
    const after = !next || breaks(line, next.line, next.p === p);
    const big = line.h >= 1.08 * size;
    const styled = (big || line.font !== font) && line.text.length < 100 && !/[.,;:]$/.test(line.text);
    if (styled && before && (after || big)) { headings.push({ at: chars.length, title: line.text }); title = k; }
    else if (styled && !before && title === k - 1) { headings.at(-1).title += ` ${line.text}`; title = k; }
    for (const i of line.parts) {
      if (skip && line.sup.has(i)) continue;
      const str = pages[p].items[i].str;
      for (let c = 0; c < str.length; c++) {
        const space = /\s/.test(str[c]);
        if (space && (!chars.length || /\s/.test(chars.at(-1)))) continue;
        emit(space ? " " : str[c], p, i, c);
      }
    }
    while (chars.length && chars.at(-1) === " ") pop();
  });
  let text = chars.join("");
  let keep = null;
  if (skip) {
    const cuts = citationRanges(text);
    if (cuts.length) {
      keep = [];
      let at = 0;
      for (const [a, b] of cuts) { for (let i = at; i < a; i++) keep.push(i); at = Math.max(at, b); }
      for (let i = at; i < text.length; i++) keep.push(i);
      const shift = new Int32Array(text.length + 1);
      let n = 0;
      let j = 0;
      for (let i = 0; i <= text.length; i++) { shift[i] = n; if (keep[j] === i) { n++; j++; } }
      for (const h of headings) h.at = shift[h.at];
      text = keep.map((i) => chars[i]).join("");
    }
  }
  const pick = (arr) => Int32Array.from(keep ? keep.map((i) => arr[i]) : arr);
  const model = { pages, text, cp: pick(cp), ci: pick(ci), cc: pick(cc), headings };
  model.sentences = sentenceRanges(text).map(([a, b]) => ({ a, b, page: pages[model.cp[a]].n }));
  return model;
}

// What Kokoro is handed for a sentence. Same length as the source, so its word offsets map straight back.
export function spokenText(model, s) {
  return model.text.slice(s.a, s.b)
    .replace(/[\p{L}]*\p{Ll}\p{Lu}[\p{L}]*\p{Ll}\p{Lu}[\p{L}]*/gu, (w) => w.toLowerCase());
}

// Highlight boxes for text[a, b): page number → rects in 0-1 page fractions, one per line.
export function rectsOf(model, a, b) {
  const out = new Map();
  let run = null;
  const flush = () => {
    if (!run) return;
    const pg = model.pages[run.p];
    const r = itemRect(pg.vp, pg.items[run.i], run.c0, run.c1);
    const list = out.get(pg.n) || out.set(pg.n, []).get(pg.n);
    const last = list.at(-1);
    const gap = last ? r.left - (last.left + last.width) : 1;
    if (last && Math.abs(last.top - r.top) < 0.4 * r.height && gap > -0.01 && gap < 2 * r.height) {
      const right = Math.max(last.left + last.width, r.left + r.width);
      const bottom = Math.max(last.top + last.height, r.top + r.height);
      last.top = Math.min(last.top, r.top);
      last.width = right - last.left;
      last.height = bottom - last.top;
    } else if (r.width > 0) list.push(r);
    run = null;
  };
  for (let k = a; k < b; k++) {
    const i = model.ci[k];
    if (i < 0) continue;
    const p = model.cp[k];
    const c = model.cc[k];
    if (run && run.p === p && run.i === i && c >= run.c1) run.c1 = c + 1;
    else { flush(); run = { p, i, c0: c, c1: c + 1 }; }
  }
  flush();
  return out;
}

export function sentenceIndexAt(model, offset) {
  let lo = 0;
  let hi = model.sentences.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (model.sentences[mid].b <= offset) lo = mid + 1; else hi = mid;
  }
  return lo;
}

// The first sentence that starts on `pageNo` or later; -1 past the end.
export function firstOnPage(model, pageNo) {
  return model.sentences.findIndex((s) => s.page >= pageNo);
}

// The sentence under a click at (fx, fy) in page fractions, or the nearest one on that page.
export function sentenceAtPoint(model, pageNo, fx, fy) {
  let best = -1;
  let bestD = Infinity;
  model.sentences.forEach((s, n) => {
    if (s.page > pageNo || model.pages[model.cp[s.b - 1]].n < pageNo) return;
    for (const r of rectsOf(model, s.a, s.b).get(pageNo) || []) {
      const dx = Math.max(r.left - fx, 0, fx - (r.left + r.width));
      const dy = Math.max(r.top - fy, 0, fy - (r.top + r.height));
      const d = Math.hypot(dx, dy);
      if (d < bestD) { bestD = d; best = n; }
    }
  });
  return bestD < 0.05 ? best : -1;
}

// Where a selection's words sit in the reading text, searched on its page first. null = in skipped text.
export function locateSelection(model, pageNo, selected) {
  const q = keyOf(selected).key;
  if (q.length < 2) return null;
  const first = model.sentences.findIndex((s) => s.page === pageNo);
  const from = first < 0 ? 0 : model.sentences[Math.max(0, first - 1)].a;
  let tail = keyOf(model.text.slice(from));
  let hit = tail.key.indexOf(q);
  let base = from;
  if (hit < 0 && from > 0) { tail = keyOf(model.text); hit = tail.key.indexOf(q); base = 0; }
  if (hit < 0) return null;
  return { a: base + tail.at[hit], b: base + tail.at[hit + q.length - 1] + 1 };
}

const PAGE_CAP = 6000;

// What a quick action is told about where the selection sits: nearby sentences, the page, the section heading.
export function contextFor(model, pageNo, range) {
  const onPage = model.sentences.filter((s) => s.page === pageNo);
  const pageText = onPage.length ? model.text.slice(onPage[0].a, onPage.at(-1).b) : "";
  if (!range) return { paragraph: "", page_text: pageText.slice(0, PAGE_CAP), section: "" };
  const i = sentenceIndexAt(model, range.a);
  const j = sentenceIndexAt(model, Math.max(range.a, range.b - 1));
  const near = model.sentences.slice(Math.max(0, i - 2), j + 3);
  const section = model.headings.filter((h) => h.at <= range.a).at(-1)?.title || "";
  const start = Math.max(0, range.a - (onPage[0]?.a ?? range.a) - PAGE_CAP / 2);
  return {
    paragraph: model.text.slice(near[0].a, near.at(-1).b),
    page_text: pageText.slice(start, start + PAGE_CAP),
    section,
  };
}
