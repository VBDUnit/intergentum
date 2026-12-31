// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// ChunkHost + реестр комплексов типа (M3 шаг 4).
//
// Реестр — точка расширения СНАРУЖИ. Модуль системы, добавляющий тип
// мультимодального контента (3D, видео, что угодно), регистрирует не просто
// просмотрщик, а КОМПЛЕКС:
//
//   ChunkRegistry.register('mesh3d', {
//     lease() → ctrl, release(ctrl),       // просмотрщик из своего пула
//     interactive: true,                   // внутри живут контролы
//     trust: 'iframe',                     // native | iframe
//     preview(chunk) → {label} | null,     // плашка до готовности тела
//   });
//
// Либа привозит ДВА комплекса: текстовый (на нём висит стрим-путь) и
// fallback для незарегистрированного типа. Картиночный — пример внешнего,
// регистрируется приложением, хотя лежит в l4.
//
// ИЗМЕРИТЕЛЯ У КОМПЛЕКСА НЕТ и не будет. Он был контрактом пиксельной
// модели скролла: тогда требовались высоты ВСЕГО, включая невидимое.
// После перехода на якорь+окно (l1/reel.js) высоты читаются из DOM, а для
// ещё не смонтированных берётся средняя по окну — промах самоисправляется
// за один кадр. Предсказание перестало быть нужным, а вместе с ним ушла
// и вся машинерия его проверки: без обещания нечему врать.
// Комплексу достаточно уметь рисовать.

import {bindAction, bindInputTarget, pointerKey} from '../l1/input.js';
import {Pool} from '../l1/pool.js';
import {Texts, liveSet} from '../l1/texts.js';

const liveFb = liveSet();

const types = new Map();

// SVG узнаём по всему, что комплекс о себе сообщил: имя типа, mime,
// расширения. Строгого реестра у нас нет, а цена ошибок разная: ложное
// срабатывание — внятная ошибка при регистрации, пропуск — тихая дыра.
function isSvgType(type, complex) {
  const bag = [type, complex.mime, complex.ext];
  if (Array.isArray(complex.mimes)) bag.push(...complex.mimes);
  if (Array.isArray(complex.exts))  bag.push(...complex.exts);
  for (const v of bag) {
    if (v && String(v).toLowerCase().indexOf('svg') >= 0) return true;
  }
  return false;
}

export const ChunkRegistry = {
  register(type, complex) {
    if (!type) throw new Error('[chunk] register: тип обязателен');
    if (!complex || typeof complex.lease !== 'function' || typeof complex.release !== 'function') {
      throw new Error('[chunk] register("' + type + '"): нужны lease/release');
    }
    // ЗАПРЕТ SVG МИМО БЕЗОПАСНЫХ ПУТЕЙ.
    // SVG — НЕ картинка, а документ со скриптами. В <img> он инертен, а через
    // <object>/<embed>/вставку разметки браузер грузит его как документ —
    // и скрипт внутри исполняется С ПРАВАМИ ФРОНТЕНДА (временная ссылка на
    // брошенный файл считается нашей). То есть не «чужая страница в рамке»,
    // а полноценный свой код с доступом ко всему интерфейсу.
    //
    // Защита не от злого умысла, а от незнания: автор модуля скорее всего
    // просто не знает, что SVG выводится не только через <img>. Поэтому
    // отказ громкий и с объяснением, а не тихая деградация.
    //
    // Два разрешённых пути: render: 'img' (инертный битмап) и trust: 'iframe'
    // (песочница без allow-same-origin: скрипты работают, прав фронтенда нет).
    // Интерактивность второму пути не мешает.
    const trust = complex.trust === 'iframe' ? 'iframe' : 'native';
    const render = complex.render === 'img' ? 'img' : null;
    if (isSvgType(type, complex) && trust !== 'iframe' && render !== 'img') {
      throw new Error(
        '[chunk] register("' + type + '"): SVG — документ со скриптами, а не картинка. ' +
        'Разрешено два пути: render: \'img\' (браузер рисует битмапом, скрипты ' +
        'выключены) или trust: \'iframe\' (песочница; интерактивность работает). ' +
        'Через <object>/<embed>/вставку разметки скрипт внутри SVG получит права ' +
        'фронтенда — доступ ко всему интерфейсу.');
    }
    types.set(type, {
      type,
      lease: complex.lease,
      release: complex.release,
      interactive: !!complex.interactive,
      trust,
      render,
      estimateHeight: complex.estimateHeight,
      preview: typeof complex.preview === 'function' ? complex.preview : null,
    });
  },
  unregister(type) { types.delete(type); },
  has(type) { return types.has(type); },
  get(type) { return types.get(type) || null; },
  list() { return Array.from(types.keys()); },
};

