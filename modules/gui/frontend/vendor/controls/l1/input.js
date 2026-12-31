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

// Вложенная область на границе отдаёт колесо предку.
// Штатное колесо по-прежнему обрабатывает браузер.
export function bindScroll(node, accept) {
  return inputPort(node.ownerDocument)?.register(node, {
    observe: true,
    wheel(e) {
      if (accept && !accept(e)) return true;
      const line = e.deltaMode === 1 ? parseFloat(getComputedStyle(node).lineHeight) || 16 : 1;
      const x = node.scrollLeft, y = node.scrollTop;
      if (e.deltaY) node.scrollTop += e.deltaY * wheelUnit(e, line, node.clientHeight);
      if (e.deltaX) node.scrollLeft += e.deltaX * wheelUnit(e, line, node.clientWidth);
      return x !== node.scrollLeft || y !== node.scrollTop;
    },
  });
}

export function editableAt(target) {
  return target?.closest?.('textarea,.ctrl-composer__body,[contenteditable="true"],[contenteditable="plaintext-only"]');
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

export function pointerKey(event) {
  return typeof event.pointerId === 'object' ? event.pointerId : null;
}

export function popupOwner(owner, event) {
  const key = pointerKey(event);
  return owner === key || !!(owner?.temporary && key?.temporary &&
    key.source === owner.source && key.device === owner.device);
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
  if (!ctrl) return surface;
  const native = () => doc?.activeElement === node;
  ctrl.focus = key => key == null ? node.focus() : !!surface?.focus(key);
  ctrl.blur = key => key == null ? node.blur() : !!surface?.blur(key);
  ctrl.hasFocus = key => key == null ? native() : !!surface?.hasFocus(key);
  ctrl.hasFocusWithin = key => key == null ? node.contains(doc.activeElement) : !!surface?.hasFocusWithin(key);
  ctrl.focusedBy = () => surface?.focusedBy() || [];
  ctrl.hasAnyFocus = () => native() || ctrl.focusedBy().length > 0;
  return surface;
}

// Состояние появляется при первом наведении, в том числе у пузыря
// с несколькими вложенными действиями. Уход снимает только свой ключ.
export function pointerHover(node) {
  let keys;
  return {
    pointerenter(e) {
      if (e.pointerType === 'touch') return;
      (keys ??= new Set()).add(e.pointerId);
      node.toggleAttribute('data-pointer-hover', true);
    },
    pointerleave(e) {
      if (keys?.delete(e.pointerId) && !keys.size) {
        keys = null;
        node.removeAttribute('data-pointer-hover');
      }
    },
    reset() {
      if (keys) node.removeAttribute('data-pointer-hover');
      keys = null;
    },
  };
}

export function bindAction(node, activate, enabled, ctrl, options = {}) {
  // У DOM собственный click (включая клавиатуру и средства доступности).
  // Остальные источники вызывают ту же операцию без искусственного click.
  const allowed = e => enabled() && options.accept?.(e) !== false;
  const click = e => { if (allowed(e)) activate(e); };
  const twice = e => { if (allowed(e)) options.double(e); };
  const middle = e => { if (e.button === 1 && allowed(e)) options.middle(e); };
  node.addEventListener('click', click);
  if (options.double) node.addEventListener('dblclick', twice);
  if (options.middle) node.addEventListener('auxclick', middle);
  const hover = pointerHover(node);
  let presses, previous;
  function matches(e) {
    const start = presses?.get(e.pointerId);
    return start && (!options.target || options.target(e) === options.target(start)) && Math.hypot(e.clientX - start.clientX, e.clientY - start.clientY) <= 4;
  }
  function release(e) {
    if (presses?.delete(e.pointerId) && !presses.size) {
      presses = null;
      node.removeAttribute('data-pointer-press');
    }
  }
  const surface = bindControl(ctrl, node, {
    preserveFocus: options.preserveFocus,
    focusWithin: options.focusWithin,
    focusable: () => !options.preserveFocus && enabled(),
    pointerenter(e) {
      if (!allowed(e)) return;
      hover.pointerenter(e);
      options.enter?.(e);
    },
    pointerleave(e) {
      previous?.delete(e.pointerId);
      hover.pointerleave(e);
      options.leave?.(e);
    },
    key(e) {
      if (e.type !== 'keydown' || !allowed(e)) return false;
      if (options.key?.(e)) return true;
      if (!['Enter', 'Space'].includes(e.code)) return false;
      if (!e.repeat) activate(e);
      return true;
    },
    pointerdown(e) {
      if (e.button !== 0) {
        previous?.delete(e.pointerId);
        if (e.button !== 1 || !options.middle) return false;
      }
      if (!allowed(e)) return false;
      (presses ??= new Map()).set(e.pointerId, e);
      node.toggleAttribute('data-pointer-press', true);
      return true;
    },
    wheel: options.wheel,
    pointermove(e) {
      if (options.move && allowed(e)) options.move(e);
      const start = presses?.get(e.pointerId);
      if (start && (!matches(e) || !(e.buttons & (start.button === 1 ? 4 : 1)))) {
        previous?.delete(e.pointerId);
        release(e);
      }
    },
    pointercancel(e) { previous?.delete(e.pointerId); release(e); },
    pointerup(e) {
      const fire = matches(e) && e.button === presses.get(e.pointerId).button && node.contains(e.target);
      release(e);
      const last = previous?.get(e.pointerId);
      previous?.delete(e.pointerId);
      if (!fire || !allowed(e)) return;
      if (e.button === 1) { options.middle(e); return; }
      // Как в TreeView, серия действует только у своего указателя.
      // Браузер считает штатные двойные щелчки сам.
      const pair = last && e.timeStamp - last.time <= 500 &&
        Math.abs(e.clientX - last.x) <= 6 && Math.abs(e.clientY - last.y) <= 6;
      if (options.double && !pair && !e.pointerId.temporary) {
        (previous ??= new WeakMap()).set(e.pointerId, {time: e.timeStamp, x: e.clientX, y: e.clientY});
      }
      if (pair) { activate(e, true); twice(e); }
      else activate(e);
    },
    reset() {
      hover.reset();
      if (presses) node.removeAttribute('data-pointer-press');
      presses = null;
      previous = null;
      options.reset?.();
    },
  });
  return {
    cancelPresses(reason) {
      if (presses) for (const id of presses.keys()) surface.cancelPointer(id, reason);
    },
    cancel(reason) { surface?.cancel(reason); },
    close() {
      surface?.close();
      node.removeEventListener('click', click);
      if (options.double) node.removeEventListener('dblclick', twice);
      if (options.middle) node.removeEventListener('auxclick', middle);
    },
  };
}
