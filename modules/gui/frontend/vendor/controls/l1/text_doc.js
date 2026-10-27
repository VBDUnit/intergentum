// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// TextDoc — модель текста для редакторов (М-1): истина для SyntaxView, RichMd,
// MdEditor и DiffView. Виды — сколько угодно на одну модель; история общая.
//
// Строки: массив строк + Fenwick (Float64 — точные целые до 2^53) по весам
// «длина строки + 1». Смещение ↔ строка:столбец — O(log n). Правка внутри
// строки — bitAdd; смена числа строк — сплайс массива и пересборка дерева
// лениво, при первом запросе (O(n), ~1 мс на 200 тыс. строк, раз на правку).
//
// Переводы строк: внутри всегда '\n'. '\r\n' и '\r' на входе нормализуются;
// стиль файла запоминается (eol) и возвращается в getText(). Все смещения —
// в нормализованном тексте.
//
// Транзакция: apply(changes, opts). changes — [{from, to, text}] в координатах
// ДО транзакции, не пересекаются. Наружу onChange({version, changes, inverse,
// origin, selBefore, selAfter}) — дельты, а не текст: хозяин не обязан гонять
// 10 МБ на каждую букву.
//
// История: общая для всех видов. Набор подряд ('input') склеивается: вставка
// в конец прошлой, Backspace/Delete рядом с прошлым удалением; граница слова
// и пауза groupMs режут шаг. Предел — по суммарному объёму текста в истории
// (historyChars), старые шаги отбрасываются.
//
// Чужие правки (applyDelta с history: false — совместная работа, автоформат
// хозяина): сверка версии baseVersion; несовпадение → false, правка не
// применяется (путь к слиянию открыт: дельты с версиями уже есть). Свою
// историю такая правка СБРАСЫВАЕТ — честно, без порчи; перенос истории через
// чужие правки (ребейз) — вместе со слиянием, позже.
//
// Якоря: anchor(offset, assoc) → {offset, dispose()}; правки сдвигают сами.
// assoc −1 — вставка ровно в позицию якоря оставляет его слева, +1 — справа.

import {bitFill, bitAdd, bitPrefix, bitFind} from './bit.js';

const norm = (s) => String(s == null ? '' : s).replace(/\r\n?/g, '\n');

export class TextDoc {
  constructor(text, opts) {
    const o = opts || {};
    this.groupMs = o.groupMs ?? 700;
    this.historyChars = o.historyChars ?? 32 * 1024 * 1024;
    this._subs = new Set();
    this._lineSubs = new Set();
    this._anchors = new Set();
    this.version = 0;
    this._load(text == null ? '' : text);
  }

  // ── Чтение ────────────────────────────────────────────────────
  get lineCount() { return this._lines.length; }
  get length() { this._sync(); return bitPrefix(this._tree, this._lines.length - 1) - 1; }
  line(i) { return this._lines[i]; }

  lineStart(i) {
    if (i <= 0) return 0;
    this._sync();
    if (i >= this._lines.length) return this.length + 1;
    return bitPrefix(this._tree, i - 1);
  }

  // Строка, в которой стоит смещение (конец строки — до '\n' — её же).
  lineAt(off) {
    this._sync();
    const n = this._lines.length;
    if (off <= 0) return 0;
    const k = bitFind(this._tree, off);
    return k >= n ? n - 1 : k;
  }

  posAt(off) {
    const o = this._clamp(off);
    const line = this.lineAt(o);
    return {line, col: o - this.lineStart(line)};
  }

  offsetAt(line, col) {
    const l = Math.max(0, Math.min(this._lines.length - 1, line | 0));
    return this.lineStart(l) + Math.max(0, Math.min(this._lines[l].length, col | 0));
  }

