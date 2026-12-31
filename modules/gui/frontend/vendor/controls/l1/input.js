// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Порт задаёт хозяин документа. Вне приложения остаются только родные события.
const ports = new WeakMap();

export function setInputPort(doc, port) {
  if (port) ports.set(doc, port);
  else ports.delete(doc);
}

export function bindInputTarget(node, key) {
  ports.get(node.ownerDocument)?.bindTarget?.(node, key);
}

export function bindAction(node, activate, enabled) {
  // Нативный click уже объединяет активацию мышью, клавиатурой и средствами
  // доступности. Другие источники вызывают ту же операцию непосредственно.
  node.addEventListener('click', activate);
  const port = ports.get(node.ownerDocument);
  const presses = new Map();
  function matches(e) {
    const start = presses.get(e.pointerId);
    return start && Math.hypot(e.clientX - start.clientX, e.clientY - start.clientY) <= 4;
  }
  const surface = port?.register(node, {
    pointerdown(e) {
      if (e.button !== 0 || !enabled()) return false;
      presses.set(e.pointerId, e);
      return true;
    },
    pointermove(e) {
      if (!matches(e) || !(e.buttons & 1)) presses.delete(e.pointerId);
    },
    pointercancel(e) { presses.delete(e.pointerId); },
    pointerup(e) {
      const fire = matches(e) && e.button === 0 && node.contains(e.target);
      presses.delete(e.pointerId);
      if (fire && enabled()) activate(e);
    },
    reset() { presses.clear(); },
  });
  return () => {
    surface?.close();
    node.removeEventListener('click', activate);
  };
}
