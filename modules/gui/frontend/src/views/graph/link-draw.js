// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕЖИМ РИСОВАНИЯ СВЯЗЕЙ — человек натягивает стрелку между агентами.

   Кнопки (С-11, С-17) — в полосе над графом, слева от кнопки панели: «в одну сторону» и «в обе стороны»; видны, только
   если бекенд сказал «можно» (возможность draw_links). Нажата — залита; ещё раз или Esc — выкл; включение одной
   выключает другую. Кнопки говорят в шину ('graph.draw' — какой режим хотим), граф исполняет и выставляет состояние
   ('graph.drawMode': { kind: 'drawLinks', id: 'one' | 'two' } | null — значение шины по её договору).

   Режим — ручки движка (API_RU.md §10): только агент → агент (С-12); тултипы до протяжки, во время и над целью (С-13,
   С-19). Отпустили на агенте: связь уже есть в нужную сторону — ничего (С-14); иначе нарисованное становится
   «ожидающим» в слое связей (одна линия на пару — обязанность хозяина у движка), у дуги — поле «зачем эта связь?» с
   текстом по умолчанию от бекенда (С-18). Enter — намерение бекенду (link_add с direction и описанием, С-15);
   Esc — отменить эту связь, второй Esc — выйти из режима. Ответ: принято — переспросить права обоих и снять ожидающее
   (линия остаётся уже по факту); отказ — снять ожидающее и показать причину.

   Стёрка (С-20…С-24) — третья кнопка и тот же режим движка без источников и целей: щелчок по линии связи — намерение
   «убрать связь X–Y» (целиком), по линии ожидания — «прервать ожидание» (если есть право на cancel_wait); линия бледнеет
   до ответа и уходит по факту (права / «ожидание закончилось»); отказ — линия возвращается, причина — в тултипе.
   Линия к родителю (ребро графа, его рисует движок; патч 33, Д-32) — тоже цель стёрки: ловит её движок
   (setEmitterLinkPick: наведение — горячая линия и подсказка «Оторвать … от родителя»), щелчок = настройка модуля gui
   «Оторвать от родителя» (вкладка «Внешний вид», тот же вызов, что у формы настроек; права и зону проверяет бекенд).
   Уже оторванную и комнату не ловим.

   Источник протяжки и тултип с его id — событие движка «протяжка началась» (onLinkDrawStart, патч 16, Д-19).

   Один щелчок по кнопке — инструмент на одно действие: связь отправлена (принято) или стёрта — режим выключается сам.
   Двойной щелчок (второй — в пределах DBL_MS) — постоянный режим, точка в углу кнопки; выключить — кнопкой или Esc.
   Клавиши (С-29): A — в одну сторону, Shift+A — в обе, E — стёрка; дважды — постоянный режим; в полях ввода не работают.

   С кем можно (2.8): двусторонняя и стёрка — один вопрос бекенду при входе в режим (link_targets): рисовать — только между
   агентами из ответа (остальные бледнеют — allow движка), стирать — только линии, у которых оба конца (у ожидания — тул)
   в ответе. Односторонняя — вопрос по ходу (Д-24, движок спрашивает сам — onLinkDrawAsk*): тянуть можно от любого агента
   (вопроса «от кого» в каноне нет), «к кому от X» (link_targets с from) — в начале протяжки от X. Ответ может идти
   долго: пока его нет — линия тянется, но не прилипает; отпустили раньше — решение по ответу (потолок — cfg движка
   drawAskTimeoutMs). Esc посреди протяжки — отменить её, режим остаётся.

   Поле описания: Esc закрывает его, где бы ни был фокус (кроме чужого поля ввода); после пана фокус возвращается в
   поле, если никуда больше не ушёл. */

