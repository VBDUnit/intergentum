// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// ImageChunk — просмотрщик картиночного чанка (дебажный для стенда, всегда одна
// и та же картинка). Пример внешнего комплекса типа: модуль регистрирует
// свой просмотрщик, а либа про тип ничего не знает.
//
// ГЕОМЕТРИЮ ДЕРЖИТ БРАУЗЕР, а не JS: aspect-ratio из собственных w/h чанка
// плюс кламп по max-height. Место занято до единого байта картинки, так что
// подъехавшее изображение ничего не сдвигает.
//
// Показ только через <img> (render: 'img' при регистрации) — для обычных
// форматов просто факт, а для SVG единственный безопасный путь вне песочницы.
//
// chunk: {type:'image', src, w, h}   w/h — собственные габариты (для аспекта)
// LOD:  0 — плашка-силуэт без картинки (цвет из каскада)
//       1 — сжатая полоса с кропом
//       2 — полный аспект, кламп по максимуму

import {Pool}       from '../l1/pool.js';
import {Ticker}     from '../l1/ticker.js';
import {ChunkState} from '../l1/state_bank.js';

// Дебажный чанк стенда: одна картинка на всех.
export const DEBUG_IMAGE_CHUNK = {
  type: 'image',
  src: '../assets/debug/sunset.jpg',
  w: 960,
  h: 540,
};

const mounted = new Set();
Ticker.register('write', () => { for (const c of mounted) c._write(); });

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-chunk-img';
  const img = document.createElement('img');
  img.className = 'ctrl-chunk-img__body';
  img.decoding = 'async';
  img.alt = '';
  node.appendChild(img);

  let lastAr = '', lastSrc = '', lastLod = -1, lastFit = null;

  const onLoad = () => { node.dataset.ready = ''; };

  // Вид — UI-состояние в банке по ключу чанка (§16): пользователь переключил,
  // ушёл прокруткой, вернулся — вид тот же, хотя узел за это время сходил
  // в пул и вернулся другим экземпляром. Не трогали — записи нет.
  //
  // Переключается НЕПРОЗРАЧНОСТЬ, а не кадрировка: смена cover/contain
  // на почти квадратном кадре практически невидна, и проверить «сработал
  // клик или нет» было невозможно. Прозрачность видна всегда и на любом
  // содержимом — значит годится как проверка самого механизма банка.
  // Геометрию не меняет — лента не дёргается.
  const toggleView = () => {
    const o = ctrl.opts;
    const id = o && o.chunk && o.chunk.id;
    if (!id) return false;
    const now = ChunkState.read(id, 'dim', false);
    if (now) ChunkState.clear(id, 'dim');
    else ChunkState.set(id, 'dim', true);
    Ticker.request();
    return true;
  };

  const ctrl = {
    node, img, opts: null,
    toggleView,
    // Подтверждение, что пропорция уже записана в фазе write.
    // Хозяин может принять замер, полученный после этой записи.
    hasAspect(w, h) { return lastAr === w + ' / ' + h; },

    _write() {
      const o = this.opts;
      if (!o) return;
      const lod = o.lod | 0;
      if (lod !== lastLod) { lastLod = lod; node.dataset.lodView = String(lod); }
      // Геометрию держит браузер: отдаём ему аспект из собственных w/h
      // чанка и в высоту больше не лезем. Место занято до единого
      // байта картинки — JS для этого не нужен вовсе.
      const ch = o.chunk;
      const ar = (ch && ch.w && ch.h) ? (ch.w + ' / ' + ch.h) : '16 / 9';
      if (ar !== lastAr) {
        lastAr = ar;
        node.style.setProperty('--ar', ar);
        o.onAspectApplied?.();
      }
      // LOD 0 — плашка-силуэт, картинку не грузим вообще.
      const src = lod === 0 ? '' : ((ch && ch.src) || '');
      if (src !== lastSrc) {
        lastSrc = src;
        delete node.dataset.ready;
        if (src) img.src = src; else img.removeAttribute('src');
      }
      const dim = (ch && ch.id) ? ChunkState.read(ch.id, 'dim', false) : false;
      if (dim !== lastFit) {
        lastFit = dim;
        if (dim) node.dataset.dim = ''; else node.removeAttribute('data-dim');
      }
    },

    mount(host, opts) {
      host.appendChild(node);
      mounted.add(this);
      img.addEventListener('load', onLoad);
      this.update(opts);
    },

    update(opts) {
      const prev = this.opts;
      this.opts = Object.assign({chunk: null, lod: 2, width: 0}, prev || {}, opts || {});
      const o = this.opts;
      if (!prev || prev.chunk !== o.chunk || prev.lod !== o.lod || prev.width !== o.width) {
        Ticker.request();
      }
    },

    setWidth(w) { this.update({width: w}); },
    setLod(lod) { this.update({lod}); },

    unmount() {
      mounted.delete(this);
      img.removeEventListener('load', onLoad);
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      this.opts = null;
      lastAr = ''; lastSrc = ''; lastLod = -1; lastFit = null;
      node.removeAttribute('style');
      delete node.dataset.ready;
      delete node.dataset.lodView;
      img.removeAttribute('src');
    },
  };
  return ctrl;
}

Pool.define('chunk-img', factory);

// Комплекс типа: измеритель + просмотрщик. Ровно то, что будет регистрировать
// внешний модуль для своего типа контента.
export const ImageChunk = {
  type: 'image',
  lease() { return Pool.lease('chunk-img'); },
  release(c) { Pool.release('chunk-img', c); },
};
