// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КАРТИНКИ И ССЫЛКИ md В РЕДАКТОРЕ.

   Путь в md — относительно папки файла (или от корня рабочей папки, если начинается с «/»). Разрешаем по дереву
   файлов: родитель — по записи (files.entry), содержимое папки — fs_list (кеш на редактор). Байты картинки — fs_read
   кусками → Blob-URL (живут, пока жив редактор); больше IMAGE_MAX (8 МБ) — не грузим вовсе, вид показывает подпись. Внешние адреса картинок не грузим: агенты и файлы — внутри системы,
   ходить в сеть из браузера оператора по ссылке из файла не нужно.

   createMdAssets({ id, files, commands }) → { image(ref, signal) → Promise<{kind:'image', src} | null>,
   resolve(ref) → Promise<запись | null>, destroy() } */

import { INTENT } from '../link/commands.js';

const IMAGE_MAX = 8 * 1024 * 1024;
const READ_PART = 256 * 1024;
const ROOT_KINDS = new Set(['w', 'v']);
const EXTERNAL = /^[a-z][a-z0-9+.-]*:/i;

export function createMdAssets({ id, files, commands }) {
  const lists = new Map();           // id папки → Promise<Map имя → запись>
  const urls = [];
  let alive = true;

  function list(dirId) {
    let p = lists.get(dirId);
    if (!p) {
      p = commands.send(INTENT.FS_LIST, { id: dirId }).then((r) => {
        const m = new Map();
        if (r.status === 'done' && r.value) {
          files.learn(r.value.entries);       // вкладка файла, открытого по ссылке, знает его имя
          for (const e of r.value.entries) m.set(e[3], { id: e[0], parent: e[1], kind: e[2], name: e[3], size: e[4] });
        }
        return m;
      }, () => new Map());
      lists.set(dirId, p);
    }
    return p;
  }

  function rootOf(dirId) {
    let e = files.entry(dirId);
    while (e && !ROOT_KINDS.has(e.kind)) e = files.entry(e.parent);
    return e ? e.id : null;
  }

  async function resolve(ref) {
    if (!ref || EXTERNAL.test(ref)) return null;
    let path;
    try { path = decodeURI(ref.split('#')[0].split('?')[0]); } catch (e) { return null; }
    const me = files.entry(id);
    if (!me) return null;
    let dir = path.startsWith('/') ? rootOf(me.parent) : me.parent;
    const parts = path.split('/').filter((s) => s && s !== '.');
    let cur = null;
    for (let i = 0; i < parts.length; i++) {
      if (dir == null) return null;
      const s = parts[i];
      if (s === '..') { const d = files.entry(dir); dir = d && !ROOT_KINDS.has(d.kind) ? d.parent : null; continue; }
      const found = (await list(dir)).get(s);
      if (!found) return null;
      cur = found;
      dir = found.kind === 'f' || found.kind === 'l' ? null : found.id;
    }
    return cur;
  }

  // Картинка больше IMAGE_MAX не грузится вовсе (не обрезается — обрезанная картинка битая): вид покажет подпись.
  // Размер известен до чтения — из записи папки; первый ответ fs_read сверяет его ещё раз (файл мог вырасти).
  async function image(ref, signal) {
    const e = await resolve(ref);
    if (!alive || !e || e.kind !== 'f' || !(e.size <= IMAGE_MAX) || (signal && signal.aborted)) return null;
    const parts = [];
    let off = 0, size = Infinity, hint = null;
    while (off < size) {
      const r = await commands.send(INTENT.FS_READ, { id: e.id, offset: off, limit: READ_PART });
      if (!alive || (signal && signal.aborted) || r.status !== 'done' || !r.value) return null;
      size = r.value.size; hint = r.value.hint;
      if (size > IMAGE_MAX || !/^image\//.test(hint || '')) return null;
      if (!r.value.bytes.length) break;
      parts.push(r.value.bytes); off += r.value.bytes.length;
    }
    const src = URL.createObjectURL(new Blob(parts, { type: hint }));
    urls.push(src);
    // размер — по декодированной картинке: вид держит пропорцию до загрузки, а SVG без своих размеров не схлопывается
    const img = new Image();
    img.src = src;
    try { await img.decode(); } catch (e) { return { kind: 'image', src }; }
    return img.naturalWidth && img.naturalHeight ? { kind: 'image', src, w: img.naturalWidth, h: img.naturalHeight } : { kind: 'image', src };
  }

  return {
    image, resolve,
    destroy() { alive = false; for (const u of urls) URL.revokeObjectURL(u); urls.length = 0; lists.clear(); },
  };
}

// Заголовок md → якорь: как у GitHub (нижний регистр, пробелы → «-», без знаков препинания; буквы любых алфавитов).
export function slugOf(heading) {
  return heading.trim().toLowerCase().replace(/[^\p{L}\p{N}\s_-]/gu, '').replace(/\s+/g, '-');
}
export const isExternal = (href) => EXTERNAL.test(href || '');
