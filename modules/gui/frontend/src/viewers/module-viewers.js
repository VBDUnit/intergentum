// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРОСМОТРЩИКИ МОДУЛЕЙ — хозяин в окне (арх gui §8, §10; `protocol.md` §5а; решение владельца 03.11: просмотрщик
   открывает и бинарный чанк из ленты, и файл из окна файлов).

   Модуль кладёт просмотрщик своих типов в `.gui/viewers/<папка>` (pdf и office — модуль документов, картинки, архивы,
   звук и видео). Бекенд gui собирает их в реестр и отдаёт окну в `hello` (`viewers`) и уведомлением `viewers`:
   { нормализованный тип: { viewer, interactive, wants_wheel, backend, view, native, inline } }. Тип нормализуется
   правилом ядра (нижний регистр, всё кроме латиницы, цифр и `_` → `_`): `image/png` → `image_png`.

   Кадр просмотрщика поднимает песочница либы (IframeHost, CUSTOM_VIEWERS.md либы): изолированный кадр без общего
   происхождения, рантайм `window.viewer` (call, setState, on('restore'), setHeight, lang/onLang, options, open),
   температуры (живых — единицы на всё окно, остальные — постер; состояние показа либа возвращает событием restore).
   Документ кадра — строка `GET /api/viewer/<id>` (сервер собрал index.html со стилями и скриптами просмотрщика):
   окно берёт документы всех просмотрщиков реестра заранее, при его приходе, — либе строка нужна в момент поднятия
   кадра.

   Источник просмотрщика (сервер — view_sources.py): id бинарного чанка из кадров окна (вложение в ленте) или знак
   файла, который окно открыло намерением view_file_open. Из кадров трансляции просмотрщик ничего не берёт — только
   просит у бекенда: `viewer.call(op, args)` либа отдаёт сюда (IframeHost.setCallHandler), окно шлёт
   `POST /api/viewer/<id>/call` с записью VIEWER_CALL (источник, операция, аргументы, язык). Отказ — ошибка с кодом:
   not-found · timeout · failed · bad-request · no-session · too-large · changed (файл поменялся под открытым
   просмотром — хозяин источника открывает его заново: chunk.onChanged). */

import { T } from '../stream/codec078/format.js';
import { encodeBlock } from '../stream/codec078/writer.js';
import { decodeBlock } from '../stream/codec078/reader.js';
import { toDict, fromDict } from '../stream/command/codec.js';
import { Lang } from '../core/lang/index.js';
import { IframeHost } from '../../vendor/controls/l4/iframe_host.js';

const VIEWER_CALL = 0x10100;
const VIEWER_RESULT = 0x10101;
const VERSION = 1;
const STRUCT_TYPE = 'application/x-fmaos-record';
const CODE_BY_STATUS = { 400: 'bad-request', 403: 'no-session', 404: 'not-found', 409: 'changed', 413: 'too-large', 502: 'failed', 504: 'timeout' };
// тип чанка либы для источника с просмотрщиком модуля (лента — chunk-types.js; вкладка — mount)
export const VIEWER_CHUNK = 'fmaos-viewer';

// правило ядра (kernel/lib/type_hints.py): нижний регистр, всё кроме латиницы, цифр и `_` → `_`
export const normalizeType = (hint) => String(hint || '').toLowerCase().replace(/[^a-z0-9_]/g, '_');

// Структура ответа 078 → обычный объект (байты — Uint8Array, кадр получит их копией структурного клона).
const plainOf = (v) => (Array.isArray(v) ? v.map(plainOf) : v && v.t === T.DICT ? fromDict(v) : v);
const failure = (code, message) => Object.assign(new Error(message || code), { code });

