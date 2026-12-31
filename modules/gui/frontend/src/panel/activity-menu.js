// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МЕНЮ АКТИВНОСТИ — одно и то же у строки дерева, ноды графа и вкладки.

   openActivityMenu(id, x, y): свои пункты — «Открыть в панели», «Открыть и закрепить», «Показать в графе» (перелёт —
   шина 'open'), «Настройки»; ниже — пункты модулей (menuCatalog).

   Пункты модулей (владелец): меню открывается сразу, никого не ждёт. Пункты модулей видны сразу, но выключены (те, что
   модуль прислал в прошлый раз, если он их менял); модуль ответил — его пункты становятся такими, как он сказал.
   Не ответил — остаются выключенными. Ответ модуля — ContextMenu.update (Л-34): меню не закрывается, пункт под мышью
   и открытое подменю остаются. Подменю — ветками, «почему выключено» — подсказкой и второй строкой (note).

   Тема меню — как у страницы (source — корень документа с data-theme): в тёмной теме меню тёмное. Меню узелка
   (владелец, 13.10.2026): узелок растворился, пока его меню открыто, — меню закрывается само (только меню этой
   активности).

   Выделен текст в ленте под курсором — первым пунктом «Копировать» (с разделителем): правый щелчок по ноде графа
   браузерное меню не показывает (его гасит движок), а копировать выделенное из ленты нужно (владелец, 30.10). */

import { ContextMenu } from '../../vendor/controls/l4/contextmenu.js';
import { Bus } from '../core/bus.js';
import { t, Lang } from '../core/lang/index.js';
import { activityLook } from '../views/activity-look.js';
import { KIND } from '../world/world.js';
import { menuRows } from '../activity-menu/menu-catalog.js';
import { activityMenuTexts as M } from './texts.js';

export function createActivityMenu(panel, mirror, { openSettings = null, menuCatalog = null } = {}) {
  const opened = new Map(); // ключ указателя (null — DOM) → состояние пунктов этой активности
  mirror.watch(ch => {
    if (!opened.size) return;
    for (const [key, m] of opened) if (ch.gone.some(g => g.id === m.id)) ContextMenu.close(key);
  });
  if (menuCatalog) menuCatalog.watch(({ activity, module, answer }) => {
    for (const [key, m] of opened) if (m.id === activity) {
      m.answers.set(module, answer);
      ContextMenu.update(items(m), key);
    }
  });

  const errorNote = (e) => t(e === 'no_function' ? M.noFunction : e === 'timeout' ? M.timeout : M.failed);

  // Текст, выделенный в той ленте, над которой щёлкнули (x, y — экранные), или '' — копировать нечего
  function selectedTextAt(x, y) {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.rangeCount) return '';
    const at = document.elementFromPoint(x, y);
    const feed = at && at.closest ? at.closest('.fv') : null;
    const node = sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement);
    if (!feed || !node || !feed.contains(node)) return '';
    return String(sel);
  }
  // Копирование выделенного: как Ctrl+C (команда браузера по текущему выделению — с разметкой); браузер отказал —
  // запись текста в буфер.
  function copyText(text) {
    const done = document.execCommand('copy');
    if (!done && navigator.clipboard) navigator.clipboard.writeText(text).catch((e) => console.warn('[меню] буфер обмена не принял текст:', e && e.message));
  }

  // пункты меню m; пункты модулей — заново из каталога (модуль мог прислать другое дерево)
  function items(m) {
    const a = mirror.byId.get(m.id);
    const nature = mirror.A.kind[a] === KIND.TOOL ? 'tool' : 'agent';
    m.modules = menuCatalog ? menuCatalog.forActivity(m.id, nature, mirror.A.toolName[a]) : [];
    const own = [
      ...(m.copy ? [{ id: 'copy', label: t(M.copy), shortcut: 'Ctrl+C' }, { kind: 'divider' }] : []),
      { kind: 'header', label: activityLook(mirror.A, a).title },
      { id: 'open', label: t(M.open) },
      { id: 'pin', label: t(M.openPinned) },
      { kind: 'divider' },
      { id: 'fly', label: t(M.showInGraph) },
      ...(openSettings ? [{ kind: 'divider' }, { id: 'settings', label: t(M.settings) }] : []),
    ];
    // свои пункты → разделитель → группы модулей по order (разделители между группами — у модулей в файлах)
    const lang = Lang.current();
    const mods = m.modules.flatMap((g) => menuRows(g.module, g.items, m.answers.get(g.module) || null, lang, errorNote(m.answers.get(g.module)?.error)));
    while (mods.length && mods[0].kind === 'divider') mods.shift();
    return mods.length ? [...own, { kind: 'divider' }, ...mods] : own;
  }

  function onSelect(m, cmd) {
    const id = m.id;
    if (cmd === 'copy') copyText(m.copy);
    else if (cmd === 'open') panel.open('activity', id);
    else if (cmd === 'pin') panel.open('activity', id, { pin: true });
    else if (cmd === 'fly') Bus.emit('open', { kind: 'activity', id }, 'menu');
    else if (cmd === 'settings' && openSettings) openSettings(id);
    else if (menuCatalog && typeof cmd === 'string' && cmd.includes('/')) {
      const k = cmd.indexOf('/');
      menuCatalog.click(id, cmd.slice(0, k), cmd.slice(k + 1), Lang.current());
    }
  }

  return function openActivityMenu(id, x, y, pointerKey = null) {
    const a = mirror.byId.get(id);
    if (a === undefined) return;
    const m = { id, answers: new Map(), modules: [], copy: pointerKey == null ? selectedTextAt(x, y) : '' };
    opened.set(pointerKey, m);
    ContextMenu.open({
      x, y, pointerKey, source: document.documentElement, items: items(m),
      onDismiss() { if (opened.get(pointerKey) === m) opened.delete(pointerKey); },
      onSelect: (cmd) => onSelect(m, cmd),
    });
    // отказ целиком (вне зоны, активности нет) — пункты модулей так и остаются выключенными
    if (menuCatalog && m.modules.length) menuCatalog.askState(id, m.modules, Lang.current());
  };
}
