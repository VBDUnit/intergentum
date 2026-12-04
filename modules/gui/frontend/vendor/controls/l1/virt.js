// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Virt — виртуализация упорядоченной коллекции с высотами.
// Работает с индексами 0..n-1; мапинг «якорь → индекс» — забота Feed/TreeView.
//
// Свой скролл, не нативный:
//   host — контейнер overflow: hidden (свой скролл — нативный больше НЕ используется).
//   spacer — position: absolute внутри host, transform: translateY(-visualY).
//   Внутри спейсера строки живут в системе координат [0, total) — не двигаются
//   с visualY, движется сам спейсер.
//
//   Две ленты:
//     visualY — фактический сдвиг контента (может выходить за [0, max] при
//               заморозке под курсором: <0 — поле сверху, >max — поле снизу).
//     barY    — логическая позиция скроллбара; всегда в [0, max]. Пишется
//               пользовательским вводом (wheel/drag) и реконсиляцией.
//
// Высоты — Float32; префикс-суммы через Fenwick BIT (bit.js). Пул строк —
// у клиента: он даёт renderRow(i) и releaseRow(handle).
// setCount/setHeight/setVisualY копятся; окно пересчитывается в write.

import {Ticker} from './ticker.js';
import {bitBuild, bitFill, bitAdd, bitPrefix, bitFind} from './bit.js';

// Фазовый контракт для писателей ленты высот.
// apply=мутации структуры (setItems); relax=анимация; вне этих фаз —
// незаконно. Логируем call-site: даже если ассерт «мягкий» (не throw),
// шумит в консоль → баг всплывает сразу.
function _assertPhase(who) {
  const p = Ticker.currentPhase();
  if (p !== 'apply' && p !== 'relax' && p !== null) {
    // p===null допустим: setItems из событий (клик, setInterval), они
    // вкоммитятся до следующего кадра — легально. Запрещаем только запись
    // ИЗ фаз write/measure.
    console.warn('[virt] запись heights в фазе ' + p + ' (writer=' + who + ')');
  }
}

export class Virt {
  constructor(opts) {
    this.host       = opts.host;
    this.renderRow  = opts.renderRow;
    this.releaseRow = opts.releaseRow;
    this.overscan   = opts.overscan | 0 || 4;
    this.estimate   = +opts.estimateHeight || 32;

    // Свой скролл: контейнер без нативной прокрутки, содержимое сдвигается
    // transform-ом. Стили ставим здесь единожды — клиент их не переопределяет.
    // (Клиент может задать position:relative через CSS-класс; у нас overflow.)
    if (this.host.style.overflow !== 'hidden') this.host.style.overflow = 'hidden';

    const spacer = document.createElement('div');
    spacer.style.position = 'absolute';
    spacer.style.left  = '0';
    spacer.style.right = '0';
    spacer.style.top   = '0';
    spacer.style.height = '0px';
    // will-change: transform — намекает браузеру поднять spacer на свой
    // композитный слой. Один слой, дешёвый transform. GPU-путь без repaint.
    spacer.style.willChange = 'transform';
    this.host.appendChild(spacer);
    this.spacer = spacer;

    this.count = 0;
    this.heights = new Float32Array(0);
    this.tree    = bitBuild(0);
    this.total = 0;
    this.window = new Map();
    this.dirty = false;
    // Писать spacer.style.height один раз за кадр в _pump.
    this._spacerDirty = false;
    // Две ленты состояния: visualY — реальный сдвиг контента (может уходить
    // за [0, maxY] при заморозке под курсором); barY — где стоит тумб
    // скроллбара, всегда клампован в [0, maxY].
    // Единственный писатель transform-а spacer — _pump в write-фазе.
    this._visualY = 0;
    this._barY = 0;
    this._visualDirty = true;
    // Кэш высоты окна: читается в _pump (там она и так нужна), чтобы
    // _clampBar мог работать из apply/relax без layout-чтения.
    this._vh = 0;
    this.pendingMeasure = new Set();
    // Л-18: высота хоста — из ResizeObserver. Его колбэк идёт после раскладки,
    // чтение там ничего не принуждает. Раньше _pump читал clientHeight сразу
    // после записи spacer.style — полная раскладка страницы на каждое дерево.
    this._vhKnown = false;
    this._ro = (typeof ResizeObserver === 'function')
      ? new ResizeObserver(() => {
          const vh = this.host.clientHeight;
          this._vhKnown = true;
          if (vh !== this._vh) { this._vh = vh; this.dirty = true; Ticker.request(); }
        })
      : null;
    if (this._ro) this._ro.observe(this.host);

    this._unregWrite   = Ticker.register('write',   () => this._pump());
    this._unregMeasure = Ticker.register('measure', () => this._flushMeasures());
  }

  destroy() {
    for (const h of this.window.values()) this.releaseRow(h);
    this.window.clear();
    this._unregWrite();
    this._unregMeasure();
    if (this._ro) { this._ro.disconnect(); this._ro = null; }
    if (this.spacer.parentNode) this.spacer.parentNode.removeChild(this.spacer);
  }

