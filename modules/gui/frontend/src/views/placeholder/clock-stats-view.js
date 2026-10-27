// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИБОРЫ ЧАСОВ — вкладка консоли.

   Показывает, как живёт глобальный такт: сколько тактов прошло, сколько длился последний, в каком режиме часы
   (кадр / таймер / сон), когда каждый подписчик хочет следующий такт, и что сейчас в шине. Нужно, чтобы глазами
   проверить главное обещание каркаса: в покое приложение почти не работает.

   Само обновляется дважды в секунду и только пока видно (nextDueMs = 500 мс), то есть само не мешает уснуть
   надолго: в покое часы просыпаются ради него раз в 500 мс. */

import { Clock, clockStats } from '../../core/clock.js';
import { Bus } from '../../core/bus.js';

const PERIOD_MS = 500;

function fmtDue(d) { return d === Infinity ? 'сон' : d <= 20 ? 'кадр' : Math.round(d) + ' мс'; }
function fmtRef(v) { return v ? v.kind + ' ' + v.id : '—'; }

export const CLOCK_TITLE = 'Часы';   // прибор для разработки — не переводится

export function createClockStatsView() {
  let el = null, off = null, visible = false, last = 0, framesAt = 0, framesPrev = 0, rate = 0;
  return {
    mount(host) {
      el = document.createElement('pre');
      el.className = 'clock-stats';
      host.appendChild(el);
      off = Clock.add({
        name: 'clock-stats',
        order: 40,
        tick(now) {
          if (!visible || now - last < PERIOD_MS) return;
          const dt = (now - framesAt) / 1000;
          if (framesAt) rate = (clockStats.frames - framesPrev) / dt;
          framesAt = now; framesPrev = clockStats.frames; last = now;
          const lines = [
            'такты: ' + clockStats.frames + '   ~' + rate.toFixed(0) + '/с   последний ' + clockStats.lastMs.toFixed(2) + ' мс',
            'дальше: ' + clockStats.mode + ' (' + fmtDue(clockStats.nextDueMs) + ')',
          ];
          for (const name in clockStats.perSub) {
            const s = clockStats.perSub[name];
            lines.push('  ' + name.padEnd(12) + ' ' + s.ms.toFixed(2).padStart(6) + ' мс   хочет: ' + fmtDue(s.due));
          }
          lines.push('шина: наведено ' + fmtRef(Bus.get('hovered')) + ' · выделено ' + fmtRef(Bus.get('selected')));
          el.textContent = lines.join('\n');
        },
        nextDueMs(now) { return visible ? Math.max(0, PERIOD_MS - (now - last)) : Infinity; },
      });
    },
    onShow() { visible = true; last = 0; Clock.wake(); },
    onHide() { visible = false; },
    unmount() { if (off) off(); if (el && el.parentNode) el.parentNode.removeChild(el); el = null; },
  };
}
