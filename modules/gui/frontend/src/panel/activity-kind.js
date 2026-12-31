// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД ПАНЕЛИ «АКТИВНОСТЬ» — чат активности в правой панели.

   Тот же компонент ленты, что в ноде графа (feed-view.js), — второе место показа той же ленты: модель одна, у места
   своё состояние (ключ `panel/<id активности>`: прокрутка, черновик). Поле ввода видно всегда (в ноде — по наведению).
   Потом сюда же — управление и свойства активности (этап 6).

   Завершившаяся активность (владелец, 13.10.2026): вкладка остаётся — это её история. Вместо поля ввода — «Агент b
   завершил работу в 21:55:12» (время — из справочника mirror/ended.js; неизвестно — без «в …»). Черновик, который был в
   поле, не пропадает — встаёт в ленту серым «(не отправлено…)». Узелок растворился — вкладка показывает последнюю
   копию ленты, пока её не закроют. Вкладка держит запись справочника (hold / release). */

import { activityTabNav } from './activity-tab.js';
import { createFeedView } from '../views/feed/feed-view.js';
import { activityLook } from '../views/activity-look.js';
import { INTENT } from '../link/commands.js';
import { t, Lang, format } from '../core/lang/index.js';
import { endedTexts as ET, panelTexts as PT } from './texts.js';
import { iconButton } from '../app/icon-button.js';
import { activitySettingsTexts as AST } from '../activity-settings/texts.js';


export function defineActivityKind(panel, { mirror, feeds, commands, ended, colors = null, openSettings = null }) {
  const send = commands ? (id, chunks) => commands.send(INTENT.SEND_MESSAGE, { activity: id, chunks }) : null;
  const edit = commands ? (id, args) => commands.send(INTENT.EDIT_MESSAGE, { activity: id, ...args }) : null;
  const remove = commands ? (id, args) => commands.send(INTENT.DELETE_MESSAGE, { activity: id, ...args }) : null;
  const stop = commands ? (id) => commands.send(INTENT.STOP_GENERATION, { activity: id }) : null;
  const titles = new Map();
  panel.defineKind('activity', {
    tabHint: PT.tabHint,
    ...activityTabNav(mirror),
    // подпись вкладки; узелок растворился — та, что была (titles — только у открытых вкладок, чистится в destroy)
    title(id) {
      const a = mirror.byId.get(id);
      if (a === undefined) return titles.get(id) || id;
      const v = activityLook(mirror.A, a).title; titles.set(id, v); return v;
    },
    nature(id) { return feeds.who(id).nature; },
    tone(id) { return colors ? colors.tone(id) : null; },
    create(id) {
      const el = document.createElement('div');
      el.className = 'panel-activity';
      // шапка чата: значок настроек активности
      let gear;
      if (openSettings) {
        const head = document.createElement('div');
        head.className = 'panel-activity__head';
        gear = head.appendChild(iconButton('src/icons/gear.svg', AST.open, () => openSettings(id), 'settings'));
        el.appendChild(head);
      }
      const view = createFeedView(feeds, { send, edit, remove, stop, inputMode: 'always' });
      el.appendChild(view.el);
      view.bind(id);
      if (ended) ended.hold(id);
      // вид и подпись запоминаем, пока активность в мире: после растворения узелка они нужны строке «завершил работу»
      let tool = false, name = id;
      function endedLine() {
        const us = ended ? ended.timeOf(id) : null;
        if (us == null) return t(tool ? ET.tool : ET.agent, { name });
        const time = format.moment(us / 1000, 'medium');
        return t(tool ? ET.toolAt : ET.agentAt, { name, time });
      }
      const unsent = (text) => t(tool ? ET.unsentTool : ET.unsentAgent, { text });
      function sync() {
        const a = mirror.byId.get(id);
        if (a !== undefined) { const w = feeds.who(id); tool = w.nature === 'tool'; name = w.name; }
        if (a !== undefined && mirror.alive(a)) view.setEnded(null);
        else view.setEnded(endedLine(), unsent);
      }
      sync();
      const offs = [
        mirror.watch((ch) => { if (ch.created.length || ch.died.length || ch.gone.length) sync(); }),
        Lang.watch(sync),
      ];
      if (colors) offs.push(colors.watch((ids) => { if (!ids || ids.includes(id)) panel.retone('activity', id); }));
      return {
        el,
        // файлы из ОС, брошенные на ноду, которая не может принять сама (file-drop.js), — в поле ввода вкладки
        attachFiles: (files) => view.attachFiles(files),
        onShow() { view.onShow(`panel/${id}`, { lod: 2 }); },
        onHide() { view.onHide(); },
        destroy() { gear?.destroy(); for (const off of offs) off(); view.destroy(); if (ended) ended.release(id); titles.delete(id); },
      };
    },
  });
}
