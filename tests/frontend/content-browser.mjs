// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Настоящий DOM, Ticker, комплексы ленты, песочница и страница micro3d. Без сторонних библиотек.
import { installChunkTypes } from '../../modules/gui/frontend/src/views/feed/chunk-types.js';
import { ChunkRegistry } from '../../modules/gui/frontend/vendor/controls/l4/chunk_host.js';
import { IframeHost } from '../../modules/gui/frontend/vendor/controls/l4/iframe_host.js';
import { Feed } from '../../modules/gui/frontend/vendor/controls/l4/feed.js';
import { Ticker } from '../../modules/gui/frontend/vendor/controls/l1/ticker.js';
import { HeavyCaps } from '../../modules/gui/frontend/vendor/controls/l1/heavy.js';
import { createContentDemand } from '../../modules/gui/frontend/src/viewers/content-demand.js';
import { createModuleViewers, normalizeType, setModuleViewers } from '../../modules/gui/frontend/src/viewers/module-viewers.js';
import { defineViewerKind } from '../../modules/gui/frontend/src/viewers/viewer-kind.js';
import { defineFileKind } from '../../modules/gui/frontend/src/panel/file-kind.js';
import { moduleView } from '../../modules/gui/frontend/src/files/views/module-view.js';
import { T } from '../../modules/gui/frontend/src/stream/codec078/format.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import { decodeBlock } from '../../modules/gui/frontend/src/stream/codec078/reader.js';
import { fromDict, toDict } from '../../modules/gui/frontend/src/stream/command/codec.js';

const results = [];
let imagePreview = null, imageReleases = 0;
function check(condition, name) { if (!condition) throw Error(name); results.push(name); }
const frames = async () => { for (let n = 0; n < 3; n++) await new Promise(requestAnimationFrame); };
async function until(test) {
  const end = performance.now() + 10000;
  while (!test()) { if (performance.now() > end) throw Error('browser stand deadline'); await frames(); }
}

async function fileTextFallback() {
  let kind;
  const requests = [];
  const cap = 32 * 1024;
  const entries = [
    { name: 'render.raw', size: 2954424, treeSize: 80 },
    { name: 'unknown.data', size: cap + 1 },
    { name: 'small.data', size: cap },
    { name: 'growing.data', size: 80, textSize: cap + 1 },
    { name: 'large.png', size: 2954424, hint: 'image/png' },
    { name: 'large.md', size: cap + 1, hint: 'text/markdown' },
  ];
  const commands = { async send(name, args) {
    requests.push([name, args.id]);
    const entry = entries[args.id];
    if (name === 'fs_read') return { status: 'done', value: { size: entry.size, hint: entry.hint, bytes: new Uint8Array(8) } };
    if (name === 'view_file_open') return {status:'done', value:{source:'file_preview', type:entry.hint, size:entry.size}};
    if (name === 'view_file_close') return {status:'done'};
    throw Error('Unexpected command ' + name);
  } };
  const files = {
    live: true,
    entry(id) {
      const entry = entries[id];
      return entry && {kind:'f', name:entry.name, size:entry.treeSize ?? entry.size, mtime:0};
    },
    watch() { return () => {}; },
    async readText(id, limit) {
      requests.push(['text', id, limit]);
      const entry = entries[id];
      return { status: 'done', value: { text: 'preview', size: entry.textSize ?? entry.size, encoding:'iso8859-1',
        newline:'lf', mtime:0, expect:'stamp' } };
    },
  };
  setModuleViewers({
    match: type => type === 'image/png' ? {viewer:'fixture.image'} : null,
    mount() { return {destroy() {}}; },
  });
  defineFileKind({ defineKind(_name, value) { kind = value; } }, {files, commands});
  try {
    for (const [id, expected] of ['download', 'download', 'text', 'download', 'module', 'md'].entries()) {
      const pane = kind.create(id);
      document.body.append(pane.el);
      try {
        pane.onShow();
        await until(() => !!pane.debug.view);
        check(pane.debug.view === expected, `file tree selects ${expected} for ${entries[id].name}`);
      } finally {
        pane.destroy();
        pane.el.remove();
      }
    }
    const textReads = requests.filter(([name, id]) => name === 'text' && id !== 5);
    check(JSON.stringify(textReads) === JSON.stringify([['text', 2, cap], ['text', 3, cap]]),
      'only small eligible files issue a bounded automatic text read');
    check(requests.some(([name, id]) => name === 'view_file_open' && id === 4),
      'a matched viewer opens a file larger than the automatic text limit');
  } finally {
    setModuleViewers(null);
  }
}

async function lifecycle() {
  const pending = [], notices = new Set(); let calls = 0, cancellations = 0;
  const demand = createContentDemand({ send(name) {
    if (name === 'content_cancel') { cancellations++; return Promise.resolve({ status: 'done' }); }
    calls++;
    return new Promise(resolve => pending.push(() => resolve({ status: 'done', value: { revision: 0, type: 'text/x-probe' } })));
  } }, event => { for (const listener of notices) listener(event); });
  setModuleViewers({ detect: source => demand.acquire(source), remember() {}, match: () => null,
    watchTypes(fn) { notices.add(fn); return () => notices.delete(fn); } });
  installChunkTypes({
    download: async () => {},
    imageNow: () => imagePreview,
    image: async () => imagePreview,
    releaseImage: () => { imageReleases++; },
  });
  const clip = document.createElement('div');
  clip.style.cssText = 'position:absolute;left:0;top:40px;width:400px;height:120px;overflow:hidden';
  const host = document.createElement('div'); host.style.height = '100px'; clip.append(host); document.body.append(clip);
  const complex = ChunkRegistry.get('intergentum-content'), ctrl = complex.lease();
  let opts = { lod: 0, chunk: { type: 'intergentum-content', id: 'a', source: 'a', mime: null, size: 100, name: 'a.stl' } };
  ctrl.mount(host, opts); await frames();
  check(calls === 0, 'mounted low LOD does not recognize');
  opts = { ...opts, lod: 2 }; ctrl.update(opts); Ticker.request(); await until(() => calls === 1);
  clip.style.left = '20000px'; Ticker.request(); await frames();
  check(cancellations === 1, 'leaving the engine viewport releases demand');
  pending.shift()(); await frames();
  check(!host.querySelector('iframe'), 'late result does not create a hidden iframe');
  clip.style.left = '0'; opts = { ...opts, chunk: { ...opts.chunk, id: 'b', source: 'b', name: 'b.stl' } };
  ctrl.update(opts); Ticker.request(); await until(() => calls === 2); pending.shift()(); await frames();
  check(host.textContent.includes('text/x-probe'), 'reused slot applies the new source');
  clip.style.left = '20000px'; Ticker.request(); await frames(); clip.style.left = '0'; Ticker.request(); await frames();
  check(calls === 2, 'returning to view uses cached type');
  clip.style.display = 'none'; Ticker.request(); await frames();
  check(demand.counts().active === 0 && demand.counts().queued === 0, 'closed fold has no pending work');
  complex.release(ctrl); clip.remove(); check(notices.size === 0, 'unmount removes subscriptions');
  setModuleViewers(null);
}

