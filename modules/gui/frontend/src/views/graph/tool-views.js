// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИДЫ НОД ТУЛОВ — свой интерфейс тула вместо чата (решение владельца 28.10; вклад модуля `.gui/tool_views/<имя>/`).

   Вид — модуль скрипта view.js модуля-владельца тула: `export function mount(host, api) → { destroy() }`. Он читает
   ленту своего тула (api.feed, событие 'feed') и рисует по ней что хочет; действие человека — api.post(текст):
   сообщение в ленту этого тула (намерение send_message окна, права — распознаватель). Состояние тула — в его ленте.

   Где живёт вид, решает бекенд (поле native реестра, настройка модуля gui [views].trusted): доверенный модуль — прямо в
   странице окна (быстро, наши контролы и LOD как у всего окна); прочие — в песочнице (core/sandbox-view.js) с тем же
   api через postMessage.

   api вида:
     activity { id, tool, alive }        feed — [{ id, author, own, timeUs, text, chunks: [{ kind, hint, size, text? }],
                                                    meta: [{ area, name, owner, value }] }] — сообщения по порядку
     lod (2 полный, 1 сжатый, 0 силуэт), lang, theme — сейчас; on('feed' | 'lod' | 'lang' | 'theme', fn) → снять
     post(text) → Promise<{ status, reason, text }>  — сообщение в ленту своего тула
     body(message, index) → Promise<Uint8Array> — тело бинарного чанка index сообщения своей ленты (письмо graphics3d
                                            12.11: кадр рендера в ноде); сообщения уже нет, чанк не бинарный — reject
     state / setState(v)                  — мелкое состояние вида (прокрутка, раскрытое): переживает скрытие ноды
     meta(message, owner, name)           — значение меты сообщения (глобальная: owner = null) или undefined
     pick({ ru, en } | строка)            — текст на языке окна
     controls { Button, TextField, TextArea, Toggle, Chip, Select } — контролы окна (lease / mount / update / release);
                                            ступень детализации доходит до них атрибутом data-lod корня вида
     el(tag, cls, parent)                 — элемент

   Нода тула с видом: вид и под ним запасной чат (кнопка в углу переключает); вид сломался — чат. */

import { bindAction } from '../../../vendor/controls/l1/input.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { TextField } from '../../../vendor/controls/l4/textfield.js';
import { TextArea } from '../../../vendor/controls/l4/textarea.js';
import { Toggle } from '../../../vendor/controls/l4/toggle.js';
import { Chip } from '../../../vendor/controls/l4/chip.js';
import { Select } from '../../../vendor/controls/l4/select.js';
import { Lang, t } from '../../core/lang/index.js';
import { toolViewTexts as TT } from './texts.js';
import { INTENT } from '../../link/commands.js';
import { createSandboxView, nativeModule, BASE_STYLES } from '../../core/sandbox-view.js';
import { maskMatches, viewMessages, metaOf } from './tool-view-data.js';

export { maskMatches, viewMessages, metaOf };

export const CONTROLS = Object.freeze({ Button, TextField, TextArea, Toggle, Chip, Select });
// те же контролы в песочнице: имя экспорта → файл vendor/controls/l4 (и его стили)
const SANDBOX_CONTROLS = [['Button', 'button'], ['TextField', 'textfield'], ['TextArea', 'textarea'], ['Toggle', 'toggle'], ['Chip', 'chip'], ['Select', 'select']];
const SANDBOX_STYLES = [...BASE_STYLES, ...SANDBOX_CONTROLS.map(([, f]) => `vendor/controls/l4/${f}.css`)];


const theme = () => (document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark');
export const pickText = (v) => (v == null ? '' : typeof v === 'string' ? v : v[Lang.current()] || v.en || Object.values(v)[0] || '');

// Реестр видов (из hello и уведомления tool_views) и исходники view.js (под токеном, один раз на вид).
export function createToolViews(mirror) {
  let list = [];
  const sources = new Map();          // id вида → Promise<текст>
  const watchers = new Set();
  const set = (views) => {
    list = Array.isArray(views) ? views.filter((v) => v && v.id && Array.isArray(v.tools)) : [];
    sources.clear();
    for (const fn of watchers) fn();
  };
  const off = mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value) set(value.tool_views);
    else if (kind === 'tool_views' && value) set(value.views);
  });
  function source(view) {
    let p = sources.get(view.id);
    if (!p) {
      const b = mirror.backendSource;
      // макет потока (стенд): исходник — копией по своему адресу рядом со страницей
      p = view.source_url && !b ? fetch(new URL(view.source_url, document.baseURI)).then((r) => { if (!r.ok) throw new Error(`view.js: ${r.status}`); return r.text(); })
        : !b ? Promise.reject(new Error('no backend'))
        : fetch(`${b.origin}/api/tool_view/${encodeURIComponent(view.id)}/source`, { headers: { 'X-Token': b.token }, cache: 'no-store' })
          .then((r) => { if (!r.ok) throw new Error(`view.js: ${r.status}`); return r.text(); });
      sources.set(view.id, p);
      p.catch(() => sources.delete(view.id));
    }
    return p;
  }
  return {
    match(toolName) { return toolName ? list.find((v) => v.tools.some((m) => maskMatches(m, toolName))) || null : null; },
    source,
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    get list() { return list; },
    destroy() { off(); watchers.clear(); },
  };
}