import { bindField } from '../../../vendor/controls/l1/field_input.js';
import { pointerKey } from '../../../vendor/controls/l1/input.js';
import { Registry } from '../../core/registry.js';
import { Bus } from '../../core/bus.js';
import { Clock } from '../../core/clock.js';
import { iconButton } from '../../app/icon-button.js';
import { T, resolve, Lang, bindAttr } from '../../core/lang/index.js';
import { INTENT } from '../../link/commands.js';
import { linkTexts as LT } from '../../links/texts.js';
import { KIND } from '../../world/world.js';
import { phrases, fillNames, kindOfIn } from '../../links/names.js';
import { guiMeta } from '../activity-look.js';

export const DRAW = 'graph.draw';            // шина: 'toggle:one' | 'toggle:two' | 'toggle:erase' — кнопка / клавиша; null — выкл
// шина-состояние: { kind: 'drawLinks' | 'drawLinksKeep' (постоянный), id: 'one' | 'two' | 'erase' } | null
export const DRAW_MODE = 'graph.drawMode';
const ERASE_CURSOR = () => `url("${new URL('src/icons/eraser-cursor.svg', document.baseURI).href}") 4 20, crosshair`;
const ERASE_CURSOR_HOT = () => `url("${new URL('src/icons/eraser-cursor-hot.svg', document.baseURI).href}") 6 28, crosshair`;
const SHOW_REASON_MS = 2500;
const CONFIRM_MS = 5000;
const DBL_MS = 400;                          // второй щелчок (нажатие) быстрее — постоянный режим
// «С кем можно» двусторонней и стёрки — снимок мира на момент ответа: движок сверяет тела с поколением, и агент,
// родившийся после ответа, бледнеет как запрещённый (баг 03.11: новый субагент «прозрачный» в постоянном режиме).
// Пока режим включён — переспрашиваем при рождении и смерти агентов и при смене прав (не чаще REFRESH_MS); тело
// новорождённого заводит привязка графа в своём такте — его ждём до BODY_WAIT_TRIES × BODY_WAIT_MS.
const REFRESH_MS = 300;
const BODY_WAIT_MS = 200;
const BODY_WAIT_TRIES = 10;

// Кнопки — до сборки раскладки (раскладка рисует слоты при сборке).
export function contributeDrawButtons(barKey, links) {
  const BTN = [['one', 10, 'src/icons/link-one.svg', LT.one, 'drawLinks'], ['two', 11, 'src/icons/link-two.svg', LT.two, 'drawLinks'],
    ['erase', 12, 'src/icons/eraser.svg', LT.erase, 'eraseLinks']];
  for (const [mode, order, icon, title, cap] of BTN) {
    Registry.contribute('bar:' + barKey + ':end', { id: 'graph.draw-' + mode, order, render(host) {
      const b = iconButton(icon, title, () => Bus.emit(DRAW, 'toggle:' + mode, 'button'), 'links');
      b.classList.add('shell-btn--toggle');
      const sync = () => {
        if (!links.caps[cap] && !b.hidden) b.cancelInput('hide');
        b.hidden = !links.caps[cap];
        const cur = Bus.get(DRAW_MODE);
        b.setAttribute('aria-pressed', cur && cur.id === mode ? 'true' : 'false');
        if (cur && cur.id === mode && cur.kind === 'drawLinksKeep') b.dataset.keep = ''; else delete b.dataset.keep;
      };
      sync();
      const offCaps = links.watch((what) => { if (what === 'caps') sync(); });
      const offMode = Bus.watch(DRAW_MODE, sync);
      host.appendChild(b);
      return { destroy() { offCaps(); offMode(); b.destroy(); } };
    } });
  }
}

const reasonText = (r) => {
  const key = r.reason && LT['reason.' + r.reason] ? LT['reason.' + r.reason] : null;
  return key ? T(key) : T(LT['reason.other'], { text: r.text || r.reason || '?' });
};

