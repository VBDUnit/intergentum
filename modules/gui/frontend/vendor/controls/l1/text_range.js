// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Локальная правка без браузерного фокуса. Индексы — UTF-16, как у DOM Range.
// Источник предоставляет содержимое, геометрию и операции своей модели.
// Граница атома обязательна даже рядом с комбинируемым знаком.
const graphemes = new Intl.Segmenter(undefined, { granularity: 'grapheme' });

function edges(parts) {
  const result = [0];
  let at = 0;
  for (const part of parts) {
    if (part === null) result.push(++at);
    else for (const {segment} of graphemes.segment(part)) result.push(at += segment.length);
  }
  return result;
}

export function textRange(model) {
  let anchor = 0, head = 0, dragging = false, goal = null;
  const undo = [], redo = [];
  const low = () => Math.min(anchor, head), high = () => Math.max(anchor, head);
  const state = () => ({ value: model.snapshot(), anchor, head });
  function paint() { model.paint(low(), high(), head); }
  function select(a, b = a, vertical = false) {
    if (!vertical) goal = null;
    const length = model.length();
    anchor = Math.max(0, Math.min(a, length));
    head = Math.max(0, Math.min(b, length));
    paint();
  }
  function change(apply) {
    const before = state();
    const pos = apply(low(), high());
    if (pos == null) return;
    undo.push(before);
    if (undo.length > 100) undo.shift();
    redo.length = 0;
    select(pos);
    model.changed();
  }
  function travel(from, to) {
    if (!from.length) return;
    to.push(state());
    const saved = from.pop();
    model.restore(saved.value);
    select(saved.anchor, saved.head);
    model.changed();
  }
  function replace(text) {
    change((a, b) => model.replace(a, b, text));
  }
  function point(e) {
    const i = model.hit(e.clientX, e.clientY);
    const stops = edges(model.parts());
    const next = stops.findIndex(pos => pos >= i);
    return next < 0 ? stops.at(-1) : next && i - stops[next - 1] < stops[next] - i ? stops[next - 1] : stops[next];
  }
  function move(e) {
    if (!dragging) return;
    select(anchor, point(e));
  }
  function key(e) {
    if (e.type === 'text') { replace(e.text); return true; }
    if (e.type !== 'keydown') return e.type.startsWith('composition');
    const mod = e.ctrlKey || e.metaKey;
    if (mod && e.code === 'KeyA') { select(0, model.length()); return true; }
    if (mod && (e.code === 'KeyZ' || e.code === 'KeyY')) {
      if (e.code === 'KeyY' || e.shiftKey) travel(redo, undo);
      else travel(undo, redo);
      return true;
    }
    if (e.code === 'Enter' || e.code === 'NumpadEnter') {
      if (!model.multiline || mod || e.altKey) return false;
      replace('\n');
      return true;
    }
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown', 'Home', 'End', 'Delete', 'Backspace'].includes(e.code)) return false;
    const left = ['ArrowLeft', 'Backspace', 'Home', 'ArrowUp'].includes(e.code);
    const stops = edges(model.parts());
    const prev = stops.findLast(i => i < head) ?? 0;
    const next = stops.find(i => i > head) ?? head;
    if (e.code === 'Backspace' || e.code === 'Delete') {
      const a = anchor === head && left ? prev : low();
      const b = anchor === head && !left ? next : high();
      if (a !== b) change(() => model.replace(a, b, ''));
      return true;
    }
    const vertical = e.code === 'ArrowUp' || e.code === 'ArrowDown';
    let pos = left ? prev : next;
    if (vertical || e.code === 'Home' || e.code === 'End') {
      if (!vertical && mod) pos = left ? 0 : model.length();
      else {
        const rect = model.rect(head);
        const mid = (rect.top + rect.bottom) / 2;
        if (vertical) goal ??= rect.left;
        const bounds = model.bounds();
        pos = point({
          clientX: vertical ? goal : left ? bounds.left : bounds.right,
          clientY: vertical ? mid + (left ? -1 : 1) * rect.height : mid,
        });
      }
    } else if (!e.shiftKey && anchor !== head) pos = left ? low() : high();
    select(e.shiftKey ? anchor : pos, pos, vertical);
    return true;
  }
  return {
    key, change, select, paint,
    get selection() { return {start: low(), length: high() - low()}; },
    down(e) {
      const i = point(e);
      dragging = true;
      select(e.shiftKey ? anchor : i, i);
    },
    move,
    stop() { dragging = false; },
    retains(test) {
      const match = entry => test(entry.value);
      return undo.some(match) || redo.some(match);
    },
    reset() { undo.length = redo.length = 0; select(0); },
    undo() { travel(undo, redo); },
    redo() { travel(redo, undo); },
  };
}

