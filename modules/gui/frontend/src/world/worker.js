// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Воркер контура 1: тонкая обёртка над core.js. На «жив?» сторожа окна (link.js) отвечает здесь, мимо ядра контура:
// ответ значит «цикл событий воркера идёт», и долгий кадр в очереди его не задерживает.
import { createCore } from './core.js';

const core = createCore((msg, transfer) => self.postMessage(msg, transfer || []));
self.onmessage = (e) => {
  if (e.data && e.data.type === 'ping') { self.postMessage({ type: 'pong', n: e.data.n }); return; }
  core.onMessage(e.data);
};
