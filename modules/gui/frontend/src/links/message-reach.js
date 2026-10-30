// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* «КОМУ МОЖЕТ ПИСАТЬ» GUI-АКТИВНОСТЬ — перечень получателей для «Написать всем».

   Считает бекенд: модуль gui спрашивает модуль распознавания о правах на все тулы отправки и отвечает готовым перечнем
   id (`message_reach { from }`). Фронтенд прав не разбирает — только держит ответ.

   Переспрашиваем (пачкой, раз в BATCH_MS): кто-то впервые спросил; бекенд сказал «права from изменились» (уведомление
   grants_changed); появился или исчез агент (перечень мог стать другим); новый мир. Держим ответы только тех from, о ком
   спрашивали (плашки GUI-нод).

   API: of(from) → [id] | null (ещё не знаем — спросит); watch(fn(from)) → отписка. */

import { INTENT } from '../link/commands.js';
import { NOTICE } from '../stream/command/schema.js';
import { KIND } from '../world/world.js';

const BATCH_MS = 150;

export function createMessageReach(mirror, commands) {
  const A = mirror.A;
  const known = new Map();      // from → [id] | null (спросили, ответа ещё нет)
  const want = new Set();
  const subs = new Set();
  let timer = 0;

  const emit = (from) => { for (const fn of subs) fn(from); };
  function ask(from) { want.add(from); if (!timer) timer = setTimeout(flush, BATCH_MS); }
  function askAll() { for (const from of known.keys()) ask(from); }
  // Номер вопроса по from: ответы приходят в порядке готовности — применяется только ответ последнего вопроса
  // (иначе перечень, посчитанный до «права изменились», затёр бы свежий).
  const asked = new Map();      // from → номер последнего вопроса
  let seq = 0;
  function flush() {
    timer = 0;
    const list = [...want]; want.clear();
    for (const from of list) {
      const no = ++seq;
      asked.set(from, no);
      commands.send(INTENT.MESSAGE_REACH, { from }).then((r) => {
        if (asked.get(from) !== no) return;              // устарел: после него спросили ещё раз
        asked.delete(from);
        if (!known.has(from)) return;                    // забыли, пока спрашивали
        known.set(from, r.status === 'done' && r.value && Array.isArray(r.value.targets) ? r.value.targets : []);
        emit(from);
      });
    }
  }

  const offWatch = mirror.watch((ch) => {
    if (ch.world) { for (const k of known.keys()) known.set(k, null); askAll(); return; }
    for (const g of ch.gone) if (known.delete(g.id)) emit(g.id);
    // новый агент — перечень мог вырасти; ушёл кто-то из перечня — уменьшиться
    const inList = (id) => { for (const l of known.values()) if (l && l.includes(id)) return true; return false; };
    if (ch.created.some((a) => A.kind[a] === KIND.AGENT) || ch.gone.some((g) => inList(g.id))) askAll();
  });
  const offNotice = mirror.listen('notice', ({ kind, value }) => {
    if (kind === NOTICE.GRANTS_CHANGED && value && known.has(value.activity)) ask(value.activity);
  });

  return {
    of(from) {
      if (!known.has(from)) { known.set(from, null); ask(from); }
      return known.get(from);
    },
    watch(fn) { subs.add(fn); return () => subs.delete(fn); },
    destroy() { offWatch(); offNotice(); clearTimeout(timer); subs.clear(); },
  };
}
