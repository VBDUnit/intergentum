// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Syntax — базовый класс синтаксиса (М-1). Подсветку, складки и отступы виды
// спрашивают у синтаксиса и про конкретный язык ничего не знают. Сейчас
// наследник один — MdSyntax (l4/syntax_md.js); языки внутри фенсов позже
// придут через embedded() и реестр.
//
// Договор лексера: построчный, с состоянием на начало строки.
//   tokenizeLine(text, state) → {tokens: [{from, to, kind}], state, line?}
//     tokens — непересекающиеся, по возрастанию; kind → класс 'syn-' + kind.
//     line   — класс всей строки (заголовок, цитата, тело фенса), опционально.
//     state  — состояние на начало СЛЕДУЮЩЕЙ строки. Неизменяемое: лексер не
//              правит пришедшее, а возвращает новое (или то же самое).
//   equalState(a, b) — для «перекраска сошлась»: после правки подсветка идёт
//     вниз, пока новое состояние не совпало со старым.
//
// Необязательное (у базового — «нет»):
//   foldStart(text, state) → {kind: 'section', level} | {kind: 'block'} | null
//     section — до строки, где снова foldStart того же или старшего уровня;
//     block   — пока состояние не вернётся на верхний уровень (isTop).
//   isTop(state)                — состояние верхнего уровня (вне фенса и т.п.).
//   continueLine(text, state)   → {insert} | {clear: n} | null — Enter
//     продолжает отступ/список/цитату; clear — пустой пункт: снять n символов.
//   embedded(state) → Syntax | null — вложенный синтаксис (тело фенса ```js).

export class Syntax {
  get id() { return 'plain'; }
  initialState() { return null; }
  tokenizeLine(text, state) { return {tokens: [], state}; }
  equalState(a, b) { return a === b; }
  isTop(state) { return state == null; }
  foldStart() { return null; }
  continueLine(text) {
    const m = /^[ \t]*/.exec(text);
    return m[0] ? {insert: m[0]} : null;
  }
  embedded() { return null; }
}

// Highlight — состояния лексера на начало строк и кэш токенов окна для одной
// пары (TextDoc, Syntax). Общий для всех видов одной модели.
//
// Инкрементальность: правка строк [L, L+old) → [L, L+new) помечает их
// грязными; старые состояния ниже остаются кандидатами. Пересчёт идёт от
// начала правки и на каждой строке сравнивает новое состояние со старым:
// совпало (и строка не грязная) — вся цепочка старых состояний до ближайшего
// грязного места верна, доверие прыгает туда. Разрыв цепочки (пересчёт
// остановился посреди старых — по бюджету или цели) тоже помечается грязным,
// чтобы прыжок его не перескочил. Буква в абзаце файла на 200 тыс. строк —
// один-два вызова лексера; открыли и закрыли фенс — пересчёт только между.
//
// Токены — кэш на окно (cap строк), состояния — на весь документ (их мало
// весят: у md почти всё null). ensure(line, budgetMs) — догнать состояния до
// строки, с бюджетом: возвращает false, если не успел (вид дорисует позже).

export class Highlight {
  constructor(doc, syntax, opts) {
    this.doc = doc;
    this.syntax = syntax || new Syntax();
    this.cap = (opts && opts.cap) || 4000;
    this.calls = 0;                 // вызовы лексера — для тестов и замеров
    this._reset();
    this._off = doc.onLines((e) => this._onLines(e));
  }

  setSyntax(s) { this.syntax = s || new Syntax(); this._reset(); }
  destroy() { if (this._off) { this._off(); this._off = null; } }

  // Состояние на начало строки i (догоняет при нужде, без бюджета).
  stateAt(i) { this.ensure(i); return this._st[i]; }

  ensure(line, budgetMs) {
    const target = Math.min(line, this.doc.lineCount);
    if (this._valid >= target) return true;
    const t0 = budgetMs != null ? performance.now() : 0;
    const syn = this.syntax, st = this._st;
    let n = 0;
    while (this._valid < target) {
      const i = this._valid;
      const r = syn.tokenizeLine(this.doc.line(i), st[i]);
      this.calls++;
      const next = i + 1;
      // Пройденные грязные куски — больше не грязные.
      while (this._dirty.length && this._dirty[0][1] <= next) this._dirty.shift();
      const old = next <= this._front ? st[next] : undefined;
      if (old !== undefined && syn.equalState(r.state, old) && !this._isDirty(next)) {
        // Сошлось: цепочка старых состояний от next до ближайшего грязного
        // места посчитана последовательно по неизменным строкам — верна.
        const stop = this._dirty.length ? this._dirty[0][0] : this._front;
        this._valid = Math.max(next, Math.min(stop, this._front));
        continue;
      }
      if (old !== undefined) this._tok.delete(next);
      st[next] = r.state;
      this._valid = next;
      if (next > this._front) this._front = next;
      if (budgetMs != null && (++n & 255) === 0 && performance.now() - t0 > budgetMs) break;
    }
    // Остановились посреди старых состояний: следующее за valid посчитано НЕ
    // от нынешнего st[valid] — это разрыв цепочки, помечаем его грязным.
    if (this._valid < this._front) this._markDirty(this._valid, this._valid + 1);
    return this._valid >= target;
  }

