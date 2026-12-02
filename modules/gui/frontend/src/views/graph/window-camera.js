// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

function openAxis(total, before, after) {
  const covered = before + after;
  const scale = covered > total * 0.9 ? total * 0.9 / covered : 1;
  return [before * scale, total - covered * scale];
}

function viewport(engine, host) {
  const { left, right, top, bottom } = engine.getViewInsets();
  const [x, w] = openAxis(host.clientWidth, left, right);
  const [y, h] = openAxis(host.clientHeight, top, bottom);
  return { x, y, w, h };
}

// У двух окон свои начала координат и укладки. Переносим смещение от ноды, которую видно возле центра.
// Если она ушла или холст был пуст, опорой служит сама GUI-активность.
export function captureWindowCamera(engine, host, binding, gui) {
  const { x, y, w, h } = viewport(engine, host);
  const { k } = engine.getCamera();
  const cx = x + w / 2, cy = y + h / 2;
  const offset = (id, rect) => ({ id, dx: (cx - rect.x - rect.w / 2) / k, dy: (cy - rect.y - rect.h / 2) / k });
  let near = null, distance = Infinity;
  for (const ref of engine.bodiesInScreenRect(x, y, w, h)) {
    if (!engine.isNodeExpanded(ref)) continue;
    const id = binding.activityOfNode(Number.parseInt(ref, 10));
    const rect = id ? engine.screenRectOf(ref) : null;
    if (!rect) continue;
    const a = offset(id, rect);
    const d = Math.hypot(a.dx, a.dy);
    if (d < distance) { near = a; distance = d; }
  }
  const anchors = near ? [near] : [];
  if (near?.id !== gui) {
    const rect = engine.screenRectOf(binding.nodeOfActivity(gui));
    if (rect) anchors.push(offset(gui, rect));
  }
  return anchors.length ? { gui, k, anchors } : null;
}

export function restoreWindowCamera(engine, host, binding, camera) {
  const { x, y, w, h } = viewport(engine, host);
  const { cx, cy, k } = engine.getCamera();
  for (const anchor of camera.anchors) {
    const i = binding.nodeOfActivity(anchor.id);
    if (!engine.isNodeExpanded(i)) continue;
    const rect = engine.screenRectOf(i);
    if (!rect) continue;
    const ax = cx + (rect.x + rect.w / 2 - x - w / 2) / k;
    const ay = cy + (rect.y + rect.h / 2 - y - h / 2) / k;
    return engine.flyToPoint(ax + anchor.dx, ay + anchor.dy, 0, camera.k);
  }
  return false;
}
