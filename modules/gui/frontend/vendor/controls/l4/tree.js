// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// TreeView v2 — каркас + kinds + комнаты + гайды.
//
// item.kind:
//   'activity' — chev + sprite + label
//   'node'     — glyph-slot + label
//   'file'     — chev + mask-icon + label
//   'spacer'   — служебная строка высотой --tree-spacer-h
//
// opts.rooms: [{id, spacerTop, spacerBot, from, to, leftLevel, depth, color}]
// opts.guides: [{id, from, to, parentLevel}]
//   Гайд — вертикальная линия, соединяющая ребёнка с эмиттером-родителем.
//   parentLevel — уровень эмиттера. Линия рисуется на X = row.left(parentLevel)
//   + внутрирядный сдвиг до центра chev/sprite (мы кладём её под правым
//   краем первой буквы текста родителя = sprite-x + sprite-sz/2).
//   Диапазон [from..to] — индексы строк-детей, которых она обслуживает.
//
// Объекты хозяина дерево НЕ мутирует. У него свои записи строк (this._rows,
// по id): поля копируются из снимка, служебное (_dying, _morphing, _toKind,
// _containerLeftPx, kind во время морфа = 'morph') живёт только в записи.
// this.items — массив этих записей в порядке показа (с умирающими).
//
// Ручки хозяина: setItems, setSelected/getSelected, reveal, setHovered,
// isVisible, onShow/onHide/onLODChanged; события opts.onSelect, onToggle,
// onActivate (двойной щелчок), onHover (своя мышь),
// onContextMenu(kind, id, {x, y, event, keyboard}) — правый щелчок по строке
// или рамке комнаты и клавиша меню / Shift+F10 на выделенной (Л-15).

import { attachTouchScroll } from '../l1/touch_scroll.js';
import {Virt}         from '../l1/virt.js';
import {Ticker}       from '../l1/ticker.js';
import {IdSpringBank} from '../l1/id_spring_bank.js';
import {Brakes}       from '../l1/brakes.js';
import {bindControl, wheelUnit} from '../l1/input.js';
import {TreeAnim}     from './tree_anim.js';
import {Scrollbar}    from './scrollbar.js';

const pools = {activity: [], node: [], file: [], spacer: [], morph: []};
const fillPool  = [];
const framePool = [];
const hitPool   = [];
const guidePool = [];

const HEAD = Symbol('head');   // якорь умирающих строк, у которых нет выжившего предшественника

function acqActivity() {
  if (pools.activity.length) return pools.activity.pop();
  const node = document.createElement('div');
  node.className = 'ctrl-tree-row ctrl-tree-row--activity';
  const chev   = document.createElement('span'); chev.className   = 'ctrl-tree-row__chev'; chev.textContent = '▸';
  const sprite = document.createElement('span'); sprite.className = 'ctrl-tree-row__sprite';
  const label  = document.createElement('span'); label.className  = 'ctrl-tree-row__label';
  node.append(chev, sprite, label);
  return {node, chev, sprite, label, kind: 'activity'};
}
function acqNode() {
  if (pools.node.length) return pools.node.pop();
  const node = document.createElement('div');
  node.className = 'ctrl-tree-row ctrl-tree-row--node';
  // Пустой chev-слот — держит горизонтальный отступ 1-в-1 с activity,
  // чтобы glyphSlot стоял на том же X, где был sprite до превращения.
  const chev = document.createElement('span'); chev.className = 'ctrl-tree-row__chev';
  const glyphSlot = document.createElement('span'); glyphSlot.className = 'ctrl-tree-row__glyph-slot';
  const glyph = document.createElement('span'); glyph.className = 'ctrl-tree-row__glyph';
  glyphSlot.appendChild(glyph);
  const label = document.createElement('span'); label.className = 'ctrl-tree-row__label';
  node.append(chev, glyphSlot, label);
  return {node, chev, glyphSlot, glyph, label, kind: 'node'};
}
function acqFile() {
  if (pools.file.length) return pools.file.pop();
  const node = document.createElement('div');
  node.className = 'ctrl-tree-row ctrl-tree-row--file';
  const chev  = document.createElement('span'); chev.className  = 'ctrl-tree-row__chev'; chev.textContent = '▸';
  const icon  = document.createElement('span'); icon.className  = 'ctrl-tree-row__ficon';
  const label = document.createElement('span'); label.className = 'ctrl-tree-row__label';
  node.append(chev, icon, label);
  return {node, chev, icon, label, kind: 'file'};
}
function acqSpacer() {
  if (pools.spacer.length) return pools.spacer.pop();
  const node = document.createElement('div');
  node.className = 'ctrl-tree-spacer';
  return {node, kind: 'spacer'};
}
// Морф-хендл: два abs-positioned layer'а внутри строки. В момент t=0
// виден слой 'from', в t=1 — 'to'. Управляется CSS-переменной --morph-t
// на корне row, флашится в write-фазе. Один канал t —
// единственный источник opacity/scale обоих слоёв, transition:none.
function acqMorph() {
  if (pools.morph.length) return pools.morph.pop();
  const node = document.createElement('div');
  node.className = 'ctrl-tree-row ctrl-tree-row--morph';
  const from = document.createElement('div');
  from.className = 'ctrl-tree-morph__layer';
  from.dataset.role = 'from';
  const to   = document.createElement('div');
  to.className = 'ctrl-tree-morph__layer';
  to.dataset.role = 'to';
  node.append(from, to);
  return {node, from, to, kind: 'morph'};
}
function acqByKind(kind) { return kind === 'node' ? acqNode() : kind === 'file' ? acqFile() : acqActivity(); }
function acqFill()  { if (fillPool.length)  return fillPool.pop();  const node = document.createElement('div'); node.className = 'ctrl-tree-box-fill';  return {node}; }
function acqFrame() { if (framePool.length) return framePool.pop(); const node = document.createElement('div'); node.className = 'ctrl-tree-box-frame'; return {node}; }
function acqHit()   { if (hitPool.length)   return hitPool.pop();   const node = document.createElement('div'); node.className = 'ctrl-tree-hit';       return {node}; }
function acqGuide() { if (guidePool.length) return guidePool.pop(); const node = document.createElement('div'); node.className = 'ctrl-tree-guide';     return {node}; }

function release(h) {
  const n = h.node;
  if (n.parentNode) n.parentNode.removeChild(n);
  n.removeAttribute('style');
  for (const k of Object.keys(n.dataset)) delete n.dataset[k];
  if (h.label) h.label.textContent = '';
  h._stale = false;
  // Морф-хендл: вложенные слои возвращаем в свои пулы.
  if (h.kind === 'morph') {
    if (h._fromHandle) { release(h._fromHandle); h._fromHandle = null; }
    if (h._toHandle)   { release(h._toHandle);   h._toHandle   = null; }
  }
  pools[h.kind].push(h);
}
function relPlain(pool, h) {
  const n = h.node;
  if (n.parentNode) n.parentNode.removeChild(n);
  n.removeAttribute('style');
  for (const k of Object.keys(n.dataset)) delete n.dataset[k];
  for (const k of Object.keys(h)) if (k !== 'node') delete h[k];   // кэш записанных значений
  pool.push(h);
}
function relFill(h)  { relPlain(fillPool, h);  }
function relFrame(h) { relPlain(framePool, h); }
function relHit(h)   { relPlain(hitPool, h);   }
function relGuide(h) { relPlain(guidePool, h); }
function relBox(t)   { relFill(t.fill); relFrame(t.frame); for (const h of t.hits) relHit(h); }

function setFlag(node, name, on) {
  if (on) { if (!(name in node.dataset)) node.dataset[name] = ''; }
  else if (name in node.dataset) delete node.dataset[name];
}

