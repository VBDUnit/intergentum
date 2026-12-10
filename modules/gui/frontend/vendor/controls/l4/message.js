// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// MessageRow — строка ленты: пузырь с шапкой и слотами чанков (M3 шаг 2).
//
// Не самостоятелен — деталь Feed, но на стенде показывается отдельно.
//
// Три независимые оси:
//   own    — своё/чужое (предикат ленты). Своему шапка с именем не пишется.
//   side   — 'start' | 'end': где стоит пузырь (отступ, прижатие, сторона
//            появления). Лента выводит её из own и своей опции ownSide;
//            без side — по-старому: своё в end, чужое в start.
//   nature — природа автора (agent|tool). Даёт пигмент и форму.
// Подпись автора всегда настоящая — какая именно активность отправила.
// Деление на user/agent живёт у модуля инференса при трансляции и у нас
// при вычислении отступа; в модели его нет.
//
// group: 'top' | 'mid' — первый в группе одного автора или продолжение.
// Грязность строки включает СМЕНУ ВЕРХНЕГО СОСЕДА: вставка между двумя
// сообщениями одного автора меняет group у нижнего (у него появляется
// или исчезает шапка). Пересчёт группы — забота клиента, у него модель.
//
// Чанки: шаг 2 знает текст и картинку напрямую. Диспатч по реестру
// комплексов — шаг 4; сигнатура слота уже та, что будет у ChunkHost.

import {Pool}   from '../l1/pool.js';
import {ChunkHost, ChunkRegistry} from './chunk_host.js';
import {Composer} from './composer.js';
import {Spinner}  from './spinner.js';
import {Texts, liveSet, labelOf} from '../l1/texts.js';

// Живые экземпляры каждого вида строки — для смены языка на лету (l1/texts.js).
const liveRows = liveSet(), liveEditors = liveSet(), liveSvc = liveSet();

const sideOf = (o) => (o.side === 'start' || o.side === 'end') ? o.side : (o.own ? 'end' : 'start');

// Л-31. Тон автора: строка CSS-цвета от хозяина — в --msg-tone как есть
// (может быть var(--a-17) — перекраска записью одной переменной на корне
// ленты, строки не трогаются). Пишем только при смене — без лишних стилей.
function setTone(node, tone) {
  const t = tone ? String(tone) : '';
  if (node._tone === t) return;
  node._tone = t;
  if (t) { node.style.setProperty('--msg-tone', t); node.dataset.toned = ''; }
  else { node.style.removeProperty('--msg-tone'); delete node.dataset.toned; }
}

// Подсказка кнопки-глифа: title для мыши, aria-label для чтения с экрана
// (иначе читается сам глиф «✎»). Пишем только при отличии.
function setTip(btn, s) {
  if (btn.title !== s) btn.title = s;
  if (btn.getAttribute('aria-label') !== s) btn.setAttribute('aria-label', s);
}

// Ближайший предок с data-lod. Именно БЛИЖАЙШИЙ: closest идёт снизу вверх,
// так что вложенный контейнер перекрывает внешний — то, чего не умеет
// CSS-селектор «потомка».
function inheritedLod(el) {
  const p = el && el.parentNode;
  const a = p && p.closest ? p.closest('[data-lod]') : null;
  const v = a ? +a.dataset.lod : 2;
  return (v === 0 || v === 1) ? v : 2;
}