const savedStates = new Map();        // id активности → состояние вида (переживает скрытие ноды)

/* Нода тула с видом. makeChat() → контрол чата (как у обычной ноды тула). */
export function createToolViewControl({ view, activityId, toolName, mirror, commands, views, makeChat }) {
  const el = document.createElement('div');
  el.className = 'tview';
  const host = document.createElement('div');
  host.className = 'tview__host';
  host.dataset.lod = '2';
  const chatBox = document.createElement('div');
  chatBox.className = 'tview__chat';
  chatBox.hidden = true;
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'tview__toggle';
  el.append(host, chatBox, toggle);

  let mode = 'view', chat = null, mounted = null, sandbox = null, lod = 2, shownCtx = null, alive = true, feed = [];
  let generation = 0;
  const listeners = { feed: new Set(), lod: new Set(), lang: new Set(), theme: new Set() };
  const fire = (ev, v) => { for (const fn of listeners[ev]) { try { fn(v); } catch (e) { console.error('[вид тула]', e); } } };
  // Жив ли тул — по состоянию зеркала, а не только по событию смерти: тул мог умереть раньше, чем построили его ноду
  // (перезагрузка страницы, I-кадр) — события тогда уже не будет.
  const aliveNow = () => { const a = mirror.byId.get(activityId); return a !== undefined && !!mirror.A.present[a] && mirror.alive(a); };
  const activity = { id: activityId, tool: toolName, alive: aliveNow() };

  const api = {
    activity,
    get feed() { return feed; },
    get lod() { return lod; },
    get lang() { return Lang.current(); },
    get theme() { return theme(); },
    on(ev, fn) { const s = listeners[ev]; if (!s) return () => {}; s.add(fn); return () => s.delete(fn); },
    post(text) {
      const s = String(text ?? '').trim();
      if (!s) return Promise.resolve({ status: 'refused', reason: 'empty_message', text: null });
      return commands.send(INTENT.SEND_MESSAGE, { activity: activityId, chunks: [{ kind: 'text', text: s }] });
    },
    // Тело чанка — тем же путём, что у чата (mirror.fetchBody): сообщение ищется по id в ленте ЭТОГО тула — чужого вид
    // не достанет; переписанное сообщение с тем же id отдаёт тело на сейчас (кадр рендера — последний).
    body(message, index) {
      const m = message && message.id ? findMessage(message.id) : null;
      const c = m && Number.isInteger(index) ? m.chunks[index] : null;
      if (!c || c.kind !== 'binary') return Promise.reject(Object.assign(new Error('no such binary chunk'), { reason: 'message_gone' }));
      return mirror.fetchBody(m.slot, m.sgen, index);
    },
    get state() { return savedStates.get(activityId); },
    setState(v) { savedStates.set(activityId, v); },
    meta: metaOf,
    pick: pickText,
    controls: CONTROLS,
    el(tag, cls, parent) { const e = document.createElement(tag); if (cls) e.className = cls; if (parent) parent.append(e); return e; },
  };

  // лента своего тула
  let feedState = null;
  const findMessage = (id) => {
    if (!feedState || !feedState.order) return null;
    for (const slot of feedState.order) { const m = feedState.msgs.get(slot); if (m && m.id === id) return m; }
    return null;
  };
  const closeFeed = mirror.openFeed(activityId, (state) => {
    feedState = state;
    feed = viewMessages(state, activityId);
    fire('feed', feed);
    if (sandbox) sandbox.set('feed', feed);
  });
  // Не защёлка: мир могут собрать заново (I-кадр, вход в запись и выход) — признак следует за зеркалом в обе стороны.
  const offWatch = mirror.watch(() => {
    const now = aliveNow();
    if (now === activity.alive) return;
    activity.alive = now;
    fire('feed', feed);
    if (sandbox) sandbox.set('activity', { ...activity }, { event: 'feed', payload: feed });
  });
  const offLang = Lang.watch(() => { syncToggle(); fire('lang', Lang.current()); if (sandbox) sandbox.set('lang', Lang.current()); });
  const themeObs = new MutationObserver(() => { fire('theme', theme()); if (sandbox) sandbox.set('theme', theme()); });
  themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

  function syncToggle() {
    toggle.textContent = t(mode === 'view' ? TT.toChat : TT.toView);
    toggle.title = t(mode === 'view' ? TT.toChatHint : TT.toViewHint);
  }
  const toggleInput = bindAction(toggle, e => {
    e.stopPropagation?.();
    setMode(mode === 'view' ? 'chat' : 'view');
  }, () => alive && !toggle.hidden);

  function failed(err) {
    console.error(`[вид тула ${view.id}]`, err);
    unmountView();
    setMode('chat');
  }

  async function mountView() {
    const my = ++generation;
    if (view.native) {
      try {
        const mod = await nativeModule('tool_view:' + view.id, () => views.source(view));
        if (my !== generation || !alive || mode !== 'view') return;
        if (typeof mod.mount !== 'function') throw new Error('view.js: mount(host, api)?');
        mounted = mod.mount(host, api) || {};
      } catch (err) { if (my === generation) failed(err); }
      return;
    }
    if (lod < 2) return;                                  // на сжатых ступенях живого кода песочницы нет — постер
    try {
      const src = await views.source(view);
      if (my !== generation || !alive || mode !== 'view') return;
      sandbox = createSandboxView({ host, src, title: view.id, controls: SANDBOX_CONTROLS, styles: SANDBOX_STYLES,
        fields: { activity: { ...activity }, feed, lod, lang: Lang.current(), theme: theme(), state: api.state },
        events: ['feed', 'lod', 'lang', 'theme'], rpc: { post: (text) => api.post(text).catch((e) => ({ status: 'error', reason: (e && e.reason) || 'other', text: null })), body: (m, i) => api.body(m, i) },
        onState: (v) => api.setState(v), onError: (e) => failed(e) });
    } catch (err) { if (my === generation) failed(err); }
  }
  function unmountView() {
    generation++;
    if (mounted) { try { if (mounted.destroy) mounted.destroy(); } catch (e) { console.error('[вид тула]', e); } mounted = null; }
    if (sandbox) { sandbox.destroy(); sandbox = null; }
    host.replaceChildren();
    for (const s of Object.values(listeners)) s.clear();
  }
  function poster() {
    host.replaceChildren();
    const p = document.createElement('div');
    p.className = 'tview__poster';
    p.textContent = pickText(view.title) || toolName;
    host.append(p);
  }

  function setMode(next) {
    mode = next;
    syncToggle();
    host.hidden = mode !== 'view';
    chatBox.hidden = mode !== 'chat';
    if (mode === 'chat') {
      unmountView();
      if (!chat) { chat = makeChat(); chatBox.append(chat.el); chat.view.bind(activityId); }
      if (shownCtx) chat.onShow(activityId, { ...shownCtx, lod });
    } else {
      if (chat && shownCtx) chat.onHide();
      if (!view.native && lod < 2) poster(); else mountView();
    }
  }

  syncToggle();
  setMode('view');

  return {
    el, view: null, isToolView: true,
    onShow(nodeId, ctx) { shownCtx = ctx; lod = ctx.lod; host.dataset.lod = String(lod); if (mode === 'chat' && chat) chat.onShow(nodeId, ctx); },
    onHide() { if (chat && mode === 'chat') chat.onHide(); },
    onLODChanged(next) {
      const was = lod;
      lod = next;
      host.dataset.lod = String(lod);
      if (mode === 'chat') { if (chat) chat.onLODChanged(lod); return; }
      fire('lod', lod);
      if (sandbox) sandbox.set('lod', lod);
      if (!view.native && was >= 2 && lod < 2) { unmountView(); poster(); }
      else if (!view.native && was < 2 && lod >= 2) mountView();
    },
    canScroll(e) {
      if (mode === 'chat') return chat ? chat.canScroll(e) : false;
      if (view.wants_wheel) return true;
      for (let n = e.target; n && n !== el; n = n.parentElement) if (n.scrollHeight > n.clientHeight + 1 && getComputedStyle(n).overflowY !== 'visible') return true;
      return false;
    },
    claimsPoint(info) { return mode === 'chat' && chat && chat.claimsPoint ? chat.claimsPoint(info) : false; },
    attachFiles(files) { return mode === 'chat' && chat && chat.attachFiles ? chat.attachFiles(files) : false; },
    inputShown() { return mode === 'chat' && chat && chat.inputShown ? chat.inputShown() : false; },
    destroy() {
      alive = false;
      toggleInput.close();
      unmountView();
      closeFeed(); offWatch(); offLang(); themeObs.disconnect();
      if (chat) { chat.view.unbind(); chat.view.destroy(); chat = null; }
      el.remove();
    },
  };
}
