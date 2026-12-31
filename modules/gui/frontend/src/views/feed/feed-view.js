// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЛЕНТА КАК КОМПОНЕНТ — Feed либы над моделью ленты активности.

   Один и тот же компонент — в ноде графа и во вкладке правой панели. Экземпляр живёт в пуле у места показа
   и ходит между активностями: bind(id) — взять модель ленты из реестра (feed-models.js) и подключиться к ней стоком,
   unbind() — отдать. Показ и скрытие — договор жизненного цикла либы (l1/lifecycle.js); ключ состояния даёт место
   показа (у графа — `graph/<id активности>`: id ноды движка меняет поколение за жизнь тела, активность — нет).

   Своё и чужое (Р-1): своё — сообщения самой активности — слева без шапки; чужое (человек через тул gui, другие
   активности, ядро) — справа с шапкой. Служебное (автор — ядро) сворачивается в плашку «N служебных» (Р-2).
   Текст — отрисованный markdown (Р-4: так у либы по умолчанию).

   Поле ввода (Р-3 — и у агента, и у тула) — composer-box.js: отправка, вложения через мешок загрузок. Черновик
   (текст и загрузки) переживает уход ноды с экрана. Поле показывается только на полном LOD и только когда нужно:
   мышь над нодой, в поле фокус или черновик. Выезжает поверх низа ленты; лента при этом стоит на месте (владелец,
   30.10: прежде заслонка росла вместе с выездом и лента уезжала вверх-вниз на каждое наведение). Место под поле
   зарезервировано заслонкой либы (feed.setInsets — Л-13) всегда, пока поле может появиться (полный LOD): ленту можно
   домотать так, чтобы под последним сообщением было место ровно под поле. Высоту самой ленты не меняем (либа узнала
   бы её на кадр позже — лента дёргалась бы).

   Тон контролов — по природе активности: у агента тёплые, у тула холодные (data-nature; форму — скругление или
   квадрат — ставит движок через data-shape слота).

   Кромка ноды над тумбом прокрутки — ленте (claimsPoint, Д-27 / Л-21): тумб тащится, остальная кромка — ресайз ноды.

   Колесо: решает граф (engine.wheelPolicy → canScroll). Лента берёт колесо, пока ей есть куда крутить; у края —
   если последним колесом крутили ленту, колесо остаётся у неё (упор, граф не зумится), иначе — камера. Сброс —
   мышь ушла с ноды или нажатие. Над полем ввода — пока полю есть куда крутить.

   Круглая кнопка «к последним» — в длинной ленте (больше TO_END_MIN сообщений), когда она не у нижнего края.

   Ресайз ноды: лента перекладывается сразу, каждый кадр (решение владельца); строки не перемонтируются — либа
   переносит их по новой ширине в том же кадре (Л-17, reel.relayout).

   Завершившаяся активность (вкладка правой панели; владелец, 13.10.2026): setEnded(текст, подпись неотправленного) —
   вместо поля ввода строка «Агент b завершил работу в …». Черновик из поля не пропадает: встаёт в конец ленты своим
   сообщением, серым, с припиской «(не отправлено…)». Такие сообщения — только у этого места показа, не в модели. */

import { Feed } from '../../../vendor/controls/l4/feed.js';
import { trashIcon } from '../../../vendor/controls/l4/message_actions.js';
import { writeClipboardText } from '../../../vendor/controls/l1/clipboard.js';
import { bindAction, editableAt, inputPort, scrollEditable } from '../../../vendor/controls/l1/input.js';
import { Lifecycle } from '../../../vendor/controls/l1/lifecycle.js';
import { Ticker } from '../../../vendor/controls/l1/ticker.js';
import { format, bindAttr, bindText, t, Lang } from '../../core/lang/index.js';
import { feedTexts } from './texts.js';
import { isServiceMessage, messageClipboardText } from './chunks.js';
import { editParts } from './message-edit.js';

