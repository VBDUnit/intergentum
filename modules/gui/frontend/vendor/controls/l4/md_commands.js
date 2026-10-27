// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Команды оформления md (М-1): над моделью, а не над DOM. Общие для RichMd
// и кодового режима MdEditor — в обоих правка уходит в TextDoc транзакцией,
// история одна. Каждая команда: (doc, hl, sel, arg) → {changes, sel} | null.
//
//   inline:  bold italic strike code link        — обернуть / снять разметку
//   block:   h1…h6 paragraph quote ul ol task    — префикс строк выделения
//            codeblock                            — обернуть строки в ```
//   insert:  hr table
//   table:   tableRowAdd tableRowDel tableColAdd tableColDel
//
// query(doc, hl, sel) → {bold, italic, strike, code, link, block: 'h2'|'quote'|'ul'|…}

import {TextDoc} from '../l1/text_doc.js';

const INLINE = {bold: ['**', 'strong'], italic: ['*', 'em'], strike: ['~~', 'strike'], code: ['`', 'code']};
const WORD = /[\p{L}\p{N}_]/u;

const range = (sel) => sel.anchor <= sel.head ? [sel.anchor, sel.head] : [sel.head, sel.anchor];
// ── Инлайн-оформление: по строкам и ячейкам ──────────────────────
// Разметка md (** * ~~ `) не переходит через строку и через | таблицы:
// выделение из нескольких строк оформляется ПО СЕГМЕНТАМ — каждая строка
// (ячейка) отдельно, без блочного префикса (# , - , > , [ ]) и без тела
// кода. Иначе «**» осталось бы висеть буквами в начале и в конце.

// Пары меток оформления kind в строке: [[open, close]] (по of у меток).
function runsOf(tokens, kind) {
  const out = [];
  let open = null;
  for (const t of tokens) {
    if (t.kind !== 'mark' || t.of !== kind) continue;
    if (!open) open = t; else { out.push([open, t]); open = null; }
  }
  return out;
}

// Начало содержимого строки: за блочным префиксом (метки без of, чекбокс).
function contentStart(text, tokens) {
  let c = /^[ \t]*/.exec(text)[0].length;
  for (const t of tokens) {
    if (t.from > c) break;
    if ((t.kind === 'mark' && !t.of) || t.kind === 'task') { c = Math.max(c, t.to); while (text[c] === ' ' || text[c] === '\t') c++; }
  }
  return c;
}

// Сегменты выделения [a, b): {l, ls, x, y, tokens} — x, y в столбцах строки.
function segments(doc, hl, a, b) {
  const out = [];
  const la = doc.lineAt(a), lb = doc.lineAt(b);
  for (let l = la; l <= lb; l++) {
    const text = doc.line(l), ls = doc.lineStart(l);
    const {tokens, line} = hl.lineTokens(l);
    if (line === 'fence-body' || tokens.some((t) => t.kind === 'hr')) continue;
    const s = Math.max(a - ls, contentStart(text, tokens)), e = Math.min(b - ls, text.length);
    if (e <= s) continue;
    // Ячейки таблицы: режем по разделителям |.
    const cuts = tokens.filter((t) => t.kind === 'table' && t.to > s && t.from < e);
    let x = s;
    for (const t of cuts.concat([{from: e, to: e}])) {
      let p = x, q = Math.min(t.from, e);
      while (p < q && /\s/.test(text[p])) p++;
      while (q > p && /\s/.test(text[q - 1])) q--;
      if (q > p) out.push({l, ls, x: p, y: q, tokens, text});
      x = Math.max(x, t.to);
    }
  }
  return out;
}

// Сегмент уже оформлен kind целиком: каждый непробельный символ — внутри пары.
function covered(seg, kind) {
  const runs = runsOf(seg.tokens, kind);
  for (let i = seg.x; i < seg.y; i++) {
    if (/\s/.test(seg.text[i])) continue;
    // Сами метки этого вида (выделение захватило ** по краю) — не текст.
    if (runs.some(([o, c]) => (i >= o.from && i < o.to) || (i >= c.from && i < c.to))) continue;
    if (!runs.some(([o, c]) => i >= o.to && i < c.from)) return false;
  }
  return true;
}

