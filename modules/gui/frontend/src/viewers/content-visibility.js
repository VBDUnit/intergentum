// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Фактическая видимость смонтированного слота: окно и все обрезающие предки, без обхода истории лент.
import { Ticker } from '../../vendor/controls/l1/ticker.js';

export function visibleContent(node, lod, viewport = { w: innerWidth, h: innerHeight }) {
  if (lod !== 2 || !node.isConnected || !node.getClientRects().length) return false;
  const r = node.getBoundingClientRect();
  let left = Math.max(0, r.left), top = Math.max(0, r.top);
  let right = Math.min(viewport.w, r.right), bottom = Math.min(viewport.h, r.bottom);
  for (let parent = node.parentElement; parent && right > left && bottom > top; parent = parent.parentElement) {
    const style = getComputedStyle(parent);
    if (style.display === 'none' || style.visibility === 'hidden') return false;
    if (/(hidden|clip|auto|scroll)/.test(style.overflowX + style.overflowY)) {
      const box = parent.getBoundingClientRect();
      if (/(hidden|clip|auto|scroll)/.test(style.overflowX)) { left = Math.max(left, box.left); right = Math.min(right, box.right); }
      if (/(hidden|clip|auto|scroll)/.test(style.overflowY)) { top = Math.max(top, box.top); bottom = Math.min(bottom, box.bottom); }
    }
  }
  return right > left && bottom > top;
}

const watched = new Set();
Ticker.register('measure', () => {
  const changes = [];
  for (const item of watched) {
    const visible = visibleContent(item.node, item.lod());
    if (visible !== item.visible) { item.visible = visible; changes.push([item, visible]); }
  }
  for (const [item, visible] of changes) item.change(visible);
});
export function watchContent(node, lod, change) {
  const item = { node, lod, change, visible: null }; watched.add(item); Ticker.request();
  return () => watched.delete(item);
}
