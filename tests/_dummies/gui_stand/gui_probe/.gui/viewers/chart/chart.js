// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
const output = document.querySelector('#value');
const canvas = document.querySelector('#chart');
function draw(data) {
  const dark = viewer.theme === 'dark';
  const v = data?.n ?? data;
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, 100, 12);
  ctx.fillStyle = dark ? '#fff' : '#000';
  ctx.fillRect(0, 0, Number(v) || 0, 12);
  output.textContent = v ?? 'empty';
  window.parent.postMessage({ exampleChart: true, value: v, theme: viewer.theme, lang: viewer.lang }, '*');
}
viewer.on('data', draw);
viewer.onTheme(() => draw(viewer.data));
viewer.onLang(() => draw(viewer.data));
viewer.setHeight(55);
