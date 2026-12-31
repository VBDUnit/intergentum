// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРАВАЯ ПАНЕЛЬ — всё «крупное» поверх графа.

   Граф остаётся всегда; панель выдвигается справа ПОВЕРХ него (граф не сдвигается и не меняет размер), левый край —
   сплиттер. Закрыли последнюю вкладку — панель прячется сама; кнопка панели в полосе видна всегда (app/shell.js;
   пустая панель — надпись «пусто»). Внутри — «просмотр» и закреплённые вкладки (как в VS Code): open() кладёт вещь в слот просмотра (прежний
   просмотр закрывается), pin — делает вкладку постоянной (двойной щелчок по вкладке просмотра — тоже). «×» на вкладке —
   закрыть; кнопка в полосе панели — спрятать (вкладки остаются).

   Что открывается — «виды» (kinds): defineKind(kind, { title(id) → строка | ссылка на текст, create(id, ctx) →
   содержимое, tabHint? — текст подсказки вкладки, onTabClick?(id) — человек выбрал вкладку, onTabDblClick?(id),
   tone?(id) — цвет вкладки (цвет активности; сменился — retone(kind, id)), ownsSelection? — пока вкладка такого вида
   активна, на выделение (П-3) панель не реагирует: его ведёт хозяин вида (настройки активности — settings-focus.js) }).
   Двойной щелчок по вкладке просмотра ещё и закрепляет её (как в VS Code). Содержимое — { el, onShow?(), onHide?(),
   destroy?(), requestClose?(done) }: показано только содержимое активной вкладки, остальные спят (onHide).
   requestClose — содержимое, которому есть что терять (несохранённый файл): панель перед закрытием вкладки (крестик,
   средняя кнопка, вытеснение просмотра) показывает её и спрашивает; done(true) — закрыть, done(false) — оставить.
   mark(kind, id, flag, on) — пометка на вкладке (data-<flag>: 'dirty' — точка «изменён»).

   Закрытая панелью часть графа — cover (px справа); смена ширины и показа — через watch: граф передаёт её движку,
   и перелёты камеры вписывают ноду в открытую часть (Д-14).

   Щелчок по ноде (П-3) — подписка на «выделено» (шина): панель спрятана — ничего; есть вкладка этой активности —
   переключиться на неё; нет — ничего (камера не летит: перелёт по щелчку — только у вкладки настроек активности, её
   ведёт settings-focus.js; владелец, 19.10.2026). Ручки — CLICK ниже.

   Ширина по умолчанию (П-7) — min(W/2, H·16/9) области графа; ширина, выбранная сплиттером, запоминается у
   пользователя (localStorage — удобство одного браузера). open(kind, id, { width }) — желаемая ширина: берётся, когда
   панель открывается заново (спрятана и закреплённых вкладок нет), иначе остаётся та, что была. Анимаций размера нет (правило проекта); появление —
   сдвигом. */

import { Splitter } from '../../vendor/controls/l4/splitter.js';
import { bindAction, inputPort } from '../../vendor/controls/l1/input.js';
import { tip, untip } from '../app/tips.js';
import { Bus } from '../core/bus.js';
import { resolve, Lang, bindAttr } from '../core/lang/index.js';
import { panelTexts } from './texts.js';
import { loadValue, saveValue } from '../core/local-store.js';

const KEY = 'intergentum.panel';
const MIN_W = 300, MIN_GRAPH_W = 160;

/* П-3, ручки поведения щелчка по ноде (вывести в настройки — потом). */
export const CLICK = {
  activateTab: true,      // есть вкладка этой активности — переключиться на неё
};

const keyOf = (kind, id) => `${kind}:${id}`;

