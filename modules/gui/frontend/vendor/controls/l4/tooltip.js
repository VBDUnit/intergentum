// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Одна подсказка на видимую цель. Указатели независимо меняют цели.
// Задержка показа 400 мс.
// Позиционируется fixed относительно viewport, чтобы не переливать
// layout родителя цели.
//
// API:
//   Tooltip.attach(el, text)  — привязать текст к элементу (hover/focus)
//   Tooltip.detach(el)        — снять привязку
//   Tooltip.update(el, text)  — сменить текст; показанная подсказка
//                               переписывается сразу (смена языка на лету)
//   Tooltip.show(el, text)    — программно показать
//   Tooltip.hide()

const bindings = new WeakMap(), targets = new Map(), owners = new Map();

function positionAt(el, tipNode) {
  const r  = el.getBoundingClientRect();
  const tr = tipNode.getBoundingClientRect();
  const w = window.innerWidth, h = window.innerHeight;
  let x = r.left + r.width / 2 - tr.width / 2;
  x = Math.max(4, Math.min(w - tr.width - 4, x));
  let y = r.top - tr.height - 8;
  if (y < 4) y = r.bottom + 8;
  y = Math.min(h - tr.height - 4, y);
  for (const other of targets.values()) {
    if (!other.node || other.node === tipNode) continue;
    const rect = other.node.getBoundingClientRect();
    if (y + tr.height <= rect.top || rect.bottom <= y || x + tr.width <= rect.left || rect.right <= x) continue;
    y = rect.bottom + 4 + tr.height <= h ? rect.bottom + 4 : Math.max(4, rect.top - tr.height - 4);
  }
  tipNode.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
}

function release(el) {
  const tip = targets.get(el);
  if (!tip) return;
  targets.delete(el);
  clearTimeout(tip.timer);
  tip.node?.remove();
  for (const [key, target] of owners) if (target === el) owners.delete(key);
}

function hide(key = null) {
  const el = owners.get(key);
  if (!el) return;
  owners.delete(key);
  if (![...owners.values()].includes(el)) release(el);
}

function render(el, text) {
  const tip = targets.get(el);
  if (!tip) return;
  clearTimeout(tip.timer);
  if (!el.isConnected || !text) { release(el); return; }
  if (!tip.node) {
    tip.node = document.createElement('div');
    tip.node.className = 'ctrl-tooltip';
    tip.node.setAttribute('role', 'tooltip');
    (el.closest(':modal') || document.body).appendChild(tip.node);
  }
  tip.node.dataset.theme = el.closest('[data-theme]')?.dataset.theme || 'light';
  tip.node.textContent = text;
  positionAt(el, tip.node);
}

function enter(key, el, immediate) {
  if (owners.get(key) !== el) {
    hide(key);
    if (!el) return;
    owners.set(key, el);
  }
  if (!targets.has(el)) {
    const tip = {node: null};
    targets.set(el, tip);
    // Во время задержки текст мог смениться вместе с языком.
    tip.timer = setTimeout(() => render(el, bindings.get(el)), 400);
  }
  if (immediate != null) render(el, immediate);
}

function onEnter(e) { if (bindings.get(e.currentTarget)) enter(null, e.currentTarget); }
function onLeave(e) { if (owners.get(null) === e.currentTarget) hide(); }

export const Tooltip = {
  track(key, target) {
    while (target && !bindings.get(target)) target = target.parentElement;
    enter(key, target);
  },
  attach(el, text) {
    bindings.set(el, text);
    el.addEventListener('mouseenter', onEnter);
    el.addEventListener('mouseleave', onLeave);
    el.addEventListener('focus', onEnter);
    el.addEventListener('blur', onLeave);
  },
  detach(el) {
    bindings.delete(el);
    el.removeEventListener('mouseenter', onEnter);
    el.removeEventListener('mouseleave', onLeave);
    el.removeEventListener('focus', onEnter);
    el.removeEventListener('blur', onLeave);
    release(el);
  },
  update(el, text) {
    bindings.set(el, text);
    if (targets.get(el)?.node) render(el, text);
  },
  show(el, text, key = null) { enter(key, el, text); },
  hideFor: release,
  hide,
  isVisible(key = null) { return !!targets.get(owners.get(key))?.node; },
};
