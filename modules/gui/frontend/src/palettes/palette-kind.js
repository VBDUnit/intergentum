// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПАЛИТРА — кнопки в полосе над графом и вид правой панели.

   Кнопки: по одной на палитру (каталог palettes-state.js), группой в начале правой части полосы (order 1…8,
   разделитель 9 — app/bar-sep.js); подсказка — help. Значок — файл модуля (владелец, 20.10.2026: «наши иконки —
   наши, иконка модуля лежит у модуля»): путь в .gui/palettes, модуль gui отдаёт содержимое с типом —
   icon = { mime, data }. SVG — маской, цветом палитры (оттенок палитры, светлота — общая у иконок темы); PNG — как
   есть. Нет значка — свой по умолчанию.
   Щелчок — палитра во вкладке просмотра правой панели (не закреплена), Shift+щелчок — закреплённой вкладкой
   (владелец, 19.10); вкладка этой палитры уже есть в открытой панели — щелчок её закрывает (последняя — панель
   прячется). Кнопка открытой палитры — нажата. Модуль ушёл — кнопки нет.

   Вид 'palette' (id — `<модуль>/<палитра>`): палитра — лента (Feed либы) только для чтения, каждое сообщение — элемент:
   крупно название, ниже анонс (решение владельца 16.10). Над элементами — инструкция модуля (hint из .gui/palettes).
   Цвет элемента — свой у элемента (ответ gui_palette_items) или палитры (color из .gui/palettes), иначе тон ленты.
   Щелчок по элементу (человек решил, что это кнопка) — липкий перенос: копия прилипает к курсору, щелчок по ноде —
   бросок, мимо / правая кнопка / Esc — отмена (владелец, 19.10). Копию для него делает снимок либы (snapshot, Л-35).
   Поиск — поле над элементами, в одной рамке с ними (владелец, 19.10): поиск самой ленты (palette-search.js).
   Рамка — наша (.palette__box), лента внутри без своей.
   Перетаскивание у ленты включено (Л-35): копию ведёт слой
   приложения (core/drag-layer.js), что значит бросок — решает цель (граф, views/graph/drop-target.js) и модуль. */

import { Feed } from '../../vendor/controls/l4/feed.js';
import { snapshot } from '../../vendor/controls/l1/drag_source.js';
import { Registry } from '../core/registry.js';
import { Lang } from '../core/lang/index.js';
import { DragLayer } from '../core/drag-layer.js';
import { iconButton } from '../app/icon-button.js';
import { contributeBarSeparator } from '../app/bar-sep.js';
import { paletteKey } from './palettes-state.js';
import { mountPaletteSearch } from './palette-search.js';

export const PALETTE = 'palette';
const PALETTE_W = 380;   // желаемая ширина панели с палитрой (px; панель открывается заново — side-panel.js)
const DEFAULT_ICON = 'src/icons/palette.svg';
// значок модуля → { url, raw }; PNG — адрес blob (освобождать при замене: release)
function iconSrc(icon) {
  if (!icon || !icon.data) return { url: DEFAULT_ICON, raw: false };
  if (icon.mime === 'image/svg+xml' && typeof icon.data === 'string') return { url: 'data:image/svg+xml;utf8,' + encodeURIComponent(icon.data), raw: false };
  if (icon.mime === 'image/png' && icon.data instanceof Uint8Array) return { url: URL.createObjectURL(new Blob([icon.data], { type: 'image/png' })), raw: true };
  return { url: DEFAULT_ICON, raw: false };
}
const release = (src) => { if (src && src.url.startsWith('blob:')) URL.revokeObjectURL(src.url); };

// элемент палитры → сообщение ленты (одно на элемент; автор — палитра: всё на одной стороне, шапки нет)
const msgOf = (key, it) => ({ id: key + '#' + it.id, author: 'palette', item: it,
  chunks: [{ type: 'text', id: key + '#' + it.id + '#t', text: '**' + (it.title || it.id) + '**' + (it.text ? '\n\n' + it.text : '') }] });

