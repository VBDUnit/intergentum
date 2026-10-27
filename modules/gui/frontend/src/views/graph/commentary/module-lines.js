// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТЕЗИСЫ О СИСТЕМЕ — строки субтитров модулей (`.gui/subtitles/` модулей; арх gui, канон v26.103).

   Что сказать о системе, фронтенд не знает и не выдумывает: каждый модуль рассказывает о себе сам, общие тезисы о
   системе и ядре лежат у модуля gui. Модуль gui собирает строки и отдаёт командой about: у строки — текст на всех языках
   ({ ru, en }) и условие кадра when (список вариантов, вариант — признаки кадра, которые все должны быть в кадре; нет —
   строка уместна всегда). Комментатор (commentator.js) выбирает из них по признакам кадра.

   Спрашиваем один раз при подключении и заново, когда пришёл новый мир (переподключение, перезапуск системы): набор
   строк меняется только перезапуском. Язык окна сменили — не переспрашиваем: тексты уже на всех языках.

   createModuleLines({ mirror, commands }) → { list() → [{ id, module, text: { ru, en }, when: [[признак]] }], destroy() } */

import { INTENT } from '../../../link/commands.js';

const ALWAYS = Object.freeze([Object.freeze(['always'])]);

const okWhen = (w) => Array.isArray(w) && w.length > 0
  && w.every((v) => Array.isArray(v) && v.length > 0 && v.every((x) => typeof x === 'string'));

export function createModuleLines({ mirror, commands }) {
  let list = [], ask = 0;

  function load() {
    const my = ++ask;
    commands.send(INTENT.ABOUT, {}).then((r) => {
      if (my !== ask || r.status !== 'done' || !r.value || !Array.isArray(r.value.modules)) return;
      const out = [];
      for (const m of r.value.modules) {
        if (!m || !Array.isArray(m.lines)) continue;
        m.lines.forEach((line, k) => {
          if (!line || typeof line !== 'object') return;
          const text = {};
          for (const [lang, s] of Object.entries(line)) if (lang !== 'when' && typeof s === 'string' && s) text[lang] = s;
          if (!Object.keys(text).length) return;
          out.push(Object.freeze({ id: `${m.module}#${k}`, module: m.module, text: Object.freeze(text),
            when: okWhen(line.when) ? line.when : ALWAYS }));
        });
      }
      list = out;
    });
  }

  const off = mirror.watch((ch) => { if (ch.world) load(); });
  load();

  return {
    list: () => list,
    destroy() { off(); ask++; },
  };
}