async function reconcileFeedPreviews() {
  const host = document.createElement('div');
  host.style.cssText = 'position:fixed;top:0;left:0;width:400px;height:700px';
  document.body.append(host);
  const entry = { viewer: 'archive', inline: true };
  const doc = '<script>viewer.setAspectRatio(6)</script>';
  setModuleViewers({
    remember() {}, match: () => entry, documentNow: () => doc,
    detect: () => ({ promise: Promise.resolve({ type: 'model/stl' }), release() {} }),
    watchTypes: () => () => {}, watch: () => () => {},
    libChunk: o => ({ type: 'intergentum-viewer', id: o.key, viewer: 'archive', source: o.source, name: o.name }),
    previewBinding: () => ({ close() {}, temperature() {}, load() {} }),
  });
  const feed = new Feed({ host });
  const preview = id => ({ type: 'intergentum-content', id, name: id, source: id, ref: { cid: id } });
  const msg = (id, chunks) => ({ id, author: 'agent', name: 'agent', nature: 'agent', chunks });
  const frame = name => [...host.querySelectorAll('iframe')].find(el => el.title === name);
  try {
    feed.setMessages([msg('row', [preview('keep'), preview('remove')])]);
    await until(() => frame('keep') && frame('remove'));
    const retained = frame('keep'), removed = frame('remove'), window = retained.contentWindow;
    await frames();
    let loads = 0;
    retained.addEventListener('load', () => loads++);
    feed.reconcileMessages([msg('inserted', [{ type: 'text', id: 'notice', text: 'New older message' }]),
      msg('row', [preview('replace'), preview('keep')])]);
    await until(() => frame('replace'));
    await frames();
    check(frame('keep') === retained && retained.contentWindow === window && loads === 0,
      'archive feed reconciliation keeps the iframe and its document when adjacent content is edited');
    check(!removed.isConnected && host.textContent.includes('New older message'),
      'archive feed reconciliation applies row inserts and individual attachment removals');
  } finally { feed.destroy(); setModuleViewers(null); host.remove(); }
}

async function previewGeometry() {
  const clip = document.createElement('div');
  clip.style.cssText = 'position:absolute;left:0;top:40px;width:350px;height:340px;overflow:hidden';
  const host = document.createElement('div');
  clip.append(host); document.body.append(clip);
  const canvas = document.createElement('canvas');
  canvas.width = 400; canvas.height = 260;
  imagePreview = { url: canvas.toDataURL(), w: canvas.width, h: canvas.height };
  let closes = 0;
  const doc = '<script>viewer.setAspectRatio(4 / 3)</script>';
  const entry = { viewer: 'geometry', inline: true };
  setModuleViewers({
    remember() {}, match: () => entry, documentNow: () => doc,
    detect: source => ({ promise: Promise.resolve({ type: source.startsWith('image') ? 'image/png' : 'model/stl' }), release() {} }),
    watchTypes: () => () => {}, watch: () => () => {},
    libChunk: o => ({ type: 'intergentum-viewer', id: o.key, viewer: 'geometry', source: o.source }),
    previewBinding: () => ({ close() { closes++; }, temperature() {}, load() {} }),
  });
  const complex = ChunkRegistry.get('intergentum-content');
  for (const [source, selector] of [['image-reserve', 'img'], ['model-reserve', 'iframe']]) {
    let ctrl = complex.lease();
    const o = { width: 350, lod: 2, chunk: { id: source, source, ref: { cid: source }, name: 'fixture' } };
    ctrl.mount(host, o);
    const slot = () => host.firstElementChild;
    await until(() => slot()?.style.height && host.querySelector(selector) &&
      Math.abs(parseFloat(slot().style.height) - (selector === 'iframe' ? 262.5 : 227.5)) < 1);
    const height = slot().getBoundingClientRect().height;
    const releases = imageReleases + closes;
    clip.style.left = '20000px'; Ticker.request(); await frames();
    check(!host.querySelector(selector) && imageReleases + closes === releases + 1, source + ' releases viewer');
    check(Math.abs(slot().getBoundingClientRect().height - height) < 1, source + ' reserves height while viewer is gone ' + JSON.stringify([height, slot().getBoundingClientRect().height, slot().style.height]));
    complex.release(ctrl);
    ctrl = complex.lease(); ctrl.mount(host, o); await frames();
    check(Math.abs(slot().getBoundingClientRect().height - height) < 1, source + ' restores height after DOM eviction');
    clip.style.left = '0'; Ticker.request();
    await until(() => host.querySelector(selector));
    await frames();
    check(Math.abs(slot().getBoundingClientRect().height - height) < 1, source + ' keeps slot steady on reentry');
    clip.style.width = '300px'; ctrl.setWidth(300); Ticker.request();
    const resizedHeight = selector === 'iframe' ? 225 : 195;
    await until(() => Math.abs(parseFloat(slot().style.height) - resizedHeight) < 1);
    check(Math.abs(slot().getBoundingClientRect().height - resizedHeight) < 1, source + ' measures a different width');
    ctrl.setLod(1); await frames();
    check(!slot().style.height && !host.querySelector(selector), source + ' compact LOD uses its own geometry');
    complex.release(ctrl);
    clip.style.width = '350px';
  }
  imagePreview = null; clip.remove(); setModuleViewers(null);
}

