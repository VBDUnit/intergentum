// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// SyntaxView — текст с подсветкой синтаксиса, с правкой или только чтение
// (М-1, этап М2). Универсальный: про md ничего не знает, всё — у Syntax.
// В MdEditor стоит с MdSyntax, в DiffView — по стороне.
//
// Устройство:
//   истина  — TextDoc (l1/text_doc.js); видов на одну модель — сколько угодно,
//             история общая. Подсветка — Highlight (l1/syntax.js) на пару
//             «модель + синтаксис».
//   строки  — виртуализованы Virt: в DOM только окно. Строка вида = строка
//             документа или голова свёрнутой складки.
//   ввод    — невидимый textarea (IME, вставка, сочетания). Каретка и
//             выделение — часть разметки строки (span.syn-caret, .syn-sel):
//             раскладка ставит их сама, с переносом, табами и широкими
//             символами, без единого замера. Перерисовываются только строки,
//             которых коснулась смена выделения.
//   кадр    — правки модели копятся, структура окна меняется в apply,
//             высоты (перенос) — от наблюдателя размеров, тоже в apply;
//             содержимое строк — в write после Virt. Чтений раскладки в
//             такте нет (Л-18); точка → позиция (мышь, вертикаль при
//             переносе) — только в обработчиках ввода.
//
// Перенос строк (opts.wrap, по умолчанию вкл.): высота строки — оценка по
// ширине и моноширинному символу, затем факт от наблюдателя; строки выше
// экрана, сменив высоту, сдвигают прокрутку на ту же величину — экран стоит.
// Без переноса — высота фиксирована, горизонтальная прокрутка своя.
//
// Складки — состояние вида, не текста: по Syntax.foldStart / Highlight.foldRange.
// Правка, задевшая складку, раскрывает её.
//
// Ручки: см. CONTROLS_GUIDE.md раздел «SyntaxView».

import { attachTouchScroll } from '../l1/touch_scroll.js';
import {writer} from '../l1/writer.js';
import {inputPort, pointerKey, wheelUnit} from '../l1/input.js';
import {Ticker}    from '../l1/ticker.js';
import {Virt}      from '../l1/virt.js';
import {TextDoc}   from '../l1/text_doc.js';
import {Syntax, Highlight} from '../l1/syntax.js';
import {Scrollbar} from './scrollbar.js';

const WORD = /[\p{L}\p{N}_]/u;
const isLow = (c) => c >= 0xDC00 && c <= 0xDFFF;
const isHigh = (c) => c >= 0xD800 && c <= 0xDBFF;
const MAC = typeof navigator !== 'undefined' &&
  /Mac|iPhone|iPad|iPod/i.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '');

// Класс попадания поиска для куска [x, y): ' syn-hit' / ' syn-hit syn-hit-cur'.
export function hitCls(hits, x, y) {
  if (!hits) return '';
  let out = '';
  for (const h of hits) if (x >= h[0] && y <= h[1]) {
    // Отметка хозяина: [from, to, 'класс']; попадание поиска: [from, to, cur].
    if (typeof h[2] === 'string') out += ' ' + h[2];
    else if (!out.includes('syn-hit')) out += h[2] ? ' syn-hit syn-hit-cur' : ' syn-hit';
  }
  return out;
}

const pool = [];
function leaseRow() {
  const h = pool.pop();
  if (h) return h;
  const node = document.createElement('div');
  node.className = 'syn-row';
  const gut = document.createElement('div');
  gut.className = 'syn-gut';
  const num = document.createElement('span');
  num.className = 'syn-num';
  const chev = document.createElement('span');
  chev.className = 'syn-chev';
  gut.append(num, chev);
  const clip = document.createElement('div');
  clip.className = 'syn-clip';
  const line = document.createElement('div');
  line.className = 'syn-line';
  clip.appendChild(line);
  node.append(gut, clip);
  return {node, gut, num, chev, line, row: -1, l: -1, pending: false, view: null};
}

export class SyntaxView {
  constructor(opts) {
    const o = this.opts = Object.assign({
      readOnly: false, wrap: true, lineNumbers: false, folding: true,
      tabSize: 4, indentUnit: '    ', claimPointer: null,
      onChange: null, onSelectionChange: null,
    }, opts || {});
    this.host = o.host;
    this.lod = 2;
    this._hidden = false;
    this._focused = false;
    this._composing = false;
    this._folds = [];            // [{s, e}] по возрастанию, без вложенных
    this._lineH = 20; this._charW = 8; this._viewW = 0; this._metrics = false;
    this._sx = 0; this._maxLen = 0;
    this._goalX = null; this._goalCol = null;
    this._struct = true;         // пересобрать карту строк и высоты
    this._refill = null;         // [fromLine, toLine] — перерисовать содержимое
    this._pendingH = new Map();  // handle → высота от наблюдателя
    this._drag = null;

    const node = this.node = document.createElement('div');
    node.dataset.textEditor = '';
    node.className = 'ctrl-syn';
    node.dataset.lod = '2';
    const view = this.view = document.createElement('div');
    view.className = 'syn-view';
    node.appendChild(view);
    const ta = this.ta = document.createElement('textarea');
    ta.className = 'syn-input';
    ta.setAttribute('autocomplete', 'off');
    ta.setAttribute('autocorrect', 'off');
    ta.setAttribute('autocapitalize', 'off');
    ta.setAttribute('spellcheck', 'false');
    ta.setAttribute('aria-multiline', 'true');
    ta.setAttribute('wrap', 'off');
    node.appendChild(ta);
    const probe = this._probe = document.createElement('span');
    probe.className = 'syn-probe';
    probe.textContent = 'MMMMMMMMMMMMMMMMMMMM';
    node.appendChild(probe);
    this.host.appendChild(node);
    this._applyFlags();

    this.virt = new Virt({
      host: view, estimateHeight: this._lineH, overscan: 8,
      renderRow: (i, spacer) => this._renderRow(i, spacer),
      releaseRow: (h) => this._releaseRow(h),
    });

    // Метрики, ширина, высоты строк — только от наблюдателя (Л-18).
    this._ro = new ResizeObserver((entries) => {
      this._roSeen = true;
      for (const e of entries) {
        if (e.target === probe) {
          const b = e.borderBoxSize && e.borderBoxSize[0];
          const w = b ? b.inlineSize : probe.offsetWidth, h = b ? b.blockSize : probe.offsetHeight;
          if (w > 0 && h > 0 && (Math.abs(w / 20 - this._charW) > 0.01 || Math.abs(h - this._lineH) > 0.01)) {
            this._charW = w / 20; this._lineH = h; this._metrics = true; this._struct = true;
          }
        } else if (e.target === view) {
          const w = view.clientWidth;
          if (w !== this._viewW) { this._viewW = w; if (this.opts.wrap) this._struct = true; }
        } else {
          const h = e.target._synRow;
          if (h && h.view === this) {
            const b = e.borderBoxSize && e.borderBoxSize[0];
            const hh = b ? b.blockSize : e.target.offsetHeight;
            h.mh = hh;                       // последний замер — живёт, пока строка в окне
            this._pendingH.set(h, hh);
          }
        }
      }
      Ticker.request();
    });
    this._ro.observe(probe);
    this._ro.observe(view);

    this._sb = Scrollbar.lease();
    this._sb.mount(node, {
      total: 0, viewport: 0, value: 0,
      claimPointer: e => !this._hidden && this.lod > 0 && o.claimPointer?.(e, this) !== false && this.touch.interrupt(),
      onInput: (y) => { this.virt.setBarY(y); this.virt.setVisualY(this.virt.barY); },
    });

    this._offApply = Ticker.register('apply', () => this._apply());
    this._offRelax = Ticker.register('relax', () => this._relax());
    this._offWrite = Ticker.register('write', () => this._write());
    // Запасной путь, как у Virt и Scrollbar: пока наблюдатель не ответил ни
    // разу (первый кадр; скрытое окно, где он молчит) — одно чтение метрик.
    this._offMeasure = Ticker.register('measure', () => {
      if (this._roSeen || this._hidden) return;
      const w = this.view.clientWidth, pw = this._probe.offsetWidth, ph = this._probe.offsetHeight;
      let ch = false;
      if (w && w !== this._viewW) { this._viewW = w; ch = true; }
      if (pw && ph && (Math.abs(pw / 20 - this._charW) > 0.01 || Math.abs(ph - this._lineH) > 0.01)) { this._charW = pw / 20; this._lineH = ph; ch = true; }
      if (ch) { this._struct = true; Ticker.request(); }
    });
    this._bindInput();
    this.setDoc(o.doc || new TextDoc(o.text || ''), o.syntax);
  }

