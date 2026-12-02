// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТЕЛА ВЛОЖЕНИЙ — лениво из зеркала.

   Тело бинарного чанка в модели — заглушка; байты берутся по запросу (mirror.fetchBody → ядро → источник), только
   когда чанк показан (картинка в окне ленты) или пользователь нажал «Скачать». Картинки — ссылкой на Blob и с
   собственными габаритами (для пропорции места в ленте); общие для всех мест показа, не больше CACHE_CAP (старые
   ссылки отзываются).

   ref — где тело: {slot, sgen, index} (сообщение по слоту и поколению, номер чанка) — из chunks.js. */

import { moduleViewers } from '../../viewers/module-viewers.js';
import { contentError } from '../../viewers/capacity.js';

const CACHE_CAP = 96;

// Ключ тела: id чанка ядра (чанк неизменяем — тот же id, те же байты; переживает I-кадр), нет id — где лежит сейчас
const keyOf = (ref) => ref.preview ?? (ref.cid ? `id:${ref.cid}` : `${ref.slot}:${ref.sgen}:${ref.index}`);

export function createBodies(mirror) {
  let worldGeneration = 0;
  const images = new Map();     // ключ → { state: 'loading'|'ready', url, w, h, promise } (порядок — давность)
  mirror.watch(changes => {
    if (!changes.world && (!changes.resets || changes.archiveContinuation)) return;
    for (const [k, e] of images) forget(k, e);
    worldGeneration++;
  });

  function touch(k, e) { images.delete(k); images.set(k, e); }

  function forget(k, e) {
    e.scope.close();
    if (e.url) URL.revokeObjectURL(e.url);
    images.delete(k);
  }

  function evict(allUnused = false) {
    for (const [k, e] of images) {
      if (!allUnused && images.size <= CACHE_CAP) break;
      if (e.state === 'loading' || e.users) continue;
      forget(k, e);
    }
  }
  moduleViewers()?.setPreviewEviction?.(() => evict(true));

  const bytesOf = (ref) => mirror.fetchBody(ref.slot, ref.sgen, ref.index);

  return {
    get worldGeneration() { return worldGeneration; },
    /* Картинка, если уже готова: { url, w, h } | null. */
    imageNow(ref) {
      const e = images.get(keyOf(ref));
      return e && e.state === 'ready' ? e : null;
    },
    imageGeometry(ref) { return images.get(keyOf(ref))?.geometry ?? null; },
    imageDescribed(ref) { return images.get(keyOf(ref))?.described; },
    /* Картинка: → Promise<{ url, w, h }>. Повторный запрос того же тела — тот же промис. */
    image(ref, mime, manual = false) {
      const k = keyOf(ref);
      let e = images.get(k);
      if (e) { e.users++; touch(k, e); return e.promise; }
      const source = ref.preview ?? ref.cid;
      const viewers = moduleViewers(), scope = viewers.previewScope(source);
      if (manual) scope.promote();
      e = { state: 'loading', url: null, w: 0, h: 0, promise: null, scope, users: 1 };
      const entry = viewers.match(mime);
      e.described = (async () => {
        if (!entry) throw Object.assign(new Error('unknown_dimensions'), { code: 'unknown_dimensions' });
        const answer = await viewers.call(entry.viewer, source, 'gui.preview', {}, null, scope);
        await scope.describe(() => Promise.resolve(answer.payload));
        if (answer.payload?.error || !Number.isSafeInteger(answer.payload?.decoded_bytes)) {
          throw Object.assign(new Error('unknown_dimensions'), { code: 'unknown_dimensions' });
        }
        await scope.waitForMemory(answer.payload.decoded_bytes);
        const { width_px: w, height_px: h } = answer.payload;
        if (Number.isSafeInteger(w) && w > 0 && Number.isSafeInteger(h) && h > 0) e.geometry = { w, h };
      })();
      e.promise = e.described.then(() => viewers.body(source, scope)).then((bytes) => {
        const url = URL.createObjectURL(new Blob([bytes], { type: mime || 'application/octet-stream' }));
        const img = new Image();
        img.src = url;
        return img.decode().then(() => {
          if (images.get(k) !== e) { URL.revokeObjectURL(url); throw contentError('cancelled'); }
          Object.assign(e, { state: 'ready', url, w: img.naturalWidth, h: img.naturalHeight });
          scope.complete();
          return e;
        }, (err) => { URL.revokeObjectURL(url); throw err; });
      }).catch((err) => { scope.close(); if (images.get(k) === e) images.delete(k); throw err; });
      images.set(k, e);
      evict();
      return e.promise;
    },
    releaseImage(ref) {
      const k = keyOf(ref), e = images.get(k);
      if (!e) return;
      e.users = Math.max(0, e.users - 1);
      if (!e.users && (e.state === 'loading' || typeof ref.preview === 'object')) forget(k, e);
      else if (!e.users && moduleViewers()?.waitingForPreviewBudget) evict(true);
    },
    /* Отдать тело файлом (плашка «Скачать»). */
    async download(ref, name, mime) {
      const view = mirror.worldView?.state;
      const location = view && view.phase !== 'idle' ? view.phase === 'ready' && mirror.currentFeedChunk(ref) : ref;
      if (!location) throw contentError('not-found');
      const bytes = await bytesOf(location);
      const url = URL.createObjectURL(new Blob([bytes], { type: mime || 'application/octet-stream' }));
      const a = document.createElement('a');
      a.href = url; a.download = name || 'file';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    },
  };
}