async function responsiveImage() {
  const base = '/modules/images/.gui/viewers/image_viewer/';
  const [page, css, bridge, app] = await Promise.all(['index.html', 'view.css', 'bridge.js', 'view.js']
    .map(async name => (await fetch(base + name)).text()));
  const probe = `
    const picture = document.getElementById('picture');
    picture.addEventListener('load', () => parent.postMessage('image-loaded', '*'));
    new ResizeObserver(() => {
      const image = picture.getBoundingClientRect();
      parent.postMessage({imageSize: {width: innerWidth, height: innerHeight, bottom: image.bottom}}, '*');
    }).observe(document.getElementById('stage'));
    addEventListener('message', event => {
      if (event.data === 'fixed-height') {
        viewer.setHeight(210);
        viewer.setHeight(0);
        viewer.setAspectRatio(Infinity);
      }
    });
  `;
  const srcdoc = page.replace('</head>', '<style>' + css + '</style></head>')
    .replace('</body>', '<script>' + bridge + '\n' + app + '\n' + probe + '</script></body>');
  const canvas = document.createElement('canvas');
  canvas.width = 1023; canvas.height = 722;
  const png = await new Promise(resolve => canvas.toBlob(resolve)).then(blob => blob.arrayBuffer());
  IframeHost.setCallHandler(({op}) => {
    if (op === 'png') return { contentType: 'image/png', payload: png.slice(0) };
    return { contentType: 'struct', payload: op === 'preview_info' ? { decoded_bytes: 1023 * 722 * 4 } :
      op === 'gui.info' ? { type: 'image/bgra8' } : {} };
  });
  const stage = document.createElement('div');
  stage.style.cssText = 'position:absolute;left:20px;top:20px;width:530px';
  document.body.append(stage);
  const host = IframeHost.lease(), caps = HeavyCaps.byLevel;
  const contentWindow = () => stage.querySelector('iframe')?.contentWindow;
  const height = () => host.node.getBoundingClientRect().height;
  let loaded = false, imageSize;
  const receive = ({source, data}) => {
    if (source !== contentWindow()) return;
    if (data === 'image-loaded') loaded = true;
    if (data?.imageSize) imageSize = data.imageSize;
  };
  addEventListener('message', receive);
  try {
    HeavyCaps.byLevel = caps.map(() => ({live:0, warm:4}));
    host.mount(stage, {srcdoc, lod:2, placement:'feed', chunk:{id:'raw-render'}});
    await until(() => loaded && host.node.dataset.temp === 'warm');
    check(contentWindow() && stage.querySelector('iframe').clientWidth === 0, 'RAW preview starts in a hidden iframe');
    HeavyCaps.byLevel = caps;
    host.heavyPinned = true;
    Ticker.request();
    await until(() => imageSize?.width === 530);
    await frames();
    check(height() === 320, 'revealing the image uses its aspect ratio up to the feed limit');

    const first = contentWindow();
    stage.style.width = '240px';
    await until(() => imageSize?.width === 240);
    await frames();
    check(Math.abs(height() - 240 * 722 / 1023) < 1 && contentWindow() === first &&
      imageSize.bottom <= height() + 1, 'resizing the same preview fits the full image at the new width');
    host.update({height:90});
    check(Math.abs(height() - 240 * 722 / 1023) < 1, 'an ordinary update preserves the viewer sizing');
    stage.style.width = '100px';
    await until(() => imageSize?.width === 100);
    check(height() === 90, 'the proportional preview respects the minimum height');
    first.postMessage('fixed-height', '*');
    await until(() => height() === 210);
    host.update({height:90});
    stage.style.width = '300px';
    await frames();
    check(height() === 210, 'fixed height survives updates, width changes and invalid requests');
  } finally {
    HeavyCaps.byLevel = caps;
    removeEventListener('message', receive);
    IframeHost.release(host);
    stage.remove();
  }
}

async function independentPanel() {
  const original = window.fetch;
  let notice, world, kind, ready = false, infos = 0, streamMode = false, released = 0;
  let detectionType = 'model/stl', detections = 0;
  let detectBusy = false, previewBusy = false;
  const html = `<!doctype html><body><script>
    viewer.on('viewport', ({rect}) => parent.postMessage({panelViewport:rect, placement:viewer.placement}, '*'));
    (async()=>{
      if (viewer.options.stream) {
        const r = await viewer.call('gui.stream.read', {size:8});
        if (r.payload.bytes.byteLength !== 8) throw Error('part bytes');
        await viewer.call('gui.stream.release', {part:r.payload.part});
      } else await viewer.call('gui.info', {});
      parent.postMessage({panelReady:true}, '*');
    })();
    <\/script>`;
  window.fetch = async (url, options) => {
    if (!String(url).endsWith('/call')) return new Response(html);
    const { values } = await decodeBlock(new Uint8Array(options.body));
    const fields = values[0].fields, op = fields[3];
    if (op === 'gui.info') {
      infos++;
      if (previewBusy) return new Response('busy', { status: 429 });
    }
    if (op === 'segment') return new Response(new Uint8Array(8));
    const payload = op === 'gui.preview' ? { version: 1, mode: 'finite', transfer_bytes: null, decoded_bytes: null } : { size: 100, type: 'model/stl' };
    if (op === 'gui.preview' && streamMode) Object.assign(payload, { mode: 'stream', operation: 'segment', part_bytes: 8, buffer_bytes: 16, bytes_per_s: 1024 });
    return new Response(encodeBlock([{ t: T.RECORD, label: 0x10101, fields: [1, fields[1], toDict(payload)] }]),
      { headers: { 'Content-Type': 'application/vbdunit-intergentum-record' } });
  };
  let initialViewport;
  const onMessage = e => {
    if (e.data?.panelReady) ready = true;
    if (e.data?.panelViewport && !initialViewport) initialViewport = e.data;
  };
  addEventListener('message', onMessage);
  const viewers = createModuleViewers({ backendSource: { origin: location.origin, token: 'fixture' },
    listen(_type, fn) { notice = fn; return () => {}; }, watch(fn) { world = fn; return () => {}; } }, {
    async send(name, args) {
      if (name === 'content_preview_part_end') released++;
      if (name === 'content_detect') {
        detections++;
        if (detectBusy) return { status: 'refused', reason: 'busy' };
      }
      return { status: 'done', value: name === 'content_detect' ? { revision: 0, type: detectionType, size: 100 } :
        name === 'content_preview_part_begin' ? { part: 'p1', limit: args.bytes } : { token: 'preview', limit: 4194304 } };
    },
  });
  setModuleViewers(viewers);
  const entry = { viewer: 'fixture.panel', inline: true, view: {}, backend: false };
  notice({ kind: 'hello', value: { session: 'fixture', viewers: { model_stl: entry } } });
  await until(() => viewers.documentNow(entry.viewer));
  defineViewerKind({ defineKind(_name, value) { kind = value; }, open() {} });
  viewers.remember('outside-frustum', { name: 'source.stl', hint: 'model/stl' });
  const createPanel = source => kind.create(`${viewers.sourceEpoch}/${source}`);
  const panel = createPanel('outside-frustum');
  panel.el.style.cssText = 'position:absolute;left:420px;top:40px;width:400px;height:300px';
  document.body.append(panel.el);
  panel.onShow();
  await until(() => ready && initialViewport);
  check(infos === 1 && !!panel.el.querySelector('iframe'), 'right panel loads independently of feed LOD and frustum');
  check(initialViewport.placement === 'panel' && initialViewport.panelViewport.h > 0,
    'new iframe receives placement and its first viewport without resizing');
  panel.destroy(); await frames();
  const cached = viewers.detect('outside-frustum'); await cached.promise; cached.release();
  check(detections === 1, 'panel and feed share source detection cache');
  detectionType = 'model/obj'; world({ world: true });
  const replaced = viewers.detect('outside-frustum');
  check((await replaced.promise).type === 'model/obj' && detections === 2, 'world reset with the same source ID clears stale decisions');
  replaced.release(); detectionType = 'model/stl'; world({ world: true });
  ready = false; detectBusy = previewBusy = true;
  const delayed = createPanel('delayed');
  delayed.el.style.cssText = 'position:absolute;left:420px;top:40px;width:400px;height:300px';
  document.body.append(delayed.el);
  delayed.onShow();
  await until(() => detections === 3);
  await frames();
  check(detections === 3 && !delayed.el.querySelector('iframe'), 'busy recognition waits for a server release');
  detectBusy = false; notice({ kind: 'content_capacity' });
  await until(() => infos === 2);
  const iframe = delayed.el.querySelector('iframe');
  await frames();
  check(iframe && !ready && infos === 2, 'busy preview waits without restarting the viewer');
  previewBusy = false; notice({ kind: 'content_capacity' });
  await until(() => ready);
  check(infos === 3 && delayed.el.querySelector('iframe') === iframe, 'server release resumes the same preview');
  delayed.onHide(); await frames();
  previewBusy = true; delayed.onShow();
  await until(() => infos === 4);
  delayed.onHide();
  previewBusy = false; notice({ kind: 'content_capacity' });
  await frames();
  check(infos === 4 && !delayed.el.querySelector('iframe') && viewers.previewCounts().reserved === 0,
    'hiding the panel cancels waiting preview and releases its lease');
  delayed.destroy();
  ready = false; streamMode = true; entry.view = { stream: true };
  const streamPanel = createPanel('outside-frustum');
  streamPanel.el.style.cssText = 'position:absolute;left:420px;top:40px;width:400px;height:300px';
  document.body.append(streamPanel.el); streamPanel.onShow(); await until(() => ready);
  check(released === 1, 'sandbox streams a transferred part and explicitly releases it through GUI');
  streamPanel.destroy();
  const fileHost = document.createElement('div');
  document.body.append(fileHost);
  let finishOpen, closedSource;
  const fileView = moduleView.create({ host: fileHost, file: { id: 1, name: 'file.stl' }, commands: {
    send(name, args) {
      if (name === 'view_file_open') return new Promise(resolve => { finishOpen = resolve; });
      if (name === 'view_file_close') closedSource = args.source;
      return Promise.resolve({ status: 'done' });
    },
  } });
  check(!finishOpen, 'a hidden file view does not open its source');
  fileView.onShow(); fileView.onHide();
  finishOpen({ status: 'done', value: { source: 'late-file', viewer: entry, size: 100 } });
  await frames();
  check(closedSource === 'late-file' && !fileHost.querySelector('iframe'), 'a file reply received after hiding returns the source');
  fileView.destroy(); fileHost.remove();
  viewers.destroy(); await frames();
  check(viewers.previewCounts().reserved === 0 && viewers.previewCounts().decoded === 0, 'panel close releases budgets');
  window.fetch = original; removeEventListener('message', onMessage); setModuleViewers(null);
}