// Пара, внутри которой стоит каретка (столбец c).
function runAt(tokens, kind, c) {
  for (const r of runsOf(tokens, kind)) if (c >= r[0].to && c <= r[1].from) return r;
  return null;
}

function inlineState(doc, hl, sel, kind) {
  const [a, b] = range(sel);
  if (a === b) {
    const l = doc.lineAt(a);
    return !!runAt(hl.lineTokens(l).tokens, kind, a - doc.lineStart(l));
  }
  const segs = segments(doc, hl, a, b);
  return segs.length > 0 && segs.every((g) => covered(g, kind));
}

export function query(doc, hl, sel) {
  const [a] = range(sel);
  const l = doc.lineAt(a), text = doc.line(l);
  const line = hl.lineTokens(l).line;
  let block = 'paragraph';
  if (line && /^h[1-6]$/.test(line)) block = line;
  else if (line === 'quote') block = 'quote';
  else if (line === 'fence-body') block = 'codeblock';
  else if (/^[ \t]*[-*+][ \t]+\[[ xX]\]/.test(text)) block = 'task';
  else if (/^[ \t]*[-*+][ \t]/.test(text)) block = 'ul';
  else if (/^[ \t]*\d+[.)][ \t]/.test(text)) block = 'ol';
  const c = a - doc.lineStart(l);
  const linkAt = hl.lineTokens(l).tokens.some((t) => t.kind !== 'mark' && t.kind.split(' ').includes('link') && c >= t.from && c <= t.to);
  return {bold: inlineState(doc, hl, sel, 'strong'), italic: inlineState(doc, hl, sel, 'em'),
          strike: inlineState(doc, hl, sel, 'strike'), code: inlineState(doc, hl, sel, 'code'),
          link: linkAt, block};
}

// Слово под кареткой — для команды без выделения.
function wordAt(doc, off) {
  const l = doc.lineAt(off), ls = doc.lineStart(l), t = doc.line(l);
  let a = off - ls, b = a;
  while (a > 0 && WORD.test(t[a - 1])) a--;
  while (b < t.length && WORD.test(t[b])) b++;
  return [ls + a, ls + b];
}

// Метка кода: длиннее любой серии ` внутри; с пробелами, если текст по краю — `.
function codeMark(s) {
  let n = 0, run = 0;
  for (const ch of s) { run = ch === '`' ? run + 1 : 0; if (run > n) n = run; }
  return '`'.repeat(n + 1);
}

function toggleInline(doc, hl, sel, name, arg) {
  if (name === 'link') return link(doc, hl, sel, arg);
  const [mk0, kind] = INLINE[name];
  let [a, b] = range(sel);
  const changes = [];
  let segs, assoc = 1;
  if (a === b) {
    const l = doc.lineAt(a), ls = doc.lineStart(l), c = a - ls;
    const r = runAt(hl.lineTokens(l).tokens, kind, c);
    if (r) {
      // Каретка внутри оформленного — снять эту пару.
      changes.push({from: ls + r[0].from, to: ls + r[0].to, text: ''}, {from: ls + r[1].from, to: ls + r[1].to, text: ''});
      return finish(changes, sel);
    }
    const caret = a;
    [a, b] = wordAt(doc, a);
    assoc = caret === a ? 1 : -1;      // каретка остаётся внутри обёрнутого слова
    if (a === b) {
      // Нет слова — пустая пара, каретка между.
      return {changes: [{from: a, to: a, text: mk0 + mk0}], sel: {anchor: a + mk0.length, head: a + mk0.length}};
    }
    segs = segments(doc, hl, a, b);
  } else segs = segments(doc, hl, a, b);
  if (!segs.length) return null;
  const allOn = segs.every((g) => covered(g, kind));
  for (const g of segs) {
    // Пары этого вида, задетые сегментом: их метки уходят в любом случае —
    // снимаем оформление или сливаем с новым (никаких **a **b** c**).
    const hit = runsOf(g.tokens, kind).filter(([o, c]) => o.from < g.y && c.to > g.x);
    const del = [];
    for (const [o, c] of hit) { del.push({from: g.ls + o.from, to: g.ls + o.to, text: ''}); del.push({from: g.ls + c.from, to: g.ls + c.to, text: ''}); }
    if (!allOn) {
      const X = Math.min(g.x, ...hit.map(([o]) => o.from)), Y = Math.max(g.y, ...hit.map(([, c]) => c.to));
      const mk = kind === 'code' ? codeMark(g.text.slice(X, Y)) : mk0;
      const at = (pos, side) => {
        const d = del.find((x) => (side < 0 ? x.from : x.to) === g.ls + pos);
        if (d) d.text = mk; else del.push({from: g.ls + pos, to: g.ls + pos, text: mk});
      };
      at(X, -1); at(Y, 1);
    }
    changes.push(...del);
  }
  return finish(changes, sel, assoc);
}