  getRange(from, to) {
    const a = this._clamp(Math.min(from, to)), b = this._clamp(Math.max(from, to));
    if (a === b) return '';
    const la = this.lineAt(a), lb = this.lineAt(b);
    const ca = a - this.lineStart(la), cb = b - this.lineStart(lb);
    if (la === lb) return this._lines[la].slice(ca, cb);
    const parts = [this._lines[la].slice(ca)];
    for (let i = la + 1; i < lb; i++) parts.push(this._lines[i]);
    parts.push(this._lines[lb].slice(0, cb));
    return parts.join('\n');
  }

  // Весь текст: склейка лениво, кэш до следующей правки. eol — стиль файла.
  getText(opts) {
    if (this._textCache == null) this._textCache = this._lines.join('\n');
    const eol = opts && opts.eol != null ? opts.eol : this.eol;
    return eol === '\n' ? this._textCache : this._textCache.split('\n').join(eol);
  }

  // ── Загрузка ──────────────────────────────────────────────────
  // Синхронно: 10 МБ — десятки мс (split + одна сборка дерева). Сбрасывает
  // историю и якоря в начало; версия растёт, подписчики получают reset.
  setText(text) {
    this._load(text);
    this.version++;
    for (const a of this._anchors) a._off = 0;
    for (const fn of Array.from(this._lineSubs)) fn({reset: true});
    this._emit({version: this.version, reset: true, origin: 'load', changes: [], inverse: []});
  }

  _load(text) {
    const raw = String(text);
    this.eol = /\r\n/.test(raw.slice(0, 65536)) ? '\r\n' : '\n';
    const s = norm(raw);
    this._lines = s.split('\n');
    this._textCache = s;
    this._treeDirty = true;
    this._undo = []; this._redo = []; this._histChars = 0;
  }

  // ── Транзакции ────────────────────────────────────────────────
  // opts: {origin: 'input'|'paste'|'format'|'api'|..., history: true,
  //        selBefore, selAfter, group: true}
  apply(changes, opts) {
    const o = opts || {};
    const list = this._prep(changes);
    if (list.length === 0) return null;
    const inverse = this._applyRaw(list);
    const tr = {version: this.version, changes: list, inverse, origin: o.origin || 'api',
                selBefore: o.selBefore || null, selAfter: o.selAfter || null};
    if (o.history !== false) this._record(tr, o);
    this._emit(tr);
    return tr;
  }

  // Правка снаружи с проверкой версии (совместная работа). false — версия
  // не та, ничего не применено.
  applyDelta(changes, opts) {
    const o = opts || {};
    if (o.baseVersion != null && o.baseVersion !== this.version) return false;
    const inHistory = o.history === true;
    const tr = this.apply(changes, {origin: o.origin || 'remote', history: inHistory,
                                    selBefore: o.selBefore, selAfter: o.selAfter});
    if (tr && !inHistory) { this._undo = []; this._redo = []; this._histChars = 0; }
    return tr || true;
  }

  get canUndo() { return this._undo.length > 0; }
  get canRedo() { return this._redo.length > 0; }

  // → выделение, которое вид должен поставить (selBefore шага), или null.
  undo() {
    const e = this._undo.pop();
    if (!e) return null;
    this._histChars -= e.size;
    const inv = this._applyRaw(e.inverse);
    this._redo.push(e);
    this._emit({version: this.version, changes: e.inverse, inverse: inv, origin: 'undo',
                selBefore: e.selAfter, selAfter: e.selBefore});
    return e.selBefore;
  }

  redo() {
    const e = this._redo.pop();
    if (!e) return null;
    const inv = this._applyRaw(e.changes);
    this._undo.push(e);
    this._histChars += e.size;
    this._emit({version: this.version, changes: e.changes, inverse: inv, origin: 'redo',
                selBefore: e.selBefore, selAfter: e.selAfter});
    return e.selAfter;
  }

  // Закрыть текущий шаг: следующий ввод начнёт новый (смена режима, потеря
  // фокуса, программная правка между вводами).
  breakGroup() { const t = this._undo[this._undo.length - 1]; if (t) t.closed = true; }
  clearHistory() { this._undo = []; this._redo = []; this._histChars = 0; }

