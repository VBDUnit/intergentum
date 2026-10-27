// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЧТЕЦ СТИХОВ МАКЕТА — источник слов вместо бессмысленного текста (решение владельца 26.10.2026).

   createPoemReader(rnd, lang) → words(n): следующие n слов. Читает стихотворение подряд, с того места, где остановился;
   кончилось — берёт следующее (случайное, без повтора подряд). Так соседние сообщения ленты продолжают одно другое,
   а не рвут текст. Переносов строк нет: строки склеены пробелом (poems-data.js).
   Детерминирован: случайность — только из rnd вызывающего; при одном зерне — тот же текст. */

import { POEMS } from './poems-data.js';

const split = (list) => list.map((p) => p.text.split(' ').filter(Boolean));

const CACHE = new Map();
function poemsOf(lang) {
  const key = POEMS[lang] ? lang : 'ru';
  let words = CACHE.get(key);
  if (!words) { words = split(POEMS[key]); CACHE.set(key, words); }
  return words;
}

export function createPoemReader(rnd, lang) {
  const poems = poemsOf(lang);
  let poem = Math.floor(rnd() * poems.length), at = 0;
  function next() {
    if (at >= poems[poem].length) {
      const k = Math.floor(rnd() * (poems.length - 1));
      poem = k >= poem ? k + 1 : k;
      at = 0;
    }
    return poems[poem][at++];
  }
  return function words(n) {
    let s = '';
    for (let i = 0; i < n; i++) s += (i ? ' ' : '') + next();
    return s;
  };
}
