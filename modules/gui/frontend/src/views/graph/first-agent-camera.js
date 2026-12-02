// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { KIND } from '../../world/world.js';
import { isGuiActivity } from '../activity-look.js';
import { flySecTo } from './fly.js';

export function createFirstAgentCamera({ engine, host, mirror, binding, cam, director }) {
  const A = mirror.A;
  let pending = null;
  const cancel = () => { pending = null; };
  function pendingSlot() {
    const a = mirror.byId.get(pending.id);
    return a !== undefined && A.sgen[a] === pending.sgen && mirror.alive(a) ? a : -1;
  }

  function isChild(slot, gui, mock) {
    if (!A.present[slot] || A.kind[slot] !== KIND.AGENT || !mirror.alive(slot)) return false;
    // У агента между ним и GUI стоит create_agent, иногда и другие тулы. Зеркало сохраняет их как узелки.
    for (let a = A.emitter[slot], depth = 0; a >= 0 && A.present[a] && depth < A.cap; a = A.emitter[a], depth++) {
      if (a === gui || (mock && isGuiActivity(A, a))) return mirror.alive(a);
      if (A.kind[a] !== KIND.TOOL || isGuiActivity(A, a)) return false;
    }
    return false;
  }

  const offMirror = mirror.watch((ch) => {
    // Снимок и перемотка приносят уже существовавшие ноды. Повод для перелёта даёт живое рождение.
    if (ch.resets || mirror.worldView?.state.shown) { cancel(); return; }
    if (pending && pendingSlot() < 0) cancel();
    if (pending || director.on || !ch.created.length) return;
    const mock = mirror.sourceCfg?.kind === 'mock';
    const gui = mirror.byId.get(mirror.guiActivityId);
    if (gui === undefined && !mock) return;
    const newborns = new Set(ch.created.filter((a) => isChild(a, gui, mock)));
    if (!newborns.size) return;
    for (const a of mirror.byId.values()) if (!newborns.has(a) && isChild(a, gui, mock)) return;

    let first = null;
    for (const a of newborns) {
      if (first === null || A.created[a] < A.created[first] ||
          (A.created[a] === A.created[first] && A.id[a] < A.id[first])) first = a;
    }
    pending = { id: A.id[first], sgen: A.sgen[first] };
  });
  const offCam = cam.onUser((kind) => { if (kind === 'nav') cancel(); });
  const offDirector = director.watch((on) => { if (on) cancel(); });

  return {
    afterFrame() {
      if (!pending) return;
      if (pendingSlot() < 0) { cancel(); return; }
      const i = binding.nodeOfActivity(pending.id);
      if (!engine.isNodeExpanded(i)) return;
      cancel();
      engine.flyTo([i], flySecTo(engine, host, i));
    },
    cancel,
    destroy() { cancel(); offMirror(); offCam(); offDirector(); },
  };
}