export function createSidePanel(ctx) {
  const kinds = new Map();
  const tabs = new Map();          // ключ → { kind, id, content, tabEl, pinned }
  let order = [];                  // ключи закреплённых в порядке открытия
  let preview = null;              // ключ вкладки просмотра
  let active = null;
  let shown = false;
  let host = null, root = null, strip = null, body = null, splitter = null, ro = null;
  let areaW = 0, areaH = 0, userW = readW();
  const watchers = new Set();

  function readW() { const v = +loadValue(KEY, 0); return v > 0 ? v : 0; }
  function writeW(v) { saveValue(KEY, Math.round(v)); }

  // --- геометрия ---
  function defaultW() { return Math.min(areaW / 2, areaH * 16 / 9); }
  // Желаемая ширина того, что открывают (open(…, { width })), — только когда панель открывается заново: спрятана и
  // закреплённых вкладок нет (владелец, 19.10.2026). Иначе ширина та, что была. Сплиттер её отменяет.
  let wishW = 0;
  function width() {
    const w = wishW || userW || defaultW();
    return Math.max(MIN_W, Math.min(w, areaW - MIN_GRAPH_W));
  }
  let lastW = -1;
  function applyW() {
    if (!root) return;
    const w = Math.round(width());
    root.style.width = w + 'px';
    if (w !== lastW) { lastW = w; for (const fn of watchers) fn(); }   // ширина — часть «закрытого» (cover)
  }

  // --- построение ---
  function mount(h) {
    host = h;
    root = document.createElement('div');
    root.className = 'side-panel';
    root.dataset.shape = 'warm';
    strip = document.createElement('div');
    strip.className = 'side-panel__strip';
    const tabsBox = document.createElement('div');
    tabsBox.className = 'side-panel__tabs';
    const hideBtn = document.createElement('button');
    hideBtn.type = 'button';
    hideBtn.className = 'side-panel__hide';
    hideBtn.textContent = '⟩';
    bindAttr(hideBtn, ['aria-label'], panelTexts.hide); tip(hideBtn, panelTexts.hide);
    const hide = bindAction(hideBtn, () => setShown(false), () => shown);
    offs.push(() => { hide.close(); untip(hideBtn); });
    strip.append(tabsBox, hideBtn);
    body = document.createElement('div');
    body.className = 'side-panel__body';
    const empty = document.createElement('div');
    empty.className = 'side-panel__empty';
    body.appendChild(empty);
    const syncEmpty = () => { empty.textContent = resolve(panelTexts.empty); };
    syncEmpty();
    root.append(strip, body);
    host.appendChild(root);

    splitter = Splitter.lease();
    const grip = document.createElement('div');
    grip.className = 'side-panel__grip';
    root.appendChild(grip);
    let w0 = 0;
    splitter.mount(grip, {
      orient: 'vertical',
      onDragStart() { w0 = width(); },
      onDrag(dx) { wishW = 0; userW = Math.max(MIN_W, Math.min(w0 - dx, areaW - MIN_GRAPH_W)); applyW(); },
      onDragEnd() { writeW(userW); },
    });

    ro = new ResizeObserver((es) => { const r = es[0].contentRect; areaW = r.width; areaH = r.height; applyW(); });
    ro.observe(host);
    root.__tabsBox = tabsBox;
    offs.push(Lang.watch(() => { syncEmpty(); for (const t of tabs.values()) syncTabLabel(t); }));
    sync();
  }

  // --- вкладки ---
  function syncTabLabel(t) {
    const k = kinds.get(t.kind);
    t.tabEl.querySelector('.side-panel__tab-label').textContent = resolve(k.title(t.id));
  }

  function makeTab(t) {
    const el = document.createElement('div');
    el.className = 'side-panel__tab';
    el.dataset.kind = t.kind;
    if (t.nature) el.dataset.nature = t.nature;
    const label = document.createElement('span');
    label.className = 'side-panel__tab-label';
    const x = document.createElement('button');
    x.type = 'button';
    x.className = 'side-panel__tab-x';
    x.textContent = '×';
    bindAttr(x, ['aria-label'], panelTexts.close); tip(x, panelTexts.close);
    el.append(label, x);
    const kd = kinds.get(t.kind);
    if (kd.tabHint) bindAttr(el, 'title', kd.tabHint);
    const enabled = () => shown && tabs.get(t.key) === t;
    const request = () => askClose(t.key);
    const select = bindAction(el, () => {
      activate(t.key);
      kd.onTabClick?.(t.id);
    }, enabled, null, {
      preserveFocus: true,
      accept: e => !x.contains(e.target),
      middle: request,
      double() {
        pin(t.key);
        kd.onTabDblClick?.(t.id);
      },
    });
    const dismiss = bindAction(x, request, enabled, null, {middle: request});
    t.releaseTab = () => { select.close(); dismiss.close(); untip(x); };
    t.tabEl = el;
    syncTabLabel(t);
    paintTone(t);
  }

  // цвет вкладки (вид с tone(id) — цвет активности); пусто — без цвета
  function paintTone(t) {
    const kd = kinds.get(t.kind);
    const c = kd.tone ? kd.tone(t.id) : null;
    if (c) t.tabEl.style.setProperty('--tab-tone', c); else t.tabEl.style.removeProperty('--tab-tone');
    t.tabEl.toggleAttribute('data-tone', !!c);
  }

  function sync() {
    if (!root) return;
    const box = root.__tabsBox;
    const keys = [...order, ...(preview ? [preview] : [])];
    // У неизменившихся вкладок сохраняем DOM-фокус и начатые нажатия.
    keys.forEach((k, index) => {
      const t = tabs.get(k);
      if (t.pinned) delete t.tabEl.dataset.preview; else t.tabEl.dataset.preview = '';
      if (k === active) t.tabEl.dataset.active = ''; else delete t.tabEl.dataset.active;
      if (box.children[index] !== t.tabEl) box.insertBefore(t.tabEl, box.children[index] || null);
    });
    if (!shown && root.hasAttribute('data-shown')) {
      inputPort(root.ownerDocument)?.cancelWithin(strip);
      splitter?.cancelDrag();
    }
    if (shown) root.dataset.shown = ''; else delete root.dataset.shown;
    root.toggleAttribute('data-empty', tabs.size === 0);
    for (const fn of watchers) fn();
  }

  function hideContent(t) {
    if (!t.visible) return;
    t.visible = false;
    inputPort(t.content.el.ownerDocument)?.cancelWithin(t.content.el);
    t.content.onHide?.();
    t.content.el.hidden = true;
  }

  function showContent(k) {
    for (const [key, t] of tabs) {
      const on = shown && key === k;
      if (on && !t.visible) { t.content.el.hidden = false; t.visible = true; if (t.content.onShow) t.content.onShow(); }
      else if (!on) hideContent(t);
    }
  }

  function activate(k) {
    if (!tabs.has(k)) return;
    active = k;
    showContent(k);
    sync();
  }

  function setShown(v) {
    shown = !!v;
    showContent(active);
    sync();
  }

  // Закрыть по просьбе человека: содержимое со своим requestClose сначала спрашивают (вкладку показывают).
  function askClose(k, then) {
    const t = tabs.get(k);
    if (!t) { if (then) then(true); return; }
    if (!t.content.requestClose) { close(k); if (then) then(true); return; }
    activate(k);
    if (!shown) setShown(true);
    // Сохранение может закончиться после отмены, нового вопроса или
    // повторного открытия того же файла. Ответ относится к одному запросу.
    const answer = ok => {
      if (tabs.get(k) !== t || t.answer !== answer) return;
      t.answer = null;
      if (ok) close(k);
      then?.(!!ok);
    };
    t.answer = answer;
    t.content.requestClose(answer);
  }

  function close(k) {
    const t = tabs.get(k);
    if (!t) return;
    t.answer = null;
    t.releaseTab();
    t.tabEl.remove();
    hideContent(t);
    if (t.content.destroy) t.content.destroy();
    t.content.el.remove();
    tabs.delete(k);
    order = order.filter((x) => x !== k);
    if (preview === k) preview = null;
    if (active === k) active = order.length ? order[order.length - 1] : preview;
    if (tabs.size === 0) shown = false;            // закрыли последнюю — панель прячется сама
    showContent(active);
    sync();
  }

  function pin(k) {
    const t = tabs.get(k);
    if (!t || t.pinned) return;
    t.pinned = true;
    if (preview === k) preview = null;
    order.push(k);
    sync();
  }

  /* Открыть вещь в панели: уже открыта — показать; иначе — в слот просмотра (прежний просмотр закрывается) или сразу
     закреплённой (opts.pin). Панель показывается. */
  function open(kind, id, opts = {}) {
    const k = keyOf(kind, id);
    if (!shown && !order.length) { wishW = opts.width > 0 ? opts.width : 0; applyW(); }
    let t = tabs.get(k);
    if (!t) {
      const kd = kinds.get(kind);
      if (!kd) throw new Error('[panel] неизвестный вид: ' + kind);
      // просмотр вытесняется новой вещью; если ему есть что терять — сначала спросить (и открыть уже после ответа)
      if (!opts.pin && preview && tabs.get(preview).content.requestClose) {
        askClose(preview, (ok) => { if (ok) open(kind, id, opts); });
        return;
      }
      if (!opts.pin && preview) close(preview);
      const content = kd.create(id, ctx);
      content.el.hidden = true;
      content.el.classList.add('side-panel__content');
      body.appendChild(content.el);
      t = { key: k, kind, id, content, pinned: false, visible: false, nature: kd.nature ? kd.nature(id) : null };
      makeTab(t);
      tabs.set(k, t);
      if (opts.pin) { t.pinned = true; order.push(k); } else preview = k;
    } else if (opts.pin) pin(k);
    shown = true;
    activate(k);
  }

  // --- П-3: щелчок по ноде ---
  const offs = [];
  offs.push(Bus.watch('selected', (v, prev, from) => {
    if (!shown || !v || v.kind !== 'activity' || from === 'panel') return;
    // активна вкладка вида, который сам ведёт выделение (настройки активности) — панель не вмешивается
    const at = active && tabs.get(active);
    if (at && kinds.get(at.kind).ownsSelection) return;
    const k = keyOf('activity', v.id);
    if (tabs.has(k)) { if (CLICK.activateTab) activate(k); return; }
  }));

  return {
    mount,
    defineKind(kind, desc) { kinds.set(kind, desc); },
    open,
    /* Содержимое открытой вкладки (что вернул create вида) или null. */
    contentOf(kind, id) { const t = tabs.get(keyOf(kind, id)); return t ? t.content : null; },
    pin, close, activate,
    /* Цвет вкладки поменялся (цвет активности) — перечитать у вида tone(id). */
    retone(kind, id) { const t = tabs.get(keyOf(kind, id)); if (t && t.tabEl) paintTone(t); },
    mark(kind, id, flag, on) {
      const t = tabs.get(keyOf(kind, id));
      if (t && t.tabEl) t.tabEl.toggleAttribute('data-' + flag, !!on);
    },
    /* Что сейчас на виду в панели: { kind, id } | null (стенд, отладка). */
    // отладка и проверки стенда: содержимое вкладки (не для логики приложения)
    debugContent(kind, id) { const t = tabs.get(kind + ':' + id); return t ? t.content : null; },
    get active() { const t = active && tabs.get(active); return t ? { kind: t.kind, id: t.id } : null; },
    show() { setShown(true); }, hide() { setShown(false); }, toggle() { setShown(!shown); },
    get shown() { return shown; },
    get count() { return tabs.size; },
    /* Сколько px области графа закрыто справа (0 — спрятана): камере графа (engine.setViewInsets, Д-14). */
    get cover() { return shown && root ? Math.round(width()) : 0; },
    has(kind, id) { return tabs.has(keyOf(kind, id)); },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    destroy() {
      for (const k of [...tabs.keys()]) close(k);
      for (const off of offs) off();
      if (ro) ro.disconnect();
      if (splitter) Splitter.release(splitter);
      if (root) root.remove();
    },
  };
}
