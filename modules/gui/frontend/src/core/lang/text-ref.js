// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ССЫЛКА НА ТЕКСТ — ключ как значение.

   Надписи, которые фронтенд передаёт дальше (заголовок представления в реестре, вкладка в раскладке, пункт меню,
   вклад в слот), передаются ключом, а не готовой строкой: T('graph.overview'). Строку получает тот, кто рисует, в
   момент рисования — resolve(x). Обычная строка — это данные (имя тула, id, текст сообщения): resolve отдаёт её как
   есть. Так при смене языка ничего не надо переносить руками, а данные никогда не попадают в словарь.
   Ссылка может быть и параметром другого текста: t('a', { reason: T('b') }) — вложенная переводится вместе с внешней. */

import { t, TEXT_REF as REF } from './texts.js';

export function T(key, params) {
  return Object.freeze({ [REF]: true, key, params: params || null });
}

export function isTextRef(x) { return !!(x && x[REF]); }

/* Строка для показа: ссылка — через словарь, строка — как есть, пусто — ''. */
export function resolve(x) {
  if (x == null) return '';
  if (isTextRef(x)) return t(x.key, x.params);
  return String(x);
}
