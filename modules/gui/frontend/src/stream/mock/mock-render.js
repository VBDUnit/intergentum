// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ ШАБЛОННОГО РЕНДЕРА ЯДРА — малая часть `kernel_try_render_text_non_atomic` (канон 040 §6), сколько нужно стенду:

   - вариативность `{a|b|c}`: вложенность, веса `{3::часто|1::редко}`; группа без `|` на своём уровне — обычный текст;
   - `{{#iif global.имя` + дерево TOML с одним утверждением `str.value_in` (`values`, `case_sensitive`) `}}…{{else}}…{{/iif}}`;
   - `{{global.имя}}` — подстановка.

   Всё прочее ядро умеет, макет — нет: встретил — ошибка (как у ядра на битом шаблоне). Настоящий рендер — ядро;
   этот файл живёт только в стенде. */

import { parse as parseToml } from '../../files/settings/toml-cst.js';

export class MockRenderError extends Error {}

// {{#iif …}}…{{else}}…{{/iif}} → ветка; {{global.x}} → значение
function renderData(src, globals) {
  let out = '', i = 0;
  while (i < src.length) {
    const at = src.indexOf('{{', i);
    if (at < 0) { out += src.slice(i); break; }
    out += src.slice(i, at);
    if (src.startsWith('{{#iif', at)) {
      const head = src.indexOf('}}', at);
      if (head < 0) throw new MockRenderError('тег {{#iif}} не закрыт');
      const nl = src.indexOf('\n', at);
      if (nl < 0 || nl > head) throw new MockRenderError('у {{#iif}} нет дерева утверждений');
      const path = src.slice(at + 6, nl).trim();
      const tree = parseToml(src.slice(nl + 1, head));
      if (!tree.ok) throw new MockRenderError('дерево {{#iif}}: ' + (tree.error && tree.error.message || 'битый TOML'));
      const { body, other, end } = blocks(src, head + 2);
      out += renderData(check(tree.data, valueOf(path, globals)) ? body : other, globals);
      i = end;
      continue;
    }
    const close = src.indexOf('}}', at);
    if (close < 0) throw new MockRenderError('тег {{ не закрыт');
    const v = valueOf(src.slice(at + 2, close).trim(), globals);
    out += v == null ? src.slice(at, close + 2) : String(v);
    i = close + 2;
  }
  return out;
}

// тело и ветка else блока iif, начиная с from (с учётом вложенных iif)
function blocks(src, from) {
  let depth = 0, i = from, elseAt = -1;
  while (i < src.length) {
    const at = src.indexOf('{{', i);
    if (at < 0) break;
    if (src.startsWith('{{#iif', at)) depth++;
    else if (src.startsWith('{{/iif}}', at)) {
      if (depth === 0) {
        return elseAt < 0 ? { body: src.slice(from, at), other: '', end: at + 8 }
          : { body: src.slice(from, elseAt), other: src.slice(elseAt + 8, at), end: at + 8 };
      }
      depth--;
    } else if (src.startsWith('{{else}}', at) && depth === 0 && elseAt < 0) elseAt = at;
    i = at + 2;
  }
  throw new MockRenderError('блок {{#iif}} не закрыт');
}

function valueOf(path, globals) {
  if (!path.startsWith('global.')) throw new MockRenderError(`макет рендера знает только global.*: ${path}`);
  return globals[path.slice(7)];
}

function check(tree, value) {
  if (tree.assert !== 'str.value_in') throw new MockRenderError(`макет рендера знает только str.value_in: ${tree.assert}`);
  if (!Array.isArray(tree.values)) throw new MockRenderError('str.value_in: нет values');
  const cs = tree.case_sensitive === true;
  const fold = (x) => (cs ? String(x) : String(x).toLowerCase());
  return typeof value === 'string' && tree.values.some((x) => fold(x) === fold(value));
}

// {a|b|c} → один вариант (веса N::); группа без | — текст
function renderVariants(src, rnd) {
  let out = '', i = 0;
  while (i < src.length) {
    const ch = src[i];
    if (ch !== '{') { out += ch; i++; continue; }
    const { parts, end, open } = group(src, i);
    if (open) { out += ch; i++; continue; }                 // непарная { — текст
    if (parts.length < 2) { out += '{' + renderVariants(parts[0], rnd) + '}'; i = end; continue; }
    const weighted = parts.map((p) => { const m = /^(\d+(?:\.\d+)?)::/.exec(p); return m ? { w: Number(m[1]), t: p.slice(m[0].length) } : { w: 1, t: p }; });
    const total = weighted.reduce((s, x) => s + x.w, 0);
    let r = rnd() * total, pick = weighted[weighted.length - 1];
    for (const x of weighted) { if (x.w > 0 && (r -= x.w) < 0) { pick = x; break; } }
    out += renderVariants(pick.t, rnd);
    i = end;
  }
  return out;
}
// группа с позиции открывающей скобки: части верхнего уровня; непарная { — текст
function group(src, from) {
  const parts = []; let depth = 0, start = from + 1;
  for (let i = from + 1; i < src.length; i++) {
    const ch = src[i];
    if (ch === '{') depth++;
    else if (ch === '}') {
      if (depth === 0) { parts.push(src.slice(start, i)); return { parts, end: i + 1 }; }
      depth--;
    } else if (ch === '|' && depth === 0) { parts.push(src.slice(start, i)); start = i + 1; }
  }
  return { parts, end: src.length, open: true };
}

/* template → текст; globals — { kernel_language: 'ru', … }; rnd — () → [0, 1). Битый шаблон — MockRenderError. */
export function mockRender(template, globals, rnd = Math.random) {
  return renderVariants(renderData(String(template), globals || {}), rnd);
}