  // ── Якоря ─────────────────────────────────────────────────────
  anchor(offset, assoc) {
    const doc = this;
    const a = {
      _off: this._clamp(offset), assoc: assoc === 1 ? 1 : -1,
      get offset() { return this._off; },
      set offset(v) { this._off = doc._clamp(v); },
      dispose() { doc._anchors.delete(this); },
    };
    this._anchors.add(a);
    return a;
  }

  // Сдвиг позиции через изменения одной транзакции (координаты ДО неё).
  static mapPos(pos, changes, assoc) {
    let shift = 0;
    for (const c of changes) {            // по возрастанию from
      if (c.from > pos || (c.from === pos && c.to === pos && assoc !== 1)) break;
      if (c.to > pos) {                    // позиция внутри удалённого — к концу вставки или началу
        return c.from + shift + (assoc === 1 ? c.text.length : 0);
      }
      shift += c.text.length - (c.to - c.from);
    }
    return pos + shift;
  }

  // ── Подписки ──────────────────────────────────────────────────
  onChange(fn) { this._subs.add(fn); return () => this._subs.delete(fn); }
  // Для видов и подсветки: по каждой примитивной замене, в порядке применения
  // и в ТЕКУЩИХ координатах строк: {fromLine, oldCount, newCount} | {reset}.
  onLines(fn) { this._lineSubs.add(fn); return () => this._lineSubs.delete(fn); }

  // ── Внутреннее ────────────────────────────────────────────────
  _clamp(off) { const L = this.length; return off < 0 ? 0 : (off > L ? L : off | 0); }

  _sync() {
    if (!this._treeDirty) return;
    const n = this._lines.length;
    if (!this._tree || this._tree.length !== n + 1) this._tree = new Float64Array(n + 1);
    const w = this._w && this._w.length >= n ? this._w : new Float64Array(Math.max(16, n * 1.25 | 0));
    for (let i = 0; i < n; i++) w[i] = this._lines[i].length + 1;
    this._w = w;
    bitFill(this._tree, n === w.length ? w : w.subarray(0, n));
    this._treeDirty = false;
  }

  _prep(changes) {
    const L = this.length;
    const list = (Array.isArray(changes) ? changes : [changes])
      .filter(Boolean)
      .map((c) => {
        let a = Math.max(0, Math.min(L, c.from | 0)), b = c.to == null ? a : Math.max(0, Math.min(L, c.to | 0));
        if (b < a) { const t = a; a = b; b = t; }
        return {from: a, to: b, text: norm(c.text)};
      })
      .filter((c) => c.from !== c.to || c.text)
      .sort((x, y) => x.from - y.from || x.to - y.to);
    for (let i = 1; i < list.length; i++) {
      if (list[i].from < list[i - 1].to) throw new RangeError('[text_doc] правки транзакции пересекаются');
    }
    return list;
  }

  // Применить (координаты ДО, по возрастанию) → обратные правки (координаты ПОСЛЕ).
  _applyRaw(list) {
    const removed = list.map((c) => this.getRange(c.from, c.to));
    for (let i = list.length - 1; i >= 0; i--) this._replace(list[i].from, list[i].to, list[i].text);
    const inverse = [];
    let shift = 0;
    for (let i = 0; i < list.length; i++) {
      const c = list[i], a = c.from + shift;
      inverse.push({from: a, to: a + c.text.length, text: removed[i]});
      shift += c.text.length - (c.to - c.from);
    }
    for (const an of this._anchors) an._off = TextDoc.mapPos(an._off, list, an.assoc);
    this.version++;
    this._textCache = null;
    return inverse;
  }

