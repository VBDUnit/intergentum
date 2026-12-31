// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВКЛАДКИ МОДУЛЕЙ — свой интерфейс модуля во вкладке правой панели (решение владельца 29.10; вклад модуля
   `.gui/custom_tabs/<имя>/`: tab.toml и view.js; бекенд — server/custom_tabs.py).

   Кнопки — в полосе над графом сразу за кнопками палитр, по одной на вкладку (реестр — hello, поле custom_tabs, и
   уведомление custom_tabs). Щелчок — вкладка в слоте просмотра правой панели, Shift+щелчок — закреплённой; вкладка уже
   открыта — щелчок её закрывает (как у палитр). Модуль ушёл — кнопки нет.

   Вкладка — модуль скрипта view.js модуля: `export function mount(host, api) → { destroy() }`.
   - Состояние вниз: модель вкладки — состояние модуля в кадрах снимков. gui его не разбирает: api.module — { i, p }
     (полное состояние и все изменения после него, как пришли), событие 'state' — { i, p, reset, fresh } на каждый
     новый кадр (reset — пришло новое полное, fresh — только что пришедшие изменения). Итог складывает view.js сам:
     формат знает только модуль.
   - Действия вверх: api.call(op, args) → Promise<{ status, reason, text, value }> — публичная функция модуля
     gui_custom_tab_call(tab, op, args, context, *, action) через модуль gui; value — ответ модуля. Модель модуль
     меняет у себя — новое приедет кадром во все окна.
   - Своё состояние окна (прокрутка, черновик поля) — api.state / setState(v): живёт, пока открыто окно.

   Где живёт код, решает бекенд (поле native, настройка модуля gui [views].trusted): доверенный модуль — прямо в
   странице окна, прочие — в песочнице (core/sandbox-view.js) с тем же api через postMessage.

   api вкладки:
     tab { id, module, name }        module — { i, p } | null          lang, theme, lod (всегда 2 — вкладка во всю ширину)
     on('state' | 'lang' | 'theme' | 'open', fn) → снять
    opened                           данные последнего «открой вкладку» от модуля (пульт action.open_custom_tab) | null;
                                     новое — событием 'open' с этими данными
     call(op, args) → Promise<{ status, reason, text, value }>
     download(op, args) → Promise<{ status, reason, text, value: { name, size } | null }> — модуль отвечает на op
                                     {download: {ref, name, size, type}}, окно начинает загрузку браузера
     activity.show(id) · activity.openSettings(id) — показать активность в графе / открыть её настройки
     graph.holdAnimation()            погасить анимацию графа этого окна на 1 с от последнего вызова (вернёт таймер)
     state / setState(v)              pick({ ru, en } | строка)        el(tag, cls, parent)
     controls { Button, TextField, TextArea, Toggle, Chip, Select, Slider, Splitter, Scrollbar, ColorField, Progress,
                Spinner, Badge, Expander, Tabs, Tooltip } — контролы окна (lease / mount / update / release)

   События вкладки (решение владельца 30.10): открыта, закрыта, видна, не видна — командой custom_tab_event, модулю
   приходят служебным op gui.<событие> его функции вкладки.

   Код вкладки сломался — вкладка показывает причину.

   Шестерёнка (владелец, 30.10): в правом верхнем углу каждой вкладки, поверх содержимого — открывает настройки модуля,
   чья вкладка (вкладка файла «settings:<модуль>», как из корня «Настройки»). Значок — серая шестерёнка настроек.

   Модуль открывает свою вкладку сам (решение владельца 30.10): пульт action.open_custom_tab(tab, data) в функции,
   вызванной действием человека (меню, палитра, щелчок в дереве файлов, вызов вкладки), → окну, откуда пришло
   действие, личное уведомление custom_tab_open { id, data }: вкладка открывается в панели (открыта — встаёт
   вперёд), data — вкладке (api.opened и событие 'open'). */