async function documentViewerMarkup() {
  const folder = '/modules/documents/.gui/viewers/document_viewer/';
  const [html, css, bridge, view] = await Promise.all(
    ['index.html', 'view.css', 'bridge.js', 'view.js'].map(name => fetch(folder + name).then(r => r.text())));
  return html.replace('</head>', '<style>' + css + '</style></head>')
    .replace('</body>', '<script>' + bridge + view + '<\/script></body>');
}

async function documentHiddenStart() {
  const markup = await documentViewerMarkup();
  for (const format of ['pptx', 'docx', 'pdf', 'xlsx']) {
    const frame = document.createElement('iframe');
    frame.style.cssText = 'width:1200px;height:240px';
    document.body.append(frame);
    const win = frame.contentWindow, doc = frame.contentDocument;
    const events = {}, states = [], requests = [];
    let finish;
    win.viewer = {
      lang: 'en', options: {}, on: (name, fn) => { events[name] = fn; }, onLang() {}, setAspectRatio() {},
      setState: state => states.push(state),
      async call(op, args) {
        if (op === 'gui.asset') throw Object.assign(Error(), { code: 'not-found' });
        if (op === 'info') return new Promise(resolve => { finish = resolve; });
        requests.push(args.page);
        return new Promise(() => {});
      },
    };
    try {
      doc.open(); doc.write(markup); doc.close();
      events.restore({ page: 3, zoom: 1 });
      events.show();
      await until(() => finish);
      events.hide();
      const pane = doc.querySelector('#pages');
      pane.style.display = 'none';
      finish({ payload: { format, page_count: 6 } });
      await until(() => pane.children.length === 6);
      pane.style.display = '';
      events.show();
      const page = pane.children[3];
      const widthMatches = zoom => Math.abs(page.offsetWidth - (pane.clientWidth - 24) * zoom) <= 1;
      check(widthMatches(1) && doc.querySelector('#zoom').value === '100%',
        format + ' opens at the visible pane width after hidden preparation');
      await until(() => requests.length);
      check(requests[0] === 3 && states.every(s => s.page === 3), format + ' restores only after layout');
      pane.style.width = '700px';
      check(widthMatches(1), format + ' follows container changes without a window resize');
      events.restore({ page: 0, zoom: 0.25 });
      check(widthMatches(0.25) && page.offsetTop === pane.firstChild.offsetTop,
        format + ' scales the overview grid exactly once');
      events.restore({ page: 0, zoom: 30 });
      check(widthMatches(30), format + ' uses the same width at maximum zoom');
    } finally { frame.remove(); }
  }
}

