// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* БЛИК ИКОНОК ОБОЛОЧКИ — одна волна через все цветные значки (владелец, 20.10.2026; как сияние заголовка Ambiknight).

   Как устроено (дёшево для браузера):
   - у каждого значка внутри — полоса-градиент (::after в app.css, «Иконки оболочки»), обрезанная маской значка;
   - полоса едет сдвигом transform: такую анимацию ведёт компоновщик браузера (видеокарта) — ни пересчёта стилей, ни
     перерисовки, ни работы главного потока на кадр; рисуется полоса один раз;
   - чтобы это была ОДНА волна слева направо, а не все значки разом, у значка свой сдвиг во времени —
     animation-delay по его месту на экране: волна доходит до значка правее позже. Сдвиги считает этот модуль, один на
     приложение: при появлении значка и когда меняется ширина полос (кнопки появились / пропали, окно изменилось) —
     один проход за кадр;
   - скрытая вкладка — браузер анимацию не крутит; prefers-reduced-motion — блика нет (app.css).

   Скорость и период — константы ниже, они же в app.css (--sheen-*): там их читает анимация. */

const SPEED = 64;          // px/с — скорость волны (владелец: «раз в 10 медленнее» прежних ~640)
const PERIOD_S = 60;       // с — период: проход через экран + пауза (путь за период = SPEED·PERIOD_S, см. app.css)

const icons = new Set();
let queued = false;
const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => schedule()) : null;
const watched = new WeakSet();

function pass() {
  queued = false;
  for (const i of icons) {
    if (!i.isConnected) { icons.delete(i); continue; }
    const x = i.getBoundingClientRect().left;
    // волна у левого края окна в момент 0; до значка в x она идёт x / SPEED секунд — отрицательная задержка той же фазы
    const lag = (x / SPEED) % PERIOD_S;
    i.style.setProperty('--sheen-delay', (lag - PERIOD_S).toFixed(3) + 's');
    const bar = i.parentElement && i.parentElement.parentElement;   // слот полосы: его ширина меняется с набором кнопок
    if (ro && bar && !watched.has(bar)) { watched.add(bar); ro.observe(bar); }
  }
}
function schedule() { if (!queued) { queued = true; requestAnimationFrame(pass); } }
if (typeof window !== 'undefined') window.addEventListener('resize', schedule);

/* Значок кнопки (span .shell-btn__icon) — в волну. */
export function addSheen(icon) { icons.add(icon); schedule(); }