export function installLinkDraw({ engine, host, binding, mirror, links, layer, commands }) {
  const ov = engine.overlay;
  const A = mirror.A;
  let mode = null;                 // 'one' | 'two' | null
  let source = null;               // id агента, от которого тянут (onLinkDrawStart)
  let field = null;                // открытое поле описания
  let keep = false;                // постоянный режим (двойной щелчок)
  let lastOn = { m: null, t: 0 };  // когда и какой режим включили — для двойного щелчка
  let token = 0;                   // включение режима (ответ «с кем можно» от прошлого включения — мимо)
  let targets = null;              // ответ link_targets этого включения: { links: Set | null, waits: Set | null } (null — с кем угодно)

  const act = (body) => (body >= 0 ? binding.activityOfNode(body) : null);
  const slotOf = (id) => { const a = mirror.byId.get(id); return a === undefined ? -1 : a; };
  const sameRoom = (x, y) => A.room[slotOf(x)] === A.room[slotOf(y)];
  const can = (x, y) => links.canWrite(x, y, sameRoom(x, y)) === true;
  const tip = (key, p) => resolve(T(key, p));
  const kindOf = kindOfIn(mirror);
  // подстановки с видом активности (агент / тул) для текстов связей — на языке интерфейса
  const names = (x, y) => phrases(kindOf(x), x, kindOf(y || x), y || '', Lang.current());

  function dragText() { return source ? tip(mode === 'two' ? LT.dragTwo : LT.dragOne, names(source)) : null; }

  const busState = () => (mode ? { kind: keep ? 'drawLinksKeep' : 'drawLinks', id: mode } : null);
  const setOf = (t) => (t && !t.any && Array.isArray(t.activities) ? new Set(t.activities) : null);
  const AGENTS = { agents: true, tools: false, beads: false, gui: false }, NOBODY = { agents: false, tools: false, beads: false, gui: false };
  const bodiesOf = (ids) => [...ids].filter(isAgentId).map((id) => binding.nodeOfActivity(id)).filter((b) => b >= 0);
  // Цели бекенда → ответ движку: 'any' (по родам режима — агенты) или тела агентов из списка
  const answerOf = (t) => { const S = setOf(t); return S ? bodiesOf(S) : 'any'; };
  const bodyOfNodeId = (nid) => (nid == null ? -1 : parseInt(String(nid), 10));   // id ноды движка — «индекс.поколение»
  const isAgentId = (id) => { const a = slotOf(id); return a >= 0 && A.present[a] && A.kind[a] === KIND.AGENT; };

  // Включить режим m: сразу видно, что кнопка нажата; движок — когда бекенд сказал «с кем можно» (2.8).
  async function start(m) {
    if (m === 'erase' ? !links.caps.eraseLinks : !links.caps.drawLinks) return;
    if (field) closeField(true);
    if (mode) engine.stopDrawLinks();
    mode = m; keep = false; targets = null;
    const my = ++token;
    layer.setClickMode('off');
    Bus.set(DRAW_MODE, busState(), 'graph');
    if (m === 'one') {
      // вопросы задаёт движок по ходу рисования (onLinkDrawAskSources / onLinkDrawAskTargets ниже)
      targets = { links: null, waits: null };
      engine.startDrawLinks({
        style: { asset: 'link', arrow: 'end', opacity: 1, heightMul: 1 },
        from: AGENTS, to: AGENTS, ask: true,
        idleTooltip: tip(LT.idleOne), tooltip: null,
      });
      engine.wakeUpDude(); Clock.wake();
      return;
    }
    const r = await commands.send(INTENT.LINK_TARGETS, { mode: m });
    if (my !== token || mode !== m) return;                   // за время вопроса режим сменили или выключили
    if (r.status !== 'done' || !r.value) { stop(); console.warn('[связи] link_targets:', r.reason || r.status); return; }
    targets = { links: setOf(r.value.links), waits: setOf(r.value.waits) };
    applyTargets(m, 0);
  }
  // Режим движка по ответу «с кем можно» (двусторонняя / стёрка). Повторный вызов — с новым списком, режим тот же.
  function applyTargets(m, tries) {
    clearTimeout(bodyTimer);
    if (m === 'erase') {
      // стёрка (С-20…С-24): режим движка «без рисования» — ни источников, ни целей; щелчок по линии — onOverlayClick
      // над стираемой линией — ластик крупнее (ручка движка cursorOverLink, Д-21)
      engine.startDrawLinks({ from: false, to: false, cursor: ERASE_CURSOR(), cursorOverLink: ERASE_CURSOR_HOT(), idleTooltip: tip(LT.idleErase), tooltip: null });
      layer.setClickMode('erase', links.caps.cancelWaits, eraseAllowed);
      engine.setEmitterLinkPick({ canPick: (id, info) => canDetach(info && info.activityId) });   // линия к родителю (Д-32)
    } else {
      // двусторонняя: агент ↔ агент (С-12); бекенд ограничил — только агенты из ответа, остальные бледнеют
      const L = targets.links;
      engine.startDrawLinks({
        style: { asset: 'link', arrow: 'both', opacity: 1, heightMul: 1 },
        from: L ? NOBODY : AGENTS, to: L ? NOBODY : AGENTS, allow: L ? bodiesOf(L) : undefined,
        idleTooltip: tip(LT.idleTwo),
        tooltip: null,
      });
      // агент из ответа ещё без тела (родился только что) — режим перезапустить, когда тело появится
      if (L && tries < BODY_WAIT_TRIES && [...L].some((id) => isAgentId(id) && binding.nodeOfActivity(id) < 0)) {
        bodyTimer = setTimeout(() => { if (mode === m && !source) applyTargets(m, tries + 1); }, BODY_WAIT_MS);
      }
    }
    engine.wakeUpDude(); Clock.wake();
  }
  let bodyTimer = 0, refreshTimer = 0, refreshAfterDrag = false;
  function scheduleRefresh() {
    if (mode !== 'two' && mode !== 'erase') return;
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refresh, REFRESH_MS);
  }
  async function refresh() {
    if (mode !== 'two' && mode !== 'erase' || !targets) return;
    if (source) { refreshAfterDrag = true; return; }            // посреди протяжки режим не перезапускаем
    const m = mode, my = token;
    const r = await commands.send(INTENT.LINK_TARGETS, { mode: m });
    if (my !== token || mode !== m) return;
    if (r.status !== 'done' || !r.value) { console.warn('[связи] link_targets:', r.reason || r.status); return; }   // прежний список — в силе
    targets = { links: setOf(r.value.links), waits: setOf(r.value.waits) };
    if (source) { refreshAfterDrag = true; return; }
    applyTargets(m, 0);
  }
  function afterDrag() { if (refreshAfterDrag) { refreshAfterDrag = false; scheduleRefresh(); } }
  // что можно стереть по ответу бекенда: связь — оба конца в списке, ожидание — тул ожидания в списке
  function eraseAllowed(line) {
    if (!targets) return false;
    if (line.kind === 'pair') return !targets.links || (targets.links.has(line.from) && targets.links.has(line.to));
    return !targets.waits || targets.waits.has(line.from);
  }
  // действие сделано: на одно действие — выключиться
  function done() { if (mode && !keep) stop(); }
  // кнопка или клавиша: тот же режим быстро ещё раз — постоянный; медленно — выключить; другой — включить его
  function toggle(m) {
    const now = performance.now();
    if (mode === m) {
      if (!keep && lastOn.m === m && now - lastOn.t < DBL_MS) { keep = true; Bus.set(DRAW_MODE, busState(), 'graph'); return; }
      stop();
      return;
    }
    lastOn = { m, t: now };
    start(m);
  }
  function stop() {
    if (field) closeField(true);
    if (!mode) return;
    mode = null; source = null; keep = false; targets = null; token++;
    clearTimeout(refreshTimer); clearTimeout(bodyTimer); refreshAfterDrag = false;
    engine.setEmitterLinkPick(false);
    layer.setClickMode('nav');
    engine.stopDrawLinks();
    Bus.set(DRAW_MODE, null, 'graph');
    engine.wakeUpDude(); Clock.wake();
  }

  // --- стёрка: щелчок по линии (С-22…С-24) ---
  let reasonTimer = 0;
  const idleTip = () => tip(mode === 'erase' ? LT.idleErase : mode === 'two' ? LT.idleTwo : LT.idleOne);
  function showReason(text) {
    clearTimeout(reasonTimer);
    engine.setDrawIdleTooltip(text);
    reasonTimer = setTimeout(() => { if (mode) engine.setDrawIdleTooltip(idleTip()); }, SHOW_REASON_MS);
  }

  // --- стёрка: линия к родителю = «Оторвать от родителя» (Д-32) ---
  // можно ли: нода агента или тула (не комната), ещё не оторвана; права и зону решает бекенд при щелчке
  function canDetach(id) {
    const a = id ? slotOf(id) : -1;
    return a >= 0 && A.present[a] && A.kind[a] !== KIND.ROOM && guiMeta(A, a, 'gui.detached') !== true;
  }
  engine.onEmitterLinkHover = (nid, info) => {
    if (mode !== 'erase') return;
    const x = info && info.activityId;
    engine.setDrawIdleTooltip(x ? tip(LT.lineParent, names(x)) : idleTip());
  };
  engine.onEmitterLinkClick = async (nid, info) => {
    const x = info && info.activityId;
    if (mode !== 'erase' || !canDetach(x)) return;
    // тот же вызов, что у формы настроек активности: модуль gui, вкладка «Внешний вид», ключ detached
    const my = token;                                       // включение режима: за время вопроса его могли сменить
    const r = await commands.send(INTENT.ACTIVITY_SETTINGS_SET, { activity: x, module: 'gui', tab: 'look', changes: { detached: true }, reset: [], language: Lang.current() });
    if (my !== token) return;                               // режим уже другой — ответ не про него
    const err = r.status === 'done' ? r.value && r.value.result && r.value.result.detached : null;
    if (r.status === 'done' && !err) { done(); return; }   // нода оторвётся по факту (мета gui.detached)
    if (mode === 'erase') showReason(resolve(T(LT.notDetached, { reason: err ? err : reasonText(r) })));
  };
  engine.onOverlayClick = async (h, info) => {
    if (!mode) { layer.navigate(h, info ? info.sx : 0, info ? info.sy : 0); return; }   // путеводная нить (С-28)
    if (mode !== 'erase') return;
    const line = layer.lineOf(h);
    if (!line) return;
    if (line.kind === 'wait' && !links.caps.cancelWaits) return;
    if (!eraseAllowed({ kind: line.kind, from: line.kind === 'pair' ? line.a : line.tool, to: line.kind === 'pair' ? line.b : line.target })) return;
    ov.fade(h, 0.3, 150); engine.wakeUpDude();               // «удаляется» — до ответа
    const my = token;
    const r = line.kind === 'pair'
      ? await commands.send(INTENT.LINK_REMOVE, { from: line.a, to: line.b })
      : await commands.send(INTENT.WAIT_CANCEL, { tool: line.tool });
    if (r.status === 'done') { if (my === token) done(); return; }   // линия уйдёт по факту; режим сменили — не трогать
    if (ov.isLive(h)) { ov.fade(h, 1, 150); engine.wakeUpDude(); }
    if (my === token && mode === 'erase') showReason(resolve(T(line.kind === 'pair' ? LT.notRemoved : LT.notCancelled, { reason: reasonText(r) })));
  };

  // --- события движка ---
  engine.onLinkDrawSnapEnter = (fromId, toId, info) => {
    const x = act(info.from), y = act(info.to);
    if (x && y) info.setTooltip(tip(mode === 'two' ? LT.snapTwo : LT.snapOne, names(x, y)));
  };
  engine.onLinkDrawSnapLeave = (fromId, toId, info) => { info.setTooltip(dragText()); };
  engine.onLinkDrawCancelled = (info) => {
    const x = source;
    source = null;
    afterDrag();
    if (!info || !x) return;
    // односторонняя (Д-24): отпустили на агенте, которому от этого источника нельзя, или бекенд не ответил вовремя
    if (info.reason === 'not_allowed' && info.over != null) { const y = act(bodyOfNodeId(info.over)); if (y && y !== x) showReason(tip(LT.cannotOne, names(x, y))); }
    else if (info.reason === 'timeout') showReason(tip(LT.askTimeout, names(x)));
  };

  // Д-24: вопросы односторонней. «От кого» — любой агент (в каноне вопроса нет); «к кому от X» — бекенду. Ответ опоздал
  // (вопрос умер — режим сменили, новая протяжка) — движок его не примет (q.alive); отказ — никому (линию отпустят).
  engine.onLinkDrawAskSources = (q) => q.answer('any');
  engine.onLinkDrawAskTargets = async (fromId, q) => {
    const x = act(bodyOfNodeId(fromId));
    if (mode !== 'one' || !x) { q.answer([]); return; }
    const r = await commands.send(INTENT.LINK_TARGETS, { mode: 'one', from: x });
    if (!q.alive) return;
    q.answer(r.status === 'done' && r.value ? answerOf(r.value.links) : []);
  };
  engine.onLinkDrawn = (fromId, toId, info) => {
    const x = act(info.from), y = act(info.to);
    source = null;
    afterDrag();
    if (!x || !y || x === y) return { keepMode: true, keepLink: false };
    const needXY = !can(x, y), needYX = mode === 'two' && !can(y, x);
    if (!needXY && !needYX) {                          // С-14: уже есть всё нужное — идемпотентно
      const h = layer.handleOf(x, y);
      if (h >= 0) ov.glow(h, { dir: 'forward', ms: 500 });
      showReason(tip(mode === 'two' ? LT.alreadyTwo : LT.alreadyOne, names(x, y)));   // сказать, почему ничего не случилось
      return { keepMode: true, keepLink: false };
    }
    if (field) closeField(true);
    const stamp = layer.setPending(x, y, mode === 'two');   // одна линия на пару — её рисует слой (обязанность хозяина)
    layer.reconcileNow(performance.now());
    openField(x, y, mode === 'two', pointerKey(info.event || {}));
    if (field) field.stamp = stamp;
    return { keepMode: true, keepLink: false };
  };

  // протяжка началась (Д-19): источник известен — тултип с его id
  engine.onLinkDrawStart = (fromId, info) => {
    source = act(info.from);
    if (source) info.setTooltip(dragText());
  };

  // Клавиши. Esc: открыто поле — закрыть его (где бы ни был фокус, кроме чужого поля ввода); иначе — выход из режима.
  // A / Shift+A / E (по физической клавише — раскладка не важна): режимы, дважды — постоянный; в полях ввода — нет.
  const editable = (t) => !!(t && (t.isContentEditable || t.closest?.('[data-text-editor]') || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)));
  const onKey = (e) => {
    if (e.defaultPrevented || e.isComposing || (field && field.owner !== pointerKey(e))) return;
    const t = e.target, foreign = editable(t) && !(field && t === field.input);
    if (e.key === 'Escape') {
      if (foreign) return;
      if (field) { if (!field.busy) { e.preventDefault(); closeField(true); } return; }
      // посреди протяжки — отменить её, режим остаётся; без протяжки — выйти из режима
      if (mode) { e.preventDefault(); if (!engine.cancelLinkDraw()) stop(); }
      return;
    }
    if (editable(t) || e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
    let m = null;
    if (e.code === 'KeyA') m = e.shiftKey ? 'two' : 'one';
    else if (e.code === 'KeyE' && !e.shiftKey) m = 'erase';
    if (!m || (m === 'erase' ? !links.caps.eraseLinks : !links.caps.drawLinks)) return;
    e.preventDefault();
    Bus.emit(DRAW, 'toggle:' + m, 'key');
  };
  const offKeys = engine.inputPort?.listenKeys?.(host, onKey);
  window.addEventListener('keydown', onKey);

  // Пан при открытом поле: фокус уходит с поля; отпустили холст — вернуть, если фокус никуда больше не ушёл
  let refocus = false;
  const onDown = (e) => { refocus = !!(field && document.activeElement === field.input && host.contains(e.target)); };
  const onUp = () => {
    if (!refocus) return;
    refocus = false;
    setTimeout(() => {
      const a = document.activeElement;
      if (field && !field.owner && !field.busy && (!a || a === document.body || host.contains(a))) field.input.focus({ preventScroll: true });
    }, 0);
  };
  window.addEventListener('pointerdown', onDown, true);
  window.addEventListener('pointerup', onUp, true);

  // --- поле «зачем эта связь?» (С-18) ---
  function openField(x, y, both, owner) {
    const box = document.createElement('div');
    box.className = 'link-note';
    const input = document.createElement('input');
    input.type = 'text';
    input.className = 'link-note__input';
    bindAttr(input, ['placeholder'], LT.notePlaceholder);
    const hint = document.createElement('div');
    hint.className = 'link-note__hint';
    const syncHint = () => { if (!hint.dataset.error) hint.textContent = resolve(T(LT.noteHint)); };
    syncHint();
    const offLang = Lang.watch(syncHint);
    // шаблон — на языке интерфейса (автор текста — человек), нет такого — на языке ядра, иначе любой
    const tpl = both ? links.caps.noteTwo : links.caps.noteOne, ui = Lang.current();
    const lang = tpl[ui] != null ? ui : tpl[Lang.backend()] != null ? Lang.backend() : Object.keys(tpl)[0];
    const def = lang != null ? tpl[lang] : '';
    // места {to}, {to:dat}, {from}, {a}, {b}… — оборот «вид + id» в нужном падеже на языке шаблона (links/names.js)
    input.value = fillNames(def, { to: y, from: x, a: x, b: y }, kindOf, lang || ui);
    box.append(input, hint);
    box.addEventListener('pointerdown', (e) => e.stopPropagation());
    document.body.appendChild(box);                    // вне хоста движка (его нажатия — не наши), координаты — окна
    const ctrl = {};
    const command = e => {
      if (!field || field.input !== input || e.isComposing || e.keyCode === 229) return false;
      if (e.key !== 'Escape' && e.key !== 'Enter') return false;
      e.preventDefault();
      e.stopPropagation();
      if (!field.busy && !e.repeat) {
        if (e.key === 'Escape') closeField(true);
        else submit();
      }
      return true;
    };
    const surface = bindField(ctrl, box, input, {command});
    field = { box, input, hint, x, y, both, owner, surface, busy: false, raf: 0, offLang };
    input.addEventListener('keydown', command);
    place();
    requestAnimationFrame(() => {
      if (field?.input !== input || !ctrl.canEdit(owner)) return;
      if (owner) ctrl.focus(owner);
      else input.focus({preventScroll: true});
      surface.selectAll(owner);
    });
  }

  // Поле — над серединой ВИДИМОЙ части дуги, каждый кадр (владелец, 13.10.2026: агенты далеко — середина всей дуги
  // за экраном). Дугу пробуем в SAMPLES точках (ov.screenPointOf, Д-18), берём видимый кусок (внутри открытой части
  // графа с отступом EDGE) и ставим поле над его серединой. Дуги на экране нет — поле прячется. Только пока поле
  // открыто: SAMPLES объектов-точек за кадр.
  const SAMPLES = 24, EDGE = 40;
  function place() {
    if (!field) return;
    const h = layer.handleOf(field.x, field.y);
    let p = null;
    if (h >= 0) {
      const ins = engine.getViewInsets(), W = host.clientWidth - ins.right, H = host.clientHeight - ins.bottom;
      let t0 = -1, t1 = -1;
      for (let k = 0; k <= SAMPLES; k++) {
        const t = k / SAMPLES, q = ov.screenPointOf(h, t);
        if (!q || q.x < ins.left + EDGE || q.x > W - EDGE || q.y < ins.top + EDGE || q.y > H - EDGE) continue;
        if (t0 < 0) t0 = t;
        t1 = t;
      }
      if (t0 >= 0) p = ov.screenPointOf(h, (t0 + t1) / 2);
    }
    if (!p) field.box.style.visibility = 'hidden';
    else {
      const hr = host.getBoundingClientRect();
      field.box.style.visibility = '';
      field.box.style.transform = `translate(${Math.round(hr.left + p.x)}px, ${Math.round(hr.top + p.y)}px) translate(-50%, calc(-100% - 10px))`;
    }
    field.raf = requestAnimationFrame(place);
  }

  function closeField(cancel) {
    if (!field) return;
    const f = field; field = null;
    cancelAnimationFrame(f.raf);
    f.surface.close();
    f.offLang();
    f.box.remove();
    if (cancel) layer.clearPending(f.x, f.y, f.stamp);
    engine.wakeUpDude(); Clock.wake();
  }

  async function submit() {
    const f = field;
    if (!f || f.busy) return;
    f.busy = true;
    f.input.disabled = true;
    const note = f.input.value.trim();
    const my = token;                                          // включение режима на момент отправки
    const r = await commands.send(INTENT.LINK_ADD, { from: f.x, to: f.y, direction: f.both ? 'both' : 'forward', note });
    if (r.status === 'done') {
      // Права по факту приходят штатно (уведомление «права изменились» → переспрос); нарисованное снимаем, когда
      // права подтвердились (или через CONFIRM_MS — тогда линия покажет то, что есть на самом деле).
      if (field === f) closeField(false);
      if (my === token) done();                                // на одно действие — режим выключается (если не сменили)
      const have = () => can(f.x, f.y) && (!f.both || can(f.y, f.x));
      await new Promise((ok) => {
        if (have()) { ok(); return; }
        const t = setTimeout(fin, CONFIRM_MS);
        const off = links.watch((what) => { if (what === 'rights' && have()) fin(); });
        function fin() { clearTimeout(t); off(); ok(); }
      });
      layer.clearPending(f.x, f.y, f.stamp);
      return;
    }
    layer.clearPending(f.x, f.y, f.stamp);
    if (field !== f) return;
    f.box.classList.add('link-note--error');
    f.hint.dataset.error = '1';
    f.hint.textContent = resolve(T(LT.notMade, { reason: reasonText(r) }));
    setTimeout(() => { if (field === f) closeField(false); }, 2500);
  }

  const offs = [
    Bus.on(DRAW, (want) => {
      if (typeof want === 'string' && want.startsWith('toggle:')) toggle(want.slice(7));
      else stop();
    }),
    links.watch((what) => {
      if (what === 'rights') { scheduleRefresh(); return; }
      if (what !== 'caps') return;
      if (mode === 'erase' ? !links.caps.eraseLinks : mode && !links.caps.drawLinks) stop();
      else if (mode === 'erase' && targets) layer.setClickMode('erase', links.caps.cancelWaits, eraseAllowed);
    }),
    mirror.watch((ch) => {
      if (mode !== 'two' && mode !== 'erase') return;
      if (ch.world || ch.gone.length) { scheduleRefresh(); return; }
      for (const set of [ch.created, ch.died]) for (const a of set) if (A.kind[a] === KIND.AGENT) { scheduleRefresh(); return; }
    }),
    Lang.watch(() => { if (mode) engine.setDrawIdleTooltip(tip(mode === 'erase' ? LT.idleErase : mode === 'two' ? LT.idleTwo : LT.idleOne)); }),
  ];

  return {
    get mode() { return mode; },
    destroy() {
      stop();
      for (const off of offs) off();
      offKeys?.();
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('pointerdown', onDown, true);
      window.removeEventListener('pointerup', onUp, true);
      engine.onLinkDrawStart = engine.onLinkDrawSnapEnter = engine.onLinkDrawSnapLeave = engine.onLinkDrawCancelled = engine.onLinkDrawn = engine.onOverlayClick = null;
      engine.onLinkDrawAskSources = engine.onLinkDrawAskTargets = null;
      clearTimeout(reasonTimer);
    },
  };
}
