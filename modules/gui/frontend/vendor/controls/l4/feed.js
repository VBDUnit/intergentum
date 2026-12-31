// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Feed — лента сообщений одним контролом (было: склейка в стенде).
//
// Внутри: движок Reel (l1/reel.js), проекция модели в строки (свёртка
// групп, строка правки), строки MessageRow / ServiceGroupRow / EditorRow,
// свой скроллбар с демпфером ошибки, поиск по модели, договор жизненного
// цикла (l1/lifecycle.js).
//
//   const feed = new Feed({host, selfId, isOwn?, ownSide, isService, group, caption, actionsFor, onEditCommit,
//                          onDeleteCommit, foldTailLines, …});
//   feed.setPending(id, on)        // «уходящее» после «Да» (ждёт бекенда) / вернуть обычный вид
//   feed.setMessages(list);        // вся модель (старт, сжатие контекста)
//   feed.append(m) / insertAt(i, m) / removeAt(i, n) / changed(id) / appendTail(id, tail)
//   feed.onShow / onHide / onLODChanged   — договор жизненного цикла
//
// Модель — у приложения. Лента держит ссылки на объекты сообщений в своём
// порядке и ничего в них не пишет (кроме служебного флага fresh).
//
// ДВА ИНДЕКСНЫХ ПРОСТРАНСТВА: сообщения (msgs) и строки (rows). Наружу —
// только индексы сообщений и id; в Reel — только индексы строк. Перевод
// живёт здесь и больше нигде.
//
// Позиция принадлежит виду: ID сообщения, точка внутри и её экранная Y.
// При скрытии сохраняются также координаты соседних видимых элементов.

import { inputPort, pointerKey } from '../l1/input.js';
import { attachTouchScroll } from '../l1/touch_scroll.js';
import {Ticker}       from '../l1/ticker.js';
import {DragSource}   from '../l1/drag_source.js';
import {Reel} from '../l1/reel.js';
import {ChunkState}   from '../l1/state_bank.js';
import {Scrollbar}    from './scrollbar.js';
import {ChunkRegistry} from './chunk_host.js';
import {TextChunk}    from './chunk_text.js';
import {MessageRow, ServiceGroupRow, EditorRow} from './message.js';
import {trashIcon} from './message_actions.js';
import {Texts}        from '../l1/texts.js';
import { deepEqual, showValue } from '../l1/value.js';

// Опции-тексты: их смена переписывает подписи живых строк на месте, без
// пересборки окна (иначе update({caption}) при смене языка перезагружал бы
// все песочницы в видимых сообщениях).
// Сторона «своего»: физическая (как в письме) или логическая — внутри
// строки всегда start | end. Кривое значение — громко: молча поставить
// сообщения не на ту сторону хуже ошибки.
function normSide(v) {
  if (v == null || v === 'right' || v === 'end') return 'end';
  if (v === 'left' || v === 'start') return 'start';
  throw new RangeError("[feed] ownSide: 'left' | 'right' (или 'start' | 'end'), получено " + showValue(v));
}

const TEXT_OPTS = new Set(['forwardedLabel', 'waitLabel', 'svcLabel', 'svcLabelOpen', 'caption']);

// Дескриптор служебной группы (_bundleOf) — один на всё.
const SVC_BUNDLE = Object.freeze({key: 'svc', title: null, service: true});

// Одна правка уже отправленного сообщения на общую модель ленты.
// У самостоятельных лент без общей модели совпадение id ничего не значит.
const edits = new WeakMap();