  // Полностью инвалидирует окно: релизит все живые строки, чтобы _pump
  // отрендерил их заново. Нужно, когда индексы «пережили» смену контента
  // (structural change items[]) — Virt индексно-глух, отдельная операция
  // индексного контракта: «отображение индекс→контент сменилось».
  invalidateWindow() {
    for (const h of this.window.values()) this.releaseRow(h);
    this.window.clear();
    this.dirty = true;
    Ticker.request();
  }
  // Индексы окна переехали, а содержимое то же (вставки/удаления выше).
  // fn(oldIdx, handle) → newIdx | -1. Хендлы с -1 и коллизии — в releaseRow,
  // остальные остаются ТЕМИ ЖЕ узлами DOM под новыми индексами: под курсором
  // не меняется узел, нажатие и отпускание приходят на один элемент.
  // Virt про id по-прежнему не знает — соответствие даёт клиент.
  // Ссылка на this.window сохраняется (её держат инварианты стенда).
  rekeyWindow(fn) {
    const entries = Array.from(this.window);
    this.window.clear();
    for (let k = 0; k < entries.length; k++) {
      const i = entries[k][0], h = entries[k][1];
      const j = fn(i, h);
      if (j == null || j < 0 || this.window.has(j)) { this.releaseRow(h); continue; }
      this.window.set(j, h);
    }
    this.dirty = true;
    Ticker.request();
  }
  invalidateRow(i) {
    const h = this.window.get(i);
    if (h) { this.releaseRow(h); this.window.delete(i); }
    this.dirty = true;
    Ticker.request();
  }

  // Усыпить: жители — в пул, окно пустое, layout не читается. Модель (высоты,
  // позиция) остаётся — пробуждение рисует то же место. Для скрытых
  // контролов (договор жизненного цикла): скрытый не должен ничего стоить.
  setSuspended(on) {
    on = !!on;
    if (this.suspended === on) return;
    this.suspended = on;
    if (on) {
      for (const h of this.window.values()) this.releaseRow(h);
      this.window.clear();
      this.pendingMeasure.clear();
    }
    this.dirty = true;
    Ticker.request();
  }

  setCount(n, heightsF32) {
    n = n | 0;
    _assertPhase('setCount');
    const oldN = this.count;
    const nh = new Float32Array(n);
    if (heightsF32) {
      nh.set(heightsF32.subarray(0, Math.min(heightsF32.length, n)));
    } else {
      nh.set(this.heights.subarray(0, Math.min(oldN, n)));
      for (let i = oldN; i < n; i++) nh[i] = this.estimate;
    }
    this.heights = nh;
    this.tree = bitBuild(n);
    bitFill(this.tree, nh);
    this.total = n > 0 ? bitPrefix(this.tree, n - 1) : 0;
    if (n < oldN) {
      for (const [i, h] of this.window) {
        if (i >= n) { this.releaseRow(h); this.window.delete(i); }
      }
    }
    this.count = n;
    this._spacerDirty = true;
    this._clampBar();
    this.dirty = true; Ticker.request();
  }

  // Обновление всей ленты высот (пересборка BIT). Для каскадных
  // смен LOD/shape/theme, когда эталонные высоты пересчитаны.
  setHeights(f32) {
    _assertPhase('setHeights');
    const n = Math.min(f32.length, this.count);
    this.heights.set(f32.subarray(0, n));
    this.tree = bitBuild(this.count);
    bitFill(this.tree, this.heights);
    this.total = this.count > 0 ? bitPrefix(this.tree, this.count - 1) : 0;
    this._spacerDirty = true;
    this._clampBar();
    this.dirty = true; Ticker.request();
  }

  setHeight(i, h) {
    _assertPhase('setHeight');
    if (i < 0 || i >= this.count) return;
    const old = this.heights[i];
    if (old === h) return;
    this.heights[i] = h;
    bitAdd(this.tree, i, h - old);
    this.total += h - old;
    this._spacerDirty = true;
    this._clampBar();
    this.dirty = true; Ticker.request();
  }

  // Скролл-лента: единственные писатели этих полей извне.
  // visualY — свободный (может выйти за [0, maxY]); barY — всегда клампуется.
  setVisualY(y) {
    if (this._visualY === y) return;
    this._visualY = y;
    this._visualDirty = true;
    this.dirty = true;
    Ticker.request();
  }
  setBarY(y) {
    const max = this.getMaxY();
    if (y < 0) y = 0; else if (y > max) y = max;
    if (this._barY === y) return;
    this._barY = y;
    Ticker.request();
  }
  scrollBy(delta) {
    const before = this.barY;
    this.setBarY(before + delta);
    this.setVisualY(this.barY);
    return this.barY !== before;
  }
  get visualY() { return this._visualY; }
  get barY()    { return this._barY; }
  // Высота окна — из кэша (_pump/_flushMeasures): getMaxY зовут из relax и
  // обработчиков ввода, layout-чтение там форсировало бы раскладку.
  // До первого замера кэш пуст — тогда одно честное чтение.
  getMaxY() {
    const vh = this._vh || this.host.clientHeight;
    return Math.max(0, this.total - vh);
  }