  _replace(from, to, text) {
    const l1 = this.lineAt(from), l2 = this.lineAt(to);
    const s1 = this.lineStart(l1), s2 = l1 === l2 ? s1 : this.lineStart(l2);
    const head = this._lines[l1].slice(0, from - s1);
    const tail = this._lines[l2].slice(to - s2);
    const mid = text.indexOf('\n') < 0 ? [head + text + tail] : (head + text + tail).split('\n');
    const oldCount = l2 - l1 + 1;
    if (mid.length === oldCount && !this._treeDirty) {
      for (let k = 0; k < oldCount; k++) {
        const d = mid[k].length - this._lines[l1 + k].length;
        this._lines[l1 + k] = mid[k];
        if (d) bitAdd(this._tree, l1 + k, d);
      }
    } else {
      if (mid.length === oldCount) for (let k = 0; k < oldCount; k++) this._lines[l1 + k] = mid[k];
      else if (mid.length < 50000) this._lines.splice(l1, oldCount, ...mid);
      else this._lines = this._lines.slice(0, l1).concat(mid, this._lines.slice(l2 + 1));
      this._treeDirty = true;
    }
    for (const fn of this._lineSubs) fn({fromLine: l1, oldCount, newCount: mid.length});
  }

  _record(tr, o) {
    this._redo = [];
    const now = (typeof performance !== 'undefined' ? performance.now() : Date.now());
    const top = this._undo[this._undo.length - 1];
    if (o.group !== false && tr.origin === 'input' && top && !top.closed && top.origin === 'input' &&
        now - top.time < this.groupMs && this._merge(top, tr)) {
      top.time = now;
      top.selAfter = tr.selAfter || top.selAfter;
      return;
    }
    const size = tr.changes.reduce((s, c) => s + c.text.length, 0) + tr.inverse.reduce((s, c) => s + c.text.length, 0);
    // Копии: склейка правит шаг на месте, а объекты транзакции уже ушли подписчикам.
    const cp = (l) => l.map((c) => ({from: c.from, to: c.to, text: c.text}));
    this._undo.push({changes: cp(tr.changes), inverse: cp(tr.inverse), origin: tr.origin, time: now,
                     selBefore: tr.selBefore, selAfter: tr.selAfter, size, closed: false});
    this._histChars += size;
    while (this._histChars > this.historyChars && this._undo.length > 1) this._histChars -= this._undo.shift().size;
  }

  // Склейка набора: оба шага — одна правка.
  _merge(top, tr) {
    if (top.changes.length !== 1 || tr.changes.length !== 1) return false;
    const p = top.changes[0], pi = top.inverse[0], c = tr.changes[0], ci = tr.inverse[0];
    const end = p.from + p.text.length;              // конец прошлой правки в текущих координатах
    const isWord = (ch) => /[\p{L}\p{N}_]/u.test(ch);
    if (c.from === c.to && c.from === end && c.text && c.text.indexOf('\n') < 0) {
      // Набор: граница слова (после пробела — буква) режет шаг.
      const last = p.text.slice(-1), first = c.text[0];
      if (p.text && last && !isWord(last) && isWord(first)) return false;
      p.text += c.text; pi.to += c.text.length;
    } else if (!c.text && c.to === end && c.from >= p.from && p.text.length >= c.to - c.from) {
      // Backspace по своему набранному.
      p.text = p.text.slice(0, c.from - p.from); pi.to = p.from + p.text.length;
    } else if (!c.text && !p.text && c.to === p.from) {
      // Backspace подряд по старому тексту.
      p.from = c.from; pi.from = c.from; pi.to = c.from; pi.text = ci.text + pi.text;
    } else if (!c.text && !p.text && c.from === p.from) {
      // Delete подряд.
      p.to += c.to - c.from; pi.text = pi.text + ci.text;
    } else return false;
    const size = p.text.length + pi.text.length;
    this._histChars += size - top.size;
    top.size = size;
    return true;
  }

  _emit(tr) { for (const fn of Array.from(this._subs)) { try { fn(tr); } catch (e) { console.error('[text_doc] подписчик упал:', e); } } }
}