export class Feed {
  constructor(opts) {
    const o0 = opts || {};
    normSide(o0.ownSide);   // проверка до любой сборки
    const o = this.opts = Object.assign({
      selfId: null,
      // Тон пузыря по автору (Л-31): (m) → строка CSS-цвета | null. Строка идёт
      // в --msg-tone на узле строки как есть; null — тон природы. Перекраска — запись
      // переменной, на которую ссылается строка, на корне ленты — строки не трогаются.
      toneOf: null,
      // «Своё» — предикат приложения; по умолчанию автор === selfId.
      isOwn: null,              // (m) → bool
      // Где стоит своё (Л-7): 'right' — как в мессенджере пишущего человека;
      // 'left' — лента АКТИВНОСТИ: своё слева без шапки, чужое (человек через
      // gui, другие активности, ядро) справа с шапкой. Чужое — всегда на
      // противоположной стороне; отступы, узкий режим и появление зеркальны.
      ownSide: 'right',
      isService: null,          // (m) → bool: служебное — частный случай группы (см. group)
      caption: null,            // (m) → текст подвала
      editOutside: 'ignore',    // клик мимо правки: ignore | commit | cancel
      // Живость чанков-контролов — ПРЕДИКАТ ПРИЛОЖЕНИЯ (СПЕКА реестра §1.2):
      //   chunkState(msg, chunk, {isLast}) → {live: bool, value?} | null
      // null/нет функции — живое. Замороженный — слепок со значением, без кода.
      chunkState: null,
      // Тык по живому контролу: (id сообщения, id чанка, значение). Что с этим
      // делать (вызов тула, вставка в поле) — не дело ленты.
      onChunkValue: null,
      // Порог «жирного» тела для песочниц этой ленты: больше — постер «клик,
      // чтобы загрузить», меньше — грузится само. null — общий HeavyCaps.
      clickToLoadBytes: null,
      // Явные подписи (главнее словаря либы). Строка-шаблон или функция:
      //   forwardedLabel  'Переслано от {name}' | ({name}) → строка
      //   waitLabel       подпись пустого слота (у сообщения своя — главнее)
      //   svcLabel        счётчик плашки: '{n} …' | ({n}) → строка
      //   svcLabelOpen    плашка развёрнутой группы
      forwardedLabel: null,
      waitLabel: null,
      svcLabel: null,
      svcLabelOpen: null,
      narrowPx: 420,
      // Л-35. Перетаскивание сообщений: слой хозяина + включение. onDragStart({item,
      // node, pointerId, clientX, clientY, offsetX, offsetY}); конец — feed.endDrag(node).
      dragLayer: null,
      draggable: false,
      onDragStart: null,
      padScreens: 1,
      // Группа: (m) → {key, title?} | null. Подряд идущие с одним key — одна
      // плашка-шапка, по умолчанию свёрнута; развёрнутая — контейнер. title —
      // строка или функция (зовётся на отрисовке и смене языка), по умолчанию
      // key. Важнее isService. Служебные — та же группа с общим ключом и
      // счётчиком «N служебных» вместо заголовка (_bundleOf).
      group: null,
      // Л-43. Хвост незакрытой свёрнутой складки: N последних визуальных
      // строк тела под шапкой, пока стрим пишет. 0 — выкл.
      foldTailLines: 0,
    }, opts || {});

    this.node = document.createElement('div');
    this.node.className = 'ctrl-feed';
    if (o.className) this.node.className += ' ' + o.className;
    this._setFoldTail(o.foldTailLines);
    o.host.appendChild(this.node);

    this.msgs = [];
    this.rows = [];             // {kind:'msg', i, svc?, grp?} | {kind:'svc', key, from, count, title} | {kind:'editor', i}
                                // grp: 'mid' | 'last' — житель развёрнутой группы; title: null — служебная (счётчик)
    this._idx = new Map();      // id сообщения → индекс в msgs
    this.expanded = new Set();  // ключи развёрнутых групп
    this.editId = null;
    this.drafts = new Map();
    // Л-43. Удаление подтверждено человеком, ждёт бекенда: сообщение
    // приглушено. Снимает приложение — removeAt (бекенд согласен) или
    // setPending(id, false) (отказ).
    this._pending = new Set();
    this.viewKey = null;
    this._hl = TextChunk.highlightChannel();   // подсветка поиска — своя у ленты        // ключ показа (договор жизненного цикла)
    this.lod = 2;
    this._hidden = false;
    this._lastW = 0;
    this._textWidth = 0;
    this._lineHeight = 20;
    this._charWidth = 8;
    this.displayFraction = 0;
    this._dragInput = null;

    this.reel = new Reel({
      host: this.node,
      padScreens: o.padScreens,
      lineHeight: () => this._lineHeight,
      beforeScroll: () => this._beginWheel(),
      estimateHeight: i => this._estimateHeight(i),
      input: o.input || {
        wheelMode: 'own',
        claimPointer: (e) => !(e.target && e.target.closest &&
                              e.target.closest('.ctrl-chunk[data-interactive]')),
      },
      dnd: !!o.dnd,
      onFilesDrop: o.onFilesDrop,
      renderItem: (k, parent) => this._renderRow(k, parent),
      onViewportChange: () => this._paintActionViewports(),
      releaseItem: (h) => {
        if (h.kind === 'svc') ServiceGroupRow.release(h);
        else if (h.kind === 'editor') EditorRow.release(h);
        else { this._unwatchTxt(h); MessageRow.release(h); }
      },
    });

    // Л-38. LOD 1: текст — полосами. Тело текстового чанка пропускается
    // целиком (content-visibility: hidden — ни стилей, ни раскладки, ни
    // отрисовки поддерева), а размер держит contain-intrinsic-size из
    // последнего замера. Размеры — от своего наблюдателя (без чтений, Л-18);
    // пока размер узла неизвестен, он остаётся обычным (скрытый текст, как
    // было), полосы встают следующим кадром. Хранится прямо на узле
    // (__lw/__lh/__bar), очередь переиспользуется — аллокаций на кадр нет.
    this._barQ = [];
    this._txtRO = typeof ResizeObserver !== 'undefined' ? new ResizeObserver((es) => {
      for (const e of es) {
        const n = e.target, b = e.borderBoxSize && e.borderBoxSize[0];
        n.__lw = b ? b.inlineSize : e.contentRect.width;
        n.__lh = b ? b.blockSize : e.contentRect.height;
        this._textWidth = Math.max(this._textWidth, n.__lw);
        if (this.lod === 1 && !n.__bar && n.__lh > 0) this._barQ.push(n);
      }
      if (this._barQ.length) Ticker.request();
    }) : null;
    this._offBars = Ticker.register('write', () => {
      const q = this._barQ;
      if (!q.length) return;
      for (let k = 0; k < q.length; k++) if (this.lod === 1 && q[k].isConnected) this._bar(q[k]);
      q.length = 0;
    });

    this._buildScrollbar();

    // Клик мимо пузыря в правке — поведение из enum.
    this._onDown = (e) => {
      if (this.editId == null || this.opts.editOutside === 'ignore' || this._edit?.pointer !== pointerKey(e)) return;
      const b = e.target.closest && e.target.closest('.ctrl-msg__bubble');
      if (b && b.closest('.ctrl-msg--edit')) return;
      const id = this.editId;
      this._finishEdit(id, this.opts.editOutside === 'commit' ? (this.drafts.get(id) || null) : null);
    };
    this.node.addEventListener('pointerdown', this._onDown, true);

    this._onFold = e => {
      const row = e.target.closest('[data-ridx]');
      if (row && this.reel.mounted.get(+row.dataset.ridx)?.node === row)
        this._readAt(+row.dataset.ridx, e.target);
    };
    this.node.addEventListener('feed-fold-toggle', this._onFold);

    // Л-35. Берётся строка-сообщение целиком (не служебная плашка, не правка), но
    // не с её кнопок, ссылок, полей и интерактивных чанков — их щелчок свой.
    this._drag = new DragSource({
      root: this.node, surfaceOwnsTouch: true, layer: this.opts.dragLayer, enabled: this.opts.draggable,
      pick: (e) => {
        if (this.lod < 2 || this._hidden) return null;
        const t = e.target;
        if (!t.closest || t.closest('button, a, input, textarea, select, [contenteditable], .ctrl-chunk[data-interactive], .ctrl-scrollbar')) return null;
        for (const [k, h] of this.reel.mounted) {
          if (!h || h.kind !== 'msg' || !h.node.contains(t)) continue;
          const r = this.rows[k];
          return r && r.kind === 'msg' ? {item: this.msgs[r.i], el: h.node} : null;
        }
        return null;
      },
      context: () => {
        const attrs = {};
        if ('narrow' in this.node.dataset) attrs['data-narrow'] = '';
        attrs['data-lod'] = String(this.lod);
        return {className: this.node.className, attrs};
      },
      onStart: (info) => {
        this._dragId = info.item ? info.item.id : null;
        this._paintDragSource();
        if (this.opts.onDragStart) this.opts.onDragStart(info);
      },
      onEnd: () => { this._dragId = null; this._paintDragSource(); },
    });

    this.touch = attachTouchScroll(this.node, {
      accepts: e => !this._sb.dragging && !this._hidden && this.lod === 2 && this.reel.claims('pointer', e) &&
        !e.target.closest('.ctrl-scrollbar, input, textarea, select, [contenteditable="true"], [contenteditable="plaintext-only"]'),
      hold: e => this._drag.touchHold(e),
      scroll: dy => this.reel.scrollTouch(dy),
    });

    // Ширина сменилась → переносы другие → все измеренные высоты ложь.
    // Порог «узко» — от ширины САМОЙ ленты (в графе она — ширина ноды).
    this._ro = new ResizeObserver(() => {
      const w = this.node.clientWidth;
      if (w === this._lastW) return;
      this._lastW = w;
      this._textWidth = 0;
      const style = getComputedStyle(this.node);
      this._lineHeight = parseFloat(style.getPropertyValue('--feed-line-h')) || 20;
      this._charWidth = (parseFloat(style.fontSize) || 16) * 0.5;
      const wasNarrow = 'narrow' in this.node.dataset;
      const narrow = w < this.opts.narrowPx;
      if (narrow) this.node.dataset.narrow = ''; else delete this.node.dataset.narrow;
      // Л-17: строки остаются, переносятся по новой ширине в этом же кадре
      // (relayout). Ширина пузыря — тем строкам, у кого от неё зависит
      // раскладка (картинки); песочницы и прочее не трогаются.
      const bw = this._bubbleW();
      for (const h of this.reel.mounted.values()) if (h && h.setWidth) h.setWidth(bw);
      this.reel.relayout({read: narrow !== wasNarrow});
    });
    this._ro.observe(this.node);

    this._offRelax = Ticker.register('relax', () => this._relax());
    this._offMetrics = Ticker.register('measure', () => this._syncScrollbar());
    // Смена языка: тексты либы строки переписывают сами; подвалы — тексты
    // ХОЗЯИНА (caption), их пересчитывает лента.
    this._offTexts = Texts.onChange(() => this.refreshTexts());
  }