import { Button } from '../../vendor/controls/l4/button.js';
import { TextField } from '../../vendor/controls/l4/textfield.js';
import { TextArea } from '../../vendor/controls/l4/textarea.js';
import { Toggle } from '../../vendor/controls/l4/toggle.js';
import { Chip } from '../../vendor/controls/l4/chip.js';
import { Select } from '../../vendor/controls/l4/select.js';
import { Slider } from '../../vendor/controls/l4/slider.js';
import { Splitter } from '../../vendor/controls/l4/splitter.js';
import { Scrollbar } from '../../vendor/controls/l4/scrollbar.js';
import { ColorField } from '../../vendor/controls/l4/color_field.js';
import { Progress } from '../../vendor/controls/l4/progress.js';
import { Spinner } from '../../vendor/controls/l4/spinner.js';
import { Badge } from '../../vendor/controls/l4/badge.js';
import { Expander } from '../../vendor/controls/l4/expander.js';
import { Tabs } from '../../vendor/controls/l4/tabs.js';
import { Tooltip } from '../../vendor/controls/l4/tooltip.js';
import { Registry } from '../core/registry.js';
import { Bus } from '../core/bus.js';
import { GRAPH_HOLD_ANIMATION } from '../views/graph/graph-commands.js';
import { Lang, t } from '../core/lang/index.js';
import { INTENT } from '../link/commands.js';
import { NOTICE } from '../stream/command/schema.js';
import { iconButton } from '../app/icon-button.js';
import { moduleIconOf, iconSrc, releaseIconSrc } from '../app/module-icon.js';
import { createSandboxView, nativeModule, BASE_STYLES } from '../core/sandbox-view.js';
import { createEmbeddedViewers } from '../viewers/embedded-viewer.js';
import { moduleViewers } from '../viewers/module-viewers.js';
import { customTabTexts as TT } from './texts.js';
import { activitySettingsTexts as AST } from '../activity-settings/texts.js';

const SETTINGS_TITLE = AST.open;


// Отказ транспорта — итогом, как у вызова прямо в странице: договор call/download — промис { status, reason, text }, не reject
// (песочница теперь отклоняет промис, если метод хозяина бросил — sandbox-view.js).
const asResult = (e) => ({ status: 'error', reason: (e && e.reason) || 'other', text: null });
export const CUSTOM_TAB = 'custom_tab';
const TAB_W = 420;   // желаемая ширина панели с вкладкой (px; панель открывается заново — side-panel.js)
const DEFAULT_ICON = 'src/icons/palette.svg';

export const CONTROLS = Object.freeze({ Button, TextField, TextArea, Toggle, Chip, Select, Slider, Splitter, Scrollbar,
  ColorField, Progress, Spinner, Badge, Expander, Tabs, Tooltip });
// те же контролы в песочнице: имя экспорта → файл vendor/controls/l4; стили — по файлу (у цвета — общий color.css)
const SANDBOX_CONTROLS = [['Button', 'button'], ['TextField', 'textfield'], ['TextArea', 'textarea'], ['Toggle', 'toggle'],
  ['Chip', 'chip'], ['Select', 'select'], ['Slider', 'slider'], ['Splitter', 'splitter'], ['Scrollbar', 'scrollbar'],
  ['ColorField', 'color_field'], ['Progress', 'progress'], ['Spinner', 'spinner'], ['Badge', 'badge'],
  ['Expander', 'expander'], ['Tabs', 'tabs'], ['Tooltip', 'tooltip']];
const CSS_OF = { color_field: 'color' };
const SANDBOX_STYLES = [...BASE_STYLES, ...[...new Set(SANDBOX_CONTROLS.map(([, f]) => CSS_OF[f] || f))].map((f) => `vendor/controls/l4/${f}.css`)];

const theme = () => (document.documentElement.getAttribute('data-theme') === 'light' ? 'light' : 'dark');
const pickText = (v) => (v == null ? '' : typeof v === 'string' ? v : v[Lang.current()] || v.en || Object.values(v)[0] || '');

