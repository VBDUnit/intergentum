// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Один маршрутизатор на окно. DOM сам определяет цель и фазу, его исходное событие
// доходит до обработчика синхронно. Для остальных источников попадание определяет
// браузер, продолжение нажатия принадлежит поверхности, принявшей его начало.

const pointerTypes = new Set(['mouse', 'pen', 'touch']);
const keyEvents = new Set(['keydown', 'keyup', 'text', 'compositionstart', 'compositionupdate', 'compositionend']);
const pointerEvents = new Set(['pointerenter', 'pointerleave', 'pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'wheel']);

export function createInputRouter(win, wake) {
  const doc = win.document;
  const surfaces = new Map(), sources = new Set(), held = new Map();
  const nativeWheel = {}, bindings = new WeakMap();
  let serial = 0, closed = false;

  function live(surface) {
    return surface && surfaces.get(surface.node) === surface && surface.node.isConnected !== false &&
      !surface.node.closest?.('[inert]') && surface.handlers.alive?.() !== false;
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

  function cancel(press, reason) {
    if (held.get(press.id) !== press) return;
    held.delete(press.id);
    const pointer = press.pointer;
    if (pointer) {
      pointer.wait = press.number;
      pointer.address = pointer.binding = null;
    }
    try { press.surface.handlers.pointercancel?.(press.last, reason); }
    finally { if (pointer?.temporary) pointer.handle.close(); }
  }

  function resetSurface(surface, reason) {
    for (const press of [...held.values()]) if (press.surface === surface) cancel(press, reason);
    for (const source of sources) source.detach(surface);
    surface.handlers.reset?.(reason);
  }

  function reset(reason) {
    for (const press of [...held.values()]) cancel(press, reason);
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
    const surface = { node, handlers };
    surfaces.set(node, surface);
    return {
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
        if (!surface || p.address === surface) p.address = p.binding = null;
        if (!surface || p.hover === surface) p.hover = null;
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
      p.address = p.hover = p.last = p.binding = null;
    }

    function pointer(id, { device = 0, pointerType = 'mouse', hover = pointerType === 'mouse' } = {}) {
      if (!sources.has(source) || id == null || !pointerTypes.has(pointerType)) throw new Error('Invalid pointer');
      const group = devices.get(device) || new Map();
      if (group.has(id)) throw new Error('Pointer already registered');
      devices.set(device, group);
      const key = Object.freeze({ source: generation, device, id, generation: ++serial });
      const temporary = pointerType === 'touch' || (pointerType === 'pen' && !hover);
      const p = { key, group, temporary, address: null, hover: null, wait: null };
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
        Object.assign(e, { pointerId: key, pointerType, target });
        p.last = e;
        if (!press && p.hover !== surface && e.type !== 'wheel') {
          if (live(p.hover)) p.hover.handlers.pointerleave?.(e);
          p.hover = surface;
          if (surface) surface.handlers.pointerenter?.(e);
        }
        if (e.type === 'pointerleave' || e.type === 'pointerenter') return true;
        const owner = e.type === 'wheel' ? surface : press?.surface || surface;
        const ok = !!owner && route(owner, e, p);
        if (ok) wake?.();
        if (p.wait && !e.buttons && e.type === 'pointerup') p.wait = null;
        if (e.type === 'pointerdown') {
          if (p.address && p.address !== owner) p.address.handlers.unbind?.(key);
          p.address = ok && live(owner) ? owner : null;
          p.binding = held.get(key)?.binding;
        }
        if (press && e.type === 'pointerup' && p.hover !== surface && !temporary) {
          p.hover?.handlers.pointerleave?.(e);
          p.hover = surface;
          surface?.handlers.pointerenter?.(e);
        }
        if (temporary && (e.type === 'pointerup' || (press && !held.has(key)))) remove(p, 'end');
        return ok;
      }
      p.handle = { key, send, close: () => remove(p, 'device'), get press() { return held.get(key)?.number; } };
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
          if (kb.pointer && kb.pointer !== next) kb.pointer.address?.handlers.unbind?.(kb.pointer.key);
          kb.pointer = next;
          return true;
        },
        send(raw) {
          if (keyboards.get(id) !== kb || !keyEvents.has(raw.type)) return false;
          const e = stamp(raw), p = kb.pointer;
          if (!e || !p || doc.hidden || !live(p.address)) return false;
          if (p.binding && bindings.get(p.binding.node) !== p.binding) return false;
          e.pointerId = p.key;
          e.keyboard = key;
          const ok = p.address.handlers.key?.(e) === true;
          if (ok) wake?.();
          return ok;
        },
        close() {
          if (keyboards.get(id) !== kb) return;
          kb.pointer?.address?.handlers.unbind?.(kb.pointer.key);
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
    port: { register, bindTarget }, connect, reset,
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
