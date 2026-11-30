// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Применение общей подписи и заливки шапки к телу движка. */
import { Lang } from '../../core/lang/index.js';
import { KIND } from '../../world/world.js';
import { activityCaption, readCaption } from '../activity-caption.js';

export function createCaptions(engine, binding, mirror) {
  const A = mirror.A;
  const applied = new Map();   // id активности → вид, уже переданный движку
  const pending = new Set();   // id активностей с ключами, у которых тела ещё нет

  function look(a, refreshLabel = false) {
    const id = A.id[a];
    if (!id || A.kind[a] === KIND.ROOM) return;
    const body = binding.nodeOfActivity(id);
    const v = readCaption(A.meta[a]);
    const was = applied.get(id);
    const customized = v.caption != null || v.progress != null || v.functionTitle != null;
    pending.delete(id);
    if (!customized && !was) return;
    if (body < 0) { applied.delete(id); if (customized) pending.add(id); return; }
    const label = activityCaption(A, a, v);
    const birth = binding.birthOfBody(body);
    const next = { body, birth, label, progress: v.progress, color: v.progress != null ? v.color : null };
    const newBody = !was || was.body !== body || was.birth !== birth;
    const patch = {};
    if (newBody || refreshLabel || was.label !== label) patch.kind = label;
    if (newBody || was.progress !== next.progress) patch.progress = next.progress;
    if (newBody || was.color !== next.color) patch.progressColor = next.color;
    if (Object.keys(patch).length) engine.setNodeLook(body, patch);
    if (customized) applied.set(id, next); else applied.delete(id);
  }

  for (const a of mirror.byId.values()) look(a);
  const offWatch = mirror.watch((ch) => {
    if (ch.world) applied.clear();
    for (const { id } of ch.gone || []) { applied.delete(id); pending.delete(id); }
    if (ch.resets || ch.world) {
      pending.clear();
      for (const a of mirror.byId.values()) look(a);
    } else {
      for (const list of [ch.created, ch.attr]) for (const a of list || []) look(a);
    }
    for (const a of ch.died || []) { applied.delete(A.id[a]); pending.delete(A.id[a]); }
  });
  // язык сменился — исходное название другое: перерисовать только свои заголовки
  const offLang = Lang.watch(() => {
    for (const id of [...applied.keys()]) {
      const a = mirror.byId.get(id);
      if (a !== undefined) look(a, true);
    }
  });

  return {
    /* такт графа: тело родилось позже или сменилось — применить заново */
    sync() {
      for (const [id, w] of applied) {
        const body = binding.nodeOfActivity(id);
        if (body === w.body && binding.birthOfBody(body) === w.birth) continue;
        const a = mirror.byId.get(id);
        if (a !== undefined) look(a);
      }
      for (const id of [...pending]) if (binding.nodeOfActivity(id) >= 0) { const a = mirror.byId.get(id); if (a !== undefined) look(a); else pending.delete(id); }
    },
    destroy() { offWatch(); offLang(); applied.clear(); pending.clear(); },
  };
}
