// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

export function graphEndpoints(engine, binding, mirror) {
  // Номер места недостаточен и в движке, и в зеркале. Сохраняем обе
  // привязки ещё до отправки списка кандидатов.
  function endpoint(ref) {
    if (!ref) return null;
    const i = Number(ref.split('.')[0]), act = binding.activityOfNode(i);
    if (!act || engine.nodeIdOf(i) !== ref) return null;
    const slot = mirror.byId.get(act);
    if (slot === undefined || !mirror.alive(slot)) return null;
    return {ref, act, i, birth: binding.birthOfBody(i), slot, gen: mirror.A.sgen[slot]};
  }
  function same(a, b) {
    return !!a && !!b && a.ref === b.ref && a.act === b.act && a.birth === b.birth && a.slot === b.slot && a.gen === b.gen;
  }
  return {endpoint, same};
}