export function definePaletteKind(panel, palettes) {
  panel.defineKind(PALETTE, {
    title: (key) => palettes.title(key),
    create(key) {
      const root = document.createElement('div');
      root.className = 'palette';
      const hint = document.createElement('div');
      hint.className = 'palette__hint';
      const box = document.createElement('div');
      box.className = 'palette__box';
      const host = document.createElement('div');
      host.className = 'palette__feed';
      root.append(hint, box);
      const paintHint = () => { const t = palettes.hint(key); hint.textContent = t; hint.hidden = !t; root.toggleAttribute('data-hint', !!t); };
      const feed = new Feed({
        host, selfId: 'palette', ownSide: 'left', narrowPx: 0,
        toneOf: (m) => (m.item && typeof m.item.color === 'string' ? m.item.color : palettes.color(key)),
        dragLayer: DragLayer.el, draggable: true,
        onDragStart: (info) => DragLayer.carry(info, { kind: PALETTE, key, item: info.item.item.id }, (n) => feed.endDrag(n)),
      });
      // тумб полосы прокрутки — цветом палитры (владелец, 19.10): тон ленты, от которого его красит либа (--own-tone)
      const paintTone = () => {
        const c = palettes.color(key), st = feed.node.style;
        if (c) { st.setProperty('--own-tone', c); st.setProperty('--own-tone-strong', `color-mix(in oklab, ${c}, var(--ink) 25%)`); }
        else { st.removeProperty('--own-tone'); st.removeProperty('--own-tone-strong'); }
      };
      const paint = () => { paintHint(); paintTone(); };
      paint();
      const search = mountPaletteSearch(feed);
      box.append(search.el, host);
      root.__feed = feed;   // для отладки из консоли
      // щелчок по элементу — липкий перенос (настоящее перетаскивание щелчок не даёт: лента его съедает после переноса)
      host.addEventListener('click', (e) => {
        if (e.button !== 0 || DragLayer.active) return;
        const row = e.target.closest && e.target.closest('.ctrl-msg[data-msgid]');
        if (!row || e.target.closest('a, button, input, textarea, [contenteditable]')) return;
        const id = row.dataset.msgid, item = id.startsWith(key + '#') ? id.slice(key.length + 1) : null;
        if (!item) return;
        const r = row.getBoundingClientRect();
        const node = snapshot(row, DragLayer.el, { className: feed.node.className, attrs: { 'data-lod': '2' } });
        DragLayer.carry({ node, pointerId: e.pointerId || 1, clientX: e.clientX, clientY: e.clientY, offsetX: e.clientX - r.left, offsetY: e.clientY - r.top },
          { kind: PALETTE, key, item }, (n) => n.remove(), { sticky: true });
      });
      let shown = false;
      // палитра — не чат: открывается с начала (лента по умолчанию стоит у последнего сообщения); дальше позиция — человека
      let atTop = false, first = null;
      // В начало — смысловой позицией ленты «доля 0, не у дна». ВРЕМЕННО (запрос либе Л-36 «лента без прилипания ко
      // дну»): пока высоты строк не измерены, лента считает, что всё влезло, и сама прилипает ко дну — поэтому позицию
      // ставим ещё раз через два кадра, когда окно измерено. Придёт ручка либы — этот повтор убрать.
      const top0 = () => feed.restoreView({ stick: false, ids: [], frac: 0 });
      const toTop = () => {
        if (atTop || !shown || !first) return;
        atTop = true; top0();
        requestAnimationFrame(() => requestAnimationFrame(() => { if (shown) top0(); }));
      };
      const fill = () => {
        const list = palettes.items(key), msgs = list ? list.map((it) => msgOf(key, it)) : [];
        feed.setMessages(msgs);
        first = msgs.length ? msgs[0].id : null;
        toTop();
        search.refresh();
      };
      const off = palettes.watch((ev) => {
        if (ev.kind === 'list') { paint(); return; }
        if (ev.kind !== 'items' || ev.key !== key) return;
        if (palettes.items(key)) fill(); else if (shown) palettes.askItems(key);
      });
      palettes.askItems(key).then(fill);
      return {
        el: root,
        onShow() { shown = true; paint(); feed.onShow('palette/' + key, { lod: 2 }); toTop(); if (!palettes.items(key)) palettes.askItems(key); },
        onHide() { shown = false; feed.onHide(); },
        destroy() { off(); search.destroy(); feed.destroy(); },
      };
    },
  });
}

/* Кнопки палитр в полосе barKey. Регистрировать до сборки раскладки. */
export function contributePaletteButtons(barKey, panel, palettes) {
  const slot = 'bar:' + barKey + ':end';
  contributeBarSeparator(slot, 'palettes.sep', 9);
  Registry.contribute(slot, { id: 'palettes', order: 1, render(host) {
    const group = document.createElement('span');
    group.className = 'shell-group';
    host.appendChild(group);
    const buttons = new Map();   // key → кнопка
    const icons = new Map();     // key → { icon (ответ модуля), src }
    // панель открыта и вкладка этой палитры в ней есть — закрыть её (последняя — панель прячется сама); иначе открыть
    function toggle(key, e) {
      if (panel.shown && panel.has(PALETTE, key)) { panel.close(PALETTE + ':' + key); return; }
      panel.open(PALETTE, key, { pin: !!(e && e.shiftKey), width: PALETTE_W });
    }
    function sync() {
      const keys = new Set();
      for (const p of palettes.list) {
        const key = paletteKey(p);
        keys.add(key);
        let b = buttons.get(key);
        if (!b) {
          b = iconButton(DEFAULT_ICON, '', (e) => toggle(key, e));
          b.classList.add('shell-btn--toggle');
          buttons.set(key, b);
        }
        const was = icons.get(key);
        if (!was || was.icon !== p.icon) {
          if (was) release(was.src);
          const src = iconSrc(p.icon);
          icons.set(key, { icon: p.icon, src });
          b.setIcon(src.url, { raw: src.raw });
        }
        b.setColor(palettes.color(key));
        const help = palettes.help(key) || palettes.title(key);
        b.setTip(help);
        group.appendChild(b);   // порядок — порядок каталога (order)
      }
      for (const [key, b] of buttons) if (!keys.has(key)) { b.remove(); buttons.delete(key); release((icons.get(key) || {}).src); icons.delete(key); }
      group.hidden = buttons.size === 0;
      pressed();
    }
    // нажата — палитра, чья вкладка сейчас активна в панели
    function pressed() {
      const a = panel.active;
      for (const [key, b] of buttons) b.setAttribute('aria-pressed', panel.shown && a && a.kind === PALETTE && a.id === key ? 'true' : 'false');
    }
    sync();
    palettes.watch((ev) => { if (ev.kind === 'list') sync(); });
    panel.watch(pressed);
    Lang.watch(sync);
  } });
}
