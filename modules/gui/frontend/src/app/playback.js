// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ОКНО ПОКАЗЫВАЕТ ЗАПИСЬ — что видит человек и чего он не может (решение владельца 30.10; бекенд — server/windows.py,
   кадры — world/core.js).

   - Плашка в полосе над графом, слева: «Сейчас отображается: запись «название» · момент», мигает; кнопка «К живому
     миру» — команда playback_leave (модулю — gui.playback_ended с причиной user). Живой мир — плашки нет.
   - Действия, меняющие мир, на время записи — отказ сразу, без бекенда: мир на экране не настоящий. Это команды-тулы
     (отправка, создание агента, связи, палитры, файлы диска, настройки) и правки активности (меню, вкладка настроек).
     Вкладки модулей работают: это пульт, а не мир.
   - Окно закрывает страницу — команда bye (модулям, которых окно касалось, — gui.window_gone сразу): fetch с keepalive
     из главного потока (воркер к этому моменту уже гаснет), байты команды — тем же кодеком. */

import { Registry } from '../core/registry.js';
import { Lang, t } from '../core/lang/index.js';
import { INTENT, NOTICE, TOOL_INTENTS } from '../stream/command/schema.js';
import { encodeCommand } from '../stream/command/codec.js';
import { playbackTexts as TT } from './texts.js';

const BLOCKED = new Set([...TOOL_INTENTS, INTENT.ACTIVITY_MENU_CLICK, INTENT.ACTIVITY_SETTINGS_SET]);
const pick = (v) => (v == null ? '' : typeof v === 'string' ? v : v[Lang.current()] || v.en || Object.values(v)[0] || '');
const moment = (p) => (typeof p === 'number' || typeof p === 'string' ? String(p) : '');

export function createPlayback(mirror, commands) {
  let spec = null, session = null;
  const watchers = new Set();
  // «живой мир» — пустое значение (null из 078 канал отдаёт и как {}): запись — только с модулем
  const set = (v) => {
    spec = v && typeof v === 'object' && v.module ? v : null;
    document.documentElement.toggleAttribute('data-playback', !!spec);
    for (const fn of watchers) fn(spec);
  };
  mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value) { session = value.session || session; set(value.playback || null); }
    else if (kind === NOTICE.PLAYBACK) set(value || null);
  });
  commands.setGuard((intent) => (spec && BLOCKED.has(intent) ? { reason: 'playback', text: t(TT.blocked) } : null));

  // страница закрывается — «пока» бекенду сразу (иначе модули узнают об уходе окна только по сроку)
  window.addEventListener('pagehide', () => {
    const b = mirror.backendSource;
    if (!b || !session) return;
    try {
      fetch(`${b.origin}/api/command`, { method: 'POST', keepalive: true, cache: 'no-store',
        headers: { 'X-Token': b.token, 'X-Session': session, 'Content-Type': 'application/octet-stream' },
        body: encodeCommand({ requestId: 0, intent: INTENT.BYE, args: {} }) });
    } catch (e) { /* страница уже гаснет — сказать некому; бекенд узнает по сроку */ }
  });

  return {
    get active() { return spec; },
    leave: () => commands.send(INTENT.PLAYBACK_LEAVE, {}),
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
  };
}

/* Плашка «Сейчас отображается: запись» в полосе barKey (слева). Регистрировать до сборки раскладки. */
export function contributePlaybackBanner(barKey, playback) {
  Registry.contribute('bar:' + barKey + ':start', { id: 'playback.banner', order: 1, render(host) {
    const box = document.createElement('span');
    box.className = 'playback-banner';
    box.hidden = true;
    const text = document.createElement('span');
    text.className = 'playback-banner__text';
    const back = document.createElement('button');
    back.type = 'button';
    back.className = 'playback-banner__back';
    back.addEventListener('click', () => { back.disabled = true; playback.leave().finally(() => { back.disabled = false; }); });
    box.append(text, back);
    host.appendChild(box);
    const paint = () => {
      const s = playback.active;
      box.hidden = !s;
      if (!s) return;
      const title = pick(s.title), at = moment(s.position);
      text.textContent = t(TT.showing) + (title ? ` «${title}»` : '') + (at ? ` · ${at}` : '');
      back.textContent = t(TT.back);
      back.title = t(TT.backHint);
    };
    paint();
    playback.watch(paint);
    Lang.watch(paint);
  } });
}