// ── Fallback: тип не зарегистрирован ─────────────────────────────
// Не глухая плашка, а ссылка на скачивание: показать нечем, но файл отдать
// можно. Имя файла = идентификатор чанка — по канону ядра он оканчивается
// расширением, под которым такой контент обычно хранят, так что выдумывать
// имя не надо.
function fbFactory() {
  const node = document.createElement('div');
  node.className = 'ctrl-chunk-fb';
  node.setAttribute('role', 'button');
  node.tabIndex = 0;
  const arrow = document.createElement('span');
  arrow.className = 'ctrl-chunk-fb__arrow';
  arrow.textContent = '↓';
  const label = document.createElement('span');
  label.className = 'ctrl-chunk-fb__label';
  const name = document.createElement('span');
  name.className = 'ctrl-chunk-fb__name';
  node.append(arrow, label, name);

  let chunk = null, onDownload = null;

  const paint = () => {
    const has = !!(chunk && chunk.type);
    label.textContent = Texts.t(has ? 'chunk.download' : 'chunk.empty');
    name.textContent = has ? fileNameOf(chunk) : '';
    if (has) {
      const tip = Texts.t('chunk.downloadFile', {name: fileNameOf(chunk)});
      node.title = tip;
      node.setAttribute('aria-label', tip);
    } else {
      node.removeAttribute('title');
      node.removeAttribute('aria-label');
    }
  };

  // Идентификатор уже несёт расширение — берём как есть. Если не несёт,
  // подставляем тип: честнее, чем безымянный bin.
  const fileNameOf = (ch) => {
    if (!ch) return 'chunk';
    const id = ch.id || ch.chunkId || '';
    if (id && /\.[a-z0-9]{1,8}$/i.test(id)) return id;
    const base = id || 'chunk';
    return ch.type ? base + '.' + ch.type : base;
  };

  const fire = (e) => {
    e.preventDefault?.();
    const fname = fileNameOf(chunk);
    if (onDownload) { onDownload(chunk, fname); return; }
    const src = chunk && (chunk.src || chunk.url);
    if (!src) return;
    const a = document.createElement('a');
    a.href = src;
    a.download = fname;
    a.rel = 'noopener';
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  };
  const onKey = (e) => { if (e.key === 'Enter' || e.key === ' ') fire(e); };

  return {
    node, kind: 'fallback',
    mount(host, opts) {
      host.appendChild(node);
      liveFb.add(this);
      this._action = bindAction(node, fire, () => !node.hasAttribute('data-dead'));
      node.addEventListener('keydown', onKey);
      this.update(opts);
    },
    update(opts) {
      const o = opts || {};
      chunk = o.chunk || null;
      onDownload = o.onDownload || null;
      paint();
      // Нет адреса и нет обработчика — кнопка мёртвая, не врём про это.
      const armed = !!(onDownload || (chunk && (chunk.src || chunk.url)));
      if (armed) delete node.dataset.dead; else node.dataset.dead = '';
    },
    _relabel() { paint(); },
    unmount() {
      liveFb.delete(this);
      this._action?.close();
      node.removeEventListener('keydown', onKey);
      if (node.parentNode) node.parentNode.removeChild(node);
    },
    reset() {
      this.unmount();
      label.textContent = ''; name.textContent = '';
      node.removeAttribute('title');
      node.removeAttribute('aria-label');
      delete node.dataset.dead;
      chunk = null; onDownload = null;
    },
  };
}
Pool.define('chunk-fb', fbFactory);

const fallbackComplex = {
  type: 'fallback',
  lease() { return Pool.lease('chunk-fb'); },
  release(c) { Pool.release('chunk-fb', c); },
  interactive: false,
  trust: 'native',
  preview: null,
};

