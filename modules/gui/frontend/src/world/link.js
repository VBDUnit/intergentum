// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Связь главного потока с ядром контура 1. Обычно — настоящий воркер; если воркер не поднялся (песочница,
// политика безопасности — это выясняется только асинхронно), тот же core.js запускается в главном потоке
// с асинхронной доставкой сообщений. Остальной код о разнице не знает: send(msg), onMessage(fn), mode.
//
// Пока не ясно, жив ли воркер, сообщения копятся и после выбора пути отправляются туда.

// Сколько ждать, пока воркер загрузит свой граф модулей и ответит. В песочнице артефакта загрузка модулей бывает
// медленной: 2 с не хватило (стенд ушёл в главный поток с «воркер не ответил»). Ошибку загрузки ловит onerror сразу;
// таймаут — только на случай, когда воркер молча висит.
const HELLO_TIMEOUT_MS = 10000;

export function createLink() {
  let handler = () => {};
  let target = null;                 // (msg) => void после выбора пути
  const queue = [];
  const link = {
    mode: 'pending', reason: '',
    send(msg) { if (target) target(msg); else queue.push(msg); },
    onMessage(fn) { handler = fn; },
  };
  const settle = (mode, send, reason = '') => {
    if (target) return;
    link.mode = mode; link.reason = reason; target = send;
    for (const m of queue.splice(0)) send(m);
  };

  let worker = null;
  try {
    worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
  } catch (e) {
    inline(String(e.message || e));
    return link;
  }
  const timer = setTimeout(() => { worker.terminate(); inline('воркер не ответил'); }, HELLO_TIMEOUT_MS);
  worker.onerror = (e) => { clearTimeout(timer); worker.terminate(); inline(e.message || 'ошибка загрузки воркера'); };
  worker.onmessage = (e) => {
    if (e.data && e.data.type === 'hello') { clearTimeout(timer); settle('worker', (m) => worker.postMessage(m)); return; }
    handler(e.data);
  };
  worker.postMessage({ type: 'hello' });
  return link;

  function inline(reason) {
    if (target) return;
    import('./core.js').then(({ createCore }) => {
      const core = createCore((msg) => setTimeout(() => handler(msg), 0));
      settle('inline', (m) => setTimeout(() => core.onMessage(m), 0), reason);
    });
  }
}
