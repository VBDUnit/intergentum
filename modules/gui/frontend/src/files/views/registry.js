// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕЕСТР ВИДОВ ФАЙЛА — какой вид открыть для файла.

   Описание файла — по осям:
     kind — вид записи дерева ('f' файл, 'l' ссылка); name, ext; root — вид корня ('w' рабочая папка, 'v' виртуальный
     диск, 's' настройки), path — путь от корня; role — что это за файл для системы (ставит бекенд: { kind:
     'settings', … }); text — текст или нет (после fs_read_text); mime — тип содержимого (hint из fs_read);
     viewer — есть ли у этого типа просмотрщик модуля (реестр просмотрщиков, viewers/module-viewers.js; после fs_read).

   Вид объявляет условие по осям (или список условий — подходит любое) — декларативно, без функций-угадаек:
     registerView({ id, title, match: { role, kind, root, path, ext, mime, text } | [ … ], needs: 'text' | 'bytes' |
       'none' | 'settings' (копия настроек — тул read_settings), fallback, priority, covers: [id вида, которого этот заменяет в «Открыть как…»], create(ctx) })
   Выигрывает самое конкретное условие: вес — сумма весов его полей (WEIGHT), при равенстве — priority.

   Выбор в два шага (text и mime известны только после чтения):
     plan(desc) → 'text' | 'bytes' | 'none' | 'settings' — что читать первым;
     choose(desc) → { view, list } — вид и все подходящие («Открыть как…»).
   Неизвестная ось: text — «может быть» (текст всегда можно попробовать прочитать), mime — «нет» (тип узнаём только
   байтами, а текстовым файлам байты не читаем).

   «Открыть как…» помнится в браузере по выигравшему правилу (вид + номер его условия): md открыли текстом — все md так.
*/
import { loadValue, saveValue } from '../../core/local-store.js';

const VIEWS = [];
// viewer тяжелее mime: просмотрщик модуля своего типа главнее встроенного вида по маске (картинки — у модуля картинок)
const WEIGHT = { kind: 32, role: 16, path: 8, viewer: 6, mime: 4, ext: 4, root: 2, text: 1 };
const MEMO_KEY = 'intergentum.files.view_as';

export function registerView(view) {
  const i = VIEWS.findIndex((v) => v.id === view.id);
  const conds = Array.isArray(view.match) ? view.match : [view.match || {}];
  const v = { needs: 'text', priority: 0, fallback: false, ...view, conds };
  if (i >= 0) VIEWS[i] = v; else VIEWS.push(v);
}
export const viewById = (id) => VIEWS.find((v) => v.id === id) || null;

const globRe = new Map();
function glob(p) {
  let re = globRe.get(p);
  if (!re) {
    const s = p.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*\*\/?/g, '\u0000').replace(/\*/g, '[^/]*').replace(/\?/g, '[^/]').replace(/\u0000/g, '(?:.*/)?');
    re = new RegExp('^' + s + '$', 'i');
    globRe.set(p, re);
  }
  return re;
}

// одно поле условия: true | false | null (ось ещё неизвестна)
function test(key, want, d) {
  switch (key) {
    case 'kind': return d.kind === want;
    case 'role': return !!d.role && d.role.kind === want;
    case 'root': return d.root === want;
    case 'path': return d.path != null && glob(want).test(d.path);
    case 'ext': return (Array.isArray(want) ? want : [want]).includes(d.ext);
    case 'mime': return d.mime == null ? false : glob(want).test(d.mime);
    case 'text': return d.text == null ? null : d.text === want;
    case 'viewer': return d.viewer == null ? false : d.viewer === want;
    default: return false;
  }
}

// условие → { ok: 'yes' | 'maybe' | 'no', weight }
function evalCond(c, d) {
  let ok = 'yes', weight = 0;
  for (const k of Object.keys(c)) {
    const r = test(k, c[k], d);
    if (r === false) return { ok: 'no', weight: 0 };
    if (r === null) ok = 'maybe';
    weight += WEIGHT[k] || 0;
  }
  return { ok, weight };
}