  // ── Модель и синтаксис ────────────────────────────────────────
  setDoc(doc, syntax) {
    if (this.doc && this.doc !== doc) this._blur();
    if (this._offDoc) { this._offDoc(); this._offLines(); }
    if (this.hl) this.hl.destroy();
    if (this._sel) { this._sel.a.dispose(); this._sel.h.dispose(); }
    this.doc = doc;
    // Без синтаксиса — простой текст (Syntax базовый, id 'plain'): без
    // подсветки и складок, Enter держит отступ. Для файлов, которым подсветку
    // не предусмотрели.
    this.hl = new Highlight(doc, syntax || (this.hl && this.hl.syntax) || new Syntax());
    this._sel = {a: doc.anchor(0), h: doc.anchor(0)};
    this._folds = [];
    this._maxLen = 0;
    for (let i = 0, n = doc.lineCount; i < n; i++) { const L = doc.line(i).length; if (L > this._maxLen) this._maxLen = L; }
    this._offLines = doc.onLines((e) => this._onLines(e));
    this._offDoc = doc.onChange((tr) => { if (this.opts.onChange) this.opts.onChange(tr); });
    this._struct = true;
    this.virt.setBarY(0); this.virt.setVisualY(0);
    Ticker.request();
  }
  setSyntax(s) { this.hl.setSyntax(s); this._refillAll(); }
  get syntax() { return this.hl.syntax; }
  setText(text) { this.doc.setText(text); }
  getText(opts) { return this.doc.getText(opts); }

  update(patch) {
    const p = patch || {};
    const wrapWas = this.opts.wrap, numWas = this.opts.lineNumbers;
    Object.assign(this.opts, p);
    this._applyFlags();
    if (this.opts.wrap !== wrapWas) { this._sx = 0; this._struct = true; }
    if (this.opts.lineNumbers !== numWas && this.opts.wrap) this._struct = true;
    if ('readOnly' in p && this.opts.readOnly) this._blur();
    this._refillAll();
  }

  // ── Выделение ─────────────────────────────────────────────────
  getSelection() { return {anchor: this._sel.a.offset, head: this._sel.h.offset}; }
  setSelection(anchor, head, opt) {
    const h = head == null ? anchor : head;
    this._setSel(anchor, h, {reveal: !opt || opt.reveal !== false, keepGoal: false});
    this.doc.breakGroup();
  }
  get selectedText() { const s = this._range(); return this.doc.getRange(s.from, s.to); }

  // ── Правка ────────────────────────────────────────────────────
  replaceSelection(text, opt) {
    if (this._ro_()) return false;
    const r = this._range();
    const t = String(text == null ? '' : text);
    this._edit([{from: r.from, to: r.to, text: t}], r.from + t.replace(/\r\n?/g, '\n').length, (opt && opt.origin) || 'api');
    return true;
  }
  undo() { if (this._ro_()) return; const s = this.doc.undo(); if (s) this._setSel(s.anchor, s.head, {reveal: true}); }
  redo() { if (this._ro_()) return; const s = this.doc.redo(); if (s) this._setSel(s.anchor, s.head, {reveal: true}); }
  get canUndo() { return this.doc.canUndo; }
  get canRedo() { return this.doc.canRedo; }

  focus(key) {
    if (this._hidden || this.lod < 2) return;
    if (key != null) return this._surface?.focus(key);
    if (this._writer.can(null)) this.ta.focus({preventScroll: true});
  }
  get focusPointer() { return this._writer.pointer; }
  canEdit(key) { return this._writer.can(key); }

  // ── Прокрутка ─────────────────────────────────────────────────
  scrollToLine(n, align) {
    const row = this._lineToRow(Math.max(0, Math.min(this.doc.lineCount - 1, n | 0)));
    this._pendingScroll = {row, align: align || 'start'};
    Ticker.request();
  }
  scrollToOffset(off, align) { this.scrollToLine(this.doc.lineAt(off), align); }
  scrollbarRect() { return this._hidden || this.lod === 0 ? null : this._sb.rect(); }
  hitScrollbar(x, y, slop) { return this._hidden || this.lod === 0 ? null : this._sb.hit(x, y, slop); }

  // ── Поиск ─────────────────────────────────────────────────────
  // {text, caseSensitive, wholeWord} | null. Подсветка — только в окне
  // (строка ищет у себя при отрисовке), счёт и переход — по модели.
  setHighlight(q) {
    const t = q && q.text ? String(q.text) : '';
    this._q = t ? {text: t, cs: !!q.caseSensitive, ww: !!q.wholeWord, cur: this._q && this._q.text === t ? this._q.cur : -1} : null;
    this._refillAll();
  }
  find(q) {
    this.setHighlight(q);
    if (!this._q) return {count: 0};
    let n = 0;
    for (let l = 0, N = this.doc.lineCount; l < N; l++) { const h = this._lineHits(l, this.doc.line(l), 0, true); if (h) n += h.length; }
    return {count: n};
  }
  // Следующее / предыдущее попадание от каретки; выделяет его и показывает.
  navigate(dir) {
    const q = this._q;
    if (!q) return null;
    const d = this.doc, N = d.lineCount, back = dir < 0;
    const {from, to} = this._range();
    const start = d.lineAt(back ? from : to);
    for (let k = 0; k <= N; k++) {
      const l = ((back ? start - k : start + k) % N + N) % N;
      const ls = d.lineStart(l);
      const hs = this._lineHits(l, d.line(l), 0, true);
      if (!hs) continue;
      const list = back ? hs.slice().reverse() : hs;
      for (const [a, b] of list) {
        const A = ls + a, B = ls + b;
        // Текущее выделение = попадание — следующее; иначе первое от каретки.
        if (k === 0 && (back ? A >= from : (A < from || (A === from && B === to && from !== to)))) continue;
        q.cur = A;
        this._setSel(A, B, {reveal: true});
        this._refillAll();
        return {from: A, to: B};
      }
    }
    return null;
  }
  _lineHits(l, text, ls, raw) {
    const q = this._q;
    if (!q || !text) return null;
    const hay = q.cs ? text : text.toLowerCase(), nd = q.cs ? q.text : q.text.toLowerCase();
    if (hay.length !== text.length) return null;
    let out = null, i = 0;
    while ((i = hay.indexOf(nd, i)) >= 0) {
      const e = i + nd.length;
      if (!q.ww || ((i === 0 || !WORD.test(text[i - 1])) && (e >= text.length || !WORD.test(text[e])))) {
        (out || (out = [])).push([i, e, !raw && ls + i === q.cur]);
      }
      i = e > i ? e : i + 1;
    }
    return out;
  }

