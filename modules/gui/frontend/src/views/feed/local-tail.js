// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* СВОЙ ХВОСТ ЛЕНТЫ — сообщения места показа после ленты модели.

   Место показа (feed-view.js) кладёт в Feed либы, кроме ленты модели, свои сообщения, о которых модель не знает:
   неотправленный черновик завершившейся активности, временный блок «Пишет вызов тула…». Они всегда стоят ПОСЛЕ ленты
   модели: индексы модели — до них, и операции стока модели (вставка, удаление по индексу) их не задевают.

   Здесь — единственная бухгалтерия этих позиций: длина ленты модели и порядок своих. Сток модели и свои вставки/уборки
   идут через один объект, поэтому что бы ни пришло первым — сообщение модели или своя вставка — позиции сходятся:
   новое сообщение модели встаёт перед своими, своё — после ленты модели. Всё синхронно, в одном такте; Feed
   перерисует в следующем кадре уже итог. */

/* feed — Feed либы (setMessages / append / insertAt / removeAt). */
export function createLocalTail(feed) {
  const own = [];
  let modelLen = 0;
  return {
    /* Сообщений модели в ленте (свои — после них). */
    get modelLen() { return modelLen; },
    get size() { return own.length; },

    // --- операции стока модели: индексы — модели ---
    reset(list) {
      modelLen = list.length;
      feed.setMessages(own.length ? list.concat(own) : list);
    },
    reconcile(list) {
      modelLen = list.length;
      feed.reconcileMessages(own.length ? list.concat(own) : list);
    },
    append(items) {
      if (!own.length) feed.append(items);
      else items.forEach((m, k) => feed.insertAt(modelLen + k, m));
      modelLen += items.length;
    },
    insert(i, m) { feed.insertAt(i, m); modelLen++; },
    remove(i, n) { feed.removeAt(i, n); modelLen -= n; },

    // --- свои ---
    /* Своё сообщение в хвост; first — первым из своих (сразу за лентой модели). */
    add(m, first = false) {
      const k = first ? 0 : own.length;
      own.splice(k, 0, m);
      feed.insertAt(modelLen + k, m);
    },
    /* Убрать своё; → было ли оно. */
    drop(m) {
      const k = own.indexOf(m);
      if (k < 0) return false;
      own.splice(k, 1);
      feed.removeAt(modelLen + k, 1);
      return true;
    },
    /* Забыть всё (место показа отдаёт ленту; Feed очищает хозяин). */
    clear() { own.length = 0; modelLen = 0; },
  };
}
