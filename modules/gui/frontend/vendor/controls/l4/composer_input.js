// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Один Composer обслуживает браузер и адресный ввод. Только браузерный
// адрес пользуется Selection документа. Геометрия и чанки у обоих общие.
import { bindControl, scrollEditable } from '../l1/input.js';
import { writer } from '../l1/writer.js';
import { Capture } from '../l1/capture.js';
import { textRange, selectionLayer } from '../l1/text_range.js';
import { ContextMenu } from './contextmenu.js';

export function composerInput(ctrl, model) {
  const {node, body} = ctrl;
  let edit, layer, pending, locked = false, menu = false, active = true;
  const opts = () => ctrl.opts;
  const enabled = () => opts()?.enabled?.() !== false;
  const lock = writer(node, () => opts().model ?? ctrl, {
    message: true,
    start(key, first) {
      Capture.hold(node, key);
      model.mode(first && opts().rich !== false);
      sync();
      if (key) {
        layer = selectionLayer(node, body, model.range);
        edit = textRange({ ...layer, ...model, multiline: true });
        edit.select(model.length());
      }
      opts().onEditing?.(true, key, model.rich());
    },
    end(key) {
      Capture.release(node, key);
      layer?.close();
      edit = layer = pending = null;
      sync();
      opts()?.onEditing?.(false, key, model.rich());
    },
  });
  node.dataset.textEditor = '';
  function sync() {
    const value = locked || lock.pointer ? 'false' : model.rich() ? 'true' : 'plaintext-only';
    if (body.contentEditable !== value) body.contentEditable = value;
    node.toggleAttribute('data-source', !model.rich());
    node.toggleAttribute('data-writing', lock.active);
  }
  function focus() { if (locked || !enabled() || !lock.begin(null)) body.blur(); }
  function blur() { if (!menu) lock.end(null); }
  function guard(e) {
    if (locked || !enabled() || !lock.can(null)) e.preventDefault();
  }
  function start(key) {
    if (locked || !enabled() || !lock.begin(key)) return;
    if (pending?.pointerId === key) {
      if (pending.button === 0) edit.down(pending);
      pending = null;
    }
  }
  function context(e) {
    if (!edit || !lock.owns(e.pointerId)) return;
    const items = ctrl._menuItems().filter(it => !['cut', 'copy', 'paste', 'attach'].includes(it.id));
    const r = layer.rect(edit.selection.start);
    ContextMenu.open({ pointerKey: e.pointerId, source: body, items,
      x: e.clientX ?? r.left, y: e.clientY ?? r.bottom,
      onSelect(id) { if (lock.owns(e.pointerId)) ctrl._menuPick(id); },
    });
  }
  const surface = bindControl(ctrl, node, {
    focusable: () => enabled() && (!locked || lock.active),
    focusWithin(key, target) {
      if (target) start(key);
      else lock.end(key);
    },
    pointerdown(e) {
      if (locked || !enabled() || (e.button !== 0 && e.button !== 2)) return false;
      pending = e;
      if (surface.hasFocus(e.pointerId)) start(e.pointerId);
      return true;
    },
    pointermove(e) { if (lock.owns(e.pointerId)) edit.move(e); },
    pointerup(e) {
      pending = null;
      if (!lock.owns(e.pointerId)) return;
      edit.stop();
      if (e.button === 2) context(e);
    },
    pointercancel(e) { pending = null; if (lock.owns(e.pointerId)) edit.stop(); },
    wheel(e) {
      if (!lock.pointer) return scrollEditable(e);
      body.scrollTop += e.deltaY * (e.deltaMode === 2 ? body.clientHeight : e.deltaMode === 1 ? parseFloat(getComputedStyle(body).lineHeight) : 1);
      return true;
    },
    key(e) {
      if (!lock.owns(e.pointerId)) return false;
      if (e.type === 'keydown') {
        if (opts().onKey?.(e) || e.defaultPrevented) return true;
        if (e.code === 'ContextMenu' || (e.code === 'F10' && e.shiftKey)) { context(e); return true; }
        if (model.rich() && (e.ctrlKey || e.metaKey) && ['KeyB', 'KeyI'].includes(e.code)) {
          if (!e.repeat) ctrl.applyFormat(e.code === 'KeyB' ? 'bold' : 'italic');
          return true;
        }
      }
      return locked || edit.key(e);
    },
    reset(reason) {
      // Переключение окна может сохранить activeElement. Возвращаясь в
      // тот же браузерный редактор, продолжаем его правку в прежнем режиме.
      if ((reason === 'blur' || reason === 'hidden') && document.activeElement === body) return;
      if (document.activeElement === body) body.blur();
      lock.close();
    },
  });
  body.addEventListener('focus', focus);
  body.addEventListener('blur', blur);
  node.addEventListener('mousedown', guard, true);
  body.addEventListener('beforeinput', guard);
  ctrl.focus = key => key == null ? body.focus({preventScroll: true}) : !!surface?.focus(key);
  ctrl.hasFocus = key => key == null ? document.activeElement === body : !!surface?.hasFocus(key);
  ctrl.hasAnyFocus = () => lock.active || !!surface?.focusedBy().length;
  sync();
  return {
    sync,
    get local() { return edit; },
    get active() { return lock.active; },
    get owner() { return lock.pointer; },
    can: lock.can,
    setLocked(value) { locked = value; sync(); },
    nativeMenu() {
      menu = true;
      return () => {
        menu = false;
        queueMicrotask(() => { if (active && !menu && document.activeElement !== body) blur(); });
      };
    },
    release() {
      if (menu) ContextMenu.close();
      if (document.activeElement === body) body.blur();
      surface?.cancel('editor');
      lock.close();
    },
    close() {
      active = false;
      this.release();
      surface?.close();
      node.removeEventListener('mousedown', guard, true);
      body.removeEventListener('beforeinput', guard);
      body.removeEventListener('focus', focus);
      body.removeEventListener('blur', blur);
      delete node.dataset.textEditor;
      delete node.dataset.source;
    },
  };
}