// группа ленты (Л-39) по lm.meta.group = [код, имя]: ключ — «код|имя», заголовок — на языке окна при отрисовке
const GROUP_TEXT = { role: feedTexts.groupRole, skill: feedTexts.groupSkill, originals: feedTexts.groupOriginals };
function feedGroup(lm) {
  const g = lm && lm.meta && lm.meta.group;
  if (g && g[0] === 'call') {
    // блок вызова (feed-model.js): [код, имена тулов, id сообщения-вызова, ждёт ли ответа]; ключ — по сообщению:
    // соседние вызовы — разные блоки
    const [, names, owner, pending] = g;
    return { key: `call|${owner}`, title: () => (t(names.includes(', ') ? feedTexts.groupCalls : feedTexts.groupCall, { name: names }).trim() + (pending ? '…' : '')) };
  }
  // «Пишет вызов тула…» (writing-ghost.js): свой блок места показа, ключ — по его id
  if (g && g[0] === 'writing') return { key: `writing|${lm.id}`, title: () => t(feedTexts.writingCall) };
  if (!g || !GROUP_TEXT[g[0]]) return null;
  const [code, name] = g;
  return { key: `${code}|${name}`, title: () => t(GROUP_TEXT[code], { name: code === 'role' ? roleTitle(name) : name }) };
}
import { createComposerBox, discardDraft } from './composer-box.js';
import { createLocalTail } from './local-tail.js';
import { createWritingGhost } from './writing-ghost.js';
import { createFailureNote, failureText } from './generation-failure.js';
import { roleTitle } from './role-titles.js';
import { moduleViewers } from '../../viewers/module-viewers.js';

const TO_END_MIN = 50;            // сообщений, начиная с которых есть кнопка «к последним»
const HIDE_INPUT_MS = 350;        // мышь ушла — поле уезжает не сразу
const DOCK_MS = 160;              // выезд поля ввода
const drafts = new Map();     // ключ места показа → черновик поля ввода (пережил уход ноды с экрана)
let unsentSeq = 0;
let writingSeq = 0;
let failedSeq = 0;
let editSeq = 0;

/* Текст черновика: текстовые чанки и вложения по имени («[вложение: …]» — подпись даёт место показа через unsent). */
function draftText(d) {
  const parts = [];
  for (const c of d.chunks || []) {
    if (c.type === 'text') { if (c.text && c.text.trim()) parts.push(c.text.trim()); }
    else parts.push('📎 ' + (c.name || c.fileName || c.id || ''));
  }
  return parts.join('\n');
}

/* Подвал: время сообщения; не сегодня — с датой. Язык — центра языка (лента зовёт заново при смене языка). */
function caption(m) {
  const us = m.meta && m.meta.timeUs;
  if (!us) return '';
  return format.moment(us / 1000);
}

/* models — реестр лент (feed-models.js: модели, тела, мешок загрузок); send(id активности, чанки) →
   Promise<{status, reason, text}> — отправка (нет — поля ввода нет); inputMode — 'hover' (нода графа: поле по
   наведению) | 'always' (правая панель: поле видно всегда); followOnSend — перейти к хвосту после доставки. */
