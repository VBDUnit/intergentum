// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МОДЕЛЬ ЛЕНТЫ — проекция ленты активности из зеркала в сообщения либы.

   Одна модель на ленту, общая для всех мест показа одной активности (нода графа, вкладка правой панели): объекты сообщений
   общие, у каждого места — свой Feed (свои прокрутка и раскрытые группы). Места подключаются «стоками» (sink) и
   получают операции, которые один в один ложатся на API Feed:
     reset(list) · append(items) · insert(i, item) · remove(i, n) · changed(id) · tail(id, text)

   Откуда изменения: подписка зеркала openFeed(id, fn(state, delta)) — лента целиком (full) или дельта: изменённые
   сообщения (новые, заменённые, мета), хвосты стрима, новый порядок. Интерфейс показывает РОВНО то, что в ленте
   (Р-2): удалённое при сжатии контекста исчезает, саммари встаёт на его место — это просто удаление и вставка.

   Плавный стрим (Р-9): хвост стрима не вставляется сразу — модель «допечатывает» его по такту часов так, чтобы
   закончить за REVEAL_MS после прихода. Хвост — дописанный текст последнего чанка и/или новые текстовые чанки (оба
   режима стриминга источника); новый текстовый чанк начинается, когда допечатан предыдущий. Пришла следующая порция раньше — срок сдвигается от её прихода, остаток
   предыдущей печатается в том же потоке: отставание не копится и не превышает REVEAL_MS. Любое не-хвостовое
   изменение сообщения сначала допечатывает его целиком.

   Модель не знает о DOM и часах: время — opts.now(), такт — tick(now) снаружи (feed-models.js). Так её можно
   проверить в Node (tests/frontend/feed.test.mjs). */

import { toLibMessage } from './chunks.js';

export const REVEAL_MS = 500;

const keyOf = (m) => `${m.slot}:${m.sgen}`;

