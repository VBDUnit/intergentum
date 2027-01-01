// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Один маршрутизатор на окно. DOM сам определяет цель и фазу, его исходное событие
// доходит до обработчика синхронно. Для остальных источников попадание определяет
// браузер, продолжение нажатия принадлежит поверхности, принявшей его начало.

import { createKeyboardRoute } from './keyboard.js';
import { pointerCursor } from './pointer-cursor.js';

const pointerTypes = new Set(['mouse', 'pen', 'touch']);
const pointerEvents = new Set(['pointerenter', 'pointerleave', 'pointerdown', 'pointermove', 'pointerup', 'pointercancel', 'wheel']);

export function createInputRouter(win, wake, trackHover) {
  const doc = win.document;
  const surfaces = new Map(), sources = new Set(), held = new Map();
  // Липкая копия остаётся у своего курсора между отпусканием и
  // следующим нажатием. Захвата кнопки в этом промежутке нет.
  const following = new Map();
  function stopFollowing(key, reason) {
    const s = following.get(key);
    if (!s) return;
    following.delete(key);
    s.handlers.cancelFollow?.(key, reason);
  }
  const nativeWheel = {}, bindings = new WeakMap();
  const keys = new Set(), focused = new Map();
  // Инструмент переживает отпускание. Следующее касание той же
  // поверхности продолжает выбор, но получает новый ключ захвата.
  const taps = new WeakMap(), nativeTools = new Map(), toolOwners = new Set(), disconnect = new Set();
  function toolOwner(key, event) {
    if (key && typeof key === 'object') return taps.get(key) ?? key;
    // У MouseEvent и клавиатуры нет идентификатора физической мыши.
    // Перо и касания отличимы. Номер контакта между тапами меняется.
    const type = event?.pointerType;
    if (type !== 'pen' && type !== 'touch') return null;
    const device = event.persistentDeviceId || 0, id = type + ':' + device;
    if (!nativeTools.has(id)) nativeTools.set(id, Object.freeze({native: true, type, device}));
    return nativeTools.get(id);
  }
  function forget(owner) {
    if (!toolOwners.delete(owner)) return;
    for (const f of disconnect) f(owner);
  }
  const popups = new Map();
  const keyboardRoute = createKeyboardRoute({
    doc, surfaces, focus: focused, address, moveFocus, menus: popups, wake, available, modalRoot,
    cancelPress(key) {
      const press = held.get(key);
      if (!press) return false;
      cancel(press, 'escape');
      return true;
    },
  });
  // Список, открытый касанием, ждёт следующий тап на той же поверхности.
  // Между тапами нет ни фокуса клавиатуры, ни живого ID контакта.
  const tapPopups = new Set();
  function tapPopup(key) {
    for (const popup of tapPopups) {
      if (popup.source === key.source && popup.device === key.device) return popup;
    }
  }
  let serial = 0, cursorNumber = 0, revision = 0, closed = false;

  function live(surface) {
    return surface && surfaces.get(surface.node) === surface && surface.node.isConnected !== false &&
      !surface.node.closest?.('[inert], [hidden]') && surface.handlers.alive?.() !== false;
  }

  // Виртуальный ввод использует путь верхней видимой цели. Области с
  // observe следят за вложенными контролами, но не присваивают их нажатия.
  function hit(path, e) {
    const first = path.findIndex(s => !s.handlers.observe);
    if (first < 0) return null;
    for (let i = path.length - 1; i > first; --i) {
      const s = path[i];
      if (live(s) && s.handlers.intercept?.(e)) return s;
    }
    const s = path[first];
    return live(s) ? s : null;
  }

  function wheel(path, e, key) {
    // Граф решает до первого изменения позиции. У содержимого первый
    // выбор за самым глубоким скроллером, как при всплытии в DOM.
    for (let i = path.length - 1; i >= 0; --i) {
      const s = path[i];
      if (!live(s)) return false;
      if (s.handlers.wheelCapture?.(e, key)) return true;
    }
    for (const s of path) {
      if (s.handlers.wheel && s.handlers.wheel(e, key) !== false) return true;
    }
    return false;
  }

  function observe(p, path, e) {
    const next = path.filter(s => s.handlers.observe && live(s));
    for (const s of p.observed) if (!next.includes(s)) s.handlers.pointerleave?.(e);
    for (const s of next) {
      if (!p.observed.includes(s)) s.handlers.pointerenter?.(e);
      if (e.type === 'pointerdown') s.handlers.pointerdown?.(e);
    }
    p.observed = next;
  }

  // Строка может остаться в DOM, пока из пула в неё уже привязаны другие данные.
  // Даже при повторе того же ключа после unmount это новая привязка.
  function bindTarget(node, key) {
    const old = bindings.get(node);
    if (key != null && old?.key === key) return;
    if (key == null) bindings.delete(node);
    else bindings.set(node, { node, key });
    if (old) releaseFocus(cur => cur.binding === old);
    if (old) for (const menu of tapPopups) if (menu.anchor.binding === old) menu.close();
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

  // Вложенные контролы всплывающей панели доступны её указателю.
  // В том числе при обходе Tab в обход попадания по координатам.
  function admits(path, key) {
    return path.every(s => s.handlers.admit?.(key) !== false);
  }
  // После blur последнего поля фокус оказывается на body. Модальное
  // окно при этом остаётся открытым, в том числе во время обхода Tab.
  function modalRoot() {
    const active = doc.activeElement;
    return active?.closest?.(':modal') || (active === doc.body && doc.querySelector?.('dialog:modal'));
  }
  function available(surface, key, modal = modalRoot()) {
    if (!live(surface) || surface.handlers.focusable?.() === false || !admits(pathTo(surface.node), key)) return false;
    return !modal || modal.contains(surface.node);
  }

  // Всплывающая область перехватывает клавиатуру своего указателя.
  // Адрес под ней сохраняется для возврата после Esc. У панели с
  // focusInside адресом может стать и вложенный контрол.
  function popup(key, handlers) {
    if (!keys.has(key) || !address(key)) return null;
    const anchor = focused.get(key);
    if (key.temporary && handlers.followTaps) {
      tapPopup(key)?.close();
      const entry = {source: key.source, device: key.device, anchor, ...handlers};
      tapPopups.add(entry);
      return () => tapPopups.delete(entry);
    }
    popups.get(key)?.close();
    keyboardRoute.changed(key);
    popups.set(key, handlers);
    return (restore = false) => {
      if (popups.get(key) !== handlers) return;
      keyboardRoute.changed(key);
      popups.delete(key);
      if (restore && anchor.target.isConnected !== false && anchor.guards.every(valid => valid()) &&
          (!anchor.binding || bindings.get(anchor.binding.node) === anchor.binding)) {
        moveFocus(key, anchor.surface, anchor.target, anchor.binding);
      }
    };
  }

  function moveFocus(key, surface, target = surface?.node, binding = bindingAt(target)) {
    if (!keys.has(key) || (surface && !available(surface, key))) return false;
    let prev = focused.get(key);
    if (prev?.surface === surface && prev?.binding === binding && prev?.target === target) return true;
    // У панели с собственными контролами адрес может перейти внутрь.
    // Закрытие способно само снять фокус при демонтаже дочернего поля.
    const menu = popups.get(key);
    if (menu && !(surface && menu.focusInside && menu.contains(target))) {
      menu.close();
      prev = focused.get(key);
    }
    keyboardRoute.changed(key);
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
      if (!s.within) s.within = new Set();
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
    if (available(cur.surface, key) && cur.target.isConnected !== false && cur.guards.every(valid => valid()) &&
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
      const keep = reason === 'escape' && press.surface.handlers.keepFocusOnEscape?.(pointer.key);
      if (!keep && focused.get(pointer.key)?.surface === press.surface) moveFocus(pointer.key);
    }
    try { press.surface.handlers.pointercancel?.(press.last, reason); }
    finally { if (pointer?.temporary) pointer.handle.close(); }
  }

  function resetSurface(surface, reason) {
    for (const [key, s] of following) if (s === surface) stopFollowing(key, reason);
    for (const menu of tapPopups) if (menu.anchor.path.includes(surface)) menu.close();
    for (const press of [...held.values()]) if (press.surface === surface) cancel(press, reason);
    releaseFocus(cur => cur.path.includes(surface));
    for (const source of sources) source.detach(surface);
    surface.handlers.reset?.(reason);
  }

  // Тёплая панель остаётся в DOM. Даже если её снова открыли до up,
  // старые нажатия, меню и адреса клавиатур уже не действуют.
  function cancelWithin(root, reason = 'hide') {
    for (const s of [...surfaces.values()]) {
      if (surfaces.get(s.node) === s && root.contains(s.node)) resetSurface(s, reason);
    }
  }

  function reset(reason) {
    revision++;
    for (const key of following.keys()) stopFollowing(key, reason);
    keyboardRoute.reset();
    for (const popup of [...tapPopups]) popup.close();
    for (const press of [...held.values()]) cancel(press, reason);
    releaseFocus(() => true);
    for (const source of sources) source.detach();
    for (const surface of surfaces.values()) surface.handlers.reset?.(reason);
  }

  function route(surface, e, pointer) {
    const id = e.pointerId, type = e.type, press = held.get(id);
    if (type === 'wheel') {
      if (!live(surface)) return false;
      const handler = surface.handlers.wheelCapture || surface.handlers.wheel;
      return !!handler && handler(e, nativeWheel) !== false;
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
        next.captureMoves = role?.captureMoves === true;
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
    const surface = { node, handlers, within: null };
    surfaces.set(node, surface);
    return {
      focus: key => moveFocus(key, surface),
      blur: key => address(key) === surface && moveFocus(key),
      hasFocus: key => address(key) === surface,
      hasFocusWithin: key => !!address(key) && !!surface.within?.has(key),
      focusedBy: () => [...surface.within || []].filter(key => address(key) === surface),
      native: e => route(surface, e, null),
      connected: key => keys.has(key) && live(surface),
      follow(key) {
        if (!keys.has(key) || key.temporary || !live(surface) || following.has(key)) return null;
        following.set(key, surface);
        return () => { if (following.get(key) === surface) following.delete(key); };
      },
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
    const tapTools = {touch: new Map(), pen: new Map()};
    let sequence = 0;
    function stamp(raw) {
      const seq = raw.sequence ?? sequence + 1;
      if (!Number.isSafeInteger(seq) || seq <= sequence || !sources.has(source)) return null;
      sequence = seq;
      return { ...raw, isTrusted: false, source: generation, sequence, timeStamp: win.performance.now(), order: ++serial };
    }

    function detach(surface) {
      for (const p of pointers.values()) {
        p.observed = surface ? p.observed.filter(s => s !== surface) : [];
        if (!surface || p.wheelView === surface) p.wheelView = null;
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
      stopFollowing(p.key, reason);
      p.group.delete(p.key.id);
      if (!p.group.size) devices.delete(p.key.device);
      for (const kb of keyboards.values()) if (kb.pointer === p) kb.bind(null);
      const press = held.get(p.key);
      if (press) cancel(press, reason);
      if (live(p.hover)) p.hover.handlers.pointerleave?.(p.last);
      observe(p, [], p.last);
      p.wheelView?.handlers.wheelLeave(p.key);
      moveFocus(p.key);
      keys.delete(p.key);
      if (!p.temporary) forget(p.key);
      trackHover?.(p.key, null);
      p.cursor?.hide();
      p.hover = p.last = null;
    }

    function pointer(id, { device = 0, pointerType = 'mouse', hover = pointerType === 'mouse' } = {}) {
      if (!sources.has(source) || id == null || !pointerTypes.has(pointerType)) throw new Error('Invalid pointer');
      const group = devices.get(device) || new Map();
      if (group.has(id)) throw new Error('Pointer already registered');
      devices.set(device, group);
      const temporary = pointerType === 'touch' || (pointerType === 'pen' && !hover);
      const key = Object.freeze({ source: generation, device, id, generation: ++serial, temporary });
      const p = { key, group, temporary, hover: null, wait: null, observed: [], wheelView: null };
      if (doc.createElement) p.cursor = pointerCursor(doc, ++cursorNumber, temporary);
      function send(raw) {
        if (!pointers.has(p.handle) || !pointerEvents.has(raw.type)) return false;
        const e = stamp(raw);
        if (!e) return false;
        const press = held.get(key);
        if (e.press != null && e.press !== (press?.number ?? p.wait)) return false;
        if (e.type === 'pointercancel') {
          const followed = following.has(key);
          stopFollowing(key, e.reason || 'cancel');
          if (press) cancel(press, e.reason || 'cancel');
          if (temporary) remove(p, 'cancel');
          return !!press || followed;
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
        // Пан и изменение рамки не ищут цель броска. Как при DOM-захвате,
        // до отпускания адресуем движение самой поверхности. Проверки
        // поколения, окна, модальности и кнопок остаются общими.
        const captured = press?.captureMoves && e.type === 'pointermove' && !p.wheelView;
        const target = captured ? press.surface.node : doc.elementFromPoint(e.clientX, e.clientY);
        const follower = following.get(key);
        const modal = e.type === 'pointerdown' || press || follower ? modalRoot() : doc.activeElement?.closest?.(':modal');
        if (follower && !available(follower, key, modal)) {
          stopFollowing(key, 'target');
          return false;
        }
        if (modal && press && !modal.contains(press.surface.node)) {
          cancel(press, 'modal');
          return false;
        }
        Object.assign(e, { pointerId: key, pointerType, target });
        keyboardRoute.decorate(e, key);
        const outside = modal && (!target || !modal.contains(target));
        let path = captured || e.type === 'pointerleave' || outside ? [] : pathTo(target);
        if (!admits(path, key)) path = [];
        if (p.wheelView && (!path.includes(p.wheelView) || e.type === 'pointerdown')) {
          p.wheelView.handlers.wheelLeave(key);
          p.wheelView = null;
        }
        if (e.type === 'wheel') {
          if (![0, 1, 2].includes(e.deltaMode ?? 0)) return false;
          const receiver = press?.surface || follower;
          if (receiver?.handlers.heldWheel?.(e)) { wake?.(); return true; }
          p.wheelView = path.find(s => s.handlers.wheelLeave);
          const ok = wheel(path, e, key);
          if (ok) wake?.();
          return ok;
        }
        const surface = press && e.type === 'pointermove' ? press.surface : follower || hit(path, e);
        if (!press && e.type === 'pointerdown') {
          const menu = popups.get(key) || (temporary && tapPopup(key));
          if (menu && !menu.contains(target)) menu.close();
        }
        p.last = e;
        if (!press || e.type === 'pointerup') observe(p, follower ? [] : path, e);
        if (!temporary) {
          trackHover?.(key, follower || e.buttons || e.type === 'pointerleave' ? null : target);
        }
        if (!press && p.hover !== surface) {
          if (live(p.hover)) p.hover.handlers.pointerleave?.(e);
          p.hover = surface;
          if (surface) surface.handlers.pointerenter?.(e);
        }
        if (e.type === 'pointerleave' || e.type === 'pointerenter') {
          p.cursor?.paint(e, !!press);
          return true;
        }
        const owner = press?.surface || surface;
        const ok = !!owner && route(owner, e, p);
        if (ok) wake?.();
        if (p.wait && !e.buttons && e.type === 'pointerup') p.wait = null;
        if (e.type === 'pointerdown' && !owner?.handlers.preserveFocus) {
          const accepted = held.get(key);
          if (!ok || !accepted || !moveFocus(key, owner, owner.handlers.focusTarget?.(e) || owner.node, accepted.binding)) moveFocus(key);
        }
        // Действие могло уже скрыть панель или вернуть узел в пул.
        // Сброшенное наведение не восстанавливаем по прежнему попаданию.
        if (press && e.type === 'pointerup' && p.hover === press.surface && p.hover !== surface && !temporary) {
          p.hover?.handlers.pointerleave?.(e);
          p.hover = live(surface) ? surface : null;
          p.hover?.handlers.pointerenter?.(e);
        }
        if (temporary && (e.type === 'pointerup' || (press && !held.has(key)))) remove(p, 'end');
        if (p.cursor && pointers.has(p.handle) && !p.wait) {
          const role = owner?.handlers.cursor?.(key) || (!ok && e.buttons ? 'not-allowed' : null);
          p.cursor.paint(e, held.has(key), role);
        }
        return ok;
      }
      p.handle = { key, send, close: () => remove(p, 'device'), get press() { return held.get(key)?.number; } };
      if (temporary) {
        const owners = tapTools[pointerType];
        if (!owners.has(device)) owners.set(device, Object.freeze({ source: generation, device, temporary }));
        taps.set(key, owners.get(device));
      }
      toolOwners.add(toolOwner(key));
      keys.add(key);
      group.set(id, p);
      pointers.set(p.handle, p);
      return p.handle;
    }

    function keyboard(id) {
      if (!sources.has(source) || id == null || keyboards.has(id)) throw new Error('Invalid keyboard');
      const key = Object.freeze({ source: generation, id, generation: ++serial });
      const kb = keyboardRoute.create(key, stamp);
      keyboards.set(id, kb);
      return {
        key,
        get binding() { return kb.binding; },
        bind(handle) {
          if (keyboards.get(id) !== kb || (handle != null && !pointers.has(handle))) return false;
          kb.bind(pointers.get(handle) || null);
          return true;
        },
        send(raw) { return keyboards.get(id) === kb && kb.send(raw); },
        close() {
          if (keyboards.get(id) !== kb) return;
          kb.close();
          keyboards.delete(id);
        },
      };
    }
    const source = {
      detach, pointer, keyboard,
      close() {
        if (!sources.delete(source)) return;
        for (const popup of [...tapPopups]) if (popup.source === generation) popup.close();
        for (const p of [...pointers.values()]) remove(p, 'source');
        for (const kb of keyboards.values()) kb.close();
        keyboards.clear();
        for (const owners of Object.values(tapTools)) {
          for (const owner of owners.values()) forget(owner);
          owners.clear();
        }
      },
    };
    sources.add(source);
    return source;
  }

  // Системный перенос подавляет продолжение нажатия браузерной мыши.
  // Захваты устройств из других источников продолжают жить.
  function filesEntering(e) {
    if (!Array.from(e.dataTransfer?.types || []).includes('Files')) return;
    for (const press of held.values()) {
      if (!press.pointer && press.last.pointerType === 'mouse') cancel(press, 'files');
    }
  }
  const blur = () => reset('blur');
  const visibility = () => { if (doc.hidden) reset('hidden'); };
  win.addEventListener('dragenter', filesEntering, true);
  win.addEventListener('blur', blur);
  doc.addEventListener('visibilitychange', visibility);
  return {
    port: {
      register, bindTarget, popup, cancelWithin, listenKeys: keyboardRoute.listen,
      get revision() { return revision; },
      toolOwner, connected: owner => owner == null || owner.native || toolOwners.has(owner),
      onDisconnect(f) { disconnect.add(f); return () => disconnect.delete(f); },
    }, connect, reset,
    get captures() { return held.size; },
    dispose() {
      if (closed) return;
      closed = true;
      win.removeEventListener('dragenter', filesEntering, true);
      win.removeEventListener('blur', blur);
      doc.removeEventListener('visibilitychange', visibility);
      for (const source of [...sources]) source.close();
      reset('window');
      nativeTools.clear();
      surfaces.clear();
    },
  };
}
