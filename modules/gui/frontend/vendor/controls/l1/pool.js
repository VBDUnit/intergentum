// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Pool — типизированные пулы {ctrl, node} пар. Ни одного createElement
// в горячем пути: аренда/возврат готовых пар. При возврате контрол
// обязан очиститься (reset), а его node — быть отсоединён от DOM.

const pools = new Map();

export const Pool = {
  define(type, factory) {
    if (pools.has(type)) throw new Error('[pool] тип уже определён: ' + type);
    pools.set(type, {factory, free: [], leased: 0});
  },

  lease(type) {
    const p = pools.get(type);
    if (!p) throw new Error('[pool] неизвестный тип: ' + type);
    p.leased++;
    if (p.free.length) return p.free.pop();
    return p.factory();
  },

  release(type, obj) {
    const p = pools.get(type);
    if (!p) throw new Error('[pool] неизвестный тип: ' + type);
    if (obj.reset) obj.reset();
    const node = obj.node;
    if (node && node.parentNode) node.parentNode.removeChild(node);
    p.free.push(obj);
    p.leased--;
  },

  warm(type, n) {
    const p = pools.get(type);
    if (!p) throw new Error('[pool] неизвестный тип: ' + type);
    for (let i = 0; i < n; i++) p.free.push(p.factory());
  },

  stats(type) {
    const p = pools.get(type);
    if (!p) return null;
    return {free: p.free.length, leased: p.leased};
  },

  allStats() {
    const out = {};
    for (const [type, p] of pools) out[type] = {free: p.free.length, leased: p.leased};
    return out;
  },
};