// ── Подтверждение удаления (Л-43) ────────────────────────────────
// Одна полоса «Удалить? Да / Нет» на весь документ: создаётся при первом
// нажатии ⌫ и переезжает в подвал нажатой строки (на место кнопок — та же
// высота, подвал не прыгает). Отмена — «Нет», Esc, уход мыши с пузыря,
// нажатие мимо, уход строки в пул. Слушатели document — только пока полоса
// стоит. Без модалки: окно многоагентное, блокировать его нельзя.
const DelConfirm = {
  node: null, yes: null, no: null, label: null,
  row: null, foot: null, acts: null, fire: null, bubble: null,
  _build() {
    const n = document.createElement('div');
    n.className = 'ctrl-msg__confirm';
    n.setAttribute('role', 'group');
    const l = document.createElement('span');
    l.className = 'ctrl-msg__confirm-q';
    const y = document.createElement('button');
    y.type = 'button'; y.className = 'ctrl-msg__confirm-btn'; y.dataset.yes = '';
    const no = document.createElement('button');
    no.type = 'button'; no.className = 'ctrl-msg__confirm-btn';
    n.append(l, y, no);
    y.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); const f = this.fire; this.drop(); if (f) f(); });
    no.addEventListener('click', (e) => { e.preventDefault(); e.stopPropagation(); this.drop(); });
    this.node = n; this.yes = y; this.no = no; this.label = l;
    this._onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); this.drop(); } };
    this._onDown = (e) => { if (!this.node.contains(e.target)) this.drop(); };
    this._onLeave = () => this.drop();
    Texts.onChange(() => this._paint());
  },
  _paint() {
    if (!this.node) return;
    this.label.textContent = Texts.t('message.deleteConfirm');
    this.yes.textContent = Texts.t('message.deleteYes');
    this.no.textContent = Texts.t('message.deleteNo');
  },
  arm(row, foot, acts, fire) {
    if (!this.node) this._build();
    this.drop();
    this._paint();
    this.row = row; this.foot = foot; this.acts = acts; this.fire = fire;
    this.bubble = row.bubble;
    row.node.dataset.confirm = '';
    foot.insertBefore(this.node, acts);
    document.addEventListener('keydown', this._onKey, true);
    document.addEventListener('pointerdown', this._onDown, true);
    this.bubble.addEventListener('mouseleave', this._onLeave);
    this.no.focus({preventScroll: true});
  },
  drop() {
    if (!this.row) return;
    delete this.row.node.dataset.confirm;
    document.removeEventListener('keydown', this._onKey, true);
    document.removeEventListener('pointerdown', this._onDown, true);
    this.bubble.removeEventListener('mouseleave', this._onLeave);
    if (this.node.parentNode) this.node.parentNode.removeChild(this.node);
    this.row = this.foot = this.acts = this.fire = this.bubble = null;
  },
  dropFor(row) { if (this.row === row) this.drop(); },
};

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-msg';
  const bubble = document.createElement('div');
  bubble.className = 'ctrl-msg__bubble';
  const hdr = document.createElement('div');
  hdr.className = 'ctrl-msg__hdr';
  const who = document.createElement('span');
  who.className = 'ctrl-msg__who';
  const time = document.createElement('span');
  time.className = 'ctrl-msg__time';
  hdr.append(who, time);
  const body = document.createElement('div');
  body.className = 'ctrl-msg__body';
  // Карандашик правки. Лежит в разметке всегда, прячется каскадом —
  // создавать его по наведению незачем: смонтированных строк десятки.
  // Право на правку — флаг editable на сообщении: универсальный способ
  // запретить стрим, вызов тула, пустой слот под ответ и прочее —
  // без предикатов и без знания про роли и права.
  const pen = document.createElement('button');
  pen.className = 'ctrl-msg__pen';
  pen.type = 'button';
  pen.textContent = '✎';
  // Действия над сообщением — по тому же правилу, что карандаш: в разметке
  // всегда, видны по наведению, включаются КЛИЕНТОМ через onReply/onForward.
  // Либа не решает, можно ли отвечать и куда пересылать — только сообщает
  // о нажатии.
  const acts = document.createElement('div');
  acts.className = 'ctrl-msg__ops';
  const reply = document.createElement('button');
  reply.className = 'ctrl-msg__op';
  reply.type = 'button';
  reply.textContent = '↰';
  const fwd = document.createElement('button');
  fwd.className = 'ctrl-msg__op';
  fwd.type = 'button';
  fwd.textContent = '↱';
  // Удаление (Л-43): флаг deletable на сообщении + onDelete от ленты.
  // Подтверждение — ОДНА полоса на документ (DelConfirm ниже), приезжает в
  // подвал нажатой строки; у строки своих узлов под неё нет.
  const del = document.createElement('button');
  del.className = 'ctrl-msg__op';
  del.type = 'button';
  del.dataset.op = 'del';
  del.textContent = '⌫';
  acts.append(reply, fwd, del);
  // Цитата над телом: на кого отвечаем. Клик — переход к оригиналу
  // (навигация уже есть — та же, что у поиска).
  const quote = document.createElement('div');
  quote.className = 'ctrl-msg__quote';
  quote.setAttribute('role', 'button');
  quote.tabIndex = 0;
  const qWho = document.createElement('span');
  qWho.className = 'ctrl-msg__quote-who';
  const qText = document.createElement('span');
  qText.className = 'ctrl-msg__quote-text';
  quote.append(qWho, qText);
  // Отметка пересылки: НАД цитатой и телом, как в мессенджерах:
  // сначала «от кого пришло», потом содержимое.
  const fwdMark = document.createElement('div');
  fwdMark.className = 'ctrl-msg__fwd';
  // Подвал: произвольный бледный текст, выровненный по ПРОТИВОПОЛОЖНОМУ
  // краю блоба (text-align: end — справа при LTR, слева при RTL, без JS).
  // Либа не знает ни про календарь, ни про локаль: текст даёт клиент.
  const cap = document.createElement('div');
  cap.className = 'ctrl-msg__cap';
  const foot = document.createElement('div');
  foot.className = 'ctrl-msg__foot';
  // Кнопки ПЕРЕД временем: иначе их появление по наведению отодвигало бы
  // время влево. Ряд прижат к правому краю, поэтому растут они в свободное
  // место слева, а время стоит.
  foot.append(acts, cap);
  bubble.append(fwdMark, hdr, quote, body, foot, pen);
  node.appendChild(bubble);

  let onEdit = null, onDelete = null;
  let onReply = null, onForward = null, onQuote = null;
  const fireDel = (e) => {
    e.preventDefault(); e.stopPropagation();
    if (onDelete) DelConfirm.arm(ctrl, foot, acts, onDelete);
  };
  const fireReply = (e) => { e.preventDefault(); e.stopPropagation(); if (onReply) onReply(); };
  const fireFwd   = (e) => { e.preventDefault(); e.stopPropagation(); if (onForward) onForward(); };
  const fireQuote = (e) => { e.preventDefault(); e.stopPropagation(); if (onQuote) onQuote(); };
  const quoteKey  = (e) => { if (e.key === 'Enter' || e.key === ' ') fireQuote(e); };
  const fireEdit = (e) => {
    e.preventDefault();
    e.stopPropagation();
    if (onEdit) onEdit();
  };

  // Живые чанк-слоты этой строки. Возвращаются в свои пулы при release.
  const slots = [];

  // ── Тексты либы в строке ──
  // Явная подпись (опция строки, у ленты — опция ленты) главнее словаря;
  // подпись ожидания из МОДЕЛИ сообщения главнее обеих — её дала система.
  const paintOps = () => {
    setTip(pen, Texts.t('message.edit'));
    setTip(reply, Texts.t('message.reply'));
    setTip(fwd, Texts.t('message.forward'));
    setTip(del, Texts.t('message.delete'));
  };
  const paintFwd = (m, o) => {
    const fw = m.forwardedFrom;
    if (fw) {
      node.dataset.forwarded = '';
      fwdMark.textContent = labelOf(o.forwardedLabel, 'message.forwardedFrom', {name: String(fw)}, 'name');
    } else {
      delete node.dataset.forwarded;
      fwdMark.textContent = '';
    }
  };
  const waitText = (m, o) => m.waitLabel || labelOf(o.waitLabel, 'message.waiting');
  const paintCap = (c) => {
    const s = c == null ? '' : String(c);
    if (cap.textContent !== s) cap.textContent = s;
    if (s) delete cap.dataset.empty; else cap.dataset.empty = '';
  };

  const ctrl = {
    node, bubble, hdr, who, time, body, cap, slots, kind: 'msg',

    // Закладка переживает возврат строки в пул и хранит идентификатор чанка с ориентиром его контрола.
    revealFold(id, key) {
      const slot = slots.find(s => s.kind === 'host' && s.ctrl.opts.chunk.id === id);
      slot?.ctrl.inner?.revealFold?.(key);
    },

    capturePoint(localY, target) {
      const row = node.getBoundingClientRect();
      const scale = row.height / node.offsetHeight;
      if (!(scale > 0) || !Number.isFinite(scale)) return null;
      const y = row.top + localY * scale;
      for (const {kind, ctrl} of slots) {
        if (kind !== 'host') continue;
        const root = ctrl.node, bounds = root.getBoundingClientRect();
        if (target ? !root.contains(target) : y < bounds.top || y >= bounds.bottom) continue;
        const chunk = ctrl.opts.chunk;
        const point = {id: chunk.id, type: chunk.type, top: (bounds.top - row.top) / scale};
        const inner = ctrl.inner;
        point.detail = inner?.readingPoint?.(y, target);
        const top = point.detail && inner.readingTop(point.detail);
        if (Number.isFinite(top)) point.top = (top - row.top) / scale;
        return point;
      }
      return null;
    },

    pointOffset(point) {
      const slot = slots.find(s => s.kind === 'host' && s.ctrl.opts.chunk.id === point.id &&
        s.ctrl.opts.chunk.type === point.type);
      if (!slot) return null;
      const root = slot.ctrl.node;
      const top = point.detail ? slot.ctrl.inner?.readingTop?.(point.detail) : root.getBoundingClientRect().top;
      if (!Number.isFinite(top)) return null;
      const row = node.getBoundingClientRect();
      return row.height ? (top - row.top) * node.offsetHeight / row.height : null;
    },

    mount(host, opts) {
      host.appendChild(node);
      liveRows.add(this);
      pen.addEventListener('click', fireEdit);
      reply.addEventListener('click', fireReply);
      fwd.addEventListener('click', fireFwd);
      del.addEventListener('click', fireDel);
      quote.addEventListener('click', fireQuote);
      quote.addEventListener('keydown', quoteKey);
      this.update(opts);
    },

    update(opts) {
      const o = opts || {};
      const m = o.msg || {};
      this.opts = o;
      node.dataset.msgid = m.id != null ? m.id : '';
      node.dataset.nature = m.nature || 'agent';
      // LOD сообщения — на самом узле, чтобы CSS природы мог от него зависеть
      // (агентский пузырь на LOD 1 скругляется сильнее). Явный атрибут, а не
      // селектор по предку: правило «потомка» в CSS значит «есть такой предок
      // ГДЕ УГОДНО выше», а не ближайший, и вложенные LOD спорили бы.
      // LOD: явный из опций, иначе — от БЛИЖАЙШЕГО предка с data-lod. Граф
      // ставит LOD на контейнер ноды и не обязан знать, что внутри лента:
      // контролы на JS обязаны брать его сами, иначе лента в ноде LOD 1
      // оставалась бы в LOD 2 (ровно так и было: текст гас каскадом CSS, а
      // радиус природы и цитата — нет). Узел уже в DOM, closest работает.
      o.lodEff = (o.lod != null) ? o.lod : inheritedLod(node);
      node.dataset.lodView = String(o.lodEff);
      node.dataset.group = o.group === 'mid' ? 'mid' : 'top';
      if (o.own) node.dataset.own = ''; else delete node.dataset.own;
      node.dataset.side = sideOf(o);
      setTone(node, o.tone);
      // Служебная строка (развёрнутая из группы) — тише разговора.
      if (o.service) node.dataset.service = ''; else delete node.dataset.service;
      // Л-39. Житель развёрнутой группы со своим заголовком: 'mid' | 'last' —
      // строка рисует свой кусок общего контейнера (плашка — его шапка).
      // Запись в DOM — только при смене (строки из пула монтируются часто).
      const ig = o.inGroup || undefined;
      if (node.dataset.ingroup !== ig) { if (ig) node.dataset.ingroup = ig; else delete node.dataset.ingroup; }
      // Анимация появления — ТОЛЬКО opacity и translateY, высота сразу
      // настоящая. Анимировать высоту нельзя: Reel читает её из DOM в
      // measure-фазе, то есть растущая высота = пересборка границ окна
      // каждый кадр анимации. Здесь же layout не трогается вовсе.
      // Признак снимает клиент после первого показа: иначе строка будет
      // проигрывать анимацию на каждом возврате в окно при прокрутке.
      if (o.fresh) node.dataset.fresh = ''; else delete node.dataset.fresh;
      // Карандашик только там, где разрешено МОДЕЛЬЮ.
      if (m.editable && o.onEdit) node.dataset.editable = '';
      else delete node.dataset.editable;
      onEdit = (m.editable && o.onEdit) ? () => o.onEdit(m.id) : null;
      // Ответ и пересылка: кнопка видна, только если клиент дал обработчик.
      // Каждая независима: отвечать можно там, где пересылать нельзя, и наоборот.
      if (o.onReply)   node.dataset.canReply = '';   else delete node.dataset.canReply;
      if (o.onForward) node.dataset.canForward = ''; else delete node.dataset.canForward;
      onReply   = o.onReply   ? () => o.onReply(m.id)   : null;
      onForward = o.onForward ? () => o.onForward(m.id) : null;
      // Удаление: флаг модели И обработчик ленты. «Уходящее» (ждёт бекенда) —
      // приглушено, кнопки действий не нужны.
      const canDel = !!(m.deletable && o.onDelete);
      if (canDel) node.dataset.canDelete = ''; else delete node.dataset.canDelete;
      onDelete = canDel ? () => o.onDelete(m.id) : null;
      if (o.pending) node.dataset.pending = ''; else delete node.dataset.pending;
      if (!canDel || o.pending) DelConfirm.dropFor(ctrl);
      // Цитата и отметка пересылки — из МОДЕЛИ сообщения, готовым текстом.
      // Либа НЕ ходит за оригиналом сама: его может не быть в ленте вовсе
      // (сжатие контекста его вымело), а цитата обязана показываться всё равно.
      const q = m.replyTo;
      if (q) {
        node.dataset.reply = '';
        qWho.textContent = q.name || '';
        qText.textContent = q.text || '';
        // На клик реагируем только когда клиент готов туда отвести: оригинал
        // мог не дожить, и мёртвая кнопка хуже отсутствующей.
        onQuote = (o.onQuoteClick && q.id != null) ? () => o.onQuoteClick(q.id, m.id) : null;
        if (onQuote) quote.dataset.live = ''; else delete quote.dataset.live;
      } else {
        delete node.dataset.reply;
        qWho.textContent = '';
        qText.textContent = '';
        onQuote = null;
      }
      paintOps();
      paintFwd(m, o);
      who.textContent = m.name || '';
      time.textContent = m.time || '';
      // Подпись — готовая строка от клиента (он вычисляет её лямбдой
      // на каждом монтировании, так что «сегодня → вчера» освежается само;
      // на лету — setTexts от ленты).
      paintCap(o.caption);
      this._fillBody(m, o);
    },

    // Смена языка: только тексты либы, слоты чанков НЕ трогаются — внутри
    // могут жить песочницы, их пересборка = перезагрузка просмотрщика.
    _relabel() {
      const o = this.opts;
      if (!o) return;
      const m = o.msg || {};
      paintOps();
      paintFwd(m, o);
      const w = waitText(m, o);
      for (const s of slots) if (s.kind === 'spin') s.ctrl.update({label: w});
    },

    // Сторона без пересборки (лента зовёт при смене ownSide).
    setSide(s) { if (this.opts) this.opts.side = s; node.dataset.side = sideOf({side: s, own: this.opts && this.opts.own}); },

    // Текстовые опции строки без пересборки (лента зовёт при смене языка
    // и при update своих текстовых опций): {forwardedLabel, waitLabel, caption}.
    setTexts(p) {
      const o = this.opts;
      if (!o || !p) return;
      if ('forwardedLabel' in p) o.forwardedLabel = p.forwardedLabel;
      if ('waitLabel' in p) o.waitLabel = p.waitLabel;
      if ('caption' in p) { o.caption = p.caption; paintCap(p.caption); }
      this._relabel();
    },

    // Смена LOD ленты (Л-19): строка не пересобирается. Вид по LOD — атрибуты
    // и CSS; телам чанков, которым LOD нужен в JS (картинка, песочница,
    // крутилка), — сообщить. Явный lod в опциях строки — главнее ленты.
    setLod(lod) {
      const o = this.opts;
      if (!o || o.lod != null || o.lodEff === lod) return;
      o.lodEff = lod;
      node.dataset.lodView = String(lod);
      for (const s of slots) {
        if (s.kind === 'spin') s.ctrl.update({lod});
        else if (s.kind === 'host' && s.ctrl.setLod) s.ctrl.setLod(lod);
      }
    },

    // Ширина пузыря сменилась (ресайз ленты): слотам — без пересборки.
    setWidth(w) {
      const o = this.opts;
      if (!o || o.bubbleW === w) return;
      o.bubbleW = w;
      for (const s of slots) if (s.kind === 'host' && s.ctrl.setWidth) s.ctrl.setWidth(w);
    },

    _fillBody(m, o) {
      const chunks = m.chunks;
      const keep = o.reconcile && chunks?.length && slots.every(s => s.kind === 'host');
      const previous = keep ? slots.splice(0) : [];
      if (!keep) this._releaseSlots();
      if (!chunks || chunks.length === 0) {
        // 0 чанков — валидный элемент (слот ответа тула, канон ядра).
        // Индикация живости — единой крутилкой, а не своим текстом: правишь
        // вид ожидания в одном месте — меняется везде.
        //
        // Свой ряд вместо прямого монтирования в body: body — flex-колонка,
        // и крутилка с непереносимой подписью в ней вылезала за край пузыря,
        // а подвал со временем наезжал на текст.
        const wait = document.createElement('div');
        wait.className = 'ctrl-msg__wait';
        body.appendChild(wait);
        const sp = Spinner.lease();
        sp.mount(wait, {
          value: m.progress == null ? null : m.progress,
          label: waitText(m, o),
          lod: o.lodEff,
        });
        slots.push({kind: 'spin', ctrl: sp, node: wait});
        return;
      }
      // Диспатч через реестр: строка НЕ знает ни одного типа чанка.
      // В том и был смысл: модуль системы регистрирует свой комплекс
      // снаружи, а фронтенд про 3D и видео не знает ничего.
      for (const ch of chunks) {
        const index = previous.findIndex(({ ctrl }) => ctrl.opts.chunk.id === ch.id && ctrl.opts.chunk.type === ch.type);
        const old = index === -1 ? null : previous.splice(index, 1)[0].ctrl;
        const h = old || ChunkHost.lease();
        // Живость — снаружи (предикат приложения), механика — здесь и ниже.
        const cs = o.chunkState ? (o.chunkState(ch) || null) : null;
        const options = {
          chunk: ch,
          frozen: !!(cs && cs.live === false),
          value: cs ? cs.value : undefined,
          onValue: o.onChunkValue && ch.id ? (v) => o.onChunkValue(m.id, ch.id, v) : null,
          lod: o.lodEff,
          // Измерителю нужна ширина ПУЗЫРЯ, не ленты: для картинки она
          // задана максимумом, а не контентом — иначе вышел бы цикл
          // «ширина ← контент → высота».
          width: o.bubbleW || 0,
          stream: o.stream,
          // Ключ состояния чанка внутри своей ленты: одна активность в ноде
          // и во вкладке — два разных ракурса одной 3D-модели.
          stateKey: o.viewKey && ch.id ? o.viewKey + '/' + ch.id : undefined,
          onLink: o.onLink,
          onDownload: o.onDownload,
          // Л-16: открыть крупно — только у нетекстовых, решает слот.
          onOpen: o.onChunkOpen && ch.type !== 'text' ? () => o.onChunkOpen(m.id, ch.id, ch) : null,
          hl: o.hl || null,
          clickToLoadBytes: o.clickToLoadBytes,
        };
        if (old) h.update(options);
        else h.mount(body, options);
        slots.push({kind: 'host', ctrl: h});
      }
      for (const { ctrl } of previous) ChunkHost.release(ctrl);
      if (keep) {
        let next = null;
        for (let i = slots.length - 1; i >= 0; i--) {
          const element = slots[i].ctrl.node;
          if (element.nextSibling !== next && body.moveBefore) body.moveBefore(element, next);
          element.style.order = body.moveBefore ? '' : String(i);
          next = element;
        }
      }
    },

    _releaseSlots() {
      for (const s of slots) {
        if (s.kind === 'host') ChunkHost.release(s.ctrl);
        else if (s.kind === 'spin') Spinner.release(s.ctrl);
        else if (s.node && s.node.parentNode) s.node.parentNode.removeChild(s.node);
      }
      slots.length = 0;
    },

    // Стрим: дописать хвост в последний слот, умеющий дописывать.
    // Адресуем слот, а не ссылку на чанк: идентичность чанков во время
    // стрима нестабильна (канон модуля инференса).
    appendTail(tail) {
      for (let i = slots.length - 1; i >= 0; i--) {
        const s = slots[i];
        if (s.kind !== 'host') continue;
        const body = s.ctrl.inner || null;
        if (body && typeof body.appendText === 'function') { body.appendText(tail); return true; }
      }
      return false;
    },

    unmount() {
      liveRows.delete(this);
      this._releaseSlots();
      pen.removeEventListener('click', fireEdit);
      reply.removeEventListener('click', fireReply);
      fwd.removeEventListener('click', fireFwd);
      del.removeEventListener('click', fireDel);
      DelConfirm.dropFor(ctrl);
      quote.removeEventListener('click', fireQuote);
      quote.removeEventListener('keydown', quoteKey);
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      this.opts = null;
      onEdit = null; onDelete = null;
      onReply = null; onForward = null; onQuote = null;
      qWho.textContent = ''; qText.textContent = ''; fwdMark.textContent = '';
      delete quote.dataset.live;
      node.removeAttribute('style');
      node._tone = '';
      for (const k of Object.keys(node.dataset)) delete node.dataset[k];
      who.textContent = '';
      time.textContent = '';
      cap.textContent = '';
      delete cap.dataset.empty;
      body.textContent = '';
    },
  };
  return ctrl;
}

