// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТИПЫ ЧАНКОВ ЛЕНТЫ — что регистрирует приложение в реестре либы (CONTROLS_GUIDE 11.3). Либа рисует только то, что
   зарегистрировано; остальное — плашка «Скачать» (onDownload ленты).

   - 'text' — текстовый комплекс либы (markdown, стрим-путь, складки).
   - IMAGE_TYPE — картинка с ленивым телом (bodies.js): просмотрщик картинок либы (ImageChunk), которому чанк
     подставляется с адресом тела, когда тело пришло. Тело запрашивается при монтировании — то есть только для
     чанков в окне ленты; на силуэте (LOD 0) — не запрашивается вовсе.

   - VIEWER_CHUNK — вложение, которое модуль-поставщик показывает просмотрщиком прямо в ленте (поле inline манифеста):
     песочница либы (IframeHost) с документом просмотрщика; вызовы просмотрщика — окну (viewers/module-viewers.js);
     «открыть крупно» (двойной щелчок по постеру, viewer.open()) — вкладка справа.
   - VIEWER_CARD — вложение с просмотрщиком, но не в ленте: карточка «имя · тип · размер» и кнопки «Открыть» (вкладка
     справа с просмотрщиком) и «Скачать».

   Складка размышлений (TextChunk.setFolds): по нашим маркерам, которыми chunks.js обёртывает чанки-размышления
   (Р-10). Теги моделей (<think>) фронтенд не разбирает — это делает модуль инференса (решение владельца 30.10).
   Спойлеры служебного (право, запрет, вызов тула; владелец, 29.10 и 30.10) — складка нашими маркерами с захватом «код|имя»
   (chunks.js), заголовок — foldTitle на языке окна. */

import { bindAction, bindInputTarget } from '../../../vendor/controls/l1/input.js';
import { ChunkRegistry } from '../../../vendor/controls/l4/chunk_host.js';
import { TextChunk } from '../../../vendor/controls/l4/chunk_text.js';
import { ImageChunk } from '../../../vendor/controls/l4/chunk_image.js';
import { IframeHost } from '../../../vendor/controls/l4/iframe_host.js';
import { Ticker } from '../../../vendor/controls/l1/ticker.js';
import { IMAGE_TYPE, VIEWER_CARD, CONTENT_TYPE, resolveLibChunk, THINK_OPEN, THINK_CLOSE, FOLD_OPEN, FOLD_CLOSE } from './chunks.js';
import { watchContent } from '../../viewers/content-visibility.js';
import { t, format } from '../../core/lang/index.js';
import { VIEWER_CHUNK, moduleViewers } from '../../viewers/module-viewers.js';
import { feedTexts } from './texts.js';

let installed = false;

export function installChunkTypes(bodies) {
  if (installed) return;
  installed = true;
  ChunkRegistry.register(TextChunk.type, TextChunk);
  ChunkRegistry.register(IMAGE_TYPE, imageComplex(bodies));
  ChunkRegistry.register(VIEWER_CHUNK, viewerComplex());
  ChunkRegistry.register(VIEWER_CARD, cardComplex(bodies));
  ChunkRegistry.register(CONTENT_TYPE, contentComplex(bodies));
  const title = () => t(feedTexts.thinking);
  TextChunk.setFolds([{ open: THINK_OPEN, close: THINK_CLOSE, title },
    { open: FOLD_OPEN, close: FOLD_CLOSE, title: foldTitle }]);
}

// Место превью принадлежит GUI и переживает выключение его ресурсов.
const PREVIEW_HEIGHT_CAP = 512;