async function documentBusyScroll() {
  const markup = await documentViewerMarkup();
  const frame = document.createElement('iframe');
  frame.style.cssText = 'width:500px;height:220px';
  document.body.append(frame);
  const win = frame.contentWindow, doc = frame.contentDocument;
  const events = {}, calls = [];
  let infoCalls = 0, rejectFirst;
  win.viewer = {
    lang: 'en', options: {}, on: (name, fn) => { events[name] = fn; }, onLang() {}, setState() {}, setAspectRatio() {},
    async call(op, args) {
      if (op === 'gui.asset') throw Object.assign(Error(), { code: 'not-found' });
      if (op === 'info') {
        if (++infoCalls === 1) throw Object.assign(Error(), { code: 'busy' });
        return { payload: { page_count: 34 } };
      }
      calls.push({ page: args.page, time: performance.now() });
      if (calls.length === 1) await new Promise((resolve, reject) => {
        rejectFirst = () => reject(Object.assign(Error(), { code: 'busy' }));
      });
      const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800"/>';
      return { payload: new win.TextEncoder().encode(svg).buffer, contentType: 'image/svg+xml' };
    },
  };
  try {
    doc.open();
    doc.write(markup);
    doc.close();
    events.show();
    check(doc.querySelector('#message').getAttribute('aria-busy') === 'true', 'document preparation is visible');
    await until(() => rejectFirst);
    const pages = doc.querySelectorAll('.page'), scroller = doc.querySelector('#pages');
    for (const page of pages) {
      scroller.scrollTop = page.offsetTop;
      scroller.dispatchEvent(new win.Event('scroll'));
    }
    check(calls.length === 1 && pages[33].getAttribute('aria-busy') === 'true', 'fast scroll queues only current demand');
    const before = performance.now();
    rejectFirst();
    await until(() => pages[33].querySelector('img')?.naturalWidth);
    check(calls[1].page === 33 && calls[1].time - before >= 950, 'busy backs off and resumes at the visible page');
    scroller.scrollTop = 0;
    await until(() => pages[0].querySelector('img')?.naturalWidth);
    check(!pages[0].hasAttribute('aria-busy') && !doc.querySelector('.failed'), 'busy page renders when revisited');
    const field = doc.querySelector('#zoom');
    const enter = (value, key = 'Enter') => {
      field.focus();
      field.value = value;
      field.dispatchEvent(new win.KeyboardEvent('keydown', { key, bubbles: true }));
    };
    scroller.scrollTop = pages[1].offsetTop + 40;
    enter(' 3 0 0 0 % ');
    check(field.value === '3000%' && doc.querySelector('#bigger').disabled &&
      scroller.scrollTop > pages[1].offsetTop && scroller.scrollLeft > 0,
      'large zoom accepts spaced percentages and stays on the page being read');
    field.focus();
    field.value = '275';
    win.dispatchEvent(new win.Event('resize'));
    check(field.value === '275', 'layout leaves an unfinished zoom entry alone');
    field.blur();
    check(field.value === '275%', 'leaving the field applies a bare number');
    enter('junk');
    enter('80', 'Escape');
    check(field.value === '275%', 'invalid and cancelled entries retain the current zoom');
    enter('1');
    check(field.value === '25%' && doc.querySelector('#smaller').disabled, 'minimum zoom clamps and disables minus');
    doc.querySelector('#reset').click();
    check(field.value === '100%' && win.getComputedStyle(scroller).cursor === 'grab',
      'reset restores the fit width and the viewport has a pan cursor');
    const reset = doc.querySelector('#reset');
    check(reset.hidden, 'reset is hidden at 100%');
    enter('49');
    check(!reset.hidden && pages[0].offsetTop === pages[1].offsetTop && pages[1].offsetLeft > pages[0].offsetLeft &&
      pages[2].offsetTop > pages[0].offsetTop, 'pages below 50% fill rows from left to right');
    enter('50');
    check(pages[1].offsetTop > pages[0].offsetTop, '50% uses a single column');
    reset.click();
    const zoomKey = type => win.dispatchEvent(new win.KeyboardEvent(type, { key: '+', code: 'Equal' }));
    zoomKey('keydown');
    zoomKey('keyup');
    check(field.value === '115%', 'a short press zooms exactly one step');
    zoomKey('keydown');
    await until(() => parseInt(field.value) > 160);
    zoomKey('keyup');
    const released = field.value;
    await new Promise(resolve => setTimeout(resolve, 350));
    check(field.value === released, 'holding zooms continuously and releasing stops it');
    zoomKey('keydown');
    events.hide();
    const hidden = field.value;
    await new Promise(resolve => setTimeout(resolve, 400));
    check(field.value === hidden, 'hiding the viewer cancels the pending hold');
  } finally { frame.remove(); }
}

async function documentPlaceholderSizes() {
  const markup = await documentViewerMarkup();
  for (const format of ['pptx', 'docx', 'pdf', 'xlsx']) {
    const frame = document.createElement('iframe');
    frame.style.cssText = 'width:500px;height:180px';
    document.body.append(frame);
    const win = frame.contentWindow, doc = frame.contentDocument;
    const events = {}, requests = [], ratios = [], assets = [];
    win.viewer = {
      lang: 'en', theme: 'light', options: {}, on: (name, fn) => { events[name] = fn; }, onLang() {}, setState() {},
      setAspectRatio: ratio => ratios.push(ratio),
      async call(op, args) {
        if (op === 'gui.asset') {
          assets.push(args.name);
          if (format !== 'pdf') throw Object.assign(Error(), { code: 'not-found' });
          const response = await fetch('/modules/documents/.gui/viewers/document_viewer/assets/' + args.name);
          return { contentType: 'image/png', payload: win.Uint8Array.from(new Uint8Array(await response.arrayBuffer())).buffer };
        }
        if (op === 'info') return { payload: { format, page_count: 12 } };
        return new Promise(resolve => requests.push({ page: args.page, render(w, h) {
          const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}"/>`;
          resolve({ contentType: 'image/svg+xml', payload: new win.TextEncoder().encode(svg).buffer });
        } }));
      },
    };
    try {
      doc.open(); doc.write(markup); doc.close();
      events.restore({ page: 5, zoom: 1 }); events.show();
      await until(() => requests.length === 1);
      const pages = doc.querySelectorAll('.page'), scroller = doc.querySelector('#pages');
      const matches = (i, ratio) => Math.abs(pages[i].offsetWidth / pages[i].offsetHeight - ratio) < 0.01;
      const initial = format === 'pptx' ? 16 / 9 : 210 / 297;
      const inferred = format === 'docx' || format === 'pptx' ? 4 / 3 : initial;
      check(requests[0].page === 5 && matches(0, initial) && matches(5, initial) && ratios[0] === initial,
        format + ' reserves initial dimensions before any image arrives');
      requests[0].render(640, 480);
      await until(() => requests.length === 2);
      check(matches(0, inferred) && matches(11, inferred) && matches(5, 4 / 3) && ratios.at(-1) === inferred &&
        Math.abs(scroller.scrollTop - pages[5].offsetTop) <= 1, format + ' sizes waiting pages and keeps the restored page');
      requests[1].render(300, 600);
      await until(() => pages[requests[1].page].querySelector('img'));
      check(matches(requests[1].page, 0.5) && matches(5, 4 / 3) && matches(11, inferred),
        format + ' keeps measured pages independent of the shared estimate');
      if (format === 'pdf') {
        const spriteOf = page => win.getComputedStyle(page, '::after').borderImageSource;
        await until(() => spriteOf(pages[5]) !== 'none' && spriteOf(pages[0]) !== 'none').catch(error => {
          throw Error('document sprite did not arrive ' + JSON.stringify({
            assets, sources: [spriteOf(pages[5]), spriteOf(pages[0])], style: scroller.style.cssText,
          }), { cause: error });
        });
        check(spriteOf(pages[5]) !== spriteOf(pages[0]) && spriteOf(pages[0]) === spriteOf(pages[11]),
          'document pages select a sprite for their shape and share each image');
        const extents = () => [scroller.scrollWidth, scroller.scrollHeight];
        const withShadow = extents();
        const off = doc.createElement('style');
        off.textContent = '.page::after { border-image-source: none; }';
        doc.head.append(off);
        check(extents().every((size, i) => size === withShadow[i]), 'page shadows add no scrollable overflow');
        off.remove();
        doc.querySelector('#bigger').click();
        scroller.dispatchEvent(new win.Event('scroll'));
        await frames();
        check(assets.length === 2 && assets.includes('shadow-light-portrait.png') &&
          assets.includes('shadow-light-landscape.png'), 'zoom and scroll reuse both loaded assets');
        const light = spriteOf(pages[0]);
        win.viewer.theme = 'dark';
        events.theme();
        await until(() => spriteOf(pages[0]) !== 'none' && spriteOf(pages[5]) !== 'none');
        check(doc.documentElement.dataset.theme === 'dark' && spriteOf(pages[0]) !== light &&
          assets.length === 4 && assets.includes('shadow-dark-portrait.png') &&
          assets.includes('shadow-dark-landscape.png'), 'document shadows follow the GUI theme');
        win.viewer.theme = 'light';
        events.theme();
        check(spriteOf(pages[0]) === light && assets.length === 4, 'switching back reuses the loaded sprites');
      }
    } finally { frame.remove(); }
  }
}

