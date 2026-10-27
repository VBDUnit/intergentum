// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// MdSyntax — markdown для Syntax (М-1). Словарь «без излишеств» (В-3): то,
// что понимает лента, плюс h4–h6, нумерованные и вложенные списки, ---,
// чекбоксы - [ ], зачёркнутый, картинки. Полного CommonMark нет сознательно.
//
// Состояние между строками — только фенс: null (верхний уровень) или
// {fence: '`'|'~', n, lang}. Остальное md построчно, поэтому перекраска
// после правки почти всегда сходится на следующей же строке.
//
// Виды токенов (класс 'syn-' + kind):
//   mark        служебные символы разметки: # > - 1. ** * ` ~~ [ ] ( ) |
//   heading     текст заголовка (уровень — классом строки h1…h6)
//   strong em strike code     инлайн
//   link        текст ссылки;  url — адрес;  image — alt картинки
//   fence       строка-ограждение ```;  lang — язык фенса;  hr — ---
//   task        [ ] / [x];  escape — \*;  table — | и строка-разделитель
// Классы строк: h1…h6, quote, fence-body, table.
// Метки инлайн-оформления несут of — что они открывают/закрывают ('strong',
// 'em', 'strike', 'code'): команды снимают оформление по ним, а не по соседству.
// Вложенное оформление — несколько видов через пробел ('strong em',
// 'heading link'): вид ставит класс 'syn-' + каждому.

import {Syntax} from '../l1/syntax.js';

const RE_FENCE_OPEN = /^( {0,3})(`{3,}|~{3,})[ \t]*([^\s`]*)?.*$/;
const RE_HEAD = /^( {0,3})(#{1,6})([ \t]+|$)/;
const RE_HR = /^ {0,3}([-*_])(?:[ \t]*\1){2,}[ \t]*$/;
const RE_QUOTE = /^( {0,3}>[ \t]?)+/;
const RE_LIST = /^([ \t]*)([-*+]|\d{1,9}[.)])([ \t]+|$)(\[[ xX]\](?:[ \t]|$))?/;
const RE_TDELIM = /^[ \t]*\|?[ \t]*:?-{1,}:?[ \t]*(\|[ \t]*:?-{1,}:?[ \t]*)+\|?[ \t]*$|^[ \t]*\|[ \t]*:?-{1,}:?[ \t]*\|?[ \t]*$/;

export class MdSyntax extends Syntax {
  get id() { return 'md'; }
  initialState() { return null; }
  isTop(s) { return s == null; }
  equalState(a, b) {
    if (a === b) return true;
    if (!a || !b) return false;
    return a.fence === b.fence && a.n === b.n && a.lang === b.lang;
  }

