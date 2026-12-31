// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { bindAction, bindControl, inputPort, pointerHover, pointerKey, popupOwner } from '../l1/input.js';
import { Texts } from '../l1/texts.js';

export const trashIcon = new URL('../assets/trash.svg', import.meta.url);

const label = value => typeof value === 'function' ? value() : value;

// Для клавиатуры браузера активен один диалог. У дополнительных
// указателей свой адрес возврата в порту окна и своё подтверждение.
let nativeConfirmation = null;
const bindings = new WeakMap();

function openConfirmation(owner, button, question, key, finish) {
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
  let release, selected = no;
  const close = (restore = false, confirmed = false) => {
    if (events.signal.aborted) return;
    events.abort();
    release?.();
    if (nativeConfirmation === close) nativeConfirmation = null;
    accept.close(); reject.close();
    owner.removeAttribute('data-confirm');
    node.remove();
    if (restore && !key) {
      const target = button.getClientRects().length ? button :
        owner.querySelector('.ctrl-msg__ops[data-edge="top"] [data-action="' + CSS.escape(button.dataset.action) + '"]');
      target?.focus({preventScroll: true});
    }
    finish(confirmed);
  };
  const gate = {preserveFocus: true, accept: e => popupOwner(key, e)};
  const answer = (btn, yes) => bindAction(btn, e => {
    e.stopPropagation?.();
    close(!yes, yes);
  }, () => !events.signal.aborted, null, gate);
  const accept = answer(yes, true), reject = answer(no, false);
  if (key) {
    release = inputPort(owner.ownerDocument)?.popup(key, {
      contains: target => node.contains(target), followTaps: true, close,
      key(e) {
        if (e.type !== 'keydown') return false;
        const code = e.code || e.key;
        if (code === 'Escape') close(true);
        else if (['Tab', 'ArrowLeft', 'ArrowRight'].includes(code)) {
          selected.removeAttribute('data-pointer-focus');
          selected = selected === no ? yes : no;
          selected.dataset.pointerFocus = '';
        } else if (['Enter', 'Space'].includes(code) && !e.repeat) close(true, selected === yes);
        return true;
      },
    });
    if (!release) { close(); return null; }
    if (!key.temporary) no.dataset.pointerFocus = '';
  } else {
    nativeConfirmation?.();
    nativeConfirmation = close;
    document.addEventListener('pointerdown', e => {
      if (!node.contains(e.target)) close();
    }, {...opts, capture: true});
    document.addEventListener('keydown', e => {
      if (e.key !== 'Escape') return;
      e.stopPropagation();
      close(true);
    }, {...opts, capture: true});
    owner.parentNode.addEventListener('pointerleave', e => {
      if (e.pointerType === 'mouse') close();
    }, opts);
  }
  paint();
  owner.dataset.confirm = '';
  owner.appendChild(node);
  if (!key) no.focus({preventScroll: true});
  return {button, close, paint};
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
  let scope, confirmation;
  let bottom = null, actions = [], messageId;
  let clipTop = 0, clipBottom = 0, tall = false, presented = true;

  function enabled() {
    const row = bubble.parentNode;
    return presented && row && row.dataset.lodView === '2' && !row.hasAttribute('data-pending');
  }

  function run(button, e) {
    e.stopPropagation?.();
    const id = button.dataset.action;
    const currentMessage = messageId;
    const available = () => enabled() && currentMessage === messageId &&
      actions.find(action => action.id === id && !action.disabled);
    const action = available();
    if (!action || confirmation) return;
    if (!action.confirm) { action.run(currentMessage, pointerKey(e)); return; }
    // Вопрос замещает обе панели. Адрес клавиатуры остаётся у
    // вызвавшей его кнопки, чужие начатые нажатия уже недействительны.
    for (const bar of [top, bottom]) {
      if (bar) for (const b of bar.children) bindings.get(b).cancelPresses('confirm');
    }
    confirmation = openConfirmation(node, button, action.confirm, pointerKey(e), confirmed => {
      confirmation = null;
      const item = confirmed && available();
      if (item) item.run(currentMessage, pointerKey(e));
    });
  }

  function cancelBar(bar) {
    if (!bar) return;
    for (const b of bar.children) bindings.get(b)?.cancel('hide');
  }

  function suspend() {
    confirmation?.close();
    scope?.cancel('hide');
    cancelBar(top);
    cancelBar(bottom);
  }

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
        bindings.set(button, bindAction(button, e => run(button, e), () =>
          enabled() && !button.disabled && !bar.hidden, null, {accept: () => !confirmation}));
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
      if (action.disabled && !button.disabled) bindings.get(button).cancel('disabled');
      button.disabled = !!action.disabled;
      if (bar.children[index] !== button) bar.insertBefore(button, bar.children[index] || null);
    });
    for (const button of buttons.values()) {
      bindings.get(button).close();
      button.remove();
    }
  }

  node.addEventListener('pointerdown', e => {
    if (e.target.closest('button')) e.stopPropagation();
  });

  return {
    suspend,
    update(items, id) {
      if (messageId !== id && scope) suspend();
      if (confirmation && !items.some(item => item.id === confirmation.button.dataset.action &&
          item.confirm && !item.disabled)) confirmation.close();
      actions = items;
      messageId = id;
      if (!items.length) {
        confirmation?.close();
        scope?.close();
        scope = null;
        node.remove();
        this.relabel();
        return;
      }
      if (!node.parentNode) bubble.appendChild(node);
      if (!scope && inputPort(node.ownerDocument)) {
        const hover = pointerHover(bubble);
        scope = bindControl(null, bubble, {
          observe: true, pointerleave: hover.pointerleave,
          pointerenter(e) { if (enabled()) hover.pointerenter(e); },
          reset() { hover.reset(); confirmation?.close(); },
        });
      }
      this.relabel();
      if (!enabled()) suspend();
    },
    relabel() {
      syncBar(top);
      if (bottom) syncBar(bottom);
      confirmation?.paint();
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
        if (!visible) suspend();
      }
      if (tall === two) return;
      tall = two;
      if (two && !bottom) {
        bottom = makeBar('bottom');
        syncBar(bottom);
        node.appendChild(bottom);
      }
      if (bottom) {
        if (!two) {
          if (confirmation && bottom.contains(confirmation.button)) confirmation.close();
          cancelBar(bottom);
        }
        bottom.hidden = !two;
      }
      node.toggleAttribute('data-two-bars', two);
    },
    reset() {
      this.update([], undefined);
      this.setViewport({clipTop: 0, clipBottom: 0, rowHeight: 0, viewHeight: 0});
    },
  };
}