async function documentPageLimit() {
  const original = window.fetch;
  const folder = '/modules/documents/.gui/viewers/document_viewer/';
  const [html, css, bridge, view, manifest] = await Promise.all(
    ['index.html', 'view.css', 'bridge.js', 'view.js', 'viewer.toml'].map(name => original(folder + name).then(r => r.text())));
  const types = [...manifest.matchAll(/^\s*"([^"]+)",$/gm)].map(match => match[1]);
  check(types.length === 4, 'document viewer manifest covers PDF and three Office formats');
  const probe = `
    addEventListener('message', e => {
      if (e.data?.probe !== 'page') return;
      document.querySelector('#bigger').click();
      document.querySelector('#pages').scrollTop = document.querySelectorAll('.page')[e.data.index].offsetTop;
    });
    addEventListener('message', e => {
      if (e.data?.probe !== 'state') return;
      parent.postMessage({ documentProbe: true, label: document.querySelector('#where').textContent,
        zoom: document.querySelector('#zoom').value,
        pages: [...document.querySelectorAll('.page img')].map(img => img.naturalWidth),
        error: document.querySelector('.page .failed')?.textContent }, '*');
    });`;
  const documentHtml = html.replace('</head>', '<style>' + css + '</style></head>')
    .replace('</body>', '<script>' + bridge + view + probe + '<\/script></body>');
  let notice, state;
  let sequence = 0;
  const leases = new Map(), calls = [];
  const host = document.createElement('div');
  host.className = 'panel-file__viewer';
  host.style.cssText = 'position:relative;width:560px;height:235px';
  host.innerHTML = '<style>.panel-file__viewer > .ctrl-iframe-host {height:100% !important}</style>';
  document.body.append(host);
  const onMessage = event => { if (event.data?.documentProbe && event.source === host.querySelector('iframe')?.contentWindow) state = event.data; };
  addEventListener('message', onMessage);
  const viewers = createModuleViewers({ backendSource: { origin: location.origin, token: 'fixture' },
    listen(_type, fn) { notice = fn; return () => {}; }, watch() { return () => {}; } }, {
    async send(name, args) {
      if (name === 'content_preview_end') {
        await frames();
        leases.delete(args.token);
      }
      if (name !== 'content_preview_begin') return { status: 'done', value: {} };
      const token = String(++sequence), limit = args.manual ? 65536 : 1024;
      leases.set(token, { limit, used: 0, manual: args.manual });
      return { status: 'done', value: { token, limit } };
    },
  });
  window.fetch = async (url, options) => {
    if (!String(url).endsWith('/call')) return new Response(documentHtml);
    const { values } = await decodeBlock(new Uint8Array(options.body));
    const [, id, source, op, argumentsValue] = values[0].fields;
    const args = fromDict(argumentsValue);
    const lease = leases.get(options.headers['X-Preview']);
    if (op === 'gui.asset') {
      calls.push({ op, isolated: !lease.document });
      return new Response('', { status: 413 });
    }
    if (!lease.document) {
      check(![...leases.values()].some(other => other.document), 'new document lease starts after the previous lease closes');
      lease.document = true;
    }
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540"/>';
    const bytes = op === 'page' ? new TextEncoder().encode(svg + (args.page === 2 ? ' '.repeat(2048) : ''))
      : encodeBlock([{ t: T.RECORD, label: 0x10101, fields: [1, id, toDict(op === 'info'
        ? { page_count: 5, format: source }
        : { version: 1, mode: 'finite', transfer_bytes: null, decoded_bytes: null })] }]);
    const exceeded = lease.used + bytes.length > lease.limit;
    calls.push({ op, page: args.page, manual: lease.manual, exceeded });
    if (exceeded) return new Response('', { status: 413 });
    lease.used += bytes.length;
    return new Response(bytes, { headers: { 'Content-Type': op === 'page' ? 'image/svg+xml' : 'application/vbdunit-intergentum-record' } });
  };
  const entry = { viewer: 'documents.document_viewer', backend: true, view: { prefetch: 1 } };
  notice({ kind: 'hello', value: { session: 'fixture',
    viewers: Object.fromEntries(types.map(type => [normalizeType(type), entry])) } });
  let mounted;
  try {
    await until(() => viewers.documentNow(entry.viewer));
    for (const type of types) {
      calls.length = 0;
      state = null;
      mounted = viewers.mount(host, { entry: viewers.match(type), source: type, key: type, name: type });
      await until(() => calls.some(call => call.page === 1));
      await until(() => calls.some(call => call.op === 'gui.asset'));
      check(calls.filter(call => call.op === 'gui.asset').every(call => call.isolated) &&
        !host.querySelector('.panel-file__preview-retry'), type + ' skips an over-budget shadow without blocking the preview');
      const iframe = host.querySelector('iframe');
      iframe.contentWindow.postMessage({ probe: 'page', index: 1 }, '*');
      await until(() => host.querySelector('.panel-file__preview-retry'));
      await until(() => {
        iframe.contentWindow.postMessage({ probe: 'state' }, '*');
        return state?.pages.filter(Boolean).length === 2 && !!state?.error;
      });
      const previous = state;
      check(host.querySelector('iframe') === iframe && /limit|лимит/i.test(state.error), type + ' keeps completed pages after 413');
      check(previous.zoom === '115%', type + ' keeps the current scale after 413');
      check(calls.filter(call => call.page === 2 && call.exceeded).length === 1, type + ' does not repeat the rejected request');
      host.querySelector('.panel-file__preview-retry').click();
      await until(() => calls.some(call => call.manual && call.page === 2));
      state = null;
      await until(() => {
        host.querySelector('iframe').contentWindow.postMessage({ probe: 'state' }, '*');
        return state?.pages.filter(Boolean).length >= 2;
      });
      check(state.label === previous.label && state.zoom === previous.zoom, type + ' restores position and scale');
      check(calls.filter(call => call.manual && call.op === 'info').length === 1 && leases.size === 1,
        type + ' replaces the lease and initializes once');
      mounted.destroy();
      mounted = null;
      await until(() => leases.size === 0);
    }
    check(leases.size === 0, 'closing the document releases its manual lease');
  } finally {
    mounted?.destroy();
    viewers.destroy();
    window.fetch = original;
    removeEventListener('message', onMessage);
    host.remove();
  }
}