  // ── Заслонки ──────────────────────────────────────────────────
  // {top, bottom} px, закрытые чужим (панель поиска, клавиатура). Вид
  // сжимается — строки под заслонку не уходят, каретка всегда видна.
  setInsets(o) {
    const T = o && o.top != null ? Math.max(0, +o.top) : (this._insT || 0);
    const B = o && o.bottom != null ? Math.max(0, +o.bottom) : (this._insB || 0);
    if (T === this._insT && B === this._insB) return;
    this._insT = T; this._insB = B;
    this.view.style.top = T ? T + 'px' : '';
    this.view.style.bottom = B ? B + 'px' : '';
    this._sb.node.style.top = T ? T + 'px' : '';
    this._sb.node.style.bottom = B ? B + 'px' : '';
    this._reveal = true; Ticker.request();
  }
  get insets() { return {top: this._insT || 0, bottom: this._insB || 0}; }

  // ── Складки ───────────────────────────────────────────────────
  fold(line) {
    const r = this.hl.foldRange(line);
    if (!r) return false;
    this._folds = this._folds.filter((f) => f.e < r.from || f.s > r.to);
    if (this._folds.some((f) => f.s <= r.from && f.e >= r.to)) return false;
    this._folds.push({s: r.from, e: r.to});
    this._folds.sort((a, b) => a.s - b.s);
    // Каретка в свёрнутом — на голову складки.
    const hl = this.doc.lineAt(this._sel.h.offset);
    if (hl > r.from && hl <= r.to) { const o = this.doc.lineStart(r.from) + this.doc.line(r.from).length; this._setSel(o, o, {}); }
    this._struct = true; this._countChanged = true; Ticker.request();
    return true;
  }
  unfold(line) {
    const n = this._folds.length;
    this._folds = this._folds.filter((f) => f.s !== line);
    if (this._folds.length !== n) { this._struct = true; this._countChanged = true; Ticker.request(); return true; }
    return false;
  }
  toggleFold(line) {
    const r = this.unfold(line) || this.fold(line);
    if (r && this.opts.onFold) this.opts.onFold(line, !!this._foldAt(line));
    return r;
  }
  // Складка по строкам напрямую (DiffView: «⋯ N без изменений»).
  foldLines(s, e) {
    if (!(e > s)) return false;
    this._folds = this._folds.filter((f) => f.e < s || f.s > e);
    this._folds.push({s, e});
    this._folds.sort((a, b) => a.s - b.s);
    this._struct = true; this._countChanged = true; Ticker.request();
    return true;
  }
  refresh() { this._refillAll(); }
  unfoldAll() { if (this._folds.length) { this._folds = []; this._struct = true; this._countChanged = true; Ticker.request(); } }
  get folds() { return this._folds.map((f) => ({from: f.s, to: f.e})); }

  // ── Жизненный цикл ────────────────────────────────────────────
  onLODChanged(lod) {
    const l = lod | 0;
    if (l === this.lod) return;
    this._sb.cancelDrag();
    this.touch.cancel();
    this.lod = l;
    this.node.dataset.lod = String(l);
    if (l < 2) this._blur();
    this.virt.setSuspended(this._hidden || l === 0);
    this._refillAll();
  }
  captureView() {
    const row = this.virt.indexAt(Math.max(0, this.virt.barY));
    return {
      sel: [this._sel.a.offset, this._sel.h.offset],
      top: row >= 0 ? {line: this._rowToLine(row), dy: this.virt.barY - this.virt.offsetOf(row)} : null,
      folds: this._folds.map((f) => [f.s, f.e]), sx: this._sx,
    };
  }
  restoreView(s) {
    if (!s) return;
    if (s.folds) { this._folds = s.folds.filter((f) => f[1] < this.doc.lineCount).map((f) => ({s: f[0], e: f[1]})); this._struct = true; this._countChanged = true; }
    if (s.sel) this._setSel(s.sel[0], s.sel[1], {});
    if (s.top) this._pendingScroll = {row: -1, line: s.top.line, dy: s.top.dy};
    this._sx = s.sx || 0;
    Ticker.request();
  }
  onShow(key, ctx) {
    if (ctx && ctx.lod != null) this.onLODChanged(ctx.lod);
    this._hidden = false;
    this.virt.setSuspended(this.lod === 0);
    if (ctx && ctx.state) this.restoreView(ctx.state);
  }
  onHide() {
    this._sb.cancelDrag();
    this.touch.cancel();
    const s = this.captureView();
    this._reveal = false;          // показ каретки, не успевший до скрытия, — не после показа
    this._blur();
    this._hidden = true;
    this.virt.setSuspended(true);
    return s;
  }

  destroy() {
    this._blur();
    this._surface?.close();
    this.touch.destroy();
    this._offApply(); this._offRelax(); this._offWrite(); this._offMeasure();
    if (this._offDoc) { this._offDoc(); this._offLines(); }
    this.hl.destroy();
    this._sel.a.dispose(); this._sel.h.dispose();
    this._unbind();
    this._ro.disconnect();
    Scrollbar.release(this._sb);
    this.virt.destroy();
    this.node.remove();
  }

  // ════ Внутреннее ═══════════════════════════════════════════════

  _ro_() { return this.opts.readOnly || this.lod < 2 || this._hidden; }
  _range() { const a = this._sel.a.offset, h = this._sel.h.offset; return a <= h ? {from: a, to: h} : {from: h, to: a}; }

  _applyFlags() {
    const o = this.opts, n = this.node;
    n.toggleAttribute('data-wrap', !!o.wrap);
    n.toggleAttribute('data-numbers', !!o.lineNumbers);
    n.toggleAttribute('data-folding', !!o.folding);
    n.toggleAttribute('data-readonly', !!o.readOnly);
    n.style.setProperty('--syn-tab', String(o.tabSize));
    this.ta.readOnly = !!o.readOnly;
  }

  // ── Карта строк: строка вида ↔ строка документа ────────────────
  _rowCount() { let n = this.doc.lineCount; for (const f of this._folds) n -= f.e - f.s; return n; }
  _rowToLine(r) { let l = r; for (const f of this._folds) { if (f.s >= l) break; l += f.e - f.s; } return l; }
  _lineToRow(l) {
    let r = l;
    for (const f of this._folds) {
      if (f.e < l) r -= f.e - f.s;
      else { if (f.s < l) r -= l - f.s; break; }
    }
    return r;
  }
  _foldAt(line) { for (const f of this._folds) { if (f.s === line) return f; if (f.s > line) break; } return null; }

