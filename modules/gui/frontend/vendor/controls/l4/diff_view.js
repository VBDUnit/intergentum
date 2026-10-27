// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// DiffView — разница двух текстов с подсветкой синтаксиса (М-1, этап М5).
// Поверх SyntaxView, а не WYSIWYG: каждая сторона подсвечена своим Syntax,
// диф — отдельный слой украшений строки (opts.decorate), подсветке не мешает.
//
//   split    — две SyntaxView бок о бок. Прокрутка связана по карте
//              соответствия строк: строка у верха одной стороны встаёт у
//              верха другой (внутри изменённого куска — пропорционально).
//   unified  — одна SyntaxView только для чтения по сводной модели:
//              неизменённые строки, затем удалённые и добавленные; номера
//              строк — обеих сторон.
//
// Неизменённые длинные куски сворачиваются в «⋯ N» (складки вида), по
// краям — context строк. Раскрыл с одной стороны — раскрылось и с другой.
// Внутри изменённой пары строк — диф по словам.
//
// editable: 'none' | 'b' — правая сторона правится (своя TextDoc, своя
// история); диф пересчитывается после паузы ввода (recalcMs), целиком —
// общие начало и конец отрезаются сразу, так что на 10 МБ с правкой в
// середине это миллисекунды.

import {Ticker}     from '../l1/ticker.js';
import {TextDoc}    from '../l1/text_doc.js';
import {diffLines, diffWords} from '../l1/diff.js';
import {SyntaxView} from './syntax_view.js';

const asDoc = (x) => (x instanceof TextDoc ? x : new TextDoc(x == null ? '' : String(x)));
const lines = (d) => { const n = d.lineCount, out = new Array(n); for (let i = 0; i < n; i++) out[i] = d.line(i); return out; };

export class DiffView {
  constructor(opts) {
    const o = this.opts = Object.assign({mode: 'split', editable: 'none', context: 3, recalcMs: 300,
      wrap: false, lineNumbers: true, onHunks: null}, opts || {});
    this.host = o.host;
    const node = this.node = document.createElement('div');
    node.className = 'ctrl-diff';
    node.dataset.mode = o.mode;
    this.host.appendChild(node);
    this._lod = 2;
    this.a = asDoc(o.a); this.b = asDoc(o.b);
    this._views = [];
    this._build();
    this._offRelax = Ticker.register('relax', () => this._sync());
  }

  // ── Ручки ─────────────────────────────────────────────────────
  get hunks() { return this._hunks.map((h) => ({aFrom: h.aFrom, aTo: h.aTo, bFrom: h.bFrom, bTo: h.bTo})); }
  setSides(a, b) { this.a = asDoc(a); this.b = asDoc(b); this._build(); }
  setMode(m) { const v = m === 'unified' ? 'unified' : 'split'; if (v === this.opts.mode) return; this.opts.mode = v; this.node.dataset.mode = v; this._build(); }
  get mode() { return this.opts.mode; }
  next() { return this.goto(this._cur + 1); }
  prev() { return this.goto(this._cur - 1); }
  goto(i) {
    const n = this._hunks.length;
    if (!n) return -1;
    this._cur = ((i % n) + n) % n;
    const h = this._hunks[this._cur];
    if (this.opts.mode === 'unified') this._views[0].scrollToLine(this._uRowOfHunk[this._cur], 'center');
    else {
      this._views[0].unfold(Math.max(0, h.aFrom - 1)); this._views[1].unfold(Math.max(0, h.bFrom - 1));
      this._views[0].scrollToLine(h.aFrom, 'center'); this._views[1].scrollToLine(h.bFrom, 'center');
      this._lastY = null;
    }
    return this._cur;
  }
  refresh() { this._recalc(); }
  scrollbarRect() { return this._views[this._views.length - 1].scrollbarRect(); }
  onLODChanged(l) { this._lod = l | 0; for (const v of this._views) v.onLODChanged(l); }
  onShow(k, ctx) { for (const v of this._views) v.onShow(k, ctx && {lod: ctx.lod}); }
  onHide() { for (const v of this._views) v.onHide(); return null; }
  destroy() {
    this._offRelax();
    if (this._offB) this._offB();
    clearTimeout(this._t);
    for (const v of this._views) v.destroy();
    this.node.remove();
  }

