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

import { bindAction } from '../../vendor/controls/l1/input.js';
import { T } from '../stream/codec078/format.js';
import { encodeBlock } from '../stream/codec078/writer.js';
import { decodeBlock } from '../stream/codec078/reader.js';
import { toDict, fromDict } from '../stream/command/codec.js';
import { Lang, bindText, t, unbind } from '../core/lang/index.js';
import { IframeHost } from '../../vendor/controls/l4/iframe_host.js';
import { deepEqual, valueKey } from '../../vendor/controls/l1/value.js';
import { createContentDemand } from './content-demand.js';
import { createPreviewTransfers } from './preview-transfer.js';
import { previewTexts, viewerDocumentTexts } from './texts.js';
import { contentError, createCapacity } from './capacity.js';

const VIEWER_CALL = 0x10100;
const VIEWER_RESULT = 0x10101;
const VERSION = 1;
const STRUCT_TYPE = 'application/vbdunit-intergentum-record';
// тип чанка либы для источника с просмотрщиком модуля (лента — chunk-types.js; вкладка — mount)
export const VIEWER_CHUNK = 'intergentum-viewer';

// правило ядра (kernel/lib/type_hints.py): нижний регистр, всё кроме латиницы, цифр и `_` → `_`
export const normalizeType = (hint) => String(hint || '').toLowerCase().replace(/[^a-z0-9_]/g, '_');

// Структура ответа 078 → обычный объект (байты — Uint8Array, кадр получит их копией структурного клона).
const plainOf = (v) => (Array.isArray(v) ? v.map(plainOf) : v && v.t === T.DICT ? fromDict(v) : v);
const failure = (code, message) => Object.assign(new Error(message || code), { code });

