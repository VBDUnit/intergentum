// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Порт задаёт хозяин документа. Вне приложения остаются только родные события.
const ports = new WeakMap();

export function setInputPort(doc, port) {
  if (port) ports.set(doc, port);
  else ports.delete(doc);
}

export function inputPort(doc) { return ports.get(doc); }

// Сохраняем единицы до выбора адресата. Размер страницы задаёт
// скроллер с учётом собственных заслонок.
export function wheelUnit(e, line, page) {
  return e.deltaMode === 1 ? line : e.deltaMode === 2 ? page : 1;
}

export function editableAt(target) {
  return target?.closest?.('textarea,[contenteditable="true"],[contenteditable="plaintext-only"]');
}

export function scrollEditable(e) {
  const field = editableAt(e.target);
  if (!field) return false;
  // DOM оставляет прокрутку браузеру. Дополнительный указатель
  // меняет только позицию, без фокуса и имитации события.
  if (typeof e.pointerId === 'object') {
    const line = e.deltaMode === 1 ? parseFloat(getComputedStyle(field).lineHeight) || 16 : 1;
    field.scrollTop += e.deltaY * wheelUnit(e, line, field.clientHeight);
  }
  return true;
}

export function bindInputTarget(node, key) {
  ports.get(node.ownerDocument)?.bindTarget?.(node, key);
}

// Без ключа фокусом по-прежнему управляет браузер. Дополнительные
// указатели не меняют activeElement, порядок Tab и системное выделение.
export function bindControl(ctrl, node, handlers) {
  const doc = node.ownerDocument;
  const surface = ports.get(doc)?.register(node, {
    ...handlers,
    focusWithin(key, target, boundary) {
      if (boundary) node.toggleAttribute('data-pointer-focus', !!target);
      handlers.focusWithin?.(key, target, boundary);
    },
  });
  const native = () => doc?.activeElement === node;
  ctrl.focus = key => key == null ? node.focus() : !!surface?.focus(key);
  ctrl.blur = key => key == null ? node.blur() : !!surface?.blur(key);
  ctrl.hasFocus = key => key == null ? native() : !!surface?.hasFocus(key);
  ctrl.hasFocusWithin = key => key == null ? node.contains(doc.activeElement) : !!surface?.hasFocusWithin(key);
  ctrl.focusedBy = () => surface?.focusedBy() || [];
  ctrl.hasAnyFocus = () => native() || ctrl.focusedBy().length > 0;
  return surface;
}

export function bindAction(node, activate, enabled, ctrl = {}) {
  // Нативный click уже объединяет активацию мышью, клавиатурой и средствами
  // доступности. Другие источники вызывают ту же операцию непосредственно.
  node.addEventListener('click', activate);
  const hovers = new Set();
  const paint = () => {
    node.toggleAttribute?.('data-pointer-hover', !!hovers.size);
    node.toggleAttribute?.('data-pointer-press', !!presses.size);
  };
  const presses = new Map();
  function matches(e) {
    const start = presses.get(e.pointerId);
    return start && Math.hypot(e.clientX - start.clientX, e.clientY - start.clientY) <= 4;
  }
  const surface = bindControl(ctrl, node, {
    focusable: enabled,
    pointerenter(e) { if (e.pointerType !== 'touch') hovers.add(e.pointerId); paint(); },
    pointerleave(e) { hovers.delete(e.pointerId); paint(); },
    key(e) {
      if (!enabled() || e.type !== 'keydown' || !['Enter', 'Space'].includes(e.code)) return false;
      if (!e.repeat) activate(e);
      return true;
    },
    pointerdown(e) {
      if (e.button !== 0 || !enabled()) return false;
      presses.set(e.pointerId, e); paint();
      return true;
    },
    pointermove(e) {
      if (!matches(e) || !(e.buttons & 1)) { presses.delete(e.pointerId); paint(); }
    },
    pointercancel(e) { presses.delete(e.pointerId); paint(); },
    pointerup(e) {
      const fire = matches(e) && e.button === 0 && node.contains(e.target);
      presses.delete(e.pointerId); paint();
      if (fire && enabled()) activate(e);
    },
    reset() { presses.clear(); hovers.clear(); paint(); },
  });
  return () => {
    surface?.close();
    node.removeEventListener('click', activate);
  };
}