function contentComplex(bodies) {
  const image = imageComplex(bodies), viewer = viewerComplex(), card = cardComplex(bodies);
  const geometry = new Map();       // source × ширина × LOD → {height, representation}
  const observed = new WeakMap(), pending = new Set();
  const observer = new ResizeObserver(entries => {
    for (const entry of entries) observed.get(entry.target)?.(entry);
  });
  Ticker.register('write', () => {
    for (const write of pending) write();
    pending.clear();
  });

  function geometryKey(chunk, width, lod) {
    return lod === 2 && chunk.source && width > 0
      ? JSON.stringify([bodies.worldGeneration ?? 0, chunk.source, chunk.ref?.version, Math.round(width), lod]) : null;
  }

  function make() {
    const node = document.createElement('div');
    const presentation = document.createElement('div');
    presentation.style.display = 'flow-root';
    node.append(presentation);
    let opts = null, child = null, kind = null, demand = null, stop = null, unwatch = null, held = null;
    let visible = false, generation = 0, currentChunk = null;
    let key = null, saved = null;

    function reserve() {
      // presentation измеряет естественную высоту независимо от резерва.
      // При смене тела даже более высокая временная карточка не растянет слот.
      node.style.height = saved ? `${saved.height}px` : '';
      node.style.overflow = saved ? 'clip' : '';
    }
    function selectGeometry() {
      const width = opts?.width;
      const next = opts ? geometryKey(opts.chunk, width, opts.lod) : null;
      if (next === key) return;
      key = next;
      saved = key ? geometry.get(key) || null : null;
      if (saved) { geometry.delete(key); geometry.set(key, saved); }
      reserve();
    }
    function measure(entry) {
      if (!key || !visible || (kind !== image && kind !== viewer)) return;
      // Наличие пропорции у тела ещё не означает, что контрол записал её
      // в DOM. Черновой замер не должен затереть сохранённый размер.
      if (kind === image && !child.geometryReady()) return;
      const height = entry.borderBoxSize?.[0]?.blockSize ?? entry.contentRect.height;
      if (!(height > 0) || (saved && Math.abs(saved.height - height) < 0.05)) return;
      saved = { height, representation: currentChunk.viewer || currentChunk.type };
      geometry.delete(key);
      geometry.set(key, saved);
      if (geometry.size > PREVIEW_HEIGHT_CAP) geometry.delete(geometry.keys().next().value);
      pending.add(reserve);
      Ticker.request();
    }
    function dropChild() {
      pending.delete(reserve);
      reserve();
      if (child) kind.release(child);
      child = kind = currentChunk = null;
      presentation.replaceChildren();
    }
    function clear() {
      generation++;
      demand?.release();
      demand = null;
      held?.release();
      held = null;
      node.removeAttribute('aria-busy');
      dropChild();
    }
    function remeasure() {
      // Даже две разные пропорции могут дать одну высоту под max-height.
      // Первый замер после записи аспекта нужен и в этом случае.
      observer.unobserve(presentation);
      observer.observe(presentation, { box: 'border-box' });
    }
    function childOpts() {
      return { ...opts, chunk: currentChunk, height: kind === viewer ? saved?.height : undefined,
        onAspectApplied: kind === image ? remeasure : undefined };
    }
    function show(chunk, complex, resolved = false) {
      dropChild();
      if (resolved && saved && (chunk.viewer || chunk.type) !== saved.representation) {
        geometry.delete(key);
        saved = null;
        reserve();
      }
      kind = complex;
      currentChunk = chunk;
      child = complex.lease();
      child.mount(presentation, childOpts());
    }
    function refresh() {
      clear();
      if (!opts) return;
      const original = opts.chunk, v = moduleViewers();
      held = visible ? v?.holdPreview?.(original.ref) : null;
      const source = held?.source ?? (v?.sourceFor ? v.sourceFor(original.source) : original.source);
      const ref = source !== original.source ? { ...original.ref, preview: source } : original.ref;
      const c = source ? { ...original, source, ref } : original;
      if (typeof c.source === 'string') v?.remember(c.source, { hint: c.mime, name: c.name, size: c.size });
      show({ ...c, cid: source }, card);
      if (!visible || !v || !source) return;
      const mine = generation;
      node.setAttribute('aria-busy', 'true');
      child.setPending(true);
      demand = v.detect(c.source);
      demand.promise.then(result => {
        if (!opts || generation !== mine || !visible) return;
        node.removeAttribute('aria-busy');
        const resolved = resolveLibChunk(c, result);
        show(resolved, resolved.type === IMAGE_TYPE ? image : resolved.type === VIEWER_CHUNK ? viewer : card, true);
      }, () => {
        if (generation !== mine) return;
        node.removeAttribute('aria-busy');
        child.setPending(false);
      });
    }
    const control = {
      mount(host, o) {
        opts = o;
        selectGeometry();
        host.append(node);
        observed.set(presentation, measure);
        observer.observe(presentation, { box: 'border-box' });
        stop = watchContent(node, () => opts?.lod ?? 2, next => { visible = next; refresh(); });
        unwatch = moduleViewers()?.watchTypes(() => {
          selectGeometry();
          refresh();
        });
        refresh();
      },
      update(o) {
        const changed = opts?.chunk.source !== o.chunk.source || opts?.chunk.ref?.version !== o.chunk.ref?.version;
        opts = o;
        selectGeometry();
        if (changed) refresh();
        else if (o.lod !== 2 && visible) { visible = false; refresh(); }
        else child?.update(childOpts());
      },
      setWidth(width) {
        if (!opts || opts.width === width) return;
        opts = { ...opts, width };
        selectGeometry();
        // IframeHost ведёт пропорцию по ширине слота и сам сообщает кадру новую геометрию.
        if (kind !== viewer) child?.update(childOpts());
      },
      setLod(lod) { if (opts && opts.lod !== lod) control.update({ ...opts, lod }); },
      unmount() {
        stop?.(); unwatch?.(); stop = unwatch = null;
        observer.unobserve(presentation);
        observed.delete(presentation);
        opts = null; key = saved = null; visible = false;
        clear();
        reserve();
        node.remove();
      },
      reset() { control.unmount(); },
    };
    return control;
  }
  return { type: CONTENT_TYPE, interactive: true, trust: 'iframe',
    estimateHeight: (chunk, width, lod) => geometry.get(geometryKey(chunk, width, lod))?.height || 72,
    lease: make, release: c => c.unmount() };
}

