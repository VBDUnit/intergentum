// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПЕРЕКЛЮЧАТЕЛЬ ЯЗЫКА — в полосе кнопок над графом.

   - Кнопка с коротким названием текущего языка («Рус», «Eng»); по щелчку — меню библиотеки (ContextMenu):
     «Как у бекенда (язык ядра)» и список объявленных языков. Список строится из Lang.available() при каждом
     открытии — новый язык появляется в меню сам.
   - Значок (i) рядом — когда язык ядра не совпадает с языком интерфейса: что с ядром (перейдёт после перезапуска,
     просьба отправлена, не принята, язык не поддерживается). Текст — подсказкой библиотеки (Tooltip) при наведении
     и по щелчку; для чтения с экрана — aria-label привязкой.
   Выбор и просьбу ядру ведёт createLangKernel (lang-kernel.js). */

import { ContextMenu } from '../../vendor/controls/l4/contextmenu.js';
import { bindAction, pointerKey } from '../../vendor/controls/l1/input.js';
import { tip, untip } from './tips.js';
import { Tooltip } from '../../vendor/controls/l4/tooltip.js';
import { Registry } from '../core/registry.js';
import { Lang, AUTO, t, bindAttr } from '../core/lang/index.js';
import { iconButton } from './icon-button.js';
import { langTexts } from './texts.js';

export function contributeLangMenu(barKey, langKernel) {
  Registry.contribute('bar:' + barKey + ':end', { id: 'shell.lang', order: 30, render(host) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'shell-btn shell-btn--text';
    bindAttr(btn, ['aria-label'], langTexts['menu.title']); tip(btn, langTexts['menu.title']);
    // короткое название — из объявления языка (данные списка языков), не из словаря
    const syncName = () => { const l = Lang.info(Lang.current()); btn.textContent = l ? l.short : ''; };
    const action = bindAction(btn, e => {
      const r = btn.getBoundingClientRect();
      const backend = Lang.backend() && Lang.info(Lang.backend());
      const items = [
        { kind: 'header', label: t(langTexts['menu.title']) },
        { id: AUTO, label: backend ? t(langTexts.auto, { name: backend.name }) : t(langTexts['auto.unknown']), checked: Lang.choice() === AUTO },
        { kind: 'divider' },
        ...Lang.available().map((l) => ({ id: l.code, label: l.short, checked: Lang.choice() === l.code })),
      ];
      ContextMenu.open({ x: r.left, y: r.bottom + 4, source: btn, items, pointerKey: pointerKey(e),
        onSelect: (id) => langKernel.choose(id) });
    }, () => true);

    // значок (i): виден, пока языки расходятся; надпись — привязкой (переводится при смене языка сама)
    let note = null;
    const info = iconButton('src/icons/info.svg', '', e => {
      if (note) Tooltip.show(info, t(note.key, note.params), pointerKey(e));
    });
    info.classList.add('shell-btn--note');
    Tooltip.attach(info, '');
    // syncNote зовётся и на смену языка (langKernel.watch подписан на неё): текст подсказки — заново
    const syncNote = () => {
      note = langKernel.state();
      info.hidden = !note;
      if (note) { bindAttr(info, 'aria-label', note.key, note.params); Tooltip.update(info, t(note.key, note.params)); }
      else { info.cancelInput('hide'); Tooltip.hideFor(info); }
    };

    host.append(info, btn);
    syncName(); syncNote();
    const offs = [Lang.watch(syncName), langKernel.watch(syncNote)];
    return { destroy() {
      for (const off of offs) off();
      Tooltip.detach(info); info.destroy();
      action.close(); untip(btn);
    } };
  } });
}
