// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МИР НА ПАУЗЕ — видно по окну (решение владельца 02.11: поставил паузу во вкладке модуля, скрыл вкладку — и по
   виду окна паузу не угадать).

   Флаг паузы — глобальная переменная ядра kernel_pause, едет в кадрах. Пока окно показывает живой мир (мир модуля со
   своей надписью — у плашки app/world-view.js, та полоса — его) и мир на паузе: в той же полосе над графом мигающий
   значок паузы, «Мир приостановлен» и кнопка «Возобновить работу» — команда world_resume (прямая ядерная, бекенд —
   server/world_pause.py). */

import { bindAction } from '../../vendor/controls/l1/input.js';
import { Registry } from '../core/registry.js';
import { Lang, t } from '../core/lang/index.js';
import { INTENT } from '../stream/command/schema.js';
import { worldPauseTexts as TT } from './texts.js';

export function createWorldPause(mirror, commands, worldView) {
  let paused = false;
  const watchers = new Set();
  const emit = () => { for (const fn of watchers) fn(); };
  mirror.watchGlobal('kernel_pause', (v) => { paused = v === true; emit(); });
  if (worldView) worldView.watch(emit);
  return {
    // показывать ли плашку: мир на паузе, а полоса не занята миром модуля
    get shown() { return paused && !(worldView && worldView.active); },
    resume: () => commands.send(INTENT.WORLD_RESUME, {}),
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
  };
}

/* Плашка «мир на паузе» в полосе barKey (слева, сразу за плашкой мира модуля). Регистрировать до сборки раскладки. */
export function contributeWorldPauseBanner(barKey, pause) {
  Registry.contribute('bar:' + barKey + ':start', { id: 'world-pause.banner', order: 2, render(host) {
    const box = document.createElement('span');
    box.className = 'world-pause-banner';
    box.hidden = true;
    const icon = document.createElement('span');
    icon.className = 'world-pause-banner__icon';
    const text = document.createElement('span');
    text.className = 'world-pause-banner__text';
    const resume = document.createElement('button');
    resume.type = 'button';
    resume.className = 'world-pause-banner__resume';
    const action = bindAction(resume, async () => {
      resume.disabled = true;
      action.cancelPresses('busy');
      try { await pause.resume(); }
      finally { resume.disabled = false; }
    }, () => !box.hidden && !resume.disabled);
    box.append(icon, text, resume);
    host.appendChild(box);
    const paint = () => {
      if (!pause.shown && !box.hidden) action.cancel('hide');
      box.hidden = !pause.shown;
      text.textContent = t(TT.banner);
      resume.textContent = t(TT.resume);
      resume.title = t(TT.resumeHint);
    };
    paint();
    const offPause = pause.watch(paint), offLang = Lang.watch(paint);
    return { destroy() { offPause(); offLang(); action.close(); } };
  } });
}
