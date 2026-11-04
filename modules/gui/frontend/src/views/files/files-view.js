// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРЕДСТАВЛЕНИЕ «ФАЙЛЫ» — дерево рабочей папки и публичных дисков. TreeView либы, строки вида
   'file'; данные — files/files-state.js (слепок из кадров + живое уточнение).

   - Корни: рабочая папка (подпись — имя папки), публичный диск (имя тома), «Настройки» (шестерёнка, последним; файлы
     настроек ядра и модулей — подписью модуля, ядро первым, «после перезапуска», «нет доступа» — серым, не открывается). Папки сверху, по алфавиту (числа — по числу).
   - Шеврон или двойной щелчок по папке — раскрыть / свернуть. Щелчок по файлу — просмотр во вкладке правой панели
     (вид 'file'), двойной — закрепить. В слепке прошлого файлы не открываются.
   - Описание папки (модуль файлов, решение владельца 30.10): свой значок — из её описания; запечатанная папка не
     раскрывается и ведёт себя как файл, но своей вкладки у gui для неё нет — щелчок по ней значит только то, что
     скажет модуль, подписанный на щелчки.
   - Щелчки по записям модуля файлов (одиночный и двойной) — ещё и модулям, подписанным на щелчки в дереве
     (`.gui/files_tree.toml`, команда files_tree_click): модуль отвечает своим пультом (например, открывает свою
     вкладку). Своё действие gui от этого не меняется.
   - Служебные строки: «…» — ответ уточнения в пути; «ещё N — не в снапшоте» — у папки, урезанной бюджетом (в живом
     режиме уточнение их снимает); ошибка уточнения — строкой с причиной.
   - Дерево в снапшоте обрезано по бюджету или это слепок прошлого — подсказкой у заголовка «Файлы» (владелец,
     13.10.2026: без лишних надписей). Дерева в потоке нет вовсе — строкой под заголовком.

   Снимок дерева собирается, когда поменялись данные, не чаще REBUILD_MS и только пока дерево видно. */

import { TreeView } from '../../../vendor/controls/l4/tree.js';
import { Clock } from '../../core/clock.js';
import { bindText, t, format, Lang } from '../../core/lang/index.js';
import { filesTexts as FT } from './texts.js';
import { settingsTitle } from '../../files/settings-root.js';
import { INTENT } from '../../stream/command/schema.js';

const REBUILD_MS = 120;
const P_FILE = 'f:', P_MORE = 'more:', P_LOAD = 'load:', P_ERR = 'err:';

// Значок по расширению: значки либы (folder, code, config, doc, diff, image, file) — по категориям (app.css)
const EXT = {
  code: 'js ts mjs cjs jsx tsx py rs go c h cpp hpp java kt cs rb php sh ps1 lua swift',
  config: 'json yaml yml toml ini env cfg conf lock xml',
  doc: 'md txt rst adoc org pdf doc docx rtf license readme',
  image: 'png jpg jpeg gif webp svg bmp ico avif',
  diff: 'diff patch',
  table: 'csv tsv xlsx xls',
};
const EXT_OF = new Map();
for (const [k, v] of Object.entries(EXT)) for (const e of v.split(' ')) EXT_OF.set(e, k);
export function iconOf(e) {
  if (e.kind === 's') return 'settings';
  if (e.role && e.role.kind === 'settings') return e.access === false ? 'settings-locked' : 'settings-module';
  if (e.access === false) return 'locked';
  if (e.dir || e.sealed) return 'dir';
  const m = /\.([^.]{1,10})$/.exec(e.name);
  const x = m ? m[1].toLowerCase() : e.name.toLowerCase();
  return EXT_OF.get(x) || 'file';
}
const byName = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
// записи с готовым порядком (корень «Настройки»: ядро, потом модули по подписи) — как пришли
const sortEntries = (list) => list.slice().sort((a, b) => (a.order != null && b.order != null ? a.order - b.order
  : a.dir !== b.dir ? (a.dir ? -1 : 1) : byName.compare(a.name, b.name)));