export function createFeedView(models, { send = null, edit = null, remove = null, stop = null, inputMode = 'hover',
  followOnSend = false } = {}) {
  const el = document.createElement('div');
  el.className = 'fv';
  const feedHost = document.createElement('div');
  feedHost.className = 'fv__feed';
  el.appendChild(feedHost);
  let act = null, model = null, detach = null;
  let key = null, shown = false, waiting = null, lod = 2;

  const feed = new Feed({
    host: feedHost,
    isOwn: (m) => m.author === act,
    // цвет пузыря — цвет автора (Л-31): ссылка на переменную корня ленты, значение пишет authorTone
    toneOf: (m) => authorTone(m.author),
    ownSide: 'left',
    isService: isServiceMessage,
    // пачка роли или навыка — одна плашка-складка «Роль: имя» / «Навык: имя» (Л-39; chunks.js — lm.meta.group)
    group: feedGroup,
    caption,
    // узкого режима либы нет: ширина пузыря — одна плавная функция от ширины ленты (.fv .ctrl-feed в app.css)
    narrowPx: 0,
    // «Скачать» у вложения без просмотрщика: тело — из зеркала по запросу
    onDownload: (chunk, name) => {
      if (chunk && chunk.ref) models.bodies.download(chunk.ref, chunk.name || name, chunk.mime)
        .catch((e) => console.warn('[лента] тело не пришло:', e && e.message));
    },
    // Двойной щелчок по вложению (картинка и т. п.) — его просмотрщик модуля во вкладке справа (владелец 03.11)
    onChunkOpen: (msgId, chunkId, chunk) => {
      const v = moduleViewers(), cid = chunk && chunk.ref && chunk.ref.cid;
      if (v && cid && v.match(chunk.mime)) v.openFeed(chunk.ref, { hint: chunk.mime, name: chunk.name, size: chunk.size });
    },
    actionsFor: messageActions,
    editorRich: models.editorRich,
    editorModel: () => model,
    onEditCommit: edit ? commitEdit : undefined,
    onDeleteCommit: remove ? commitDelete : undefined,
    // Хвост размышления (Л-43): пока складка не закрыта — две последние строки под шапкой
    foldTailLines: 2,
    // Колесо уже разрешил граф (canScroll ниже) — дошло до ленты, значит её.
    input: {
      wheelMode: 'own',
      claimPointer: (e) => !(e.target && e.target.closest && e.target.closest('.ctrl-chunk[data-interactive]')),
    },
  });

  el.__feed = feed;   // для отладки из консоли: document.querySelector('.fv').__feed.debugScroll()

  // Свои сообщения места показа (неотправленный черновик, «Пишет вызов тула…», след провала генерации) — после ленты
  // модели (local-tail.js).
  const tail = createLocalTail(feed);
  const writing = createWritingGhost({
    tail, phaseOf: (id) => models.phaseOf(id),
    make: (id) => {
      const m = { id: `writing:${++writingSeq}`, author: id, nature: models.who(id).nature, name: '', editable: false,
        chunks: [], chars: 0, meta: { group: ['writing'] } };
      // подпись крутилки развёрнутого блока — на языке окна при каждой отрисовке
      Object.defineProperty(m, 'waitLabel', { get: () => t(feedTexts.writingCall), enumerable: true });
      return m;
    },
  });
  // «Генерация не удалась» (generation-failure.js): мета инференса inference.generation_failed у агента
  const failure = createFailureNote({
    tail, failureOf: (id) => models.failureOf(id), lang: () => Lang.current(),
    make: (id, f) => {
      const text = failureText(f, { title: t(feedTexts.generationFailed), attempts: t(feedTexts.generationAttempts) });
      const m = { id: `failed:${++failedSeq}`, author: '~failed', nature: 'gen_failed', name: '', editable: false,
        chunks: [{ type: 'text', id: `failed:${failedSeq}#0`, text }], meta: {} };
      m.chars = text.length;
      return m;
    },
  });
  const offFailureLang = Lang.watch(() => failure.sync());

  // --- правка сообщения: чанки редактора → команда edit_message (message-edit.js); новые файлы — загрузкой; отказ —
  // своё сообщение в хвосте (уходит со следующей правкой или сменой ленты) ---
  let editNote = null;
  const dropEditNote = () => { if (editNote) { tail.drop(editNote); editNote = null; } };
  function showEditFailure(r, title = feedTexts.editFailed) {
    dropEditNote();
    const k = 'reason.' + (r && r.reason);
    const reason = r && r.reason && feedTexts[k] ? t(feedTexts[k]) : t(feedTexts['reason.other'], { text: (r && (r.text || r.reason)) || '?' });
    const text = t(title, { reason });
    editNote = { id: `editfail:${++editSeq}`, author: '~failed', nature: 'gen_failed', name: '', editable: false,
      chunks: [{ type: 'text', id: `editfail:${editSeq}#0`, text }], chars: text.length, meta: {} };
    tail.add(editNote);
  }
  function messageActions(message) {
    const actions = [];
    const hasContent = !!message.chunks?.length;
    if (hasContent || message.meta?.edit) {
      actions.push({id: 'copy', icon: '⧉', label: () => t(feedTexts.copyMessage), disabled: !hasContent, run: async () => {
        const target = act;
        const copied = await writeClipboardText(messageClipboardText(message));
        if (!copied && act === target) showEditFailure({reason: 'clipboard'}, feedTexts.copyFailed);
      }});
    }
    if (edit && (message.editable || message.meta?.edit)) {
      actions.push({id: 'edit', icon: '✎', label: () => t(feedTexts.editMessage),
        disabled: !message.editable, run: (id, pointer) => feed.startEdit(id, pointer)});
    }
    if (remove && message.deletable) {
      actions.push({id: 'delete', icon: trashIcon, label: () => t(feedTexts.deleteMessage),
        confirm: () => t(feedTexts.deleteConfirm), run: id => feed.deleteMessage(id)});
    }
    return actions;
  }

  async function commitDelete(id) {
    const target = model;
    const reject = target.beginDelete(id);
    if (!reject) return;
    dropEditNote();
    let result;
    try { result = await remove(act, { message: id }); }
    catch (error) { result = {reason: 'other', text: error.message}; }
    if (result?.status !== 'done' && reject() && model === target) {
      showEditFailure(result, feedTexts.deleteFailed);
    }
  }
  async function commitEdit(id, chunks) {
    const target = act;
    const lm = feed.msgs.find((m) => m && m.id === id);
    dropEditNote();
    if (!target || !lm || !lm.meta || !lm.meta.edit) { showEditFailure({ reason: 'message_gone' }); return; }
    let parts;
    try {
      parts = editParts(chunks, lm.meta.edit);
      for (let i = 0; i < parts.length; i++) {
        const p = parts[i];
        if (p.kind !== 'file') continue;
        const up = models.uploads.start(p.file, p.name);
        parts[i] = { kind: 'upload', upload: await up.ready };
      }
    } catch (e) {
      showEditFailure(e && e.reason ? e : { reason: 'other', text: e && e.message });
      return;
    }
    const r = await edit(target, { message: id, count: lm.meta.edit.count, chunks: parts });
    if (act === target && r && r.status !== 'done') showEditFailure(r);
  }

  // --- поле ввода: выезжает снизу поверх ленты, лента отодвигается заслонкой (setInsets — та же доля каждый кадр) ---
  const dock = document.createElement('div');
  dock.className = 'fv__dock';
  el.appendChild(dock);
  const hovers = new Set();
  let hideTimer = 0;
  let box = null;
  let dockEl = null, ended = false;   // dockEl — что сейчас выезжает снизу: поле ввода или строка «завершил работу»
  // Ждать ответа адресата после доставки. Конец ожидания — по СОСТОЯНИЮ, не по порядку событий: ответ команды и кадры
  // потока идут разными путями, и агент может начать (и даже кончить) отвечать раньше, чем окно узнает о доставке.
  // Поэтому: (1) в ленте после отметки отправки (sendMark — длина ленты модели в момент нажатия) уже есть сообщение
  // самой активности; (2) фаза генерации (мета модуля инференса inference.phase) — receiving, или была и ушла;
  // (3) активность завершилась или лента сменилась. Адресат не агент — не ждать (null).
  const replyWaits = new Set();
  let sendMark = -1;
  const settleReplies = () => { for (const w of [...replyWaits]) w(); };
  const replied = (mark) => {
    if (mark < 0) return false;
    const list = feed.msgs;
    const n = tail.modelLen;
    for (let i = Math.min(mark, n); i < n; i++) if (list[i] && list[i].author === act) return true;
    return false;
  };
  const checkReplies = () => { for (const w of [...replyWaits]) if (replied(w.mark)) w(); };
  function awaitReply() {
    if (!act || models.who(act).nature !== 'agent') return null;
    const id = act, mark = sendMark;
    let done, seen = false, offWatch = null;
    const listeners = new Set();
    const promise = new Promise((resolve) => {
      done = () => { replyWaits.delete(done); if (offWatch) { offWatch(); offWatch = null; } listeners.clear(); resolve(); };
    });
    done.mark = mark;
    replyWaits.add(done);
    const phase = () => models.phaseOf(id);
    const look = () => {
      const p = phase();
      if (p) seen = true;
      if ((p && p.phase === 'receiving') || (!p && seen) || replied(mark)) { done(); return; }
      for (const fn of listeners) fn(p);
    };
    offWatch = models.watchActivity(id, look);
    look();   // состояние на момент доставки: ответ мог уже прийти
    return {
      promise, phase,
      watch(fn) { listeners.add(fn); return () => listeners.delete(fn); },
      cancel() { replyWaits.delete(done); if (offWatch) { offWatch(); offWatch = null; } listeners.clear(); },
    };
  }
  if (send) box = createComposerBox(dock, { enabled: () => shown && lod === 2 && !ended,
    send: (chunks) => { sendMark = tail.modelLen; return send(act, chunks); }, uploads: models.uploads, onState: syncDock, awaitReply,
    onDelivered: followOnSend ? () => feed.scrollToEnd() : null,
    onStop: stop ? () => (act && models.canStop(act) ? stop(act) : null) : null });
  const syncStop = () => { if (box && stop) box.setStop(!!act && models.canStop(act)); };
  // активность завершилась: вместо поля — строка (dockEl — что сейчас выезжает снизу: поле или эта строка)
  const endEl = document.createElement('div');
  endEl.className = 'fv__ended';
  endEl.hidden = true;
  dock.appendChild(endEl);
  dockEl = box ? box.el : null;
  function busy() { return ended ? true : !!box && box.busy(); }
  let dockT = 0, dockTarget = 0, dockRaf = 0, dockH = 0;   // доля выезда 0…1, цель, кадр анимации, высота поля
  function syncDock() {
    const open = !!dockEl && lod === 2 && (inputMode === 'always' || hovers.size || busy());
    if (open) {
      clearTimeout(hideTimer); hideTimer = 0;
      if (!('input' in el.dataset)) { el.dataset.input = ''; slideDock(1); }
      return;
    }
    if (!('input' in el.dataset) || hideTimer) return;
    hideTimer = setTimeout(() => {
      hideTimer = 0;
      if (!(dockEl && lod === 2 && (inputMode === 'always' || hovers.size || busy()))) { delete el.dataset.input; slideDock(0); }
    }, HIDE_INPUT_MS);
  }
  // Выезд: поле — сдвигом, лента — заслонкой той же высоты, в одном кадре (Л-13: хвост едет за кромкой поля).
  const ease = (x) => 1 - (1 - x) * (1 - x) * (1 - x);
  function applyDock() {
    if (!dockEl) return;
    const e = ease(dockT);
    dockEl.style.transform = e < 1 ? `translateY(${((1 - e) * 100).toFixed(2)}%)` : 'none';
    dockEl.style.opacity = String(e);
  }
  // Резерв под поле — постоянный, не по выезду: лента не двигается, когда поле появляется и прячется. Меняется только
  // с высотой поля (вторая строка, надпись), сменой поля на строку «завершил работу» и LOD.
  let reserved = -1;
  function syncReserve() {
    const h = dockEl && lod === 2 ? dockH : 0;
    if (h === reserved) return;
    reserved = h;
    feed.setInsets({ bottom: h });
    el.style.setProperty('--dock-h', h + 'px');
  }
  function slideDock(target, instant = false) {
    dockTarget = target;
    if (instant) { cancelAnimationFrame(dockRaf); dockRaf = 0; dockT = target; applyDock(); return; }
    if (dockRaf) return;
    let last = performance.now();
    const step = (now) => {
      const dt = Math.max(0, now - last); last = now;
      const d = dt / DOCK_MS;
      dockT = dockTarget > dockT ? Math.min(dockTarget, dockT + d) : Math.max(dockTarget, dockT - d);
      applyDock();
      dockRaf = dockT !== dockTarget ? requestAnimationFrame(step) : 0;
    };
    dockRaf = requestAnimationFrame(step);
  }
  // WheelEvent браузера не различает мыши. Дополнительный источник
  // передаёт стабильный ключ указателя. У каждого места показа свой набор.
  const nativeWheel = {};
  let wheelOwners = new WeakSet();
  const wheelKey = e => typeof e.pointerId === 'object' ? e.pointerId : nativeWheel;
  function forgetWheel(e) {
    if (!e.pointerType || e.pointerType === 'mouse' || typeof e.pointerId === 'object')
      wheelOwners.delete(wheelKey(e));
  }
  function enter(e) { hovers.add(e.pointerId); syncDock(); }
  function leave(e) { hovers.delete(e.pointerId); forgetWheel(e); syncDock(); }
  function resetPointers() {
    hovers.clear();
    wheelOwners = new WeakSet();
    if (shown) syncDock();
  }
  el.addEventListener('pointerenter', enter);
  el.addEventListener('pointerleave', leave);
  el.addEventListener('pointerdown', forgetWheel, true);
  const surface = inputPort(el.ownerDocument)?.register(el, {
    observe: true, pointerenter: enter, pointerleave: leave, pointerdown: forgetWheel,
    wheelLeave: key => wheelOwners.delete(key), reset: resetPointers,
    wheel: e => shown && lod === 2 && !!box && box.el.contains(e.target) && scrollEditable(e),
  });

  // --- кнопка «к последним» ---
  const toEnd = document.createElement('button');
  toEnd.type = 'button';
  toEnd.className = 'fv__to-end';
  toEnd.appendChild(document.createElement('span'));
  bindAttr(toEnd, ['title', 'aria-label'], feedTexts.toEnd);
  const endAction = bindAction(toEnd, () => feed.scrollToEnd(), () => shown && lod === 2 && toEnd.hasAttribute('data-on'));
  feedHost.appendChild(toEnd);
  let offToEnd = null;
  function syncToEnd() {
    const r = feed.reel;
    const want = lod === 2 && !waiting && feed.msgs.length > TO_END_MIN && r && !r.stick;
    if (want) toEnd.dataset.on = '';
    else if (toEnd.hasAttribute('data-on')) { endAction.cancel('hide'); delete toEnd.dataset.on; }
  }

  // --- поле выросло (вторая-третья строка, надпись) — заслонка той же высоты ---
  // Поле спрятано сдвигом (transform), но стоит в раскладке — его высота известна и до выезда.
  const dockRo = new ResizeObserver(() => {
    if (!dockEl) return;
    const h = dockEl.offsetHeight;
    if (h !== dockH) { dockH = h; syncReserve(); }
  });
  if (box) dockRo.observe(box.el);
  dockRo.observe(endEl);

  // Сток модели: операции один в один — API Feed, позиции — через свой хвост (свои сообщения после ленты модели).
  // Любая операция — лента изменилась: «Пишет вызов тула…» уходит в том же такте (writing-ghost.js).
  const sink = {
    setPending(id, on) { feed.setPending(id, on); },
    reset(list) {
      writing.fed();
      tail.reset(list);
      if (waiting) { const w = waiting; waiting = null; Lifecycle.show(feed, w.key, w.ctx); }
      if (replyWaits.size) checkReplies();
    },
    reconcile(list) {
      writing.fed();
      tail.reconcile(list);
      if (replyWaits.size) checkReplies();
    },
    append(items) {
      writing.fed();
      tail.append(items);
      if (replyWaits.size) checkReplies();
    },
    insert(i, m) { writing.fed(); tail.insert(i, m); if (replyWaits.size) checkReplies(); },
    remove(i, n) { writing.fed(); tail.remove(i, n); },
    changed(id) { writing.fed(); feed.changed(id); },
    tail(id, text) { writing.fed(); feed.appendTail(id, text); },
  };

  // тон ленты — цвет активности (меты gui.color или подобранный); поменялся — перекраситься
  function paintHue() {
    const h = act && models.colors ? models.colors.hue(act) : null;
    if (h == null) el.style.removeProperty('--own-hue'); else el.style.setProperty('--own-hue', String(h));
  }
  // Цвета авторов сообщений: у автора — номер в этой ленте, у корня ленты — переменная --a-<номер> с его цветом. Строка
  // либы держит ссылку var(--a-<номер>) — перекраска автора = запись одной переменной, строки не трогаются. Служебные
  // авторы (~…) и авторы без цвета (GUI) — тон природы, как было.
  const authorNo = new Map();             // id автора → номер
  function authorTone(id) {
    if (!models.colors || !id || id[0] === '~') return null;
    let n = authorNo.get(id);
    if (n === undefined) {
      const tone = models.colors.tone(id);
      if (!tone) return null;
      n = authorNo.size;
      authorNo.set(id, n);
      el.style.setProperty('--a-' + n, tone);
    }
    return 'var(--a-' + n + ')';
  }
  function paintAuthors(ids) {
    for (const [id, n] of authorNo) {
      if (ids && !ids.includes(id)) continue;
      const tone = models.colors.tone(id);
      if (tone) el.style.setProperty('--a-' + n, tone);
    }
  }
  function forgetAuthors() { for (const n of authorNo.values()) el.style.removeProperty('--a-' + n); authorNo.clear(); }
  const offColors = models.colors ? models.colors.watch((ids) => { if (act && (!ids || ids.includes(act))) paintHue(); paintAuthors(ids); }) : null;

  const setLod = (l) => {
    if (lod === 2 && l !== 2) inputPort(el.ownerDocument)?.cancelWithin(el, 'lod');
    lod = l;
    el.dataset.lod = String(l);
    syncDock();
    syncReserve();
  };
  let offPhase = null;

  return {
    el, feed,
    get activityId() { return act; },

    /* Поле ввода сейчас выехало (или выезжает). */
    inputShown() { return 'input' in el.dataset; },

    /* Файлы — вложениями в поле ввода (брошены на ноду или во вкладку). → true — встали; false — поля нет сейчас:
       нет отправки, активность завершилась, мелкий LOD. Поле выезжает: черновик держит его открытым. */
    attachFiles(files) {
      if (!box || ended || lod !== 2 || !act) return false;
      if (!box.attachFiles(files)) return false;
      syncDock();
      return true;
    },

    bind(id) {
      if (act === id) return;
      this.unbind();
      act = id;
      el.dataset.nature = models.who(id).nature;
      paintHue();
      model = models.acquire(id);
      detach = model.attach(sink);           // готовая лента придёт сразу (reset)
      offPhase = models.watchActivity(id, () => { writing.sync(); failure.sync(); syncStop(); });
      syncStop();
      writing.bind(id);
      failure.bind(id);
    },
    unbind() {
      if (!act) return;
      settleReplies();
      if (shown) this.onHide();
      if (offPhase) { offPhase(); offPhase = null; }
      writing.unbind();
      failure.unbind();
      editNote = null;
      if (box) box.setStop(false);
      detach(); models.release(act);
      act = null; model = null; detach = null;
      el.style.removeProperty('--own-hue');
      forgetAuthors();
      tail.clear();
      this.setEnded(null);
      feed.setMessages([]);                   // не держать чужие сообщения в пуле
    },

    /* Активность завершилась: text — строка вместо поля ввода (null — снова поле); unsent(текст черновика) → текст
       сообщения «не отправлено» (черновик был — встаёт в конец ленты серым). */
    setEnded(text, unsent) {
      if (text != null) settleReplies();
      if (text == null) {
        if (!ended) return;
        ended = false; endEl.hidden = true;
        if (box) { box.el.hidden = false; dockEl = box.el; dockH = dockEl.offsetHeight; }
        delete el.dataset.input; dockT = 0; syncDock(); syncReserve();
        return;
      }
      endEl.textContent = text;
      if (ended) return;
      ended = true;
      if (box) {
        const d = shown ? box.draft() : drafts.get(key);
        if (key) drafts.delete(key);
        const body = d ? draftText(d) : '';
        if (body && unsent) {
          const m = { id: `unsent:${++unsentSeq}`, author: '~unsent', nature: 'unsent', name: '', editable: false,
            chunks: [{ type: 'text', id: `unsent:${unsentSeq}#0`, text: unsent(body) }], meta: { timeUs: Date.now() * 1000 } };
          m.chars = m.chunks[0].text.length;
          tail.add(m);
        }
        discardDraft(d);
        box.el.hidden = true;
      }
      endEl.hidden = false; dockEl = endEl; dockH = endEl.offsetHeight;
      delete el.dataset.input; dockT = 0;
      syncDock(); syncReserve();
    },

    /* Договор жизненного цикла: placeKey — ключ места показа (состояние прокрутки, раскрытые группы, черновик).
       Лента ещё не пришла — показ откладывается до неё: восстанавливать позицию в пустой ленте нечего. */
    onShow(placeKey, ctx = {}) {
      key = placeKey; shown = true;
      setLod(ctx.lod != null ? ctx.lod : 2);
      if (box && !ended) { box.restore(drafts.get(key) || null); drafts.delete(key); }
      const c = { ...ctx, lod };
      if (model && model.ready) Lifecycle.show(feed, key, c);
      else waiting = { key, ctx: c };
      if (!offToEnd) offToEnd = Ticker.register('relax', syncToEnd);
      syncDock();
    },
    onHide() {
      if (!shown) return;
      shown = false;
      if (surface) surface.cancel('hide');
      else resetPointers();
      clearTimeout(hideTimer); hideTimer = 0; delete el.dataset.input; slideDock(0, true);
      if (offToEnd) { offToEnd(); offToEnd = null; }
      delete toEnd.dataset.on;
      if (box && !ended) { const d = box.draft(); if (d) drafts.set(key, d); }
      if (waiting) { waiting = null; return; }
      Lifecycle.hide(feed, key);
    },
    onLODChanged(l) {
      if (lod !== l) wheelOwners = new WeakSet();
      setLod(l);
      if (waiting) waiting.ctx.lod = l;
      else Lifecycle.lod(feed, l);
    },

    /* Кромка ноды (Д-27): точка над тумбом прокрутки — ленте (тумб тащат), остальная кромка — ресайзу ноды. Трек не
       забираем: он во всю высоту — кромка перестала бы ресайзиться. Тачу и перу — запас (тумб узкий). */
    claimsPoint(info) {
      if (lod !== 2 || !shown || !feed.hitScrollbar) return false;
      const slop = info.pointerType === 'mouse' ? 2 : 8;
      return feed.hitScrollbar(info.clientX, info.clientY, slop) === 'thumb';
    },

    /* Есть ли куда крутить колесом в эту сторону (полный LOD): над полем ввода — полю, иначе ленте. Край — колесо
       уходит камере. */
    canScroll(e) {
      if (lod !== 2 || !shown || !e || !e.deltaY) return false;
      if (box && e.target && box.el.contains(e.target)) {
        const sc = editableAt(e.target);
        if (!sc) return false;
        return e.deltaY < 0 ? sc.scrollTop > 0 : sc.scrollTop + sc.clientHeight < sc.scrollHeight - 1;
      }
      if (waiting || !feed.reel.count || !feed.reel.claims('wheel', e)) return false;
      const key = wheelKey(e);
      if (feed.reel.canScroll(e.deltaY)) wheelOwners.add(key);
      return wheelOwners.has(key);
    },

    destroy() {
      this.unbind();
      endAction.close();
      surface?.close();
      el.removeEventListener('pointerenter', enter);
      el.removeEventListener('pointerleave', leave);
      el.removeEventListener('pointerdown', forgetWheel, true);
      offFailureLang();
      if (offColors) offColors();
      dockRo.disconnect();
      if (box) box.destroy();
      feed.destroy();
    },
  };
}

/* Забыть сохранённое в месте показа (активность умерла — её позиция и черновик больше не нужны). */
export function forgetFeedView(placeKey) {
  Lifecycle.forget(placeKey);
  discardDraft(drafts.get(placeKey));
  drafts.delete(placeKey);
}
