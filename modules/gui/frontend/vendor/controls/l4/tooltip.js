// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Tooltip — глобальный singleton. Один DOM-узел на приложение, переезжает
// между целями через transform (не layout). Задержка показа 400 мс.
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

const tipNode = document.createElement('div');
tipNode.className = 'ctrl-tooltip';
tipNode.setAttribute('role', 'tooltip');
tipNode.style.display = 'none';
document.body.appendChild(tipNode);

const bindings = new WeakMap();
let showTimer = null;
let currentEl = null;

function positionAt(el) {
  const r  = el.getBoundingClientRect();
  const tr = tipNode.getBoundingClientRect();
  const w = window.innerWidth, h = window.innerHeight;
  let x = r.left + r.width / 2 - tr.width / 2;
  x = Math.max(4, Math.min(w - tr.width - 4, x));
  let y = r.top - tr.height - 8;
  if (y < 4) y = r.bottom + 8;
  y = Math.min(h - tr.height - 4, y);
  tipNode.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
}

function show(el, text) {
  if (showTimer) { clearTimeout(showTimer); showTimer = null; }
  // Наследовать тему у элемента-цели (tipNode живёт в body).
  const themeEl = el.closest && el.closest('[data-theme]');
  tipNode.dataset.theme = themeEl ? themeEl.dataset.theme : 'light';
  tipNode.textContent = text;
  tipNode.style.display = '';
  currentEl = el;
  positionAt(el);
}

function hide() {
  if (showTimer) { clearTimeout(showTimer); showTimer = null; }
  tipNode.style.display = 'none';
  currentEl = null;
}

function onEnter(e) {
  const el = e.currentTarget;
  if (!bindings.get(el)) return;
  if (showTimer) clearTimeout(showTimer);
  // Текст берётся в момент показа, а не наведения: update во время
  // задержки не должен показать устаревший.
  showTimer = setTimeout(() => {
    showTimer = null;
    const text = bindings.get(el);
    if (text) show(el, text);
  }, 400);
}
function onLeave() { hide(); }

export const Tooltip = {
  attach(el, text) {
    bindings.set(el, text);
    el.addEventListener('mouseenter', onEnter);
    el.addEventListener('mouseleave', onLeave);
    el.addEventListener('focus',      onEnter);
    el.addEventListener('blur',       onLeave);
  },
  detach(el) {
    bindings.delete(el);
    el.removeEventListener('mouseenter', onEnter);
    el.removeEventListener('mouseleave', onLeave);
    el.removeEventListener('focus',      onEnter);
    el.removeEventListener('blur',       onLeave);
    if (currentEl === el) hide();
  },
  update(el, text) {
    bindings.set(el, text);
    if (currentEl !== el) return;
    if (!text) { hide(); return; }
    tipNode.textContent = text;
    positionAt(el);
  },
  show, hide,
  isVisible() { return currentEl !== null; },
};