  // ── Опции ───────────────────────────────────────────────────
  // Подписи, сторона и набор действий меняются на смонтированных строках.
  // Остальные опции могут изменить проекцию и требуют пересборки окна.
  update(patch) {
    const p = patch || {};
    // Перетаскивание — без пересборки окна.
    if ('dragLayer' in p) this.setDragLayer(p.dragLayer);
    if ('draggable' in p) this.setDraggable(p.draggable);
    if ('onDragStart' in p) this.opts.onDragStart = p.onDragStart;
    // Хвост складки — только CSS-переменная; высоты сменятся сами (наблюдатель).
    if ('foldTailLines' in p) { this.opts.foldTailLines = p.foldTailLines; this._setFoldTail(p.foldTailLines); }
    if ('foldTailLines' in p) this.reel.forgetHeights();
    const keys = Object.keys(p).filter((k) => k !== 'dragLayer' && k !== 'draggable' && k !== 'onDragStart' && k !== 'foldTailLines');
    if (keys.length === 0) return;
    if ('ownSide' in p) normSide(p.ownSide);
    Object.assign(this.opts, p);
    // Сторона меняет только прижатие и отступ — ширина пузыря та же, высоты
    // те же: переставляем живые строки на месте, песочницы не перезагружаются.
    if (keys.every(k => TEXT_OPTS.has(k) || k === 'ownSide' || k === 'actionsFor')) {
      if ('ownSide' in p) this._resideMounted();
      if ('actionsFor' in p) {
        for (const [k, h] of this.reel.mounted) {
          if (h.kind === 'msg') h.setActions(this._actionsFor(this.msgs[this.rows[k].i]));
        }
        this._paintActionViewports();
      }
      if (keys.some(k => TEXT_OPTS.has(k))) this.refreshTexts();
      return;
    }
    this.reel.invalidateAll();
    this.reconcileMessages(this.msgs);
  }

  _sideOf(own) {
    const s = normSide(this.opts.ownSide);
    return own ? s : (s === 'end' ? 'start' : 'end');
  }
  _resideMounted() {
    for (const [k, h] of this.reel.mounted) {
      const r = this.rows[k];
      if (!r || !h || !h.setSide || r.kind === 'svc') continue;
      h.setSide(this._sideOf(this._isOwn(this.msgs[r.i])));
    }
  }

  // Переписать тексты живых строк: явные подписи и подвалы (caption зовётся
  // заново — «сегодня → вчера», смена языка хозяина). Высоты, если сменились,
  // догонит наблюдатель размеров Reel.
  refreshTexts() {
    this.reel.forgetHeights();
    const o = this.opts;
    for (const [k, h] of this.reel.mounted) {
      const r = this.rows[k];
      if (!r || !h) continue;
      if (h.kind === 'svc') h.setTexts({label: o.svcLabel, labelOpen: o.svcLabelOpen});
      else if (h.kind === 'msg') {
        const it = this.msgs[r.i];
        h.setTexts({forwardedLabel: o.forwardedLabel, waitLabel: o.waitLabel,
                    caption: o.caption && it ? o.caption(it) : null});
      }
    }
  }

  // Хвост складки — чистый CSS (chunk_text.css): атрибут + переменная на
  // корне ленты. Ни замеров, ни подписок на стрим.
  _setFoldTail(n) {
    n = n | 0;
    if (n > 0) { this.node.dataset.foldTail = ''; this.node.style.setProperty('--fold-tail-lines', String(n)); }
    else { delete this.node.dataset.foldTail; this.node.style.removeProperty('--fold-tail-lines'); }
  }

  // Л-43. «Уходящее» сообщение: приглушено, без действий. Только атрибут на
  // узле — строка не перерисовывается, высота та же.
  setPending(id, on) {
    if (on) this._pending.add(id); else this._pending.delete(id);
    const row = this.rowOfId(id);
    const h = row >= 0 ? this.reel.mounted.get(row) : null;
    if (h && h.kind === 'msg') h.setPending(on);
  }

  // ── Модель ──────────────────────────────────────────────────
  setMessages(list) {
    this.reconcileMessages(list || []);
  }