// вид → лучшее его условие
function evalView(v, d) {
  let best = { ok: 'no', weight: -1, cond: -1 };
  v.conds.forEach((c, i) => {
    const r = evalCond(c, d);
    if (r.ok === 'no') return;
    const better = r.weight > best.weight || (r.weight === best.weight && r.ok === 'yes' && best.ok === 'maybe');
    if (best.ok === 'no' || better) best = { ...r, cond: i };
  });
  return best;
}

function ranked(d) {
  const out = [];
  for (const v of VIEWS) {
    const r = evalView(v, d);
    if (r.ok !== 'no') out.push({ view: v, ...r });
  }
  out.sort((a, b) => b.weight - a.weight || b.view.priority - a.view.priority);
  return out;
}

// Что читать первым. Лучший вид, для которого уже всё известно, хочет байты (SVG → картинка по расширению) — байты.
// Иначе сначала текст: отказ not_text дешёвый, а дальше станут известны text и (по байтам) mime.
export function plan(d) {
  const r = ranked(d);
  if (!r.length) return 'bytes';
  const top = r[0];
  if (top.view.needs === 'none' && top.ok === 'yes') return 'none';
  if (top.view.needs === 'settings' && top.ok === 'yes') return 'settings';
  if (top.ok === 'yes' && top.view.needs === 'bytes') return 'bytes';
  return 'text';
}

const memoKey = (e) => e.view.id + '#' + e.cond;
function readMemo() { const v = loadValue(MEMO_KEY, null); return v && typeof v === 'object' && !Array.isArray(v) ? v : {}; }
function writeMemo(m) { saveValue(MEMO_KEY, m); }

// Вид по умолчанию — лучший из «да»; список «Открыть как…» — «да» и «может быть» (кроме запасных видов, если они не
// выиграли), без повторов. Память выбора человека перекрывает умолчание, если запомненный вид есть в списке.
export function choose(d, { memo = true } = {}) {
  const r = ranked(d);
  const yes = r.filter((e) => e.ok === 'yes');
  const win = yes[0] || r[0] || null;
  if (!win) return { view: null, list: [], rule: null, auto: null };
  let list = r.filter((e) => e === win || !e.view.fallback).map((e) => e.view);
  // вид, который заменяет другой (md со своей «Разметкой» заменяет «Текст»), убирает его из списка
  const covered = new Set(list.flatMap((v) => v.covers || []));
  list = list.filter((v) => v === win.view || !covered.has(v.id));
  const rule = memoKey(win);
  let view = win.view;
  if (memo) {
    const want = readMemo()[rule];
    const v = want && list.find((x) => x.id === want);
    if (v) view = v;
  }
  return { view, list, rule, auto: win.view };
}

// Запомнить выбор человека для правила (null — вернуть умолчание).
export function remember(rule, viewId) {
  if (!rule) return;
  const m = readMemo();
  if (viewId) m[rule] = viewId; else delete m[rule];
  writeMemo(m);
}

// Для отладки: почему для файла выбран такой вид.
export function explain(d) {
  return ranked(d).map((e) => ({ view: e.view.id, ok: e.ok, weight: e.weight, cond: e.view.conds[e.cond] }));
}

export function extOf(name) {
  const m = /\.([^./\\]{1,16})$/.exec(name || '');
  return m ? m[1].toLowerCase() : '';
}

// Описание файла по записи дерева: корень и путь — по цепочке родителей.
const ROOT_KINDS = new Set(['w', 'v', 's']);
export function describe(files, id, fallbackName = '') {
  const e = files.entry(id);
  const name = e ? e.name : fallbackName;
  const d = { id, kind: e ? e.kind : 'f', name, ext: extOf(name), root: null, path: null, role: (e && e.role) || null, text: undefined, mime: undefined };
  if (e) {
    const parts = [e.name];
    let p = files.entry(e.parent);
    let guard = 0;
    while (p && !ROOT_KINDS.has(p.kind) && guard++ < 256) { parts.unshift(p.name); p = files.entry(p.parent); }
    if (p && ROOT_KINDS.has(p.kind)) { d.root = p.kind; d.path = parts.join('/'); }
  }
  return d;
}
