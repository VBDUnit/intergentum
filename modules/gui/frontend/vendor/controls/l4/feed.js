// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Feed — лента сообщений одним контролом (было: склейка в стенде).
//
// Внутри: движок Reel (l1/reel.js), проекция модели в строки (свёртка
// групп, строка правки), строки MessageRow / ServiceGroupRow / EditorRow,
// свой скроллбар с демпфером ошибки, поиск по модели, договор жизненного
// цикла (l1/lifecycle.js).
//
//   const feed = new Feed({host, selfId, isOwn?, ownSide, isService, group, caption, onEditCommit,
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
// ПОЗИЦИЯ ДЛЯ ВОССТАНОВЛЕНИЯ — СМЫСЛОВАЯ, а не пиксельная (решение автора).
// Запоминаем, КАКИЕ строки были видны, и среднюю экранную Y их центров.
// Возвращаемся — ищем те же строки, считаем их среднюю заново и доматываем,
// пока она не встанет на прежнюю высоту. Ничего не поменялось — попадаем
// ровно туда же; поменялось — пользователь видит то, что читал.

import {Ticker}       from '../l1/ticker.js';
import {DragSource}   from '../l1/drag_source.js';
import {Reel, weightOf} from '../l1/reel.js';
import {IdSpringBank} from '../l1/id_spring_bank.js';
import {bitPrefix}    from '../l1/bit.js';
import {ChunkState}   from '../l1/state_bank.js';
import {Scrollbar}    from './scrollbar.js';
import {TextChunk}    from './chunk_text.js';
import {MessageRow, ServiceGroupRow, EditorRow} from './message.js';
import {Texts}        from '../l1/texts.js';
import { showValue } from '../l1/value.js';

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