  _estimate(line) {
    if (!this.opts.wrap || !this._viewW) return this._lineH;
    const gut = this.opts.lineNumbers ? (String(this.doc.lineCount).length + 3) * this._charW : 2 * this._charW;
    const cpr = Math.max(8, Math.floor((this._viewW - gut - 2 * this._charW) / this._charW));
    const len = this.doc.line(line).length;
    return Math.max(1, Math.ceil(len / cpr)) * this._lineH;
  }

  // Правка строк — карта и окно сдвигаются в apply; складки, задетые правкой, раскрываются.
  _onLines(e) {
    if (e.reset) {
      this._folds = []; this._maxLen = 0;
      for (let i = 0, n = this.doc.lineCount; i < n; i++) { const L = this.doc.line(i).length; if (L > this._maxLen) this._maxLen = L; }
      this._struct = true; this._countChanged = true; Ticker.request(); return;
    }
    const {fromLine: L, oldCount: r, newCount: a} = e;
    const d = a - r;
    if (this._folds.length) {
      const out = [];
      for (const f of this._folds) {
        if (f.e < L) out.push(f);
        else if (f.s > L + r - 1) out.push({s: f.s + d, e: f.e + d});
        else if (f.s === L && r === 1 && a === 1 && L < f.e) out.push(f);   // правка в строке-голове
      }
      if (out.length !== this._folds.length || d) { this._struct = true; this._countChanged = true; }
      this._folds = out;
    }
    for (let k = 0; k < a; k++) { const len = this.doc.line(L + k).length; if (len > this._maxLen) this._maxLen = len; }
    if (d) { this._struct = true; this._countChanged = true; }
    else if (this.opts.wrap) { this._estLines = this._estLines || new Set(); for (let k = 0; k < a; k++) this._estLines.add(L + k); }
    this._markRefill(L, Infinity);
    Ticker.request();
  }

  _markRefill(a, b) {
    if (!this._refill) this._refill = [a, b];
    else { this._refill[0] = Math.min(this._refill[0], a); this._refill[1] = Math.max(this._refill[1], b); }
    Ticker.request();
  }
  _refillAll() { this._markRefill(0, Infinity); }

  // ── Фазы ──────────────────────────────────────────────────────
  _apply() {
    if (this._hidden) return;
    const v = this.virt;
    if (this._struct) {
      this._struct = false;
      // Экран стоит: строка у верха (или каретки, если видна) после пересборки
      // высот — на той же экранной Y (смена метрик, ширины, складок).
      let keep = null;
      if (v.count && !this._pendingScroll) {
        const cl = this.doc.lineAt(this._sel.h.offset), cr = this._lineToRow(cl);
        const cy = cr < v.count ? v.offsetOf(cr) - v.barY : -1;
        if (cy >= 0 && cy < v.viewportH) keep = {line: cl, y: cy};
        else { const tr = v.indexAt(Math.max(0, v.barY)); if (tr >= 0) keep = {line: this._rowToLine(tr), y: v.offsetOf(tr) - v.barY}; }
      }
      const n = this._rowCount();
      const hs = new Float32Array(n);
      for (let r = 0, l = 0, fi = 0; r < n; r++, l++) {
        hs[r] = this._estimate(l);
        const f = this._folds[fi];
        if (f && f.s === l) { l = f.e; fi++; }
      }
      const changedCount = n !== v.count || this._countChanged;
      this._countChanged = false;
      v.setCount(n, hs);
      // Л-24. setCount записал ОЦЕНКИ всем строкам, в том числе смонтированным.
      // invalidateWindow снимает окно — новые строки наблюдатель померит сам
      // (observe всегда даёт первый замер). invalidate окно ОСТАВЛЯЕТ: строки
      // те же, их размер не меняется — наблюдатель больше не позовёт, и оценка
      // осталась бы навсегда. Поэтому их последние замеры (h.mh) возвращаются
      // в очередь и применяются ниже в этом же кадре. Раньше очередь просто
      // чистилась: замер, пришедший вместе с метриками шрифта (первый показ),
      // пропадал.
      if (changedCount) { v.invalidateWindow(); this._pendingH.clear(); }
      else {
        v.invalidate();
        if (this.opts.wrap) for (const h of v.window.values()) if (h.mh > 0 && !this._pendingH.has(h)) this._pendingH.set(h, h.mh);
      }
      this._estLines = null;
      this._refillAll();
      v.estimate = this._lineH;
      const digits = this.opts.gutterChars || String(this.doc.lineCount).length;
      if (digits !== this._digits) { this._digits = digits; this.node.style.setProperty('--syn-digits', String(digits)); }
      if (keep) this._pendingScroll = {row: -1, line: keep.line, dy: -keep.y};
    } else if (this._estLines) {
      for (const l of this._estLines) { const r = this._lineToRow(l); if (r < v.count) v.setHeight(r, this._estimate(l)); }
      this._estLines = null;
    }
    // Высоты от наблюдателя (перенос). Строки выше экрана — экран стоит.
    if (this._pendingH.size && this.opts.wrap) {
      let shift = 0;
      const top = v.barY;
      for (const [h, hh] of this._pendingH) {
        if (h.row < 0 || h.row >= v.count) continue;
        const old = v.heights[h.row];
        if (Math.abs(old - hh) < 0.5) continue;
        if (v.offsetOf(h.row) + old <= top) shift += hh - old;
        v.setHeight(h.row, hh);
      }
      if (shift) { v.setBarY(v.barY + shift); v.setVisualY(v.barY); }
    }
    this._pendingH.clear();
    const ps = this._pendingScroll;
    if (ps) {
      this._pendingScroll = null;
      const row = Math.min(v.count - 1, ps.row >= 0 ? ps.row : this._lineToRow(Math.min(ps.line, this.doc.lineCount - 1)));
      let y = v.offsetOf(row) + (ps.dy || 0);
      if (ps.align === 'center') y -= (v.viewportH - v.heights[row]) / 2;
      else if (ps.align === 'end') y -= v.viewportH - v.heights[row];
      v.setBarY(y); v.setVisualY(v.barY);
    }
    if (this._reveal) { this._reveal = false; this._doReveal(); }
  }

  _relax() {
    if (this._hidden) return;
    const v = this.virt;
    // Тянем выделение за край — прокрутка, пока держат.
    const d = this._drag;
    if (d && d.edge) {
      v.setBarY(v.barY + d.edge); v.setVisualY(v.barY);
      const off = this._hitBelowAbove(d);
      if (off != null) this._setSel(this._sel.a.offset, off, {keepGoal: false});
      Ticker.request();
    }
    // Подсветка вдали: догнать состояния по бюджету, потом перекрасить.
    if (this._pendingTok != null) {
      if (this.hl.ensure(this._pendingTok + 1, 6)) { this._pendingTok = null; this._markRefill(0, Infinity); }
      else Ticker.request();
    }
    this._sx = Math.min(this._sx, this._maxScrollX());
    this._sb.update({total: v.total, viewport: v.viewportH, value: v.barY});
  }

