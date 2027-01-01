// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Дополнительное поле input/textarea. Само значение живёт в родном
// элементе. Для измерения диапазона нужна копия только на время правки.
import { bindControl, scrollEditable } from './input.js';
import { Capture } from './capture.js';
import { selectionLayer, textRange } from './text_range.js';
import { writer } from './writer.js';

function localField(host, field, changed) {
  const multiline = field.tagName === 'TEXTAREA';
  const copy = document.createElement('div');
  copy.setAttribute('aria-hidden', 'true');
  Object.assign(copy.style, { position: 'absolute', pointerEvents: 'none', visibility: 'hidden',
    overflow: 'hidden', whiteSpace: multiline ? 'pre-wrap' : 'pre', overflowWrap: 'anywhere',
    boxSizing: 'border-box', margin: 0 });
  const text = document.createTextNode('');
  copy.append(text);
  host.append(copy);
  function measure() {
    const css = getComputedStyle(field);
    for (const prop of ['font', 'lineHeight', 'letterSpacing', 'textAlign', 'direction', 'padding', 'border', 'tabSize']) {
      copy.style[prop] = css[prop];
    }
    copy.style.left = field.offsetLeft + 'px';
    copy.style.top = field.offsetTop + 'px';
    copy.style.width = field.offsetWidth + 'px';
    copy.style.height = field.offsetHeight + 'px';
    const value = field.type === 'password' ? '•'.repeat(field.value.length) : field.value;
    if (text.data !== value + '\u200b') text.data = value + '\u200b';
    copy.scrollTop = field.scrollTop;
    copy.scrollLeft = field.scrollLeft;
  }
  function range(a, b) {
    measure();
    const r = document.createRange();
    r.setStart(text, Math.min(a, field.value.length));
    r.setEnd(text, Math.min(b, field.value.length));
    return r;
  }
  const layer = selectionLayer(host, field, range);
  // Браузер не возвращает текстовый узел внутри input в caretPositionFromPoint.
  function hit(x, y) {
    let a = 0, b = field.value.length;
    while (a < b) {
      const i = (a + b) >> 1;
      const r = range(i, i + 1).getBoundingClientRect();
      if (y >= r.bottom || (y >= r.top && x > (r.left + r.right) / 2)) a = i + 1;
      else b = i;
    }
    return a;
  }
  const edit = textRange({
    ...layer, hit, multiline, changed,
    parts: () => [field.value], length: () => field.value.length,
    snapshot: () => field.value, restore: v => { field.value = v; },
    replace(a, b, value) {
      value = value.replace(/\r\n?/g, '\n');
      if (!multiline) value = value.replace(/\n/g, '');
      if (field.maxLength >= 0 && field.value.length - b + a + value.length > field.maxLength) return null;
      field.setRangeText(value, a, b, 'end');
      return a + value.length;
    },
  });
  edit.select(field.value.length);
  return { ...edit, close() { layer.close(); copy.remove(); } };
}

export function bindField(ctrl, host, field, { input, commit, command, admit, enabled = () => true }) {
  let edit, pending, dirty = false, disposed = false;
  const lock = writer(field, () => field, {
    start(key) {
      if (key == null) return;
      edit = localField(host, field, () => { dirty = true; input?.(); });
    },
    end(key) {
      if (key == null) return;
      edit?.close();
      edit = null;
      const notify = dirty;
      dirty = false;
      if (notify && !disposed) commit?.();
    },
  });
  const allowed = key => admit?.(key) !== false;
  if (ctrl) ctrl.canEdit = key => allowed(key) && lock.can(key);
  const canEdit = () => !field.disabled && !field.readOnly && enabled();
  function activate(key) {
    if (!allowed(key) || !canEdit() || !lock.begin(key)) return false;
    if (pending?.pointerId === key) {
      edit.down(pending);
      pending = null;
    }
    return true;
  }
  const surface = bindControl(ctrl, field, {
    admit, focusable: canEdit,
    focusWithin(key, target) {
      if (target) { Capture.hold(host, key); activate(key); }
      else { Capture.release(host, key); lock.end(key); }
    },
    wheel: scrollEditable,
    pointerdown(e) {
      if (e.button !== 0 || !canEdit()) return false;
      pending = e;
      if (surface.hasFocus(e.pointerId)) activate(e.pointerId);
      return true;
    },
    pointermove(e) { if (lock.owns(e.pointerId)) edit.move(e); },
    pointerup(e) { if (lock.owns(e.pointerId)) edit.stop(); pending = null; },
    pointercancel(e) { pending = null; if (lock.owns(e.pointerId)) edit.stop(); },
    key(e) {
      if (!canEdit() || !lock.owns(e.pointerId)) return false;
      if (e.type === 'keydown' && command) {
        const value = field.value;
        const used = command(e);
        if (value !== field.value) edit?.reset();
        if (used || e.defaultPrevented) return true;
      }
      return edit.key(e);
    },
  });
  // Системный фокус может прийти и с Tab. У чужой активной правки
  // не меняем значение через нативную вставку, вырезание или IME.
  const guard = e => { if (!allowed(null) || !lock.can(null)) e.preventDefault(); };
  const focus = () => { if (!allowed(null) || !lock.begin(null)) field.blur(); };
  const blur = () => lock.end(null);
  field.addEventListener('pointerdown', guard);
  field.addEventListener('beforeinput', guard);
  field.addEventListener('focus', focus);
  field.addEventListener('blur', blur);
  return {
    cancel(reason) { surface?.cancel(reason); },
    reset() { edit?.reset(); },
    selectAll(key) {
      if (!lock.owns(key)) return;
      if (key == null) field.select();
      else edit.select(0, field.value.length);
    },
    close() {
      disposed = true;
      field.removeEventListener('pointerdown', guard);
      field.removeEventListener('beforeinput', guard);
      field.removeEventListener('focus', focus);
      field.removeEventListener('blur', blur);
      surface?.close();
      lock.close();
    },
  };
}