// Реестр вкладок (hello и уведомление custom_tabs) и исходники view.js (под токеном, один раз на вкладку).
export function createCustomTabs(mirror, commands) {
  let list = [];
  const sources = new Map();          // id вкладки → Promise<текст>
  const watchers = new Set();
  const saved = new Map();            // id вкладки → своё состояние окна (api.state)
  const opened = new Map();           // id вкладки → данные последнего «открой» от модуля (api.opened)
  const openers = new Set();          // fn(id, data) — модуль просит открыть вкладку
  const set = (tabs) => {
    list = (Array.isArray(tabs) ? tabs.filter((x) => x && x.id && x.module && x.tab) : [])
      .map((x) => Object.assign({}, x, { icon: moduleIconOf(x),
        icons: (Array.isArray(x.icons) ? x.icons : []).filter((e) => e && typeof e.name === 'string').map((e) => ({ name: e.name, icon: moduleIconOf(e) })) }))
      .sort((a, b) => (a.order ?? 0) - (b.order ?? 0) || (a.id < b.id ? -1 : 1));
    sources.clear();
    for (const fn of watchers) fn();
  };
  const off = mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value) set(value.custom_tabs);
    else if (kind === NOTICE.CUSTOM_TABS && value) set(value.tabs);
    else if (kind === NOTICE.CUSTOM_TAB_OPEN && value && typeof value.id === 'string') {
      const data = value.data === undefined ? null : value.data;
      opened.set(value.id, data);
      for (const fn of openers) fn(value.id, data);
    }
  });
  // исходник скрипта вкладки: view.js (section 'source') или badge.js ('badge'); один запрос на вкладку
  function script(tab, section, url) {
    const key = section + ':' + tab.id;
    let p = sources.get(key);
    if (!p) {
      const b = mirror.backendSource;
      const text = (r) => { if (!r.ok) throw new Error(`${section}: ${r.status}`); return r.text(); };
      // макет потока (стенд): исходник — копией по своему адресу рядом со страницей
      p = url && !b ? fetch(new URL(url, document.baseURI)).then(text)
        : !b ? Promise.reject(new Error('no backend'))
        : fetch(`${b.origin}/api/custom_tab/${encodeURIComponent(tab.id)}/${section}`, { headers: { 'X-Token': b.token }, cache: 'no-store' }).then(text);
      sources.set(key, p);
      p.catch(() => sources.delete(key));
    }
    return p;
  }
  const source = (tab) => script(tab, 'source', tab.source_url);
  const badgeSource = (tab) => script(tab, 'badge', tab.badge_url);
  const byId = (id) => list.find((x) => x.id === id) || null;
  let eventSeq = 0;
  return {
    get list() { return list; },
    byId,
    title: (id) => { const x = byId(id); return x ? pickText(x.title) || x.tab : id; },
    help: (id) => { const x = byId(id); return x ? pickText(x.help) : ''; },
    color: (id) => { const x = byId(id); return x && typeof x.color === 'string' ? x.color : null; },
    source,
    badgeSource,
    // событие вкладки → модулю служебным op gui.<событие> (opened | closed | shown | hidden). Команды идут отдельными
    // запросами и могут обогнать друг друга в сети: seq — номер события окна, бекенд отбрасывает событие старее
    // последнего полученного по этой вкладке (быстрое «открыли и закрыли» не превратится у модуля в «открыта навсегда»).
    event(tab, event) { return commands.send(INTENT.CUSTOM_TAB_EVENT, { module: tab.module, tab: tab.tab, event, seq: ++eventSeq }); },
    call(tab, op, args, options = {}) {
      // value итога — ответ модуля как есть (бекенд кладёт его полем value ответа)
      const session = mirror.worldView.state.session;
      return commands.send(INTENT.CUSTOM_TAB_CALL, { module: tab.module, tab: tab.tab, op: String(op),
        args: args === undefined ? null : args, language: Lang.current(), world_view_intent: options.intent,
        world_view_shown: options.shown, world_view_live: options.live })
        .then((r) => {
          if (options.intent != null && r.status !== 'done' && r.reason !== 'session_changed') {
            mirror.link.send({ type: 'view_error', session, intent: options.intent, error: r.text || r.reason });
          }
          return { ...r, value: r.value && typeof r.value === 'object' && 'value' in r.value ? r.value.value : null };
        });
    },
    // Файл из вкладки: модуль описал файл → одноразовая ссылка → обычная загрузка браузера (в память окна файл не
    // поднимается). Без бекенда (стенд) — отказ no_backend.
    async download(tab, op, args) {
      const r = await commands.send(INTENT.CUSTOM_TAB_DOWNLOAD, { module: tab.module, tab: tab.tab, op: String(op), args: args === undefined ? null : args, language: Lang.current() });
      const b = mirror.backendSource, v = r.value;
      if (r.status !== 'done' || !v || typeof v.url !== 'string') return { ...r, value: null };
      if (!b) return { status: 'refused', reason: 'no_backend', text: null, value: null };
      const a = document.createElement('a');
      a.href = `${b.origin}${v.url}?token=${encodeURIComponent(b.token)}`;
      a.download = v.name || 'file';
      document.body.appendChild(a); a.click(); a.remove();
      return { ...r, value: { name: v.name, size: v.size } };
    },
    savedState: (id) => saved.get(id),
    openedData: (id) => (opened.has(id) ? opened.get(id) : null),
    onOpen(fn) { openers.add(fn); return () => openers.delete(fn); },
    saveState: (id, v) => saved.set(id, v),
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    destroy() { off(); watchers.clear(); },
  };
}

