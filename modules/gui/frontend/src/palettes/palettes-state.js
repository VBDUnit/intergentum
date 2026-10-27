// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПАЛИТРЫ МОДУЛЕЙ — каталог и содержимое.

   Кнопки палитр — разобранные модулем gui файлы `.gui/palettes/<палитра>.toml` модулей: спрашиваем раз командой
   palette_list (на языке интерфейса: подписи бекенд отдаёт уже на нём) и держим; переспрашиваем по уведомлению
   palettes_changed и сменой языка. Значок бекенд отдаёт парой «байты файла + тип» (icon, icon_type) — здесь он
   приводится к виду { mime, data } (SVG — текстом), который рисует палитра. Содержимое палитры — palette_items (функция
   модуля gui_palette_items) на языке интерфейса: кэш по палитре, сбрасывается сменой языка и уведомлением
   palette_items_changed. На кого можно положить и что сделать — targets / drop (функции модуля через модуль gui).

   Палитра — key `<модуль>/<палитра>`. */

import { INTENT } from '../link/commands.js';
import { NOTICE } from '../stream/command/schema.js';
import { Lang } from '../core/lang/index.js';
import { pickTitle } from '../files/settings/model.js';

export const paletteKey = (p) => p.module + '/' + p.palette;

// Значок палитры: пара бекенда (icon — байты, icon_type — тип) → { mime, data }; SVG — текстом (рисуется маской).
// Уже в нужном виде (макет) — как есть; нет значка или незнакомый вид — null (значок по умолчанию).
const svgText = new TextDecoder('utf-8');
function iconOf(p) {
  const icon = p.icon;
  if (icon && typeof icon === 'object' && !(icon instanceof Uint8Array) && icon.mime) return icon;
  if (!(icon instanceof Uint8Array) || typeof p.icon_type !== 'string') return null;
  return p.icon_type === 'image/svg+xml' ? { mime: p.icon_type, data: svgText.decode(icon) } : { mime: p.icon_type, data: icon };
}
const paletteOf = (p) => Object.assign({}, p, { icon: iconOf(p) });

// Элемент палитры: title и text модуль отдаёт строкой или банком языков {ru, en, …} (канон: «на обязательных
// языках») — здесь они приводятся к строке на языке, на котором спрашивали (кэш сбрасывается сменой языка).
const itemOf = (it, language) => Object.assign({}, it, {
  title: pickTitle(it.title, language, null) || String(it.id),
  text: pickTitle(it.text, language, null) || '',
});

export function createPalettesState(mirror, commands) {
  let list = [], asking = null, listAsk = 0;
  const items = new Map();       // key → { list, asking }
  const subs = new Set();        // fn({ kind: 'list' | 'items', key? })
  const emit = (ev) => { for (const fn of subs) fn(ev); };
  const lang = () => Lang.current();

  // Каждый новый вопрос (смена языка, palettes_changed) перекрывает прежний: ответ устаревшего вопроса отбрасывается.
  function askList() {
    const ask = ++listAsk;
    asking = commands.send(INTENT.PALETTE_LIST, { language: lang() }).then((r) => {
      if (ask !== listAsk) return asking;
      asking = null;
      const v = r.status === 'done' && r.value && Array.isArray(r.value.palettes) ? r.value.palettes.map(paletteOf) : null;
      if (v) { list = v.slice().sort((a, b) => (a.order ?? 100) - (b.order ?? 100) || (paletteKey(a) < paletteKey(b) ? -1 : 1)); emit({ kind: 'list' }); }
      return list;
    });
    return asking;
  }
  function askItems(key) {
    const p = list.find((x) => paletteKey(x) === key);
    if (!p) return Promise.resolve([]);
    let e = items.get(key);
    if (!e) items.set(key, e = { list: null, asking: null });
    if (e.list) return Promise.resolve(e.list);
    if (e.asking) return e.asking;
    const language = lang();
    e.asking = commands.send(INTENT.PALETTE_ITEMS, { module: p.module, palette: p.palette, language }).then((r) => {
      e.asking = null;
      e.list = r.status === 'done' && r.value && Array.isArray(r.value.items)
        ? r.value.items.filter((it) => it && it.id !== undefined).map((it) => itemOf(it, language)) : [];
      emit({ kind: 'items', key });
      return e.list;
    });
    return e.asking;
  }
  function dropItems(key) {
    for (const k of key ? [key] : [...items.keys()]) { items.delete(k); emit({ kind: 'items', key: k }); }
  }

  const offNotice = mirror.listen('notice', ({ kind, value }) => {
    if (kind === NOTICE.PALETTES_CHANGED) { askList(); dropItems(null); return; }
    if (kind === NOTICE.PALETTE_ITEMS_CHANGED && value) dropItems(paletteKey(value));
  });
  const offLang = Lang.watch(() => { askList(); dropItems(null); });
  askList();

  const byKey = (key) => list.find((x) => paletteKey(x) === key) || null;
  return {
    get list() { return list; },
    byKey,
    title: (key) => { const p = byKey(key); return p ? pickTitle(p.title, lang(), null) || p.palette : key; },
    help: (key) => { const p = byKey(key); return p ? pickTitle(p.help, lang(), null) || '' : ''; },
    hint: (key) => { const p = byKey(key); return p ? pickTitle(p.hint, lang(), null) || '' : ''; },
    color: (key) => { const p = byKey(key); return p && typeof p.color === 'string' ? p.color : null; },
    items: (key) => { const e = items.get(key); return e && e.list ? e.list : null; },
    askItems,
    // на кого из кандидатов (id активностей) можно положить элемент → Promise<Set id>
    targets(key, item, candidates) {
      const p = byKey(key);
      if (!p || !candidates.length) return Promise.resolve(new Set());
      return commands.send(INTENT.PALETTE_TARGETS, { module: p.module, palette: p.palette, item, candidates })
        .then((r) => new Set(r.status === 'done' && r.value && Array.isArray(r.value.allow) ? r.value.allow : []));
    },
    // бросок: вызовы тулов печатает модуль gui → итог команды-тула { status, reason, text, value }
    drop(key, item, activity) {
      const p = byKey(key);
      if (!p) return Promise.resolve({ status: 'refused', reason: 'no_palette' });
      return commands.send(INTENT.PALETTE_DROP, { module: p.module, palette: p.palette, item, activity, language: lang() });
    },
    watch(fn) { subs.add(fn); return () => subs.delete(fn); },
    destroy() { offNotice(); offLang(); subs.clear(); },
  };
}
