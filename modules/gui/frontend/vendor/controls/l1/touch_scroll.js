// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { Ticker } from './ticker.js';

export const TOUCH_SLOP = 8, HOLD_MS = 400;
const DECAY_MS = 180, STOP_SPEED = 0.035, RELEASE_PAUSE_MS = 90;

// Only surfaces currently coasting do work in the shared animation loop.
const coasting = new Set();
Ticker.register('relax', now => { for (const step of coasting) step(now); });

// One surface owns the contact from tap through pan or long press.
// Positions and velocity are screen CSS pixels; the consumer owns its scroll model.
export function attachTouchScroll(node, { scroll, horizontal, accepts, tap, consume, hold }) {
  let advance = scroll;
  let press = null, speed = 0, lastFrame = 0, timer = 0, eaten = null;
  node.dataset.touchScroll = '';
  const events = new AbortController();
  const listen = (on, type, fn, capture = false) =>
    on.addEventListener(type, fn, { capture, signal: events.signal });
  let sessionEvents;
  function endSession() {
    sessionEvents?.abort();
    sessionEvents = null;
  }
  function watchSession() {
    sessionEvents = new AbortController();
    const options = {capture: true, signal: sessionEvents.signal};
    window.addEventListener('pointerdown', e => {
      if (e.pointerType === 'touch' && e.pointerId !== press?.id && press?.mode === 'tap' &&
          e.target.closest?.('[data-touch-scroll]') === node) {
        clearHold();
        press.mode = 'cancel';
        consume?.(press.id);
      }
    }, options);
    const outside = e => {
      if (press?.id === e.pointerId && !node.contains(e.target)) cancel();
    };
    window.addEventListener('pointerup', outside, options);
    window.addEventListener('pointercancel', outside, options);
    window.addEventListener('blur', cancel, options);
    document.addEventListener('visibilitychange', () => { if (document.hidden) cancel(); }, options);
  }
  function clearHold() { clearTimeout(timer); timer = 0; }
  function cancel() {
    clearHold();
    if (press) consume?.(press.id);
    press = null;
    speed = 0;
    coasting.delete(step);
    endSession();
  }
  function suppress(e) {
    e.preventDefault();
    e.stopImmediatePropagation();
  }
  listen(node, 'pointerdown', e => {
    eaten = null;
    if (press || e.pointerType !== 'touch') return;
    if (e.target.closest('[data-touch-scroll]') !== node || (accepts && !accepts(e))) return;
    const stopping = speed !== 0;
    cancel();
    watchSession();
    advance = scroll;
    if (tap) e.preventDefault(); // Custom editors focus on the confirmed tap.
    const scale = node.offsetHeight ? node.getBoundingClientRect().height / node.offsetHeight : 1;
    press = { scale: scale || 1, id: e.pointerId, x: e.clientX, y: e.clientY, last: e.clientY, time: e.timeStamp,
      velocity: 0, mode: stopping ? 'stop' : 'tap' };
    if (stopping) { consume?.(press.id); suppress(e); return; }
    const long = hold?.(e);
    if (long) timer = setTimeout(() => {
      if (press?.mode === 'tap' && long()) press.mode = 'hold';
    }, HOLD_MS);
  }, true);
  listen(node, 'pointermove', e => {
    if (!press || press.id !== e.pointerId || (press.mode === 'hold' || press.mode === 'cancel')) return;
    if (press.mode !== 'pan') {
      if (Math.hypot(e.clientX - press.x, e.clientY - press.y) <= TOUCH_SLOP) return;
      clearHold();
      if (!scroll) { cancel(); return; }
      consume?.(press.id);
      press.mode = 'pan';
      if (horizontal && Math.abs(e.clientX - press.x) > Math.abs(e.clientY - press.y)) {
        advance = horizontal;
        press.last = press.x;
      }
      node.setPointerCapture(e.pointerId);
    }
    const coordinate = advance === horizontal ? e.clientX : e.clientY;
    const delta = press.last - coordinate;
    const dt = Math.max(1, e.timeStamp - press.time);
    press.velocity = Math.max(-3, Math.min(3, delta / dt));
    press.last = coordinate;
    press.time = e.timeStamp;
    advance(delta / press.scale);
    suppress(e);
  }, true);
  listen(node, 'pointerup', e => {
    if (!press || press.id !== e.pointerId) return;
    const p = press;
    press = null;
    clearHold();
    if (p.mode === 'tap') { endSession(); tap?.(e); return; }
    if (p.mode === 'hold') { endSession(); return; }
    eaten = e.pointerId;
    suppress(e);
    if (p.mode === 'pan' && e.timeStamp - p.time < RELEASE_PAUSE_MS && Math.abs(p.velocity) >= STOP_SPEED) {
      speed = p.velocity / p.scale;
      coasting.add(step);
      lastFrame = performance.now();
      Ticker.request();
    } else endSession();
  }, true);
  listen(node, 'click', e => {
    if (e.pointerId === eaten && e.pointerType === 'touch') { eaten = null; suppress(e); }
  }, true);
  function interrupted(e) { if (press?.id === e.pointerId) cancel(); }
  listen(node, 'pointercancel', interrupted);
  listen(node, 'lostpointercapture', e => { if (e.target === node) interrupted(e); });
  function step(now) {
    const elapsed = Math.max(0, now - lastFrame);
    if (!elapsed) { Ticker.request(); return; }
    const next = speed * Math.exp(-elapsed / DECAY_MS);
    lastFrame = now;
    const moved = advance((speed - next) * DECAY_MS);
    speed = moved === false || Math.abs(next) < STOP_SPEED ? 0 : next;
    if (speed) Ticker.request();
    else cancel();
  }
  return {
    // Только принятый жест этой поверхности может прервать инерцию.
    interrupt() {
      if (press) return false;
      if (speed) cancel();
      return true;
    },
    get scrolling() { return press?.mode === 'pan' || speed !== 0; },
    cancel,
    destroy() { cancel(); events.abort(); delete node.dataset.touchScroll; },
  };
}