// Содержимое вкладки правой панели: код модуля в странице или в песочнице.
function createTabContent(id, tabs, mirror, { openSettings = null } = {}) {
  const root = document.createElement('div');
  root.className = 'ctab';
  const host = document.createElement('div');
  host.className = 'ctab__host';
  host.dataset.lod = '2';
  root.append(host);
  // шестерёнка — поверх содержимого (вёрстку вкладки не сдвигает); значок — серая незалитая шестерёнка настроек модуля,
  // та же, что у файлов настроек в «Файлах» (владелец, 30.10; цвет — --settings-gear темы, app.css)
  let gear = null;
  if (openSettings) {
    gear = iconButton('src/icons/settings-outline.svg', SETTINGS_TITLE, () => { const tb = tabs.byId(id); if (tb) openSettings(tb.module); });
    gear.classList.add('ctab__gear');
    root.append(gear);
  }

  let mounted = null, sandbox = null, embedded = null, generation = 0, alive = true, tab = null;
  const listeners = { state: new Set(), lang: new Set(), theme: new Set(), open: new Set(), world_view: new Set() };
  const fire = (ev, v) => { for (const fn of listeners[ev]) { try { fn(v); } catch (e) { console.error('[вкладка модуля]', e); } } };
  let frames = null;                  // { i, p } своего модуля

  const api = {
    get tab() { return { id, module: tab.module, name: tab.tab }; },
    get module() { return frames; },
    get lang() { return Lang.current(); },
    get theme() { return theme(); },
    lod: 2,
    on(ev, fn) { const s = listeners[ev]; if (!s) return () => {}; s.add(fn); return () => s.delete(fn); },
    call(op, args, options) { return tab ? tabs.call(tab, op, args, options) : Promise.resolve({ status: 'refused', reason: 'no_tab', text: null }); },
    download(op, args) { return tab ? tabs.download(tab, op, args) : Promise.resolve({ status: 'refused', reason: 'no_tab', text: null }); },
    // Активность мира (письмо budget_control 02.11): показать (перелёт и выделение) или открыть окно её настроек.
    activity: {
      show(id) { if (typeof id === 'string' && id) Bus.emit('open', { kind: 'activity', id }, 'custom-tab'); },
      openSettings(id) { if (typeof id === 'string' && id) Bus.emit('activitySettings', { id }, 'custom-tab'); },
    },
    // Граф окна. holdAnimation() — погасить анимацию графа этого окна на 1 с от последнего вызова (мотают запись:
    // кадр показывается сразу, как при загрузке мира). Включает обратно таймер графа — парной «включи» нет.
    get worldViewState() { return mirror.worldView.state; },
    worldView: { begin: () => mirror.worldView.begin(), get state() { return mirror.worldView.state; } },
    graph: { holdAnimation() { Bus.emit(GRAPH_HOLD_ANIMATION, null, 'custom-tab'); } },
    get state() { return tabs.savedState(id); },
    get opened() { return tabs.openedData(id); },
    setState(v) { tabs.saveState(id, v); },
    pick: pickText,
    get viewers() { return embedded?.api; },
    controls: CONTROLS,
    el(tag, cls, parent) { const e = document.createElement(tag); if (cls) e.className = cls; if (parent) parent.append(e); return e; },
  };

  let offFrames = null;
  function watchModule(module) {
    if (offFrames) offFrames();
    frames = mirror.moduleFramesOf(module);
    offFrames = mirror.watchModuleFrames(module, (st, delta) => {
      frames = st;
      const ev = { i: st.i, p: st.p, reset: delta.reset, fresh: delta.p };
      fire('state', ev);
      if (sandbox) sandbox.frames('module', 'state', { reset: delta.reset, i: st.i, p: delta.p });
    });
  }
  const offLang = Lang.watch(() => { fire('lang', Lang.current()); if (sandbox) sandbox.set('lang', Lang.current()); });
  // модуль снова попросил открыть эту вкладку — данные ей (уже открытой)
  const offView = mirror.worldView.watch((v) => { fire('world_view', v); if (sandbox) sandbox.set('worldViewState', v, { event: 'world_view', payload: v }); });
  const offOpen = tabs.onOpen((which, data) => {
    if (which !== id) return;
    fire('open', data);
    if (sandbox) sandbox.set('opened', data, { event: 'open', payload: data });
  });
  const themeObs = new MutationObserver(() => { fire('theme', theme()); if (sandbox) sandbox.set('theme', theme()); });
  themeObs.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

  const loadViewer = (name) => {
    const registry = moduleViewers();
    if (!registry || !tab || !isShown()) return Promise.reject(new Error('viewer is unavailable'));
    return registry.embeddedDocument(tab.module, name);
  };
  const offViewerRegistry = moduleViewers()?.watchRegistry(ids => sandbox?.set('viewer_registry', ids || null));

  function failed(err) {
    console.error(`[вкладка модуля ${id}]`, err);
    unmount();
    const note = document.createElement('div');
    note.className = 'ctab__note';
    note.textContent = t(TT.failed) + String((err && err.message) || err || '');
    host.append(note);
  }
  function unmount() {
    generation++;
    if (mounted) { try { if (mounted.destroy) mounted.destroy(); } catch (e) { console.error('[вкладка модуля]', e); } mounted = null; }
    if (sandbox) { sandbox.destroy(); sandbox = null; }
    embedded?.destroy();
    embedded = null;
    host.replaceChildren();
    for (const s of Object.values(listeners)) s.clear();
  }
  let shownByPanel = false, sent = null;
  const isShown = () => shownByPanel && !document.hidden;

  async function mount() {
    unmount();
    tab = tabs.byId(id);
    if (!tab) { const note = document.createElement('div'); note.className = 'ctab__note'; note.textContent = t(TT.gone); host.append(note); return; }
    watchModule(tab.module);
    const my = generation;
    try {
      if (tab.native) {
        const mod = await nativeModule('custom_tab:' + id, () => tabs.source(tab));
        if (my !== generation || !alive) return;
        if (typeof mod.mount !== 'function') throw new Error('view.js: mount(host, api)?');
        embedded = createEmbeddedViewers(host, { load: loadViewer, lang: () => api.lang,
          onLang: (fn) => api.on('lang', fn), onRegistry: (name, fn) => moduleViewers()?.watchRegistry(ids => {
            if (!ids || ids.includes(`${tab.module}.${name}`)) fn();
          }) });
        embedded.setVisible(isShown());
        mounted = mod.mount(host, api) || {};
        return;
      }
      const src = await tabs.source(tab);
      if (my !== generation || !alive) return;
      sandbox = createSandboxView({ host, src, title: id, controls: SANDBOX_CONTROLS, styles: SANDBOX_STYLES,
        fields: { shown: isShown(), worldViewState: mirror.worldView.state, tab: api.tab, module: frames ? { i: frames.i, p: frames.p.slice() } : null, lang: Lang.current(), theme: theme(), lod: 2, state: api.state, opened: api.opened },
        events: ['state', 'lang', 'theme', 'open', 'world_view', 'shown', 'viewer_registry'], rpc: { viewerDocument: loadViewer, 'worldView.begin': () => Promise.resolve(api.worldView.begin()), call: (op, args, options) => api.call(op, args, options).catch(asResult), download: (op, args) => api.download(op, args).catch(asResult), 'activity.show': (id) => { api.activity.show(id); return Promise.resolve(null); }, 'activity.openSettings': (id) => { api.activity.openSettings(id); return Promise.resolve(null); }, 'graph.holdAnimation': () => { api.graph.holdAnimation(); return Promise.resolve(null); } },
        onState: (v) => api.setState(v), onError: (e) => failed(e) });
    } catch (err) { if (my === generation) failed(err); }
  }
  // реестр сменился (доверие на ходу, пересканировали): та же вкладка — поднять заново, её больше нет — сказать
  const offTabs = tabs.watch(() => { const next = tabs.byId(id); if (!next || !tab || next.native !== tab.native || next.module !== tab.module) mount(); else tab = next; });
  mount();

  // События вкладки модулю: открыта, закрыта, видна, не видна (соседняя вкладка панели, панель спрятана, браузер
  // свёрнут). Одно и то же подряд не шлётся.
  const first = tabs.byId(id);
  if (first) tabs.event(first, 'opened');
  const syncShown = () => {
    const shown = isShown();
    embedded?.setVisible(shown);
    sandbox?.set('shown', shown);
    const now = shown ? 'shown' : 'hidden';
    const tb = tabs.byId(id);
    if (now === sent || !tb) return;
    sent = now;
    tabs.event(tb, now);
  };
  document.addEventListener('visibilitychange', syncShown);

  return {
    el: root,
    onShow() { shownByPanel = true; syncShown(); },
    onHide() { shownByPanel = false; syncShown(); },
    destroy() {
      alive = false;
      document.removeEventListener('visibilitychange', syncShown);
      const tb = tabs.byId(id);
      if (tb) tabs.event(tb, 'closed');
      unmount();
      if (offFrames) offFrames();
      offTabs(); offLang(); offOpen(); offView(); offViewerRegistry?.(); themeObs.disconnect();
      gear?.destroy();
      root.remove();
    },
  };
}

