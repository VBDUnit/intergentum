// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КАНАЛ КОМАНД — одна точка, через которую фронтенд говорит бекенду, чего хочет пользователь
   (канон — арх. gui, «Команды»).

   Фича зовёт Commands.send(намерение, аргументы) → Promise<{status, reason, text, value}> — ИТОГ команды:
     status — 'done' | 'refused' | 'error'; reason — код причины (надпись по коду — в texts.js фичи); text —
     необязательный текст бекенда на языке ядра; value — что вернуло намерение (объект) или null. Изменения мира
     приходят кадрами — второго канала правды нет.
   Команда-функция отвечает итогом сразу. Команда-ТУЛ отвечает accepted («тул вызван»), итог — уведомлением
   command_result с тем же id; фича этой разницы не видит. Уведомление может обогнать ответ (поток вниз и ответ на
   POST — разные дороги) — тогда итог ждёт ответа в early.
   Здесь — id команды, ожидание, таймауты. Кодирование в 078 и разбор — в воркере контура 1 (world/core.js), транспорт —
   у источника (сейчас макет потока, потом — бекенд). Фичи знают только имена намерений.

   Ответ не пришёл за TIMEOUT_MS или итог тула — за TOOL_TIMEOUT_MS — 'error' с причиной 'timeout' (поздний —
   отбрасывается). */

import { INTENT, STATUS, NOTICE } from '../stream/command/schema.js';

export { INTENT, STATUS };

const TIMEOUT_MS = 15000;
const TOOL_TIMEOUT_MS = 120000;     // тул может ждать паузу мира, загрузки, задержку создания агента
const EARLY_MS = 30000;             // итог раньше ответа: столько держим

export function createCommands(mirror) {
  let seq = 0;
  const waiting = new Map();   // req → {resolve, timer, accepted}
  const early = new Map();     // req → {result, at}
  const result = (v) => ({ status: v.status, reason: v.reason ?? null, text: v.text ?? null, value: v.value ?? null });
  function finish(req, r) {
    const w = waiting.get(req);
    if (!w) return false;
    waiting.delete(req);
    clearTimeout(w.timer);
    w.resolve(r);
    return true;
  }
  const timeout = (req, ms) => setTimeout(() => finish(req, { status: STATUS.ERROR, reason: 'timeout', text: null, value: null }), ms);

  mirror.listen('reply', (msg) => {
    const w = waiting.get(msg.req);
    if (!w) return;
    if (msg.status !== STATUS.ACCEPTED) { finish(msg.req, result(msg)); return; }
    const e = early.get(msg.req);
    if (e) { early.delete(msg.req); finish(msg.req, e.result); return; }
    w.accepted = true;
    clearTimeout(w.timer);
    w.timer = timeout(msg.req, TOOL_TIMEOUT_MS);
  });
  mirror.listen('notice', ({ kind, value }) => {
    if (kind !== NOTICE.COMMAND_RESULT || !value) return;
    const req = value.request;
    const w = waiting.get(req);
    if (!w) return;
    if (w.accepted) { finish(req, result(value)); return; }
    const now = Date.now();
    for (const [k, x] of early) if (now - x.at > EARLY_MS) early.delete(k);
    early.set(req, { result: result(value), at: now });
  });
  // воркер перезапущен (world/link.js): ответы старого не придут — итог «связь» сразу, а не через срок
  mirror.link.onRestart(() => {
    early.clear();
    for (const req of [...waiting.keys()]) finish(req, { status: STATUS.ERROR, reason: 'transport', text: null, value: null });
  });
  let guard = null;            // (намерение) → отказ { reason, text } | null — например, окно показывает мир модуля
  return {
    send(intent, args) {
      const refusal = guard ? guard(intent) : null;
      if (refusal) return Promise.resolve({ status: STATUS.REFUSED, reason: refusal.reason, text: refusal.text ?? null, value: null });
      const req = ++seq;
      return new Promise((resolve) => {
        waiting.set(req, { resolve, timer: timeout(req, TIMEOUT_MS), accepted: false });
        mirror.link.send({ type: 'command', req, intent, args: args || {} });
      });
    },
    pending() { return waiting.size; },
    setGuard(fn) { guard = fn; },
  };
}