Pool.define('msg-row', factory);

// EditorRow — строка в режиме правки (letter_feed_design §19).
//
// Правка — ДРУГОЙ ВИД СТРОКИ, а не состояние пузыря: иначе MessageRow
// пришлось бы знать про композер, и два контрола склеились бы. В проекции
// уже есть msg и svc — здесь третий вид.
//
// Пин не нужен: состояние правки живёт в модели приложения, поэтому
// строка спокойно едет в пул, отдав черновик через onDraft, и восстанав-
// ливается из него при возврате в окно. Теряются только каретка и фокус —
// строка всё равно была за краем экрана. Молча коммитить при уезде нельзя:
// это незаметная правка истории.
function editorFactory() {
  const node = document.createElement('div');
  node.className = 'ctrl-msg ctrl-msg--edit';
  const bubble = document.createElement('div');
  bubble.className = 'ctrl-msg__bubble';
  const hdr = document.createElement('div');
  hdr.className = 'ctrl-msg__hdr';
  const who = document.createElement('span');
  who.className = 'ctrl-msg__who';
  hdr.appendChild(who);
  const body = document.createElement('div');
  body.className = 'ctrl-msg__body';
  // Подвал со временем в правке скрыт; на его месте действия.
  const acts = document.createElement('div');
  acts.className = 'ctrl-msg__acts';
  const ok = document.createElement('button');
  ok.className = 'ctrl-msg__act';
  ok.type = 'button';
  ok.dataset.primary = '';
  const no = document.createElement('button');
  no.className = 'ctrl-msg__act';
  no.type = 'button';
  acts.append(no, ok);
  const paintActs = () => {
    ok.textContent = Texts.t('editor.commit');
    no.textContent = Texts.t('editor.cancel');
  };
  bubble.append(hdr, body, acts);
  node.appendChild(bubble);

  let comp = null, o = null;

  const commit = () => { if (o && o.onCommit) o.onCommit(o.msg.id, comp ? comp.getChunks() : []); };
  const cancel = () => { if (o && o.onCancel) o.onCancel(o.msg.id); };
  const onOk = (e) => { e.preventDefault(); commit(); };
  const onNo = (e) => { e.preventDefault(); cancel(); };
  const onKey = (e) => {
    if (e.key === 'Escape') { e.preventDefault(); cancel(); return; }
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); commit(); }
  };

  return {
    node, bubble, body, kind: 'editor',
    get composer() { return comp; },

    mount(host, opts) {
      host.appendChild(node);
      liveEditors.add(this);
      paintActs();
      comp = Composer.lease();
      comp.mount(body, {
        rich: opts?.rich !== false,
        dnd: true,
        placeholder: '',
        // Черновик уезжает НАРУЖУ на каждое изменение — именно поэтому
        // строку можно отпустить в пул без потери набранного.
        onChange: () => { if (o && o.onDraft) o.onDraft(o.msg.id, comp.getChunks()); },
      });
      node.addEventListener('keydown', onKey);
      ok.addEventListener('click', onOk);
      no.addEventListener('click', onNo);
      this.update(opts);
      comp.body.focus({preventScroll: true});
    },

    setSide(s) { if (o) o.side = s; node.dataset.side = sideOf({side: s, own: o && o.own}); },

    // Смена языка: кнопки. Композер правки не трогается — черновик, каретка
    // и история отмены остаются (его меню собирается в момент открытия).
    _relabel() { paintActs(); },

    update(opts) {
      o = opts || {};
      const m = o.msg || {};
      node.dataset.msgid = m.id != null ? m.id : '';
      node.dataset.nature = m.nature || 'agent';
      node.dataset.group = 'top';
      if (o.own) node.dataset.own = ''; else delete node.dataset.own;
      setTone(node, o.tone);
      // Правка стоит на той же стороне, что сообщение: вход в неё не двигает ленту.
      node.dataset.side = sideOf(o);
      who.textContent = m.name || '';
      // Черновик важнее модели: вернулись в окно — видим то, что набрали.
      if (o.setContent !== false) {
        comp.setChunks(o.draft || m.chunks || []);
      }
    },

    unmount() {
      liveEditors.delete(this);
      node.removeEventListener('keydown', onKey);
      ok.removeEventListener('click', onOk);
      no.removeEventListener('click', onNo);
      if (comp) { Composer.release(comp); comp = null; }
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      o = null;
      who.textContent = '';
      for (const k of Object.keys(node.dataset)) delete node.dataset[k];
      node.removeAttribute('style');
    },
  };
}
Pool.define('msg-editor', editorFactory);