/* opts: openSettings(module) — открыть настройки модуля (шестерёнка вкладки). */
export function defineCustomTabKind(panel, tabs, mirror, opts = {}) {
  panel.defineKind(CUSTOM_TAB, {
    title: (id) => tabs.title(id),
    create: (id) => createTabContent(id, tabs, mirror, opts),
  });
  // модуль пультом попросил открыть свою вкладку в этом окне: открыть (открыта — вперёд); данные она возьмёт сама
  tabs.onOpen((id) => { if (tabs.byId(id)) panel.open(CUSTOM_TAB, id, { width: TAB_W }); });
}

/* Кнопки вкладок в полосе barKey — сразу за кнопками палитр. Регистрировать до сборки раскладки.

   Вид кнопки от модуля (решение владельца 03.11): у доверенного модуля рядом с view.js может лежать badge.js —
   `export function icon(state, view, now) → вид | null`. Окно зовёт его на каждый новый кадр состояния модуля (кадры —
   живого мира, и во время показа записи тоже: world/core.js держит их из живого мира), при входе в показ мира модуля
   и выходе из него и в срок, о котором badge.js попросил сам (again_ms). state — { i, p } как у вкладки (формат знает
   только модуль) или null; view — что на экране: null — живой мир, { module, source } — мир модуля (запись); now —
   время окна, мс эпохи (Date.now(): одинаковые фазы у всех кнопок). Вид:
     null                            кнопка как в tab.toml
     'имя'                           значок из icons в tab.toml
     { icon, ink, background, tip, again_ms }
                                     icon — имя из icons (нет — свой из tab.toml); ink — цвет значка '#rrggbb' (нет —
                                     цвет вкладки); background — цвет фона кнопки '#rrggbb' (нет — обычный); tip —
                                     подсказка (строка или { ru, en }; нет — из tab.toml); again_ms — позвать снова
                                     через столько мс (AGAIN_MIN…AGAIN_MAX), даже если ничего не пришло: мигание,
                                     смена значков, любая анимация — решает модуль по now (решение владельца 04.11:
                                     gui даёт ручки, как ими пользоваться — дело модуля). Нет — до следующего кадра.
   Все просьбы again_ms всех кнопок — одним таймером окна. badge.js сломался — кнопка остаётся обычной, ошибка — в
   консоль. */