  // Токены строки: {tokens, line}. Кэш LRU на cap строк.
  lineTokens(i) {
    const hit = this._tok.get(i);
    if (hit) { this._tok.delete(i); this._tok.set(i, hit); return hit; }
    this.ensure(i);
    const r = this.syntax.tokenizeLine(this.doc.line(i), this._st[i]);
    this.calls++;
    const v = {tokens: r.tokens, line: r.line || null};
    this._tok.set(i, v);
    if (this._tok.size > this.cap) this._tok.delete(this._tok.keys().next().value);
    return v;
  }

  // Складка, начинающаяся на строке i: {from, to} (строки включительно) | null.
  foldRange(i) {
    const syn = this.syntax, doc = this.doc;
    const f = syn.foldStart(doc.line(i), this.stateAt(i));
    if (!f) return null;
    const n = doc.lineCount;
    if (f.kind === 'section') {
      let j = i + 1;
      for (; j < n; j++) {
        const g = syn.foldStart(doc.line(j), this.stateAt(j));
        if (g && g.kind === 'section' && g.level <= f.level) break;
      }
      // Хвостовые пустые строки — не часть раздела.
      let end = j - 1;
      while (end > i && !doc.line(end).trim()) end--;
      return end > i ? {from: i, to: end} : null;
    }
    for (let j = i + 1; j < n; j++) {
      if (syn.isTop(this.stateAt(j + 1))) return j > i ? {from: i, to: j} : null;
    }
    return n - 1 > i ? {from: i, to: n - 1} : null;
  }

  _reset() {
    this._st = [this.syntax.initialState()];
    this._st.length = this.doc.lineCount + 1;
    this._valid = 0;              // st[0..valid] верны
    this._front = 0;              // st[0..front] определены (выше valid — старые кандидаты)
    this._dirty = [];             // [[from, to)] строки, чей выход не согласован со входом
    this._tok = new Map();
  }

  _isDirty(i) {
    for (const [f, t] of this._dirty) { if (i < f) return false; if (i < t) return true; }
    return false;
  }

  _markDirty(f, t) {
    const out = [];
    let placed = false;
    for (const r of this._dirty) {
      if (r[1] < f) { out.push(r); continue; }
      if (r[0] > t) { if (!placed) { out.push([f, t]); placed = true; } out.push(r); continue; }
      f = Math.min(f, r[0]); t = Math.max(t, r[1]);
    }
    if (!placed) out.push([f, t]);
    this._dirty = out;
  }

  // Правка строк [L, L+r) → [L, L+a): состояния внутри куска — пустые,
  // ниже — сдвинутые кандидаты; строки куска грязные.
  _onLines(e) {
    if (e.reset) { this._reset(); return; }
    const {fromLine: L, oldCount: r, newCount: a} = e;
    const st = this._st;
    const fill = new Array(Math.max(0, a - 1));
    if (fill.length < 50000 && r - 1 < 50000) st.splice(L + 1, r - 1, ...fill);
    else this._st = st.slice(0, L + 1).concat(fill, st.slice(L + r));
    const d = a - r;
    const shifted = [];
    for (const [f, t] of this._dirty) {
      if (t <= L) shifted.push([f, t]);
      else if (f >= L + r) shifted.push([f + d, t + d]);
      else shifted.push([Math.min(f, L), Math.max(L + a, t + d)]);
    }
    this._dirty = shifted;
    this._markDirty(L, L + a);
    if (this._front >= L + r) this._front += d;
    else if (this._front > L) this._front = L;
    if (this._valid > L) this._valid = L;
    if (this._tok.size) {
      const keep = new Map();
      for (const [k, v] of this._tok) if (k < L) keep.set(k, v);
      this._tok = keep;
    }
  }
}