  _write() {
    if (this._hidden) return;
    const sx = this._sx.toFixed(1);
    if (sx !== this._sxW) { this._sxW = sx; this.node.style.setProperty('--syn-sx', sx + 'px'); }
    const rf = this._refill;
    if (!rf) return;
    this._refill = null;
    for (const h of this.virt.window.values()) if (h.l >= rf[0] && h.l <= rf[1]) this._fill(h);
  }

  // ── Строки ────────────────────────────────────────────────────
  _renderRow(i, spacer) {
    const h = leaseRow();
    h.view = this;
    h.row = i;
    h.l = this._rowToLine(i);
    // Высоту строки задаёт .syn-line: её меряет наблюдатель, а узлу строки Virt
    // ставит высоту сам. Поэтому всё, что добавляет высоты (отступы заголовков,
    // рамки), — только внутри .syn-line, не на .syn-row.
    h.line._synRow = h;
    spacer.appendChild(h.node);
    if (this.opts.wrap) this._ro.observe(h.line);
    this._fill(h);
    return h;
  }
  _releaseRow(h) {
    this._ro.unobserve(h.line);
    this._pendingH.delete(h);
    h.mh = 0;
    h.node.remove();
    h.view = null; h.row = -1; h.l = -1;
    pool.push(h);
  }

  _fill(h) {
    const l = h.l, doc = this.doc;
    if (l < 0 || l >= doc.lineCount) return;
    const text = doc.line(l);
    const ls = doc.lineStart(l), len = text.length;
    h.num.textContent = this.opts.lineLabel ? this.opts.lineLabel(l) : String(l + 1);
    // Украшение строки от хозяина (DiffView): класс строки и отметки в ней.
    const deco = this.opts.decorate ? this.opts.decorate(l) : null;
    // Подсветка: строка далеко за просмотренным — сначала без цвета,
    // догоним по бюджету (без замерзания на прыжке в конец 10 МБ).
    let toks = null, lineCls = null;
    if (this.hl._valid >= l || l - this.hl._valid < 2000) {
      const t = this.hl.lineTokens(l); toks = t.tokens; lineCls = t.line;
    } else {
      this._pendingTok = Math.max(this._pendingTok == null ? 0 : this._pendingTok, l);
      Ticker.request();
    }
    const fold = this._foldAt(l);
    const foldable = this.opts.folding && !!this.hl.syntax.foldStart(text, this.hl._valid >= l ? this.hl._st[l] : null);
    h.node.className = 'syn-row' + (lineCls ? ' syn-l-' + lineCls : '') + (deco && deco.cls ? ' syn-d-' + deco.cls : '');
    h.chev.textContent = foldable || fold ? (fold ? '▸' : '▾') : '';
    h.chev.dataset.line = String(l);
    if (fold) h.node.dataset.folded = ''; else delete h.node.dataset.folded;

    // Выделение и каретка в этой строке.
    const {from, to} = this._range();
    const head = this._sel.h.offset;
    let sa = -1, sb = -1, eol = false;
    if (from !== to && to > ls && from <= ls + len) {
      sa = Math.max(0, from - ls); sb = Math.min(len, to - ls);
      eol = to > ls + len;
    }
    const caret = (this._focused && this.lod >= 2 && head >= ls && head <= ls + len) ? head - ls : -1;
    if (eol) h.node.dataset.selEol = ''; else delete h.node.dataset.selEol;
    if (caret >= 0) h.node.dataset.caretLine = ''; else delete h.node.dataset.caretLine;

    const hits = this._lineHits(l, text, ls);
    const frag = this._renderLine({h, l, text, toks, sa, sb, caret, fold, hits: deco && deco.marks ? (hits || []).concat(deco.marks) : hits});
    h.line.textContent = '';
    h.line.appendChild(frag);
  }


  // Разметка строки: код — все символы видимы, по токенам. Наследник
  // (RichMd) рисует иначе, но тем же договором: у видимого текста span с
  // data-o = столбец источника, каретка — span.syn-caret, выделение — .syn-sel.
  _renderLine({l, text, toks, sa, sb, caret, fold, hits}) {
    const len = text.length;
    const cuts = new Set([0, len]);
    if (toks) for (const t of toks) { cuts.add(t.from); cuts.add(t.to); }
    if (hits) for (const x of hits) { cuts.add(x[0]); cuts.add(x[1]); }
    if (sa >= 0) { cuts.add(sa); cuts.add(sb); }
    if (caret >= 0) cuts.add(caret);
    const pts = Array.from(cuts).filter((x) => x >= 0 && x <= len).sort((a, b) => a - b);
    const frag = document.createDocumentFragment();
    let ti = 0;
    const caretEl = () => { const c = document.createElement('span'); c.className = 'syn-caret'; return c; };
    for (let k = 0; k < pts.length - 1; k++) {
      const x = pts[k], y = pts[k + 1];
      if (x === caret) frag.appendChild(caretEl());
      while (toks && ti < toks.length && toks[ti].to <= x) ti++;
      const tk = toks && ti < toks.length && toks[ti].from <= x && toks[ti].to >= y ? toks[ti] : null;
      const sp = document.createElement('span');
      let cls = tk ? 'syn-' + tk.kind.split(' ').join(' syn-') : '';
      if (sa >= 0 && x >= sa && y <= sb) cls += (cls ? ' ' : '') + 'syn-sel';
      cls += hitCls(hits, x, y);
      if (cls) sp.className = cls.trim();
      sp.dataset.o = String(x);
      sp.textContent = text.slice(x, y);
      frag.appendChild(sp);
    }
    if (caret === len) frag.appendChild(caretEl());
    if (fold) {
      const pill = document.createElement('span');
      pill.className = 'syn-foldpill';
      pill.dataset.line = String(l);
      pill.textContent = '⋯ ' + (fold.e - fold.s);
      frag.appendChild(pill);
    }
    return frag;
  }

  // ── Выделение и показ ─────────────────────────────────────────
  _setSel(a, hd, opt) {
    const L = this.doc.length;
    let na = Math.max(0, Math.min(L, a)), nh = Math.max(0, Math.min(L, hd));
    if (na === nh) na = nh = this._snap(nh);
    const oa = this._sel.a.offset, oh = this._sel.h.offset;
    if (!(opt && opt.keepGoal)) { this._goalX = null; this._goalCol = null; }
    if (na !== oa || nh !== oh) {
      const d = this.doc;
      this._markRefill(d.lineAt(Math.min(oa, oh, na, nh)), d.lineAt(Math.max(oa, oh, na, nh)));
      this._sel.a.offset = na; this._sel.h.offset = nh;
      if (this.opts.onSelectionChange) this.opts.onSelectionChange({anchor: na, head: nh});
    }
    if (opt && opt.reveal) { this._reveal = true; Ticker.request(); }
  }

  _doReveal() {
    const v = this.virt, d = this.doc;
    const line = d.lineAt(this._sel.h.offset);
    const row = this._lineToRow(line);
    if (row >= v.count) return;
    const y = v.offsetOf(row), hh = v.heights[row], vh = v.viewportH;
    const m = Math.min(this._lineH * 2, vh / 4);
    if (y < v.barY + m) { v.setBarY(y - m); v.setVisualY(v.barY); }
    else if (y + hh > v.barY + vh - m) { v.setBarY(y + hh - vh + m); v.setVisualY(v.barY); }
    if (!this.opts.wrap) {
      const col = this._visCol(line, this._sel.h.offset - d.lineStart(line));
      const x = col * this._charW;
      const textW = this._viewW - (this.opts.lineNumbers ? (this._digits + 3) * this._charW : 2 * this._charW);
      const mx = this._charW * 4;
      if (x < this._sx + mx) this._sx = Math.max(0, x - mx);
      else if (x > this._sx + textW - mx) this._sx = x - textW + mx;
    }
  }
  _visCol(line, col) {
    const t = this.doc.line(line), ts = this.opts.tabSize;
    let v = 0;
    for (let i = 0; i < col && i < t.length; i++) v = t[i] === '\t' ? (Math.floor(v / ts) + 1) * ts : v + 1;
    return v;
  }

