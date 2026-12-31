// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { Capture } from './capture.js';
import { bindControl, inputPort } from './input.js';

// Один жест на изменяемую величину. Доставкой за границами занимается
// DOM или порт окна. Capture лишь задерживает внешние изменения элемента.
export function bindDrag(ctrl, node, { handle = node, enabled, claim, start, move, end, key, track }) {
  let owner = null;
  const win = node.ownerDocument.defaultView;
  const blur = () => finish(true);
  const hovers = new Set();
  function hover(e) {
    if (e.pointerType === 'touch') return;
    if (handle.contains(e.target)) hovers.add(e.pointerId);
    else hovers.delete(e.pointerId);
    handle.toggleAttribute('data-pointer-hover', hovers.size > 0);
  }
  const events = new AbortController();
  const listen = (target, type, fn) => target.addEventListener(type, fn, {signal: events.signal});

  function finish(cancelled) {
    if (owner == null) return;
    const id = owner;
    owner = null;
    if (!surface) win?.removeEventListener('blur', blur);
    Capture.release(node, id);
    if (typeof id === 'number' && handle.hasPointerCapture(id)) handle.releasePointerCapture(id);
    end(cancelled);
  }
  function down(e) {
    if (owner != null || e.button !== 0 || !enabled() || claim?.(e) === false) return false;
    if (track && !handle.contains(e.target)) return track(e);
    if (typeof e.pointerId === 'number' && e.isTrusted) {
      try { handle.setPointerCapture(e.pointerId); } catch { return false; }
    }
    owner = e.pointerId;
    Capture.hold(node, owner);
    if (!surface) win?.addEventListener('blur', blur);
    try { start(e); } catch (error) { finish(true); throw error; }
    return true;
  }
  function motion(e) {
    if (owner !== e.pointerId) return;
    if (e.isTrusted && !(e.buttons & 1)) finish(true);
    else move(e);
  }
  function up(e) {
    if (owner === e.pointerId) finish(e.type !== 'pointerup' || e.button !== 0);
  }
  const handlers = {
    pointerenter: hover,
    pointerleave(e) {
      hovers.delete(e.pointerId);
      handle.toggleAttribute('data-pointer-hover', hovers.size > 0);
    },
    pointerdown: down,
    pointermove(e) { hover(e); motion(e); },
    pointerup: up, pointercancel: up,
    reset() {
      hovers.clear();
      handle.removeAttribute('data-pointer-hover');
      finish(true);
    },
  };
  // Только контролы с клавиатурным управлением меняют адрес фокуса.
  const surface = key
    ? bindControl(ctrl, node, {...handlers, focusable: enabled, key: e => e.type === 'keydown' && key(e)})
    : inputPort(node.ownerDocument)?.register(node, {...handlers, preserveFocus: true});
  listen(node, 'pointerdown', down);
  listen(handle, 'pointermove', motion);
  for (const type of ['pointerup', 'pointercancel', 'lostpointercapture']) listen(handle, type, up);
  if (key) listen(node, 'keydown', e => { if (key(e)) e.preventDefault(); });
  return {
    get active() { return owner != null; },
    cancel() {
      if (owner != null) surface?.cancelPointer(owner, 'drag');
      finish(true);
    },
    reset(reason) {
      surface?.cancel(reason);
      finish(true);
    },
    close() {
      events.abort();
      surface?.close();
      finish(true);
    },
  };
}
