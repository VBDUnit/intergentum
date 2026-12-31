// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ОКНО ПОКАЗЫВАЕТ МИР МОДУЛЯ — что видит человек и чего он не может (решение владельца 30.10; бекенд —
   server/windows.py, кадры — world/core.js).

   Модуль подменил мир окна своими кадрами (ключ world_view в ответе его вкладки). Что это за кадры, gui не знает:
   надпись и кнопку возврата задаёт модуль (banner, button — строка или банк языков); не задал — запасные тексты gui.
   - Плашка в полосе над графом, слева: надпись модуля, мигает; кнопка — команда world_view_leave (модулю —
     gui.world_view_ended с причиной user). Живой мир — плашки нет.
   - Действия, меняющие мир, на это время — отказ сразу, без бекенда: мир на экране не настоящий. Это команды-тулы
     (отправка, создание агента, связи, палитры, файлы диска, настройки) и правки активности (меню, вкладка настроек).
     Вкладки модулей работают: это пульт, а не мир. */

import { bindAction } from '../../vendor/controls/l1/input.js';
import { Registry } from '../core/registry.js';
import { Lang, t } from '../core/lang/index.js';
import { INTENT, NOTICE, TOOL_INTENTS } from '../stream/command/schema.js';
import { worldViewTexts as TT } from './texts.js';

const BLOCKED = new Set([...TOOL_INTENTS, INTENT.ACTIVITY_MENU_CLICK, INTENT.ACTIVITY_SETTINGS_SET, INTENT.STOP_GENERATION]);
const pick = (v) => (v == null ? '' : typeof v === 'string' ? v : v[Lang.current()] || v.en || Object.values(v)[0] || '');

export function createWorldView(mirror, commands) {
  let spec = null, requested = null;
  const watchers = new Set();
  // «живой мир» — пустое значение (null из 078 канал отдаёт и как {}): мир модуля — только с модулем
  const set = (v) => {
    spec = v && typeof v === 'object' && v.module ? v : null;
    document.documentElement.toggleAttribute('data-world-view', !!spec);
    for (const fn of watchers) fn(spec);
  };
  mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value) requested = value.world_view && value.world_view.module ? value.world_view : null;
    else if (kind === NOTICE.WORLD_VIEW) requested = value && value.module ? value : null;
  });
  mirror.worldView.watch((state) => {
    if (state.phase === 'idle') set(null);
    else if (state.phase === 'published' || state.phase === 'ready') set(state.shown);
  });
  commands.setGuard((intent) => ((requested || spec) && BLOCKED.has(intent) ? { reason: 'world_view', text: t(TT.blocked) } : null));

  return {
    get active() { return spec; },
    leave: () => commands.send(INTENT.WORLD_VIEW_LEAVE, { intent: mirror.worldView.begin() }),
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
  };
}

/* Плашка «окно показывает мир модуля» в полосе barKey (слева). Регистрировать до сборки раскладки. */
export function contributeWorldViewBanner(barKey, view, links) {
  Registry.contribute('bar:' + barKey + ':start', { id: 'world-view.banner', order: 1, render(host) {
    const box = document.createElement('span');
    box.className = 'world-view-banner';
    box.hidden = true;
    const text = document.createElement('span');
    text.className = 'world-view-banner__text';
    const status = document.createElement('span');
    status.setAttribute('role', 'status');
    const back = document.createElement('button');
    back.type = 'button';
    back.className = 'world-view-banner__back';
    const action = bindAction(back, async () => {
      back.disabled = true;
      action.cancelPresses('busy');
      try { await view.leave(); }
      finally { back.disabled = false; }
    }, () => !box.hidden && !back.disabled);
    box.append(text, status, back);
    host.appendChild(box);
    let current = null;
    const paint = () => {
      const s = view.active;
      // Публикация кадра приносит новый объект даже для той же ревизии.
      if (current?.module !== s?.module || current?.revision !== s?.revision) action.cancel('world');
      current = s;
      box.hidden = !s;
      if (!s) return;
      text.textContent = pick(s.banner) || t(TT.banner, { module: s.module });
      const key = links.archiveStatus;
      status.hidden = !key;
      status.textContent = key === 'partial' ? t(TT.linksPartial) : key === 'unavailable' ? t(TT.linksUnavailable) : '';
      back.textContent = pick(s.button) || t(TT.back);
      back.title = t(TT.backHint);
    };
    paint();
    const offLinks = links.watch((what) => { if (what === 'archive_status') paint(); });
    const offView = view.watch(paint), offLang = Lang.watch(paint);
    return { destroy() { offLinks(); offView(); offLang(); action.close(); } };
  } });
}
