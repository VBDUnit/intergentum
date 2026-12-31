// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Состояние физической клавиатуры принадлежит её подключению. Адрес,
// удержание команды и композиция действуют лишь в рамках одной привязки.
const events = new Set(['keydown', 'keyup', 'text', 'compositionstart', 'compositionupdate', 'compositionend']);
const modifiers = { Control: 'ctrlKey', Shift: 'shiftKey', Alt: 'altKey', Meta: 'metaKey' };
function modifier(code) {
  const name = typeof code === 'string' && code.replace(/(Left|Right)$/, '');
  return Object.hasOwn(modifiers, name) ? modifiers[name] : null;
}

export function createKeyboardRoute({ doc, surfaces, focus, address, moveFocus, menus, cancelPress, wake, available, modalRoot }) {
  const devices = new Set(), scopes = new Map();

  function listen(node, handler, cancel, keyup) {
    const list = scopes.get(node) || new Set();
    scopes.set(node, list);
    const entry = { handler, cancel, keyup };
    list.add(entry);
    return () => {
      if (!list.delete(entry)) return;
      if (!list.size) scopes.delete(node);
      for (const kb of devices) for (const [code, rec] of kb.down) {
        if (rec.scope !== entry) continue;
        kb.down.delete(code);
        rec.cancel?.(rec.event);
      }
    };
  }

  function tab(key, target, back, menu) {
    const modal = modalRoot();
    const order = [];
    for (const s of surfaces.values()) {
      const n = s.node;
      if (!s.handlers.focusable || !available(s, key, modal) || !n.isConnected || n.disabled ||
          (menu && !menu.contains(n)) || !n.getClientRects?.().length) continue;
      if (n.tabIndex < 0 && n.hasAttribute('tabindex') && !s.handlers.tabStop) continue;
      order.push(s);
    }
    if (!order.length) return false;
    order.sort((a, b) => ((a.node.tabIndex > 0 ? a.node.tabIndex : Infinity) -
      (b.node.tabIndex > 0 ? b.node.tabIndex : Infinity)) || (a.node.compareDocumentPosition(b.node) & 4 ? -1 : 1));
    const at = order.indexOf(target);
    const i = at < 0 ? (back ? order.length - 1 : 0) : (at + (back ? -1 : 1) + order.length) % order.length;
    const dest = order[i];
    if (!moveFocus(key, dest)) return false;
    dest.node.scrollIntoView({block: 'nearest', inline: 'nearest'});
    return true;
  }

  function decorate(e, key) {
    for (const kb of devices) if (kb.pointer?.key === key) {
      for (const code of kb.down.keys()) {
        const name = modifier(code);
        if (name) e[name] = true;
      }
    }
  }

  function dispatch(e, destination, menu, record) {
    const key = e.pointerId;
    const offer = (fn, cancel) => {
      if (!fn) return false;
      record.run = fn;
      record.cancel = cancel;
      const used = fn(e);
      if (used === true || e.defaultPrevented) return true;
      record.run = record.cancel = null;
      return false;
    };
    if (menu && (offer(menu.key, menu.cancelKey) || !menu.focusInside)) return !!record.run;
    if (destination && offer(destination.handlers.key, destination.handlers.cancelKey)) return true;
    if (e.type !== 'keydown') return false;
    if (e.code === 'Tab' && !e.ctrlKey && !e.metaKey && !e.altKey) return tab(key, destination, e.shiftKey, menu);
    if (menu || !destination) return false;
    if (e.code === 'Escape' && cancelPress(key)) return true;
    for (let n = destination.node; n; n = n.parentNode) {
      for (const scope of scopes.get(n) || []) {
        record.scope = scope;
        if (offer(event => event.type === 'keyup' ? scope.keyup?.(event) : scope.handler(event), scope.cancel)) return true;
        record.scope = null;
      }
      if (n.matches?.(':modal')) break;
    }
    return false;
  }

  function release(kb, wait) {
    for (const [code, rec] of kb.down) {
      if (wait) kb.wait.add(code);
      rec.cancel?.(rec.event);
    }
    kb.down.clear();
    kb.composition = null;
  }

  function changed(key) {
    for (const kb of devices) if (kb.pointer?.key === key) release(kb, false);
  }

  function create(key, stamp) {
    const kb = { pointer: null, binding: 0, down: new Map(), wait: new Set(), composition: null };
    devices.add(kb);
    kb.bind = next => {
      if (kb.pointer === next) return;
      const prev = kb.pointer;
      release(kb, !prev?.temporary);
      kb.binding++;
      kb.pointer = next;
      if (prev && ![...devices].some(other => other.pointer === prev)) {
        address(prev.key)?.handlers.unbind?.(prev.key);
      }
    };
    kb.close = () => { kb.bind(null); devices.delete(kb); };
    kb.send = raw => {
      if (!events.has(raw.type) || (raw.binding != null && raw.binding !== kb.binding)) return false;
      const e = stamp(raw);
      if (!e) return false;
      const up = e.type === 'keyup', down = e.type === 'keydown';
      if ((down || up) && (typeof e.code !== 'string' || !e.code)) return false;
      if (up && kb.wait.delete(e.code)) return false;
      if (!kb.pointer || doc.hidden || kb.wait.size) return false;
      const id = kb.pointer.key, target = address(id), menu = menus.get(id);
      const cur = focus.get(id);
      const prior = kb.down.get(e.code);
      if ((up || e.repeat) && (!prior || prior.cur !== cur || prior.menu !== menu)) {
        if (up) { prior?.cancel?.(prior.event); kb.down.delete(e.code); }
        return false;
      }
      if (!target && !modifier(e.code) && e.code !== 'Tab' && !up) return false;
      if (e.type === 'compositionstart') kb.composition = cur;
      if (e.type === 'compositionupdate' || e.type === 'compositionend') {
        if (kb.composition !== cur) return false;
        if (e.type === 'compositionend') kb.composition = null;
      }
      if (e.type === 'text' && (kb.composition || e.isComposing || typeof e.text !== 'string' || !e.text)) return false;
      Object.assign(e, { pointerId: id, keyboard: key, binding: kb.binding, target: cur?.target,
        isComposing: !!(kb.composition || e.isComposing),
        defaultPrevented: false, preventDefault() { this.defaultPrevented = true; },
        stopPropagation() { this.defaultPrevented = true; } });
      // code описывает физическую клавишу и годится для сочетаний.
      // Печатные символы принимаются только отдельным подтверждённым text.
      e.key ??= e.code === 'Space' ? ' ' : e.code === 'NumpadEnter' ? 'Enter' :
        e.code === 'Slash' ? '/' : e.code?.replace(/^(?:Key|Digit)([A-Z0-9])$/, '$1');
      const rec = { cur, menu, event: e };
      if (down && !e.repeat) {
        prior?.cancel?.(prior.event);
        kb.down.set(e.code, rec);
      }
      if (up) kb.down.delete(e.code);
      decorate(e, id);
      if (e.isComposing && down) return true;
      const ok = up || e.repeat ? prior.run?.(e) === true || e.defaultPrevented : dispatch(e, target, menu, rec);
      if (ok) wake?.();
      return !!ok;
    };
    return kb;
  }
  return { listen, create, changed, decorate, reset() { for (const kb of devices) release(kb, false); } };
}
