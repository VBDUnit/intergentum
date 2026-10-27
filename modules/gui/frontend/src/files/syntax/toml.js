// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОДСВЕТКА TOML — наследник Syntax либы (договор лексера — vendor/controls/l1/syntax.js): построчно, с состоянием на
   начало строки. Состояние — незакрытая многострочная строка (""" / ''') и глубина скобок [ { (многострочный массив:
   строка, начатая с «[», — не заголовок секции).

   Виды токенов (класс 'syn-' + вид, цвета — app.css):
     toml-table — заголовок секции [a.b] / [[a.b]]; toml-key — ключ (голый, в кавычках, через точки);
     toml-string, toml-number, toml-bool, toml-date — значения; toml-punct — = , [ ] { };
     toml-comment — комментарий; toml-markup — разметка настроек «#@ …».
   Складки: секция — до следующего заголовка. */

import { Syntax } from '../../../vendor/controls/l1/syntax.js';

const RE_DATE = /^\d{4}-\d{2}-\d{2}(?:[Tt ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[Zz]|[+-]\d{2}:\d{2})?)?$|^\d{2}:\d{2}:\d{2}(?:\.\d+)?$/;
const RE_NUM = /^[+-]?(?:0x[0-9a-fA-F_]+|0o[0-7_]+|0b[01_]+|inf|nan|\d[\d_]*(?:\.[\d_]+)?(?:[eE][+-]?\d+)?)$/;
const WORD = /[A-Za-z0-9_\-+.:]/;
const TOP = { ml: null, depth: 0 };

export class TomlSyntax extends Syntax {
  get id() { return 'toml'; }
  initialState() { return TOP; }
  equalState(a, b) { return a === b || (!!a && !!b && a.ml === b.ml && a.depth === b.depth); }
  isTop(s) { return !s || (!s.ml && !s.depth); }

  tokenizeLine(text, state) {
    const st = state || TOP;
    const t = [];
    let ml = st.ml, depth = st.depth, i = 0;
    const n = text.length;
    const push = (from, to, kind) => { if (to > from) t.push({ from, to, kind }); };

    // продолжение многострочной строки
    if (ml) {
      const end = text.indexOf(ml, 0);
      if (end < 0) { push(0, n, 'toml-string'); return { tokens: t, state: { ml, depth } }; }
      push(0, end + 3, 'toml-string'); i = end + 3; ml = null;
    }
    const firstNonWs = /^\s*/.exec(text)[0].length;
    // следующий непробельный символ после позиции
    const peek = (p) => { while (p < n && (text[p] === ' ' || text[p] === '\t')) p++; return text[p]; };

    while (i < n) {
      const c = text[i];
      if (c === ' ' || c === '\t') { i++; continue; }
      if (c === '#') { push(i, n, text[i + 1] === '@' ? 'toml-markup' : 'toml-comment'); break; }
      // заголовок секции — только первым на строке и вне скобок
      if (c === '[' && i === firstNonWs && depth === 0) {
        const dbl = text[i + 1] === '[';
        const close = text.indexOf(dbl ? ']]' : ']', i + (dbl ? 2 : 1));
        const end = close < 0 ? n : close + (dbl ? 2 : 1);
        push(i, end, 'toml-table'); i = end; continue;
      }
      if (c === '"' || c === "'") {
        const triple = text.startsWith(c.repeat(3), i);
        if (triple) {
          const end = text.indexOf(c.repeat(3), i + 3);
          if (end < 0) { push(i, n, 'toml-string'); ml = c.repeat(3); i = n; break; }
          push(i, end + 3, 'toml-string'); i = end + 3; continue;
        }
        let j = i + 1;
        while (j < n && text[j] !== c) { if (c === '"' && text[j] === '\\') j++; j++; }
        const end = Math.min(n, j + 1);
        const nx = peek(end);
        push(i, end, nx === '=' || nx === '.' ? 'toml-key' : 'toml-string');
        i = end; continue;
      }
      if (c === '=' || c === ',') { push(i, i + 1, 'toml-punct'); i++; continue; }
      if (c === '[' || c === '{') { depth++; push(i, i + 1, 'toml-punct'); i++; continue; }
      if (c === ']' || c === '}') { depth = Math.max(0, depth - 1); push(i, i + 1, 'toml-punct'); i++; continue; }
      if (WORD.test(c)) {
        let j = i;
        while (j < n && WORD.test(text[j])) j++;
        // дата со временем через пробел: 1979-05-27 07:32:00
        if (/^\d{4}-\d{2}-\d{2}$/.test(text.slice(i, j)) && text[j] === ' ' && /^\d{2}:\d{2}/.test(text.slice(j + 1, j + 6))) {
          j++; while (j < n && WORD.test(text[j])) j++;
        }
        const w = text.slice(i, j);
        const nx = peek(j);
        let kind = null;
        if (nx === '=') kind = 'toml-key';
        else if (w === 'true' || w === 'false') kind = 'toml-bool';
        else if (RE_DATE.test(w)) kind = 'toml-date';
        else if (RE_NUM.test(w)) kind = 'toml-number';
        else if (nx === '.' || /\./.test(w)) kind = 'toml-key';
        if (kind) push(i, j, kind);
        i = j; continue;
      }
      i++;
    }
    const next = !ml && !depth ? TOP : { ml, depth };
    return { tokens: t, state: next };
  }

  foldStart(text, state) {
    if (this.isTop(state) && /^\s*\[/.test(text)) return { kind: 'section', level: 1 };
    return null;
  }
}