  // ── Сборка ────────────────────────────────────────────────────
  _build() {
    for (const v of this._views) v.destroy();
    this._views = [];
    if (this._offB) { this._offB(); this._offB = null; }
    this.node.textContent = '';
    const o = this.opts;
    const pane = () => { const d = document.createElement('div'); d.className = 'ctrl-diff__pane'; this.node.appendChild(d); return d; };
    this._diff();
    if (o.mode === 'unified') {
      const u = this._unified();
      const v = new SyntaxView({host: pane(), doc: u.doc, syntax: o.syntax, readOnly: true, wrap: o.wrap, lineNumbers: true, gutterChars: 11,
        folding: false, lineLabel: (l) => u.label[l] || '', decorate: (l) => u.deco[l] || null,
        onFold: () => {}, claimPointer: o.claimPointer});
      v.node.classList.add('ctrl-diff__side');
      this._views.push(v);
      this._u = u;
      this._foldUnified();
    } else {
      const mk = (doc, side) => {
        const v = new SyntaxView({host: pane(), doc, syntax: o.syntax, readOnly: side === 'a' || o.editable !== 'b',
          wrap: o.wrap, lineNumbers: o.lineNumbers, folding: false, claimPointer: o.claimPointer,
          decorate: (l) => (side === 'a' ? this._decoA : this._decoB).get(l) || null,
          onFold: (line, folded) => { if (!folded) this._unfoldPair(side, line); }});
        v.node.classList.add('ctrl-diff__side');
        v.node.dataset.side = side;
        return v;
      };
      this._views.push(mk(this.a, 'a'), mk(this.b, 'b'));
      this._foldSplit();
      if (o.editable === 'b') this._offB = this.b.onChange(() => { clearTimeout(this._t); this._t = setTimeout(() => this._recalc(), o.recalcMs); });
    }
    this._lastY = null;
    for (const v of this._views) if (this._lod !== 2) v.onLODChanged(this._lod);
  }

  _recalc() {
    if (this.opts.mode === 'unified') { this._build(); return; }
    this._diff();
    // Складки: старые сняты, новые — по свежему дифу; украшения — перерисовать.
    for (const v of this._views) { v.unfoldAll(); v.refresh(); }
    this._foldSplit();
    this._lastY = null;
  }

  _diff() {
    const A = lines(this.a), B = lines(this.b);
    const ops = diffLines(A, B);
    this._ops = ops;
    this._hunks = ops.filter((x) => !x.eq);
    this._cur = -1;
    const da = this._decoA = new Map(), db = this._decoB = new Map();
    for (const h of this._hunks) {
      const na = h.aTo - h.aFrom, nb = h.bTo - h.bFrom, pair = Math.min(na, nb);
      for (let k = 0; k < na; k++) da.set(h.aFrom + k, {cls: k < pair ? 'chg-a' : 'del'});
      for (let k = 0; k < nb; k++) db.set(h.bFrom + k, {cls: k < pair ? 'chg-b' : 'add'});
      for (let k = 0; k < pair; k++) {
        const w = diffWords(A[h.aFrom + k], B[h.bFrom + k]);
        da.get(h.aFrom + k).marks = w.a.map(([s, e]) => [s, e, 'syn-dw-del']);
        db.get(h.bFrom + k).marks = w.b.map(([s, e]) => [s, e, 'syn-dw-add']);
      }
    }
    if (this.opts.onHunks) this.opts.onHunks(this.hunks);
  }

  // Неизменённое длиннее 2·context+2 — свернуть середину (голова складки — строка до неё).
  _foldSplit() {
    const c = this.opts.context, [va, vb] = this._views;
    for (const op of this._ops) {
      if (!op.eq) continue;
      const first = op.a === 0, last = op.a + op.n === this.a.lineCount;
      const s = first ? 0 : c, e = last ? op.n : op.n - c;
      if (e - s < 3) continue;
      va.foldLines(op.a + s, op.a + e - 1);
      vb.foldLines(op.b + s, op.b + e - 1);
    }
  }
  _unfoldPair(side, line) {
    const [va, vb] = this._views;
    for (const op of this._ops) {
      if (!op.eq) continue;
      const base = side === 'a' ? op.a : op.b;
      if (line >= base && line < base + op.n) { const k = line - base; (side === 'a' ? vb : va).unfold((side === 'a' ? op.b : op.a) + k); break; }
    }
  }