  reconcileMessages(list, changedId) {
    const oldMsgs = this.msgs, before = this.rows;
    const key = (r, msgs) => r.kind === 'svc' ? r.key : r.kind + ':' + msgs[r.i].id;
    const anchorId = this.rowIdOf(this.reel.anchor);
    this.msgs = list.slice();
    if (this.editId != null && !this.msgs.some(m => m.id === this.editId)) {
      this._releaseEdit();
      this.drafts.delete(this.editId);
      this.editId = null;
      this.reel.pauseStick = false;
    }
    const members = new Map();
    for (const r of before) {
      if (r.kind !== 'svc' || !this.expanded.has(r.key)) continue;
      for (let j = r.from; j < r.from + r.count; j++) members.set(oldMsgs[j].id, r.bundle);
    }
    this._reproject(members);
    const indices = new Map(this.rows.map((r, i) => [key(r, this.msgs), i]));
    const moved = before.map(r => indices.get(key(r, oldMsgs)));
    const dirty = new Set();
    const changedIndex = this._findIdx(changedId);
    for (let k = 0; k < before.length; k++) {
      const i = moved[k];
      if (i === undefined) continue;
      const prev = before[k], row = this.rows[i];
      if (row.kind === 'svc') {
        if (row.count !== prev.count || row.expanded !== prev.expanded || row.label !== prev.label ||
            (changedIndex >= row.from && changedIndex < row.from + row.count)) dirty.add(i);
        continue;
      }
      const m = this.msgs[row.i], old = oldMsgs[prev.i];
      if (m.id === changedId || !deepEqual(old, m) || prev.grp !== row.grp ||
          prev.svc !== row.svc || row.group !== prev.group ||
          ((prev.i === oldMsgs.length - 1) !== (row.i === this.msgs.length - 1))) dirty.add(i);
    }
    let preferred = this.rowOfId(anchorId);
    const oldAnchor = before[this.reel.anchor];
    if (preferred < 0 && oldAnchor?.kind === 'svc') {
      for (let i = oldAnchor.from; i < oldAnchor.from + oldAnchor.count && preferred < 0; i++)
        preferred = this.rowOfId(oldMsgs[i].id);
    }
    this.reel.reconcileRows(this.rows.length, moved, dirty, preferred);
    for (const i of dirty) {
      const h = this.reel.mounted.get(i);
      if (!h) continue;
      if (h.kind === 'editor') { h.update({...this._rowOptions(i), setContent: false}); continue; }
      this._unwatchTxt(h);
      h.update({ ...this._rowOptions(i), reconcile: true });
      this._watchTxt(h);
    }
  }

  append(m) {
    this.reconcileMessages(this.msgs.concat(m));
  }

  insertAt(i, m) {
    const next = this.msgs.slice();
    next.splice(Math.max(0, i | 0), 0, m);
    this.reconcileMessages(next);
  }

  removeAt(i, n = 1) {
    if (i < 0 || i >= this.msgs.length) return;
    const next = this.msgs.slice();
    next.splice(i, n);
    this.reconcileMessages(next);
  }

  refreshLiveness() {
    for (const [i, h] of this.reel.mounted) {
      if (h.kind === 'msg') h.update({...this._rowOptions(i), reconcile: true});
    }
  }

  changed(id) {
    if (this._idx.has(id)) this.reconcileMessages(this.msgs, id);
  }

  // Стрим: хвост уже дописан в модель, здесь — дописать в DOM без пересборки.
  appendTail(id, tail) {
    const i = this._findIdx(id);
    if (i == null) return;
    const row = this.rowOfMsg(i);
    if (row < 0 || this.rows[row].kind !== 'msg') return;
    const h = this.reel.mounted.get(row);
    if (h && h.appendTail) {
      h.appendTail(tail);
      // Под полосами поддерево пропускается — новый текст не изменил бы высоту.
      // Снять полосы: раскладка один раз, наблюдатель вернёт их с новым размером.
      if (this.lod === 1 && h.__txt) for (let k = 0; k < h.__txt.length; k++) this._unbar(h.__txt[k]);
    }
    // Невидимой строке высоту никто не перемерит — забыть кэш (тумб станет
    // оценочным до её следующего появления в окне). Житель окна держит
    // прежний замер до нового (Л-40).
    else if (!h) this.reel.forgetRow(row);
    Ticker.request();
  }

  // ── Проекция ────────────────────────────────────────────────
  // ЕДИНСТВЕННЫЙ классификатор группировки: (m) → {key, title, service} | null.
  // Подряд идущие с равным key — одна группа (_reproject). Свои группы
  // (opts.group) важнее служебных; служебные — общий ключ и title = null
  // (плашка пишет счётчик). Ключи своих групп — с префиксом, со служебным не
  // совпадут. Служебный дескриптор — один на ленту, без аллокаций.
  _bundleOf(m) {
    if (!m) return null;
    const o = this.opts;
    if (o.group) {
      let g = null;
      try { g = o.group(m); } catch (e) { console.error('[feed] group упал:', e); }
      if (g && g.key != null) {
        const k = String(g.key);
        return {key: 'g:' + k, title: g.title != null ? g.title : k, service: false};
      }
    }
    if (o.isService && o.isService(m)) return SVC_BUNDLE;
    return null;
  }
  _isOwn(m) {
    const o = this.opts;
    if (typeof o.isOwn === 'function') return !!(m && o.isOwn(m));
    return o.selfId != null && !!m && m.author === o.selfId;
  }
  _findIdx(id) { return this._idx.get(id); }

  _reproject(expandedMembers) {
    const rows = [], msgs = this.msgs;
    this._idx.clear();
    for (let k = 0; k < msgs.length; k++) if (msgs[k]) this._idx.set(msgs[k].id, k);
    // «Уходящие», которых больше нет в модели, — забыть (removeAt, setMessages,
    // сжатие). Без аллокаций: по уже собранному индексу.
    if (this._pending.size) for (const id of this._pending) if (!this._idx.has(id)) this._pending.delete(id);
    let i = 0;
    while (i < msgs.length) {
      if (this.editId != null && msgs[i] && msgs[i].id === this.editId) { rows.push({kind: 'editor', i: i++}); continue; }
      // Группа: подряд идущие с равным key (строка правки разрывает). Ключ
      // разворота — по ПЕРВОМУ сообщению: пополнение снизу ключ не меняет,
      // разворот не слетает. Развёрнутая — шапка + жители 'mid'…'last'
      // (рисуют тело контейнера).
      const b = this._bundleOf(msgs[i]);
      if (!b) { rows.push({kind: 'msg', i: i++, svc: false, grp: null}); continue; }
      const from = i++;
      for (; i < msgs.length; i++) {
        if (this.editId != null && msgs[i] && msgs[i].id === this.editId) break;
        const b2 = this._bundleOf(msgs[i]);
        if (!b2 || b2.key !== b.key) break;
      }
      const key = 'svc:' + msgs[from].id;
      if (expandedMembers?.size && !this.expanded.has(key)) {
        for (let k = from; k < i; k++) if (expandedMembers.get(msgs[k].id) === b.key) {
          this.expanded.add(key);
          break;
        }
      }
      rows.push({kind: 'svc', key, from, count: i - from, title: b.title,
        bundle: b.key, label: ServiceGroupRow.labelOf(b.title), expanded: this.expanded.has(key)});
      if (this.expanded.has(key)) for (let k = from; k < i; k++) {
        rows.push({kind: 'msg', i: k, svc: b.service, grp: k === i - 1 ? 'last' : 'mid'});
      }
    }
    this.rows = rows;
    for (let k = 0; k < rows.length; k++) if (rows[k].kind === 'msg') rows[k].group = this._groupOfRow(k);
    if (this.expanded.size) this.expanded = new Set(rows.filter(r => r.expanded).map(r => r.key));
  }