export function createFeedModel({ open, who, now = () => performance.now(), onTyped = null }) {
  let list = [];                       // сообщения либы в порядке ленты
  const byKey = new Map();             // «слот:поколение» → сообщение либы
  const sinks = new Set();
  const streams = new Map();           // «слот:поколение» → { lm, goal: чанки цели, deadline, last }
  let ready = false, closed = false;

  const emit = (op, ...args) => { for (const s of sinks) s[op](...args); };

  function make(m, calls = null) {
    const lm = toLibMessage(m, who, calls);
    byKey.set(keyOf(m), lm);
    return lm;
  }

  // Вызов тула и его ответы (chunks.js): под сообщением-вызовом стоят слоты распознавателя — имена их тулов нужны
  // сообщению для спойлера «вызов: …». Слот пришёл или ушёл — сообщение над ним пересобирается.
  const isSlot = (lm) => lm.meta.answerTool != null;
  function callsAt(i) {
    const out = [];
    for (let j = i + 1; j < list.length && isSlot(list[j]); j++) out.push(list[j].meta.answerTool);
    return out.length ? out : null;
  }
  const sameCalls = (a, b) => (a || []).join('\n') === (b || []).join('\n') && !a === !b;
  function syncCalls(state, emitChanged) {
    for (let i = 0; i < list.length; i++) {
      const lm = list[i];
      if (isSlot(lm)) continue;
      const calls = callsAt(i);
      if (sameCalls(calls, lm.meta.calls)) continue;
      const m = state.msgs.get(lm.meta.slot);
      if (!m || keyOf(m) !== keyOf(lm.meta)) continue;
      flush(keyOf(m), false);
      Object.assign(lm, toLibMessage(m, who, calls));
      if (emitChanged) emit('changed', lm.id);
    }
  }

  function reset(state) {
    for (const k of [...streams.keys()]) flush(k, false);
    byKey.clear();
    list = [];
    for (const slot of state.order) { const m = state.msgs.get(slot); if (m) list.push(make(m)); }
    syncCalls(state, false);
    ready = true;
    emit('reset', list);
  }

  // Порядок: удалённые — удалить, новые — вставить на место. Перестановка без удаления (в ленте ядра не бывает) —
  // лента целиком.
  function reorder(state) {
    const newKeys = [];
    for (const slot of state.order) { const m = state.msgs.get(slot); if (m) newKeys.push(keyOf(m)); }
    const keep = new Set(newKeys);
    for (let i = list.length - 1; i >= 0;) {
      const k = keyOf(list[i].meta);
      if (keep.has(k)) { i--; continue; }
      let j = i;
      while (j - 1 >= 0 && !keep.has(keyOf(list[j - 1].meta))) j--;
      for (let x = j; x <= i; x++) { const kk = keyOf(list[x].meta); streams.delete(kk); byKey.delete(kk); }
      list.splice(j, i - j + 1);
      emit('remove', j, i - j + 1);
      i = j - 1;
    }
    const have = new Set(list.map((lm) => keyOf(lm.meta)));
    let tailFrom = -1;
    for (let j = 0; j < newKeys.length; j++) {
      if (j < list.length && keyOf(list[j].meta) === newKeys[j]) continue;
      if (have.has(newKeys[j])) { reset(state); return true; }
      const [slot] = newKeys[j].split(':');
      const lm = make(state.msgs.get(+slot));
      if (j === list.length) { if (tailFrom < 0) tailFrom = j; list.push(lm); }
      else { list.splice(j, 0, lm); emit('insert', j, lm); }
      have.add(newKeys[j]);
    }
    if (tailFrom >= 0) emit('append', list.slice(tailFrom));
    syncCalls(state, true);
    return false;
  }

  // Сообщение заменено (правка, мета, новые чанки): допечатать стрим, переписать на месте — объект тот же, лента
  // держит ссылку на него.
  function replace(m) {
    const k = keyOf(m), lm = byKey.get(k);
    if (!lm) return;
    flush(k, false);
    const fresh = toLibMessage(m, who, lm.meta.calls);
    Object.assign(lm, fresh);
    emit('changed', lm.id);
  }

  // Хвост стрима. Дописан только текст (хвост последнего текстового чанка и/или новые текстовые чанки — «склейка
  // ядра» и «новые чанки» у источника) — сглаживаем: цель — сообщение целиком, показанное догоняет её по такту.
  // Иначе (новый бинарный чанк, расхождение с показанным) — как замена.
  function tail(state, t) {
    const m = state.msgs.get(t.slot);
    const k = `${t.slot}:${t.sgen}`, lm = byKey.get(k);
    if (!m || !lm || m.sgen !== t.sgen) return;
    const goal = toLibMessage(m, who, lm.meta.calls).chunks;
    if (!t.chunks.every((c) => c.kind === 'text-tail' || c.kind === 'text') || !isPrefix(lm.chunks, goal)) { replace(m); return; }
    const t0 = now();
    const s = streams.get(k);
    if (s) { s.goal = goal; s.deadline = t0 + REVEAL_MS; }
    else streams.set(k, { lm, goal, deadline: t0 + REVEAL_MS, last: t0 });
  }

  // Показанное — начало цели: все чанки, кроме последнего показанного, совпадают, последний — текстовый префикс.
  function isPrefix(shown, goal) {
    if (shown.length > goal.length || shown.length === 0) return false;
    const last = shown.length - 1;
    for (let i = 0; i <= last; i++) {
      const a = shown[i], b = goal[i];
      if (a.type !== b.type) return false;
      if (a.type !== 'text') { if (a.id !== b.id) return false; continue; }
      if (i < last ? a.text !== b.text : !b.text.startsWith(a.text)) return false;
    }
    return true;
  }

  // Сколько ещё не показано (символов).
  function behind(s) {
    const shown = s.lm.chunks;
    let n = 0;
    for (let i = shown.length - 1; i < s.goal.length; i++) {
      const g = s.goal[i];
      if (g.type === 'text') n += g.text.length - (i < shown.length ? shown[i].text.length : 0);
    }
    return n;
  }

  // Показать ещё n символов: дописать в текущий чанк (→ tail), кончился — начать следующий (→ changed: у строки
  // новый слот; дальше tail пишет уже в него).
  function reveal(s, n) {
    const lm = s.lm;
    let tailText = '', grew = false, typedThink = 0, typedAnswer = 0;
    while (n > 0) {
      const ci = lm.chunks.length - 1;
      const cur = lm.chunks[ci], g = s.goal[ci];
      const left = cur.type === 'text' ? g.text.length - cur.text.length : 0;
      if (left > 0) {
        let end = cur.text.length + Math.min(n, left);
        // наш маркер складки (символы личного пользования \uE000…\uE001, chunks.js) — целиком за раз: по куску он
        // виден текстом, пока не допечатан
        const mark = cur.text.length < g.text.length && g.text.charCodeAt(cur.text.length) === 0xe000 ? g.text.indexOf('\uE001', cur.text.length) : -1;
        if (mark >= 0 && end <= mark) end = mark + 1;
        const code = g.text.charCodeAt(end - 1);
        if (code >= 0xd800 && code <= 0xdbff && end < g.text.length) end++;   // не резать суррогатную пару
        const piece = g.text.slice(cur.text.length, end);
        cur.text += piece; lm.chars += piece.length; n -= piece.length;
        if (cur.thinking) typedThink += piece.length; else typedAnswer += piece.length;
        if (!grew) tailText += piece;
        continue;
      }
      if (ci + 1 >= s.goal.length) break;
      const next = s.goal[ci + 1];
      lm.chunks.push(next.type === 'text' ? { ...next, text: '' } : next);
      grew = true;
    }
    if (grew) emit('changed', lm.id);
    else if (tailText) emit('tail', lm.id, tailText);
    // на экране допечатано (звук печати — views/graph/sound.js: в такт тому, что видно, а не приходу пачки)
    if (onTyped && (typedThink || typedAnswer)) onTyped(typedAnswer, typedThink, lm);
  }

  // Допечатать сразу (emitTail: сообщить ленте; false — сообщение сейчас перезапишется целиком).
  function flush(k, emitTail = true) {
    const s = streams.get(k);
    if (!s) return;
    streams.delete(k);
    const n = behind(s);
    if (!n) return;
    if (emitTail) reveal(s, n);
    else { s.lm.chunks = s.goal; s.lm.chars = s.goal.reduce((x, c) => x + (c.type === 'text' ? c.text.length : 0), 0); }
  }

  const close = open((state, delta) => {
    if (delta && delta.closed) { closed = true; return; }
    closed = false;
    if (!ready || !delta || delta.full) { reset(state); return; }
    const created = new Set();
    if (delta.order) {
      const before = new Set(byKey.keys());
      if (reorder(state)) return;           // лента целиком — всё уже на месте
      for (const k of byKey.keys()) if (!before.has(k)) created.add(k);
    }
    for (const slot of delta.changed) {
      const m = state.msgs.get(slot);
      if (m && !created.has(keyOf(m))) replace(m);
    }
    for (const t of delta.tails) tail(state, t);
  });

  return {
    get list() { return list; },
    get ready() { return ready; },
    get closed() { return closed; },
    /* Подключить место показа. Лента уже есть — место сразу получает её целиком. → отключение. */
    attach(sink) {
      sinks.add(sink);
      if (ready) sink.reset(list);
      return () => sinks.delete(sink);
    },
    /* Есть ли что допечатывать. */
    pending() { return streams.size > 0; },
    /* Такт стрима: допечатать долю каждого хвоста. */
    tick(t = now()) {
      for (const [k, s] of streams) {
        const left = behind(s);
        if (left <= 0) { streams.delete(k); continue; }
        const span = Math.max(1, s.deadline - s.last);
        const frac = t >= s.deadline ? 1 : Math.min(1, (t - s.last) / span);
        const n = Math.ceil(left * frac);
        if (n <= 0) continue;
        reveal(s, n);
        s.last = t;
        if (behind(s) <= 0) streams.delete(k);
      }
    },
    close() { for (const k of [...streams.keys()]) flush(k); sinks.clear(); close(); },
  };
}
