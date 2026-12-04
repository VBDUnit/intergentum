// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { TreeView } from '../../modules/gui/frontend/vendor/controls/l4/tree.js';
import { SyntaxView } from '../../modules/gui/frontend/vendor/controls/l4/syntax_view.js';
import { Feed } from '../../modules/gui/frontend/vendor/controls/l4/feed.js';
import { EditorRow, MessageRow } from '../../modules/gui/frontend/vendor/controls/l4/message.js';
import { ChunkRegistry } from '../../modules/gui/frontend/vendor/controls/l4/chunk_host.js';
import { Brakes } from '../../modules/gui/frontend/vendor/controls/l1/brakes.js';
import { Ticker } from '../../modules/gui/frontend/vendor/controls/l1/ticker.js';
const host = document.querySelector('#host');
let feed;
let pointer, captureError;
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
  return { first:r.first, last:r.last, anchor:r.anchor, row20Y:rowY(20), within:Math.round(r.winY-(r.offsets[r.anchor-r.first] || 0)),
    winH:Math.round(r.winH), vh:r._vh, f:+r.fraction().toFixed(5), exact:r.isExact(), measured:r.hknown, worldY:r.isExact() ? Math.round(r._pxAbove()+r.winY) : null,
    pointer, captureError, requested:feed._sb.thumb.hasAttribute('data-drag'), thumbY:thumb?.top, thumbH:thumb?.height, stick:r.stick };
}
async function teleport(r, idx, align) {
  r.teleportTo(idx, align);
  await settle();
}
let touchView, taps, holds;
globalThis.feedProbe = {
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
      taps, holds, focused: !!touchView?.ta && document.activeElement === touchView.ta };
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
      r.scrollToEnd(); await settle();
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
    return testFeedFrustum(host);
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
