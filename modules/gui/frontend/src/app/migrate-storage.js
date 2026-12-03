// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Preserve preferences and the current window's login before modules read their initial state.
(() => {
  function migrate(store, oldPrefix, keys) {
    for (const key of keys) {
      const old = oldPrefix + '.' + key;
      const current = 'intergentum.' + key;
      const value = store.getItem(old);
      if (value === null) continue;
      if (store.getItem(current) === null) store.setItem(current, value);
      store.removeItem(old);
    }
  }
  try {
    migrate(localStorage, 'fmaos', ['lang', 'lang.backend', 'theme', 'shell', 'panel', 'files.view_as',
      'editor.md_mode', 'director.story', 'graph.orientation']);
    migrate(localStorage, 'r26', ['engineDebug']);
  } catch { /* Browser storage is optional. */ }
  try { migrate(sessionStorage, 'fmaos', ['token', 'window.camera']); } catch { /* Window storage is optional. */ }
})();
