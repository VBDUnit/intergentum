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

   Строки мест показа — проекция ленты (владелец 03.11: вызов тула и ответ — одним блоком снаружи сообщений): каждое
   сообщение ядра — строка; если в нём вызов тула (chunks.js: meta.callChunks), вызов — отдельной строкой «id#call»
   сразу под ним, а само сообщение — без вызова (в нём ничего не осталось — строки сообщения нет). Строка вызова и
   ответы под ней (слоты распознавателя) — одна группа ленты либы: блок «Вызов тула …» (feed-view.js). Проекция —
   чистая функция ленты: перемотка, I-кадр, пересинхронизация пересчитывают её заново; места показа получают разницу
   строк по ключам (вставки, удаления), перестановка — лента целиком.

   Модель не знает о DOM и часах: время — opts.now(), такт — tick(now) снаружи (feed-models.js). Так её можно
   проверить в Node (tests/frontend/feed.test.mjs). */

import { toLibMessage } from './chunks.js';

export const REVEAL_MS = 500;

const keyOf = (m) => `${m.slot}:${m.sgen}`;

export function createFeedModel({ open, who, now = () => performance.now(), onTyped = null }) {
  let list = [];                       // сообщения либы в порядке ленты — по одному на сообщение ядра
  let rows = [];                       // строки мест показа: проекция list (сообщения и строки вызовов)
  const rowIds = new Set();            // id строк, которые сейчас у мест показа
  const byKey = new Map();             // «слот:поколение» → сообщение либы
  const callRows = new Map();          // «слот:поколение» сообщения → его строка вызова (объект живёт, пока есть вызов)
  const sigs = new Map();              // id строки вызова или слота → подпись (группа, вызов): изменилась — changed
  const sinks = new Set();
  // Команда удаления общая у всех мест показа. Место может исчезнуть
  // или привязаться к другой активности до ответа команды.
  const deleting = new Map();
  function beginDelete(id) {
    if (!rowIds.has(id) || deleting.has(id)) return null;
    const reject = () => {
      if (deleting.get(id) !== reject) return false;
      deleting.delete(id);
      for (const sink of sinks) sink.setPending?.(id, false);
      return true;
    };
    deleting.set(id, reject);
    for (const sink of sinks) sink.setPending?.(id, true);
    return reject;
  }
  const streams = new Map();           // «слот:поколение» → { lm, goal: чанки цели, deadline, last }
  let ready = false, closed = false;

  const emit = (op, ...args) => { for (const s of sinks) s[op](...args); };
  // changed / tail — только строкам, которые места показа знают (сообщение из одного вызова своей строки не имеет)
  const emitRow = (op, id, ...args) => { if (rowIds.has(id)) emit(op, id, ...args); };

  function make(m, calls = null) {
    const lm = toLibMessage(m, who, calls);
    byKey.set(keyOf(m), lm);
    return lm;
  }

  // Вызов тула и его ответы (chunks.js): под сообщением-вызовом стоят слоты распознавателя — имена их тулов нужны
  // сообщению для спойлера «вызов: …». Слот пришёл или ушёл — сообщение над ним пересобирается.
  const isSlot = (lm) => lm.meta.answerTool != null;
  const isOriginals = (lm) => lm.meta.group?.[0] === 'originals';
  function callsAt(i) {
    const out = [];
    for (let j = i + 1; j < list.length; j++) {
      const row = list[j];
      if (isOriginals(row)) continue;
      if (!isSlot(row)) break;
      out.push(row.meta.answerTool);
    }
    return out.length ? out : null;
  }
  const sameCalls = (a, b) => (a || []).join('\n') === (b || []).join('\n') && !a === !b;
  // имена тулов слотов под сообщением → пересобрать сообщения, у которых они изменились; → id пересобранных
  function syncCalls(state) {
    const changed = [];
    for (let i = 0; i < list.length; i++) {
      const lm = list[i];
      if (isSlot(lm) || isOriginals(lm)) continue;
      const calls = callsAt(i);
      if (sameCalls(calls, lm.meta.calls)) continue;
      const m = state.msgs.get(lm.meta.slot);
      if (!m || keyOf(m) !== keyOf(lm.meta)) continue;
      flush(keyOf(m), false);
      Object.assign(lm, toLibMessage(m, who, calls));
      changed.push(lm.id);
    }
    return changed;
  }

  // --- проекция: сообщения → строки ---
  const charsOf = (chunks) => chunks.reduce((x, c) => x + (c.type === 'text' ? c.text.length : 0), 0);
  function callRowOf(lm) {
    const k = keyOf(lm.meta);
    let row = callRows.get(k);
    if (!row) { row = { meta: {} }; callRows.set(k, row); }
    const chunks = lm.meta.callChunks;
    Object.assign(row, { id: `${lm.id}#call`, author: lm.author, nature: lm.nature, name: lm.name, chunks,
      chars: charsOf(chunks), editable: false });
    row.meta = { slot: lm.meta.slot, sgen: lm.meta.sgen, authorKind: lm.meta.authorKind, timeUs: lm.meta.timeUs,
      callOf: lm.id, group: row.meta.group || null };
    return row;
  }
  function project() {
    const out = [], used = new Set();
    for (const lm of list) {
      if (isSlot(lm)) { lm.meta.group = null; out.push(lm); continue; }
      if (!lm.meta.callChunks) { out.push(lm); continue; }
      if (lm.chunks.length) out.push(lm);
      out.push(callRowOf(lm));
      used.add(keyOf(lm.meta));
    }
    for (const k of [...callRows.keys()]) if (!used.has(k)) callRows.delete(k);
    // блок вызова: строка вызова и слоты сразу под ней; ждёт — слотов ещё нет или какой-то пуст
    for (let i = 0; i < out.length; i++) {
      const row = out[i];
      if (!row.meta.callOf) continue;
      let end = i + 1;
      for (let j = end; j < out.length; j++) {
        if (isOriginals(out[j])) continue;
        if (!isSlot(out[j])) break;
        end = j + 1;
      }
      const block = out.slice(i + 1, end);
      const slots = block.filter(isSlot);
      const names = slots.map((s) => s.meta.answerTool).filter(Boolean).join(', ');
      const pending = slots.length === 0 || slots.some((s) => s.chunks.length === 0);
      const group = ['call', names, row.meta.callOf, pending];
      row.meta.group = group;
      for (const s of slots) s.meta.group = group;
      if (slots.length !== block.length) {
        const originals = block.filter(isOriginals);
        out.splice(i + 1, block.length, ...slots, ...originals);
      }
      i = end - 1;
    }
    return out;
  }
  const sigOf = (r) => JSON.stringify(r.meta.group) + (r.meta.callOf ? '|' + r.chunks.map((c) => c.text || c.id).join('\u0000') : '');

  // Новые строки → местам показа: удалённые — удалить, новые — вставить на место; порядок оставшихся сменился
  // (в ленте ядра не бывает) — лента целиком. changed — id строк, чьё содержимое переписано на месте; строки вызова и
  // слоты, у которых сменились группа или вызов, — сверх того.
  function publish(changed = []) {
    const next = project();
    const keep = new Set(next.map((r) => r.id));
    for (let i = rows.length - 1; i >= 0;) {
      if (keep.has(rows[i].id)) { i--; continue; }
      let j = i;
      while (j - 1 >= 0 && !keep.has(rows[j - 1].id)) j--;
      for (let x = j; x <= i; x++) { rowIds.delete(rows[x].id); sigs.delete(rows[x].id); deleting.delete(rows[x].id); }
      rows.splice(j, i - j + 1);
      emit('remove', j, i - j + 1);
      i = j - 1;
    }
    const left = next.filter((r) => rowIds.has(r.id));
    if (left.length !== rows.length || left.some((r, i) => r !== rows[i])) { resetRows(next); return; }
    const fresh = new Set();
    let tailFrom = -1;
    for (let j = 0; j < next.length; j++) {
      if (j < rows.length && rows[j] === next[j]) continue;
      fresh.add(next[j].id); rowIds.add(next[j].id);
      if (j === rows.length) { if (tailFrom < 0) tailFrom = j; rows.push(next[j]); }
      else { rows.splice(j, 0, next[j]); emit('insert', j, next[j]); }
    }
    if (tailFrom >= 0) emit('append', rows.slice(tailFrom));
    const out = new Set(changed.filter((id) => !fresh.has(id)));
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      if (!(r.meta.callOf || isSlot(r))) continue;
      const sig = sigOf(r);
      if (sigs.has(r.id) && sigs.get(r.id) !== sig && !fresh.has(r.id)) {
        out.add(r.id);
      }
      sigs.set(r.id, sig);
    }
    for (const id of out) emitRow('changed', id);
  }
  function resetRows(next, operation = 'reset') {
    rows = next;
    rowIds.clear(); sigs.clear();
    for (const r of rows) { rowIds.add(r.id); if (r.meta.callOf || isSlot(r)) sigs.set(r.id, sigOf(r)); }
    for (const id of deleting.keys()) if (!rowIds.has(id)) deleting.delete(id);
    emit(operation, rows);
  }

  function reset(state, operation) {
    for (const k of [...streams.keys()]) flush(k, false);
    byKey.clear();
    list = [];
    for (const slot of state.order) { const m = state.msgs.get(slot); if (m) list.push(make(m)); }
    syncCalls(state);
    ready = true;
    resetRows(project(), operation);
  }

  // Порядок: удалённые — удалить, новые — вставить на место (в list); места показа получают разницу строк
  // (publish). Перестановка без удаления (в ленте ядра не бывает) — лента целиком.
  function reorder(state) {
    const newKeys = [];
    for (const slot of state.order) { const m = state.msgs.get(slot); if (m) newKeys.push(keyOf(m)); }
    const keep = new Set(newKeys);
    for (let i = list.length - 1; i >= 0; i--) {
      const k = keyOf(list[i].meta);
      if (keep.has(k)) continue;
      streams.delete(k); byKey.delete(k);
      list.splice(i, 1);
    }
    const have = new Set(list.map((lm) => keyOf(lm.meta)));
    for (let j = 0; j < newKeys.length; j++) {
      if (j < list.length && keyOf(list[j].meta) === newKeys[j]) continue;
      if (have.has(newKeys[j])) { reset(state); return true; }
      const [slot] = newKeys[j].split(':');
      list.splice(j, 0, make(state.msgs.get(+slot)));
      have.add(newKeys[j]);
    }
    publish(syncCalls(state));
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
    publish([lm.id]);
  }
  const callText = (lm) => (lm.meta.callChunks || []).map((c) => c.text).join('\u0000');

  // Хвост стрима. Дописан только текст (хвост последнего текстового чанка и/или новые текстовые чанки — «склейка
  // ядра» и «новые чанки» у источника) — сглаживаем: цель — сообщение целиком, показанное догоняет её по такту.
  // Иначе (новый бинарный чанк, расхождение с показанным) — как замена.
  function tail(state, t) {
    const m = state.msgs.get(t.slot);
    const k = `${t.slot}:${t.sgen}`, lm = byKey.get(k);
    if (!m || !lm || m.sgen !== t.sgen) return;
    const fresh = toLibMessage(m, who, lm.meta.calls);
    const goal = fresh.chunks;
    // вызов (поле tool_calls) печатается своей строкой: дописался — строка вызова переписывается целиком
    if (callText(fresh) !== callText(lm)) { replace(m); return; }
    if (!t.chunks.every((c) => c.kind === 'text-tail' || c.kind === 'text') || !isPrefix(lm.chunks, goal)) { replace(m); return; }
    // Версия меняется сразу, включая пустую добавку. По тактам идёт только отображение текста.
    for (let i = 0; i < lm.chunks.length; i++) {
      if (lm.chunks[i].type === 'text') lm.chunks[i].id = goal[i].id;
    }
    lm.meta.edit = fresh.meta.edit;
    lm.meta.callChunks = fresh.meta.callChunks;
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
    if (grew) emitRow('changed', lm.id);
    else if (tailText) emitRow('tail', lm.id, tailText);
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
    if (delta?.closed) {
      closed = true;
      if (ready && (delta.archive || delta.replacement)) {
        byKey.clear(); callRows.clear(); streams.clear(); list = [];
        resetRows([]);
      }
      return;
    }
    closed = false;
    if (delta?.archive) {
      reset(state, ready ? 'reconcile' : 'reset');
      return;
    }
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
    beginDelete,
    get list() { return rows; },
    get ready() { return ready; },
    get closed() { return closed; },
    /* Подключить место показа. Лента уже есть — место сразу получает её целиком. → отключение. */
    attach(sink) {
      sinks.add(sink);
      if (ready) sink.reset(rows);
      for (const id of deleting.keys()) sink.setPending?.(id, true);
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
    close() { for (const k of [...streams.keys()]) flush(k); sinks.clear(); deleting.clear(); close(); },
  };
}