export function createModuleViewers(mirror) {
  let registry = {};
  let session = null;
  const documents = new Map();      // id просмотрщика → { text | null, promise }
  const known = new Map();          // id чанка ядра → { hint, name, size } — для вкладки «открыть крупно»
  const watchers = new Set();

  function prefetch() {
    const b = mirror.backendSource;
    if (!b) return;
    for (const entry of Object.values(registry)) {
      const id = entry && entry.viewer;
      if (!id || documents.has(id)) continue;
      const rec = { text: null, promise: null };
      rec.promise = fetch(`${b.origin}/api/viewer/${encodeURIComponent(id)}`, { headers: { 'X-Token': b.token }, cache: 'no-store' })
        .then((r) => { if (!r.ok) throw new Error(`viewer ${id}: ${r.status}`); return r.text(); })
        .then((text) => { rec.text = text; for (const fn of watchers) fn(); return text; });
      rec.promise.catch((e) => { documents.delete(id); console.warn('[просмотрщики]', e && e.message); });
      documents.set(id, rec);
    }
  }
  const set = (value) => {
    registry = value && typeof value === 'object' ? value : {};
    documents.clear();
    prefetch();
    for (const fn of watchers) fn();
  };
  const off = mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value) { session = value.session || session; set(value.viewers); }
    else if (kind === 'viewers' && value) set(value);
  });

  let requestSeq = 0;
  async function call(id, source, op, args, signal) {
    const b = mirror.backendSource;
    if (!b) throw failure('no-backend');
    const body = encodeBlock([{ t: T.RECORD, label: VIEWER_CALL,
      fields: [VERSION, ++requestSeq, source, op, toDict({ ...(args || {}), language: Lang.current() })] }]);
    const r = await fetch(`${b.origin}/api/viewer/${encodeURIComponent(id)}/call`, {
      method: 'POST', body, cache: 'no-store', signal,
      headers: { 'X-Token': b.token, 'X-Session': session || '', 'Content-Type': 'application/octet-stream' },
    });
    if (!r.ok) throw failure(CODE_BY_STATUS[r.status] || 'failed', await r.text().catch(() => ''));
    const contentType = (r.headers.get('content-type') || '').split(';')[0].trim();
    const data = await r.arrayBuffer();
    if (contentType !== STRUCT_TYPE) return { contentType, payload: data };
    const { values } = await decodeBlock(new Uint8Array(data));
    const rec = values[0];
    if (!rec || rec.t !== T.RECORD || rec.label !== VIEWER_RESULT) throw failure('failed', 'not a VIEWER_RESULT');
    return { contentType, payload: plainOf(rec.fields[2]) };
  }
  // Вызовы всех песочниц просмотрщиков — сюда (либа в сеть не ходит). Чанк либы несёт источник и id просмотрщика.
  IframeHost.setCallHandler(async ({ chunk, op, args, signal }) => {
    if (!chunk || chunk.type !== VIEWER_CHUNK || !chunk.viewer || !chunk.source) throw failure('no-backend');
    try {
      return await call(chunk.viewer, chunk.source, op, args, signal);
    } catch (e) {
      if (e && e.code === 'changed' && typeof chunk.onChanged === 'function') chunk.onChanged();
      throw e;
    }
  });

  const entryOf = (hint) => (hint ? registry[normalizeType(hint)] || null : null);
  const documentNow = (id) => { const rec = documents.get(id); return rec ? rec.text : null; };

  // Чанк либы для источника: id — ключ показа (по нему либа помнит состояние просмотрщика), source — для трубы.
  const libChunk = ({ key, entry, source, name, size, onChanged }) => ({
    type: VIEWER_CHUNK, id: key, viewer: entry.viewer, source, name, size, inline: !!entry.inline, onChanged,
  });

  // Поднять просмотрщик во вкладке (окно файлов, «открыть крупно»): кадр на всю вкладку, грузится сразу (размер
  // не спрашиваем — человек сам открыл). Документ ещё не пришёл — ждём его.
  function mount(host, { entry, source, key, name, size, onChanged, onError }) {
    const ctrl = IframeHost.lease();
    let alive = true;
    const opts = () => ({ chunk: libChunk({ key, entry, source, name, size, onChanged }), srcdoc: documentNow(entry.viewer) || '',
      options: entry.view || {}, stateKey: key, title: name || entry.viewer, lod: 2, clickToLoadBytes: Infinity });
    const start = () => { if (alive) { ctrl.mount(host, opts()); ctrl.heavyPinned = true; } };
    if (documentNow(entry.viewer) != null) start();
    else {
      prefetch();
      const rec = documents.get(entry.viewer);
      if (!rec) { if (onError) onError(new Error('no backend')); }
      else rec.promise.then(start, (e) => { if (alive && onError) onError(e); });
    }
    return { destroy() { alive = false; IframeHost.release(ctrl); } };
  }

  let opener = null;
  return {
    // реестр: подсказка типа → запись просмотрщика или null
    match: entryOf,
    // «Открыть» источник-чанк во вкладке справа (хозяин окна задаёт, как: main.js — вид панели «chunk»)
    setOpener(fn) { opener = typeof fn === 'function' ? fn : null; },
    open(cid) { if (opener && cid) opener(cid); },
    documentNow,
    libChunk,
    mount,
    // id чанка ядра → сведения для вкладки «открыть крупно» (лента запоминает, вкладка читает)
    remember(cid, info) { if (cid) known.set(cid, info); },
    known(cid) { return known.get(cid) || null; },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    destroy() { off(); watchers.clear(); IframeHost.setCallHandler(null); },
  };
}

// Один экземпляр на окно — для видов и типов чанков, которые создают реестры (у них нет доступа к зеркалу).
let current = null;
export const setModuleViewers = (v) => { current = v; };
export const moduleViewers = () => current;
