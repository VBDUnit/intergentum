// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ИСТОЧНИК «БЕКЕНД» — настоящий поток модуля gui (протокол канала «браузер ↔ бекенд»: modules/gui/server/channel.py,
   live.py, commands.py). Живёт в воркере контура 1 рядом с макетом и даёт ядру контура (world/core.js) тот же договор:
   start(onFrame, onNotice), stop, pause, requestI, fetchBody(знак, запуск), fetchViewBody(знак, тип), command(байты), stats.

   Поток вниз — GET /api/stream: блоки 078 подряд. Запись FRAME — кадр мира (байты блока кадра как есть) с позицией
   кольца бекенда; NOTICE — уведомление (позиция null — личное); RESYNC — позиция ушла из кольца; вырожденный блок —
   пульс «связь жива, мир не изменился». Новое подключение: первым — личное hello (сессия), снимок —
   GET /api/snapshot (запись SNAPSHOT: I-кадр и позиция); кадры потока с позицией не больше позиции снимка — уже в
   снимке, отбрасываются; пришедшие раньше снимка — ждут его. Обрыв — переподключение с from=последняя позиция и той же
   сессией: бекенд докатывает из кольца, иначе — RESYNC и снимок; сессию не узнал (перезапуск) — новое hello и снимок.

   Команды — POST /api/command (блок с одной записью COMMAND → блок с одной записью REPLY), тела бинарных чанков —
   GET /api/body/<знак>?run=<запуск ядра> (запуск — только ключ кеша браузера, бекенд его не читает). Токен — заголовком
   X-Token, сессия команд — X-Session.

   Все записи потока, снимка и ответов — строго по одной, в порядке прихода: ядро контура применяет кадры очередью. */

import { openBlock, decodeBlock } from '../codec078/reader.js';
import { EMPTY_MAGIC, START_MAGIC } from '../codec078/format.js';
import { expect } from '../frame/frame.js';
import { CMD } from '../command/schema.js';
import { fromDict } from '../command/codec.js';

// Срок команды целиком (ожидание сессии + ответ): дольше, чем ждёт окно (15 с), — запрос не переживает ожидающего.
const COMMAND_DEADLINE_MS = 20000;
const RETRY_MIN_MS = 500;
const RETRY_MAX_MS = 5000;            // переподключение: 0,5 → 1 → 2 → 4 → 5 с и дальше раз в 5 с
// Сторож связи: бекенд шлёт что-то каждый такт трансляции (кадр или пульс, [stream].fps — 10 в секунду). Поток молчит
// дольше STALL_MS — связь считаем мёртвой (сеть пропала, процесс завис, а сокет не закрылся) и переподключаемся.
// Проверка — сравнение двух чисел раз в STALL_CHECK_MS, только пока поток открыт. Бекенд закрыт — поток рвётся сразу.
const STALL_MS = 10000;
const STALL_CHECK_MS = 3000;
const PULSE = Uint8Array.from(EMPTY_MAGIC);

const same = (u8, at, magic) => magic.every((b, i) => u8[at + i] === b);

// Индекс следующей магии блока (полного или вырожденного) не раньше from, или -1.
function nextMagic(u8, from, end) {
  for (let i = from; i + 4 <= end; i++) if (same(u8, i, START_MAGIC) || same(u8, i, EMPTY_MAGIC)) return i;
  return -1;
}

