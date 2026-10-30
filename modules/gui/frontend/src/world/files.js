// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МОДЕЛЬ ДЕРЕВА ФАЙЛОВ (воркер) — иерархия из состояния модуля files в кадрах.

   Записи — в typed-лентах по слоту (id модуля, родитель, вид, размер, время, флаги, «ещё N»), имена — строками, дети
   папки — массивом слотов. I — модель заново, P — операции по порядку. Состояние модуля files в общий словарь
   состояний модулей не идёт: там копилась бы вся история P.

   Изменения копятся как «папки, чьё содержимое (или записи в нём) поменялось» — по id папки; главный поток получает
   содержимое только подписанных папок (core.js, buildFs). Корни — всегда.

   Запись в кадре: [id, родитель, вид, имя, размер, создан, изменён, флаги]; вид: 'd' 'f' 'l' 'w' 'v'.

   Описание папки (файл-описание в самой папке; читает его модуль файлов, gui только рисует — решение владельца
   30.10): флаг SEALED — папку не раскрывать, в дереве она как файл (модуль файлов её содержимое не сканирует); свой
   значок — `looks` у I ([[id, байты, тип]]) и операция P `('look', id, байты | null, тип | null)`. */

import { T } from '../stream/codec078/format.js';

const KINDS = 'dflwv';
export const FILE_KIND = Object.freeze({ DIR: 0, FILE: 1, LINK: 2, WORKDIR: 3, DISK: 4 });
// флаги записи (как у модуля файлов): скрытая, только чтение, имя обрезано, папка запечатана (не раскрывать)
export const FILE_FLAG = Object.freeze({ HIDDEN: 1, READONLY: 2, CUT: 4, SEALED: 8 });

export function createFiles() {
  const F = {
    cap: 0, top: 0, free: [],
    id: null, parent: null, kind: null, size: null, ctime: null, mtime: null, flags: null, more: null,
    name: [], kids: [],            // kids[slot] — массив слотов детей (у папок), иначе null
    bySid: new Map(),              // id модуля → слот
    looks: new Map(),              // id модуля → { icon: байты, type } — свой значок папки из её описания
    roots: [],                     // слоты корней по порядку
    budget: 0, used: 0, cut: false,   // cut — модуль сказал «это не всё» (бюджет)
    dirty: new Set(),              // id папок, у которых что-то поменялось внутри
    rootsDirty: false,
    reset: false,                  // был I: главному потоку — всё заново
    live: 0,
  };
  grow(F, 1024);
  return F;
}

function grow(F, cap) {
  const old = F.cap;
  const lane = (a, C) => { const n = new C(cap); if (a) n.set(a.subarray(0, old)); return n; };
  F.id = lane(F.id, Float64Array); F.parent = lane(F.parent, Int32Array); F.kind = lane(F.kind, Uint8Array);
  F.size = lane(F.size, Float64Array); F.ctime = lane(F.ctime, Float64Array); F.mtime = lane(F.mtime, Float64Array);
  F.flags = lane(F.flags, Uint8Array); F.more = lane(F.more, Uint32Array);
  F.name.length = cap; F.kids.length = cap;
  F.cap = cap;
}

const field = (v, key) => {
  if (!v || typeof v !== 'object') return undefined;
  if (v.t === T.DICT) { const i = v.keys.indexOf(key); return i < 0 ? undefined : v.values[i]; }
  return v[key];
};
const num = (x) => (typeof x === 'bigint' ? Number(x) : +x || 0);

function alloc(F) {
  let s = F.free.length ? F.free.pop() : F.top++;
  if (s >= F.cap) grow(F, F.cap * 2);
  F.live++;
  return s;
}

function parentSlot(F, pid) { const p = F.bySid.get(num(pid)); return p === undefined ? -1 : p; }
const touch = (F, slot) => { if (slot >= 0) F.dirty.add(F.id[slot]); else F.rootsDirty = true; };

function put(F, e) {
  const id = num(e[0]);
  if (F.bySid.has(id)) remove(F, F.bySid.get(id));        // повтор id — заменить (поток не должен так делать)
  const s = alloc(F);
  const k = KINDS.indexOf(e[2]);
  F.id[s] = id; F.kind[s] = k < 0 ? FILE_KIND.FILE : k; F.name[s] = String(e[3] ?? '');
  F.size[s] = num(e[4]); F.ctime[s] = num(e[5]); F.mtime[s] = num(e[6]); F.flags[s] = num(e[7]); F.more[s] = 0;
  F.kids[s] = F.kind[s] === FILE_KIND.FILE || F.kind[s] === FILE_KIND.LINK ? null : [];
  F.bySid.set(id, s);
  const p = parentSlot(F, e[1]);
  F.parent[s] = p;
  if (p >= 0 && F.kids[p]) F.kids[p].push(s);
  else if (F.kind[s] === FILE_KIND.WORKDIR || F.kind[s] === FILE_KIND.DISK || num(e[1]) === 0) F.roots.push(s);
  touch(F, p);
  if (F.kids[s]) F.dirty.add(id);
  return s;
}