  _edit(changes, caret, origin) {
    const before = this.getSelection();
    this.doc.apply(changes, {origin, selBefore: before, selAfter: {anchor: caret, head: caret}});
    this._setSel(caret, caret, {reveal: true});
  }

  _blur() {
    this._surface?.cancel('editor');
    if (document.activeElement === this.ta) this.ta.blur();
    this._writer.close();
    if (this._drag) this._onUp({pointerId: this._drag.id});
    this._lastClick = null;
  }

  // ── Ввод ──────────────────────────────────────────────────────
  _bindInput() {
    const ta = this.ta, view = this.view;
    const on = (el, ev, fn, opt) => { el.addEventListener(ev, fn, opt); (this._ls = this._ls || []).push([el, ev, fn, opt]); };
    const lock = this._writer = writer(this.node, () => this.doc, {
      start: () => { this._focused = true; this.node.dataset.focus = ''; this._markCaret(); },
      end: () => {
        this._focused = false;
        delete this.node.dataset.focus;
        this._markCaret();
        this.doc.breakGroup();
      },
    });
    on(ta, 'focus', () => { if (!lock.begin(null)) ta.blur(); });
    on(ta, 'blur', () => lock.end(null));
    on(ta, 'keydown', (e) => this._onKey(e));
    on(ta, 'compositionstart', () => { this._composing = true; this._placeInput(); this.node.dataset.composing = ''; });
    on(ta, 'compositionend', (e) => {
      this._composing = false; delete this.node.dataset.composing;
      const t = e.data || ta.value; ta.value = '';
      if (t && lock.can(null) && !this._ro_()) this.replaceSelection(t, {origin: 'input'});
    });
    on(ta, 'input', () => {
      if (this._composing) return;
      const t = ta.value; ta.value = '';
      if (t && lock.can(null) && !this._ro_()) this.replaceSelection(t, {origin: 'input'});
    });
    on(ta, 'copy', (e) => { e.preventDefault(); e.clipboardData.setData('text/plain', this.selectedText); });
    on(ta, 'cut', (e) => {
      e.preventDefault();
      e.clipboardData.setData('text/plain', this.selectedText);
      if (!this._ro_()) this.replaceSelection('', {origin: 'cut'});
    });
    on(ta, 'paste', (e) => {
      e.preventDefault();
      const t = this._pasteText(e.clipboardData);
      if (t && lock.can(null) && !this._ro_()) { this.doc.breakGroup(); this.replaceSelection(t, {origin: 'paste'}); this.doc.breakGroup(); }
    });
    this.touch = attachTouchScroll(view, {
      accepts: e => !this._sb.dragging && !this._hidden && this.lod > 0 && this.opts.claimPointer?.(e, this) !== false,
      scroll: delta => this.virt.scrollBy(delta),
      horizontal: delta => this._scrollX(delta),
      tap: e => { this._onDown(e); this._onUp(e); },
    });
    on(view, 'pointerdown', e => { if (e.pointerType !== 'touch') this._onDown(e); });
    on(view, 'pointermove', (e) => this._onMove(e));
    on(view, 'pointerup', (e) => this._onUp(e));
    on(view, 'pointercancel', (e) => this._onUp(e));
    const wheel = e => this._onWheel(e);
    this._surface = inputPort(this.node.ownerDocument)?.register(this.node, {
      wheel,
      focusable: () => !this._hidden && this.lod >= 2,
      focusWithin: (key, target) => target ? lock.begin(key) : lock.end(key),
      pointerdown: e => {
        if (this._hidden || this.lod < 2 || !lock.can(e.pointerId)) return false;
        if (e.button === 2) return !!this.opts.onMenu;
        if (e.button !== 0 || !view.contains(e.target)) return false;
        if (!this._tap?.(e)) this._onDown(e);
        return true;
      },
      pointermove: e => this._onMove(e),
      pointerup: e => {
        this._onUp(e);
        if (e.button === 2 && lock.owns(e.pointerId)) this.opts.onMenu?.(e);
      },
      pointercancel: e => this._onUp(e),
      key: e => {
        if (!lock.owns(e.pointerId)) return false;
        if (e.type === 'text' && !this._ro_()) {
          this.replaceSelection(e.text, {origin: 'input'});
          return true;
        }
        if (e.type !== 'keydown') return false;
        this._onKey(e);
        return e.defaultPrevented;
      },
    });
    on(this.node, 'wheel', wheel, {passive: false});
  }
  _unbind() { for (const [el, ev, fn, opt] of this._ls || []) el.removeEventListener(ev, fn, opt); this._ls = []; }
  _markCaret() { const l = this.doc.lineAt(this._sel.h.offset); this._markRefill(l, l); }

  // textarea у каретки — окно IME встаёт на место. Чтение — в обработчике
  // события, не в такте.
  _placeInput() {
    const c = this.view.querySelector('.syn-caret');
    if (!c) return;
    const r = c.getBoundingClientRect(), n = this.node.getBoundingClientRect();
    this.ta.style.transform = 'translate(' + (r.left - n.left).toFixed(1) + 'px,' + (r.top - n.top).toFixed(1) + 'px)';
  }

  _maxScrollX() {
    if (this.opts.wrap) return 0;
    const gutter = this.opts.lineNumbers ? this._digits + 3 : 2;
    return Math.max(0, (this._maxLen + 2 + gutter) * this._charW - this._viewW);
  }

  _scrollX(delta) {
    const next = Math.max(0, Math.min(this._sx + delta, this._maxScrollX()));
    if (next === this._sx) return false;
    this._sx = next;
    Ticker.request();
    return true;
  }

  _onWheel(e) {
    if (e.defaultPrevented || this._hidden || this.lod === 0 || this.opts.wheelMode === 'pass') return false;
    e.preventDefault?.();
    if (this._sb.dragging || !this.touch.interrupt()) return true;
    const k = wheelUnit(e, this._lineH, this.virt.viewportH);
    let dx = e.deltaX * k, dy = e.deltaY * k;
    if (e.shiftKey && !dx) { dx = dy; dy = 0; }
    if (dy) this.virt.scrollBy(dy);
    if (dx) this._scrollX(dx);
    Ticker.request();
  }