export class TreeView {
  constructor(opts) {
    this.opts = opts;
    this.host = opts.host;

    this.node = document.createElement('div');
    this.node.className = 'ctrl-tree';
    this.node.tabIndex = 0;
    this.host.appendChild(this.node);

    // Выделение: одно на дерево. {kind:'row'|'box', id}
    this._selected = null;
    this._hoverExt = new Map();
    this._hoverExtDirty = false;
    this._local = new Map();
    this._current = new Map();
    this._presses = new Map();
    this._lastClicks = new Map();
    this._pendingAct = null;

    // Заморозка под мышью: якорь = экранная Y верха строки в момент захвата.
    // Пишем virt.visualY напрямую, без клампа — свой скролл это разрешает
    // (visualY может уйти <0 = поле сверху, или >maxY = поле снизу).
    // barY при этом НЕ трогаем: тумб стоит там, где его оставил пользователь.
    this._hoverId = null;
    this._hoverLocalY = 0;
    this._hoverIdx = null;
    this._idIdx = new Map();
    // Пружина возврата к кромке: одна степень свободы, ключ 'y'. Заводится
    // в _clearHover когда visualY вышел за [0, maxY]; тикает в relax,
    // пишет visualY; по сходимости реконсилирует barY. Та же пружина
    // везёт reveal (тогда _reveal != null и цель пересчитывается каждый тик).
    this._returnSpring = new IdSpringBank({k: 0.22});
    this._returnActive = false;
    this._reveal = null;

    this.fillLayer  = document.createElement('div'); this.fillLayer.className  = 'ctrl-tree__fill';
    this.frameLayer = document.createElement('div'); this.frameLayer.className = 'ctrl-tree__frame';
    this.hitsLayer  = document.createElement('div'); this.hitsLayer.className  = 'ctrl-tree__hits';
    this.guideLayer = document.createElement('div'); this.guideLayer.className = 'ctrl-tree__guides';

    this.liveBoxes = new Map();
    this.liveGuides = new Map();
    // Рамки и гайды перерисовываются только когда что-то поменялось:
    // высоты, состав, выделение/наведение, метрики — или окно сдвинулось.
    this._geomDirty = true;
    this._boxWin = '';
    this._guideWin = '';

    this._refBad = false;
    this._refH = this._measureRefHeights();
    this._metrics = this._readMetrics();
    // Образец измерился в ноль — стили ещё не применились. Перемеряем следующим
    // кадром и по готовности шрифтов: без этого одна неудачная загрузка портит
    // геометрию на всю сессию (узелок получает высоту полной строки, а комната —
    // полосу ровно в строку сверху и снизу).
    if (this._refBad) {
      let off = null;
      off = Ticker.register('measure', () => {
        if (off) off();
        if (this.node && this.node.isConnected) this.invalidateMetrics();
      });
    }
    if (document.fonts && document.fonts.ready && document.fonts.ready.then) {
      document.fonts.ready.then(() => {
        if (this.node && this.node.isConnected) this.invalidateMetrics();
      });
    }

    // Анимации живут по id, не по индексу. Банк высот считает
    // сдвинувшихся — _tickAnim обходит только их, а не все строки.
    this._anim = new TreeAnim();
    // Morph-банк: отдельный экземпляр IdSpringBank для
    // cross-fade morph-t 0→1. Сходится одновременно с пружиной высоты (такой же k).
    this._morph = new IdSpringBank();
    this._morphIds = new Set();
    this._rows = new Map();
    this._fullSync = false;
    this._needPrune = false;

    this.items = [];
    for (const src of (opts.items || [])) {
      if (this._rows.has(src.id)) continue;
      this.items.push(this._takeRow(src));
    }
    this.rooms = opts.rooms || [];
    this.guides = opts.guides || [];
    this._heights = new Float32Array(Math.max(16, this.items.length));
    // Первый fill — без анимации: система «загружается уже стоящей».
    // Дальнейшие setItems — анимируют рождения (h=0→refH).
    this._firstFill = true;
    this._fillHeights();
    this._recomputeContainerLeft();

    this.virt = new Virt({
      host: this.node,
      estimateHeight: this._refH.activity || 24,
      overscan: 6,
      renderRow:  (i, spacer) => this._renderRow(i, spacer),
      releaseRow: (h) => release(h),
    });
    this.virt.setCount(this.items.length, this._heights);

    // Порядок слоёв: guides под всем (z:0) → fill (z:1) → строки (z:2) →
    // frame (z:3) → hits (z:4). guideLayer монтируется ПЕРВЫМ.
    this.virt.spacer.appendChild(this.guideLayer);
    this.virt.spacer.appendChild(this.fillLayer);
    this.virt.spacer.appendChild(this.frameLayer);
    this.virt.spacer.appendChild(this.hitsLayer);

    // write: Virt зарегистрировал _pump раньше (в своём конструкторе), так что
    // здесь окно уже собрано — переиспользованные хендлы перезаливаются в том же кадре.
    this._unregBoxWrite = Ticker.register('write', () => {
      this._flushRows();
      this._flushMorph();
      this._repaintBoxes();
      this._repaintGuides();
    });
    // Перевёрнутый пайплайн — единственный писатель высот
    // в Virt из TreeView живёт здесь, в relax-фазе. Тик анимаций → для
    // каждой сдвинувшейся строки пишем текущую h в Virt.setHeight.
    this._unregRelax = Ticker.register('relax', () => {
      if (this._suspended) return;
      if (this._settleOnResume) this._settleAll();
      this._tickAnim();
      if (this._pendingRestore) { const s = this._pendingRestore; this._pendingRestore = null; this.restoreView(s); }
    });
    // Заморозка живёт в relax ПОСЛЕ _tickAnim, а не в write. Причина:
    // Virt регистрирует свой _pump() в конструкторе, т.е. РАНЬШЕ нашего
    // write-коллбэка. Коррекция visualY из write опаздывала ровно на кадр:
    // спейсер уже нарисован со старым visualY → строка уезжала на дельту
    // роста высот выше и возвращалась следующим кадром = подёргивание.
    // offsetOf — чистая арифметика по BIT, не layout-чтение: в relax законно.
    this._unregStabilize = Ticker.register('relax', () => {
      if (this._suspended) return;
      this._stabilizeHover();
      this._syncScrollbar();
    });

    // Щелчки распознаются по id: нажатие запоминает цель (rowid/boxid/шеврон),
    // отпускание над той же целью — щелчок. Нативный click требует ОДИН узел
    // DOM на нажатие и отпускание, а дерево между ними вправе сменить узел
    // (финал морфа, уход строки из окна) — щелчок терялся.
    this.touch = attachTouchScroll(this.node, {
      accepts: e => !this._suspended && !this._sb?.dragging && !e.target.closest('.ctrl-scrollbar'),
      consume: key => { this._cancelPress(key); this._clearHover(); },
      scroll: delta => { this._reconcileForInput(); return this.virt.scrollBy(delta); },
    });
    this._onPointerDown   = (e) => this._handleDown(e);
    this._onPointerUp     = (e) => this._handleUp(e);
    this._onPointerCancel = e => this._cancelPress(e.pointerId);
    this._onMouseUp       = (e) => this._handleMouseUp(e);
    this.node.addEventListener('pointerdown',   this._onPointerDown);
    this.node.addEventListener('pointerup',     this._onPointerUp);
    this.node.addEventListener('pointercancel', this._onPointerCancel);
    this.node.addEventListener('mouseup',       this._onMouseUp);
    this._onContextMenu   = (e) => this._handleContextMenu(e);
    this.node.addEventListener('contextmenu',   this._onContextMenu);

    // Hover / freeze. Колесо — свой скролл: ведёт barY, visualY следует.
    this._onPointerMove  = (e) => {
      if (e.pointerType !== 'touch') { this._trackOwnHover(e); this._trackHover(e); }
    };
    this._onPointerLeave = e => {
      this._cancelPress(e.pointerId);
      this._setOwnHover(e.pointerId, null, null);
      if (this._anchorKey === e.pointerId) { this._anchorKey = null; this._clearHover(); }
    };
    this._onWheel        = (e) => this._handleWheel(e);
    this._onKey = e => { if (this._key(e)) e.preventDefault(); };
    this.node.addEventListener('keydown', this._onKey);
    this._surface = bindControl(this, this.node, {
      alive: () => !this._suspended,
      pointerdown: this._onPointerDown, pointerup: this._onPointerUp,
      pointermove: this._onPointerMove, pointercancel: this._onPointerCancel,
      pointerleave: this._onPointerLeave, wheel: this._onWheel,
      key: e => this._key(e),
      focusWithin: (key, target) => {
        if (!target) { this._current.delete(key); this._lastClicks.delete(key); this._dirtyHover(); }
      },
      reset: () => this._resetInput(),
    });
    this._onTouchMove    = () => this._clearHover();
    this.node.addEventListener('pointermove',  this._onPointerMove);
    this.node.addEventListener('pointerleave', this._onPointerLeave);
    this.node.addEventListener('wheel',        this._onWheel,     {passive: false});
    this.node.addEventListener('touchmove',    this._onTouchMove, {passive: true});
    // При возврате из фоновой вкладки якорь протух (мир мог
    // сильно измениться, пока rAF спал). Снимаем hover, чтобы не дать
    // _stabilizeHover компенсировать одним прыжком накопленный дрейф.
    this._onVisibility = () => {
      if (document.visibilityState === 'visible') this._clearHover();
    };
    document.addEventListener('visibilitychange', this._onVisibility);

    // Свой скролл убрал нативный scroll-event, а вместе с overscroll-API ушёл
    // и _syncOverscroll — единственный бывший хук на ресайз. Без наблюдателя
    // чистое изменение размера (без мутаций) не пересчитывает ни окно
    // виртуализации, ни maxY, ни длину тумба — под churn'ом это маскируется
    // потоком setItems, без churn'а видно сразу.
    if (typeof ResizeObserver === 'function') {
      this._ro = new ResizeObserver(() => {
        this.virt.invalidate();
        Ticker.request();
      });
      this._ro.observe(this.node);
    }

    this._rebuildIdIdx();
    this._buildScrollbar();
  }

  destroy() {
    this._surface?.close();
    this._resetInput();
    this.node.removeEventListener('keydown', this._onKey);
    this.touch.destroy();
    this.virt.destroy();
    for (const t of this.liveBoxes.values()) relBox(t);
    for (const g of this.liveGuides.values()) relGuide(g);
    this.liveBoxes.clear();
    this.liveGuides.clear();
    this.node.removeEventListener('pointerdown',   this._onPointerDown);
    this.node.removeEventListener('pointerup',     this._onPointerUp);
    this.node.removeEventListener('pointercancel', this._onPointerCancel);
    this.node.removeEventListener('mouseup',       this._onMouseUp);
    this.node.removeEventListener('contextmenu',   this._onContextMenu);
    this.node.removeEventListener('pointermove',  this._onPointerMove);
    this.node.removeEventListener('pointerleave', this._onPointerLeave);
    this.node.removeEventListener('wheel',        this._onWheel);
    this.node.removeEventListener('touchmove',    this._onTouchMove);
    document.removeEventListener('visibilitychange', this._onVisibility);
    if (this._ro) { this._ro.disconnect(); this._ro = null; }
    if (this._sb) { Scrollbar.release(this._sb); this._sb = null; }
    if (this._unregBoxWrite)  this._unregBoxWrite();
    if (this._unregRelax)     this._unregRelax();
    if (this._unregStabilize) this._unregStabilize();
    if (this.node.parentNode) this.node.parentNode.removeChild(this.node);
  }