// заголовок спойлера служебного по захвату «код|имя» (chunks.js); зовётся при отрисовке и сменой языка
function foldTitle(cap) {
  const at = String(cap || '').indexOf('|');
  const code = at < 0 ? cap : cap.slice(0, at), name = at < 0 ? '' : cap.slice(at + 1);
  if (code === 'right') return t(feedTexts.foldRight);
  if (code === 'deny') return t(feedTexts.foldDeny);
  if (code === 'call') return name ? t(feedTexts.foldCall, { name }) : t(feedTexts.foldCallAny);
  return name || code;
}

function imageComplex(bodies) {
  function make() {
    let inner = null, opts = null, want = null;
    const loadButton = document.createElement('button');
    loadButton.textContent = t(feedTexts.loadPreview); loadButton.hidden = true;
    let retry;
    const described = ref => ref && (bodies.imageNow(ref) || bodies.imageGeometry?.(ref));
    const view = () => {
      const ch = opts.chunk, geometry = described(ch?.ref);
      return { ...opts, chunk: { ...ch, src: geometry?.url || '', ...(geometry ? { w: geometry.w, h: geometry.h } : {}) } };
    };
    const load = (manual = false) => {
      const ch = opts && opts.chunk;
      if (!ch || !ch.ref || opts.lod !== 2 || want === ch.ref) return;
      if (want) bodies.releaseImage(want);
      const ref = ch.ref;
      want = ref;
      loadButton.hidden = true;
      const loaded = bodies.image(ref, ch.mime, manual);
      const update = () => { if (inner && want === ref) inner.update(view()); };
      bodies.imageDescribed?.(ref)?.then(update, () => {});
      loaded.then(update, () => { if (inner && want === ref) loadButton.hidden = false; });
    };
    return {
      mount(host, o) {
        opts = o;
        inner = ImageChunk.lease();
        // Проявление (кроссфейд либы) — для тела, которое только что пришло. Тело уже в кэше (строка вернулась в окно,
        // лента пересобрана) — показать сразу: иначе картинка мигает на каждом перемонтировании строки.
        const ch = o && o.chunk;
        if (ch && ch.ref && bodies.imageNow(ch.ref)) inner.node.style.setProperty('--chunk-img-fade', '0s');
        else inner.node.style.removeProperty('--chunk-img-fade');
        inner.mount(host, view());
        retry = bindAction(loadButton, () => {
          if (want) bodies.releaseImage(want);
          want = null;
          load(true);
        }, () => !loadButton.hidden && !!inner);
        host.appendChild(loadButton);
        load();
      },
      update(o) {
        opts = o;
        if (inner) inner.update(view());
        load();
      },
      geometryReady() {
        const geometry = described(opts?.chunk.ref);
        return !!geometry && inner.hasAspect(geometry.w, geometry.h);
      },
      // клик по картинке — смена вида у просмотрщика либы (банк состояний по id чанка)
      toggleView() { return inner && inner.toggleView ? inner.toggleView() : false; },
      unmount() { if (want) bodies.releaseImage(want); want = null; retry?.close(); loadButton.remove(); if (inner) { ImageChunk.release(inner); inner = null; } opts = null; },
      reset() { this.unmount(); },
    };
  }
  const free = [];
  return {
    type: IMAGE_TYPE,
    render: 'img',
    lease: () => free.pop() || make(),
    release: (c) => { c.unmount(); free.push(c); },
  };
}

