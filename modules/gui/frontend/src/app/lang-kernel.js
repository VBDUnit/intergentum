// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЯЗЫК ИНТЕРФЕЙСА И ЯЗЫК ЯДРА.

   Откуда что:
   - язык ядра — глобальная переменная мира `kernel_language` → Lang.setBackend (по умолчанию интерфейс следует ему);
   - языки ядра и «язык ядра после перезапуска» — уведомления модуля gui hello (при подключении) и system (после смены
     языка и настроек ядра): kernel_language, languages, language_next; у макета — его состояние в кадре
     (kernel_languages, kernel_language_next).

   Пользователь выбрал язык X в переключателе → интерфейс сразу на X (Lang.choose), и если ядро X умеет, а на следующий
   старт у него записан другой — бекенду уходит просьба change_language(X). «Как у бекенда» просьбу не шлёт.

   state() — что показать у переключателя (значок (i)): null — языки совпадают; иначе { kind, params } для текста
   kernelLang.<kind>. Состояние меняется от кадров, от ответа на просьбу и от смены языка интерфейса — watch(fn). */

import { Lang, AUTO, T, format } from '../core/lang/index.js';
import { INTENT, STATUS } from '../link/commands.js';
import { kernelLangTexts as K } from './texts.js';

export function createLangKernel(mirror, commands) {
  let next = null;            // настройка ядра на следующий старт: 'ru' | 'en' | 'auto' | null (неизвестно)
  let kernelLangs = null;     // языки ядра | null (неизвестно)
  let request = null;         // { lang, status: 'pending' | 'refused', reason, text } — последняя просьба
  const watchers = new Set();
  const notify = () => { for (const fn of [...watchers]) fn(); };

  const offs = [
    mirror.watchGlobal('kernel_language', (v) => Lang.setBackend(v)),
    mirror.watchModule('gui', (s) => {
      next = s && typeof s.kernel_language_next === 'string' ? s.kernel_language_next : null;
      kernelLangs = s && Array.isArray(s.kernel_languages) ? s.kernel_languages : null;
      if (request && request.status === 'pending' && next === request.lang) request = null;   // кадр подтвердил
      notify();
    }),
    mirror.listen('notice', ({ kind, value }) => {
      if ((kind !== 'hello' && kind !== 'system') || !value) return;
      if (typeof value.kernel_language === 'string') Lang.setBackend(value.kernel_language);
      kernelLangs = Array.isArray(value.languages) ? value.languages : kernelLangs;
      next = typeof value.language_next === 'string' ? value.language_next : null;
      if (request && request.status === 'pending' && next === request.lang) request = null;
      notify();
    }),
    Lang.watch(notify),
  ];

  const supports = (code) => !kernelLangs || kernelLangs.includes(code);

  // Причина отказа — ссылка на надпись по коду; незнакомый код — текст бекенда или сам код.
  function reasonText(r) {
    const key = 'reason.' + r.reason;
    if (r.reason && K[key]) return T(K[key]);
    return T(K['reason.other'], { text: r.text || r.reason || '?' });
  }

  async function ask(code) {
    if (code === AUTO || !Lang.has(code) || !supports(code) || next === code) { request = null; notify(); return; }
    request = { lang: code, status: 'pending' };
    notify();
    const r = await commands.send(INTENT.CHANGE_LANGUAGE, { language: code });
    if (!request || request.lang !== code) return;              // уже попросили другое
    if (r.status === STATUS.DONE) request = next === code ? null : { lang: code, status: 'pending' };   // ждём кадр
    else request = { lang: code, status: 'refused', reason: reasonText(r) };
    notify();
  }

  return {
    /* Выбор пользователя в переключателе: язык интерфейса сразу, ядру — просьба. */
    choose(code) { Lang.choose(code); ask(code); },
    /* Что показать у переключателя: null или { key, params } — надпись значка. */
    state() {
      const ui = Lang.current(), kernel = Lang.backend();
      if (!kernel || ui === kernel) return null;
      const params = { kernel: format.languageName(kernel), ui: format.languageName(ui) };
      if (!supports(ui)) return { key: K.unsupported, params };
      if (next === ui) return { key: K.next, params };
      if (request && request.lang === ui && request.status === 'pending') return { key: K.pending, params };
      // причина — ссылка на текст: переводится вместе с надписью значка
      if (request && request.lang === ui && request.status === 'refused') return { key: K.refused, params: { ...params, reason: request.reason } };
      return { key: K.other, params };
    },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    destroy() { for (const off of offs) off(); watchers.clear(); },
  };
}