  // ── Договор жизненного цикла (l1/lifecycle.js) ────────────────
  // Позиция СМЫСЛОВАЯ (решение автора): запоминаем, какие строки были
  // видны, и среднюю экранную Y их центров. При возврате ищем те же строки,
  // считаем их среднюю заново и ставим её на прежнюю высоту. Ничего не
  // поменялось — ровно то же место; поменялось — те же строки на глазах.
  // Высоты дерева известны арифметически (эталоны на вид), поэтому здесь
  // всё за один проход, без ожидания измерений.
  _rowH(i) { return this.virt.heights[i] || 0; }

  captureView() {
    const v = this.virt, y = v.visualY, vh = v.viewportH || 0;
    const ids = [];
    let sum = 0;
    if (this.items.length && vh > 0) {
      const a = Math.max(0, v.indexAt(Math.max(0, y)));
      for (let i = a; i < this.items.length; i++) {
        const top = v.offsetOf(i) - y;
        if (top >= vh) break;
        const h = this._rowH(i);
        if (top + h <= 0) continue;
        ids.push(this.items[i].id);
        sum += top + h / 2;
      }
    }
    return {
      ids,
      mean: ids.length ? +(sum / ids.length).toFixed(1) : 0,
      y: +y.toFixed(1),
      sel: this._selected ? {kind: this._selected.kind, id: this._selected.id} : null,
    };
  }

  restoreView(s) {
    if (!s) return;
    const v = this.virt;
    let sum = 0, n = 0;
    for (const id of (s.ids || [])) {
      const i = this._idIdx.get(id);
      if (i == null) continue;
      sum += v.offsetOf(i) + this._rowH(i) / 2;
      n++;
    }
    // Ни одной из прочитанных строк не осталось — хотя бы прежний пиксель.
    let y = n ? sum / n - (+s.mean || 0) : (+s.y || 0);
    const max = v.getMaxY();
    if (y < 0) y = 0; else if (y > max) y = max;
    this._reconcileForInput();
    v.setBarY(y);
    v.setVisualY(v.barY);
    if (s.sel) this.setSelected(s.sel.kind, s.sel.id);
    Ticker.request();
  }

  // Скрытие УСЫПЛЯЕТ дерево, а не прячет: строки и рамки комнат уходят в пул,
  // анимации и заморозка не тикают, данные не принимаются. Показ: сразу после
  // onShow хозяин отдаёт актуальный снимок (setItems), все пружины встают в
  // конечное положение — анимировать то, чего пользователь не видел, незачем, —
  // и только потом восстанавливается смысловая позиция (в том же кадре).
  onShow(key, ctx) {
    if (ctx && ctx.lod != null) this.onLODChanged(ctx.lod);
    const state = ctx && ctx.state;
    if (!this._suspended) { if (state) this.restoreView(state); return; }
    this._suspended = false;
    this._settleOnResume = true;
    this._pendingRestore = state || null;
    this.virt.setSuspended(false);
    this._geomDirty = true;
    Ticker.request();
  }
  onHide() {
    this._sb?.cancelDrag();
    this.touch.cancel();
    this._clearHover();
    this._reconcileForInput();   // поездка reveal не переживает сон
    if (this._surface) this._surface.cancel('hide');
    else this._resetInput();
    const s = this.captureView();
    this._suspended = true;
    this._pendingRestore = null;
    this.virt.setSuspended(true);   // окно пустое → рамки и гайды уйдут в пул следующим write
    this._geomDirty = true;
    return s;
  }
  // Все пружины — в цель. Следующий _tickAnim разнесёт высоты полным
  // проходом (setImmediate не «двигает» по тику), свернёт мёртвых и
  // завершит морфы.
  _settleAll() {
    this._settleOnResume = false;
    this._anim.forEachLive((id, v, tg) => this._anim.setImmediate(id, tg));
    this._morph.forEachLive((id, v, tg) => this._morph.setImmediate(id, tg));
    this._fullSync = true;
  }
  // Высоты строк от LOD не зависят (раздел 6 гайда) — достаточно атрибута:
  // он ближайший предок для CSS строк и не зависит от LOD вне дерева.
  onLODChanged(lod) { this.node.dataset.lod = String(lod | 0); }

  // ── Публичный API выделения ──────────────────────────────────
  setSelected(kind, id) {
    const cur = this._selected;
    if (cur && cur.kind === kind && cur.id === id) return;
    this._selected = (kind && id != null) ? {kind, id} : null;
    // Снять со всех живых, повесить на новую.
    for (const [, h] of this.virt.window) delete h.node.dataset.selected;
    for (const [, t] of this.liveBoxes) {
      delete t.fill.node.dataset.selected;
      delete t.frame.node.dataset.selected;
      t.sel = false;
    }
    if (this._selected) {
      if (this._selected.kind === 'row') {
        const h = this._findLiveRow(this._selected.id);
        if (h) h.node.dataset.selected = '';
      } else {
        const t = this.liveBoxes.get(this._selected.id);
        if (t) { t.fill.node.dataset.selected = ''; t.frame.node.dataset.selected = ''; t.sel = true; }
      }
    }
    if (this.opts.onSelect) this.opts.onSelect(this._selected);
  }
  getSelected() { return this._selected; }

  // ── Наведение извне (Л-4) ────────────────────────────────────
  // Только вид: без заморозки, без якоря, без onHover обратно. Атрибут
  // висит на узле строки/рамки, пока она в окне; перерисовка и уход из окна
  // снимают его вместе с узлом, новый узел получает его заново. Строка в
  // запасе окна за краем экрана не видна — «только видимая часть» выходит
  // сама. Своя мышь и внешнее наведение показываются одновременно.
  setHovered(kind, id, key = null) {
    this._setHover(this._hoverExt, key, kind, id);
  }
  getHovered(key = null) { return this._hoverExt.get(key) || null; }

  _dirtyHover() {
    this._hoverExtDirty = this._geomDirty = true;
    Ticker.request();
  }
  _setHover(map, key, kind, id) {
    const cur = map.get(key);
    if (!kind || id == null) {
      if (!map.delete(key)) return false;
    } else {
      if (cur?.kind === kind && cur.id === id) return false;
      map.set(key, {kind, id});
    }
    this._dirtyHover();
    return true;
  }
  _has(map, kind, id) {
    for (const v of map.values()) if (v.kind === kind && v.id === id) return true;
    return false;
  }
  _hovered(kind, id) {
    return this._has(this._local, kind, id) || this._has(this._hoverExt, kind, id);
  }

  // Строка/рамка хотя бы частично в видимой части (запас окна не в счёт).
  isVisible(id, kind = 'row') {
    if (this._suspended) return false;
    const span = this._spanOf(kind, id);
    const vh = this.virt.viewportH;
    if (!span || !(vh > 0)) return false;
    const y = this.virt.visualY;
    return span[1] > y && span[0] < y + vh;
  }

  // ── Прокрутить к строке (Л-2) ────────────────────────────────
  // Видна целиком — ничего. Иначе плавно (пружина возврата к кромке):
  //   nearest — минимальный сдвиг (верх к верху / низ к низу; выше окна — верх),
  //   center  — середина пролёта в середину окна.
  // Команда того же класса, что ввод: снимает заморозку и возврат к кромке.
  // Цель пересчитывается каждый relax — рождения выше не сбивают прицел.
  // false — строки/рамки нет, она умирает или дерево спит.
  reveal(id, o = {}) {
    if (this._suspended) return false;
    const kind = o.kind === 'box' ? 'box' : 'row';
    const span = this._spanOf(kind, id);
    if (!span) return false;
    const vh = this.virt.viewportH;
    const y = this.virt.visualY;
    if (!(vh > 0)) return false;
    if (span[0] >= y && span[1] <= y + vh) return true;
    let edge;
    if (o.align === 'center') edge = 'center';
    else edge = (span[0] < y || span[1] - span[0] > vh) ? 'top' : 'bottom';
    this._reconcileForInput();
    this._reveal = {kind, id, edge};
    this._returnSpring.ensure('y', this.virt.visualY);
    this._returnSpring.setTarget('y', this._revealTarget(span, edge));
    this._returnActive = true;
    Ticker.request();
    return true;
  }
  _revealTarget(span, edge) {
    const vh = this.virt.viewportH;
    let t = edge === 'center' ? (span[0] + span[1]) / 2 - vh / 2
          : edge === 'bottom' ? span[1] - vh
          : span[0];
    const max = Math.max(0, this.virt.total - vh);
    return t < 0 ? 0 : (t > max ? max : t);
  }
  // Пролёт в координатах контента. Умирающая строка — null.
  _spanOf(kind, id) {
    const v = this.virt;
    if (kind === 'box') {
      const r = this.rooms.find(rm => rm.id === id);
      if (!r) return null;
      const a = r.spacerTop | 0, b = r.spacerBot | 0;
      if (a < 0 || b >= this.items.length || a > b) return null;
      return [v.offsetOf(a), v.offsetOf(b) + this._rowH(b)];
    }
    const i = this._idIdx.get(id);
    if (i == null) return null;
    const it = this.items[i];
    if (!it || it._dying) return null;
    const y0 = v.offsetOf(i);
    return [y0, y0 + this._rowH(i)];
  }

