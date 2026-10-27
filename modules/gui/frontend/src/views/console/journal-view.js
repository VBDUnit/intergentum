// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИБОР «ЖУРНАЛ» — события контура 1 (I-кадры, разрывы, аномалии, ошибки) и оповещения ядра из кадров.
   Последние записи сверху. */

import { instrumentView, el } from './instrument.js';

const SHOW = 200;
const hhmmss = (t) => new Date(t).toTimeString().slice(0, 8);

export const JOURNAL_TITLE = 'Журнал';   // прибор для разработки — не переводится

export const createJournalView = instrumentView({
  name: 'inst-journal', period: 500,
  mount(host, ctx) {
    const text = el('pre', 'inst-text inst-scroll');
    host.appendChild(text);
    return { mirror: ctx.mirror, text, seen: -1 };
  },
  render(now, s) {
    const m = s.mirror;
    const stamp = m.log.length * 100000 + m.notifications.length;
    if (stamp === s.seen) return;
    s.seen = stamp;
    const rows = [];
    for (const e of m.log.slice(-SHOW)) rows.push({ t: e.t, line: `${hhmmss(e.t)}  ${e.level.padEnd(5)}  ${e.text}` });
    for (const n of m.notifications.slice(-SHOW)) {
      const t = n.time != null ? Number(n.time) / 1000 : 0;
      rows.push({ t, line: `${hhmmss(t)}  ядро   ${n.level} ${n.code} [${n.source}] ${n.payload}` });
    }
    rows.sort((a, b) => b.t - a.t);
    s.text.textContent = rows.slice(0, SHOW).map((r) => r.line).join('\n') || 'пусто';
  },
});