// Геометрия берётся из диапазона самого редактора или измерительной копии
// input. Слой живёт вне текста и масштабируется вместе с карточкой графа.
export function selectionLayer(host, field, range) {
  const doc = host.ownerDocument;
  const layer = doc.createElement('div');
  layer.className = 'ctrl-text-range';
  layer.setAttribute('aria-hidden', 'true');
  Object.assign(layer.style, { position: 'absolute', pointerEvents: 'none', overflow: 'hidden', zIndex: '1' });
  host.append(layer);
  let current = null;
  const bounds = () => field.getBoundingClientRect();
  const scales = box => [box.width / (field.offsetWidth || 1) || 1, box.height / (field.offsetHeight || 1) || 1];
  function rect(i) {
    const caret = range(i, i).getBoundingClientRect();
    if (caret.height) return caret;
    const b = bounds(), css = getComputedStyle(field), [sx, sy] = scales(b);
    const h = (parseFloat(css.lineHeight) || 16) * sy;
    let x = b.left + (parseFloat(css.paddingLeft) || 0) * sx;
    let y = b.top + ((parseFloat(css.paddingTop) || 0) - field.scrollTop) * sy;
    if (i) {
      const last = range(i - 1, i).getClientRects()[0];
      if (last) {
        y = last.top;
        if (last.width) x = last.right;
        else y += h;
      }
    }
    return { left: x, right: x, top: y, bottom: y + h, height: h };
  }
  function paint(a, b, h, reveal = true) {
    current = [a, b, h];
    const box = bounds();
    if (!box.width || !box.height) return;
    const [sx, sy] = scales(box);
    const c = rect(h);
    if (reveal) {
      const dy = c.bottom > box.bottom ? c.bottom - box.bottom : Math.min(0, c.top - box.top);
      const dx = c.right > box.right ? c.right - box.right : Math.min(0, c.left - box.left);
      if (dy || dx) {
        field.scrollTop += dy / sy;
        field.scrollLeft += dx / sx;
        return paint(a, b, h, false);
      }
    }
    const origin = layer.offsetParent?.getBoundingClientRect() || host.getBoundingClientRect();
    const parent = layer.offsetParent || host;
    Object.assign(layer.style, {
      left: ((box.left - origin.left) / sx + parent.scrollLeft - parent.clientLeft) + 'px',
      top: ((box.top - origin.top) / sy + parent.scrollTop - parent.clientTop) + 'px',
      width: field.clientWidth + 'px', height: field.clientHeight + 'px',
    });
    layer.replaceChildren();
    function draw(r, caret) {
      if (!r.height || r.bottom < box.top || r.top > box.bottom) return;
      const span = doc.createElement('span');
      Object.assign(span.style, {
        position: 'absolute', left: Math.min(field.clientWidth - 1, (r.left - box.left) / sx) + 'px',
        top: (r.top - box.top) / sy + 'px', width: (caret ? 1.5 : Math.max(2, r.width / sx)) + 'px',
        height: r.height / sy + 'px', background: 'var(--own-tone-strong, currentColor)', opacity: caret ? '1' : '0.32',
      });
      layer.append(span);
    }
    if (a !== b) for (const r of range(a, b).getClientRects()) draw(r, false);
    draw(c, true);
  }
  const redraw = () => { if (current) paint(...current, false); };
  const observer = new ResizeObserver(redraw);
  observer.observe(field);
  field.addEventListener('scroll', redraw);
  return { rect, paint, bounds, close() {
    current = null;
    observer.disconnect();
    field.removeEventListener('scroll', redraw);
    layer.remove();
  } };
}
