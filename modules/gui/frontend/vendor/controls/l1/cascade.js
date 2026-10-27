// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Cascade — доступ к среде контрола через ближайшего предка с data-*.
// Читается на холодном пути (mount/update), не в кадре. В горячем
// пути контекст наследуется бесплатно через CSS-переменные и селекторы.

export const Cascade = {
  shape(el) {
    const a = el.closest('[data-shape]');
    return a ? a.dataset.shape : 'warm';
  },
  lod(el) {
    const a = el.closest('[data-lod]');
    return a ? (a.dataset.lod | 0) : 2;
  },
  theme(el) {
    const a = el.closest('[data-theme]');
    return a ? a.dataset.theme : 'light';
  },
  hue(el) {
    const v = getComputedStyle(el).getPropertyValue('--own-hue').trim();
    return v || '24';
  },
};
