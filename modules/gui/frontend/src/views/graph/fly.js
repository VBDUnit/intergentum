// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВРЕМЯ ПЕРЕЛЁТА КАМЕРЫ К ТЕЛУ — одно правило для всех перелётов к одной ноде (владелец, 13.10.2026): по длине пути.
   Быстрый перелёт на большое расстояние непонятен (всё мелькает) и тяжёл (скачок кадра — показать / спрятать гору нод).
   Путь — в экранах (диагоналях видимой области, без закрытого панелью) при текущем масштабе: PER_SCREEN с на экран,
   в пределах [MIN, MAX]. Где тела не знаем — FLY_SEC.

   flySecTo(engine, host, i) → секунды. Кто зовёт: перелёт по стрелке к дальней ноде (links-layer.js), 'open' —
   двойной щелчок в дереве, по вкладке панели, «Показать в графе» (graph-view.js). */

export const FLY_SEC = 0.6;
const PER_SCREEN = 0.35, MIN = 0.5, MAX = 3;

export function flySecTo(engine, host, i) {
  const r = engine.screenRectOf(i);
  if (!r) return FLY_SEC;
  const ins = engine.getViewInsets();
  const vw = host.clientWidth - ins.left - ins.right, vh = host.clientHeight - ins.top - ins.bottom;
  const cx = ins.left + vw / 2, cy = ins.top + vh / 2;
  const screens = Math.hypot(r.x + r.w / 2 - cx, r.y + r.h / 2 - cy) / Math.max(1, Math.hypot(vw, vh));
  return Math.min(MAX, Math.max(MIN, screens * PER_SCREEN));
}
