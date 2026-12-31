// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Один маршрутизатор на окно. DOM сам определяет цель и фазу, его исходное событие
// доходит до обработчика синхронно. Для остальных источников попадание определяет
// браузер, продолжение нажатия принадлежит поверхности, принявшей его начало.

import { pointerCursor } from './pointer-cursor.js';

const pointerTypes = new Set(['mouse', 'pen', 'touch']);
const keyEvents = new Set(['keydown', 'keyup', 'text', 'compositionstart', 'compositionupdate', 'compositionend']);
const pointerEvents = new Set(['pointerenter', 'pointerleave', 'pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'wheel']);

export function createInputRouter(win, wake, trackHover) {
  const doc = win.document;
  const surfaces = new Map(), sources = new Set(), held = new Map();
  const nativeWheel = {}, bindings = new WeakMap();
  const keys = new Set(), focused = new Map();
  const popups = new Map();
  let serial = 0, cursorNumber = 0, closed = false;

  function live(surface) {
    return surface && surfaces.get(surface.node) === surface && surface.node.isConnected !== false &&
      !surface.node.closest?.('[inert], [hidden]') && surface.handlers.alive?.() !== false;
  }

  function hit(target) {
    // Только предки верхнего видимого элемента. Не проходить сквозь панель или модальное окно.
    for (let node = target; node; node = node.parentNode) {
      const surface = surfaces.get(node);
      if (surface) return live(surface) ? surface : null;
    }
    return null;
  }

  // Строка может остаться в DOM, пока из пула в неё уже привязаны другие данные.
  // Даже при повторе того же ключа после unmount это новая привязка.
  function bindTarget(node, key) {
    const old = bindings.get(node);
    if (key != null && old?.key === key) return;
    if (key == null) bindings.delete(node);
    else bindings.set(node, { node, key });
    if (old) releaseFocus(cur => cur.binding === old);
    if (old) for (const press of [...held.values()]) {
      if (press.binding === old) cancel(press, 'binding');
    }
  }

  function bindingAt(target) {
    for (let node = target; node; node = node.parentNode) {
      const binding = bindings.get(node);
      if (binding) return binding;
    }
    return null;
  }

  // Один адрес на указатель. Путь сохраняется при входе, чтобы и после
  // изъятия узла из DOM уведомить прежних родителей о потере фокуса.
  function pathTo(node) {
    const path = [];
    for (; node; node = node.parentNode) {
      const surface = surfaces.get(node);
      if (surface) path.push(surface);
    }
    return path;
  }

  function available(surface) {
    if (!live(surface) || surface.handlers.focusable?.() === false) return false;
    const modal = doc.activeElement?.closest?.(':modal');
    return !modal || modal.contains(surface.node);
  }

  // Всплывающая область перехватывает клавиатуру своего указателя.
  // Адрес под ней сохраняется для возврата после Esc.
  function popup(key, handlers) {
    if (!keys.has(key) || !address(key)) return null;
    popups.get(key)?.close();
    popups.set(key, handlers);
    return () => { if (popups.get(key) === handlers) popups.delete(key); };
  }

  function moveFocus(key, surface, target = surface?.node, binding = bindingAt(target)) {
    if (!keys.has(key) || (surface && !available(surface))) return false;
    const prev = focused.get(key);
    if (prev?.surface === surface && prev?.binding === binding && prev?.target === target) return true;
    popups.get(key)?.close();
    const path = surface ? pathTo(surface.node) : [];
    if (surface) {
      const guards = [];
      for (const s of path) {
        const valid = s.handlers.guardFocus?.(target);
        if (valid) guards.push(valid);
      }
      focused.set(key, { surface, target, binding, path, guards });
    } else focused.delete(key);
    if (prev?.surface !== surface || prev?.binding !== binding) prev?.surface.handlers.unbind?.(key);
    for (const s of prev?.path || []) {
      if (path.includes(s)) continue;
      s.within.delete(key);
      s.handlers.focusWithin?.(key, null, !s.within.size);
    }
    for (const s of path) {
      const first = !s.within.size;
      s.within.add(key);
      // Переход между дочерними полями сохраняет родительский фокус.
      s.handlers.focusWithin?.(key, target, first);
    }
    return true;
  }

  function address(key) {
    const cur = focused.get(key);
    if (!cur) return null;
    if (available(cur.surface) && cur.target.isConnected !== false && cur.guards.every(valid => valid()) &&
        (!cur.binding || bindings.get(cur.binding.node) === cur.binding)) return cur.surface;
    moveFocus(key);
    return null;
  }

  function releaseFocus(matches) {
    for (const [key, cur] of [...focused]) if (matches(cur)) moveFocus(key);
  }

  function cancel(press, reason) {
    if (held.get(press.id) !== press) return;
    held.delete(press.id);
    const pointer = press.pointer;
    if (pointer) {
      pointer.cursor?.hide();
      trackHover?.(pointer.key, null);
      pointer.wait = press.number;
      if (focused.get(pointer.key)?.surface === press.surface) moveFocus(pointer.key);
    }
    try { press.surface.handlers.pointercancel?.(press.last, reason); }
    finally { if (pointer?.temporary) pointer.handle.close(); }
  }

  function resetSurface(surface, reason) {
    for (const press of [...held.values()]) if (press.surface === surface) cancel(press, reason);
    releaseFocus(cur => cur.path.includes(surface));
    for (const source of sources) source.detach(surface);
    surface.handlers.reset?.(reason);
  }

  function reset(reason) {
    for (const press of [...held.values()]) cancel(press, reason);
    releaseFocus(() => true);
    for (const source of sources) source.detach();
    for (const surface of surfaces.values()) surface.handlers.reset?.(reason);
  }

  function route(surface, e, pointer) {
    const id = e.pointerId, type = e.type, press = held.get(id);
    if (type === 'wheel') {
      if (!live(surface)) return false;
      surface.handlers.wheel?.(e, pointer?.key ?? nativeWheel);
      return true;
    }
    if (id == null) return false;
    if (type === 'pointerenter' || type === 'pointerleave') {
      if (live(surface)) surface.handlers[type]?.(e);
      return true;
    }
    // У каждого графа есть оконный обработчик up, но лишь один владеет этим нажатием.
    if (press && press.surface !== surface) return false;
    if (!press && type !== 'pointerdown' && type !== 'pointermove') return false;
    if (type === 'pointercancel' || type === 'lostpointercapture') {
      if (type === 'lostpointercapture' && !surface.handlers.captured?.(e)) return false;
      cancel(press, type === 'pointercancel' ? 'cancel' : 'lost');
      return true;
    }
    if (!live(surface) || (press && surface.handlers.valid?.(id) === false)) {
      if (press) cancel(press, 'target');
      return false;
    }
    if (type === 'pointerdown') {
      if (press || !e.buttons) return false;
      const next = { id, pointer, surface, number: ++serial, last: e, binding: bindingAt(e.target) };
      held.set(id, next);
      try {
        const role = surface.handlers.pointerdown?.(e, next.number);
        if (role === false) {
          held.delete(id);
          return false;
        }
        if (role?.bindTarget === false) next.binding = null;
      } catch (error) {
        cancel(next, 'error');
        throw error;
      }
    } else if (type === 'pointermove') {
      if (press && !e.buttons) { cancel(press, 'buttons0'); return false; }
      if (press) press.last = e;
      surface.handlers.pointermove?.(e);
    } else if (type === 'pointerup') {
      held.delete(id);
      surface.handlers.pointerup?.(e);
    } else return false;
    return true;
  }

  function register(node, handlers) {
    if (closed || surfaces.has(node) || node.ownerDocument && node.ownerDocument !== doc) {
      throw new Error('Invalid input surface');
    }
    const surface = { node, handlers, within: new Set() };
    surfaces.set(node, surface);
    return {
      focus: key => moveFocus(key, surface),
      blur: key => address(key) === surface && moveFocus(key),
      hasFocus: key => address(key) === surface,
      hasFocusWithin: key => !!address(key) && surface.within.has(key),
      focusedBy: () => [...surface.within].filter(key => address(key) === surface),
      native: e => route(surface, e, null),
      cancelPointer(id, reason) {
        const press = held.get(id);
        if (press?.surface === surface) cancel(press, reason);
      },
      cancel: reason => resetSurface(surface, reason),
      close() {
        if (surfaces.get(node) !== surface) return;
        surfaces.delete(node);
        resetSurface(surface, 'unmount');
      },
    };
  }

  // Дескриптор регистрации и есть поколение устройства. Старый send после
  // отключения не может попасть к новому устройству с тем же локальным номером.
  function connect() {
    if (closed) throw new Error('Input window closed');
    const generation = ++serial, devices = new Map(), keyboards = new Map(), pointers = new Map();
    let sequence = 0;
    function stamp(raw) {
      const seq = raw.sequence ?? sequence + 1;
      if (!Number.isSafeInteger(seq) || seq <= sequence || !sources.has(source)) return null;
      sequence = seq;
      return { ...raw, source: generation, sequence, timeStamp: win.performance.now(), order: ++serial };
    }

    function detach(surface) {
      for (const p of pointers.values()) {
        if (!surface || p.hover === surface) {
          p.cursor?.hide();
          trackHover?.(p.key, null);
          p.hover = null;
        }
        if (!surface) p.last = null;
      }
    }

    function remove(p, reason) {
      if (!pointers.delete(p.handle)) return;
      p.group.delete(p.key.id);
      if (!p.group.size) devices.delete(p.key.device);
      for (const kb of keyboards.values()) if (kb.pointer === p) kb.pointer = null;
      const press = held.get(p.key);
      if (press) cancel(press, reason);
      if (live(p.hover)) p.hover.handlers.pointerleave?.(p.last);
      moveFocus(p.key);
      keys.delete(p.key);
      trackHover?.(p.key, null);
      p.cursor?.hide();
      p.hover = p.last = null;
    }

    function pointer(id, { device = 0, pointerType = 'mouse', hover = pointerType === 'mouse' } = {}) {
      if (!sources.has(source) || id == null || !pointerTypes.has(pointerType)) throw new Error('Invalid pointer');
      const group = devices.get(device) || new Map();
      if (group.has(id)) throw new Error('Pointer already registered');
      devices.set(device, group);
      const key = Object.freeze({ source: generation, device, id, generation: ++serial });
      const temporary = pointerType === 'touch' || (pointerType === 'pen' && !hover);
      const p = { key, group, temporary, hover: null, wait: null };
      if (doc.createElement) p.cursor = pointerCursor(doc, ++cursorNumber, temporary);
      function send(raw) {
        if (!pointers.has(p.handle) || !pointerEvents.has(raw.type)) return false;
        const e = stamp(raw);
        if (!e) return false;
        const press = held.get(key);
        if (e.press != null && e.press !== (press?.number ?? p.wait)) return false;
        if (e.type === 'pointercancel') {
          if (press) cancel(press, e.reason || 'cancel');
          if (temporary) remove(p, 'cancel');
          return !!press;
        }
        if (!Number.isInteger(e.buttons) || e.buttons < 0 ||
            !Number.isFinite(e.clientX) || !Number.isFinite(e.clientY)) return false;
        if (e.type === 'wheel' && (!Number.isFinite(e.deltaX) || !Number.isFinite(e.deltaY))) return false;
        if ((e.type === 'pointerdown' || e.type === 'pointerup') && !Number.isInteger(e.button)) return false;
        if (p.wait) {
          if (!e.buttons) p.wait = null;
          return false;
        }
        if (doc.hidden) return false;
        const target = doc.elementFromPoint(e.clientX, e.clientY);
        const modal = press && doc.activeElement?.closest?.(':modal');
        if (modal && !modal.contains(press.surface.node)) {
          cancel(press, 'modal');
          return false;
        }
        const surface = e.type === 'pointerleave' ? null : hit(target);
        if (!press && e.type === 'pointerdown') {
          const menu = popups.get(key);
          if (menu && !menu.contains(target)) menu.close();
        }
        Object.assign(e, { pointerId: key, pointerType, target });
        p.last = e;
        if (!temporary && e.type !== 'wheel') {
          trackHover?.(key, e.buttons || e.type === 'pointerleave' ? null : target);
        }
        if (!press && p.hover !== surface && e.type !== 'wheel') {
          if (live(p.hover)) p.hover.handlers.pointerleave?.(e);
          p.hover = surface;
          if (surface) surface.handlers.pointerenter?.(e);
        }
        if (e.type === 'pointerleave' || e.type === 'pointerenter') {
          p.cursor?.paint(e, !!press);
          return true;
        }
        const owner = e.type === 'wheel' ? surface : press?.surface || surface;
        const ok = !!owner && route(owner, e, p);
        if (ok) wake?.();
        if (p.wait && !e.buttons && e.type === 'pointerup') p.wait = null;
        if (e.type === 'pointerdown' && !owner?.handlers.preserveFocus) {
          const accepted = held.get(key);
          if (!ok || !accepted || !moveFocus(key, owner, owner.handlers.focusTarget?.(e) || owner.node, accepted.binding)) moveFocus(key);
        }
        if (press && e.type === 'pointerup' && p.hover !== surface && !temporary) {
          p.hover?.handlers.pointerleave?.(e);
          p.hover = surface;
          surface?.handlers.pointerenter?.(e);
        }
        if (temporary && (e.type === 'pointerup' || (press && !held.has(key)))) remove(p, 'end');
        if (p.cursor && pointers.has(p.handle) && !p.wait && e.type !== 'wheel') {
          const role = owner?.handlers.cursor?.(key) || (!ok && e.buttons ? 'not-allowed' : null);
          p.cursor.paint(e, held.has(key), role);
        }
        return ok;
      }
      p.handle = { key, send, close: () => remove(p, 'device'), get press() { return held.get(key)?.number; } };
      keys.add(key);
      group.set(id, p);
      pointers.set(p.handle, p);
      return p.handle;
    }

    function keyboard(id) {
      if (!sources.has(source) || id == null || keyboards.has(id)) throw new Error('Invalid keyboard');
      const key = Object.freeze({ source: generation, id, generation: ++serial });
      const kb = { pointer: null };
      keyboards.set(id, kb);
      return {
        key,
        bind(handle) {
          if (keyboards.get(id) !== kb || (handle != null && !pointers.has(handle))) return false;
          const next = pointers.get(handle) || null;
          if (kb.pointer && kb.pointer !== next) address(kb.pointer.key)?.handlers.unbind?.(kb.pointer.key);
          kb.pointer = next;
          return true;
        },
        send(raw) {
          if (keyboards.get(id) !== kb || !keyEvents.has(raw.type)) return false;
          const e = stamp(raw), p = kb.pointer;
          if (!e || !p || doc.hidden) return false;
          const destination = address(p.key);
          if (!destination) return false;
          e.pointerId = p.key;
          e.keyboard = key;
          const receiver = popups.get(p.key) || destination.handlers;
          const ok = receiver.key?.(e) === true;
          if (ok) wake?.();
          return ok;
        },
        close() {
          if (keyboards.get(id) !== kb) return;
          address(kb.pointer?.key)?.handlers.unbind?.(kb.pointer.key);
          kb.pointer = null;
          keyboards.delete(id);
        },
      };
    }
    const source = {
      detach, pointer, keyboard,
      close() {
        if (!sources.delete(source)) return;
        for (const p of [...pointers.values()]) remove(p, 'source');
        keyboards.clear();
      },
    };
    sources.add(source);
    return source;
  }

  const blur = () => reset('blur');
  const visibility = () => { if (doc.hidden) reset('hidden'); };
  win.addEventListener('blur', blur);
  doc.addEventListener('visibilitychange', visibility);
  return {
    port: { register, bindTarget, popup }, connect, reset,
    get captures() { return held.size; },
    dispose() {
      if (closed) return;
      closed = true;
      win.removeEventListener('blur', blur);
      doc.removeEventListener('visibilitychange', visibility);
      for (const source of [...sources]) source.close();
      reset('window');
      surfaces.clear();
    },
  };
}
