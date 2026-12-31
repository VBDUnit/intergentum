// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Дополнительные указатели. Позиция в клиентских CSS-пикселях,
// от масштаба камеры и размера экрана не зависит.
const shapes = ['◢', '◆', '▲', '●'];
const roles = new Map([
  ['grab', '✥'], ['grabbing', '✥'], ['not-allowed', '⊘'], ['text', 'Ⅰ'],
  ['ew-resize', '↔'], ['ns-resize', '↕'], ['nwse-resize', '⤡'], ['nesw-resize', '⤢'],
]);

export function pointerCursor(doc, number, contact) {
  let node;
  const shape = shapes[(number - 1) % shapes.length];
  function hide() { node?.remove(); node = null; }
  function paint(e, pressed, role) {
    if (e.type === 'pointerleave' || (contact && !pressed)) { hide(); return; }
    if (!node) {
      node = doc.createElement('span');
      node.className = 'input-cursor';
      node.setAttribute('aria-hidden', 'true');
      node.toggleAttribute('data-contact', contact);
      node.style.setProperty('--cursor-hue', String(number * 137.508 % 360));
    }
    const root = doc.activeElement?.closest?.(':modal') || doc.body;
    if (node.parentNode !== root) root.appendChild(node);
    node.style.transform = 'translate(' + e.clientX + 'px,' + e.clientY + 'px)';
    node.toggleAttribute('data-held', pressed);
    const label = contact ? '' : shape + number + (roles.get(role) || '');
    if (node.textContent !== label) node.textContent = label;
  }
  return { paint, hide };
}
