// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { Texts } from '../l1/texts.js';

export const trashIcon = new URL('../assets/trash.svg', import.meta.url);

const label = value => typeof value === 'function' ? value() : value;

// Подтверждение одно на документ. Его положение задаёт тот же видимый
// участок пузыря, что и у ряда, из которого оно было открыто.
let confirmation = null;

function closeConfirmation(restoreFocus = false) {
  const active = confirmation;
  if (!active) return;
  confirmation = null;
  active.events.abort();
  active.owner.removeAttribute('data-confirm');
  active.node.remove();
  if (restoreFocus) {
    const button = active.button.getClientRects().length ? active.button :
      active.owner.querySelector(`.ctrl-msg__ops[data-edge="top"] [data-action="${CSS.escape(active.button.dataset.action)}"]`);
    button?.focus({preventScroll: true});
  }
}

function openConfirmation(owner, button, question, run) {
  closeConfirmation();
  const node = document.createElement('div');
  node.className = 'ctrl-msg__action-bar ctrl-msg__confirm';
  node.dataset.edge = button.parentNode.dataset.edge;
  node.setAttribute('role', 'group');
  const prompt = document.createElement('span');
  const yes = document.createElement('button');
  yes.type = 'button';
  yes.dataset.yes = '';
  const no = document.createElement('button');
  no.type = 'button';
  node.append(prompt, yes, no);
  const events = new AbortController();
  const opts = {signal: events.signal};
  const paint = () => {
    prompt.textContent = label(question);
    node.setAttribute('aria-label', prompt.textContent);
    yes.textContent = Texts.t('message.deleteYes');
    no.textContent = Texts.t('message.deleteNo');
  };
  confirmation = {owner, button, node, events, paint};
  paint();
  owner.dataset.confirm = '';
  owner.appendChild(node);
  yes.addEventListener('click', e => {
    e.stopPropagation();
    closeConfirmation();
    run();
  }, opts);
  no.addEventListener('click', e => {
    e.stopPropagation();
    closeConfirmation(true);
  }, opts);
  document.addEventListener('pointerdown', e => {
    if (!node.contains(e.target)) closeConfirmation();
  }, {...opts, capture: true});
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    e.stopPropagation();
    closeConfirmation(true);
  }, {...opts, capture: true});
  owner.parentNode.addEventListener('pointerleave', e => {
    if (e.pointerType === 'mouse') closeConfirmation();
  }, opts);
  no.focus({preventScroll: true});
}

function makeBar(edge) {
  const node = document.createElement('div');
  node.className = 'ctrl-msg__action-bar ctrl-msg__ops';
  node.dataset.edge = edge;
  return node;
}

export function makeMessageActions(bubble) {
  const node = document.createElement('div');
  node.className = 'ctrl-msg__actions';
  const top = makeBar('top');
  node.appendChild(top);
  let bottom = null, actions = [], messageId;
  let clipTop = 0, clipBottom = 0, tall = false, presented = true;

  function syncBar(bar) {
    const buttons = new Map(Array.from(bar.children, b => [b.dataset.action, b]));
    actions.forEach((action, index) => {
      let button = buttons.get(action.id);
      if (!button) {
        button = document.createElement('button');
        button.type = 'button';
        button.className = 'ctrl-msg__op';
        button.dataset.action = action.id;
        if (bar !== top) button.tabIndex = -1;
      }
      buttons.delete(action.id);
      const image = action.icon instanceof URL;
      const glyph = image ? '' : action.icon;
      const mask = image ? `url(${JSON.stringify(action.icon.href)})` : '';
      if (button.textContent !== glyph) button.textContent = glyph;
      if (button.style.getPropertyValue('--msg-action-image') !== mask) {
        button.style.setProperty('--msg-action-image', mask);
      }
      button.toggleAttribute('data-image', image);
      const title = label(action.label);
      if (button.title !== title) {
        button.title = title;
        button.setAttribute('aria-label', title);
      }
      button.disabled = !!action.disabled;
      if (bar.children[index] !== button) bar.insertBefore(button, bar.children[index] || null);
    });
    for (const button of buttons.values()) button.remove();
  }

  node.addEventListener('pointerdown', e => {
    if (e.target.closest('button')) e.stopPropagation();
  });
  node.addEventListener('click', e => {
    const button = e.target.closest('[data-action]');
    if (!button) return;
    e.stopPropagation();
    const id = button.dataset.action;
    const currentMessage = messageId;
    const available = () => {
      if (messageId !== currentMessage || !presented || bubble.parentNode.hasAttribute('data-pending')) return null;
      return actions.find(action => action.id === id && !action.disabled);
    };
    const action = available();
    if (!action) return;
    if (action.confirm) openConfirmation(node, button, action.confirm, () => available()?.run(currentMessage));
    else action.run(currentMessage);
  });

  return {
    update(items, id) {
      if (confirmation?.owner === node && (id !== messageId ||
          !items.some(item => item.id === confirmation.button.dataset.action && !item.disabled))) closeConfirmation();
      actions = items;
      messageId = id;
      if (!items.length) { node.remove(); return; }
      if (!node.isConnected) bubble.appendChild(node);
      this.relabel();
    },
    relabel() {
      syncBar(top);
      if (bottom) syncBar(bottom);
      if (confirmation?.owner === node) confirmation.paint();
    },
    setViewport(viewport) {
      const start = viewport?.clipTop ?? 0;
      const visible = !!viewport;
      const contentHeight = viewport?.contentHeight;
      const rowGap = contentHeight === undefined ? 0 : viewport.rowHeight - contentHeight;
      const end = Math.max(0, (viewport?.clipBottom ?? 0) - rowGap);
      const two = visible && contentHeight > viewport.viewHeight;
      if (start !== clipTop) node.style.setProperty('--msg-action-clip-top', (clipTop = start) + 'px');
      if (end !== clipBottom) node.style.setProperty('--msg-action-clip-bottom', (clipBottom = end) + 'px');
      if (presented !== visible) {
        presented = visible;
        node.hidden = !visible;
        if (!visible && confirmation?.owner === node) closeConfirmation();
      }
      if (tall === two) return;
      tall = two;
      if (two && !bottom) {
        bottom = makeBar('bottom');
        syncBar(bottom);
        node.appendChild(bottom);
      }
      if (bottom) bottom.hidden = !two;
      node.toggleAttribute('data-two-bars', two);
    },
    reset() {
      if (confirmation?.owner === node) closeConfirmation();
      this.update([], undefined);
      this.setViewport({clipTop: 0, clipBottom: 0, rowHeight: 0, viewHeight: 0});
    },
  };
}
