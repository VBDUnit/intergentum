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
      const viewers = moduleViewers(), info = viewers && viewers.known(id);
      const fail = (reason) => { const p = document.createElement('div'); p.className = 'panel-file__note'; bindText(p, T(FT.viewerFailed, { reason })); box.replaceChildren(p); };
      let handle = null, alive = true;
      const demand = viewers?.detect(id);
      if (!demand) fail('no viewer');
      else demand.promise.then(result => {
        if (!alive) return;
        const hint = result.ambiguous ? null : result.type || info?.hint;
        const entry = viewers.match(hint);
        if (!entry) { fail('no viewer'); return; }
        handle = viewers.mount(box, { entry, source: id, key: `chunk:${id}`, name: info?.name || id,
          size: result.size, onError: err => fail(String(err?.message || err)) });
      }, err => { if (alive) fail(err.code || 'failed'); });
      return { el, onShow() {}, onHide() {}, destroy() { alive = false; demand?.release(); handle?.destroy(); el.remove(); } };
    },
  });
  const viewers = moduleViewers();
  if (viewers) viewers.setOpener((cid) => panel.open(CHUNK_TAB, cid));
}