  // Индекс сообщения → строка. Свёрнутое — строка своей плашки.
  rowOfMsg(i) {
    const rows = this.rows;
    for (let k = 0; k < rows.length; k++) {
      const r = rows[k];
      if (r.kind === 'svc') { if (i >= r.from && i < r.from + r.count && !this.expanded.has(r.key)) return k; }
      else if (r.i === i) return k;
    }
    return -1;
  }

  // Id строки: у сообщения — id сообщения, у плашки — её ключ.
  rowIdOf(k) {
    const r = this.rows[k];
    if (!r) return null;
    return r.kind === 'svc' ? r.key : this.msgs[r.i].id;
  }

  // Обратное: id → строка (или -1).
  rowOfId(id) {
    if (typeof id === 'string' && id.startsWith('svc:')) {
      for (let k = 0; k < this.rows.length; k++) if (this.rows[k].key === id) return k;
      return -1;
    }
    const i = this._findIdx(id);
    return i == null ? -1 : this.rowOfMsg(i);
  }

  _groupOfRow(k) {
    const r = this.rows[k];
    if (!r || r.kind !== 'msg') return 'top';
    // Сосед — ВИДИМЫЙ: под свёрнутой плашкой верхний сосед — плашка.
    const prev = this.rows[k - 1];
    if (!prev || prev.kind !== 'msg') return 'top';
    return this.msgs[prev.i].author === this.msgs[r.i].author ? 'mid' : 'top';
  }

  // Ширина пузыря — из ширины от наблюдателя. Никаких чтений при рендере
  // строки (Л-18: 222 принудительные раскладки на смене LOD). Пока ширина
  // неизвестна — 0; первый ответ наблюдателя раздаст её строкам (setWidth).
  _estimateHeight(i) {
    const row = this.rows[i];
    if (!row || row.kind !== 'msg') return 40;
    const width = this._bubbleW();
    if (!(width > 0)) return 40;
    let height = row.group === 'top' && !this._isOwn(this.msgs[row.i]) ? this._lineHeight * 2 : this._lineHeight;
    for (const chunk of this.msgs[row.i].chunks || []) {
      const complex = ChunkRegistry.get(chunk.type);
      height += complex?.estimateHeight?.(chunk, chunk.type === 'text' && this._textWidth > 0 ? this._textWidth : width,
        this.lod, this.opts.foldTailLines, this._lineHeight, this._charWidth,
        this.viewKey && chunk.id ? this.viewKey + '/' + chunk.id : chunk.id) || 40;
    }
    return height;
  }

  _bubbleW() { return Math.max(0, this._lastW * 0.78 - 20); }

  _bar(n) {
    if (!(n.__lh > 0)) return;
    n.style.containIntrinsicSize = n.__lw + 'px ' + n.__lh + 'px';
    if (!n.__bar) { n.setAttribute('data-bars', ''); n.__bar = true; }
  }
  _unbar(n) { if (n.__bar || n.hasAttribute('data-bars')) { n.removeAttribute('data-bars'); n.__bar = false; } }
  // Текстовые тела строки — живая коллекция, одна на пул-узел строки.
  _txtOf(h) {
    if (!h.__txt) h.__txt = h.node.getElementsByClassName('ctrl-chunk-txt');
    return h.__txt;
  }
  _watchTxt(h) {
    if (!this._txtRO) return;
    const l = this._txtOf(h);
    for (let k = 0; k < l.length; k++) {
      const n = l[k];
      // Узел мог прийти из пула с чужим размером — до замера он «неизвестен».
      n.__lh = 0; this._unbar(n);
      this._txtRO.observe(n, {box: 'border-box'});
    }
  }
  _unwatchTxt(h) {
    if (!this._txtRO || !h || !h.node) return;
    const l = this._txtOf(h);
    for (let k = 0; k < l.length; k++) this._txtRO.unobserve(l[k]);
  }

  _actionsFor(message) {
    const o = this.opts;
    if (o.actionsFor) return o.actionsFor(message) || [];
    const actions = [];
    if (message.editable && o.onEditCommit) {
      actions.push({id: 'edit', icon: '✎', label: () => Texts.t('message.edit'), run: (id, pointer) => this.startEdit(id, pointer)});
    }
    if (o.onReply) actions.push({id: 'reply', icon: '↰', label: () => Texts.t('message.reply'), run: id => o.onReply(id)});
    if (o.onForward) actions.push({id: 'forward', icon: '↱', label: () => Texts.t('message.forward'), run: id => o.onForward(id)});
    if (message.deletable && o.onDeleteCommit) {
      actions.push({id: 'delete', icon: trashIcon, label: () => Texts.t('message.delete'),
        confirm: () => Texts.t('message.deleteConfirm'), run: id => this.deleteMessage(id)});
    }
    return actions;
  }

  _paintActionViewports() {
    for (const [i, h] of this.reel.mounted) {
      if (h.hasActions) h.setActionViewport(this.reel.itemViewport(i));
    }
  }

  _rowOptions(k) {
    const r = this.rows[k], o = this.opts;
    if (r.kind === 'svc') {
      return {
        id: r.key, count: r.count, expanded: this.expanded.has(r.key),
        label: o.svcLabel, labelOpen: o.svcLabelOpen,
        title: r.title,
        onToggle: () => this.toggleGroup(r.key),
      };
    }
    const it = this.msgs[r.i];
    const own = this._isOwn(it);
    // Сторона — отдельно от «своё»: шапку прячет own, геометрию даёт side.
    const side = this._sideOf(own);
    // Л-31. Тон автора — строка CSS-цвета от хозяина (обычно var(--a-N) с корня ленты),
    // не разбирается. Зовётся при монтаже строки, не каждый кадр.
    const tone = o.toneOf ? (o.toneOf(it) || null) : null;
    if (r.kind === 'editor') {
      return {
        msg: it, own, side, tone, rich: this._edit?.rich ?? (o.editorRich?.() !== false),
        editModel: this._edit,
        enabled: () => this.lod === 2 && !this._hidden && this.editId === it.id,
        focusEdit: comp => {
          const edit = this._edit;
          if (!edit?.focus || this.lod !== 2 || this._hidden) return;
          edit.focus = false;
          comp.focus(edit.pointer);
        },
        onEditing: (active, key, rich) => {
          if (active && this._edit) { this._edit.pointer = key; this._edit.rich = rich; }
        },
        draft: this.drafts.get(it.id) || null,
        onDraft: (id, chunks) => { this.drafts.set(id, chunks); },
        onCommit: (id, chunks) => this._finishEdit(id, chunks),
        onCancel: (id) => this._finishEdit(id, null),
      };
    }
    return {
      msg: it, own, side, tone,
      group: r.group,
      service: !!r.svc,
      inGroup: r.grp || null,
      bubbleW: this._bubbleW(),
      caption: o.caption ? o.caption(it) : null,
      forwardedLabel: o.forwardedLabel,
      waitLabel: o.waitLabel,
      fresh: !!it.fresh,
      viewKey: this.viewKey,
      hl: this._hl,
      clickToLoadBytes: o.clickToLoadBytes,
      chunkState: o.chunkState ? (ch) => o.chunkState(it, ch, {isLast: r.i === this.msgs.length - 1}) : null,
      onChunkValue: o.onChunkValue || null,
      actions: this._actionsFor(it),
      pending: this._pending.size > 0 && this._pending.has(it.id),
      onLink: o.onLink, onDownload: o.onDownload,
      onChunkOpen: o.onChunkOpen || null,
      onQuoteClick: o.onQuoteClick || ((qid) => this.navigate({msgId: qid})),
    };
  }

