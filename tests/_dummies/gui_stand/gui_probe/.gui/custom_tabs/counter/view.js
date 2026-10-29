// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Пробная вкладка стенда: значение модели и кнопка. */
export function mount(host, api) {
  const out = api.el('div', 'probe', host);
  const paint = () => {
    const m = api.module, model = Object.assign({}, m && m.i ? m.i.model : {});
    for (const p of m ? m.p : []) Object.assign(model, p.set);
    out.textContent = Object.entries(model).map(([k, v]) => k + '=' + v).join(' ');
  };
  const off = api.on('state', paint);
  paint();
  return { destroy() { off(); } };
}