function unlink(F, s) {
  const p = F.parent[s];
  if (p >= 0 && F.kids[p]) { const i = F.kids[p].indexOf(s); if (i >= 0) F.kids[p].splice(i, 1); }
  else { const i = F.roots.indexOf(s); if (i >= 0) { F.roots.splice(i, 1); F.rootsDirty = true; } }
  touch(F, p);
}

function remove(F, s) {
  unlink(F, s);
  (function free(x) {
    if (F.kids[x]) for (const c of F.kids[x]) free(c);
    F.bySid.delete(F.id[x]); F.dirty.delete(F.id[x]); F.looks.delete(F.id[x]);
    F.kids[x] = null; F.name[x] = null;
    F.free.push(x); F.live--;
  })(s);
}

/* I: модель заново. */
export function applyFilesI(F, v) {
  F.top = 0; F.free = []; F.live = 0; F.bySid.clear(); F.roots = []; F.dirty.clear(); F.looks.clear();
  F.budget = num(field(v, 'budget')); F.used = num(field(v, 'used')); F.cut = !!field(v, 'cut');
  for (const e of field(v, 'entries') || []) put(F, e);
  for (const [id, n] of field(v, 'more') || []) { const s = F.bySid.get(num(id)); if (s !== undefined) F.more[s] = num(n); }
  for (const l of field(v, 'looks') || []) setLook(F, l[0], l[1], l[2]);
  F.dirty.clear();
  F.reset = true; F.rootsDirty = true;
}

/* Состояние модуля files в кадре → дерево. Модуль кладёт дерево ключом `tree` своего словаря состояния (рядом —
   его диски; письмо сессии gui модулю файлов 27.10): I без `tree` — дерева нет (пусто), P без `tree` — дерево не
   менялось. */
export function applyFilesState(F, kind, state) {
  const tree = field(state, 'tree');
  if (kind === 'i') applyFilesI(F, tree === undefined || tree === null ? null : tree);
  else if (tree !== undefined && tree !== null) applyFilesP(F, tree);
}

/* P: операции по порядку. `('reset', тело I)` — учёт модуля разошёлся с цепочкой контекста: дерево заново. */
export function applyFilesP(F, v) {
  const u = field(v, 'used'); if (u !== undefined) F.used = num(u);
  const c = field(v, 'cut'); if (c !== undefined && !!c !== F.cut) { F.cut = !!c; F.rootsDirty = true; }
  for (const op of field(v, 'ops') || []) {
    switch (op[0]) {
      case '+': put(F, op[1]); break;
      case '~': {
        const s = F.bySid.get(num(op[1])); if (s === undefined) break;
        F.size[s] = num(op[2]); F.mtime[s] = num(op[3]); F.flags[s] = num(op[4]);
        touch(F, F.parent[s]);
        break;
      }
      case '>': {
        const s = F.bySid.get(num(op[1])); if (s === undefined) break;
        const p = parentSlot(F, op[2]);
        unlink(F, s);
        F.parent[s] = p; F.name[s] = String(op[3] ?? F.name[s]); F.flags[s] = num(op[4]);
        if (p >= 0 && F.kids[p]) F.kids[p].push(s);
        touch(F, p);
        break;
      }
      case '-': { const s = F.bySid.get(num(op[1])); if (s !== undefined) remove(F, s); break; }
      case 'n': {
        const s = F.bySid.get(num(op[1])); if (s === undefined) break;
        F.more[s] = num(op[2]);
        F.dirty.add(F.id[s]);
        break;
      }
      case 'look': setLook(F, op[1], op[2], op[3]); break;
      case 'reset': applyFilesI(F, op[1]); break;
      default: break;
    }
  }
}

// Свой значок записи (описание папки): байты SVG/PNG и тип; нет байтов — значок снят.
function setLook(F, id, icon, type) {
  id = num(id);
  if (icon && (icon instanceof Uint8Array) && (type === 'image/svg+xml' || type === 'image/png')) F.looks.set(id, { icon, type });
  else F.looks.delete(id);
  const s = F.bySid.get(id);
  if (s !== undefined) touch(F, F.parent[s]);
}

/* Запись слота — для главного потока: { id, parent (id | 0), kind, name, size, ctime, mtime, flags, more, dir, sealed,
   icon, icon_type }. dir — раскрывается ли (запечатанная папка — нет); icon — свой значок из описания папки или null. */
export function plainEntry(F, s) {
  const p = F.parent[s], sealed = (F.flags[s] & FILE_FLAG.SEALED) !== 0, look = F.looks.get(F.id[s]);
  return {
    id: F.id[s], parent: p >= 0 ? F.id[p] : 0, kind: KINDS[F.kind[s]], name: F.name[s], size: F.size[s],
    ctime: F.ctime[s], mtime: F.mtime[s], flags: F.flags[s], more: F.more[s], dir: !!F.kids[s] && !sealed, sealed,
    icon: look ? look.icon : null, icon_type: look ? look.type : null,
  };
}

/* Содержимое папки по id → { id, entries, more } | null (папки нет в дереве). */
export function dirListing(F, id) {
  const s = F.bySid.get(id);
  if (s === undefined || !F.kids[s]) return null;
  return { id, entries: F.kids[s].map((c) => plainEntry(F, c)), more: F.more[s] };
}

export function rootsListing(F) { return F.roots.map((s) => plainEntry(F, s)); }