const baseName = (p) => { const s = String(p).replace(/[\\/]+$/, ''); const i = Math.max(s.lastIndexOf('/'), s.lastIndexOf('\\')); return i >= 0 ? s.slice(i + 1) || s : s; };

// Свой значок записи: у файла настроек — иконка модуля из его .gui (без доступа — нет); у папки — из её описания.
// Как есть, без перекраски; нет — значок по виду (у настроек — серая шестерёнка маской).
// Картинка — ссылкой на объект в памяти браузера (не data-URL с base64); одна на содержимое, пока жива страница.
const iconUrls = new Map();
function ownIcon(e) {
  if (e.role && e.role.kind === 'settings' && e.access === false) return '';
  const data = e.icon, type = e.icon_type;
  if (!data || (type !== 'image/svg+xml' && type !== 'image/png')) return '';
  const key = e.id + '|' + type + '|' + (data.length || data.byteLength || 0);
  let url = iconUrls.get(key);
  if (!url) { url = URL.createObjectURL(new Blob([data], { type })); iconUrls.set(key, url); }
  return url;
}

export function createFilesView(params, ctx) {
  const files = ctx && ctx.files;
  let tree = null, offClock = null, offs = [], visible = false, dirty = true, last = 0, lastSig = null;
  let note = null, titleEl = null;

  function label(e) {
    if (e.kind === 'w') return baseName(e.name);
    if (e.kind === 'v') return `${e.name} (${format.bytes(e.size)})`;
    if (e.kind === 's') return t(FT.settingsRoot);
    if (e.ghost) return `${e.name} · ${t(FT.notInTree)}`;
    if (e.title) {
      const name = settingsTitle(e.title, e.name);
      return e.access === false ? `${name} — ${t(FT.noAccess)}` : e.pending ? `${name} · ${t(FT.pending)}` : name;
    }
    return e.name;
  }

  function buildItems() {
    const items = [];
    (function walk(list, level) {
      for (const e of sortEntries(list)) {
        const open = e.dir && files.isOpen(e.id);
        items.push({ id: P_FILE + e.id, kind: 'file', level,
          data: { label: label(e), ext: iconOf(e), iconUrl: ownIcon(e), hasChildren: e.dir, expanded: open } });
        if (!open) continue;
        const d = files.entriesOf(e.id);
        walk(d.entries, level + 1);
        if (d.loading && !d.entries.length) items.push({ id: P_LOAD + e.id, kind: 'file', level: level + 1, data: { label: t(FT.loading), ext: 'none' } });
        if (d.more) items.push({ id: P_MORE + e.id, kind: 'file', level: level + 1, data: { label: t(FT.more, { n: format.number(d.more) }), ext: 'none' } });
        if (d.error) items.push({ id: P_ERR + e.id, kind: 'file', level: level + 1, data: { label: t(FT.error, { reason: reasonText(d.error) }), ext: 'none' } });
      }
    })(files.roots, 0);
    return items;
  }

  function rebuild() {
    const items = buildItems();
    // значок тоже в подписи: свой значок папки может прийти позже строки (описание папки — следующим кадром)
    const sig = items.map((i) => i.id + '|' + i.data.label + '|' + (i.data.expanded ? 1 : 0) + '|' + i.data.ext + '|' + (i.data.iconUrl || '') + '|' + (i.data.hasChildren ? 1 : 0)).join('\n');
    if (sig !== lastSig) { lastSig = sig; tree.setItems(items, [], []); }
    syncNote();
  }

  function syncNote() {
    if (!note) return;
    const b = files.budget;
    const tip = !files.live ? (files.at ? t(FT.snapshot, { time: format.date(files.at, { dateStyle: 'short', timeStyle: 'medium' }) }) : t(FT.moduleWorld))
      : b.cut ? t(FT.cutNote, { used: format.bytes(b.used), budget: format.bytes(b.budget) }) : '';
    if (tip) titleEl.title = tip; else titleEl.removeAttribute('title');
    const text = files.roots.length ? '' : t(FT.empty);
    note.textContent = text;
    note.hidden = !text;
  }

  // id записи: число (модуль файлов) или строка (файлы настроек: «settings:<модуль>»)
  const idOf = (rowId) => {
    if (!rowId || !rowId.startsWith(P_FILE)) return null;
    const s = rowId.slice(P_FILE.length);
    return /^\d+$/.test(s) ? Number(s) : s;
  };

  // щелчок по записи модуля файлов — модулям, подписанным на щелчки (у записей настроек id — строка: не их дерево)
  // запись — что окно о ней знает: вид, имя, запечатана ли, имена от корня (пути окно не строит — его знает модуль файлов)
  const tellModules = (id, click) => {
    // и в слепке (мир модуля в окне): щелчок — пульт модулю, а не правка мира
    if (typeof id !== 'number' || !ctx.commands) return;
    const e = files.entry(id);
    if (!e) return;
    const names = [];
    for (let x = e, guard = 0; x && guard < 256; x = x.parent ? files.entry(x.parent) : null, guard++) names.unshift(x.name);
    ctx.commands.send(INTENT.FILES_TREE_CLICK, { id, click, kind: e.kind, name: e.name, sealed: !!e.sealed,
      cut: ((e.flags | 0) & 4) !== 0, names });
  };
  function select(sel) {
    const id = sel && sel.kind === 'row' ? idOf(sel.id) : null;
    if (id == null) return;
    const e = files.entry(id);
    if (!e) return;
    tellModules(id, 'click');
    if (e.dir || e.sealed || e.access === false || !files.live || !ctx.panel) return;
    ctx.panel.open('file', id);
  }
  function activate(kind, rowId) {
    const id = idOf(rowId);
    if (id == null) return;
    const e = files.entry(id);
    if (!e) return;
    tellModules(id, 'double');
    if (e.dir) files.toggle(id);
    else if (!e.sealed && e.access !== false && files.live && ctx.panel) ctx.panel.open('file', id, { pin: true });
  }

  const markDirty = () => { dirty = true; Clock.wake(); };

  return {
    mount(host) {
      host.classList.add('files-view');
      const head = document.createElement('div');
      head.className = 'placeholder__head activity-tree__head';
      const title = document.createElement('span');
      title.className = 'placeholder__title';
      bindText(title, FT.title);
      titleEl = title;
      head.appendChild(title);
      note = document.createElement('div');
      note.className = 'files-view__note';
      note.hidden = true;
      const body = document.createElement('div');
      body.className = 'activity-tree__body files-view__body';
      host.append(head, note, body);
      tree = new TreeView({
        host: body, items: [], rooms: [], guides: [],
        onSelect: select,
        onToggle: (rowId) => { const id = idOf(rowId); if (id != null) files.toggle(id); },
        onActivate: activate,
        // правый щелчок по записи модуля файлов — её меню (files/files-menu.js); у файлов настроек меню нет
        onContextMenu: ctx && ctx.filesMenu ? (kind, rowId, at) => { const id = idOf(rowId); if (typeof id === 'number') ctx.filesMenu(id, at.x, at.y); } : undefined,
      });
      offs.push(files.watch(markDirty), Lang.watch(() => { lastSig = null; markDirty(); }));
      offClock = Clock.add({
        name: 'files-tree', order: 21,
        tick(now) {
          if (!visible || !dirty || now - last < REBUILD_MS) return;
          dirty = false; last = now;
          rebuild();
        },
        nextDueMs(now) { return visible && dirty ? Math.max(0, REBUILD_MS - (now - last)) : Infinity; },
      });
    },
    onShow() { visible = true; tree.onShow(null, {}); lastSig = null; markDirty(); },
    onHide() { visible = false; if (tree) tree.onHide(); },
    unmount() {
      if (offClock) offClock();
      for (const off of offs) off();
      offs = [];
      if (tree) tree.destroy();
      tree = null;
    },
    get tree() { return tree; },
  };
}

export function reasonText(reason) {
  const key = FT['reason.' + reason];
  return key ? t(key) : t(FT['reason.other'], { text: String(reason) });
}