  _findLiveRow(id) {
    for (const [, h] of this.virt.window) if (h.node.dataset.rowid === id) return h;
    return null;
  }
  _rebuildIdIdx() {
    this._idIdx.clear();
    for (let i = 0; i < this.items.length; i++) this._idIdx.set(this.items[i].id, i);
  }

  // Запись строки по снимку хозяина. Поля копируются; объект хозяина не трогаем.
  // Смена вида у живой строки — морф; повторные снимки посреди морфа его не
  // перезапускают (сравнение с ЦЕЛЕВЫМ видом, а не с 'morph').
  _takeRow(src) {
    const id = src.id;
    const want = src.kind;
    let r = this._rows.get(id);
    if (!r) {
      r = {id, kind: want, want, level: src.level | 0, data: src.data, _containerLeftPx: 0};
      this._rows.set(id, r);
      return r;
    }
    r.level = src.level | 0;
    r.data = src.data;
    r.want = want;
    if (r._dying) delete r._dying;           // воскрешение: цель высоты вернёт _fillHeights
    const logical = r._morphing ? r._morphing.to : r.kind;
    if (want === logical) return r;
    // Спейсер в морф не входит: подмена сразу, хендл перерисуется (вид не совпал).
    if (want === 'spacer' || logical === 'spacer') {
      if (r._morphing) this._dropMorph(r);
      r.kind = want;
      return r;
    }
    if (!r._morphing) {
      r._morphing = {from: r.kind, to: want};
      r._toKind = want;
      r.kind = 'morph';
      this._morph.ensure(id, 0);
      this._morph.setImmediate(id, 0);
      this._morph.setTarget(id, 1);
    } else if (want === r._morphing.from) {
      // Откат посреди морфа: слои меняются местами, t продолжается с зеркала.
      const t = this._morph.current(id);
      r._morphing = {from: r._morphing.to, to: want};
      r._toKind = want;
      this._morph.setImmediate(id, 1 - t);
      this._morph.setTarget(id, 1);
      r._layersDirty = true;
    } else {
      // Третий вид посреди морфа: уходящим становится тот, к которому шли.
      r._morphing = {from: r._morphing.to, to: want};
      r._toKind = want;
      this._morph.setImmediate(id, 0);
      this._morph.setTarget(id, 1);
      r._layersDirty = true;
    }
    this._morphIds.add(id);
    return r;
  }
  _dropMorph(r) {
    this._morph.release(r.id);
    this._morphIds.delete(r.id);
    delete r._morphing;
    delete r._toKind;
    delete r._layersDirty;
  }

  setItems(items, rooms, guides) {
    // Скрытое дерево ни к чему не привязано: его могут показать уже под
    // другим потоком данных. Данные в него не текут — снимок даёт тот, кто
    // показывает, ПОСЛЕ onShow. Сюда попадать не должно.
    if (this._suspended) {
      if (!this._warnedHiddenFeed) { this._warnedHiddenFeed = true; console.warn('[tree] setItems в скрытое дерево — проигнорировано'); }
      return;
    }
    const client    = items  || [];
    const rawRooms  = rooms  || [];
    const rawGuides = guides || [];

    // Записи для строк снимка в порядке хозяина.
    const live = [];
    const liveIdx = new Int32Array(client.length);   // клиентский индекс → индекс в live
    const newIds = new Set();
    for (let ni = 0; ni < client.length; ni++) {
      const src = client[ni];
      if (newIds.has(src.id)) {
        if (!this._warnedDup) { this._warnedDup = true; console.warn('[tree] повтор id в снимке: ' + src.id); }
        liveIdx[ni] = live.length - 1;
        continue;
      }
      newIds.add(src.id);
      liveIdx[ni] = live.length;
      live.push(this._takeRow(src));
    }

    // Умирающие (были, а в снимке нет) остаются на своих местах: каждая
    // встаёт сразу за ближайшим выжившим предшественником из старого порядка;
    // цепочка подряд умирающих — за одним якорем, в своём порядке.
    // Раньше слияние шло одним указателем по старому списку, и первая же
    // новорождённая строка пробегала его до конца — умирающие ниже
    // вываливались перед ней.
    const after = new Map();
    let anchor = HEAD;
    for (const r of this.items) {
      if (newIds.has(r.id)) { anchor = r.id; continue; }
      if (!r._dying) {
        r._dying = true;
        if (r._morphing) {               // умирать — уже в целевом виде, без двух слоёв
          r.kind = r._toKind;
          this._dropMorph(r);
        }
        this._anim.setTarget(r.id, 0);
      }
      if (this._anim.current(r.id) <= 0.5 && !this._anim.isActive(r.id)) this._needPrune = true;
      let list = after.get(anchor);
      if (!list) after.set(anchor, list = []);
      list.push(r);
    }
    const merged = [];
    const liveToMerged = new Int32Array(live.length);
    const pushAfter = (key) => { const l = after.get(key); if (l) for (const r of l) merged.push(r); };
    pushAfter(HEAD);
    for (let k = 0; k < live.length; k++) {
      liveToMerged[k] = merged.length;
      merged.push(live[k]);
      pushAfter(live[k].id);
    }
    const mapIdx = (v) => {
      if (client.length === 0) return 0;
      const c = v < 0 ? 0 : (v >= client.length ? client.length - 1 : v);
      return liveToMerged[liveIdx[c]];
    };

    this.items  = merged;
    this.rooms  = rawRooms.map((r) => ({
      ...r,
      from: mapIdx(r.from), to: mapIdx(r.to),
      spacerTop: mapIdx(r.spacerTop), spacerBot: mapIdx(r.spacerBot),
    }));
    this.guides = rawGuides.map((g) => ({...g, from: mapIdx(g.from), to: mapIdx(g.to)}));

    if (this._heights.length < merged.length) {
      this._heights = new Float32Array(Math.max(16, Math.ceil(merged.length * 1.5)));
    }
    this._fillHeights();
    this._recomputeContainerLeft();
    this._rebuildIdIdx();

    // Окно переживает снимок: тот же узел DOM остаётся у той же строки под
    // новым индексом и лишь перезаливается в write. В пул — только ушедшие
    // и сменившие вид хендла (морф ↔ обычный, activity ↔ file…).
    this.virt.rekeyWindow((i, h) => {
      const j = this._idIdx.get(h.node.dataset.rowid);
      if (j == null) return -1;
      const r = merged[j];
      if (r._layersDirty || h.kind !== r.kind) return -1;
      h._stale = true;
      return j;
    });
    for (const r of merged) if (r._layersDirty) delete r._layersDirty;
    this.virt.setCount(merged.length, this._heights.subarray(0, merged.length));

    // Выделение и внешнее наведение исчезнувшего снимаются СРАЗУ (В-1),
    // а не когда строка досохнет: в модели хозяина её уже нет.
    const gone = (s) => s && (s.kind === 'row' ? !newIds.has(s.id) : !this.rooms.some(r => r.id === s.id));
    for (const [key, v] of this._hoverExt) if (gone(v)) this.setHovered(null, null, key);
    for (const [key, v] of this._local) if (gone(v)) this._setOwnHover(key, null, null);
    for (const [key, v] of this._current) if (gone(v)) { this._current.delete(key); this._dirtyHover(); }
    for (const map of [this._presses, this._lastClicks]) {
      for (const [key, v] of map) if (gone({kind: v.t === 'box' ? 'box' : 'row', id: v.id})) {
        if (map === this._presses) this._surface?.cancelPointer(key, 'binding');
        map.delete(key);
      }
    }
    if (gone(this._selected)) this.setSelected(null, null);
    this._geomDirty = true;
    Ticker.request();
  }

  // Для каждой строки в диапазоне комнаты запоминаем max containerLeftPx
  // самой глубокой комнаты, содержащей эту строку. Фон hover/selected
  // клипается по нему через псевдоэлемент, чтобы не вылазить за рамку.
  _recomputeContainerLeft() {
    const M = this._metrics;
    for (const it of this.items) it._containerLeftPx = 0;
    for (const r of this.rooms) {
      const roomLeftPx = M.leftBase + M.indent * r.leftLevel + M.roomShift;
      const from = r.from | 0, to = r.to | 0;
      for (let i = from; i <= to; i++) {
        const it = this.items[i];
        if (!it) continue;
        if (roomLeftPx > it._containerLeftPx) it._containerLeftPx = roomLeftPx;
      }
    }
  }

  invalidateMetrics() {
    this._refBad = false;
    this._refH = this._measureRefHeights();
    this._metrics = this._readMetrics();
    this._fillHeights();
    this._recomputeContainerLeft();
    this.virt.setHeights(this._heights.subarray(0, this.items.length));
    for (const [, h] of this.virt.window) h._stale = true;   // --fill-left зависит от метрик
    if (this._sb) {
      this._sb.node.style.top    = this._metrics.padV + 'px';
      this._sb.node.style.bottom = this._metrics.padV + 'px';
    }
    this._geomDirty = true;
    Ticker.request();
  }

  _fillHeights() {
    // Этот метод НЕ пишет натуральные refH в Virt.
    // Он держит цели h* в id-состоянии, а Virt получает проекцию (h[i] = anim.current(id)).
    // dying-строки — target 0 (выставлен в setItems).
    // Строка с _toKind — target по refH[_toKind] (цель смены), DOM ещё kind.
    const r = this._refH;
    const first = this._firstFill;
    this._firstFill = false;
    for (let i = 0; i < this.items.length; i++) {
      const it = this.items[i];
      if (it._dying) {
        this._heights[i] = this._anim.current(it.id);
        continue;
      }
      const kindForTarget = it._toKind || it.kind;
      const target = r[kindForTarget] || r.activity || 24;
      if (!this._anim.hasId(it.id)) {
        this._anim.ensure(it.id, first ? target : 0);
      }
      this._anim.setTarget(it.id, target);
      this._heights[i] = this._anim.current(it.id);
    }
  }

