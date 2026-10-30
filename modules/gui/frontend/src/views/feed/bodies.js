// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТЕЛА ВЛОЖЕНИЙ — лениво из зеркала.

   Тело бинарного чанка в модели — заглушка; байты берутся по запросу (mirror.fetchBody → ядро → источник), только
   когда чанк показан (картинка в окне ленты) или пользователь нажал «Скачать». Картинки — ссылкой на Blob и с
   собственными габаритами (для пропорции места в ленте); общие для всех мест показа, не больше CACHE_CAP (старые
   ссылки отзываются).

   ref — где тело: {slot, sgen, index} (сообщение по слоту и поколению, номер чанка) — из chunks.js. */

const CACHE_CAP = 96;

// Ключ тела: id чанка ядра (чанк неизменяем — тот же id, те же байты; переживает I-кадр), нет id — где лежит сейчас
const keyOf = (ref) => (ref.cid ? `id:${ref.cid}` : `${ref.slot}:${ref.sgen}:${ref.index}`);

export function createBodies(mirror) {
  const images = new Map();     // ключ → { state: 'loading'|'ready', url, w, h, promise } (порядок — давность)

  function touch(k, e) { images.delete(k); images.set(k, e); }

  function evict() {
    for (const [k, e] of images) {
      if (images.size <= CACHE_CAP) break;
      if (e.state === 'loading') continue;
      if (e.url) URL.revokeObjectURL(e.url);
      images.delete(k);
    }
  }

  const bytesOf = (ref) => mirror.fetchBody(ref.slot, ref.sgen, ref.index);

  return {
    /* Картинка, если уже готова: { url, w, h } | null. */
    imageNow(ref) {
      const e = images.get(keyOf(ref));
      return e && e.state === 'ready' ? e : null;
    },
    /* Картинка: → Promise<{ url, w, h }>. Повторный запрос того же тела — тот же промис. */
    image(ref, mime) {
      const k = keyOf(ref);
      let e = images.get(k);
      if (e) { touch(k, e); return e.promise; }
      e = { state: 'loading', url: null, w: 0, h: 0, promise: null };
      e.promise = bytesOf(ref).then((bytes) => {
        const url = URL.createObjectURL(new Blob([bytes], { type: mime || 'application/octet-stream' }));
        const img = new Image();
        img.src = url;
        return img.decode().then(() => {
          Object.assign(e, { state: 'ready', url, w: img.naturalWidth, h: img.naturalHeight });
          return e;
        }, (err) => { URL.revokeObjectURL(url); throw err; });
      }).catch((err) => { if (images.get(k) === e) images.delete(k); throw err; });   // следующий показ — новая попытка
      images.set(k, e);
      evict();
      return e.promise;
    },
    /* Отдать тело файлом (плашка «Скачать»). */
    async download(ref, name, mime) {
      const bytes = await bytesOf(ref);
      const url = URL.createObjectURL(new Blob([bytes], { type: mime || 'application/octet-stream' }));
      const a = document.createElement('a');
      a.href = url; a.download = name || 'file';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    },
  };
}