  // Точка экрана → смещение в тексте. Только из обработчиков ввода.
  _hit(x, y) {
    let node = null, off = 0;
    if (document.caretPositionFromPoint) {
      const p = document.caretPositionFromPoint(x, y);
      if (p) { node = p.offsetNode; off = p.offset; }
    } else if (document.caretRangeFromPoint) {
      const r = document.caretRangeFromPoint(x, y);
      if (r) { node = r.startContainer; off = r.startOffset; }
    }
    const el = node && (node.nodeType === 3 ? node.parentNode : node);
    const rowEl = el && el.closest && el.closest('.syn-row');
    const h = rowEl && this._handleOf(rowEl);
    if (!h) return null;
    const ls = this.doc.lineStart(h.l), len = this.doc.line(h.l).length;
    if (el.dataset && el.dataset.o != null && node.nodeType === 3) return ls + Math.min(len, +el.dataset.o + off);
    const atom = el.closest && el.closest('[data-atom]');
    if (atom && h.line.contains(atom)) {
      const r = atom.getBoundingClientRect();
      return ls + (x < r.left + r.width / 2 ? +atom.dataset.s : +atom.dataset.e);
    }
    if (el === h.line || el.closest('.syn-line') === h.line) {
      // Мимо текста (справа или пустая строка): ближайший конец по x.
      const lr = h.line.getBoundingClientRect();
      return ls + (x < lr.left ? 0 : len);
    }
    return ls + len;
  }
  _handleOf(rowEl) { for (const h of this.virt.window.values()) if (h.node === rowEl) return h; return null; }
  _hitBelowAbove(d) {
    const vr = this.view.getBoundingClientRect();
    const y = Math.max(vr.top + 2, Math.min(vr.bottom - 2, d.y));
    return this._hit(Math.max(vr.left + 2, Math.min(vr.right - 2, d.x)), y);
  }

  _onDown(e) {
    if (this._hidden || this.lod === 0 || e.button !== 0 || this._drag) return;
    if (!this._writer.can(pointerKey(e))) { e.preventDefault?.(); return; }
    if (this.opts.claimPointer && this.opts.claimPointer(e, this) === false) return;
    const chev = e.target.closest('.syn-chev, .syn-foldpill');
    if (chev && chev.dataset.line != null && (chev.textContent || chev.classList.contains('syn-foldpill'))) {
      e.preventDefault?.(); this.toggleFold(+chev.dataset.line); return;
    }
    const off = this._hit(e.clientX, e.clientY);
    if (off == null) return;
    e.preventDefault?.();
    if (!pointerKey(e)) this.focus();
    const word = (o) => {
      const l = this.doc.lineAt(o), ls = this.doc.lineStart(l), t = this.doc.line(l), c = o - ls;
      let a = c, b = c;
      const isW = (ch) => ch && WORD.test(ch);
      if (isW(t[c]) || isW(t[c - 1])) { while (a > 0 && isW(t[a - 1])) a--; while (b < t.length && isW(t[b])) b++; }
      return [ls + a, ls + b];
    };
    const clicks = this._clicks(e);
    if (clicks === 2) { const [a, b] = word(off); this._setSel(a, b, {}); this._drag = {mode: 'word', base: [a, b], x: e.clientX, y: e.clientY}; }
    else if (clicks >= 3) {
      const l = this.doc.lineAt(off);
      const a = this.doc.lineStart(l), b = Math.min(this.doc.length, this.doc.lineStart(l + 1));
      this._setSel(a, b, {}); this._drag = {mode: 'line', base: [a, b], x: e.clientX, y: e.clientY};
    } else {
      this._setSel(e.shiftKey ? this._sel.a.offset : off, off, {});
      this._drag = {mode: 'char', x: e.clientX, y: e.clientY};
    }
    this._drag.word = word;
    this._drag.id = e.pointerId;
    this.doc.breakGroup();
    if (!pointerKey(e)) try { this.view.setPointerCapture(e.pointerId); } catch (_) {}
  }
  // Счёт щелчков. У PointerEvent detail по спецификации 0 (счёт щелчков есть
  // только у mouse- и click-событий), а mousedown после preventDefault на
  // pointerdown браузер не шлёт вовсе — считаем сами: тот же указатель, рядом,
  // быстро. 1 → 2 → 3 → 1.
  _clicks(e) {
    if (e.detail > 0) return e.detail;
    const p = this._lastClick, t = e.timeStamp;
    const n = p && p.id === (pointerKey(e) || e.pointerType) && t - p.t < 450 &&
      Math.abs(e.clientX - p.x) <= 4 && Math.abs(e.clientY - p.y) <= 4 ? (p.n % 3) + 1 : 1;
    this._lastClick = {t, x: e.clientX, y: e.clientY, n, id: pointerKey(e) || e.pointerType};
    return n;
  }

  _onMove(e) {
    const d = this._drag;
    if (!d || d.id !== e.pointerId) return;
    d.x = e.clientX; d.y = e.clientY;
    const vr = this.view.getBoundingClientRect();
    d.edge = e.clientY < vr.top ? (e.clientY - vr.top) / 2 : (e.clientY > vr.bottom ? (e.clientY - vr.bottom) / 2 : 0);
    const off = d.edge ? this._hitBelowAbove(d) : this._hit(e.clientX, e.clientY);
    if (off == null) return;
    if (d.mode === 'char') this._setSel(this._sel.a.offset, off, {});
    else {
      const [a, b] = d.mode === 'word' ? d.word(off) : [this.doc.lineStart(this.doc.lineAt(off)), Math.min(this.doc.length, this.doc.lineStart(this.doc.lineAt(off) + 1))];
      if (off < d.base[0]) this._setSel(d.base[1], a, {}); else this._setSel(d.base[0], Math.max(b, d.base[1]), {});
    }
    if (d.edge) Ticker.request();
  }
  _onUp(e) {
    if (this._drag?.id !== e.pointerId) return;
    this._drag = null;
    if (!pointerKey(e)) try { this.view.releasePointerCapture(e.pointerId); } catch (_) {}
  }

