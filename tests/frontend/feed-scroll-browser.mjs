// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { TreeView } from '../../modules/gui/frontend/vendor/controls/l4/tree.js';
import { SyntaxView } from '../../modules/gui/frontend/vendor/controls/l4/syntax_view.js';
import { Feed } from '../../modules/gui/frontend/vendor/controls/l4/feed.js';
import { EditorRow, MessageRow } from '../../modules/gui/frontend/vendor/controls/l4/message.js';
import { ChunkRegistry } from '../../modules/gui/frontend/vendor/controls/l4/chunk_host.js';
import { Brakes } from '../../modules/gui/frontend/vendor/controls/l1/brakes.js';
import { Ticker } from '../../modules/gui/frontend/vendor/controls/l1/ticker.js';
// Один и тот же документ во всех опытах, включая возврат поля из пула.
// Динамический импорт оставляет исходную версию без зависимости от порта.
const mode = new URLSearchParams(location.search).get('input');
let router;
if (mode === 'gui' || mode === 'silent') {
  const {createInputRouter} = await import('../../modules/gui/frontend/src/core/input-router.js');
  const {setInputPort} = await import('../../modules/gui/frontend/vendor/controls/l1/input.js');
  router = createInputRouter(window);
  setInputPort(document, router.port);
  if (mode === 'silent') {
    const source = router.connect();
    source.keyboard(1).bind(source.pointer(1));
  }
}
const host = document.querySelector('#host');
let feed;
let pointer, captureError, imeRow;
const originalCapture = Element.prototype.setPointerCapture;
Element.prototype.setPointerCapture = function(id) {
  try { return originalCapture.call(this,id); }
  catch (error) { captureError = String(error); throw error; }
};
for (const name of ['pointerdown','pointermove','pointerup','gotpointercapture','lostpointercapture']) {
  document.addEventListener(name, e => {pointer = [name,e.clientY,e.buttons,e.target.className,feed?._sb.thumb.hasPointerCapture(e.pointerId)]}, true);
}
const level = Object.getOwnPropertyDescriptor(Brakes, 'level');
const previews = new Map(), decoded = new Set();
const frame = () => new Promise(requestAnimationFrame);
async function settle(n = 4) { Ticker.request(); for (let i = 0; i < n; i++) await frame(); }
ChunkRegistry.register('probe-content', {lease() {
  let node, id;
  return {
    mount(host, { chunk }) {
      id = chunk.id;
      node = document.createElement('div');
      node.style.cssText = 'width:100%;background:#433;min-width:20px';
      node.style.height = (decoded.has(id) ? chunk.height : chunk.placeholder) + 'px';
      node.textContent = id;
      host.append(node); previews.set(id, {node, height: chunk.height});
    },
    update() {},
    unmount() { previews.delete(id); node.remove(); }
  };
}, release(c) { c.unmount(); }});
function mount(n, heightAt) {
  feed?.destroy();
  previews.clear(); decoded.clear();
  const list = Array.from({length:n}, (_, i) => {
    const [placeholder,height] = heightAt(i);
    return {id: 'm'+i, author:'agent', chars:0, chunks:[{type:'probe-content', id:'p'+i, placeholder, height}]};
  });
  feed = new Feed({host, ownSide:'left', selfId:'agent'});
  feed.setMessages(list);
  feed.setInsets({bottom:36});
  return feed.reel;
}
function rowY(i) {
  const n = feed.reel.mounted.get(i)?.node;
  return n ? Math.round((n.getBoundingClientRect().top - host.getBoundingClientRect().top)*100)/100 : null;
}
function sample() {
  const r = feed.reel, thumb = feed.scrollbarRect()?.thumb;
  return { rank:r.rankAt?.(r.winY), rankSpan:r.scrollMetrics?.(false).viewport, count:r.count, trackH:feed.scrollbarRect()?.track.height, trackTop:feed.scrollbarRect()?.track.top, first:r.first, last:r.last, anchor:r.anchor, row20Y:rowY(20), within:Math.round(r.winY-(r.offsets[r.anchor-r.first] || 0)),
    winH:Math.round(r.winH), vh:r._vh, f:+r.fraction().toFixed(5), exact:r.isExact(), measured:r.hknown, worldY:r.isExact() ? Math.round(r._pxAbove()+r.winY) : null,
    pointer, captureError, requested:feed._sb.thumb.hasAttribute('data-drag'), thumbY:thumb?.top, thumbH:thumb?.height, stick:r.stick };
}
async function teleport(r, idx, align) {
  r.teleportTo(idx, align);
  await settle();
}
let actionsView, deletions;
function rowActionInfo(id) {
  const view = actionsView.feed;
  const row = view.reel.mounted.get(view.rowOfId(id))?.node;
  if (!row) return null;
  const coordinates = el => {
    const rect = el.getBoundingClientRect();
    const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
    return { top: rect.top, bottom: rect.bottom, x, y,
      hit: document.elementFromPoint(x, y) === el };
  };
  const hostRect = view.node.getBoundingClientRect();
  const bubble = row.querySelector('.ctrl-msg__bubble');
  const confirm = row.querySelector('.ctrl-msg__confirm');
  return {
    bubble: coordinates(bubble),
    viewport: { top: hostRect.top + view.insets.top, bottom: hostRect.bottom - view.insets.bottom },
    bars: Array.from(row.querySelectorAll('.ctrl-msg__ops')).filter(el => el.getClientRects().length > 0).map(el => ({
      edge: el.dataset.edge,
      opacity: Number(getComputedStyle(el).opacity),
      actions: Array.from(el.querySelectorAll('button'), b => ({
        id: b.dataset.action, disabled: b.disabled, ...coordinates(b),
      })),
    })),
    confirmed: deletions.slice(),
    editing: !!actionsView.el.querySelector('.ctrl-msg--edit'),
    confirmation: confirm ? {edge: confirm.dataset.edge, yes: coordinates(confirm.querySelector('[data-yes]'))} : null,
  };
}
let touchView, taps, holds;
globalThis.feedProbe = {
  router,
  async startMessageActions() {
    feed?.destroy();
    feed = null;
    const {createFeedView} = await import('../../modules/gui/frontend/src/views/feed/feed-view.js');
    const {THINK_OPEN, THINK_CLOSE} = await import('../../modules/gui/frontend/src/views/feed/chunks.js');
    const {installChunkTypes} = await import('../../modules/gui/frontend/src/views/feed/chunk-types.js');
    const {defineLanguages} = await import('../../modules/gui/frontend/src/lang/index.js');
    installChunkTypes({});
    defineLanguages();
    const msg = (id, author, text, attachments = []) => ({id, author, nature: 'agent', name: author,
      chunks: [{type: 'text', id: id + '-text', text}, ...attachments], editable: true, deletable: true,
      meta: {edit: {count: attachments.length + 1}} });
    const data = [
      msg('operator', 'gui', '**Operator message**'),
      msg('agent', 'agent', THINK_OPEN + 'Reasoning' + THINK_CLOSE,
        [{type: 'text', id: 'answer', text: 'Agent answer'},
          {type: 'probe-content', id: 'attachment', name: 'image.png', placeholder: 24, height: 24}]),
      msg('long', 'agent', 'Long message',
        [{type: 'probe-content', id: 'long-preview', name: 'report.txt', placeholder: 2400, height: 2400}]),
      msg('after', 'gui', 'After long message'),
    ];
    const model = {
      ready: true,
      attach(sink) { this.sink = sink; sink.reset(data); return () => { this.sink = null; }; },
      beginDelete(id) { return () => { this.sink?.setPending(id, false); return true; }; },
    };
    const models = {acquire: () => model, release() {}, who: () => ({nature: 'agent', name: 'Test'}),
      watchActivity: () => () => {}, phaseOf: () => null, failureOf: () => null};
    deletions = [];
    actionsView = createFeedView(models, {
      edit: async () => ({status: 'done'}),
      remove: async (target, {message}) => {
        deletions.push([target, message]);
        return {status: 'refused', reason: 'forbidden'};
      },
    });
    host.appendChild(actionsView.el);
    actionsView.bind('agent');
    actionsView.onShow('message-actions', {lod: 2});
    await settle(7);
    await teleport(actionsView.feed.reel, 0, 'start');
  },
  rowActionInfo,
  actionRow(id) {
    const f = actionsView.feed;
    return f.reel.mounted.get(f.rowOfId(id));
  },
  async actionViewportSizes() {
    const f = actionsView.feed;
    const row = f.rowOfId('agent');
    await teleport(f.reel, row, 'start');
    const {height} = f.reel.mounted.get(row).bubble.getBoundingClientRect();
    const hostHeight = f.node.clientHeight;
    const insets = f.insets;
    const result = [];
    for (const available of [Math.ceil(height * 1.4), height, height - 1]) {
      f.setInsets({top: 0, bottom: hostHeight - available});
      await settle();
      await teleport(f.reel, row, 'start');
      result.push(rowActionInfo('agent').bars.map(b => b.edge));
    }
    f.setInsets({top: 0, bottom: hostHeight - height});
    await settle();
    await teleport(f.reel, row, 'start');
    f.reel.scrollBy(16);
    await settle();
    const clipped = rowActionInfo('agent');
    f.setInsets(insets);
    return {result, clipped: clipped.bubble.top < clipped.viewport.top,
      clippedBars: clipped.bars.map(b => b.edge)};
  },
  async scrollIntoLongMessage() {
    const f = actionsView.feed;
    f.setInsets({top: 30, bottom: 40});
    await teleport(f.reel, f.rowOfId('long'), 'start');
    f.reel.scrollBy(380);
    await settle();
  },
  async updateMessageActions() {
    const f = actionsView.feed;
    const resident = previews.get('long-preview').node;
    f.update({actionsFor: () => [{id: 'custom', icon: '+', label: 'Custom', run() {}}]});
    await settle();
    return {sameViewer: resident === previews.get('long-preview').node, info: rowActionInfo('long')};
  },
  endMessageActions() {
    actionsView?.destroy();
    actionsView = null;
  },
  async touchCase(kind) {
    touchView?.destroy();
    touchView = null;
    feed?.destroy();
    feed = null;
    taps = holds = 0;
    if (kind === 'tree') {
      const items = Array.from({length: 160}, (_, i) =>
        ({id: String(i), kind: 'file', level: 0, data: {label: 'Item ' + i}}));
      touchView = new TreeView({host, items, onTap: () => taps++});
    } else if (kind === 'editor') {
      touchView = new SyntaxView({host, text: Array.from({length: 160}, (_, i) => 'line ' + i).join('\n')});
      touchView.node.style.height = '100%';
    } else {
      mount(160, () => [44, 44]);
      if (kind === 'palette') {
        feed.update({draggable: true, dragLayer: document.body, onDragStart(info) {
          holds++;
          feed.endDrag(info.node);
        }});
      }
      await teleport(feed.reel, 0, 'start');
    }
    await settle(10);
  },
  touchPosition() {
    return { position: touchView ? touchView.virt.visualY : feed.reel.fraction(),
      scrolling: (touchView || feed).touch.scrolling,
      taps, holds, focused: !!touchView?.ta && document.activeElement === touchView.ta };
  },
  async coastAfter(position) {
    // Ждём фактического сдвига от инерции. До обработки следующего
    // нажатия контролом фиксируем, была ли ещё инерция в этот момент.
    for (let i = 0; i < 10 && this.touchPosition().position === position; i++) await frame();
    this.braking = false;
    window.addEventListener('pointerdown', () => { this.braking = this.touchPosition().scrolling; },
      {capture: true, once: true});
    return this.touchPosition();
  },
  async readingCase() {
    const reel = mount(140, i => i === 137 ? [3200, 3200] : [50, 50]);
    reel.scrollToEnd();
    await settle(12);
    reel.scrollBy(-1100);
    await settle();
    const before = rowY(137);
    const resident = previews.get('p137');
    feed.opts.group = m => m.temporary ? {key: m.id} : null;
    feed.insertAt(140, {id:'pending', temporary:true, chunks:[]});
    const stayedMounted = previews.get('p137') === resident;
    const positions = [];
    for (let i = 0; i < 10; i++) { await frame(); positions.push(rowY(137)); }
    feed.removeAt(140, 1);
    feed.reconcileMessages(feed.msgs.slice());
    await settle();
    positions.push(rowY(137));
    return {before, positions, stayedMounted, following:reel.stick};
  },
  async reflowCase() {
    const { installChunkTypes } = await import("../../modules/gui/frontend/src/views/feed/chunk-types.js");
    installChunkTypes({});
    const r = mount(20, () => [40, 40]);
    const paragraphs = Array.from({length: 80}, (_, k) => 'Paragraph ' + k + '. ' +
      'A sentence which wraps more often in a narrow graph node. '.repeat(2)).join('\n\n');
    const message = feed.msgs[12];
    message.chunks.push({type: 'text', id: 'book', text: paragraphs});
    feed.changed(message.id);
    await teleport(r, 12, 'start');
    r.scrollBy(900);
    await settle(10);
    const row = r.mounted.get(12).node;
    const visible = Array.from(row.querySelectorAll('.md-p')).find(p =>
      p.getBoundingClientRect().bottom > host.getBoundingClientRect().top + 8);
    const rect = () => visible.getBoundingClientRect().top - host.getBoundingClientRect().top;
    const before = rect();
    previews.get('p12').node.style.height = '300px';
    await settle(5);
    const growth = rect();
    host.style.width = '380px';
    await settle(8);
    const narrow = rect();
    host.style.width = '';
    await settle(8);
    return {before, growth, narrow, restored: rect(), point: r.captureView().point};
  },
  async streamReadingCase() {
    feed?.destroy();
    feed = null;
    const {createFeedView} = await import('../../modules/gui/frontend/src/views/feed/feed-view.js');
    const {THINK_OPEN, THINK_CLOSE} = await import('../../modules/gui/frontend/src/views/feed/chunks.js');
    const {defineLanguages} = await import('../../modules/gui/frontend/src/lang/index.js');
    defineLanguages();
    const paragraphs = Array.from({length: 58}, (_, i) =>
      'Paragraph ' + i + '. ' + 'Some thoughts while working on a message. '.repeat(3)).join('\n\n');
    const history = Array.from({length: 140}, (_, i) => ({
      id: 'thought' + i, author: 'agent', chars: paragraphs.length,
      chunks: [{type: 'text', id: 'reason' + i, text: THINK_OPEN + paragraphs + THINK_CLOSE}],
    }));
    const sinks = new Set(), listeners = new Set();
    let phase = null;
    const model = {ready: true, attach(sink) {
      sinks.add(sink); sink.reset(history); return () => sinks.delete(sink);
    }};
    const models = {acquire: () => model, release() {}, who: () => ({nature: 'agent', name: 'Test'}),
      watchActivity(id, fn) { listeners.add(fn); return () => listeners.delete(fn); },
      phaseOf: () => phase, failureOf: () => null};
    const reader = createFeedView(models), follower = createFeedView(models);
    const panel = document.createElement('div');
    panel.style.cssText = 'position:absolute;left:540px;top:0;width:320px;height:340px';
    host.append(reader.el, panel); panel.append(follower.el);
    try {
      for (const [view, key] of [[reader, 'node'], [follower, 'panel']]) {
        view.bind('agent'); view.onShow(key, {lod: 2});
      }
      const r = reader.feed.reel;
      await settle(14);
      const row = r.mounted.get(137).node;
      row.querySelector('.md-fold__sum').click();
      await settle(5);
      r.scrollToEnd();
      await settle(8);
      r.scrollBy(-1100);
      await settle(8);
      const top = reader.feed.node.getBoundingClientRect().top;
      const paragraph = [...row.querySelectorAll('.md-fold__body .md-p')].find(p =>
        p.getBoundingClientRect().top > top + 2);
      const base = paragraph.getBoundingClientRect().top;
      let maxDrift = 0, following = true;
      const checkFrame = () => {
        if (!paragraph.isConnected || r.stick) throw Error('reading anchor lost');
        maxDrift = Math.max(maxDrift, Math.abs(paragraph.getBoundingClientRect().top - base));
        following &&= follower.feed.reel.stick;
      };
      phase = {phase: 'receiving'};
      listeners.forEach(fn => fn());
      const until = performance.now() + 1750;
      do { await frame(); checkFrame(); } while (performance.now() < until);
      const indicator = reader.feed.msgs.some(m => m.meta?.group?.[0] === 'writing');
      const reply = {id: 'reply', author: 'agent', chars: 0, chunks: [{id: 'reply-text', type: 'text', text: ''}]};
      sinks.forEach(s => s.append([reply]));
      for (let i = 0; i < 30; i++) {
        const delta = ' The agent continues writing.';
        reply.chunks[0].text += delta; reply.chars += delta.length;
        sinks.forEach(s => s.tail(reply.id, delta));
        await frame(); checkFrame();
      }
      return {indicator, maxDrift, following};
    } finally { reader.destroy(); follower.destroy(); panel.remove(); }
  },
  async boundariesCase() {
    const sizes = [1, 31, 32, 33, 99, 100, 101, 2400], result = [];
    for (const n of sizes) {
      const r = mount(n, () => [2400, 2400]);
      await settle(8);
      const thumb = feed.scrollbarRect();
      if (!thumb) throw Error('missing scrollbar ' + n + ' ' + JSON.stringify(feed.debugScroll()));
      result.push({n, mounted: r.mounted.size, known: r.hknown, exact: r.isExact(),
        ratio: thumb.thumb.height / thumb.track.height, expected: r.visibleHeight / r.pxTotal()});
    }
    const r = mount(140, i => [42 + (i % 7) * 9, 42 + (i % 7) * 9]);
    await teleport(r, 69, 'start');
    r.scrollBy(18); await settle(8);
    const anchor = r.mounted.get(69).node, top = anchor.getBoundingClientRect().top;
    let seed = 5381, drift = 0;
    for (let k = 0; k < 60; k++) {
      seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
      const i = seed % feed.msgs.length;
      if (seed % 3) feed.insertAt(i, {id: 'extra' + k, author: 'agent', chunks: []});
      else if (feed.msgs[i].id !== 'm69') feed.removeAt(i);
      await frame();
      if (!anchor.isConnected || r.stick) throw Error('anchor lost in mixed packet sequence');
      drift = Math.max(drift, Math.abs(anchor.getBoundingClientRect().top - top));
    }
    return {result, drift};
  },
  async modelCases() {
    const r = mount(100, i => i === 20 ? [820,820] : [24,24]);
    await teleport(r,20,'start');
    r.scrollBy(240); await settle();
    const before = sample(), f = r.fraction();
    r.scrollToFraction(f); await settle();
    const after = sample();
    Object.defineProperty(Brakes, 'level', {get:()=>1});
    try {
      r.scrollToEnd(); await settle(12);
      const tail = sample(), lastBottom = r.mounted.get(99).node.getBoundingClientRect().bottom-host.getBoundingClientRect().top;
      return {before, after, tail, lastBottom};
    } finally { Object.defineProperty(Brakes, 'level', level) }
  },
  async startDrag(warm) {
    const r = mount(100, i => i === 20 ? [820,820] : i === 23 || i === 40 ? [31,580] : [20 + (i%5)*7, 20+(i%5)*7]);
    if (warm) {
      // Пройти окно за окном через все строки. Используем телепорт только для подготовки.
      for (let i = 0; i < r.count; i += 3) await teleport(r,i,'start');
    }
    await teleport(r,20,'start');
    r.scrollBy(245); await settle(35);
    const thumb = feed.scrollbarRect().thumb;
    return {x:Math.round(thumb.left+thumb.width/2), y:Math.round(thumb.top+thumb.height/2), ...sample()};
  },
  async read() { await settle(); return sample(); },
  async structureCases() {
    let r = mount(2, () => [26, 26]);
    await settle(12);
    const shortFits = r.isExact() && !feed.scrollbarRect() && !r.pxRange();
    r = mount(64, i => i === 20 ? [820, 820] : [24, 24]);
    r.scrollToPixel(20 * 40); await settle(12);
    r.scrollBy(180); await settle();
    const before = feed.captureView();
    const tailProbe = Array.from({length:80}, (_, i)=>({
      id:'new-'+i, author:'agent', chars:0,
      chunks:[{type:'probe-content', id:'extra-'+i, placeholder:24, height:24}],
    }));
    // 64 -> 144: растёт буфер дерева высот, а измеренный якорь остаётся.
    feed.append(tailProbe); await settle();
    feed.removeAt(0, 9); await settle();
    const after = feed.captureView();
    return {shortFits,beforeId:before.ids[0],beforeY:before.anchorY,afterId:after.ids[0],afterY:after.anchorY};
  },
  async graphCase() {
    feed.destroy(); feed = null;
    const { testFeedFrustum } = await import('./feed-frustum-browser.mjs');
    return testFeedFrustum(host, router);
  },
  waitingBounds() {
    feed?.destroy(); feed = null;
    const narrow = document.createElement('div');
    narrow.className = 'ctrl-feed';
    narrow.dataset.narrow = '';
    host.append(narrow);
    const checks = [];
    try {
      for (const side of ['start', 'end']) {
        const row = MessageRow.lease();
        try {
          row.mount(narrow, { side, own: true, caption: '19:44',
            msg: { id: 'wait', author: 'agent', chunks: [], waitLabel: 'ждёт ответа' } });
          const ring = narrow.querySelector('.ctrl-spin__ring');
          ring.style.animation = 'none';
          for (const lod of [2, 1]) {
            narrow.dataset.lod = String(lod);
            row.setLod(lod);
            for (const width of [336, 120, 90, 64]) {
              narrow.style.width = width + 'px';
              const {left, right} = narrow.getBoundingClientRect();
              const bubble = row.bubble.getBoundingClientRect(), size = ring.getBoundingClientRect();
              checks.push({ side, lod, width, bubble: [bubble.left - left, right - bubble.right],
                ring: [size.left - left, right - size.right, size.width] });
            }
          }
        } finally { MessageRow.release(row); }
      }
    } finally { narrow.remove(); }
    return checks;
  },
  editorSelections() {
    const rows = [EditorRow.lease(), EditorRow.lease()];
    try {
      for (const [i, row] of rows.entries()) {
        row.mount(host, { msg: { id: 'editor-' + i, chunks: [{ type: 'text', text: '**milk**' }] }, rich: !i });
      }
      const selected = rows.map(({ composer: c }, i) => {
        c.setSelection(0, i ? 2 : 4);
        const selection = window.getSelection();
        return [selection.toString(), selection.rangeCount, document.activeElement === c.body];
      });
      return { selected, text: rows.map(r => r.composer.body.textContent) };
    } finally { for (const row of rows) EditorRow.release(row); }
  },
  startComposition() {
    const row = EditorRow.lease(), commits = [], events = [];
    row.mount(host, {msg: {id: 'ime', chunks: [{type: 'text', text: 'milk'}]}, rich: true,
      onCommit(id, chunks) { commits.push([id, chunks.map(c => c.text).join('')]); }});
    const {body} = row.composer;
    const record = e => events.push(e.type);
    for (const type of ['compositionstart', 'compositionend']) body.addEventListener(type, record);
    imeRow = {row, commits, events, record};
    row.composer.setSelection(4, 0);
  },
  compositionState() {
    const {row, commits, events} = imeRow;
    return {commits, events, focused: document.activeElement === row.composer.body, rich: row.composer.rich};
  },
  endComposition() {
    const {row, record} = imeRow;
    for (const type of ['compositionstart', 'compositionend']) row.composer.body.removeEventListener(type, record);
    EditorRow.release(row);
    imeRow = null;
  },
  async editorClipboard() {
    const msg = { id: 'edited', chunks: [{type: 'text', text: '**bold** and *italic*'}] };
    const row = EditorRow.lease();
    try {
      row.mount(host, { msg, rich: true });
      const rich = row.composer;
      const formatting = rich.body.querySelector('b')?.textContent === 'bold' &&
        rich.body.querySelector('i')?.textContent === 'italic';
      rich.setSelection(0, 4);
      const items = rich._menuItems().filter(item => !item.disabled).map(item => item.id);
      await rich._menuPick('copy');
      const copied = await navigator.clipboard.readText();
      await rich._menuPick('cut');
      const cut = !rich.body.textContent.includes('bold');
      await navigator.clipboard.writeText('pasted');
      await rich._menuPick('paste');
      const pasted = rich.body.textContent.includes('pasted');
      return { formatting, items, copied, cut, pasted };
    } finally { EditorRow.release(row); }
  },
  editorPlain() {
    const row = EditorRow.lease();
    const text = '**bold** and *italic*';
    try {
      row.mount(host, { msg: { id: 'plain', chunks: [{type: 'text', text}] }, rich: false });
      const c = row.composer;
      return { literal: c.body.textContent === text && !c.body.querySelector('b, i'),
        roundtrip: c.getChunks()[0].text === text, menu: c._menuItems().map(item => item.id) };
    } finally { EditorRow.release(row); }
  },
  async prepareWheel() {
    await teleport(feed.reel,20,'start');
    const r=host.getBoundingClientRect();
    return { x:r.left+100, y:r.top+100, ...sample() };
  },
  async resolvePreview() {
    for (const id of ['p23', 'p40']) {
      decoded.add(id);
      const p = previews.get(id);
      if (p) p.node.style.height = p.height+'px';
    }
    await settle();
  }
};