// Свёрнутая группа служебных: одна плашка вместо N строк. Якорь группы
// синтетический и определяется НАЧАЛОМ (svc:{id первой}), поэтому
// пополнение группы её не пересобирает — меняется только счётчик.
//
// Предикат «что считать служебным» живёт В ПРИЛОЖЕНИИ: либа не знает
// ни про права на тулы, ни про служебку в ролях. Либа даёт только тип
// строки и механику разворота.
function svcFactory() {
  const node = document.createElement('div');
  node.className = 'ctrl-msg-svc';
  const plate = document.createElement('div');
  plate.className = 'ctrl-msg-svc__plate';
  plate.setAttribute('role', 'button');
  plate.tabIndex = 0;
  const chev = document.createElement('span');
  chev.className = 'ctrl-msg-svc__chev';
  chev.textContent = '▸';
  const text = document.createElement('span');
  text.className = 'ctrl-msg-svc__text';
  plate.append(chev, text);
  node.appendChild(plate);

  let onToggle = null;

  const fire = (e) => {
    e.preventDefault();
    if (onToggle) onToggle();
  };
  const onKey = (e) => { if (e.key === 'Enter' || e.key === ' ') fire(e); };

  // Подпись плашки. Своя группа — title (строка или функция, как у складок
  // setFolds; зовётся на каждой отрисовке и на смене языка — _relabel).
  // Служебная (title == null) — счётчик с множественным числом: «1 служебное
  // / 5 служебных»; явная подпись — шаблон с {n} или функция ({n}) → строка.
  const paint = (o) => {
    const n = o.count | 0;
    let s;
    if (o.title != null) s = ServiceGroupRow.labelOf(o.title);
    else s = o.expanded
      ? labelOf(o.labelOpen, 'svc.hide', {n})
      : labelOf(o.label, 'svc.count', {n}, 'n');
    if (text.textContent !== s) text.textContent = s;
    plate.setAttribute('aria-expanded', o.expanded ? 'true' : 'false');
  };

  return {
    node, plate, kind: 'svc', opts: null,
    mount(host, opts) {
      host.appendChild(node);
      liveSvc.add(this);
      plate.addEventListener('click', fire);
      plate.addEventListener('keydown', onKey);
      this.update(opts);
    },
    update(opts) {
      const o = this.opts = opts || {};
      node.dataset.msgid = o.id || '';
      // Счётчик обновляется текстом, строка НЕ пересобирается.
      paint(o);
      if (o.expanded) node.dataset.expanded = ''; else delete node.dataset.expanded;
      onToggle = o.onToggle || null;
    },
    _relabel() { if (this.opts) paint(this.opts); },
    setTexts(p) {
      const o = this.opts;
      if (!o || !p) return;
      if ('label' in p) o.label = p.label;
      if ('labelOpen' in p) o.labelOpen = p.labelOpen;
      paint(o);
    },
    unmount() {
      liveSvc.delete(this);
      plate.removeEventListener('click', fire);
      plate.removeEventListener('keydown', onKey);
      if (node.parentNode) node.parentNode.removeChild(node);
    },
    reset() {
      this.unmount();
      this.opts = null;
      text.textContent = '';
      plate.removeAttribute('aria-expanded');
      for (const k of Object.keys(node.dataset)) delete node.dataset[k];
      onToggle = null;
    },
  };
}
Pool.define('msg-svc', svcFactory);

export const MessageRow = {
  lease() { return Pool.lease('msg-row'); },
  release(c) { Pool.release('msg-row', c); },
};

export const ServiceGroupRow = {
  labelOf(title) {
    if (typeof title !== 'function') return title;
    try { return String(title() ?? ''); }
    catch (error) { console.error('[feed] title группы упал:', error); return ''; }
  },
  lease() { return Pool.lease('msg-svc'); },
  release(c) { Pool.release('msg-svc', c); },
};

export const EditorRow = {
  lease() { return Pool.lease('msg-editor'); },
  release(c) { Pool.release('msg-editor', c); },
};