  _renderRow(k, parent) {
    const r = this.rows[k], it = this.msgs[r.i];
    const type = r.kind === 'svc' ? ServiceGroupRow : r.kind === 'editor' ? EditorRow : MessageRow;
    const h = type.lease();
    h.mount(parent, this._rowOptions(k));
    if (r.kind !== 'msg') return h;
    if (it.fresh) it.fresh = false;
    // Исходник перетаскивания — по id, а не по узлу: строка может уйти в пул и вернуться
    // другим сообщением, пока хозяин ведёт копию.
    h.node.toggleAttribute('data-drag-source', this._dragId != null && it.id === this._dragId);
    this._watchTxt(h);
    return h;
  }

  // ── Перетаскивание (Л-35) ──
  setDragLayer(el) { this.opts.dragLayer = el || null; this._drag.setLayer(el); }
  setDraggable(on) { this.opts.draggable = !!on; this._drag.setEnabled(on); }
  // Конец — хозяин: убрать копию из слоя и вернуть исходнику вид.
  endDrag(node) { return this._drag.end(node); }
  get dragging() { return this._drag.active ? this._drag.active.item : null; }
  _paintDragSource() {
    for (const [k, h] of this.reel.mounted) {
      if (!h || h.kind !== 'msg') continue;
      const r = this.rows[k], it = r && this.msgs[r.i];
      h.node.toggleAttribute('data-drag-source', !!it && this._dragId != null && it.id === this._dragId);
    }
  }

  // Развернуть/свернуть группу. Плашка остаётся на своей Y.
  toggleGroup(key) {
    const row = this.rowOfId(key);
    if (row < 0) return;
    this._readAt(row);
    if (this.expanded.has(key)) this.expanded.delete(key);
    else this.expanded.add(key);
    this.reconcileMessages(this.msgs);
  }

  _readAt(row, target) {
    const r = this.reel;
    r.beginReading(row, target);
  }

  _keepInPlace(id, mutate) {
    this._readAt(this.rowOfId(id));
    mutate();
    this.reconcileMessages(this.msgs);
  }

  // ── Правка ──────────────────────────────────────────────────
  // Черновик живёт здесь, а не в строке: строку в правке можно отдать в пул.
  _releaseEdit() {
    this._edit?.registry.delete(this.editId);
    this._edit = null;
  }

  _claimEdit(id, pointer, focus, rich) {
    const model = this.opts.editorModel?.() || this;
    let registry = edits.get(model);
    if (!registry) edits.set(model, registry = new Map());
    if (registry.has(id)) return false;
    this._releaseEdit();
    this._edit = { registry, pointer, focus, rich };
    registry.set(id, this._edit);
    return true;
  }

  startEdit(id, pointer = null) {
    if (this.editId === id || (this._edit && this._edit.pointer !== pointer) || !this._idx.has(id)) return false;
    if (!this._claimEdit(id, pointer, true, this.opts.editorRich?.() !== false)) return false;
    this.reel.pauseStick = true;
    this._keepInPlace(id, () => { this.editId = id; });
    return true;
  }

  _finishEdit(id, chunks) {
    if (this.editId !== id) return;
    this._keepInPlace(id, () => {
      if (chunks && this.opts.onEditCommit) this.opts.onEditCommit(id, chunks);
      this.drafts.delete(id);
      this._releaseEdit();
      this.editId = null;
    });
    this.reel.pauseStick = false;
  }

  get editing() { return this.editId != null; }

  deleteMessage(id) {
    if (!this.opts.onDeleteCommit || this._pending.has(id) || !this._idx.has(id)) return;
    this.setPending(id, true);
    this.opts.onDeleteCommit(id);
  }

  // ── Навигация ───────────────────────────────────────────────
  scrollToEnd() { this.reel.scrollToEnd(); }

  // ── Заслонки (Л-8) ──────────────────────────────────────────
  // Хозяин говорит, сколько ленты закрыто сверху/снизу чужим (поле ввода
  // поверх ленты, плашка, клавиатура) — сам он это знает, лента нет:
  //   feed.setInsets({bottom: composerH});          // любой частоты, хоть каждый кадр
  //   feed.setInsets({bottom: 0}, {pin: 'top'});
  // У хвоста — хвост едет за кромкой; в истории — pin 'bottom' (по умолчанию)
  // держит видимый низ, 'top' — верх. Скроллбар укорачивается до видимого.
  // Поиск, reveal (navigate) и смысловая позиция считают видимую часть.
  setInsets(o, opt) {
    this.reel.setInsets(o, opt);
    const {top, bottom} = this.reel.insets;
    if (this._sb) {
      this._sb.node.style.top = top ? top + 'px' : '';
      this._sb.node.style.bottom = bottom ? bottom + 'px' : '';
    }
    Ticker.request();
  }
  get insets() { return this.reel.insets; }

  // ── Где скроллбар (Л-21) ────────────────────────────────────
  // Для «эта точка моя?» у хозяина: кромка ресайза ноды под тумбом.
  // Экранные px, на текущий момент; null — скроллбара нет (короткая лента),
  // лента спит или скрыта. Звать из обработчиков указателя, не из такта.
  scrollbarRect() {
    if (!this._sb || this._hidden || this.reel.suspended) return null;
    return this._sb.rect();
  }
  hitScrollbar(clientX, clientY, slopPx = 0) {
    if (!this._sb || this._hidden || this.reel.suspended) return null;
    return this._sb.hit(clientX, clientY, slopPx);
  }
  scrollToMsg(id, align) {
    const row = this.rowOfId(id);
    if (row >= 0) this.reel.teleportTo(row, align || 'start');
  }

