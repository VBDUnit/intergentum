// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* СОДЕРЖИМОЕ НОД — провайдер для движка (контракт §7ж движка: acquire / release, onShow / onHide / onLODChanged).

   Агент и тул: лента активности — компонент ленты (src/views/feed/feed-view.js: Feed либы над моделью ленты из
   реестра feed-models.js). Экземпляры — в пуле; нода показана — экземпляр берёт модель ленты активности, спрятана —
   отдаёт (модель ещё живёт немного: вернулись — лента уже готова). Ключ состояния прокрутки — `graph/<активность>`;
   активность умерла — состояние забывается. Живых экземпляров не больше, чем живых карточек у движка
   (cfg.contentLiveCap). У комнаты с корневой своей ленты нет — комната в графе только рамка.

   GUI-нода: приветственная плашка (gui-plate.js): задача и вложения → новый агент. */

import { createFeedView, forgetFeedView } from '../feed/feed-view.js';
import { createGuiPlate } from './gui-plate.js';
import { INTENT } from '../../link/commands.js';
import { KIND } from '../../world/world.js';
import { createToolViewControl } from './tool-views.js';

const PLACE = 'graph';

export function installNodeContent(engine, mirror, opts = {}) {
  const pool = [], gPool = [], plates = [];   // plates — все созданные плашки GUI (снять подписки при разборке)
  const shown = new Map();   // id активности → содержимое, которое сейчас в ноде (для «нюханья» при перетаскивании)
  const feeds = opts.feeds;
  // отправка из поля ввода ленты: сообщение человека в ленту активности (намерение send_message)
  const send = opts.commands ? (id, chunks) => opts.commands.send(INTENT.SEND_MESSAGE, { activity: id, chunks }) : null;
  // правка сообщения ленты (решение владельца 12.11): тул edit_message лентой GUI-активности
  const edit = opts.commands ? (id, args) => opts.commands.send(INTENT.EDIT_MESSAGE, { activity: id, ...args }) : null;
  const remove = opts.commands ? (id, args) => opts.commands.send(INTENT.DELETE_MESSAGE, { activity: id, ...args }) : null;
  // «Стоп» поля ввода (решение владельца 12.11): остановить генерацию агента
  const stop = opts.commands ? (id) => opts.commands.send(INTENT.STOP_GENERATION, { activity: id }) : null;

  // --- агент и тул: лента ------------------------------------------------------------------------------------

  function toolViewOf(id) {
    const views = mirror.toolViews;
    if (!views || !opts.commands) return null;
    const a = mirror.byId.get(id);
    if (a === undefined || mirror.A.kind[a] !== KIND.TOOL) return null;
    const tool = mirror.A.toolName[a];
    const view = views.match(tool);
    return view ? { view, tool } : null;
  }

  function makeFeed() {
    const v = createFeedView(feeds, { send, edit, remove, stop, followOnSend: true });
    const c = { el: v.el, view: v };
    c.onShow = (nodeId, ctx) => v.onShow(`${PLACE}/${v.activityId}`, { lod: ctx.lod, getScale: ctx.getScale, emit: ctx.emit });
    c.onHide = () => v.onHide();
    c.onLODChanged = (lod) => v.onLODChanged(lod);
    c.canScroll = (e) => v.canScroll(e);
    // кромка ноды над тумбом ленты — тумбу, а не ресайзу (Д-27; где тумб — Л-21)
    c.claimsPoint = (info) => v.claimsPoint(info);
    // файлы из ОС, брошенные на ноду (file-drop.js) — в поле ввода ленты
    c.attachFiles = (files) => v.attachFiles(files);
    c.inputShown = () => v.inputShown();
    return c;
  }

  // Активность умерла — её сохранённый вид в графе больше не нужен.
  const offWatch = mirror.watch((ch) => {
    for (const a of ch.died) { const id = mirror.A.id[a]; if (id) forgetFeedView(`${PLACE}/${id}`); }
  });

  engine.setContentProvider({
    acquire(info) {
      if (info.kind === 'gui') {
        let g = gPool.pop();
        if (!g) { g = createGuiPlate({ engine, mirror, commands: opts.commands, uploads: feeds && feeds.uploads, reach: opts.reach, links: opts.links, panel: opts.panel, windowClock: opts.windowClock, clipIcon: opts.clipIcon }); plates.push(g); }
        g.bind(info.activityId);
        shown.set(info.activityId, g); g.activityId = info.activityId;
        return g;
      }
      if (info.kind === 'room' || !info.activityId || !feeds) return null;
      // тул со своим видом (.gui/tool_views модуля-владельца) — вид вместо чата, чат — запасной
      const view = toolViewOf(info.activityId);
      if (view) {
        const tv = createToolViewControl({ view: view.view, activityId: info.activityId, toolName: view.tool, mirror,
          commands: opts.commands, views: mirror.toolViews, makeChat: makeFeed });
        shown.set(info.activityId, tv); tv.activityId = info.activityId;
        return tv;
      }
      const c = pool.pop() || makeFeed();
      c.view.bind(info.activityId);
      shown.set(info.activityId, c); c.activityId = info.activityId;
      return c;
    },
    release(c) {
      if (shown.get(c.activityId) === c) shown.delete(c.activityId);
      if (c.isToolView) { c.destroy(); return; }
      if (c.greet) { c.unbind(); gPool.push(c); return; }
      c.view.unbind();
      pool.push(c);
    },
  });
  // колесо: над содержимым на полном LOD, если есть что крутить, — прокрутка содержимого, иначе камера
  engine.wheelPolicy = (x) => (x.lod === 2 && x.control && x.control.canScroll(x.event) ? 'content' : 'camera');

  return {
    // корневой элемент содержимого ноды активности (лента или плашка GUI) или null — нода не показана
    elOf(id) { const c = shown.get(id); return c && c.el && c.el.isConnected ? c.el : null; },
    // содержимое, которое сейчас в ноде активности (лента или плашка GUI), или null
    contentOf(id) { const c = shown.get(id); return c && c.el && c.el.isConnected ? c : null; },
    destroy() {
      offWatch();
      engine.setContentProvider(null);
      for (const c of pool) c.view.destroy();
      pool.length = 0;
      for (const g of plates) if (g.destroy) g.destroy();   // плашки GUI подписаны на состояние модуля gui
      plates.length = 0; gPool.length = 0;
    },
  };
}