export function createBackendSource(cfg) {
  const origin = cfg.origin;
  const token = cfg.token || '';
  let onFrame = null, onNotice = null;
  let alive = false, paused = false;
  let session = null;               // сессия окна (из hello)
  let position = null;              // последняя применённая позиция кольца
  let ready = false;                // снимок взят: кадры потока можно применять
  let snapshotting = null;          // Promise взятия снимка
  let snapshotController = null;
  let pending = [];                 // кадры, пришедшие до снимка: { position, frame }
  let held = [];                    // кадры на паузе: { position, frame } | pulse
  let controller = null;            // AbortController текущего потока
  let retryMs = RETRY_MIN_MS, retryTimer = null;
  const stats = { connects: 0, reconnects: 0, frames: 0, pulses: 0, notices: 0, snapshots: 0, resyncs: 0, bytes: 0,
    errors: 0, lastError: null, connected: false };
  let hello = null;
  // Команда без сессии бекенду не нужна: он ответит no_session. Окно шлёт первые вопросы (палитры и прочее) сразу при
  // старте, а сессию знает только из hello потока, — команда ждёт первое hello (срок ей ставит вызывающий: commands.js).
  const sessionWaiters = [];
  // Связь для окна: { online } — по переходам (на связи / нет); окно рисует плашку (app/link-banner.js)
  let online = null, lastByteAt = 0, watchdog = null;
  const linkWatchers = new Set();
  // Пароль окна не принят (401): система перезапускалась — автопароль новый, а вкладка помнит старый. Стучаться дальше
  // нельзя: каждый отказ ставит паузу на весь адрес клиента (сервер, защита от подбора), и тогда 429 получают и
  // правильные окна с этой машины. Окно перестаёт переподключаться и просит открыть свежую ссылку (Б-35).
  let rejected = false;
  function setOnline(v, reason = null) {
    if (online === v && !reason) return;
    online = v;
    for (const fn of linkWatchers) fn({ online: v, reason });
  }
  function reject(what) {
    rejected = true;
    stats.errors++; stats.lastError = `${what}: пароль окна не принят (401) — переподключения нет`;
    setOnline(false, 'token');
  }

  const headers = (extra) => Object.assign({ 'X-Token': token }, extra || {});
  const url = (path) => origin + path;

  function deliverFrame(pos, frame) {
    if (pos !== null && position !== null && pos <= position) return;      // уже в снимке или повтор докатки
    if (paused) { held.push({ position: pos, frame }); return; }
    if (pos !== null) position = pos;
    stats.frames++;
    onFrame(frame);
  }

  // number — номер пустого кадра контекста (запись PULSE_FRAME); голый пульс — null («номер +1»). Пока ждём снимок,
  // пульсы с номером копятся вместе с кадрами по порядку прихода: номер пустого кадра после I снимка нужен цепочке.
  function deliverPulse(number = null) {
    stats.pulses++;
    if (paused) return;
    if (!ready) { if (number !== null) pending.push({ pulse: number }); return; }
    onFrame(PULSE.slice(), number);
  }

  function notice(kind, value) {
    stats.notices++;
    if (onNotice) onNotice({ kind, value });
  }

  async function takeSnapshot() {
    if (snapshotting) return snapshotting;
    const ctl = snapshotController = new AbortController();
    const job = (async () => {
      ready = false;
      const r = await fetch(url('/api/snapshot'), { headers: headers(), cache: 'no-store', signal: ctl.signal });
      if (ctl.signal.aborted) return;
      if (r.status === 401) { reject('снимок'); throw new Error('снимок: HTTP 401'); }
      if (!r.ok) throw new Error(`снимок: HTTP ${r.status}`);
      const block = new Uint8Array(await r.arrayBuffer());
      const { values } = await decodeBlock(block);
      if (ctl.signal.aborted) return;
      if (values.length !== 1) throw new Error(`снимок: в блоке ${values.length} значений`);
      const f = expect(values[0], CMD.SNAPSHOT, 'снимок');
      stats.snapshots++;
      position = f[CMD.SNAPSHOT.F.position];
      onFrame(f[CMD.SNAPSHOT.F.frame]);
      ready = true;
      // по порядку прихода: кадры — те, что после снимка; пульсы — все (старые номера кадр применит как «уже было»)
      const later = pending.filter((p) => p.pulse !== undefined || p.position > position);
      pending = [];
      for (const p of later) {
        if (p.pulse !== undefined) onFrame(PULSE.slice(), p.pulse);
        else deliverFrame(p.position, p.frame);
      }
    })().catch((error) => { if (!ctl.signal.aborted) throw error; }).finally(() => {
      if (snapshotController === ctl) { snapshotting = null; snapshotController = null; }
    });
    snapshotting = job;
    return snapshotting;
  }

  function snapshotSoon() {
    takeSnapshot().catch((e) => {
      if (rejected || !alive) return;
      stats.errors++; stats.lastError = e.message;
      controller?.abort();  // текущий поток сам поставит переподключение; второй читатель одновременно не нужен
    });
  }

  async function handleBlock(values) {
    if (values.length !== 1) throw new Error(`в блоке потока ${values.length} значений, ожидается одна запись`);
    const v = values[0];
    switch (v && v.label) {
      case CMD.FRAME.label: {
        const f = expect(v, CMD.FRAME, 'кадр потока');
        const pos = f[CMD.FRAME.F.position], frame = f[CMD.FRAME.F.frame];
        stats.bytes += frame.length;
        if (!ready) { pending.push({ position: pos, frame }); return; }
        deliverFrame(pos, frame);
        return;
      }
      case CMD.NOTICE.label: {
        const f = expect(v, CMD.NOTICE, 'уведомление потока');
        const kind = f[CMD.NOTICE.F.kind], raw = f[CMD.NOTICE.F.value];
        const value = raw ? fromDict(raw) : {};
        const pos = f[CMD.NOTICE.F.position];
        if (pos !== null && ready && position !== null && pos > position) position = pos;
        if (kind === 'hello') {
          const fresh = value.session !== session;
          if (fresh) {
            snapshotController?.abort();
            snapshotting = null;
            snapshotController = null;
            ready = false;
            position = null;
            pending = [];
            held = [];
          }
          session = value.session;
          hello = value;
          for (const fn of sessionWaiters.splice(0)) fn();
          // hello несёт полный набор: возможности и вид нод — как отдельные уведомления (их слушают фичи)
          if (value.caps) notice('caps', value.caps);
          if (value.look) notice('look', value.look);
          notice('hello', value);
          if (!ready) snapshotSoon();
          return;
        }
        notice(kind, value);
        return;
      }
      case CMD.PULSE_FRAME.label: {
        const f = expect(v, CMD.PULSE_FRAME, 'пульс');
        deliverPulse(Number(f[CMD.PULSE_FRAME.F.number]));
        return;
      }
      case CMD.RESYNC.label:
        stats.resyncs++;
        snapshotSoon();
        return;
      default:
        throw new Error(`незнакомая запись потока 0x${(v && v.label || 0).toString(16)}`);
    }
  }

  // Поток байтов → блоки. Обрыв посреди блока — ждём продолжения; чужие байты — до следующей магии (пересинхронизация).
  async function readStream(body) {
    const reader = body.getReader();
    let buf = new Uint8Array(1 << 16), len = 0;
    for (;;) {
      const { done, value } = await reader.read();
      if (done) return;
      if (len + value.length > buf.length) {
        const grown = new Uint8Array(Math.max(buf.length * 2, len + value.length));
        grown.set(buf.subarray(0, len));
        buf = grown;
      }
      buf.set(value, len);
      len += value.length;
      lastByteAt = performance.now();
      let at = 0;
      while (len - at >= 4) {
        if (same(buf, at, EMPTY_MAGIC)) { at += 4; deliverPulse(); continue; }
        let env;
        try {
          env = openBlock(buf.subarray(0, len), at);
        } catch (e) {
          if (e.code === 'truncated') break;
          stats.errors++; stats.lastError = e.message;
          const next = nextMagic(buf, at + 1, len);
          at = next < 0 ? Math.max(at, len - 3) : next;
          continue;
        }
        const block = buf.slice(at, env.end);
        at = env.end;
        const { values } = await decodeBlock(block);
        await handleBlock(values);
      }
      if (at > 0) { buf.copyWithin(0, at, len); len -= at; }
    }
  }

  async function connect() {
    if (!alive) return;
    controller = new AbortController();
    const q = session && position !== null ? `?session=${encodeURIComponent(session)}&from=${position}` : '';
    stats.connects++;
    let stalled = false;
    try {
      const r = await fetch(url('/api/stream' + q), { headers: headers(), cache: 'no-store', signal: controller.signal });
      if (r.status === 401) { reject('поток'); return; }
      if (!r.ok || !r.body) throw new Error(`поток: HTTP ${r.status}`);
      stats.connected = true;
      retryMs = RETRY_MIN_MS;
      lastByteAt = performance.now();
      const ctl = controller;
      watchdog = setInterval(() => {
        if (performance.now() - lastByteAt <= STALL_MS) return;
        stalled = true;
        ctl.abort();
      }, STALL_CHECK_MS);
      setOnline(true);
      await readStream(r.body);
      stats.lastError = 'поток закрыт бекендом';
    } catch (e) {
      if (!alive) return;
      stats.errors++; stats.lastError = stalled ? `поток молчит дольше ${STALL_MS / 1000} с` : e.message;
    } finally {
      stats.connected = false;
      clearInterval(watchdog); watchdog = null;
    }
    if (!alive) return;
    setOnline(false);
    reconnectSoon();
  }

  function reconnectSoon() {
    if (!alive || retryTimer || rejected) return;
    stats.reconnects++;
    retryTimer = setTimeout(() => { retryTimer = null; connect(); }, retryMs);
    retryMs = Math.min(RETRY_MAX_MS, retryMs * 2);
  }

  return {
    // fn({ online }) — связь с бекендом появилась / пропала → снять
    watchLink(fn) { linkWatchers.add(fn); return () => linkWatchers.delete(fn); },
    async start(frameCb, noticeCb) {
      onFrame = frameCb;
      onNotice = noticeCb || null;
      alive = true;
      connect();
    },
    stop() {
      alive = false;
      clearTimeout(retryTimer); retryTimer = null;
      clearInterval(watchdog); watchdog = null;
      if (controller) controller.abort();
      snapshotController?.abort();
    },
    pause(on) {
      paused = on;
      if (on) return;
      const out = held; held = [];
      for (const h of out) deliverFrame(h.position, h.frame);
    },
    requestI() { if (alive) snapshotSoon(); },
    // run — запуск ядра, чьи кадры принесли знак (бекенд его не читает): часть адреса, по которому браузер кеширует тело
    async fetchBody(sign, run = '') {
      const q = run ? `?run=${encodeURIComponent(run)}` : '';
      const r = await fetch(url('/api/body/' + encodeURIComponent(sign) + q), { headers: headers() });
      if (!r.ok) throw new Error(`тело: HTTP ${r.status}`);
      return new Uint8Array(await r.arrayBuffer());
    },
    // тело чанка мира модуля, который окно сейчас показывает (подмена мира, server/windows.py): по знаку, с сессией окна
    async fetchViewBody(sign, hint, proof) {
      const params = new URLSearchParams(hint ? { hint } : {});
      if (proof) { params.set('revision', proof.revision); params.set('intent', proof.intent); }
      const q = params.size ? '?' + params : '';
      const r = await fetch(url('/api/world_view/body/' + encodeURIComponent(sign) + q), { headers: headers(session ? { 'X-Session': session } : {}) });
      if (!r.ok) throw new Error(`тело мира модуля: HTTP ${r.status}`);
      return new Uint8Array(await r.arrayBuffer());
    },
    // Срок на всё — ожидание сессии и ответ (COMMAND_DEADLINE_MS): вечного ожидания нет. Окно своей команде ставит срок
    // короче (link/commands.js) и по нему уже ответило «timeout»; здесь запрос обрывается, чтобы не висел в сети и не
    // держал соединение (у браузера их на адрес немного), а свои команды воркера (кадры мира модуля) не ждали вечно.
    async command(bytes, deadlineMs = COMMAND_DEADLINE_MS) {
      const ctl = new AbortController();
      const timer = setTimeout(() => ctl.abort(), deadlineMs);
      let sentSession = null;
      try {
        if (!session) {
          await new Promise((resolve, reject) => {
            sessionWaiters.push(resolve);
            ctl.signal.addEventListener('abort', () => reject(new Error('команда: сессии нет')), { once: true });
          });
        }
        sentSession = session;
        const r = await fetch(url('/api/command'), {
          method: 'POST', body: bytes, cache: 'no-store', signal: ctl.signal,
          headers: headers({ 'Content-Type': 'application/octet-stream', 'X-Session': sentSession }),
        });
        if (!r.ok) throw new Error(`команда: HTTP ${r.status}`);
        const answer = new Uint8Array(await r.arrayBuffer());
        if (sentSession !== session) throw new Error('Сеанс интерфейса сменился');
        return answer;
      } catch (e) {
        if (sentSession !== null && sentSession !== session) {
          throw Object.assign(new Error('Сеанс интерфейса сменился'), { code: 'session_changed' });
        }
        if (ctl.signal.aborted) throw new Error(`команда: нет ответа за ${deadlineMs / 1000} с`);
        throw e;
      } finally {
        clearTimeout(timer);
      }
    },
    stats: () => ({ kind: 'backend', session, position, ready, hello: hello ? { gui: hello.gui, room: hello.room } : null,
      ...stats }),
  };
}
