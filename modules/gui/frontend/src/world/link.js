// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Связь главного потока с ядром контура 1. Обычно — настоящий воркер; если воркер не поднялся (песочница,
// политика безопасности — это выясняется только асинхронно), тот же core.js запускается в главном потоке
// с асинхронной доставкой сообщений. Остальной код о разнице не знает: send(msg), onMessage(fn), mode.
//
// Пока не ясно, жив ли воркер, сообщения копятся и после выбора пути отправляются туда.
//
// Сторож воркера. Раз в PING_MS окно спрашивает воркер «жив?» (ping), воркер отвечает сразу из своей обёртки
// (worker.js, мимо очереди кадров) — ответ опаздывает, только если цикл событий воркера стоит или воркера нет.
// Мёртвым воркер считается после PING_MISSES вопросов подряд без ответа, и только пока окно на экране: у скрытой
// вкладки браузер вправе заморозить воркер, вопросы тогда не считаются, а при возвращении счёт начинается заново.
// Перезапуск: старый воркер гасится (terminate синхронен — после него старый не пришлёт ничего), только потом
// создаётся новый; два воркера одновременно не живут. Подписчики onRestart (зеркало, канал команд) заново
// отдают новому воркеру то, что знал старый (источник, подписки), и снимают ожидания старого.
//
// Неперехваченное исключение внутри живого воркера его не убивает (цикл событий воркера идёт дальше) — окно пишет
// его в консоль с местом и считает; гасить воркер за него нельзя: так он умирал молча, а окно об этом не знало.

// Сколько ждать, пока воркер загрузит свой граф модулей и ответит. В песочнице артефакта загрузка модулей бывает
// медленной: 2 с не хватило (стенд ушёл в главный поток с «воркер не ответил»). Ошибку загрузки ловит onerror сразу;
// таймаут — только на случай, когда воркер молча висит.
const HELLO_TIMEOUT_MS = 10000;
const PING_MS = 5000;
const PING_MISSES = 3;

// env — для тестов: makeWorker, setTimeout/clearTimeout, setInterval/clearInterval, visible() → bool,
// onVisibility(fn), importCore() → Promise<{createCore}>, report(текст) — консоль
export function createLink(env = {}) {
  const makeWorker = env.makeWorker || (() => new Worker(new URL('./worker.js', import.meta.url), { type: 'module' }));
  const timers = {
    set: env.setTimeout || ((fn, ms) => setTimeout(fn, ms)), clear: env.clearTimeout || ((t) => clearTimeout(t)),
    every: env.setInterval || ((fn, ms) => setInterval(fn, ms)),
  };
  const visible = env.visible || (() => typeof document === 'undefined' || document.visibilityState === 'visible');
  const onVisibility = env.onVisibility
    || ((fn) => { if (typeof document !== 'undefined') document.addEventListener('visibilitychange', fn); });
  const importCore = env.importCore || (() => import('./core.js'));
  const report = env.report || ((text) => console.error(text));

  let handler = () => {};
  let target = null;                 // (msg) => void после выбора пути
  const queue = [];
  const restartWatchers = new Set();
  const link = {
    mode: 'pending', reason: '', restarts: 0, workerErrors: 0,
    send(msg) { if (target) target(msg); else queue.push(msg); },
    onMessage(fn) { handler = fn; },
    // fn() — воркер перезапущен: новый не знает ничего, ожидания старого не сбудутся
    onRestart(fn) { restartWatchers.add(fn); return () => restartWatchers.delete(fn); },
  };
  const settle = (mode, send, reason = '') => {
    if (target) return;
    link.mode = mode; link.reason = reason; target = send;
    for (const m of queue.splice(0)) send(m);
  };

  let worker = null;
  let asked = 0, missed = 0;         // сторож: номер вопроса «жив?», вопросов подряд без ответа
  try {
    worker = makeWorker();
  } catch (e) {
    inline(String(e.message || e));
    return link;
  }
  const timer = timers.set(() => { worker.terminate(); inline('воркер не ответил'); }, HELLO_TIMEOUT_MS);
  attach(worker, (w) => {
    timers.clear(timer);
    settle('worker', (m) => worker.postMessage(m));   // текущему: после перезапуска — новому
    watch();
  }, (e) => { timers.clear(timer); worker.terminate(); inline(e.message || 'ошибка загрузки воркера'); });
  worker.postMessage({ type: 'hello' });
  return link;

  // onHello(w) — воркер ответил на hello; onLoadError(e) — ошибка до hello (воркер не загрузился)
  function attach(w, onHello, onLoadError) {
    let ready = false;
    w.onerror = (e) => {
      if (!ready) { onLoadError(e); return; }
      // исключение в живом воркере: не гасим, показываем с местом
      link.workerErrors++;
      const at = e.filename ? ` (${e.filename}:${e.lineno}:${e.colno})` : '';
      report(`[воркер] неперехваченное исключение: ${e.message || 'без текста'}${at}`);
    };
    w.onmessage = (e) => {
      if (w !== worker) return;                    // поздний от погашенного — не наш
      const d = e.data;
      if (d && d.type === 'pong') { missed = 0; return; }   // любой ответ — цикл событий воркера идёт
      if (d && d.type === 'hello') { if (!ready) { ready = true; onHello(w); } return; }
      handler(d);
    };
  }

  // --- сторож ----------------------------------------------------------------------------------------------------

  function watch() {
    onVisibility(() => { missed = 0; });
    timers.every(() => {
      if (!visible()) { missed = 0; return; }
      if (missed >= PING_MISSES) { restart(); return; }
      missed++;
      worker.postMessage({ type: 'ping', n: ++asked });
    }, PING_MS);
  }

  function restart() {
    const old = worker;
    old.terminate();
    link.restarts++;
    report(`[воркер] не отвечал ${PING_MISSES * PING_MS / 1000} с — перезапущен (раз ${link.restarts})`);
    missed = 0;
    try {
      worker = makeWorker();
    } catch (e) {
      report(`[воркер] новый не создан: ${e.message || e} — следующая попытка через ${PING_MISSES * PING_MS / 1000} с`);
      worker = { postMessage() {}, terminate() {} };
      return;
    }
    const w = worker;
    // ошибка загрузки нового — то же, что молчание: сторож попробует снова (в главный поток посреди работы не уходим)
    attach(w, () => {}, (e) => report(`[воркер] новый не загрузился: ${e.message || 'без текста'}`));
    w.postMessage({ type: 'hello' });
    for (const fn of restartWatchers) fn();
  }

  function inline(reason) {
    if (target) return;
    importCore().then(({ createCore }) => {
      const core = createCore((msg) => timers.set(() => handler(msg), 0));
      settle('inline', (m) => timers.set(() => core.onMessage(m), 0), reason);
    });
  }
}