  tokenizeLine(text, state) {
    const t = [];
    if (state) {
      // Тело фенса: закрывается тем же символом, не короче.
      const m = /^ {0,3}(`+|~+)[ \t]*$/.exec(text);
      if (m && m[1][0] === state.fence && m[1].length >= state.n) {
        t.push({from: 0, to: text.length, kind: 'fence'});
        return {tokens: t, state: null, line: 'fence-body'};
      }
      if (text) t.push({from: 0, to: text.length, kind: 'code'});
      return {tokens: t, state, line: 'fence-body'};
    }
    const fo = RE_FENCE_OPEN.exec(text);
    if (fo && !(fo[2][0] === '`' && text.slice(fo[1].length + fo[2].length).indexOf('`') >= 0)) {
      const a = fo[1].length, b = a + fo[2].length;
      t.push({from: a, to: b, kind: 'fence'});
      const lang = fo[3] || '';
      if (lang) { const li = text.indexOf(lang, b); t.push({from: li, to: li + lang.length, kind: 'lang'}); }
      return {tokens: t, state: {fence: fo[2][0], n: fo[2].length, lang}, line: 'fence-body'};
    }
    if (RE_HR.test(text)) { t.push({from: 0, to: text.length, kind: 'hr'}); return {tokens: t, state: null}; }
    const h = RE_HEAD.exec(text);
    if (h) {
      const a = h[1].length, b = a + h[2].length;
      const start = b + h[3].length;
      t.push({from: a, to: start, kind: 'mark'});      // вместе с пробелом: префикс целиком
      // Закрывающие ### в конце — тоже разметка.
      const tail = /[ \t]+#+[ \t]*$/.exec(text.slice(start));
      const end = tail ? start + tail.index : text.length;
      this._inline(text, start, end, t, 'heading');
      if (tail) t.push({from: end, to: text.length, kind: 'mark'});
      return {tokens: t, state: null, line: 'h' + h[2].length};
    }
    let pos = 0, line = null;
    const q = RE_QUOTE.exec(text);
    if (q) { t.push({from: 0, to: q[0].length, kind: 'mark'}); pos = q[0].length; line = 'quote'; }
    const rest = text.slice(pos);
    const li = RE_LIST.exec(rest);
    if (li) {
      const a = pos + li[1].length, b = a + li[2].length;
      pos = b + li[3].length;
      t.push({from: a, to: pos, kind: 'mark'});
      if (li[4]) { const tk = li[4].trimEnd(); t.push({from: pos, to: pos + tk.length, kind: 'task'}); pos += li[4].length; }
    } else if (rest.indexOf('|') >= 0) {
      if (RE_TDELIM.test(rest)) { t.push({from: pos, to: text.length, kind: 'table'}); return {tokens: t, state: null, line: 'table'}; }
      if (/^[ \t]*\|/.test(rest) || /\|[ \t]*$/.test(rest)) {
        // Строка таблицы: | — разметка, ячейки — инлайн.
        let from = pos;
        for (let i = pos; i <= text.length; i++) {
          if (i === text.length || (text[i] === '|' && text[i - 1] !== '\\')) {
            if (i > from) this._inline(text, from, i, t, null);
            if (i < text.length) t.push({from: i, to: i + 1, kind: 'table'});
            from = i + 1;
          }
        }
        return {tokens: t, state: null, line: 'table'};
      }
    }
    this._inline(text, pos, text.length, t, null);
    return {tokens: t, state: null, line};
  }

  foldStart(text, state) {
    if (state) return null;
    const h = RE_HEAD.exec(text);
    if (h) return {kind: 'section', level: h[2].length};
    if (RE_FENCE_OPEN.test(text)) return {kind: 'block'};
    return null;
  }

  // Enter: продолжить цитату, список (номер +1, чекбокс пустой), отступ.
  // Пустой пункт — снять маркер (как в любом редакторе md).
  continueLine(text, state) {
    if (state) { const m = /^[ \t]*/.exec(text); return m[0] ? {insert: m[0]} : null; }
    const q = RE_QUOTE.exec(text);
    const qs = q ? q[0] : '';
    const rest = text.slice(qs.length);
    const li = RE_LIST.exec(rest);
    if (li) {
      const body = rest.slice(li[0].length);
      if (!body.trim()) return {clear: text.length - qs.length};
      let mk = li[2];
      const num = /^(\d+)([.)])$/.exec(mk);
      if (num) mk = (+num[1] + 1) + num[2];
      return {insert: qs + li[1] + mk + (li[3] || ' ') + (li[4] ? '[ ] ' : '')};
    }
    if (q) return rest.trim() ? {insert: qs} : {clear: text.length};
    const m = /^[ \t]*/.exec(text);
    return m[0] ? {insert: m[0]} : null;
  }

  // Инлайн: код, картинка/ссылка, жирный, курсив, зачёркнутый, экранирование.
  // base — вид текста вне разметки (heading) или null.
  _inline(s, from, to, out, base) {
    let i = from, plain = from;
    const flush = (end) => { if (base && end > plain) out.push({from: plain, to: end, kind: base}); };
    while (i < to) {
      const c = s[i];
      if (c === '\\' && i + 1 < to && /[!-/:-@[-`{-~]/.test(s[i + 1])) {
        flush(i); out.push({from: i, to: i + 2, kind: 'escape'}); i += 2; plain = i; continue;
      }
      if (c === '`') {
        let n = 1; while (s[i + n] === '`') n++;
        const fence = '`'.repeat(n);
        let j = s.indexOf(fence, i + n);
        while (j >= 0 && j < to && s[j + n] === '`') j = s.indexOf(fence, j + n + 1);
        if (j >= 0 && j + n <= to) {
          flush(i);
          out.push({from: i, to: i + n, kind: 'mark', of: 'code'}, {from: i + n, to: j, kind: 'code'}, {from: j, to: j + n, kind: 'mark', of: 'code'});
          i = j + n; plain = i; continue;
        }
        i += n; continue;
      }
      if (c === '[' || (c === '!' && s[i + 1] === '[')) {
        const img = c === '!';
        const lb = img ? i + 1 : i;
        const rb = this._close(s, lb + 1, to, '[', ']');
        if (rb > 0 && s[rb + 1] === '(') {
          const rp = this._close(s, rb + 2, to, '(', ')');
          if (rp > 0) {
            flush(i);
            out.push({from: i, to: lb + 1, kind: 'mark'});
            if (img) { if (rb > lb + 1) out.push({from: lb + 1, to: rb, kind: 'image'}); }
            else this._inline(s, lb + 1, rb, out, base ? base + ' link' : 'link');
            out.push({from: rb, to: rb + 2, kind: 'mark'});
            if (rp > rb + 2) out.push({from: rb + 2, to: rp, kind: 'url'});
            out.push({from: rp, to: rp + 1, kind: 'mark'});
            i = rp + 1; plain = i; continue;
          }
        }
      }
      if (c === '*' || c === '_' || c === '~') {
        let n = 1; while (s[i + n] === c && n < 3) n++;
        if (c === '~' && n < 2) { i++; continue; }
        // Открывающий — за ним не пробел; '_' внутри слова — не разметка.
        const after = s[i + n];
        const prev = i > from ? s[i - 1] : ' ';
        if (after && !/\s/.test(after) && !(c === '_' && /[\p{L}\p{N}]/u.test(prev))) {
          const k = c === '~' ? 2 : Math.min(n, 2);
          const mk = c.repeat(k);
          let j = i + k;
          for (;;) {
            j = s.indexOf(mk, j);
            if (j < 0 || j + k > to) { j = -1; break; }
            const before = s[j - 1];
            const nx = s[j + k];
            if (j > i + k && !/\s/.test(before) && !(c === '_' && nx && /[\p{L}\p{N}]/u.test(nx)) &&
                !(k === 1 && nx === c)) break;
            j += 1;
          }
          if (j > 0) {
            flush(i);
            const kind = c === '~' ? 'strike' : (k === 2 ? 'strong' : 'em');
            out.push({from: i, to: i + k, kind: 'mark', of: kind});
            this._inline(s, i + k, j, out, base ? base + ' ' + kind : kind);
            out.push({from: j, to: j + k, kind: 'mark', of: kind});
            i = j + k; plain = i; continue;
          }
        }
        i += n; continue;
      }
      i++;
    }
    flush(to);
  }

  _close(s, i, to, open, close) {
    let depth = 1;
    for (; i < to; i++) {
      const c = s[i];
      if (c === '\\') { i++; continue; }
      if (c === open) depth++;
      else if (c === close && --depth === 0) return i;
    }
    return -1;
  }
}
