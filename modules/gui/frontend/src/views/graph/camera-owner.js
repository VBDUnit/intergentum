// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЧЕЛОВЕК ВЗЯЛСЯ ЗА ГРАФ — одна дверь (21.10.2026, к режиссёру): камеру или ноды трогает человек — автоматика камеры
   (режиссёр) уступает ему и замолкает.

   Что считается «взялся» (владелец, 21.10.2026: режиссёр мешает, когда работаешь с нодой; ложных выключений быть не
   должно):
   - навигация камеры — ввод в движке (engine.onCameraUser, Д-28 / Д-29; у движка один обработчик — держит только этот
     модуль): колесо, щипок, перелёт — всегда; пан — от NAV_PX (щелчок с дрожанием мыши — не навигация);
   - команды интерфейса, двигающие камеру (перелёт к ноде, общий план, упорядочить) — graph-view зовёт userMoved();
   - работа с НОДОЙ: нажатие на нарисованную карточку (перенос, ресайз, выделение текста, щелчок в содержимом) и колесо
     над ней (листает ленту) — какая карточка под точкой, знает движок (engine.nodeAt, Д-34: только нарисованные
     карточки; узелки и комнаты — нет);
   - ввод с клавиатуры, когда фокус внутри графа (пишет в поле ноды).
   НЕ считается: наведение и движение мыши, щелчок по пустому полю без сдвига, подсказки, всё вне графа (полоса кнопок,
   панели, палитры).

   Слушатели — на хосте графа, в фазе захвата, пассивные (ничего не отменяют и не задерживают ввод).

   Подписчику — вид: 'nav' (навигация камеры, команды интерфейса) или 'node' (работа с карточкой, ввод). Различает
   режиссёр: пока он стоит на GUI неподвижно, работа с ней ему не помеха (director.js, «Только GUI»).

   createCameraOwner(engine, host) → { onUser(fn(kind)), userMoved(kind = 'nav'), destroy() } */

const NAV_PX = 8;          // пан короче — дрожание щелчка, не навигация

// info жеста движка (Д-29): { kind, phase, dx, dy, zoom } — dx/dy накоплены с начала жеста
export const isNavigation = (info) => !info || info.kind !== 'pan' || Math.hypot(info.dx || 0, info.dy || 0) >= NAV_PX;

export function createCameraOwner(engine, host) {
  const subs = new Set();
  const userMoved = (kind) => { const k = kind === 'node' ? 'node' : 'nav'; for (const fn of [...subs]) { try { fn(k); } catch (e) { console.error('[камера] подписчик упал:', e); } } };
  engine.onCameraUser = (info) => { if (isNavigation(info)) userMoved('nav'); };

  // карточка под точкой экрана (px хоста) — значит, человек работает с нодой
  const onNode = (e) => {
    if (!host || typeof engine.nodeAt !== 'function') return false;
    const r = host.getBoundingClientRect();
    return engine.nodeAt(e.clientX - r.left, e.clientY - r.top) !== null;
  };
  const onDown = (e) => { if (onNode(e)) userMoved('node'); };
  const onWheel = (e) => { if (onNode(e)) userMoved('node'); };
  const onKey = (e) => {
    if (e.key === 'Shift' || e.key === 'Control' || e.key === 'Alt' || e.key === 'Meta') return;   // одни модификаторы — не ввод
    const a = document.activeElement;
    if (a && a !== document.body && host && host.contains(a)) userMoved('node');
  };
  const opt = { capture: true, passive: true };
  if (host) {
    host.addEventListener('pointerdown', onDown, opt);
    host.addEventListener('wheel', onWheel, opt);
    host.addEventListener('keydown', onKey, opt);
  }

  return {
    onUser(fn) { subs.add(fn); return () => subs.delete(fn); },
    userMoved,
    destroy() {
      subs.clear(); engine.onCameraUser = null;
      if (host) { host.removeEventListener('pointerdown', onDown, opt); host.removeEventListener('wheel', onWheel, opt); host.removeEventListener('keydown', onKey, opt); }
    },
  };
}