// Выделение после правки: начало — за открывающими метками, конец — до закрывающих.
function finish(changes, sel, assoc) {
  const list = changes.slice().sort((x, y) => x.from - y.from || x.to - y.to);
  const [a, b] = range(sel);
  const A = TextDoc.mapPos(a, list, a === b ? (assoc || 1) : 1), B = a === b ? A : TextDoc.mapPos(b, list, -1);
  return {changes: list, sel: sel.anchor <= sel.head ? {anchor: A, head: B} : {anchor: B, head: A}};
}

function link(doc, hl, sel, url) {
  let [a, b] = range(sel);
  if (a === b) [a, b] = wordAt(doc, a);
  // Ссылка — одной строкой: выделение через строки урезается до первой.
  const la = doc.lineAt(a);
  b = Math.min(b, doc.lineStart(la) + doc.line(la).length);
  const u = url || '';
  return {changes: [{from: a, to: a, text: '['}, {from: b, to: b, text: '](' + u + ')'}],
          sel: u ? {anchor: a + 1, head: b + 1} : {anchor: b + 3, head: b + 3}};
}

// Префикс строк: снимает любой блочный префикс и ставит нужный.
const PREFIX = /^([ \t]*)(#{1,6}[ \t]+|>[ \t]?|[-*+][ \t]+\[[ xX]\][ \t]+|[-*+][ \t]+|\d+[.)][ \t]+)?/;
function setBlock(doc, hl, sel, name) {
  const [a, b] = range(sel);
  const la = doc.lineAt(a), lb = doc.lineAt(b);
  const cur = query(doc, hl, sel).block;
  const off = name === cur && name !== 'paragraph';    // повторная команда — снять
  const changes = [];
  let n = 1;
  for (let l = la; l <= lb; l++) {
    const t = doc.line(l), m = PREFIX.exec(t), ls = doc.lineStart(l);
    let p = '';
    if (!off) {
      if (/^h[1-6]$/.test(name)) p = '#'.repeat(+name[1]) + ' ';
      else if (name === 'quote') p = '> ';
      else if (name === 'ul') p = '- ';
      else if (name === 'task') p = '- [ ] ';
      else if (name === 'ol') p = (n++) + '. ';
    }
    const indent = /^h[1-6]$/.test(name) ? '' : m[1];
    const from = ls, to = ls + m[0].length;
    if (doc.getRange(from, to) !== indent + p) changes.push({from, to, text: indent + p});
  }
  if (!changes.length) return null;
  return {changes, sel: null};
}

function codeblock(doc, hl, sel) {
  const [a, b] = range(sel);
  const la = doc.lineAt(a), lb = doc.lineAt(b);
  const F = '`'.repeat(3);
  const s = doc.lineStart(la), e = doc.lineStart(lb) + doc.line(lb).length;
  return {changes: [{from: s, to: s, text: F + '\n'}, {from: e, to: e, text: '\n' + F}], sel: {anchor: a + 4, head: b + 4}};
}

function insertBlock(doc, sel, text) {
  const [, b] = range(sel);
  const l = doc.lineAt(b), e = doc.lineStart(l) + doc.line(l).length;
  const pre = doc.line(l).trim() ? '\n\n' : '\n';
  const ins = pre + text + '\n';
  return {changes: [{from: e, to: e, text: ins}], sel: {anchor: e + pre.length + 2, head: e + pre.length + 2}};
}

// Таблица: строки | a | b |, разделитель |---|---|.
const cells = (t) => t.replace(/^[ \t]*\|/, '').replace(/\|[ \t]*$/, '').split(/(?<!\\)\|/);
const rowText = (cs) => '| ' + cs.map((c) => c.trim()).join(' | ') + ' |';
function tableBounds(doc, hl, l) {
  const isT = (i) => i >= 0 && i < doc.lineCount && hl.lineTokens(i).line === 'table';
  if (!isT(l)) return null;
  let a = l, b = l;
  while (isT(a - 1)) a--;
  while (isT(b + 1)) b++;
  return {a, b};
}
function colAt(doc, off) {
  const l = doc.lineAt(off), t = doc.line(l), c = off - doc.lineStart(l);
  let n = -1;
  for (let i = 0; i < c; i++) if (t[i] === '|' && t[i - 1] !== '\\') n++;
  return Math.max(0, n);
}
function table(doc, hl, sel, op) {
  const [a] = range(sel);
  const l = doc.lineAt(a), tb = tableBounds(doc, hl, l);
  if (!tb) return null;
  const col = colAt(doc, a);
  const changes = [];
  if (op === 'tableRowAdd' || op === 'tableRowDel') {
    if (op === 'tableRowDel') {
      if (l <= tb.a + 1) return null;      // шапку и разделитель не трогаем
      const s = doc.lineStart(l) - 1, e = doc.lineStart(l) + doc.line(l).length;
      changes.push({from: s, to: e, text: ''});
      return {changes, sel: {anchor: s, head: s}};
    }
    const n = cells(doc.line(tb.a)).length;
    const at = l === tb.a ? tb.a + 1 : l;
    const e = doc.lineStart(at) + doc.line(at).length;
    const row = rowText(new Array(n).fill(''));
    changes.push({from: e, to: e, text: '\n' + row});
    return {changes, sel: {anchor: e + 3, head: e + 3}};
  }
  for (let i = tb.a; i <= tb.b; i++) {
    const cs = cells(doc.line(i));
    const delim = i === tb.a + 1;
    if (op === 'tableColAdd') cs.splice(col + 1, 0, delim ? '---' : '');
    else if (cs.length > 1) cs.splice(col, 1);
    else return null;
    const s = doc.lineStart(i);
    changes.push({from: s, to: s + doc.line(i).length, text: rowText(cs)});
  }
  return {changes, sel: null};
}

export function run(doc, hl, sel, name, arg) {
  if (INLINE[name] || name === 'link') return toggleInline(doc, hl, sel, name, arg);
  if (/^h[1-6]$/.test(name) || ['paragraph', 'quote', 'ul', 'ol', 'task'].includes(name)) return setBlock(doc, hl, sel, name);
  if (name === 'codeblock') return codeblock(doc, hl, sel);
  if (name === 'hr') return insertBlock(doc, sel, '---');
  if (name === 'table') return insertBlock(doc, sel, '|  |  |\n|---|---|\n|  |  |');
  if (/^table(Row|Col)(Add|Del)$/.test(name)) return table(doc, hl, sel, name);
  return null;
}

// Tab в таблице: следующая / предыдущая ячейка (начало текста ячейки).
// В последней ячейке последней строки — новая строка.
export function tableTab(doc, hl, sel, back) {
  const off = sel.head, l = doc.lineAt(off);
  const tb = tableBounds(doc, hl, l);
  if (!tb) return null;
  const stops = [];
  for (let i = tb.a; i <= tb.b; i++) {
    if (i === tb.a + 1) continue;
    const t = doc.line(i), ls = doc.lineStart(i);
    for (let k = 0; k < t.length; k++) {
      if (t[k] === '|' && t[k - 1] !== '\\' && k < t.trimEnd().length - 1) {
        let s = k + 1; while (t[s] === ' ') s++;
        let e = s; while (e < t.length && !(t[e] === '|' && t[e - 1] !== '\\')) e++;
        while (e > s && t[e - 1] === ' ') e--;
        stops.push([ls + s, ls + e]);
      }
    }
  }
  const i = stops.findIndex(([s, e]) => off >= s - 1 && off <= e + 1);
  const j = back ? i - 1 : i + 1;
  if (j >= 0 && j < stops.length) return {changes: [], sel: {anchor: stops[j][0], head: stops[j][1]}};
  if (!back) return table(doc, hl, {anchor: doc.lineStart(tb.b), head: doc.lineStart(tb.b)}, 'tableRowAdd');
  return {changes: [], sel};
}

// HTML (вставка из ворда, браузера) → md. Белый список, как у композера:
// оформление выживает, стили и обвес — нет.
export function htmlToMd(html) {
  const box = document.createElement('div');
  box.innerHTML = html;
  const out = [];
  const inline = (n) => {
    let s = '';
    for (const c of n.childNodes) {
      if (c.nodeType === 3) { s += c.nodeValue.replace(/\s+/g, ' ').replace(/([*_`\\[\]])/g, '\\$1'); continue; }
      if (c.nodeType !== 1) continue;
      const t = c.tagName, w = c.style || {};
      const inner = inline(c);
      if (!inner.trim() && t !== 'BR' && t !== 'IMG') { s += inner; continue; }
      if (t === 'B' || t === 'STRONG' || +w.fontWeight >= 600 || w.fontWeight === 'bold') s += '**' + inner.trim() + '**';
      else if (t === 'I' || t === 'EM' || w.fontStyle === 'italic') s += '*' + inner.trim() + '*';
      else if (t === 'S' || t === 'DEL' || t === 'STRIKE') s += '~~' + inner.trim() + '~~';
      else if (t === 'CODE' || t === 'KBD' || t === 'TT') s += '`' + c.textContent + '`';
      else if (t === 'A' && c.getAttribute('href')) s += '[' + inner.trim() + '](' + c.getAttribute('href') + ')';
      else if (t === 'IMG' && c.getAttribute('src')) s += '![' + (c.getAttribute('alt') || '') + '](' + c.getAttribute('src') + ')';
      else if (t === 'BR') s += '\n';
      else s += inner;
    }
    return s.replace(/ +(\n|$)/g, '$1');
  };
  const block = (n, pre) => {
    for (const c of n.childNodes) {
      if (c.nodeType === 3) { const t = c.nodeValue.trim(); if (t) out.push(pre + t); continue; }
      if (c.nodeType !== 1) continue;
      const t = c.tagName;
      if (/^H[1-6]$/.test(t)) out.push('', '#'.repeat(+t[1]) + ' ' + inline(c).trim(), '');
      else if (t === 'P' || t === 'DIV' || t === 'SECTION' || t === 'ARTICLE') {
        if (c.querySelector('p,div,ul,ol,h1,h2,h3,h4,h5,h6,pre,blockquote,table')) block(c, pre);
        else { const s = inline(c).trim(); if (s) out.push(pre + s, pre ? pre.trimEnd() : ''); }
      } else if (t === 'UL' || t === 'OL') {
        let i = 1;
        for (const li of c.children) if (li.tagName === 'LI') {
          const nested = li.querySelector('ul,ol');
          const own = nested ? (() => { const cl = li.cloneNode(true); cl.querySelectorAll('ul,ol').forEach((x) => x.remove()); return inline(cl); })() : inline(li);
          out.push(pre + (t === 'OL' ? (i++) + '. ' : '- ') + own.trim());
          if (nested) block({childNodes: [nested]}, pre + '  ');
        }
        out.push('');
      } else if (t === 'BLOCKQUOTE') block(c, pre + '> ');
      else if (t === 'PRE') out.push('', '```', c.textContent.replace(/\n$/, ''), '```', '');
      else if (t === 'TABLE') {
        const rows = [...c.querySelectorAll('tr')].map((tr) => [...tr.children].map((td) => inline(td).trim().replace(/\|/g, '\\|')));
        if (rows.length) {
          const n = Math.max(...rows.map((x) => x.length));
          const line = (cs) => '| ' + Array.from({length: n}, (_, k) => cs[k] || '').join(' | ') + ' |';
          out.push('', line(rows[0]), '|' + ' --- |'.repeat(n), ...rows.slice(1).map(line), '');
        }
      } else if (t === 'HR') out.push('', '---', '');
      else if (t === 'BR') out.push('');
      else if (!['STYLE', 'SCRIPT', 'META', 'TITLE', 'HEAD'].includes(t)) { const s = inline(c).trim(); if (s) out.push(pre + s); }
    }
  };
  block(box, '');
  return out.join('\n').replace(/\n{3,}/g, '\n\n').trim();
}