// Просмотрщик модуля прямо в ленте: песочница либы. Документ просмотрщика окно взяло заранее (с реестром); не успело —
// поднимаем, когда придёт.
function viewerComplex() {
  function make() {
    let inner = null, opts = null, unwatch = null, binding = null;
    const full = (o) => {
      const v = moduleViewers(), ch = o && o.chunk;
      const entry = v && ch ? v.match(ch.mime) : null;
      return { ...o, chunk: { ...ch, sourceSize: ch?.size, size: binding?.bytes || 0, previewScope: binding?.scope }, size: 0,
        clickToLoadBytes: binding?.blocked ? -1 : Infinity,
        previewSizeUnknown: binding?.blocked && !binding.bytes,
        onLoadRequest: () => binding?.load(), onTemperature: temp => binding?.temperature(temp),
        srcdoc: (v && ch && v.documentNow(ch.viewer)) || '', options: (entry && entry.view) || {}, placement: 'feed',
        stateKey: ch && ch.id, title: ch && ch.name,
        onOpen: () => { if (v && ch) v.open(ch.source, { hint: ch.mime, name: ch.name, size: ch.size }); } };
    };
    const ready = (o) => { const v = moduleViewers(), ch = o && o.chunk; return !!(v && ch && v.documentNow(ch.viewer) != null); };
    return {
      mount(host, o) {
        opts = o;
        inner = IframeHost.lease();
        const viewers = moduleViewers();
        binding = viewers.previewBinding(inner, o.chunk.source, { entry: viewers.match(o.chunk.mime) });
        inner.mount(host, full(o));
        if (!ready(o) && moduleViewers()) {
          unwatch = moduleViewers().watch(() => { if (inner && opts && ready(opts)) { unwatch(); unwatch = null; inner.update(full(opts)); } });
          moduleViewers().requestDocument(o.chunk.viewer);
        }
      },
      update(o) { opts = o; if (inner) inner.update(full(o)); },
      unmount() { if (unwatch) { unwatch(); unwatch = null; } binding?.close(); binding = null; if (inner) { IframeHost.release(inner); inner = null; } opts = null; },
      reset() { this.unmount(); },
    };
  }
  const free = [];
  return { type: VIEWER_CHUNK, interactive: true, trust: 'iframe', lease: () => free.pop() || make(), release: (c) => { c.unmount(); free.push(c); } };
}

// Карточка вложения с просмотрщиком модуля: «Открыть» — вкладка справа, «Скачать» — тело из зеркала файлом.
function cardComplex(bodies) {
  function make() {
    const node = document.createElement('div');
    node.className = 'fv-card';
    const name = document.createElement('div'); name.className = 'fv-card__name';
    const meta = document.createElement('div'); meta.className = 'fv-card__meta';
    const row = document.createElement('div'); row.className = 'fv-card__row';
    const open = document.createElement('button'); open.type = 'button'; open.className = 'ctrl-btn fv-card__open';
    const down = document.createElement('button'); down.type = 'button'; down.className = 'ctrl-btn fv-card__down';
    row.append(open, down); node.append(name, meta, row);
    let ch = null, pending = false;
    let openAction, download;
    function openViewer(e) {
      e.stopPropagation?.();
      if (ch) moduleViewers()?.open(ch.cid, { hint: ch.mime, name: ch.name, size: ch.size });
    }
    function save(e) {
      e.stopPropagation?.();
      if (ch && ch.ref) bodies.download(ch.ref, ch.name, ch.mime).catch((err) => console.warn('[лента] тело не пришло:', err && err.message));
    }
    const paint = () => {
      bindInputTarget(node, ch?.cid);
      name.textContent = ch ? ch.name : '';
      meta.textContent = ch ? [ch.mime, ch.size != null ? format.bytes(ch.size) : null,
        pending ? t(feedTexts.viewerPreparing) : null].filter(Boolean).join(' · ') : '';
      open.textContent = t(feedTexts.viewerOpen); down.textContent = t(feedTexts.viewerDownload);
    };
    return {
      node,
      mount(host, o) {
        ch = o && o.chunk;
        paint();
        openAction = bindAction(open, openViewer, () => !!ch && !pending);
        download = bindAction(down, save, () => !!ch?.ref && !pending);
        host.appendChild(node);
      },
      update(o) { ch = o && o.chunk; paint(); },
      setPending(value) { pending = value; paint(); },
      unmount() {
        openAction?.close();
        download?.close();
        node.remove();
        ch = null;
        pending = false;
      },
      reset() { this.unmount(); },
    };
  }
  const free = [];
  return { type: VIEWER_CARD, interactive: true, lease: () => free.pop() || make(), release: (c) => { c.unmount(); free.push(c); } };
}