  // ── Клавиатура ────────────────────────────────────────────────
  _onKey(e) {
    if (this._composing || e.isComposing) return;
    if (this.opts.onKey && this.opts.onKey(e, this)) { e.preventDefault(); return; }
    const mod = MAC ? e.metaKey : e.ctrlKey;
    const word = MAC ? e.altKey : e.ctrlKey;
    const doc = this.doc, sel = this.getSelection();
    const {from, to} = this._range();
    const ro = this._ro_();
    const move = (off, keepGoal) => { this._setSel(e.shiftKey ? sel.anchor : off, off, {reveal: true, keepGoal}); doc.breakGroup(); };
    const k = e.key;
    let done = true;
    if (k === 'ArrowLeft') move(from !== to && !e.shiftKey ? from : (word ? this._wordLeft(sel.head) : this._charLeft(sel.head)));
    else if (k === 'ArrowRight') move(from !== to && !e.shiftKey ? to : (word ? this._wordRight(sel.head) : this._charRight(sel.head)));
    else if (k === 'ArrowUp' || k === 'ArrowDown') {
      if (mod && !e.shiftKey) { this.virt.setBarY(this.virt.barY + (k === 'ArrowUp' ? -1 : 1) * this._lineH); this.virt.setVisualY(this.virt.barY); Ticker.request(); }
      else move(this._vertical(sel.head, k === 'ArrowUp' ? -1 : 1), true);
    } else if (k === 'Home' || k === 'End') {
      if (mod) move(k === 'Home' ? 0 : doc.length);
      else {
        const l = doc.lineAt(sel.head), ls = doc.lineStart(l), t = doc.line(l);
        if (k === 'End') move(ls + t.length);
        else { const ind = /^[ \t]*/.exec(t)[0].length; move(sel.head - ls === ind ? ls : ls + ind); }
      }
    } else if (k === 'PageUp' || k === 'PageDown') {
      const n = Math.max(1, Math.floor(this.virt.viewportH / this._lineH) - 1) * (k === 'PageUp' ? -1 : 1);
      const p = doc.posAt(sel.head);
      move(doc.offsetAt(p.line + n, p.col), true);
      this.virt.setBarY(this.virt.barY + n * this._lineH); this.virt.setVisualY(this.virt.barY);
    } else if (mod && (k === 'a' || k === 'A')) { this._setSel(0, doc.length, {}); }
    else if (mod && !e.shiftKey && (k === 'z' || k === 'Z')) this.undo();
    else if (mod && ((e.shiftKey && (k === 'z' || k === 'Z')) || (!MAC && (k === 'y' || k === 'Y')))) this.redo();
    else if (k === 'Escape' && from !== to) this._setSel(sel.head, sel.head, {});
    else if (ro) done = false;
    else if (k === 'Backspace') {
      if (from !== to) this._edit([{from, to, text: ''}], from, 'input');
      else if (sel.head > 0) { const [a, b] = this._delBack(sel.head, word); this._edit([{from: a, to: b, text: ''}], a, 'input'); }
    } else if (k === 'Delete') {
      if (from !== to) this._edit([{from, to, text: ''}], from, 'input');
      else if (sel.head < doc.length) { const [a, b] = this._delFwd(sel.head, word); this._edit([{from: a, to: b, text: ''}], a, 'input'); }
    } else if (k === 'Enter' && !mod) this._enter();
    else if (k === 'Tab' && !mod && !e.altKey) this._tab(e.shiftKey);
    else done = false;
    if (done) e.preventDefault();
  }

  _pasteText(dt) { return dt.getData('text/plain'); }

  // Хуки для наследника (RichMd: скрытая разметка). Код — тривиально.
  _snap(o) { return o; }
  _delBack(o, word) { return [word ? this._wordLeft(o) : this._charLeft(o), o]; }
  _delFwd(o, word) { return [o, word ? this._wordRight(o) : this._charRight(o)]; }

  _charLeft(o) { if (o <= 0) return 0; const t = this.doc.getRange(Math.max(0, o - 2), o); return o - (t.length === 2 && isLow(t.charCodeAt(1)) && isHigh(t.charCodeAt(0)) ? 2 : 1); }
  _charRight(o) { const L = this.doc.length; if (o >= L) return L; const t = this.doc.getRange(o, Math.min(L, o + 2)); return o + (t.length === 2 && isHigh(t.charCodeAt(0)) && isLow(t.charCodeAt(1)) ? 2 : 1); }
  _wordLeft(o) {
    const l = this.doc.lineAt(o), ls = this.doc.lineStart(l), t = this.doc.line(l);
    let c = o - ls;
    if (c === 0) return Math.max(0, o - 1);
    while (c > 0 && /\s/.test(t[c - 1])) c--;
    const w = c > 0 && WORD.test(t[c - 1]);
    while (c > 0 && !/\s/.test(t[c - 1]) && WORD.test(t[c - 1]) === w) c--;
    return ls + c;
  }
  _wordRight(o) {
    const l = this.doc.lineAt(o), ls = this.doc.lineStart(l), t = this.doc.line(l);
    let c = o - ls;
    if (c >= t.length) return Math.min(this.doc.length, o + 1);
    while (c < t.length && /\s/.test(t[c])) c++;
    const w = c < t.length && WORD.test(t[c]);
    while (c < t.length && !/\s/.test(t[c]) && WORD.test(t[c]) === w) c++;
    return ls + c;
  }

  // Вверх/вниз. С переносом — по видимым строкам через точку экрана (чтение
  // в обработчике клавиши); иначе — по строкам документа с целевой колонкой.
  // Свёрнутые складки перескакиваются.
  _vertical(o, dir) {
    const doc = this.doc;
    if (this.opts.wrap) {
      const c = this.view.querySelector('.syn-caret');
      if (c) {
        const r = c.getBoundingClientRect(), vr = this.view.getBoundingClientRect();
        if (this._goalX == null) this._goalX = r.left;
        const y = dir < 0 ? r.top - this._lineH / 2 : r.bottom + this._lineH / 2;
        if (y > vr.top && y < vr.bottom) {
          const off = this._hit(this._goalX, y);
          if (off != null && off !== o) return off;
        }
      }
    }
    const p = doc.posAt(o);
    if (this._goalCol == null) this._goalCol = this._visCol(p.line, p.col);
    const row = this._lineToRow(p.line) + dir;
    if (row < 0) return 0;
    if (row >= this._rowCount()) return doc.length;
    const l = this._rowToLine(row), t = doc.line(l), ts = this.opts.tabSize;
    let v = 0, col = 0;
    while (col < t.length) { const nv = t[col] === '\t' ? (Math.floor(v / ts) + 1) * ts : v + 1; if (nv > this._goalCol) break; v = nv; col++; }
    return doc.lineStart(l) + col;
  }

  // Enter: продолжение строки от синтаксиса (список, цитата, отступ).
  _enter() {
    const doc = this.doc, {from, to} = this._range();
    const l = doc.lineAt(from), ls = doc.lineStart(l), t = doc.line(l);
    const before = t.slice(0, from - ls);
    const c = this.hl.syntax.continueLine(before, this.hl.stateAt(l));
    if (c && c.clear && from === to && from === ls + t.length) {
      this._edit([{from: ls + t.length - c.clear, to: ls + t.length, text: ''}], ls + t.length - c.clear, 'input');
      return;
    }
    const ins = '\n' + (c && c.insert ? c.insert : '');
    doc.breakGroup();
    this._edit([{from, to, text: ins}], from + ins.length, 'input');
    doc.breakGroup();
  }

  // Tab: выделено несколько строк — сдвиг строк; иначе отступ в позиции.
  _tab(back) {
    const doc = this.doc, {from, to} = this._range(), unit = this.opts.indentUnit;
    const la = doc.lineAt(from), lb = doc.lineAt(to > from && doc.posAt(to).col === 0 ? to - 1 : to);
    if (la === lb && !back) {
      this._edit([{from, to, text: unit}], from + unit.length, 'input');
      return;
    }
    const ch = [];
    for (let l = la; l <= lb; l++) {
      const ls = doc.lineStart(l), t = doc.line(l);
      if (!back) { if (t.length || la === lb) ch.push({from: ls, to: ls, text: unit}); }
      else {
        let n = 0;
        if (t[0] === '\t') n = 1; else while (n < unit.length && t[n] === ' ') n++;
        if (n) ch.push({from: ls, to: ls + n, text: ''});
      }
    }
    if (!ch.length) return;
    const sel = this.getSelection();
    const tr = doc.apply(ch, {origin: 'indent', selBefore: sel});
    const map = (p, as) => TextDoc.mapPos(p, tr.changes, as);
    const a = map(sel.anchor, sel.anchor <= sel.head ? -1 : 1), h = map(sel.head, sel.head < sel.anchor ? -1 : 1);
    this._setSel(la === lb ? h : a, h, {reveal: true});
  }
}
