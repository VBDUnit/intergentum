// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Spinner — единый контрол ожидания (letter_feed_design §21).
//
// Одна крутилка на всю либу: и загрузка чанка после сброса файла, и пустой слот
// под ответ тула, и что угодно ещё. Правишь её вид — правится везде, а не в трёх
// местах с расхождением.
//
// Два режима:
//   неопределённый (value == null) — «что-то выполняется», кольцо крутится;
//   определённый (0..1)           — дуга заполнена на долю, крутки нет.
//
// Крутится conic-gradient + rotate на СЛОЕ: градиент растеризуется один раз,
// каждый кадр двигается только трансформ — композитор, ни раскладки, ни
// перерисовки, наши кадры не тратятся. filter/backdrop-filter запрещены — вот
// они считаются каждый кадр.
//
// Дуга прогресса — тем же conic-gradient, но с жёсткой границей по --p: доля
// в градиенте это не анимация, а перерисовка одного слоя при смене значения.
//
// LOD: 2 — кольцо и подпись; 1 — только кольцо, мельче; 0 — точка-силуэт
// (на таком масштабе кольцо не читается, а мигающая точка читается).
// Пигмент — из каскада own-hue: крутилка в туловом пузыре холодная и
// квадратная, в агентном тёплая и круглая, как всё остальное.

import {Pool}   from '../l1/pool.js';
import {Ticker} from '../l1/ticker.js';

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-spin';

  // Силуэт (LOD 0): пульсирующая точка. Класс lod-silhouette НЕ ставим —
  // он предназначен для силуэта целого контрола/ячейки, а не внутренней
  // детали, и в стенде глобальное правило .lod-silhouette (96×48, свой тон
  // и радиус) перебивало наше оформление точки. Крутилка переключает LOD
  // собственным data-lod-view, глобальный класс ей не нужен.
  const dot = document.createElement('div');
  dot.className = 'ctrl-spin__dot';

  // Тело (LOD 1/2): кольцо + подпись.
  const body = document.createElement('div');
  body.className = 'ctrl-spin__body';
  const ring = document.createElement('div');
  ring.className = 'ctrl-spin__ring';
  const label = document.createElement('span');
  label.className = 'ctrl-spin__label';
  body.append(ring, label);

  node.append(dot, body);

  let lastP = -1, lastMode = '', lastLabel = null;

  return {
    node, ring, kind: 'spin',
    opts: null,

    mount(host, opts) {
      host.appendChild(node);
      this.update(opts);
    },

    update(opts) {
      const o = this.opts = Object.assign(
        {value: null, label: '', lod: 2, size: 0}, this.opts || {}, opts || {});

      // Неопределённый режим — единственный источник вращения.
      const mode = (o.value == null) ? 'busy' : 'progress';
      if (mode !== lastMode) {
        lastMode = mode;
        node.dataset.mode = mode;
      }
      if (mode === 'progress') {
        let p = +o.value;
        if (!(p >= 0)) p = 0; else if (p > 1) p = 1;
        // Дробь легальна в модели, в DOM уходит округлённой до процента:
        // чаще менять смысла нет, глаз не различает.
        const pct = Math.round(p * 100);
        if (pct !== lastP) {
          lastP = pct;
          node.style.setProperty('--p', pct + '%');
        }
      } else if (lastP !== -1) {
        lastP = -1;
        node.style.removeProperty('--p');
      }

      const lodStr = String(o.lod == null ? 2 : o.lod);
      if (node.dataset.lodView !== lodStr) node.dataset.lodView = lodStr;

      if (o.size) node.style.setProperty('--spin-sz', o.size + 'px');
      else node.style.removeProperty('--spin-sz');

      const text = o.label || '';
      if (text !== lastLabel) {
        lastLabel = text;
        label.textContent = text;
        if (text) delete label.dataset.empty; else label.dataset.empty = '';
      }
      Ticker.request();
    },

    unmount() {
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      this.opts = null;
      lastP = -1; lastMode = ''; lastLabel = null;
      node.removeAttribute('style');
      for (const k of Object.keys(node.dataset)) delete node.dataset[k];
      label.textContent = '';
      delete label.dataset.empty;
    },
  };
}

Pool.define('spin', factory);

export const Spinner = {
  lease() { return Pool.lease('spin'); },
  release(c) { Pool.release('spin', c); },
};
