// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Связь окна с воркером контура 1 (world/link.js): исключение в живом воркере его не гасит; сторож «жив?» перезапускает
// молчащий воркер только после трёх вопросов без ответа и только пока окно на экране; в любой момент жив один воркер.
// Запуск: node tests/frontend/link.test.mjs
import { createLink } from '../../modules/gui/frontend/src/world/link.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

// ручное время: таймеры и интервалы крутит тест
let interval = null;
const timeouts = [];
const env = {
  setTimeout: (fn) => { timeouts.push(fn); return timeouts.length; }, clearTimeout: (t) => { timeouts[t - 1] = null; },
  setInterval: (fn) => { interval = fn; return 1; },
  visible: () => shown, onVisibility: (fn) => { visibility = fn; },
  report: (text) => reports.push(text),
  makeWorker: () => { const w = fakeWorker(); workers.push(w); return w; },
};
let shown = true, visibility = null;
const reports = [], workers = [];
function fakeWorker() {
  const w = { alive: true, silent: false, got: [], onmessage: null, onerror: null };
  w.postMessage = (m) => {
    if (!w.alive) throw new Error('postMessage погашенному');
    w.got.push(m);
    if (w.silent) return;
    if (m.type === 'hello') w.reply({ type: 'hello' });
    if (m.type === 'ping') w.reply({ type: 'pong', n: m.n });
  };
  w.reply = (data) => { if (w.alive) w.onmessage({ data }); };
  w.terminate = () => { w.alive = false; };
  return w;
}
const alive = () => workers.filter((w) => w.alive).length;

const link = createLink(env);
const got = [];
link.onMessage((m) => got.push(m));
let restarted = 0;
link.onRestart(() => { restarted++; link.send({ type: 'start' }); });
check(link.mode === 'worker' && workers.length === 1, 'воркер ответил на hello — путь выбран');

// исключение в живом воркере — в консоль, воркер жив
workers[0].onerror({ message: 'boom', filename: 'core.js', lineno: 7, colno: 3 });
check(workers[0].alive && link.workerErrors === 1 && /boom.*core\.js:7:3/.test(reports[0]), 'исключение живого воркера: показано с местом, воркер не погашен', reports);

// отвечает — сколько угодно тактов, перезапуска нет
for (let i = 0; i < 10; i++) interval();
check(link.restarts === 0 && alive() === 1, 'отвечающий воркер не перезапускается');

// замолчал, но окно скрыто — не считается
workers[0].silent = true;
shown = false;
for (let i = 0; i < 10; i++) interval();
check(link.restarts === 0, 'скрытое окно: молчание не считается');

// на экране: два вопроса без ответа — ещё жив; ответ сбрасывает счёт
shown = true; visibility();
interval(); interval();
workers[0].reply({ type: 'pong', n: 0 });
interval(); interval(); interval();
check(link.restarts === 0, 'запоздалый ответ — счёт заново');

// три без ответа — перезапуск: старый погашен раньше нового, жив один
interval();
check(link.restarts === 1 && alive() === 1 && !workers[0].alive && workers.length === 2, 'три вопроса без ответа — перезапуск, жив один воркер');
check(restarted === 1 && workers[1].got.some((m) => m.type === 'start'), 'подписчики перезапуска отдали новому воркеру своё');

// поздний ответ погашенного — не доходит; сообщения — новому
link.send({ type: 'x' });
check(workers[1].got.some((m) => m.type === 'x'), 'после перезапуска окно говорит с новым');
workers[1].reply({ type: 'pack' });
check(got.length === 1 && got[0].type === 'pack', 'сообщения нового — окну');

// новый тоже молчит — следующий перезапуск не раньше трёх вопросов
workers[1].silent = true;
interval(); interval(); interval();
check(link.restarts === 1, 'новый молчит — не раньше трёх вопросов');
interval();
check(link.restarts === 2 && alive() === 1, 'и снова один воркер');

if (failed) { console.log(`\n${failed} проверок не прошло`); process.exit(1); }
console.log('\nвсе проверки прошли');