  // Поиск — по МОДЕЛИ: в DOM только окно. UI поиска — уровень фронтенда.
  find(opts) {
    const o = opts || {}, out = [], msgs = this.msgs;
    const lo = o.range ? Math.max(0, o.range.from | 0) : 0;
    const hi = o.range ? Math.min(msgs.length - 1, o.range.to | 0) : msgs.length - 1;
    for (let i = lo; i <= hi; i++) {
      const m = msgs[i];
      // Сообщения групп (служебных и своих) — под флагом inService.
      if (!m || (!o.inService && this._bundleOf(m))) continue;
      for (const ch of (m.chunks || [])) {
        if (!ch || ch.type !== 'text') continue;
        for (const h of TextChunk.findInText(ch.text, o)) {
          out.push({msgId: m.id, msgIndex: i, chunkId: ch.id || null,
                    start: h.start, length: h.length, fold: h.fold});
        }
      }
    }
    if (o.up) out.reverse();
    return out;
  }

  // Сделать попадание видимым: развернуть группу (проекция) и складку (банк).
  navigate(t) {
    if (!t) return false;
    const i = this._findIdx(t.msgId);
    if (i == null) return false;
    const r0 = this.rowOfMsg(i);
    if (r0 >= 0 && this.rows[r0].kind === 'svc') this.toggleGroup(this.rows[r0].key);
    const row = this.rowOfMsg(i);
    if (row < 0) return false;
    const r = this.reel;
    if (t.fold != null && t.chunkId) {
      const key = (this.viewKey ? this.viewKey + '/' : '') + t.chunkId + '#' + t.fold;
      ChunkState.set(key, 'fold', true);
      r.mounted.get(row)?.revealFold?.(t.chunkId, key);
      r.forgetRow(row);
    }
    r.beginReading(row);
    if (row >= r.first && row <= r.last) {
      const k = row - r.first, top = r.offsets[k], h = r.heights[k] || 0, vh = r._vh || 0;
      // Целим в треть сверху: видно контекст вокруг найденного.
      if (top < r.winY || top + h > r.winY + vh) r.scrollBy(top - r.winY - vh / 3);
    } else {
      r.teleportTo(row, 'start');
    }
    Ticker.request();
    return true;
  }

  setHighlight(opts) { this._hl.set(opts); }

  // ── Смысловая позиция ───────────────────────────────────────
  // Each visible fallback carries its own local screen coordinate.
  captureView() {
    const r = this.reel, vh = r._vh || 0;
    const ids = [];
    const positions = [];
    for (let k = 0; k <= r.last - r.first; k++) {
      const top = r.offsets[k] - r.winY, h = r.heights[k] || 0;
      if (top + h <= 0 || top >= vh) continue;
      const id = this.rowIdOf(r.first + k);
      if (id == null) continue;
      positions.push(top);
      ids.push(id);
    }
    return {
      ids, positions, anchorY: positions[0],
      reading: {id: this.rowIdOf(r.anchor), ...r.captureView()},
      stick: !!r.stick,
      frac: +r.fraction().toFixed(5),
      expanded: Array.from(this.expanded),
      editId: this.editId, editRich: this._edit?.rich,
      draft: this.editId != null ? (this.drafts.get(this.editId) || null) : null,
    };
  }

  restoreView(s) {
    if (!s) return;
    if (s.expanded) this.expanded = new Set(s.expanded);
    if (s.editId != null && this._findIdx(s.editId) != null &&
        (this._edit && this.editId === s.editId || this._claimEdit(s.editId, null, false, s.editRich))) {
      this.editId = s.editId;
      if (s.draft) this.drafts.set(s.editId, s.draft);
      this.reel.pauseStick = true;
    }
    this.reconcileMessages(this.msgs);
    const r = this.reel;
    if (s.stick && this.editId == null) { r.scrollToEnd(); return; }
    const selected = this.rowOfId(s.reading?.id);
    if (selected >= 0) {
      r.restoreView({...s.reading, row: selected, stick: false});
      return;
    }
    for (const [k, id] of (s.ids || []).entries()) {
      const row = this.rowOfId(id);
      if (row >= 0) {
        r.restoreView({row, screenY: s.positions?.[k] ?? s.anchorY ?? 0});
        return;
      }
    }
    r.scrollToRank((s.frac || 0) * Math.max(0, r.count - 1));
  }

  // ── Договор жизненного цикла ────────────────────────────────
  onShow(key, ctx) {
    this.viewKey = key;
    this._hidden = false;
    const lod = ctx && ctx.lod != null ? ctx.lod | 0 : this.lod;
    this._setLod(lod);
    if (ctx && ctx.state) this.restoreView(ctx.state);
  }

  _cancelScroll() {
    clearTimeout(this._wheelTimer);
    this._wheelTimer = 0;
    this.touch.cancel();
    this._sb.cancelDrag();
    this._dragInput = null;
  }

  onHide() {
    this._cancelScroll();
    const s = this.captureView();
    this._hidden = true;
    if (this._edit) this._edit.focus = false;
    this.reel.setSuspended(true);   // жители — в пул, позиция — в модели
    return s;
  }

  onLODChanged(lod) { this._setLod(lod | 0); }

  _setLod(lod) {
    const was = this.lod;
    if (was === 2 && lod !== 2) {
      this._cancelScroll();
      if (this._edit) this._edit.focus = false;
      inputPort(this.node.ownerDocument)?.cancelWithin(this.node, 'lod');
    }
    this.lod = lod;
    this.node.dataset.lod = String(lod);
    // LOD 0 — прямоугольник без жителей. Выше — жители есть, высоты другие.
    const sleep = this._hidden || lod === 0;
    const woke = !sleep && this.reel.suspended;
    if (sleep !== this.reel.suspended) this.reel.setSuspended(sleep);
    // Смена LOD со строками (2 ↔ 1) — БЕЗ перемонтажа (Л-19): атрибут data-lod
    // выше уже переключил вид через CSS, строкам и телам чанков — setLod.
    // Новые высоты — от наблюдателя в этом же кадре, позиция держится.
    // LOD 1: запаса окна нет — в DOM только видимое (Л-38). Перекладка разовая,
    // строки уходят в пул; высоты помнит кэш, прыжков нет.
    if (was !== lod) this.reel.forgetHeights();
    this.reel.setPadScale(lod === 1 ? 0 : 1);
    if (!sleep && was !== lod && !woke) {
      this.reel.holdPosition();
      for (const h of this.reel.mounted.values()) {
        if (!h) continue;
        if (h.setLod) h.setLod(lod);
        if (h.__txt) for (let k = 0; k < h.__txt.length; k++) {
          const n = h.__txt[k];
          if (lod === 1) this._bar(n); else n.__bar = false;   // на LOD 2 атрибут инертен (CSS под [data-lod='1'])
        }
      }
      Ticker.request();
    }
    // Пробуждение (из LOD 0, из скрытия) и смена LOD — строки монтируются
    // СЕЙЧАС, а не следующим кадром тикера: иначе браузер рисует пустую ленту
    // (Л-18 п.4). Настоящие высоты принесёт наблюдатель Reel в этом же кадре.
    if (woke) this.reel.flushNow();
  }