export function createModuleViewers(mirror, commands) {
  let registry = {};
  let session = null;
  let connection = null;
  let documentVersions = {};
  const documents = new Map();      // id + маршрут → документ действующей регистрации и окна
  const registryWatchers = new Set();
  const known = new Map();          // id чанка ядра → { hint, name, size } — для вкладки «открыть крупно»
  const watchers = new Set();
  const typeWatchers = new Set();
  const sourceWatchers = new Set();
  // Спрос и представление переживают смену сетевого адреса внутри того же архива.
  const archiveSources = new Map();
  const archiveReady = createCapacity();
  let archiveScope = null, position = null;
  let sourceEpoch = 0;
  function invalidateAddresses() {
    sourceEpoch++;
    known.clear();
    for (const fn of sourceWatchers) fn();
  }
  function invalidateSources() {
    invalidateAddresses();
    archiveSources.clear();
    previews.reset();
  }
  const notify = () => { for (const fn of typeWatchers) fn(); };
  const serverCapacity = createCapacity();
  const detection = createContentDemand(commands, notify, {}, serverCapacity, detect);
  const previews = createPreviewTransfers(commands, serverCapacity);

  function documentError(id, status, reason) {
    const label = Object.hasOwn(viewerDocumentTexts, reason) ? t(viewerDocumentTexts[reason]) : '';
    return failure('viewer-document', `${id} (HTTP ${status})${label ? ' · ' + label : ''}`);
  }

  function readDocument(id, embedded = false) {
    if (!connection) return Promise.reject(failure('no-backend'));
    if (!Object.hasOwn(documentVersions, id)) return Promise.reject(documentError(id, 404, 'unregistered'));
    const suffix = embedded ? '/embedded' : '';
    const key = id + suffix;
    const previous = documents.get(key);
    if (previous) return previous.promise;
    const controller = new AbortController();
    const record = { id, text: null, controller, promise: null };
    record.promise = fetch(`${connection.origin}/api/viewer/${encodeURIComponent(id)}${suffix}`, {
      headers: { 'X-Token': connection.token }, cache: 'no-store', signal: controller.signal,
    }).then(async response => {
      if (!response.ok) {
        await response.body?.cancel().catch(() => {});
        throw documentError(id, response.status, response.headers.get('x-viewer-error'));
      }
      const text = await response.text();
      if (documents.get(key) !== record) throw failure('cancelled');
      record.text = text;
      if (!embedded) for (const fn of watchers) fn();
      return text;
    }).catch(error => {
      if (documents.get(key) !== record) throw failure('cancelled');
      documents.delete(key);
      if (!embedded) console.warn('[просмотрщики]', error.message);
      throw error;
    });
    documents.set(key, record);
    return record.promise;
  }

  function embeddedDocument(module, name) {
    if (typeof name !== 'string' || !/^[a-zA-Z0-9_-]+$/.test(name)) {
      return Promise.reject(failure('viewer-name', String(name)));
    }
    return readDocument(`${module}.${name}`, true);
  }

  function prefetch() {
    if (!connection) return;
    const ids = new Set(Object.values(registry).map(entry => entry.viewer));
    for (const id of ids) if (!documents.has(id)) readDocument(id).catch(() => {});
  }
  function clearDocuments(keep) {
    for (const [key, record] of documents) {
      if (keep?.(record.id)) continue;
      documents.delete(key);
      record.controller.abort();
    }
  }
  const set = (types = {}, versions, gui = connection?.gui) => {
    const b = mirror.backendSource;
    const nextConnection = b ? { origin: b.origin, token: b.token, session, gui } : null;
    const nextVersions = versions ?? Object.fromEntries(Object.values(types).map(entry => [entry.viewer, 0]));
    const sameConnection = deepEqual(connection, nextConnection);
    if (sameConnection && deepEqual(documentVersions, nextVersions) && deepEqual(registry, types)) return;
    const changedIds = [...new Set([...Object.keys(documentVersions), ...Object.keys(nextVersions)])]
      .filter(id => !sameConnection || documentVersions[id] !== nextVersions[id]);
    clearDocuments(id => sameConnection && Object.hasOwn(nextVersions, id) && documentVersions[id] === nextVersions[id]);
    if (!sameConnection) {
      connection = nextConnection;
      invalidateSources();
    }
    documentVersions = nextVersions;
    registry = types;
    prefetch();
    for (const fn of registryWatchers) fn(changedIds);
    for (const fn of watchers) fn();
    notify();
  };
  const off = mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' && value) {
      session = value.session || session;
      previews.reset();
      previews.configure(value.content);
      detection.configure(value.content);
      detection.invalidate(value.content?.revision || 0);
      set(value.viewers, value.viewer_documents, value.gui);
    }
    else if (kind === 'viewers' && value) set(value.types, value.documents);
    else if (kind === 'content_revision') detection.invalidate(value);
    else if (kind === 'content_capacity') serverCapacity.release();
  });
  const resetDetection = mirror.watch(changes => {
    if (changes.world || (changes.resets && !changes.archiveContinuation)) {
      invalidateSources(); detection.invalidate();
    }
  });

  let displayed = null;
  const stopView = mirror.worldView?.watch(state => {
    const key = state.phase === 'ready' && state.shown ? `${state.shown.revision}:${state.shown.intent}`
      : state.phase === 'idle' ? null : '';
    const shown = state.shown?.continuity != null ? state.shown : null;
    const next = state.phase === 'idle' ? null : shown;
    const same = archiveScope === next || (!!archiveScope && !!next && archiveScope.module === next.module &&
      archiveScope.continuity === next.continuity && deepEqual(archiveScope.source, next.source));
    if (displayed === key && same) return;
    displayed = key;
    position?.controller.abort(contentError('changed'));
    position = null;
    if (same && (archiveScope || state.phase === 'loading')) invalidateAddresses();
    else {
      archiveScope = next;
      invalidateSources();
      detection.invalidate();
    }
    if (shown && state.phase === 'ready') position = { spec: shown, controller: new AbortController() };
    archiveReady.release();
  });
  const sourceFor = id => {
    const state = mirror.worldView?.state;
    if (!state || state.phase === 'idle') return id;
    if (state.phase !== 'ready' || !state.shown) return null;
    return archiveAddress(state.shown, id);
  };
  const archiveAddress = ({ revision, intent }, id) => `archive:${revision}:${intent}:${id}`;

  function holdPreview(ref) {
    if (!archiveScope || !ref?.activity || !ref.cid || ref.version == null) return null;
    const key = valueKey([ref.cid, ref.version]);
    let source = archiveSources.get(key);
    if (!source) {
      source = { scope: archiveScope, cid: ref.cid, refs: new Set() };
      archiveSources.set(key, source);
    }
    const claim = { ...ref };
    source.refs.add(claim);
    return { source, release() {
      source.refs.delete(claim);
      if (!source.refs.size && archiveSources.get(key) === source) archiveSources.delete(key);
    } };
  }

  async function withPreviewSource(source, signal, run, retry = true) {
    if (typeof source === 'string') return run(source, signal);
    while (source?.scope === archiveScope && source?.refs.size) {
      signal.throwIfAborted();
      const stamp = position;
      if (!stamp) { await archiveReady.wait(archiveReady.version, signal); continue; }
      if (![...source.refs].some(ref => mirror.currentFeedChunk(ref))) throw contentError('not-found');
      const current = AbortSignal.any([signal, stamp.controller.signal]);
      try {
        const result = await run(archiveAddress(stamp.spec, source.cid), current);
        current.throwIfAborted();
        return result;
      } catch (error) {
        if (signal.aborted || !stamp.controller.signal.aborted) throw error;
        if (!retry) throw contentError('changed');
      }
    }
    throw contentError('cancelled');
  }

  function detect(source, ticket, signal) {
    return withPreviewSource(source, signal, (address, current) => {
      if (typeof source === 'string') return commands.send('content_detect', { source: address, ticket });
      ticket += ':' + (++requestSeq);
      const cancel = () => commands.send('content_cancel', { ticket });
      current.addEventListener('abort', cancel, { once: true });
      return commands.send('content_detect', { source: address, ticket })
        .finally(() => current.removeEventListener('abort', cancel));
    });
  }

  let requestSeq = 0;
  async function call(id, source, op, args, signal, scope) {
    if (op !== 'gui.preview' && op !== 'gui.asset') {
      const desc = await scope.describe(async () => (await call(id, source, 'gui.preview', {}, signal, scope)).payload);
      if (desc.decoded_bytes != null && op !== 'preview_info' && op !== 'gui.info') {
        try { await scope.waitForMemory(desc.decoded_bytes, signal, true); }
        catch (error) { if (error.code === 'too-large') scope.onLimit?.(); throw error; }
      }
    }
    return withPreviewSource(source, scope.signalFor(signal), async (address, current) => {
      await scope.readdress(address);
      current.throwIfAborted();
      const send = () => callAt(id, address, op, args, current, scope);
      return op === 'gui.preview' ? scope.describeLease(send) : send();
    }, op.startsWith('gui.'));
  }

  async function callAt(id, address, op, args, signal, scope, part = null) {
    const b = mirror.backendSource;
    if (!b) throw failure('no-backend');
    const body = encodeBlock([{ t: T.RECORD, label: VIEWER_CALL,
      fields: [VERSION, ++requestSeq, address, op, toDict({ ...(args || {}), language: Lang.current() })] }]);
    const resultRequest = op !== 'gui.preview' && scope.representation?.mode === 'finite';
    const answer = await scope.fetch(`${b.origin}/api/viewer/${encodeURIComponent(id)}/call`, {
      method: 'POST', body, cache: 'no-store', signal,
      headers: { 'X-Token': b.token, 'X-Session': session || '', 'Content-Type': 'application/octet-stream' },
    }, part, resultRequest);
    const r = answer.response;
    const contentType = (r.headers.get('content-type') || '').split(';')[0].trim();
    const data = answer.payload;
    if (contentType !== STRUCT_TYPE) return { contentType, payload: data };
    const { values } = await decodeBlock(new Uint8Array(data));
    const rec = values[0];
    if (!rec || rec.t !== T.RECORD || rec.label !== VIEWER_RESULT) throw failure('failed', 'not a VIEWER_RESULT');
    const payload = plainOf(rec.fields[2]);
    if (payload?.error === 'preview_too_large' || payload?.error === 'preview_memory') {
      scope.onLimit?.(payload.representation_bytes, resultRequest && payload.error === 'preview_too_large');
      throw failure('too-large');
    }
    return { contentType, payload };
  }
  // Вызовы всех песочниц просмотрщиков — сюда (либа в сеть не ходит). Чанк либы несёт источник и id просмотрщика.
  IframeHost.setCallHandler(async ({ chunk, op, args, signal }) => {
    if (!chunk || chunk.type !== VIEWER_CHUNK || !chunk.viewer || !chunk.source) throw failure('no-backend');
    try {
      if (op === 'gui.asset') {
        // Ресурс самого просмотрщика проходит обычный бюджет передач в отдельной аренде.
        // Отказ в ресурсе не переводит содержимое текущего предпросмотра в состояние лимита.
        const scope = previews.scope(chunk.source);
        try { return await call(chunk.viewer, chunk.source, op, args, signal, scope); }
        finally { await scope.close(); }
      }
      if (op === 'gui.stream.release') {
        chunk.previewScope.releasePart(args.part);
        return { contentType: STRUCT_TYPE, payload: { ok: true } };
      }
      if (op === 'gui.stream.read') {
        const scope = chunk.previewScope;
        const desc = await scope.describe(async () => (await call(chunk.viewer, chunk.source, 'gui.preview', {}, signal, scope)).payload);
        return await withPreviewSource(chunk.source, scope.signalFor(signal), async (address, current) => {
          await scope.readdress(address);
          current.throwIfAborted();
          await scope.describeLease(() => callAt(chunk.viewer, address, 'gui.preview', {}, current, scope));
          const part = await scope.beginPart(args.size ?? desc.part_bytes, current);
          try {
            const result = await callAt(chunk.viewer, address, desc.operation, args, current, scope, part);
            current.throwIfAborted();
            if (!(result.payload instanceof ArrayBuffer)) throw failure('failed', 'stream part must be bytes');
            return { contentType: result.contentType, payload: { part: part.token, bytes: result.payload } };
          } catch (error) { scope.releasePart(part.token); throw error; }
        });
      }
      if (op === 'gui.memory') {
        try { await chunk.previewScope.waitForMemory(args.bytes, signal); }
        catch (error) { if (error.code === 'too-large') chunk.previewScope.onLimit?.(); throw error; }
        return { contentType: STRUCT_TYPE, payload: { ok: true } };
      }
      return await call(chunk.viewer, chunk.source, op, args, signal, chunk.previewScope);
    } catch (e) {
      if (e && e.code === 'changed' && typeof chunk.onChanged === 'function') chunk.onChanged();
      throw e;
    }
  });

  const entryOf = (hint) => hint && Object.hasOwn(registry, normalizeType(hint)) ? registry[normalizeType(hint)] : null;
  const documentNow = (id) => { const rec = documents.get(id); return rec ? rec.text : null; };

  function previewBinding(ctrl, source, { entry, onResultLimit, manual = false } = {}) {
    let scope = null;
    const binding = {
      get scope() { return scope; },
      blocked: false,
      bytes: 0,
      temperature(temp) {
        if (temp === 'cold') { scope?.close(); scope = null; return; }
        if (!scope) {
          scope = previews.scope(source, entry);
          if (manual) scope.promote();
          const created = scope;
          scope.onLimit = (bytes, resultRequest) => {
            if (scope !== created) return;
            if (resultRequest && onResultLimit) {
              if (!manual) onResultLimit();
              return;
            }
            if (Number.isSafeInteger(bytes) && bytes >= 0) binding.bytes = bytes;
            ctrl.update({ chunk: { ...ctrl.opts.chunk, size: binding.bytes }, clickToLoadBytes: -1,
              previewSizeUnknown: binding.bytes === 0 });
            binding.blocked = true; ctrl.heavyPinned = false; ctrl.heavyClickOnly = true; ctrl.setTemp('cold');
          };
        }
        scope.pause(temp !== 'live');
        if (ctrl.opts?.chunk) ctrl.opts.chunk.previewScope = scope;
      },
      load() { manual = true; if (binding.blocked) scope?.promote(); binding.blocked = false; ctrl.update({ clickToLoadBytes: Infinity }); ctrl.heavyClickOnly = false; },
      close() {
        const closed = scope?.close();
        scope = null;
        return closed;
      },
    };
    return binding;
  }

  // Чанк либы для источника: id — ключ показа (по нему либа помнит состояние просмотрщика), source — для трубы.
  const libChunk = ({ key, entry, source, name, size, onChanged }) => ({
    type: VIEWER_CHUNK, id: key, viewer: entry.viewer, source, name, size, inline: !!entry.inline, onChanged,
  });

  // Поднять просмотрщик во вкладке (окно файлов, «открыть крупно»): кадр на всю вкладку, грузится сразу (размер
  // не спрашиваем — человек сам открыл). Документ ещё не пришёл — ждём его.
  function mount(host, { entry, source, key, name, size, onChanged, onError, onReady }) {
    let alive = true;
    let ctrl, binding, retry, retryInput, request;
    let version;
    const openedAt = connection;
    function release() {
      if (retry) { retryInput.close(); unbind(retry); retry.remove(); retry = null; }
      const closed = binding?.close();
      if (ctrl) IframeHost.release(ctrl);
      ctrl = binding = null;
      return closed;
    }
    function offerRetry() {
      if (retry) return;
      retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'panel-file__preview-retry';
      bindText(retry, previewTexts.loadLarger);
      retryInput = bindAction(retry, async () => {
        const current = request;
        const text = documentNow(entry.viewer);
        await release();
        if (alive && request === current && text !== null) start(text, true);
      }, () => alive);
      host.append(retry);
    }
    function start(text, manual = false) {
      onReady?.();
      ctrl = IframeHost.lease();
      binding = previewBinding(ctrl, source, { entry, manual, onResultLimit: offerRetry });
      ctrl.mount(host, {
        chunk: { ...libChunk({ key, entry, source, name, size, onChanged }), size: binding.bytes, sourceSize: size },
        srcdoc: text, options: entry.view || {}, placement: 'panel',
        stateKey: key, title: name || entry.viewer, lod: 2, clickToLoadBytes: Infinity,
        onLoadRequest: binding.load, onTemperature: binding.temperature,
      });
      ctrl.heavyPinned = true;
    }
    function refresh() {
      if (!alive) return;
      if (connection !== openedAt) {
        subscription.destroy();
        onError?.(failure('changed', t(viewerDocumentTexts['window_changed'])));
        return;
      }
      const nextVersion = documentVersions[entry.viewer];
      if (request && nextVersion === version) return;
      version = nextVersion;
      release();
      const text = documentNow(entry.viewer);
      const pending = request = text !== null ? Promise.resolve(text) : readDocument(entry.viewer);
      if (text !== null) { start(text); return; }
      pending.then(doc => {
        if (alive && request === pending) start(doc);
      }, error => {
        if (alive && request === pending && error.code !== 'cancelled') onError?.(error);
      });
    }
    registryWatchers.add(refresh);
    const subscription = { destroy() {
      alive = false;
      request = null;
      registryWatchers.delete(refresh);
      release();
    } };
    refresh();
    return subscription;
  }

  let opener = null;
  return {
    // реестр: подсказка типа → запись просмотрщика или null
    match: entryOf,
    detect: detection.acquire,
    holdPreview,
    sourceFor,
    get sourceEpoch() { return sourceEpoch; },
    watchSource(fn) { sourceWatchers.add(fn); return () => sourceWatchers.delete(fn); },
    isCurrentSource(source) {
      const id = source.startsWith('archive:') ? source.split(':', 4)[3] : source;
      return !!id && sourceFor(id) === source;
    },
    detectionCounts: detection.counts,
    previewScope: previews.scope,
    previewBinding,
    previewCounts: previews.counts,
    setPreviewEviction: previews.setEviction,
    get waitingForPreviewBudget() { return previews.waitingForBudget; },
    call,
    async body(source, scope, signal) {
      const b = mirror.backendSource;
      if (!b) throw failure('no-backend');
      return withPreviewSource(source, scope.signalFor(signal), async (address, current) => {
        await scope.readdress(address);
        current.throwIfAborted();
        return (await scope.fetch(`${b.origin}/api/content/body/${encodeURIComponent(address)}`, {
          signal: current, headers: { 'X-Token': b.token, 'X-Session': session || '' }, cache: 'no-store' })).payload;
      });
    },
    // «Открыть» источник-чанк во вкладке справа (хозяин окна задаёт, как: main.js — вид панели «chunk»)
    setOpener(fn) { opener = typeof fn === 'function' ? fn : null; },
    open(cid, info) {
      if (cid && typeof cid === 'object' &&
          (cid.scope !== archiveScope || ![...cid.refs].some(ref => mirror.currentFeedChunk(ref)))) return;
      const source = cid && typeof cid === 'object' ? sourceFor(cid.cid) : cid;
      if (!opener || !source || !this.isCurrentSource(source)) return;
      if (info) this.remember(source, info);
      opener(source);
    },
    openFeed(ref, info) {
      const state = mirror.worldView?.state;
      if (state && state.phase !== 'idle' && !mirror.currentFeedChunk(ref)) return;
      this.open(sourceFor(ref.cid), info);
    },
    documentNow,
    requestDocument(id) { readDocument(id).catch(() => {}); },
    embeddedDocument,
    watchRegistry(fn) { registryWatchers.add(fn); return () => registryWatchers.delete(fn); },
    libChunk,
    mount,
    // id чанка ядра → сведения для вкладки «открыть крупно» (лента запоминает, вкладка читает)
    remember(cid, info) { if (cid) { known.delete(cid); known.set(cid, info); while (known.size > 512) known.delete(known.keys().next().value); } },
    known(cid) { return known.get(cid) || null; },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    watchTypes(fn) { typeWatchers.add(fn); return () => typeWatchers.delete(fn); },
    destroy() { off(); stopView?.(); resetDetection(); invalidateSources(); detection.invalidate(); watchers.clear(); typeWatchers.clear(); registryWatchers.clear(); sourceWatchers.clear(); clearDocuments(); IframeHost.setCallHandler(null); },
  };
}

// Один экземпляр на окно — для видов и типов чанков, которые создают реестры (у них нет доступа к зеркалу).
let current = null;
export const setModuleViewers = (v) => { current = v; };
export const moduleViewers = () => current;
