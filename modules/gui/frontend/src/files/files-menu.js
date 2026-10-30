// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МЕНЮ ЗАПИСИ ДЕРЕВА «ФАЙЛЫ И НАСТРОЙКИ» — правый щелчок по файлу или папке модуля файлов (у файлов настроек меню нет;
   решение владельца 30.10; бекенд — server/files_menu.py).

   Свои пункты gui:
   - «Копировать как путь» — путь, как его принимают тулы модуля файлов (рабочая папка — путь ОС, том — путь тома):
     команда fs_path. В буфер кладём тут же в обработчике щелчка (ClipboardItem с обещанием — браузер считает это
     действием человека, хотя путь приходит позже); нет такого буфера (старый браузер, http по сети) — скрытое поле и
     команда «копировать».
   - «Показать в проводнике» — команда fs_reveal: проводник открывает бекенд на своей машине. Пункт виден, только
     если бекенд сказал, что может (hello: files_reveal — окно на той же машине и рабочий стол есть), и запись —
     файл ОС (не том).
   Ниже — пункты модулей (`.gui/files_menu/`), как у меню активности: видны сразу, выключены до ответа модуля. */

import { ContextMenu } from '../../vendor/controls/l4/contextmenu.js';
import { t, Lang } from '../core/lang/index.js';
import { INTENT, NOTICE } from '../stream/command/schema.js';
import { createMenuCatalog, menuRows } from '../activity-menu/menu-catalog.js';
import { activityMenuTexts as M } from '../panel/texts.js';
import { filesTexts as FT } from '../views/files/texts.js';

const KIND_OF = { f: 'file', l: 'file', d: 'dir', w: 'workdir', v: 'disk' };
const FILE_SPEC = { groups: INTENT.FILES_MENU_GROUPS, state: INTENT.FILES_MENU_STATE, click: INTENT.FILES_MENU_CLICK,
  notice: NOTICE.FILES_MENU_STATE, changed: null, target: 'entry' };

// путь в буфер: обещание текста — внутри обработчика щелчка (действие человека не теряется), иначе — скрытое поле
function copyLater(textPromise) {
  if (navigator.clipboard && window.ClipboardItem && navigator.clipboard.write) {
    const blob = textPromise.then((text) => new Blob([text], { type: 'text/plain' }));
    return navigator.clipboard.write([new ClipboardItem({ 'text/plain': blob })]).catch(() => textPromise.then(copyByField));
  }
  return textPromise.then(copyByField);
}
function copyByField(text) {
  const field = document.createElement('textarea');
  field.value = text;
  field.setAttribute('readonly', '');
  field.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
  document.body.appendChild(field);
  field.select();
  const ok = document.execCommand('copy');
  field.remove();
  if (!ok) throw new Error('браузер не дал положить текст в буфер обмена');
}

export function createFilesMenu(mirror, commands, files) {
  const catalog = createMenuCatalog(mirror, commands, FILE_SPEC);
  let cur = null;        // { id, args, answers }
  let canReveal = false, system = '';
  mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value) canReveal = !!value.files_reveal;
  });
  catalog.watch(({ target, module, answer }) => {
    if (!cur || cur.id !== target) return;
    cur.answers.set(module, answer);
    if (ContextMenu.isOpen()) ContextMenu.update(items(cur));
  });
  const ua = navigator.userAgent || '';
  system = /Windows/.test(ua) ? 'win' : /Mac OS X|Macintosh/.test(ua) ? 'mac' : 'other';
  const errorNote = (e) => t(e === 'no_function' ? M.noFunction : e === 'timeout' ? M.timeout : M.failed);

  // запись дерева → аргументы команд (как у щелчков в дереве)
  function argsOf(e) {
    const names = [];
    let root = e;
    for (let x = e, guard = 0; x && guard < 256; x = x.parent ? files.entry(x.parent) : null, guard++) { names.unshift(x.name); root = x; }
    return { id: e.id, kind: e.kind, name: e.name, sealed: !!e.sealed, cut: ((e.flags | 0) & 4) !== 0, names, onDisk: root.kind === 'v' };
  }

  function items(m) {
    const own = [{ id: 'copy-path', label: t(FT.copyPath) }];
    if (canReveal && !m.onDisk) own.push({ id: 'reveal', label: t(system === 'win' ? FT.revealWin : system === 'mac' ? FT.revealMac : FT.reveal) });
    m.modules = catalog.forActivity(m.id, KIND_OF[m.entry.kind] || 'file', null);
    const lang = Lang.current();
    const mods = m.modules.flatMap((g) => menuRows(g.module, g.items, m.answers.get(g.module) || null, lang, errorNote(m.answers.get(g.module)?.error)));
    while (mods.length && mods[0].kind === 'divider') mods.shift();
    return mods.length ? [...own, { kind: 'divider' }, ...mods] : own;
  }

  function onSelect(m, cmd) {
    if (cmd === 'copy-path') {
      const text = commands.send(INTENT.FS_PATH, { id: m.id }).then((r) => {
        if (r.status !== 'done' || !r.value || typeof r.value.path !== 'string') throw new Error(r.text || r.reason || 'нет пути');
        return r.value.path;
      });
      copyLater(text).catch((e) => console.warn('[файлы] путь не скопирован:', e && e.message));
    } else if (cmd === 'reveal') {
      commands.send(INTENT.FS_REVEAL, { id: m.id }).then((r) => {
        if (r.status !== 'done') console.warn('[файлы] проводник не открылся:', r.text || r.reason);
      });
    } else if (typeof cmd === 'string' && cmd.includes('/')) {
      const k = cmd.indexOf('/');
      catalog.click(m.args, cmd.slice(0, k), cmd.slice(k + 1), Lang.current());
    }
  }

  return function openFilesMenu(id, x, y) {
    const entry = typeof id === 'number' ? files.entry(id) : null;
    if (!entry || !files.live) return false;
    const { onDisk, ...args } = argsOf(entry);
    const m = { id, entry, args, onDisk, answers: new Map(), modules: [] };
    cur = m;
    ContextMenu.open({
      x, y, source: document.documentElement, items: items(m),
      onDismiss() { if (cur === m) cur = null; },
      onSelect: (cmd) => onSelect(m, cmd),
    });
    if (m.modules.length) catalog.askState(m.args, m.modules, Lang.current());
    return true;
  };
}