  // write: перезаливка переиспользованных хендлов (после rekey/метрик) и
  // перенос внешнего наведения. Окно — десятки строк.
  _flushRows() {
    const hx = this._hoverExtDirty;
    this._hoverExtDirty = false;
    for (const [i, h] of this.virt.window) {
      if (h._stale) {
        h._stale = false;
        const it = this.items[i];
        if (it) this._paintRow(h, it);
      } else if (hx) {
        this._paintFlags(h);
      }
    }
  }

  // Флаш --morph-t в write-фазе: модель в relax, краска в write.
  _flushMorph() {
    if (this._morphIds.size === 0) return;
    for (const [i, h] of this.virt.window) {
      if (h.kind !== 'morph') continue;
      const it = this.items[i];
      if (!it) continue;
      const t = this._morph.current(it.id);
      h.node.style.setProperty('--morph-t', t.toFixed(3));
    }
  }

  _tickAnim() {
    // ТОРМОЗА: под нагрузкой пружины сходятся быстрее, а на красном уровне
    // почти мгновенно. Пружина требует КАДРОВ каждый тик — именно того, чего
    // не хватает; доводить анимацию до конца при просевшем кадре — тратить
    // бюджет на то, что всё равно выглядит рывками.
    const mult = Brakes.level === 0 ? 1 : (Brakes.level === 1 ? 2.5 : 8);
    this._anim.setLoadMult(mult);
    this._morph.setLoadMult(mult);
    const heightsActive = this._anim.tick();
    const morphActive   = this._morph.tick();
    // Пружина возврата к кромке и поездка reveal: единственный
    // писатель visualY в этих режимах. По сходимости — реконсиляция barY.
    let returnActive = false;
    if (this._returnActive) {
      if (this._reveal) {
        const span = this._spanOf(this._reveal.kind, this._reveal.id);
        if (span) this._returnSpring.setTarget('y', this._revealTarget(span, this._reveal.edge));
      }
      returnActive = this._returnSpring.tick();
      const y = this._returnSpring.current('y');
      this.virt.setVisualY(y);
      if (this._reveal) this.virt.setBarY(y);   // тумб едет вместе (цель всегда в [0, maxY])
      if (!returnActive) {
        const t = this._returnSpring.target('y');
        this.virt.setVisualY(t);
        this.virt.setBarY(t);
        this._returnSpring.release('y');
        this._returnActive = false;
        this._reveal = null;
      }
    }
    if (heightsActive || morphActive || returnActive) Ticker.request();

    let hasDeadPrune = this._needPrune;
    this._needPrune = false;
    let moved = false;
    const items = this.items;
    if (this._fullSync) {
      this._fullSync = false;
      this._anim.drainMoved(() => {});
      for (let i = 0; i < items.length; i++) {
        const it = items[i];
        const h = this._anim.current(it.id);
        if (this._heights[i] !== h) { this._heights[i] = h; this.virt.setHeight(i, h); moved = true; }
        if (it._dying && h <= 0.5) hasDeadPrune = true;
      }
    } else {
      // Только сдвинувшиеся с прошлого тика — не все n строк.
      this._anim.drainMoved((id, h) => {
        const i = this._idIdx.get(id);
        if (i == null) return;
        if (this._heights[i] !== h) { this._heights[i] = h; this.virt.setHeight(i, h); moved = true; }
        if (items[i]._dying && h <= 0.5) hasDeadPrune = true;
      });
    }
    if (moved) this._geomDirty = true;
    // Финал морфа: t≥1 → атомарная подмена kind + invalidateRow.
    // Структура DOM у морфа другая — узел меняется; щелчок это переживает
    // (распознаётся по id).
    if (this._morphIds.size) {
      for (const id of this._morphIds) {
        if (this._morph.current(id) < 0.999) continue;
        const r = this._rows.get(id);
        if (r && r._morphing) r.kind = r._toKind;
        if (r) this._dropMorph(r); else { this._morph.release(id); this._morphIds.delete(id); }
        const i = this._idIdx.get(id);
        if (i != null) this.virt.invalidateRow(i);
      }
    }
    if (hasDeadPrune) this._pruneDeadRows();
  }

  // Свернуть уже-в нуле dying-строки: убрать из items, пересчитать rooms/guides,
  // отпустить анимации. Запускается в relax-фазе — в той же фазе, где законна
  // пересборка heights.
  _pruneDeadRows() {
    const oldItems = this.items;
    const kept = [];
    const survivorIdx = new Map();
    const removedIds = [];
    for (let i = 0; i < oldItems.length; i++) {
      const it = oldItems[i];
      if (it._dying && this._anim.current(it.id) <= 0.5) {
        removedIds.push(it.id);
      } else {
        survivorIdx.set(i, kept.length);
        kept.push(it);
      }
    }
    if (removedIds.length === 0) return;
    // Ребейз якоря. Узелки — ровно то, что гасит gc, и если курсор стоит
    // на таком — якорь испаряется вместе со строкой, _stabilizeHover получает
    // idx==null и роняет заморозку — сцена прыгает. Вместо сброса переводим
    // якорь на ближайшего выжившего соседа по его текущей экранной
    // позиции: гаснет строка нулевой высоты, так что картинка не шевелится.
    if (this._hoverId != null && removedIds.indexOf(this._hoverId) !== -1) {
      const deadIdx = this._idIdx.get(this._hoverId);
      let anchor = null;
      if (deadIdx != null) {
        for (let i = deadIdx + 1; i < oldItems.length; i++) {
          if (survivorIdx.has(i)) { anchor = i; break; }
        }
        if (anchor == null) {
          for (let i = deadIdx - 1; i >= 0; i--) {
            if (survivorIdx.has(i)) { anchor = i; break; }
          }
        }
      }
      if (anchor != null) {
        this._hoverId = oldItems[anchor].id;
        this._hoverIdx = survivorIdx.get(anchor);
        this._hoverLocalY = this.virt.offsetOf(anchor) - this.virt.visualY;
      } else {
        this._clearHover();
      }
    }
    // Откат при пересчёте индексов ЗАВИСИТ ОТ КРАЯ диапазона.
    // Начало диапазона — СЛЕДУЮЩИЙ выживший, конец — ПРЕДЫДУЩИЙ.
    // (Оставлять номер как есть нельзя: в новом массиве под ним другая
    // строка — копилась лишняя строка под комнатой или зазор над ней.)
    const remapStart = (idx) => {
      for (let j = idx; j < oldItems.length; j++) {
        if (survivorIdx.has(j)) return survivorIdx.get(j);
      }
      return kept.length;                      // всё после умерло → диапазон пуст
    };
    const remapEnd = (idx) => {
      for (let j = idx; j >= 0; j--) {
        if (survivorIdx.has(j)) return survivorIdx.get(j);
      }
      return -1;                               // всё до умерло → диапазон пуст
    };
    this.items  = kept;
    this.rooms  = this.rooms .map(r => ({...r,
      from: remapStart(r.from), to: remapEnd(r.to),
      spacerTop: remapStart(r.spacerTop), spacerBot: remapEnd(r.spacerBot),
    })).filter(r => r.from <= r.to);
    this.guides = this.guides.map(g => ({...g,
      from: remapStart(g.from), to: remapEnd(g.to),
    })).filter(g => g.from <= g.to);
    for (const id of removedIds) {
      this._anim.release(id);
      // Канал морфа отпускается вместе с высотой: иначе строка, умершая
      // посреди морфа, навсегда оставляла его в банке.
      const r = this._rows.get(id);
      if (r) { if (r._morphing) this._dropMorph(r); this._rows.delete(id); }
      if (this._morphIds.has(id)) { this._morph.release(id); this._morphIds.delete(id); }
    }
    for (let i = 0; i < kept.length; i++) this._heights[i] = this._anim.current(kept[i].id);
    this._recomputeContainerLeft();
    // Выжившие хендлы остаются теми же узлами — только переезжают по индексам.
    this.virt.rekeyWindow((i, h) => {
      const j = survivorIdx.get(i);
      if (j == null) return -1;
      h._stale = true;
      return j;
    });
    this.virt.setCount(kept.length, this._heights.subarray(0, kept.length));
    this._rebuildIdIdx();
    // Подстраховка: в setItems выделение умершего уже снято.
    const sel = this._selected;
    if (sel && sel.kind === 'row' && !this._idIdx.has(sel.id)) this.setSelected(null, null);
    if (sel && sel.kind === 'box' && !this.rooms.some(r => r.id === sel.id)) this.setSelected(null, null);
    this._geomDirty = true;
  }

  _readMetrics() {
    const cs = getComputedStyle(this.node);
    const px = (name, fb) => parseFloat(cs.getPropertyValue(name)) || fb;
    const padV = px('--tree-spacer-h', 5);
    return {
      leftBase:  px('--tree-left-base',  8),
      indent:    px('--tree-indent',     18),
      panelPadX: px('--tree-panel-pad-x', 8),
      roomShift: px('--tree-room-shift', 22),
      hit:       px('--tree-box-hit',    3),
      padV,
      inset: Math.max(0, Math.floor((padV - 1) / 2)),
    };
  }