const SB_SPAN = 1000;          // условные единицы хода тумба
const RESTORE_TRIES = 12;      // кадров на смысловое восстановление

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
    // Дескриптор строки для веса (Reel.setCount) — одна функция на жизнь ленты, без
    // промежуточного массива на каждую дозапись.
    const SVC_ITEM = {chars: 0, chunks: 0};
    this._rowItem = (k) => { const r = this.rows[k]; return r.kind === 'svc' ? SVC_ITEM : this.msgs[r.i]; };
    this._idx = new Map();      // id сообщения → индекс в msgs
    this.expanded = new Set();  // ключи развёрнутых групп
    this.editId = null;
    this.drafts = new Map();
    // Л-43. Удаление подтверждено человеком, ждёт бекенда: сообщение
    // приглушено. Снимает приложение — removeAt (бекенд согласен) или
    // setPending(id, false) (отказ).
    this._pending = new Set();
    this._onDelete = (id) => {
      this.setPending(id, true);
      const cb = this.opts.onDeleteCommit;
      if (cb) cb(id);
    };
    this.viewKey = null;
    this._hl = TextChunk.highlightChannel();   // подсветка поиска — своя у ленты        // ключ показа (договор жизненного цикла)
    this.lod = 2;
    this._hidden = false;
    this._restore = null;       // смысловое восстановление в процессе
    this._lastW = 0;
    this.displayFraction = 0;

    this.reel = new Reel({
      host: this.node,
      padScreens: o.padScreens,
      input: o.input || {
        wheelMode: 'own',
        claimPointer: (e) => !(e.target && e.target.closest &&
                              e.target.closest('.ctrl-chunk[data-interactive]')),
      },
      dnd: !!o.dnd,
      onFilesDrop: o.onFilesDrop,
      renderItem: (k, parent) => this._renderRow(k, parent),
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
      if (this.editId == null || this.opts.editOutside === 'ignore') return;
      const b = e.target.closest && e.target.closest('.ctrl-msg__bubble');
      if (b && b.closest('.ctrl-msg--edit')) return;
      const id = this.editId;
      this._finishEdit(id, this.opts.editOutside === 'commit' ? (this.drafts.get(id) || null) : null);
    };
    this.node.addEventListener('pointerdown', this._onDown, true);

    // Л-35. Берётся строка-сообщение целиком (не служебная плашка, не правка), но
    // не с её кнопок, ссылок, полей и интерактивных чанков — их щелчок свой.
    this._drag = new DragSource({
      root: this.node, layer: this.opts.dragLayer, enabled: this.opts.draggable,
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

    // Ширина сменилась → переносы другие → все измеренные высоты ложь.
    // Порог «узко» — от ширины САМОЙ ленты (в графе она — ширина ноды).
    this._ro = new ResizeObserver(() => {
      const w = this.node.clientWidth;
      if (w === this._lastW) return;
      const first = this._lastW === 0;
      this._lastW = w;
      const wasNarrow = 'narrow' in this.node.dataset;
      const narrow = w < this.opts.narrowPx;
      if (narrow) this.node.dataset.narrow = ''; else delete this.node.dataset.narrow;
      void first;
      // Л-17: строки остаются, переносятся по новой ширине в этом же кадре
      // (relayout). Ширина пузыря — тем строкам, у кого от неё зависит
      // раскладка (картинки); песочницы и прочее не трогаются.
      const bw = this._bubbleW();
      for (const h of this.reel.mounted.values()) if (h && h.setWidth) h.setWidth(bw);
      this.reel.relayout({read: narrow !== wasNarrow});
    });
    this._ro.observe(this.node);

    this._offRelax = Ticker.register('relax', () => this._relax());
    // Смена языка: тексты либы строки переписывают сами; подвалы — тексты
    // ХОЗЯИНА (caption), их пересчитывает лента.
    this._offTexts = Texts.onChange(() => this.refreshTexts());
    this._push();
  }

  // ── Опции ───────────────────────────────────────────────────
  // Сливает, как у атомов. Смена обработчиков меняет состав кнопок строк —
  // окно пересобирается. Патч ТОЛЬКО из текстовых опций (TEXT_OPTS) окно не
  // пересобирает: подписи переписываются на месте, песочницы живут.
  update(patch) {
    const p = patch || {};
    // Перетаскивание — без пересборки окна.
    if ('dragLayer' in p) this.setDragLayer(p.dragLayer);
    if ('draggable' in p) this.setDraggable(p.draggable);
    if ('onDragStart' in p) this.opts.onDragStart = p.onDragStart;
    // Хвост складки — только CSS-переменная; высоты сменятся сами (наблюдатель).
    if ('foldTailLines' in p) { this.opts.foldTailLines = p.foldTailLines; this._setFoldTail(p.foldTailLines); }
    const keys = Object.keys(p).filter((k) => k !== 'dragLayer' && k !== 'draggable' && k !== 'onDragStart' && k !== 'foldTailLines');
    if (keys.length === 0) return;
    if ('ownSide' in p) normSide(p.ownSide);
    Object.assign(this.opts, p);
    // Сторона меняет только прижатие и отступ — ширина пузыря та же, высоты
    // те же: переставляем живые строки на месте, песочницы не перезагружаются.
    if (keys.every(k => TEXT_OPTS.has(k) || k === 'ownSide')) {
      if ('ownSide' in p) this._resideMounted();
      if (keys.some(k => TEXT_OPTS.has(k))) this.refreshTexts();
      return;
    }
    this.reel.invalidateAll();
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
    if (h && h.kind === 'msg') {
      if (h.opts) h.opts.pending = !!on;
      h.node.toggleAttribute('data-pending', !!on);
    }
  }

  // ── Модель ──────────────────────────────────────────────────
  setMessages(list) {
    const view = this.reel.count ? this.captureView() : null;
    this.msgs = (list || []).slice();
    if (this.editId != null && !this.msgs.some(m => m && m.id === this.editId)) {
      this.drafts.delete(this.editId); this.editId = null;
    }
    this.reel.invalidateAll();
    this._push();
    if (view) this.restoreView(view);
    else this.reel.scrollToEnd();
  }

  append(m) {
    const list = Array.isArray(m) ? m : [m];
    for (const x of list) this.msgs.push(x);
    const prevLast = this.rows.length - 1;
    this.reel.expectTail();
    this._push();
    // У прежнего хвоста мог смениться нижний сосед — для группы это не важно,
    // но строка «последняя» могла держать особый вид.
    if (prevLast >= 0) this.reel.invalidateRow(prevLast);
  }

  insertAt(i, m) {
    i = Math.max(0, Math.min(this.msgs.length, i | 0));
    const nBefore = this.rows.length;
    this.msgs.splice(i, 0, m);
    this._reproject();
    const rowNew0 = this.rowOfMsg(i);
    // Структурный сдвиг ДО setCount: иначе смонтированные строки остались
    // бы со старыми индексами — чужой житель в слоте. Сдвиг — только когда
    // вставка дала ровно одну новую строку-сообщение. Ушло в свёрнутую группу
    // (строк столько же) — перерисовать плашку; иначе (группа разорвалась или
    // склеилась) индексы сдвинулись не на один — окно заново (Л-39).
    const plainIns = this.rows.length === nBefore + 1 && rowNew0 >= 0 && this.rows[rowNew0].kind !== 'svc';
    if (plainIns) { if (rowNew0 < nBefore) this.reel.applyInsert(rowNew0, 1); else this.reel.expectTail(); }
    this.reel.setCount(this.rows.length, this._rowItem);
    if (!plainIns) {
      if (this.rows.length === nBefore && rowNew0 >= 0) this.reel.invalidateRow(rowNew0);
      else this.reel.invalidateAll();
    }
    // У нижнего соседа сменился верхний — шапка могла появиться/исчезнуть.
    const rowNew = this.rowOfMsg(i);
    if (rowNew >= 0) this.reel.invalidateRow(rowNew + 1);
    // Дописали в хвост развёрнутой группы — прежний «последний» стал серединой.
    if (rowNew > 0 && this.rows[rowNew].grp) this.reel.invalidateRow(rowNew - 1);
  }

  removeAt(i, n) {
    n = (n | 0) || 1;
    if (i < 0 || i >= this.msgs.length) return;
    const r0 = this.rowOfMsg(i), r1 = this.rowOfMsg(Math.min(this.msgs.length - 1, i + n - 1));
    // Удаляемые — целые строки подряд: сдвигаем окно. Иначе (внутри свёрнутой
    // группы) меняется только счётчик плашки.
    let plain = r0 >= 0 && r1 >= r0;
    for (let k = r0; plain && k <= r1; k++) if (this.rows[k].kind === 'svc') plain = false;
    for (let k = i; k < i + n && k < this.msgs.length; k++) {
      if (this.msgs[k] && this.msgs[k].id === this.editId) { this.drafts.delete(this.editId); this.editId = null; }
    }
    const nBefore = this.rows.length;
    this.msgs.splice(i, n);
    if (plain) this.reel.applyRemove(r0, r1 - r0 + 1);
    this._push();
    // Окно сдвинуто на (plain ? r1 − r0 + 1 : 0) строк. Исчезло другое число —
    // группа опустела (у развёрнутой уходит и житель, и плашка), исчезла или
    // склеилась с соседней: индексы сдвинулись неизвестно как — окно заново.
    // Без этой сверки в ветке plain плашка опустевшей развёрнутой группы
    // оставалась смонтированной, и следующий append вставал под ней (письмо
    // gui, 09.11.2026).
    const shifted = plain ? r1 - r0 + 1 : 0;
    if (this.rows.length !== nBefore - shifted) this.reel.invalidateAll();
    else if (r0 >= 0) {
      this.reel.invalidateRow(r0);
      // Удалили последнего в развёрнутой группе — предыдущий стал последним.
      if (r0 > 0 && this.rows[r0 - 1] && this.rows[r0 - 1].grp) this.reel.invalidateRow(r0 - 1);
    }
  }

  // Предикат живости зависит от чего-то вне ленты (ответ пришёл в другую
  // ленту, вопрос отменён) — перерисовать окно. Смена «последнего» при
  // append обрабатывается сама.
  refreshLiveness() { this.reel.invalidateAll(); }

  // Содержимое сообщения сменилось (правка снаружи).
  changed(id) {
    const i = this._findIdx(id);
    if (i == null) return;
    const row = this.rowOfMsg(i);
    if (row < 0 || this.rows[row].kind === 'svc') return;
    this.reel.setWeight(row, weightOf(this.msgs[i]));
    // Вне окна — высота устарела, замера не будет: забыть. В окне — перемонтаж
    // со старым замером до нового (без кадра оценки, Л-40).
    this.reel.forgetRow(row);
    this.reel.invalidateRow(row);
  }

  // Стрим: хвост уже дописан в модель, здесь — дописать в DOM без пересборки.
  appendTail(id, tail) {
    const i = this._findIdx(id);
    if (i == null) return;
    const row = this.rowOfMsg(i);
    if (row < 0 || this.rows[row].kind !== 'msg') return;
    this.reel.setWeight(row, weightOf(this.msgs[i]));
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

  _reproject() {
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
      rows.push({kind: 'svc', key, from, count: i - from, title: b.title});
      if (this.expanded.has(key)) for (let k = from; k < i; k++) {
        rows.push({kind: 'msg', i: k, svc: b.service, grp: k === i - 1 ? 'last' : 'mid'});
      }
    }
    this.rows = rows;
  }

  _push() {
    this._reproject();
    this.reel.setCount(this.rows.length, this._rowItem);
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

  _renderRow(k, parent) {
    const r = this.rows[k], o = this.opts;
    if (r.kind === 'svc') {
      const h = ServiceGroupRow.lease();
      h.mount(parent, {
        id: r.key, count: r.count, expanded: this.expanded.has(r.key),
        label: o.svcLabel, labelOpen: o.svcLabelOpen,
        title: r.title,
        onToggle: () => this.toggleGroup(r.key),
      });
      return h;
    }
    const it = this.msgs[r.i];
    const own = this._isOwn(it);
    // Сторона — отдельно от «своё»: шапку прячет own, геометрию даёт side.
    const side = this._sideOf(own);
    // Л-31. Тон автора — строка CSS-цвета от хозяина (обычно var(--a-N) с корня ленты),
    // не разбирается. Зовётся при монтаже строки, не каждый кадр.
    const tone = o.toneOf ? (o.toneOf(it) || null) : null;
    if (r.kind === 'editor') {
      const h = EditorRow.lease();
      h.mount(parent, {
        msg: it, own, side, tone,
        draft: this.drafts.get(it.id) || null,
        onDraft: (id, chunks) => { this.drafts.set(id, chunks); },
        onCommit: (id, chunks) => this._finishEdit(id, chunks),
        onCancel: (id) => this._finishEdit(id, null),
      });
      return h;
    }
    const h = MessageRow.lease();
    h.mount(parent, {
      msg: it, own, side, tone,
      group: this._groupOfRow(k),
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
      // Правка включается наличием обработчика коммита: модель у приложения.
      onEdit: o.onEditCommit ? (id) => this.startEdit(id) : null,
      onReply: o.onReply || null,
      onForward: o.onForward || null,
      // Удаление: кнопка у deletable при наличии onDeleteCommit. Лента сама
      // ничего не удаляет — помечает «уходящим» и сообщает приложению.
      onDelete: o.onDeleteCommit ? this._onDelete : null,
      pending: this._pending.size > 0 && this._pending.has(it.id),
      onLink: o.onLink, onDownload: o.onDownload,
      onChunkOpen: o.onChunkOpen || null,
      onQuoteClick: o.onQuoteClick || ((qid) => this.navigate({msgId: qid})),
    });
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
  // Структурно: жители вставляются/снимаются applyInsert/applyRemove сразу
  // под плашкой — остальные строки окна не пересобираются, кэш высот цел
  // (раньше — invalidateAll: перемонтаж всего окна и сброс кэша на каждый
  // клик). Плашка обновляется на месте; её новую высоту (нижний зазор)
  // подхватит наблюдатель размеров.
  toggleGroup(key) {
    const r = this.reel, row = this.rowOfId(key);
    const open = !this.expanded.has(key);
    if (open) this.expanded.add(key); else this.expanded.delete(key);
    if (row < 0 || this.rows[row].kind !== 'svc') { this._push(); return; }
    const n = this.rows[row].count;
    const screenY = (row >= r.first && row <= r.last) ? r.offsets[row - r.first] - r.winY : null;
    this._reproject();
    if (open) r.applyInsert(row + 1, n); else r.applyRemove(row + 1, n);
    r.setCount(this.rows.length, this._rowItem);
    const h = r.mounted.get(row);
    if (h && h.opts) { h.opts.expanded = open; h.update(h.opts); }
    if (screenY != null) r.anchorAt(row, screenY);
    Ticker.request();
  }

  // Удержать строку с этим id на её экранной Y через перепроекцию.
  _keepInPlace(id, mutate) {
    const r = this.reel;
    const before = this.rowOfId(id);
    const screenY = (before >= r.first && before <= r.last) ? r.offsets[before - r.first] - r.winY : null;
    mutate();
    this._push();
    const after = this.rowOfId(id);
    if (after >= 0 && screenY != null) r.anchorAt(after, screenY);
    r.invalidateAll();
  }

  // ── Правка ──────────────────────────────────────────────────
  // Черновик живёт здесь, а не в строке: строку в правке можно отдать в пул.
  startEdit(id) {
    if (this.editId === id) return;
    this.reel.pauseStick = true;
    this._keepInPlace(id, () => { this.editId = id; });
  }

  _finishEdit(id, chunks) {
    if (this.editId !== id) return;
    this._keepInPlace(id, () => {
      if (chunks && this.opts.onEditCommit) this.opts.onEditCommit(id, chunks);
      this.drafts.delete(id);
      this.editId = null;
    });
    this.reel.pauseStick = false;
  }

  get editing() { return this.editId != null; }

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
    if (r0 >= 0 && this.rows[r0].kind === 'svc') { this.expanded.add(this.rows[r0].key); this.reel.forgetHeights(); this._push(); }
    if (t.fold != null && t.chunkId) ChunkState.set(t.chunkId + '#' + t.fold, 'fold', true);
    const row = this.rowOfMsg(i);
    if (row < 0) return false;
    const r = this.reel;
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
  // {ids, mean, stick, frac, expanded, editId, draft}
  captureView() {
    const r = this.reel, vh = r._vh || 0;
    const ids = [];
    let sum = 0;
    for (let k = 0; k <= r.last - r.first; k++) {
      const top = r.offsets[k] - r.winY, h = r.heights[k] || 0;
      if (top + h <= 0 || top >= vh) continue;
      const id = this.rowIdOf(r.first + k);
      if (id == null) continue;
      ids.push(id);
      sum += top + h / 2;
    }
    return {
      ids,
      mean: ids.length ? +(sum / ids.length).toFixed(1) : 0,
      stick: !!r.stick,
      frac: +r.fraction().toFixed(5),
      expanded: Array.from(this.expanded),
      editId: this.editId,
      draft: this.editId != null ? (this.drafts.get(this.editId) || null) : null,
    };
  }

  restoreView(s) {
    if (!s) return;
    if (s.expanded) this.expanded = new Set(s.expanded);
    if (s.editId != null && this._findIdx(s.editId) != null) {
      this.editId = s.editId;
      if (s.draft) this.drafts.set(s.editId, s.draft);
      this.reel.pauseStick = true;
    }
    this._push();
    this.reel.invalidateAll();
    if (s.stick && this.editId == null) { this._restore = null; this.reel.scrollToEnd(); return; }
    const ids = (s.ids || []).filter(id => this.rowOfId(id) >= 0);
    if (!ids.length) {
      // Ничего из прочитанного не уцелело (сжатие контекста) — по доле тумба.
      this._restore = null;
      this.reel.stick = false;
      this.reel.scrollToFraction(s.frac || 0);
      return;
    }
    // Шаг 1: якорь на первую уцелевшую строку примерно на нужной высоте —
    // чтобы окно собралось вокруг прочитанного. Шаг 2 — в relax, по факту.
    this.reel.stick = false;
    this.reel.anchorAt(this.rowOfId(ids[0]), s.mean);
    this._restore = {ids, mean: s.mean, tries: 0};
  }

  // Шаг 2: окно измерено — считаем среднюю тех же строк и доматываем.
  _stepRestore() {
    const st = this._restore, r = this.reel;
    if (!st) return;
    if (++st.tries > RESTORE_TRIES) { this._restore = null; return; }
    if (!r._measuredWin) { Ticker.request(); return; }
    let sum = 0, n = 0;
    for (const id of st.ids) {
      const row = this.rowOfId(id);
      if (row < r.first || row > r.last) continue;
      const k = row - r.first;
      sum += r.offsets[k] - r.winY + (r.heights[k] || 0) / 2;
      n++;
    }
    if (!n) { Ticker.request(); return; }
    const delta = sum / n - st.mean;
    if (Math.abs(delta) < 0.5) { this._restore = null; return; }
    r.scrollBy(delta);
    Ticker.request();
  }

  // ── Договор жизненного цикла ────────────────────────────────
  onShow(key, ctx) {
    this.viewKey = key;
    this._hidden = false;
    const lod = ctx && ctx.lod != null ? ctx.lod | 0 : this.lod;
    this._setLod(lod);
    if (ctx && ctx.state) this.restoreView(ctx.state);
  }

  onHide() {
    const s = this.captureView();
    this._hidden = true;
    this._restore = null;
    this.reel.setSuspended(true);   // жители — в пул, позиция — в модели
    return s;
  }

  onLODChanged(lod) { this._setLod(lod | 0); }

  _setLod(lod) {
    const was = this.lod;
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
  // Тумб отображает ДОЛЮ по весам. Разрывы доли (переякоривание, вставка
  // выше якоря) идут в канал ошибки и стекают пружиной: демпфируем ОШИБКУ,
  // а не движение — иначе тумб отставал бы от контента на флике.
  _buildScrollbar() {
    this._damp = new IdSpringBank({k: 0.25, eps: 0.0002});
    this._damp.ensure('e', 0);
    this._prevAnchor = 0;
    this._dragging = false;
    const sb = this._sb = Scrollbar.lease();
    sb.mount(this.node, {
      total: SB_SPAN, viewport: SB_SPAN, value: 0,
      claimPointer: (e) => this.reel.claims('pointer', e),
      onInput: (v) => {
        const span = Math.max(1, SB_SPAN - sb.opts.viewport);
        this._dragging = true;
        this._restore = null;
        this._damp.setImmediate('e', 0);
        this.reel.scrollToFraction(v / span);
        this._prevAnchor = this.reel.anchor;
        this.displayFraction = this.reel.fraction();
      },
    });
    this._onWheel = () => { this._dragging = false; this._restore = null; };
    this.node.addEventListener('wheel', this._onWheel, {passive: true});
  }

  _relax() {
    if (this._hidden) return;      // скрытая лента не тикает вовсе
    if (this._restore) this._stepRestore();
    const r = this.reel;
    const glideActive = r.tickGlide();
    const exact = r.fraction();
    // В точном режиме разрывов доли нет (пиксели), демпфер не нужен: тумб
    // идёт ровно в такт колесу. Переход между режимами — смена набора или
    // первая сборка окна: тумб встаёт на место сразу (иначе на старте он
    // приезжал бы сверху), остаток ошибки сбрасывается.
    const ex = r.isExact();
    if (ex !== this._prevExact) {
      this._damp.setImmediate('e', 0);
      this._prevExact = ex;
    } else if (r.anchor !== this._prevAnchor && !this._dragging && !ex) {
      this._damp.setImmediate('e', this.displayFraction - exact);
      this._damp.setTarget('e', 0);
    }
    this._prevAnchor = r.anchor;
    const active = this._damp.tick();
    let f = exact + this._damp.current('e');
    if (f < 0) f = 0; else if (f > 1) f = 1;
    this.displayFraction = f;
    let vp;
    if (r.isExact()) {
      // Точный режим: тумб = видимое / всё, по пикселям. Скроллбар прячется,
      // только если прокручивать действительно нечего.
      const tot = r.pxTotal();
      vp = tot > r._vh + 0.5 ? Math.max(24, SB_SPAN * r._vh / tot) : SB_SPAN;
    } else {
      // Оценка по весам. Окно — НЕ видимое (в нём запас сверху и снизу),
      // но и не весь список (иначе был бы точный режим) — тумб не схлопнется
      // в «всё видно».
      const before = r.first > 0 && r.wtotal ? bitPrefix(r.wtree, r.first - 1) : 0;
      const winW = Math.max(1, (r.last >= 0 ? bitPrefix(r.wtree, r.last) : 0) - before);
      vp = r.wtotal > 0 ? Math.min(SB_SPAN * 0.95, Math.max(24, SB_SPAN * winW / r.wtotal)) : SB_SPAN;
    }
    this._sb.update({total: SB_SPAN, viewport: vp, value: f * Math.max(1, SB_SPAN - vp)});
    if (active || glideActive) Ticker.request();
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
      dampErr: +this._damp.current('e').toFixed(4), dragging: this._dragging,
      wtotal: r.wtotal, zeroHeightsInWin: Array.from(r.heights.slice(0, r.last - r.first + 1)).filter(h => !h).length,
      sb: sb ? {total: sb.total, viewport: +sb.viewport.toFixed(1), value: +sb.value.toFixed(1)} : null,
      trackH, sbStyle: this._sb ? {top: this._sb.node.style.top, bottom: this._sb.node.style.bottom} : null,
    };
    const v = [];
    if (s.hidden || s.suspended) v.push('лента спит (hide/LOD 0) — тумб не обновляется');
    if (Math.abs(s.hostVh - hostH) > 1) v.push('кэш высоты хоста устарел: ' + s.hostVh + ' ≠ ' + hostH + ' — хост сменил высоту без ресайза, который видит наблюдатель');
    if (s.last < s.count - 1 && s.winY >= maxY - 0.5) v.push('упор в низ окна, но окно не дошло до последней строки (' + s.last + ' < ' + (s.count - 1) + ')');
    if (s.zeroHeightsInWin) v.push(s.zeroHeightsInWin + ' строк окна без замеренной высоты');
    if (Math.abs(s.dampErr) > 0.01) v.push('ошибка демпфера не стекает: ' + s.dampErr + ' (тикер стоит?)');
    if (s.last >= s.count - 1 && s.winY >= maxY - 0.5 && s.exact !== 1) v.push('у конца, а доля не 1');
    if (sb && Math.abs(sb.value / Math.max(1, sb.total - sb.viewport) - s.display) > 0.01) v.push('скроллбару передано не то, что посчитано — его update зовёт кто-то ещё');
    s.verdict = v.length ? v : ['геометрия ленты согласована — смотреть, кто двигает/растягивает тумб снаружи'];
    return s;
  }

  destroy() {
    if (this._offRelax) { this._offRelax(); this._offRelax = null; }
    if (this._offTexts) { this._offTexts(); this._offTexts = null; }
    if (this._ro) { this._ro.disconnect(); this._ro = null; }
    if (this._txtRO) { this._txtRO.disconnect(); this._txtRO = null; }
    if (this._offBars) { this._offBars(); this._offBars = null; }
    this.node.removeEventListener('pointerdown', this._onDown, true);
    if (this._drag) { this._drag.destroy(); this._drag = null; }
    this.node.removeEventListener('wheel', this._onWheel);
    if (this._sb) { Scrollbar.release(this._sb); this._sb = null; }
    this.reel.destroy();
    if (this.node.parentNode) this.node.parentNode.removeChild(this.node);
  }
}