  // Высота окна из кэша (заполняется в _pump). Для тех, кому нужна
  // высота вне measure-фазы: лучше кадр устаревшего значения, чем
  // форсированный layout посреди шага анимации.
  get viewportH() { return this._vh; }

  // total уменьшился (смерти строк, смена датасета) → старый barY может
  // оказаться за новым maxY — тумб пришпиливается к низу и врёт о позиции,
  // пока не придёт ввод. Каноническое состояние живёт здесь, так что и кламп
  // здесь: иначе протухшее значение уедет в dragStartValue скроллбара.
  // visualY НЕ клампим — он свободен по устройству (заморозка выводит его
  // за границы сознательно).
  _clampBar() {
    const max = Math.max(0, this.total - this._vh);
    if (this._barY > max) this._barY = max;
  }

  offsetOf(i) { return i > 0 ? bitPrefix(this.tree, i - 1) : 0; }

  // Индекс строки, накрывающей координату контента y. Чистая арифметика
  // по BIT — не DOM-хит-тест: работает до того, как write-фаза переставит
  // спейсер, поэтому годится сразу после записи visualY.
  indexAt(y) {
    if (this.count === 0) return -1;
    if (y < 0) return 0;
    const i = bitFind(this.tree, y);
    return i < 0 ? 0 : (i > this.count - 1 ? this.count - 1 : i);
  }
  measureRow(handle) { this.pendingMeasure.add(handle); Ticker.request(); }
  invalidate() { this.dirty = true; Ticker.request(); }

  // Совместимость: прокрутить строку в верх/низ viewport'а. Пишет обе ленты.
  scrollTo(i, align) {
    const y = this.offsetOf(i);
    const target = align === 'end'
      ? y + this.heights[i] - (this._vhKnown ? this._vh : this.host.clientHeight)
      : y;
    this.setBarY(target);
    this.setVisualY(this._barY);
  }

  _pump() {
    // Единственный писатель spacer.style.height — раз в кадр.
    if (this._spacerDirty) {
      this.spacer.style.height = this.total.toFixed(1) + 'px';
      this._spacerDirty = false;
    }
    // Единственный писатель transform-а spacer — write-фаза.
    if (this._visualDirty) {
      this.spacer.style.transform = 'translateY(' + (-this._visualY).toFixed(1) + 'px)';
      this._visualDirty = false;
    }
    if (this.suspended) return;
    if (!this.dirty || this.count === 0) return;
    this.dirty = false;
    // До первого ответа наблюдателя (первый кадр) — одно чтение, ДО записей
    // этого _pump не было бы смысла откладывать: окно без высоты не построить.
    if (!this._vhKnown && this._vh === 0) this._vh = this.host.clientHeight;
    const vh = this._vh;
    this._clampBar();
    // Окно рендера считаем в системе координат контента, от visualY.
    // Отрицательный visualY (поле сверху) → клампим в 0: рендерим окно [0, vh).
    // visualY > total (поле снизу) → окно уйдёт за границы, ниже освободит всё.
    const y = Math.max(0, this._visualY);
    let first = bitFind(this.tree, y);
    let last  = bitFind(this.tree, y + vh);
    first = Math.max(0, first - this.overscan);
    last  = Math.min(this.count - 1, last + this.overscan);
    for (const [i, h] of this.window) {
      if (i < first || i > last) {
        this.releaseRow(h);
        this.window.delete(i);
      }
    }
    for (let i = first; i <= last; i++) {
      let h = this.window.get(i);
      if (!h) { h = this.renderRow(i, this.spacer); this.window.set(i, h); }
      const node = h.node || h;
      // Virt — единственный писатель transform и height.
      // Клиент отвечает только за content, class, left, dataset и style
      // прочих свойств.
      node.style.position = 'absolute';
      node.style.top = '0';
      node.style.transform = 'translateY(' + this.offsetOf(i).toFixed(1) + 'px)';
      node.style.height = this.heights[i].toFixed(1) + 'px';
      node.dataset.vidx = String(i);
    }
  }

  _flushMeasures() {
    if (this.suspended) return;
    // Высота окна — layout-чтение, и ему место именно в measure. Здесь оно
    // безусловное: в _pump кэш _vh заполнялся ПОСЛЕ раннего выхода
    // по !dirty, так что в покое оставался нулём — скроллбар получал
    // viewport=0, считал себя ненужным и больше не восстанавливался
    // (скрытый трек даёт clientHeight=0 → всё замыкается).
    // Высоту ведёт наблюдатель (Л-18). Читаем, только пока он не ответил ни
    // разу (первый кадр; скрытое окно, где наблюдатель молчит).
    if (!this._vhKnown) {
      const vh = this.host.clientHeight;
      if (vh !== this._vh) { this._vh = vh; this.dirty = true; Ticker.request(); }
    }
    if (this.pendingMeasure.size === 0) return;
    this.pendingMeasure.clear();
  }
}