  // ── Скроллбар ───────────────────────────────────────────────
  _buildScrollbar() {
    const sb = this._sb = Scrollbar.lease();
    this._exactScale = false;
    sb.mount(this.node, {
      claimPointer: e => !this._hidden && this.lod === 2 && !this.reel.suspended &&
        this.reel.claims('pointer', e) && this.touch.interrupt(),
      onInput: (y) => {
        if (y >= sb.opts.total - sb.opts.viewport) this.reel.scrollToEnd();
        else if (this._exactScale) this.reel.scrollToPixel(y);
        else this.reel.scrollToRank(y);
      },
      onDragDelta: (delta, edge) => {
        const input = this._dragInput || (this._dragInput = { delta: 0, edge: 0, exact: this._exactScale });
        input.delta += delta;
        input.edge = edge;
        Ticker.request();
      },
      onDragEnd: (cancelled) => { if (cancelled) this._dragInput = null; },
    });
  }

  _beginWheel() {
    if (this._hidden || this.lod !== 2 || this._sb.dragging || !this.touch.interrupt()) return false;
    clearTimeout(this._wheelTimer);
    this._wheelTimer = setTimeout(() => { this._wheelTimer = 0; Ticker.request(); }, 160);
    return true;
  }

  _relax() {
    if (this._hidden) return;
    const r = this.reel;
    const input = this._dragInput;
    this._dragInput = null;
    if (input) {
      if (input.edge === 1) r.scrollToEnd();
      else {
        const value = input.edge === -1 ? 0 : r.scrollMetrics(input.exact).value + input.delta;
        if (input.exact) r.scrollToPixel(value);
        else r.scrollToRank(value);
      }
    }
    if (r.tickGlide()) Ticker.request();
  }

  _syncScrollbar() {
    const r = this.reel;
    if (this._hidden || r.suspended || (r.count && (r._awaiting.size || r.last < r.first))) return;
    if (!this._wheelTimer && !this.touch.scrolling && !this._sb.thumb.hasAttribute('data-drag'))
      this._exactScale = r.isExact();
    const metrics = r.scrollMetrics(this._exactScale);
    this.displayFraction = metrics.total > metrics.viewport ? metrics.value / (metrics.total - metrics.viewport) : 0;
    this._sb.update(metrics);
  }

  // Диагностика тумба: снимок того, из чего он считается, и вердикт —
  // где расхождение. Только чтения, вызывать из консоли.
  debugScroll() {
    const r = this.reel, sb = this._sb && this._sb.opts;
    const maxY = Math.max(0, r.winH - r._vh);
    const hostH = this.node.clientHeight, trackH = this._sb ? this._sb.node.clientHeight : 0;
    const s = {
      count: r.count, first: r.first, last: r.last, anchor: r.anchor,
      winY: +r.winY.toFixed(1), winH: +r.winH.toFixed(1), maxY: +maxY.toFixed(1),
      vh: r._vh, hostVh: r._hostVh, hostClientH: hostH, insets: r.insets,
      stick: r.stick, pauseStick: !!r.pauseStick, suspended: !!r.suspended, hidden: !!this._hidden,
      gliding: !!r._gliding, align: r._anchorAlign,
      exact: +r.fraction().toFixed(4), display: +this.displayFraction.toFixed(4),
      dragging: this._sb.thumb.hasAttribute('data-drag'),
      measuredRows: r.hknown, extentPx: r.pxTotal(), zeroHeightsInWin: Array.from(r.heights.slice(0, r.last - r.first + 1)).filter(h => !h).length,
      sb: sb ? {total: sb.total, viewport: +sb.viewport.toFixed(1), value: +sb.value.toFixed(1)} : null,
      trackH, sbStyle: this._sb ? {top: this._sb.node.style.top, bottom: this._sb.node.style.bottom} : null,
    };
    const v = [];
    if (s.hidden || s.suspended) v.push('лента спит (hide/LOD 0) — тумб не обновляется');
    if (Math.abs(s.hostVh - hostH) > 1) v.push('кэш высоты хоста устарел: ' + s.hostVh + ' ≠ ' + hostH + ' — хост сменил высоту без ресайза, который видит наблюдатель');
    if (s.last < s.count - 1 && s.winY >= maxY - 0.5) v.push('упор в низ окна, но окно не дошло до последней строки (' + s.last + ' < ' + (s.count - 1) + ')');
    if (s.winH < s.vh - 0.5 && s.first > 0) v.push('окно короче экрана, хотя выше ещё есть строки');
    if (s.zeroHeightsInWin) v.push(s.zeroHeightsInWin + ' строк окна без замеренной высоты');
    if (s.last >= s.count - 1 && s.winY >= maxY - 0.5 && r.pxRange() > 0 && s.exact !== 1) v.push('у конца, а доля не 1');
    if (sb && sb.total > sb.viewport && Math.abs(sb.value / Math.max(1, sb.total - sb.viewport) - s.display) > 0.01) v.push('скроллбару передано не то, что посчитано — его update зовёт кто-то ещё');
    s.verdict = v.length ? v : ['геометрия ленты согласована — смотреть, кто двигает/растягивает тумб снаружи'];
    return s;
  }

  destroy() {
    this._releaseEdit();
    this.node.removeEventListener('feed-fold-toggle', this._onFold);
    clearTimeout(this._wheelTimer);
    this.touch.destroy();
    this._offMetrics();
    if (this._offRelax) { this._offRelax(); this._offRelax = null; }
    if (this._offTexts) { this._offTexts(); this._offTexts = null; }
    if (this._ro) { this._ro.disconnect(); this._ro = null; }
    if (this._txtRO) { this._txtRO.disconnect(); this._txtRO = null; }
    if (this._offBars) { this._offBars(); this._offBars = null; }
    this.node.removeEventListener('pointerdown', this._onDown, true);
    if (this._drag) { this._drag.destroy(); this._drag = null; }
    if (this._sb) { Scrollbar.release(this._sb); this._sb = null; }
    this.reel.destroy();
    if (this.node.parentNode) this.node.parentNode.removeChild(this.node);
  }
}