const HEX = /^#[0-9a-fA-F]{6}$/;
const hex = (v) => (typeof v === 'string' && HEX.test(v) ? v : null);
const AGAIN_MIN = 100;      // мс — чаще кнопке незачем
const AGAIN_MAX = 60000;
const againOf = (raw) => (raw && typeof raw === 'object' && Number.isFinite(raw.again_ms)
  ? Math.min(AGAIN_MAX, Math.max(AGAIN_MIN, raw.again_ms)) : null);

function lookOf(raw) {
  if (raw == null) return null;
  if (typeof raw === 'string') return { icon: raw };
  if (typeof raw !== 'object') return null;
  return { icon: typeof raw.icon === 'string' ? raw.icon : null, ink: hex(raw.ink), background: hex(raw.background),
    tip: raw.tip == null ? null : raw.tip };
}

export function contributeCustomTabButtons(barKey, panel, tabs, mirror = null, worldView = null) {
  const slot = 'bar:' + barKey + ':end';
  Registry.contribute(slot, { id: 'custom_tabs', order: 2, render(host) {
    const group = document.createElement('span');
    group.className = 'shell-group';
    host.appendChild(group);
    const buttons = new Map();   // id → кнопка
    const icons = new Map();     // id → { key, src } — показанный значок
    const looks = new Map();     // id → вид от badge.js | null
    const badges = new Map();    // id → { tab, off } — подписка badge.js
    // повторные вызовы badge.js по again_ms: id → { at, run }; один таймер на ближайший срок
    const due = new Map();
    let timer = 0, timerAt = Infinity;
    function arm() {
      let next = Infinity;
      for (const d of due.values()) next = Math.min(next, d.at);
      if (next === timerAt) return;
      clearTimeout(timer);
      timerAt = next;
      if (next === Infinity) return;
      timer = setTimeout(fire, Math.max(0, next - Date.now()));
    }
    function fire() {
      timerAt = Infinity;
      const now = Date.now();
      for (const [id, d] of [...due]) if (d.at <= now) { due.delete(id); d.run(); }
      arm();
    }
    function toggle(id, e) {
      if (panel.shown && panel.has(CUSTOM_TAB, id)) { panel.close(CUSTOM_TAB + ':' + id); return; }
      panel.open(CUSTOM_TAB, id, { pin: !!(e && e.shiftKey), width: TAB_W });
    }
    function paint(x) {
      const b = buttons.get(x.id);
      if (!b) return;
      const look = looks.get(x.id) || null;
      const alt = look && look.icon ? x.icons.find((e) => e.name === look.icon) : null;
      const icon = alt ? alt.icon : x.icon;
      const was = icons.get(x.id);
      if (!was || was.icon !== icon) {
        if (was) releaseIconSrc(was.src);
        const src = iconSrc(icon, DEFAULT_ICON);
        icons.set(x.id, { icon, src });
        b.setIcon(src.url, { raw: src.raw });
      }
      b.setColor(tabs.color(x.id));
      if (look && look.ink) b.style.setProperty('--badge-ink', look.ink); else b.style.removeProperty('--badge-ink');
      b.toggleAttribute('data-badge-ink', !!(look && look.ink));
      if (look && look.background) b.style.setProperty('--badge-bg', look.background); else b.style.removeProperty('--badge-bg');
      b.toggleAttribute('data-badge-bg', !!(look && look.background));
      b.setTip((look && pickText(look.tip)) || tabs.help(x.id) || tabs.title(x.id));
    }
    // badge.js вкладки: подписка на кадры модуля и на смену мира на экране; вкладка ушла или сменилась — отписка
    function bindBadge(x) {
      const had = badges.get(x.id);
      if (had && had.tab === x) return;
      if (had) had.off();
      looks.delete(x.id);
      due.delete(x.id);
      if (!x.badge || !x.native || !mirror) { badges.delete(x.id); return; }
      let alive = true, mod = null;
      const offs = [];
      const run = () => {
        if (!alive || !mod) return;
        const st = mirror.moduleFramesOf(x.module);
        let raw = null;
        try { raw = mod.icon(st ? { i: st.i, p: st.p.slice() } : null, worldView ? worldView.active : null, Date.now()); }
        catch (e) { console.error('[badge.js ' + x.id + ']', e); }
        looks.set(x.id, lookOf(raw));
        const again = againOf(raw);
        if (again === null) due.delete(x.id); else due.set(x.id, { at: Date.now() + again, run });
        arm();
        paint(x);
      };
      badges.set(x.id, { tab: x, off: () => { alive = false; due.delete(x.id); arm(); for (const f of offs) f(); } });
      nativeModule('custom_tab_badge:' + x.id, () => tabs.badgeSource(x)).then((m) => {
        if (!alive) return;
        if (typeof m.icon !== 'function') throw new Error('badge.js: icon(state, view, now)?');
        mod = m;
        offs.push(mirror.watchModuleFrames(x.module, run));
        if (worldView) offs.push(worldView.watch(run));
        run();
      }).catch((e) => console.error('[badge.js ' + x.id + ']', e));
    }
    function sync() {
      const ids = new Set();
      for (const x of tabs.list) {
        ids.add(x.id);
        let b = buttons.get(x.id);
        if (!b) {
          b = iconButton(DEFAULT_ICON, '', (e) => toggle(x.id, e));
          b.classList.add('shell-btn--toggle');
          b.dataset.customTab = x.id;
          buttons.set(x.id, b);
        }
        bindBadge(x);
        paint(x);
        group.appendChild(b);   // порядок — порядок реестра (order)
      }
      for (const [id, b] of buttons) {
        if (ids.has(id)) continue;
        b.destroy(); b.remove(); buttons.delete(id); releaseIconSrc((icons.get(id) || {}).src); icons.delete(id); looks.delete(id);
        const had = badges.get(id);
        if (had) { had.off(); badges.delete(id); }
      }
      group.hidden = buttons.size === 0;
      pressed();
    }
    function pressed() {
      const a = panel.active;
      for (const [id, b] of buttons) b.setAttribute('aria-pressed', panel.shown && a && a.kind === CUSTOM_TAB && a.id === id ? 'true' : 'false');
    }
    sync();
    const offs = [tabs.watch(sync), panel.watch(pressed), Lang.watch(sync)];
    return { destroy() {
      for (const off of offs) off();
      for (const badge of badges.values()) badge.off();
      clearTimeout(timer);
      for (const b of buttons.values()) b.destroy();
      for (const icon of icons.values()) releaseIconSrc(icon.src);
    } };
  } });
}
