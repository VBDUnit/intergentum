// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВКЛАДКА «ПРОСМОТР ВЛОЖЕНИЯ» — бинарный чанк из ленты во вкладке справа просмотрщиком своего модуля (решение
   владельца 03.11): «Открыть» на карточке вложения, двойной щелчок по картинке, viewer.open() изнутри просмотрщика.
   Id вкладки — id чанка ядра; он же — источник для трубы просмотрщика (чанк из кадров окна). Тип, имя и размер лента
   запомнила, когда показывала вложение (module-viewers.js remember). */

import { bindText, T } from '../core/lang/index.js';
import { filesTexts as FT } from '../views/files/texts.js';
import { moduleViewers } from './module-viewers.js';

export const CHUNK_TAB = 'chunk';

export function defineViewerKind(panel) {
  panel.defineKind(CHUNK_TAB, {
    title: (id) => { const v = moduleViewers(), info = v && v.known(id); return (info && info.name) || id; },
    create(id) {
      const el = document.createElement('div');
      el.className = 'panel-file';
      const body = document.createElement('div');
      body.className = 'panel-file__body';
      const box = document.createElement('div');
      box.className = 'panel-file__viewer';
      body.append(box); el.append(body);
      let demand = null, handle = null;
      function note(text) {
        const p = document.createElement('div');
        p.className = 'panel-file__note';
        bindText(p, text);
        box.replaceChildren(p);
      }
      const fail = reason => note(T(FT.viewerFailed, { reason }));
      function show() {
        if (demand) return;
        const viewers = moduleViewers(), info = viewers?.known(id);
        const request = viewers?.detect(id);
        if (!request) { fail('no viewer'); return; }
        demand = request;
        note(FT.loading);
        request.promise.then(result => {
          if (demand !== request) return;
          const hint = result.ambiguous ? null : result.type || info?.hint;
          const entry = viewers.match(hint);
          if (!entry) { fail('no viewer'); return; }
          box.replaceChildren();
          handle = viewers.mount(box, { entry, source: id, key: `chunk:${id}`, name: info?.name || id,
            size: result.size, onError: err => fail(String(err?.message || err)) });
        }, err => { if (demand === request) fail(err.code || 'failed'); });
      }
      function hide() {
        demand?.release();
        demand = null;
        handle?.destroy();
        handle = null;
        box.replaceChildren();
      }
      return { el, onShow: show, onHide: hide, destroy() { hide(); el.remove(); } };
    },
  });
  const viewers = moduleViewers();
  if (viewers) viewers.setOpener((cid) => panel.open(CHUNK_TAB, cid));
}