  _measureRefHeights() {
    const outer = document.createElement('div');
    outer.className = this.node.className;
    outer.style.cssText = 'position:absolute; visibility:hidden; left:0; top:-99999px; width:240px; height:auto;';
    document.body.appendChild(outer);
    const out = {};
    const kinds = [
      ['activity', acqActivity, (h) => { h.label.textContent = 'sample'; h.node.dataset.sprite = 'agent'; }],
      ['node',     acqNode,     (h) => { h.label.textContent = 'sample'; }],
      ['file',     acqFile,     (h) => { h.label.textContent = 'sample'; h.node.dataset.ext = 'file'; }],
      ['spacer',   acqSpacer,   () => {}],
    ];
    for (const [name, acq, fill] of kinds) {
      const h = acq();
      fill(h);
      h.node.style.position = 'static';
      outer.appendChild(h.node);
      const raw = h.node.getBoundingClientRect().height;
      if (!(raw > 0)) this._refBad = true;
      out[name] = Math.ceil(raw) || 22;
      outer.removeChild(h.node);
      release(h);
    }
    document.body.removeChild(outer);
    if (!out.spacer) {
      out.spacer = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--tree-spacer-h')) || 5;
    }
    return out;
  }

  // Заливка содержимого по виду. Каждая функция ставит И снимает свои
  // атрибуты: хендл переиспользуется под ту же строку с новыми данными.
  _fillActivityDom(h, it) {
    const d = it.data || {};
    h.label.textContent = d.label ?? it.id;
    h.node.dataset.sprite = d.sprite || 'agent';
    h.chev.style.visibility = d.hasChildren ? 'visible' : 'hidden';
    setFlag(h.node, 'expanded', !!d.expanded);
  }
  _fillNodeDom(h, it) {
    const d = it.data || {};
    h.label.textContent = d.label ?? it.id;
    if (d.sprite) h.node.dataset.sprite = d.sprite; else delete h.node.dataset.sprite;
  }
  _fillFileDom(h, it) {
    const d = it.data || {};
    h.label.textContent = d.label || it.id;
    h.node.dataset.ext = d.ext || 'file';
    // Своя картинка значка (иконка модуля): показывается как есть, без маски и без перекраски цветом темы.
    const url = d.iconUrl || '';
    if (h.icon.dataset.url !== url) {
      h.icon.dataset.url = url;
      const s = h.icon.style;
      if (url) {
        s.webkitMaskImage = 'none'; s.maskImage = 'none'; s.backgroundColor = 'transparent';
        s.backgroundImage = `url("${url}")`; s.backgroundSize = 'contain'; s.backgroundRepeat = 'no-repeat';
        s.backgroundPosition = 'center';
      } else {
        s.webkitMaskImage = ''; s.maskImage = ''; s.backgroundColor = ''; s.backgroundImage = '';
        s.backgroundSize = ''; s.backgroundRepeat = ''; s.backgroundPosition = '';
      }
    }
    h.chev.style.visibility = d.hasChildren ? 'visible' : 'hidden';
    setFlag(h.node, 'expanded', !!d.expanded);
  }
  _fillByKind(kind, h, it) {
    if (kind === 'node')      this._fillNodeDom(h, it);
    else if (kind === 'file') this._fillFileDom(h, it);
    else                      this._fillActivityDom(h, it);
  }

  // Всё, что строка знает о себе, кроме transform/height (их пишет Virt).
  _paintRow(h, it) {
    h.node.dataset.rowid = it.id;
    if (h.kind === 'spacer') return;
    const level = it.level | 0;
    h.node.style.setProperty('--level', String(level));
    if (h.kind === 'morph') {
      const m = it._morphing;
      if (m) {
        for (const [kind, hh] of [[m.from, h._fromHandle], [m.to, h._toHandle]]) {
          if (!hh) continue;
          this._fillByKind(kind, hh, it);
          hh.node.style.setProperty('--level', String(level));
          hh.node.style.position = 'static';
        }
      }
    } else {
      // Клип hover/selected фона по левой кромке ближайшей комнаты.
      const M = this._metrics;
      const rowLeftPx = M.leftBase + level * M.indent;
      const fillLeft = Math.max(0, (it._containerLeftPx || 0) - rowLeftPx + 2);
      h.node.style.setProperty('--fill-left', fillLeft.toFixed(1) + 'px');
      this._fillByKind(h.kind, h, it);
    }
    this._paintFlags(h);
  }
  _paintFlags(h) {
    const id = h.node.dataset.rowid;
    const s = this._selected;
    setFlag(h.node, 'selected', !!s && s.kind === 'row' && s.id === id);
    setFlag(h.node, 'hoverExt', this._hovered('row', id));
    setFlag(h.node, 'pointerCurrent', this._has(this._current, 'row', id));
  }

  _renderRow(i, spacer) {
    const it = this.items[i];
    if (!it) return null;
    let h;
    if (it.kind === 'spacer') {
      h = acqSpacer();
    } else if (it._morphing) {
      // Морф: два вложенных layer'а, внутри каждого — «нормальный» хендл
      // соответствующего kind (position:static — они уже внутри layer'а).
      h = acqMorph();
      h._fromHandle = acqByKind(it._morphing.from);
      h._toHandle   = acqByKind(it._morphing.to);
      h.from.appendChild(h._fromHandle.node);
      h.to.appendChild(h._toHandle.node);
      // Стартовое значение --morph-t уже в банке; write-фаза перепишет.
      h.node.style.setProperty('--morph-t', this._morph.current(it.id).toFixed(3));
    } else {
      h = acqByKind(it.kind);
    }
    this._paintRow(h, it);
    spacer.appendChild(h.node);
    return h;
  }

  // ── Щелчки по id (Л-3) ───────────────────────────────────────
  // Цель по DOM в момент события. Приоритет: хит кромки > шеврон > строка.
  _targetOf(el) {
    if (!el || !el.closest) return null;
    const hit = el.closest('.ctrl-tree-hit');
    if (hit && hit.dataset.boxid) return {t: 'box', id: hit.dataset.boxid};
    const row = el.closest('.ctrl-tree-row');
    if (!row || !row.dataset.rowid) return null;
    const it = this.items[this._idIdx.get(row.dataset.rowid)];
    if (!it || it._dying) return null;
    if (el.classList && el.classList.contains('ctrl-tree-row__chev')) return {t: 'chev', id: row.dataset.rowid};
    return {t: 'row', id: row.dataset.rowid};
  }
  _cancelPress(key) {
    this._presses.delete(key);
    this._lastClicks.delete(key);
  }
  _resetInput() {
    for (const key of this._local.keys()) this._setOwnHover(key, null, null);
    this._presses.clear();
    this._lastClicks.clear();
    this._current.clear();
    this._anchorKey = this._nativeKey = null;
    this._pendingAct = null;
    this._clearHover();
    this._dirtyHover();
  }
  _handleDown(e) {
    const menu = e.button === 2 && typeof e.pointerId === 'object' && this.opts.onContextMenu;
    if ((!menu && e.button !== 0) || (e.pointerType === 'touch' && e.isPrimary === false)) return false;
    const tg = this._targetOf(e.target);
    if (!tg) return false;
    this._presses.set(e.pointerId, { ...tg, button: e.button });
    // Фокус дерева переживает рециклинг DOM строки, её id проверяется в setItems.
    return { bindTarget: false };
  }
  _handleUp(e) {
    const key = e.pointerId, p = this._presses.get(key);
    this._presses.delete(key);
    if (!p || e.button !== p.button || !this.node.contains(e.target)) return;
    const tg = this._targetOf(e.target);
    if (!tg || tg.t !== p.t || tg.id !== p.id) return;
    if (p.button === 2) {
      this._setHover(this._current, key, tg.t === 'box' ? 'box' : 'row', tg.id);
      this._handleContextMenu(e);
      return;
    }
    if (tg.t === 'chev') {
      this._lastClicks.delete(key);
      if (this.opts.onToggle) this.opts.onToggle(tg.id);
      return;
    }
    if (typeof key === 'object') this._setHover(this._current, key, tg.t, tg.id);
    this.setSelected(tg.t, tg.id);
    if (e.pointerType === 'touch') this.opts.onTap?.(tg.t, tg.id);
    // Двойной. Мышь: счёт щелчков браузера (mouseup.detail) — он считает по
    // системному интервалу и расстоянию и не зависит от узла DOM; решение
    // примет _handleMouseUp, который придёт сразу следом. Перо/тач или
    // явная опция dblclickMs — свой счёт по времени и расстоянию.
    const now = e.timeStamp || performance.now();
    const L = this._lastClicks.get(key);
    const same = !!L && L.t === tg.t && L.id === tg.id;
    const slop = this.opts.dblclickSlop != null ? +this.opts.dblclickSlop : 6;
    const near = same && Math.abs(e.clientX - L.x) <= slop && Math.abs(e.clientY - L.y) <= slop;
    const byTime = near && now - L.time <= (this.opts.dblclickMs != null ? +this.opts.dblclickMs : 500);
    this._lastClicks.set(key, {t: tg.t, id: tg.id, time: now, x: e.clientX, y: e.clientY, seq: same ? L.seq + 1 : 1});
    if (typeof key === 'number' && e.pointerType === 'mouse' && this.opts.dblclickMs == null) {
      this._pendingAct = {key, t: tg.t, id: tg.id, same: near, byTime};
      return;
    }
    if (byTime) this._activate(tg.t, tg.id, key);
  }
  _handleMouseUp(e) {
    const a = this._pendingAct;
    this._pendingAct = null;
    if (!a) return;
    // detail = 0 — браузер счёт не дал (синтетика, редкие движки): по времени.
    const dbl = e.detail > 0 ? (e.detail === 2 && a.same) : a.byTime;
    if (dbl) this._activate(a.t, a.id, a.key);
  }
  // ── Контекстное меню (Л-15) ──────────────────────────────────
  // Без обработчика — ничего не делаем, меню браузера остаётся.
  // Мышь: цель по DOM, как у щелчка (шеврон — его строка); строка
  // выделяется, как при обычном щелчке — меню про неё.
  // Клавиатура (клавиша меню, Shift+F10): браузер шлёт contextmenu на узел в
  // фокусе — само дерево, строки под ним нет; берём выделенную, координаты —
  // у её узла (левый нижний угол подписи). Не в окне — угол дерева.
  _handleContextMenu(e) {
    const fn = this.opts.onContextMenu;
    if (typeof fn !== 'function') return;
    const tg = this._targetOf(e.target);
    let kind, id, x, y, keyboard = false;
    if (tg) {
      kind = tg.t === 'box' ? 'box' : 'row';
      id = tg.id;
      x = e.clientX; y = e.clientY;
      this.setSelected(kind, id);
    } else {
      const s = this.current(e.pointerId);
      // Щелчок мимо строк (пустое место) — не наш, меню браузера.
      if (!s || e.target !== this.node) return;
      keyboard = true;
      kind = s.kind; id = s.id;
      const el = kind === 'row'
        ? (this._findLiveRow(id) || {}).node
        : ((this.liveBoxes.get(id) || {}).frame || {}).node;
      const r = (el || this.node).getBoundingClientRect();
      x = r.left + 12; y = el ? r.bottom : r.top + 12;
    }
    e.preventDefault?.();
    this._cancelPress(e.pointerId);
    fn(kind, id, {x, y, event: e, keyboard});
  }