  // Сводная модель: строки обеих сторон по порядку дифа.
  _unified() {
    const A = this.a, B = this.b, out = [], label = [], deco = [], eqRuns = [];
    this._uRowOfHunk = [];
    for (const op of this._ops) {
      if (op.eq) {
        eqRuns.push({from: out.length, n: op.n});
        for (let k = 0; k < op.n; k++) { out.push(B.line(op.b + k)); label.push(String(op.a + k + 1).padStart(5) + ' ' + String(op.b + k + 1).padStart(5)); deco.push(null); }
        continue;
      }
      this._uRowOfHunk.push(out.length);
      const na = op.aTo - op.aFrom, nb = op.bTo - op.bFrom, pair = Math.min(na, nb);
      const w = [];
      for (let k = 0; k < pair; k++) w.push(diffWords(A.line(op.aFrom + k), B.line(op.bFrom + k)));
      for (let k = 0; k < na; k++) {
        out.push(A.line(op.aFrom + k)); label.push(String(op.aFrom + k + 1).padStart(5) + ' ' + '-'.padStart(5));
        deco.push({cls: 'del', marks: k < pair ? w[k].a.map(([s, e]) => [s, e, 'syn-dw-del']) : null});
      }
      for (let k = 0; k < nb; k++) {
        out.push(B.line(op.bFrom + k)); label.push('+'.padStart(5) + ' ' + String(op.bFrom + k + 1).padStart(5));
        deco.push({cls: 'add', marks: k < pair ? w[k].b.map(([s, e]) => [s, e, 'syn-dw-add']) : null});
      }
    }
    return {doc: new TextDoc(out.join('\n')), label, deco, eqRuns};
  }
  _foldUnified() {
    const c = this.opts.context, v = this._views[0], total = this._u.doc.lineCount;
    for (const r of this._u.eqRuns) {
      const s = r.from === 0 ? 0 : c, e = r.from + r.n === total ? r.n : r.n - c;
      if (e - s >= 3) v.foldLines(r.from + s, r.from + e - 1);
    }
  }

  // Связанная прокрутка (split): та сторона, что сдвинулась, ведёт.
  _sync() {
    if (this.opts.mode !== 'split' || this._views.length !== 2) return;
    const [va, vb] = this._views;
    const ya = va.virt.barY, yb = vb.virt.barY;
    const last = this._lastY;
    this._lastY = [ya, yb];
    if (!last) return;
    let src, dst, side;
    if (ya !== last[0]) { src = va; dst = vb; side = 'a'; }
    else if (yb !== last[1]) { src = vb; dst = va; side = 'b'; }
    else return;
    const sv = src.virt, row = sv.indexAt(Math.max(0, sv.barY));
    if (row < 0) return;
    const line = src._rowToLine(row), frac = sv.heights[row] ? (sv.barY - sv.offsetOf(row)) / sv.heights[row] : 0;
    const t = this._map(line + frac, side);
    const tl = Math.floor(t), drow = dst._lineToRow(Math.min(tl, (side === 'a' ? this.b : this.a).lineCount - 1));
    const dv = dst.virt;
    if (drow >= dv.count) return;
    const y = dv.offsetOf(drow) + (t - tl) * dv.heights[drow];
    dv.setBarY(y); dv.setVisualY(dv.barY);
    this._lastY = side === 'a' ? [ya, dv.barY] : [dv.barY, yb];
  }
  // Строка (дробная) одной стороны → соответствующая другой.
  _map(x, side) {
    for (const op of this._ops) {
      if (op.eq) {
        const s = side === 'a' ? op.a : op.b, d = side === 'a' ? op.b : op.a;
        if (x >= s && x < s + op.n) return d + (x - s);
      } else {
        const s0 = side === 'a' ? op.aFrom : op.bFrom, s1 = side === 'a' ? op.aTo : op.bTo;
        const d0 = side === 'a' ? op.bFrom : op.aFrom, d1 = side === 'a' ? op.bTo : op.aTo;
        if (x >= s0 && x < s1) return d0 + (x - s0) / (s1 - s0) * (d1 - d0);
      }
    }
    return x;
  }
}