// ── ChunkHost ────────────────────────────────────────────────────
// Слот: держит тело нужного типа, плашку-превью до готовности, и сверяет
// контракт измерителя. Живёт в пуле, как остальные атомы.

const hosts = new Set();
// Плашка-превью внешнего комплекса — его текст (preview(chunk).label); при
// смене языка спрашиваем заново: комплекс вправе брать подпись из словаря.
Texts.onChange(() => { for (const h of Array.from(hosts)) h._relabelPreview(); });

function hostFactory() {
  const node = document.createElement('div');
  node.className = 'ctrl-chunk';
  const prev = document.createElement('div');
  prev.className = 'ctrl-chunk__preview';
  const bodyWrap = document.createElement('div');
  bodyWrap.className = 'ctrl-chunk__body';
  node.append(prev, bodyWrap);

  let complex = null;   // текущий комплекс
  let inner = null;     // арендованный просмотрщик

  // Клик делегируется просмотрщику, если тот предлагает toggleView. Общий
  // контракт, а не знание про картинки.
  //
  // Слушает СЛОТ: он владеет узлом и живёт всю жизнь строки, а
  // просмотрщик внутри пересоздаётся при смене типа и ездит в свой пул.
  //
  // ГРАНИЦА: если внутри чанка есть СВОЕ действие (ссылка, кнопка,
  // скачивание, шапка складки, песочница, поле ввода) — оно главнее,
  // смена вида его бы перебила. Проверяем ПО СОДЕРЖИМОМУ, а не по типу:
  // либа не знает, что внутри внешнего комплекса.
  const INTERACTIVE = 'a, button, input, textarea, select, summary,' +
    ' iframe, [contenteditable="true"], [role="button"], [tabindex]';
  // Смена вида, сделанная ПЕРВЫМ щелчком двойного: двойной её откатывает,
  // чтобы «открыть» не оставляло чанк в другом виде. Без задержки одинарного.
  let toggledBy = null;
  const onSlotClick = (e, pair) => {
    if (!inner || typeof inner.toggleView !== 'function') return;
    // Второй щелчок двойного — не смена вида (иначе вид мигнул бы туда-обратно).
    if ((e.detail >= 2 || pair) && canOpen()) return;
    const t = e.target;
    if (t && t.closest && t.closest(INTERACTIVE)) return;
    // Выделяли текст, а не кликали — не наше событие.
    const sel = !pointerKey(e) && window.getSelection?.();
    if (sel && !sel.isCollapsed && sel.toString().length > 0) return;
    if (inner.toggleView()) { e.preventDefault?.(); toggledBy = {key: pointerKey(e), time: e.timeStamp}; }
  };

  // Л-16: двойной щелчок по НЕтекстовому чанку — «открыть крупно» (onOpen).
  // Свои действия чанка (кнопки, ссылки, поля) главнее, как у смены вида.
  // Песочница ловит сама: двойной по постеру и viewer.open() изнутри (щелчки
  // внутри iframe наружу не всплывают).
  const canOpen = () => {
    const o = ctrl.opts;
    const ch = o && o.chunk;
    return !!(o && typeof o.onOpen === 'function' && ch && ch.type && ch.type !== 'text');
  };
  const onSlotDbl = (e) => {
    if (!canOpen()) return;
    const t = e.target;
    if (t && t.closest && t.closest(INTERACTIVE)) return;
    if (toggledBy?.key === pointerKey(e) && e.timeStamp - toggledBy.time < 1000 && inner && inner.toggleView) inner.toggleView();
    toggledBy = null;
    const sel = !pointerKey(e) && window.getSelection?.();
    if (sel && !sel.isCollapsed) sel.removeAllRanges();   // двойной выделил слово — снять
    e.preventDefault?.();
    ctrl.opts.onOpen(ctrl.opts.chunk);
  };
  const paintOpenHint = () => {
    if (canOpen()) {
      const s = Texts.t('chunk.openHint');
      if (node.title !== s) node.title = s;
      node.dataset.openable = '';
    } else {
      node.removeAttribute('title');
      delete node.dataset.openable;
    }
  };
  const ctrl = {
    node, kind: 'chunk-host', opts: null,
    // Тело видно наружу: строка дописывает в него стрим-хвост, если
    // комплекс умеет appendText. Кто не умеет — того обновят целиком.
    get inner() { return inner; },

    mount(host, opts) {
      host.appendChild(node);
      hosts.add(this);
      // Двойной клик — слота, а не просмотрщика: слот владеет узлом и живёт
      // всю жизнь строки, а внутренний просмотрщик пересоздаётся при смене
      // типа и ездит в свой пул — его слушатель легко теряется.
      this._action = bindAction(node, onSlotClick, () => !!this.opts && (this.opts.lod ?? 2) === 2,
        null, {preserveFocus: true, double: onSlotDbl, accept: e => !e.target?.closest?.(INTERACTIVE)});
      this.update(opts);
    },

    update(opts) {
      const o = opts || {};
      this.opts = o;
      const ch = o.chunk || {};
      bindInputTarget(node, ch.cid ?? ch.id ?? ch.type);
      const want = types.get(ch.type) || fallbackComplex;
      // Смена типа — вернуть прежнее тело в его пул и взять новое.
      if (want !== complex) {
        this._dropInner();
        complex = want;
        inner = complex.lease();
        node.dataset.type = complex.type;
        node.dataset.trust = complex.trust;
        if (complex.interactive) node.dataset.interactive = '';
        else delete node.dataset.interactive;
        inner.mount(bodyWrap, o);
      } else if (inner) {
        inner.update(o);
      }
      paintOpenHint();
      // Слепок: живого кода нет, значение показано. Атрибут — для CSS и для
      // политики ввода (замороженный чанк указатель ленте не отбирает).
      if (o.frozen) { node.dataset.frozen = ''; delete node.dataset.interactive; }
      else { delete node.dataset.frozen; if (complex.interactive) node.dataset.interactive = ''; }
      // Превью: показываем, пока тело не сообщило о готовности. Кроссфейд —
      // opacity, layout не трогаем.
      const p = complex.preview ? complex.preview(ch) : null;
      if (p && p.label) {
        prev.textContent = p.label;
        delete prev.dataset.gone;
      } else {
        prev.textContent = '';
        prev.dataset.gone = '';
      }
    },

    // LOD (Л-19): без пересборки тела. Песочница — своим onLODChanged
    // (сообщение intergentum:lod внутрь, кадр живёт), прочие — setLod, если есть;
    // остальным хватает каскада CSS от data-lod ленты.
    setLod(lod) {
      if (!this.opts || this.opts.lod === lod) return;
      this.opts = Object.assign({}, this.opts, {lod});
      if (!inner) return;
      if (typeof inner.onLODChanged === 'function') inner.onLODChanged(lod);
      else if (typeof inner.setLod === 'function') inner.setLod(lod);
    },

    // Ширина (ресайз ленты): только телу, которому она нужна. Не update():
    // тот заново показывает превью и у части тел перезапускает работу.
    setWidth(w) {
      if (!this.opts || this.opts.width === w) return;
      this.opts = Object.assign({}, this.opts, {width: w});
      if (inner && typeof inner.setWidth === 'function') inner.setWidth(w);
    },

    _relabelPreview() {
      paintOpenHint();
      if (!complex || !complex.preview || 'gone' in prev.dataset) return;
      const ch = (this.opts && this.opts.chunk) || {};
      let p = null;
      try { p = complex.preview(ch); } catch (e) { console.error('[chunk] preview упал:', e); }
      if (p && p.label && prev.textContent !== p.label) prev.textContent = p.label;
    },

    _dropInner() {
      if (inner && complex) { complex.release(inner); }
      inner = null;
    },

    unmount() {
      hosts.delete(this);
      this._action?.close();
      toggledBy = null;
      this._dropInner();
      node.style.removeProperty('order');
      complex = null;
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      this.opts = null;
      prev.textContent = '';
      for (const k of Object.keys(node.dataset)) delete node.dataset[k];
      for (const k of Object.keys(prev.dataset)) delete prev.dataset[k];
    },
  };
  return ctrl;
}

Pool.define('chunk-host', hostFactory);

export const ChunkHost = {
  lease() { return Pool.lease('chunk-host'); },
  release(c) { Pool.release('chunk-host', c); },
};

export const FallbackChunk = fallbackComplex;
