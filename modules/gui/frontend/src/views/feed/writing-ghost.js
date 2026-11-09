// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* «ПИШЕТ ВЫЗОВ ТУЛА…» — временный блок в хвосте ленты (письмо сессии ролей 06.11, трасса clove; владелец 07.11).

   Агент генерирует (мета модуля инференса inference.phase = receiving), а лента не меняется дольше SILENT_MS: модель
   пишет то, что провайдер не стримит видимым текстом (обычно вызов тула — LM Studio не шлёт его порциями). Без знака
   окно выглядит замершим. Знак — блок ленты того же вида, что «▸ Вызов тула …», с заголовком «Пишет вызов тула…» и
   пустым содержимым (развёрнутый — штатная крутилка либы). Ставится своим сообщением места показа (local-tail.js) —
   модель ленты о нём не знает.

   Уходит, как только лента изменилась (пришло что угодно: вызов, текст, размышление) или генерация кончилась. Пришёл
   вызов — в том же такте блок убирается, а строка вызова модели встаёт на его место (свои — после ленты модели):
   глазом заголовок сменился, содержимое появилось. Пришло другое — блок просто ушёл.

   Тишина меряется от позднейшего из: начала генерации, последней перемены ленты, подключения места показа к
   активности — иначе блок вспыхивал бы на первом же такте генерации до первого токена. */

export const SILENT_MS = 1500;

/* tail — свой хвост (local-tail.js); phaseOf(id) → {phase} | null; make(id) → сообщение-блок; now/later/cancel —
   часы и таймер (в тестах — свои). */
export function createWritingGhost({ tail, phaseOf, make, now = () => performance.now(),
  later = (fn, ms) => setTimeout(fn, ms), cancel = (h) => clearTimeout(h) }) {
  let act = null, ghost = null, timer = 0, quietFrom = 0, receiving = false;

  function show() {
    if (ghost) return;
    ghost = make(act);
    tail.add(ghost, true);         // первым из своих: сразу за лентой модели, перед неотправленным черновиком
  }
  function hide() {
    if (!ghost) return;
    const g = ghost;
    ghost = null;
    tail.drop(g);
  }
  function sync() {
    cancel(timer); timer = 0;
    const p = act ? phaseOf(act) : null;
    const on = !!p && p.phase === 'receiving';
    if (on && !receiving) quietFrom = now();
    receiving = on;
    if (!on) { hide(); return; }
    if (ghost) return;
    const left = quietFrom + SILENT_MS - now();
    if (left > 0) { timer = later(sync, left + 20); return; }
    show();
  }

  return {
    get ghost() { return ghost; },
    bind(id) { act = id; receiving = false; quietFrom = now(); sync(); },
    /* Место показа отдаёт ленту: хвост и Feed чистит хозяин. */
    unbind() { cancel(timer); timer = 0; act = null; ghost = null; receiving = false; },
    /* Лента модели изменилась (зовётся стоком на каждой операции, до или после неё — позиции сходятся в хвосте). */
    fed() { quietFrom = now(); hide(); if (receiving) sync(); },
    /* Фаза активности могла смениться. */
    sync,
  };
}