async function documentRaces() {
  const original = window.fetch, requests = [];
  window.fetch = (url, { signal }) => new Promise(resolve => requests.push({ url, signal, resolve }));
  let notice;
  const mirror = { backendSource: { origin: location.origin, token: 'fixture' },
    listen(_type, fn) { notice = fn; return () => {}; }, watch: () => () => {} };
  const viewers = createModuleViewers(mirror, {});
  const entry = { viewer: 'fixture.race', view: {} };
  const types = { text_x_probe: entry };
  const catalog = version => notice({ kind: 'viewers', value: { types, documents: { [entry.viewer]: version } } });
  const hello = session => notice({ kind: 'hello', value: { session, viewers: types, viewer_documents: { [entry.viewer]: 1 } } });
  const fail = (request, reason = 'missing_files') => request.resolve(new Response('private fixture path',
    { status: 404, headers: { 'X-Viewer-Error': reason } }));
  try {
    for (const lateSuccess of [false, true]) {
      hello(lateSuccess ? 'second' : 'first');
      const old = requests.at(-1), count = requests.length;
      const a = document.body.appendChild(document.createElement('div'));
      const b = document.body.appendChild(document.createElement('div'));
      let errA, errB;
      const one = viewers.mount(a, { entry, source: 'first', key: 'first', onError: e => { errA = e; } });
      const two = viewers.mount(b, { entry, source: 'second', key: 'second', onError: e => { errB = e; } });
      catalog(1);
      check(requests.length === count && !old.signal.aborted, 'equivalent catalogue shares the running document request');
      catalog(2);
      const fresh = requests.at(-1);
      check(old.signal.aborted && fresh !== old && requests.length === count + 1, 'replacement retires the previous document once');
      one.destroy();
      if (lateSuccess) {
        fail(fresh);
        await until(() => errB);
        check(/404.*viewer files/i.test(errB.message) && !errB.message.includes('private'), '404 identifies missing files safely');
        old.resolve(new Response('<p>superseded</p>'));
      } else {
        fresh.resolve(new Response('<p>current</p>'));
        await until(() => b.querySelector('.ctrl-iframe-host'));
        fail(old);
      }
      await frames();
      check(!errA && !a.querySelector('.ctrl-iframe-host'), 'retired subscriber stays closed');
      check(lateSuccess ? viewers.documentNow(entry.viewer) === null && !b.querySelector('.ctrl-iframe-host')
        : viewers.documentNow(entry.viewer) === '<p>current</p>' && !errB, 'only the current response can publish or clear the document');
      two.destroy(); a.remove(); b.remove();
    }
  } finally { viewers.destroy(); window.fetch = original; }
}

async function textAttachments() {
  const original = window.fetch;
  const data = new Map(), reads = [], released = [];
  const archived = 'archive:7:2:historical.md';
  const bytes = text => new TextEncoder().encode(text);
  data.set('live.md', { bytes: bytes('# Привет, мир'), hint: 'text/markdown', extension: 'md' });
  data.set('bom.txt', { bytes: bytes('\uFEFFтекст с BOM'), extension: 'txt' });
  data.set('empty.txt', { bytes: new Uint8Array(), hint: 'text/plain' });
  data.set('bad.txt', { bytes: new Uint8Array([0xff, 0xfe, 0x00]), hint: 'text/plain' });
  data.set('ambiguous.txt', { bytes: bytes('maybe'), ambiguous: true, hint: 'text/plain' });
  data.set('binary.txt', { bytes: bytes('not plain'), type: 'application/x-binary', hint: 'text/plain' });
  data.set('large.txt', { size: 12 << 20, hint: 'text/plain' });
  data.set(archived, { bytes: bytes('# Исторический текст'), extension: 'md' });
  let notice, kind, changedWorld;
  const worldView = { state: { phase: 'idle' }, watch(fn) { changedWorld = fn; return () => {}; } };
  const viewers = createModuleViewers({ worldView, backendSource: { origin: location.origin, token: 'fixture' },
    listen(_type, fn) { notice = fn; return () => {}; }, watch: () => () => {} }, {
    async send(command, args) {
      if (command === 'content_detect') {
        const item = data.get(args.source);
        return { status: 'done', value: { ...item, size: item.size ?? item.bytes.length, revision: 0 } };
      }
      if (command === 'content_preview_begin') return { status: 'done', value: { token: args.source, limit: 16 << 20 } };
      if (command === 'content_preview_end') released.push(args.token);
      return { status: 'done' };
    },
  });
  setModuleViewers(viewers);
  notice({ kind: 'hello', value: { session: 'text', viewers: {} } });
  defineViewerKind({ defineKind(_name, value) { kind = value; }, open() {} });
  window.fetch = async (url, options) => {
    const source = decodeURIComponent(String(url).split('/').at(-1));
    reads.push([source, options.headers['X-Preview']]);
    return new Response(data.get(source).bytes);
  };
  const open = source => {
    const tab = kind.create(`${viewers.sourceEpoch}/${source}`);
    tab.el.style.cssText = 'position:relative;width:500px;height:250px';
    tab.el.firstElementChild.firstElementChild.style.cssText = 'position:absolute;inset:0';
    document.body.append(tab.el);
    tab.onShow();
    return tab;
  };
  try {
    for (const [source, checkText] of [
      ['live.md', 'Привет, мир'], ['bom.txt', 'текст с BOM'], ['empty.txt', ''],
      ['bad.txt', 'UTF-8'], ['ambiguous.txt', 'No preview'], ['binary.txt', 'No preview'], ['large.txt', 'too large'],
    ]) {
      const tab = open(source);
      await until(() => checkText ? tab.el.textContent.includes(checkText) : tab.el.querySelector('.ctrl-syn'));
      check(!tab.el.querySelector('iframe, button'), source + ' uses the text path or a clear refusal');
      tab.destroy();
    }
    check(reads.map(([id]) => id).join() === 'live.md,bom.txt,empty.txt,bad.txt', 'text refusal checks type and size before transferring');
    worldView.state = { phase: 'ready', shown: { revision: 7, intent: 2 } };
    changedWorld(worldView.state);
    const tab = open(archived);
    await until(() => tab.el.textContent.includes('Исторический текст'));
    check(reads.at(-1).every(value => value === archived), 'historical text is detected and read through the exact archive lease');
    worldView.state = { phase: 'loading' };
    changedWorld(worldView.state);
    check(tab.el.textContent.includes('source has changed') && viewers.previewCounts().decoded === 0,
      'moving to another frame releases text and its budget');
    tab.destroy();
    check(released.includes(archived), 'archive lease was returned');
  } finally { window.fetch = original; viewers.destroy(); setModuleViewers(null); }
}