  _activate(kind, id, key) {
    this._lastClicks.delete(key);   // третий щелчок новой активации не даёт
    if (this.opts.onActivate) this.opts.onActivate(kind, id);
  }

  // Выбор общий, текущая строка независимой клавиатуры принадлежит указателю.
  current(key) { return typeof key !== 'object' || key == null ? this._selected : this._current.get(key) || null; }
  _key(e) {
    if (e.type !== 'keydown' || e.ctrlKey || e.metaKey || e.altKey) return false;
    const key = e.pointerId, cur = this.current(key);
    const code = e.code || e.key;
    if (key != null && cur && this.opts.onContextMenu && (code === 'ContextMenu' || (code === 'F10' && e.shiftKey))) {
      this._handleContextMenu({...e, target: this.node});
      return true;
    }
    if (e.shiftKey) return false;
    if (code === 'Enter' || code === 'Space') {
      if (!cur) return false;
      this.setSelected(cur.kind, cur.id);
      if (code === 'Enter' && !e.repeat) this._activate(cur.kind, cur.id, key);
      return true;
    }
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(code)) return false;
    const dir = code === 'ArrowUp' || code === 'End' ? -1 : 1;
    const index = cur?.kind === 'row' ? this._idIdx.get(cur.id) : null;
    const start = index == null || code === 'Home' || code === 'End'
      ? dir > 0 ? 0 : this.items.length - 1 : index + dir;
    for (let i = start; i >= 0 && i < this.items.length; i += dir) {
      const row = this.items[i];
      if (row._dying || row.kind === 'spacer') continue;
      if (key == null) this.setSelected('row', row.id);
      else this._setHover(this._current, key, 'row', row.id);
      this.reveal(row.id, {align: 'nearest'});
      break;
    }
    return true;
  }

  _trackOwnHover(e) {
    const tg = this.node.contains(e.target) && this._targetOf(e.target);
    const kind = tg ? (tg.t === 'box' ? 'box' : 'row') : null;
    this._setOwnHover(e.pointerId, kind, tg ? tg.id : null);
  }
  _setOwnHover(key, kind, id) {
    if (!this._setHover(this._local, key, kind, id)) return;
    this.opts.onHover?.(kind, id, key);
  }

  // ── Заморозка под мышью ─────────────────────────────────────
  _trackHover(e) {
    this._anchorKey = e.pointerId;
    if (typeof e.pointerId === 'number') this._nativeKey = e.pointerId;
    const row = e.target.closest && e.target.closest('.ctrl-tree-row');
    if (!row || !row.dataset.rowid) { this._clearHover(); return; }
    const id = row.dataset.rowid;
    if (this._hoverId === id) return;
    const idx = this._idIdx.get(id);
    if (idx == null) { this._clearHover(); return; }
    // Якорь = ТЕКУЩАЯ ЭКРАННАЯ ПОЗИЦИЯ ВЕРХА СТРОКИ, не позиция
    // указателя. Указатель всегда внутри строки, не на кромке — сравнение
    // «верх строки против позиции указателя» рождает delta = −(глубина
    // курсора в строке) → сцена уходит вниз, курсор оказывается на границе
    // строк, любой пиксель дрожи перещёлкивает hover на соседнюю → ещё −24
    // → каскад «строка за строкой вниз». Храповик.
    // Фиксация верха строки на его сейчас-позиции → delta=0 при захвате
    // и при переходе на соседнюю → каскад мёртв, компенсируются только
    // реальные структурные сдвиги (спавны/смерти выше hover'а).
    // Возврат к кромке и поездку reveal прерываем: пользователь снова в дереве.
    if (this._returnActive) {
      this._returnSpring.release('y');
      this._returnActive = false;
      if (this._reveal) { this._reveal = null; this.virt.setBarY(this.virt.visualY); }
    }
    this._hoverId = id;
    this._hoverIdx = idx;
    this._hoverLocalY = this.virt.offsetOf(idx) - this.virt.visualY;
    Ticker.request();
  }

  _clearHover() {
    if (this._hoverId == null && this._hoverIdx == null) return;
    this._hoverId = null;
    this._hoverIdx = null;
    // Снятие заморозки — два сценария.
    //   visualY вне [0, maxY] — есть поле; пружиним к ближней кромке,
    //                            содержимое ПЛАВНО уезжает на место.
    //   visualY внутри        — поля нет; атомарно barY := visualY.
    //                            Тумб встаёт на реальную позицию, контент
    //                            не шевелится (ни пикселя сдвига).
    const vy = this.virt.visualY;
    const max = this.virt.getMaxY();
    if (vy < 0 || vy > max) {
      this._returnSpring.ensure('y', vy);
      this._returnSpring.setTarget('y', vy < 0 ? 0 : max);
      this._returnActive = true;
    } else {
      this.virt.setBarY(vy);
    }
    Ticker.request();
  }

  // Ввод пользователя главнее заморозки и пружины возврата:
  // сначала атомарная реконсиляция barY := clamp(visualY) и снятие hover,
  // затем обычная прокрутка от barY. Продолжается с ВИДИМОГО места.
  _handleWheel(e) {
    if (e.defaultPrevented || this._suspended) return false;
    e.preventDefault?.();
    if (this._sb?.dragging || !this.touch.interrupt()) return true;
    this._reconcileForInput();
    this.virt.scrollBy(e.deltaY * wheelUnit(e, this._refH.activity, this.virt.viewportH));
    // После прокрутки под неподвижным указателем оказалась ДРУГАЯ строка.
    // pointermove не придёт (мышь не двигалась), так что якорь берём сами.
    this._anchorAtPointer(e.clientY, e.pointerId ?? this._nativeKey);
  }

  // Поставить якорь на строку под данной экранной Y. Считает индекс
  // арифметикой по BIT, а не elementFromPoint: DOM в этот момент ещё
  // стоит в старых координатах (write-фаза ещё не прошла).
  _anchorAtPointer(clientY, key) {
    if (this.items.length === 0) return;
    const rect = this.node.getBoundingClientRect();
    // rect.top — край border-box, а спейсер (система координат строк)
    // начинается на borderTop ниже. Без вычитания clientTop content Y
    // систематически завышен на толщину рамки, и у границы строк колесо
    // цепляет соседнюю строку — не ту, что видит DOM-хит-тест в _trackHover.
    const localY = clientY - rect.top - this.node.clientTop;
    if (localY < 0 || localY > this.node.clientHeight) return;
    const idx = this.virt.indexAt(this.virt.visualY + localY);
    if (idx < 0) return;
    const it = this.items[idx];
    if (!it || it.kind === 'spacer') return;
    this._hoverId = it.id;
    this._hoverIdx = idx;
    this._hoverLocalY = this.virt.offsetOf(idx) - this.virt.visualY;
    this._anchorKey = key;
    this._setOwnHover(key, 'row', it.id);
    Ticker.request();
  }

  _reconcileForInput() {
    if (this._returnActive) {
      this._returnSpring.release('y');
      this._returnActive = false;
    }
    this._reveal = null;
    if (this._hoverId != null || this._hoverIdx != null) {
      this._hoverId = null;
      this._hoverIdx = null;
    }
    const max = this.virt.getMaxY();
    const vy = this.virt.visualY;
    const clamped = vy < 0 ? 0 : (vy > max ? max : vy);
    this.virt.setBarY(clamped);
    this.virt.setVisualY(this.virt.barY);
  }

  _stabilizeHover() {
    if (this._hoverId == null) return;
    const idx = this._idIdx.get(this._hoverId);
    if (idx == null) { this._clearHover(); return; }
    const currentLocal = this.virt.offsetOf(idx) - this.virt.visualY;
    const delta = currentLocal - this._hoverLocalY;
    // Гистерезис минимальный: мы больше не боремся с дребезгом hit-test'а
    // (это был артефакт храповика). 0.5px мёртвой зоны копил ошибку
    // до порога и выпускал её скачком.
    if (Math.abs(delta) < 0.05) return;
    // Свой скролл: visualY пишем без клампа — может уйти в поле сверху
    // (<0) или снизу (>maxY). barY НЕ трогаем: тумб стоит.
    this.virt.setVisualY(this.virt.visualY + delta);
    // Счётчик компенсаций — для приёмки: ведение мыши по 20 строкам
    // без churn = 0 компенсаций (был храповик — было бы 20).
    this.stabilizeCount = (this.stabilizeCount | 0) + 1;
  }

  // ── Скроллбар ────────────────────────────────────────────────
  // Порода «жёлоб и плитка»: трек — жёлоб, тумб — плитка. Ведёт barY;
  // visualY следует за ним (драг — тот же класс ввода, что колесо).
  _buildScrollbar() {
    // Атом l4/scrollbar.js: он владеет своим DOM, драгом и покраской
    // (measure читает трек в кэш, write красит). Дерево лишь кормит его
    // состоянием из relax и принимает onInput.
    const M = this._metrics;
    this._sb = Scrollbar.lease();
    this._sb.mount(this.node, {
      claimPointer: () => !this._suspended && this.touch.interrupt(),
      total: 0, viewport: 0, value: 0,
      onInput: (y) => {
        this._reconcileForInput();
        this.virt.setBarY(y);
        this.virt.setVisualY(this.virt.barY);
      },
    });
    this._sb.node.style.top    = M.padV + 'px';
    this._sb.node.style.bottom = M.padV + 'px';
  }

  _syncScrollbar() {
    if (!this._sb) return;
    // viewport берём из кэша Virt, а НЕ node.clientHeight: мы в relax, layout-чтение
    // здесь незаконно (и форсировало бы layout каждый кадр). Ресайз
    // подхватывает ResizeObserver → virt.invalidate() → _pump освежает кэш.
    this._sb.update({
      total:    this.virt.total,
      viewport: this.virt.viewportH,
      value:    this.virt.barY,
    });
  }

  // Диапазон индексов окна; '' — окно пустое.
  _winSpan() {
    const win = this.virt.window;
    if (win.size === 0) return null;
    let a = Infinity, b = -Infinity;
    for (const i of win.keys()) { if (i < a) a = i; if (i > b) b = i; }
    return [a, b];
  }

  _repaintBoxes() {
    const span = this._winSpan();
    if (!span || this.items.length === 0) {
      if (this.liveBoxes.size) {
        for (const t of this.liveBoxes.values()) relBox(t);
        this.liveBoxes.clear();
      }
      this._boxWin = '';
      return;
    }
    const winKey = span[0] + ':' + span[1];
    if (!this._geomDirty && winKey === this._boxWin) return;
    this._boxWin = winKey;
    const [firstIdx, lastIdx] = span;
    const selBoxId = (this._selected && this._selected.kind === 'box') ? this._selected.id : null;
    const needed = new Set();
    for (const r of this.rooms) {
      if (r.spacerBot < firstIdx || r.spacerTop > lastIdx) continue;
      needed.add(r.id);
    }
    for (const [id, t] of this.liveBoxes) {
      if (!needed.has(id)) { relBox(t); this.liveBoxes.delete(id); }
    }
    const M = this._metrics;
    for (const r of this.rooms) {
      if (!needed.has(r.id)) continue;
      let t = this.liveBoxes.get(r.id);
      if (!t) {
        t = {fill: acqFill(), frame: acqFrame(), hits: [acqHit(), acqHit(), acqHit(), acqHit()]};
        this.fillLayer.appendChild(t.fill.node);
        this.frameLayer.appendChild(t.frame.node);
        for (const h of t.hits) this.hitsLayer.appendChild(h.node);
        this.liveBoxes.set(r.id, t);
      }
      const inset = M.inset;
      const yy0 = this.virt.offsetOf(r.spacerTop) + inset;
      const yy1 = this.virt.offsetOf(r.spacerBot) + inset + 1;
      const boxid = r.id;
      const color = r.color || 'var(--tree-room-default)';
      const depth = r.depth || 0;
      const sel = boxid === selBoxId;
      const hov = this._hovered('box', boxid);
      // Стили пишутся только при отличии от записанного: в покое и при
      // анимации чужих строк рамка не трогается.
      if (t.id !== boxid || t.color !== color || t.ll !== r.leftLevel || t.depth !== depth) {
        t.id = boxid; t.color = color; t.ll = r.leftLevel; t.depth = depth;
        const zi = String(1 + depth);
        const leftCalc =
          `calc(var(--tree-left-base) + var(--tree-indent) * ${r.leftLevel} + var(--tree-room-shift))`;
        for (const n of [t.fill.node, t.frame.node]) {
          n.dataset.boxid = boxid;
          n.style.setProperty('--room-color', color);
          n.style.left = leftCalc;
          n.style.right = 'var(--tree-panel-pad-x)';
          n.style.zIndex = zi;
        }
        t.fill.node.style.setProperty('--grid-angle', (depth % 2) ? '45deg' : '0deg');
        for (const hh of t.hits) hh.node.dataset.boxid = boxid;
        t.y0 = NaN;   // горизонталь хитов зависит от leftLevel
      }
      if (t.y0 !== yy0 || t.y1 !== yy1) {
        t.y0 = yy0; t.y1 = yy1;
        const tr = 'translateY(' + yy0.toFixed(1) + 'px)';
        const hh = (yy1 - yy0).toFixed(1) + 'px';
        t.fill.node.style.transform = tr;  t.fill.node.style.height = hh;
        t.frame.node.style.transform = tr; t.frame.node.style.height = hh;
        const hit = M.hit;
        const boxH = yy1 - yy0;
        const th = t.hits;
        const leftPx = M.leftBase + M.indent * r.leftLevel + M.roomShift;
        th[0].node.style.cssText =
          `left:${leftPx}px; right:${M.panelPadX}px; top:${(yy0 - Math.floor(hit/2))}px; height:${hit}px;`;
        th[1].node.style.cssText =
          `left:${leftPx}px; right:${M.panelPadX}px; top:${(yy1 - Math.ceil(hit/2))}px; height:${hit}px;`;
        th[2].node.style.cssText =
          `left:${(leftPx - Math.floor(hit/2))}px; top:${yy0}px; width:${hit}px; height:${boxH}px;`;
        th[3].node.style.cssText =
          `right:${(M.panelPadX - Math.floor(hit/2))}px; top:${yy0}px; width:${hit}px; height:${boxH}px;`;
      }
      if (t.sel !== sel) {
        t.sel = sel;
        setFlag(t.fill.node, 'selected', sel);
        setFlag(t.frame.node, 'selected', sel);
      }
      if (t.hov !== hov) {
        t.hov = hov;
        setFlag(t.fill.node, 'hover', hov);
        setFlag(t.frame.node, 'hover', hov);
      }
    }
    // Гайды читают тот же флаг — сбрасывает его _repaintGuides.
  }

  // Гайды — вертикальные линии от родителя к последнему ребёнку.
  // X-позиция линии = row.left(parentLevel) + roomShift = sprite-x(parentLevel+1),
  // т.е. под первой буквой лейбла родителя. Это ровно та же формула,
  // по которой рисуется левая граница комнаты для того же parentLevel.
  _repaintGuides() {
    const dirty = this._geomDirty;
    this._geomDirty = false;
    const span = this._winSpan();
    if (!span || this.guides.length === 0) {
      if (this.liveGuides.size) {
        for (const g of this.liveGuides.values()) relGuide(g);
        this.liveGuides.clear();
      }
      this._guideWin = '';
      return;
    }
    const winKey = span[0] + ':' + span[1];
    if (!dirty && winKey === this._guideWin) return;
    this._guideWin = winKey;
    const [firstIdx, lastIdx] = span;
    const needed = new Set();
    for (const g of this.guides) {
      if (g.to < firstIdx || g.from > lastIdx) continue;
      needed.add(g.id);
    }
    for (const [id, g] of this.liveGuides) {
      if (!needed.has(id)) { relGuide(g); this.liveGuides.delete(id); }
    }
    const H = this.virt.heights;
    for (const g of this.guides) {
      if (!needed.has(g.id)) continue;
      let live = this.liveGuides.get(g.id);
      if (!live) {
        live = acqGuide();
        this.guideLayer.appendChild(live.node);
        this.liveGuides.set(g.id, live);
      }
      const y0 = this.virt.offsetOf(g.from);
      const y1 = this.virt.offsetOf(g.to) + (H[g.to] || 0);
      if (live.pl !== g.parentLevel) {
        live.pl = g.parentLevel;
        live.node.dataset.guideId = g.id;
        live.node.style.left =
          `calc(var(--tree-left-base) + var(--tree-indent) * ${g.parentLevel} + var(--tree-room-shift) + var(--tree-sprite-sz) / 2 - 1px)`;
      }
      if (live.y0 !== y0 || live.y1 !== y1) {
        live.y0 = y0; live.y1 = y1;
        live.node.style.transform = 'translateY(' + y0.toFixed(1) + 'px)';
        live.node.style.height    = (y1 - y0).toFixed(1) + 'px';
      }
    }
  }
}