function gridModel(w, h) {
  const positions = new Float32Array(w * h * 3), indices = new Uint32Array((w - 1) * (h - 1) * 6);
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const i = (y * w + x) * 3; positions[i] = x; positions[i + 1] = y; }
  let j = 0;
  for (let y = 0; y < h - 1; y++) for (let x = 0; x < w - 1; x++) {
    const a = y * w + x;
    indices.set([a, a + 1, a + w, a + 1, a + w + 1, a + w], j); j += 6;
  }
  const document = { asset: { version: '2.0' }, scene: 0, scenes: [{ nodes: [0] }], nodes: [{ mesh: 0 }],
    meshes: [{ primitives: [{ attributes: { POSITION: 0 }, indices: 1 }] }],
    buffers: [{ byteLength: positions.byteLength + indices.byteLength }],
    bufferViews: [{ buffer: 0, byteLength: positions.byteLength }, { buffer: 0, byteOffset: positions.byteLength, byteLength: indices.byteLength }],
    accessors: [{ bufferView: 0, componentType: 5126, count: w * h, type: 'VEC3', min: [0, 0, 0], max: [w - 1, h - 1, 0] },
      { bufferView: 1, componentType: 5125, count: indices.length, type: 'SCALAR' }] };
  const json = new TextEncoder().encode(JSON.stringify(document));
  const headSize = (json.length + 3) & ~3, total = 28 + headSize + positions.byteLength + indices.byteLength;
  const bytes = new Uint8Array(total), view = new DataView(bytes.buffer);
  view.setUint32(0, 0x46546c67, true); view.setUint32(4, 2, true); view.setUint32(8, total, true);
  view.setUint32(12, headSize, true); view.setUint32(16, 0x4e4f534a, true); bytes.fill(32, 20, 20 + headSize); bytes.set(json, 20);
  view.setUint32(20 + headSize, positions.byteLength + indices.byteLength, true); view.setUint32(24 + headSize, 0x004e4942, true);
  bytes.set(new Uint8Array(positions.buffer), 28 + headSize); bytes.set(new Uint8Array(indices.buffer), 28 + headSize + positions.byteLength);
  return bytes.buffer;
}

async function viewerLoading() {
  const base = '/modules/graphics3d/.gui/viewers/graphics3d/';
  const [page, bridge] = await Promise.all(['index.html', 'bridge.js'].map(async file => (await fetch(base + file)).text()));
  const probe = `<script>
    addEventListener('message', event => {
      if (event.data !== 'probeLoading' && event.data !== 'probeMenu') return;
      let menu;
      if (event.data === 'probeMenu') {
        menu = document.getElementById('menu');
        if (menu.hidden) document.getElementById('barCompact').click();
      }
      parent.postMessage({probeLoading:true, placement:viewer.placement,
        loading:!document.querySelector('#loading').hidden, tris:micro3dViewer.info()?.tris,
        theme:document.documentElement.dataset.theme,
        menu:menu && !menu.hidden && getComputedStyle(menu).borderImageSource.startsWith('url("data:image/png;base64,') &&
          getComputedStyle(menu).boxShadow === 'none'}, '*');
    });
  <\/script>`;
  const srcdoc = page.replace('</body>', '<script>' + bridge + '<\/script>' + probe + '</body>');
  for (const placement of ['feed', 'panel']) {
    const stage = document.createElement('div');
    stage.style.cssText = 'position:absolute;left:20px;top:20px;width:400px;height:240px';
    document.body.append(stage);
    const root = document.documentElement, previousTheme = root.getAttribute('data-theme');
    let glb, last, calls = 0;
    IframeHost.setCallHandler(({op}) => {
      if (op !== 'glb') return {contentType:'struct', payload:{}};
      calls++;
      return new Promise(resolve => glb = resolve);
    });
    const host = IframeHost.lease();
    const receive = event => {
      if (event.source === stage.querySelector('iframe')?.contentWindow && event.data?.probeLoading) last = event.data;
    };
    addEventListener('message', receive);
    try {
      host.mount(stage, {srcdoc, lod:2, placement, chunk:{id:'test-loading'}, height:240});
      host.heavyPinned = true;
      await until(() => {
        stage.querySelector('iframe')?.contentWindow.postMessage('probeLoading', '*');
        return glb && last?.loading;
      });
      check(last.placement === placement && !last.tris, `3D ${placement} shows loading during the GLB request`);
      check(host.node.getBoundingClientRect().height === (placement === 'feed' ? 225 : 240),
        `3D ${placement} uses the sizing contract for its placement`);
      glb({contentType:'model/gltf-binary', payload:gridModel(2, 2)});
      await until(() => {
        stage.querySelector('iframe')?.contentWindow.postMessage('probeLoading', '*');
        return last?.tris === 2 && !last.loading;
      });
      check(calls === 1, `3D ${placement} finishes loading without refetching its model`);
      for (const theme of ['dark', 'light']) {
        root.setAttribute('data-theme', theme);
        await until(() => {
          stage.querySelector('iframe')?.contentWindow.postMessage('probeMenu', '*');
          return last?.theme === theme && last.menu;
        });
        check(calls === 1, `3D ${placement} shows the ${theme} menu with an inline sprite`);
      }
    } finally {
      removeEventListener('message', receive); IframeHost.release(host); stage.remove();
      if (previousTheme === null) root.removeAttribute('data-theme');
      else root.setAttribute('data-theme', previousTheme);
    }
  }
}

async function geometry() {
  const frame = document.createElement('iframe'); frame.style.cssText = 'width:640px;height:400px';
  const loaded = new Promise(resolve => frame.onload = resolve);
  frame.src = '/modules/graphics3d/.gui/viewers/graphics3d/index.html'; document.body.append(frame); await loaded;
  const buffer = gridModel(1001, 501), model = frame.contentWindow.micro3dViewer;
  document.querySelector('#responsive').focus();
  let events = 0, last = performance.now(), lag = 0;
  const input = () => events++;
  document.addEventListener('keydown', input);
  const timer = setInterval(() => { const now = performance.now(); lag = Math.max(lag, now - last - 20); last = now; }, 20);
  const begin = performance.now();
  try {
    await model.load(buffer);
    const preparation = { geometry_ms: performance.now() - begin,
      max_lag_ms: Math.max(lag, performance.now() - last - 20), input_events: events };
    clearInterval(timer);
    results.push(preparation);
    await frames();
    preparation.first_paint_ms = performance.now() - begin - preparation.geometry_ms;
    check(model.info().tris === 1000000, 'real million-triangle GLB loads in browser');
    check(events > 0, 'trusted keyboard input is processed during geometry preparation');
    check(preparation.max_lag_ms < 250, 'preparation event-loop delay remains below 250 ms');
  } finally { clearInterval(timer); document.removeEventListener('keydown', input); frame.remove(); }
}

globalThis.contentTestDone = (async () => {
  try {
    await fileTextFallback(); await responsiveImage(); await lifecycle(); await previewGeometry(); await reconcileFeedPreviews();
    await independentPanel(); await documentHiddenStart(); await documentBusyScroll(); await documentPlaceholderSizes(); await documentPageLimit(); await viewerLoading();
    await documentRaces(); await textAttachments();
    // Производительность micro3d — отдельный заход, не критерий приёмки модуля GUI.
    if (new URLSearchParams(location.search).get('geometry') === '1') await geometry();
    return { ok: true, results };
  }
  catch (error) { return { ok: false, error: error.stack || String(error), results }; }
})().then(value => { document.querySelector('#results').textContent = JSON.stringify(value); return value; });
