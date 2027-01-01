// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { Lang } from '/static/src/core/lang/index.js';
import { Bus } from '/static/src/core/bus.js';
import { createInputRouter } from '/static/src/core/input-router.js';
import { setInputPort } from '/static/vendor/controls/l1/input.js';
import { Capture } from '/static/vendor/controls/l1/capture.js';
import { TextArea } from '/static/vendor/controls/l4/textarea.js';
import { TreeView } from '/static/vendor/controls/l4/tree.js';
import { TextField } from '/static/vendor/controls/l4/textfield.js';
import { Button } from '/static/vendor/controls/l4/button.js';
import { ContextMenu } from '/static/vendor/controls/l4/contextmenu.js';
import { Tooltip } from '/static/vendor/controls/l4/tooltip.js';
import { Registry } from '/static/src/core/registry.js';
import { createLayout } from '/static/src/layout/layout.js';
import { Theme } from '/static/src/core/theme.js';
import { defineLanguages } from '/static/src/lang/index.js';
import { createShell } from '/static/src/app/shell.js';
import { createComposerBox } from '/static/src/views/feed/composer-box.js';
import { installVbdMark } from '/static/src/app/vbd-mark.js';
import { createMirror } from '/static/src/mirror/mirror.js';
import { createGraphView } from '/static/src/views/graph/graph-view.js';
import { captureWindowCamera, restoreWindowCamera } from '/static/src/views/graph/window-camera.js';
import { createFirstAgentCamera } from '/static/src/views/graph/first-agent-camera.js';
import { createCameraOwner } from '/static/src/views/graph/camera-owner.js';
import { createLinksLayer } from '/static/src/views/graph/links-layer.js';
import { createNodeHighlight } from '/static/src/views/graph/node-highlight.js';
import { clockDigits, contributeHeaderClock, createWindowClock } from '/static/src/app/window-clock.js';
import { AF, KIND } from '/static/src/world/world.js';

const results = [], measurements = [];
const check = (ok, label) => { if (!ok) throw Error(label); results.push(label); };
const frame = () => new Promise(requestAnimationFrame);
async function until(predicate, label) {
  const limit = performance.now() + 6000;
  while (!predicate()) {
    if (performance.now() > limit) throw Error(label);
    await frame();
  }
}

async function composerCases() {
  const sent = [];
  let stopped = 0, finishStop;
  const box = createComposerBox(document.body, {
    send: async chunks => { sent.push(chunks); return { status: 'done' }; },
    onStop: () => { stopped++; return new Promise(resolve => { finishStop = resolve; }); },
    uploads: { start: () => ({ ready: Promise.resolve('test-upload'), done: Promise.resolve(),
      state: () => ({ failed: false, loading: false }), cancel() {} }) },
  });
  const button = box.el.querySelector('.fv__send');
  const stop = () => box.el.hasAttribute('data-stop');
  try {
    check(button.disabled && !stop(), 'idle empty composer has no Stop');
    box.setStop(true);
    check(!button.disabled && stop(), 'busy empty composer shows Stop');
    const editor = box.el.querySelector('[contenteditable="true"]');
    editor.focus();
    editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    check(stopped === 0 && sent.length === 0, 'empty editor Enter does not cancel a generation');
    document.execCommand('insertText', false, 'Следующая задача');
    check(!stop() && !button.disabled, 'typing switches the button to Send');
    editor.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true }));
    await until(() => stop(), 'Stop returns when the accepted message clears the draft');
    check(sent[0][0].text === 'Следующая задача' && stopped === 0, 'Enter sends the draft without calling Stop');
    box.attachFiles([new File(['a'], 'note.txt', { type: 'text/plain' })]);
    check(!stop() && !button.disabled, 'an attachment by itself switches the button to Send');
    const attachment = box.draft();
    check(stop(), 'removing last attachment switches back to Stop');
    box.restore(attachment);
    button.click();
    await until(() => stop(), 'Stop returns after sending the attachment');
    check(sent[1][0].upload === 'test-upload' && stopped === 0, 'attachment goes through the existing send handler');
    button.click(); button.click();
    check(stopped === 1 && button.disabled, 'one cancel request while Stop is in flight');
    box.setStop(false);
    box.setStop(true);
    finishStop({ status: 'refused', reason: 'not_running' });
    await Promise.resolve();
    check(stop() && !button.disabled && box.el.querySelector('.fv__note').hidden, 'old cancellation response cannot affect a new attempt');
  } finally { box.destroy(); }
}

async function clockCases() {
  await document.fonts.load('500 18px Onest');
  const base = Date.UTC(2026, 10, 23), minute = 60_000;
  let start = performance.now(), local = base + (23 * 60 + 59) * minute + 59_700, offset = 30 * minute, calls = 0;
  const wall = () => local + performance.now() - start;
  const notices = new Set();
  const mirror = { sourceCfg: { kind: 'backend' }, listen(kind, fn) { notices.add(fn); return () => notices.delete(fn); } };
  const emit = (kind, value) => { for (const fn of notices) fn({ kind, value }); };
  const clock = createWindowClock(mirror, { send: async () => { calls++; return { status: 'done', value: { local_ms: Math.floor(wall() + offset) } }; } },
    { wall, offset: () => 0 });
  const host = document.body.appendChild(document.createElement('div'));
  const bar = host.appendChild(document.createElement('div'));
  bar.className = 'app-bar';
  bar.style.cssText = 'width:570px;overflow:hidden';
  bar.innerHTML = `<div class="app-bar__slot app-bar__slot--start">
    <button class="shell-btn"><span class="shell-btn__icon"></span></button></div>
    <div class="app-bar__gap"><div class="app-bar__title"></div></div>`;
  const card = host.appendChild(document.createElement('div'));
  card.style.cssText = 'width:640px;height:220px;position:relative;overflow:hidden;transform:scale(1.5);transform-origin:0 0';
  card.innerHTML = '<div class="g-root"><div class="g-head"><div class="g-hi">Hello!</div></div></div>';
  contributeHeaderClock('clock-test', clock);
  const left = bar.querySelector('.app-bar__slot--start');
  const entry = Registry.slot('bar:clock-test:start').find(item => item.id === 'window.clock');
  check(entry?.order > 0, 'header clock sits on the left after the sidebar toggle');
  const header = entry.render(left), plate = clock.mount(card.querySelector('.g-head'), 'plate');
  const faces = [...host.querySelectorAll('.window-clock')], times = [...faces[0].querySelectorAll('time')];
  const configure = (changes) => emit('look', { clock: { header: true, plate: false, format: 'auto', flash: true, ...changes } });
  const setTime = value => { local = value; start = performance.now(); window.dispatchEvent(new Event('focus')); };
  const titleColor = () => getComputedStyle(bar.querySelector('.app-bar__title')).backgroundColor;
  const digitsColor = time => getComputedStyle(time).color;
  function checkDigitCenter(time) {
    const style = getComputedStyle(time), text = time.textContent;
    const canvas = document.createElement('canvas').getContext('2d');
    canvas.font = `${style.fontWeight} ${style.fontSize} ${style.fontFamily}`;
    const metrics = canvas.measureText(text);
    const marker = document.createElement('span');
    marker.style.cssText = 'display:inline-block;width:0;height:0';
    time.append(marker);
    const baseline = marker.getBoundingClientRect().top;
    marker.remove();
    const inkCenter = baseline - (metrics.actualBoundingBoxAscent - metrics.actualBoundingBoxDescent) / 2;
    const icon = left.querySelector('.shell-btn__icon').getBoundingClientRect();
    check(Math.abs(inkCenter - (icon.top + icon.height / 2)) <= 1, 'header digits align optically with the sidebar icon');
  }
  function checkHourFade(time, peak) {
    const effect = time.getAnimations()[0];
    check(effect?.effect.getTiming().duration === 10_000, 'hourly digits fade for ten seconds');
    effect.pause(); effect.currentTime = 0;
    check(digitsColor(time) === peak, 'hourly digits start at the theme peak color');
    effect.currentTime = 5_000;
    check(digitsColor(time) !== peak && digitsColor(time) !== titleColor(), 'hourly digits are still fading at five seconds');
    effect.finish();
    check(digitsColor(time) === titleColor(), 'hourly digits settle to the title color');
  }
  function checkFlashBounds(flare, surface, label) {
    const fx = flare.getAnimations()[0];
    fx.pause(); fx.currentTime = 0;
    const clip = surface.getBoundingClientRect(), rect = flare.getBoundingClientRect();
    measurements.push({ flash: label, clip: clip.toJSON(), frame: rect.toJSON() });
    // В CSS у светящегося эллипса непрозрачность падает до нуля на 60% его полуосей.
    check(rect.left + rect.width * 0.2 >= clip.left - 1 && rect.right - rect.width * 0.2 <= clip.right + 1 &&
      rect.top + rect.height * 0.2 >= clip.top - 1 && rect.bottom - rect.height * 0.2 <= clip.bottom + 1, label);
    fx.finish();
  }
  let hidden = false;
  Object.defineProperty(document, 'hidden', { configurable: true, get: () => hidden });
  try {
    check(clockDigits(0, '12h') === '12:00 AM' && clockDigits(720, '12h') === '12:00 PM', '12-hour midnight and noon');
    Lang.setBackend('ru');
    document.documentElement.dataset.theme = 'dark';
    check(digitsColor(times[0]) === titleColor(), 'idle header digits share the title color');
    checkDigitCenter(times[0]);
    emit('hello', { session: 'clock-session' });
    await until(() => faces[0].hasAttribute('data-dual'), 'server sample joins the local time');
    check(!faces[0].hidden && faces[1].hidden, 'header clock on and plate clock off by default');
    check(times[0].textContent === '23:59' && times[1].textContent === '00:29', 'different backend time and Russian automatic 24-hour format');
    await until(() => times[0].textContent === '00:00', 'midnight boundary');
    const flare = faces[0].querySelector('.window-clock__flare');
    const keys = flare.getAnimations()[0]?.effect.getKeyframes();
    check(times[1].getAnimations().length === 0, 'only the local clock flashes at its hour in dark theme');
    checkHourFade(times[0], 'rgb(255, 255, 255)');
    check(flare.getAnimations()[0]?.effect.getTiming().duration === 620, 'flare fades well before the digits');
    check(keys?.[0].transform === 'scale(3)' && keys[0].opacity === '1' && keys.at(-1).opacity === '0', 'white sprite shrinks and fades');
    checkFlashBounds(flare, bar, 'flash fits inside the narrow header');
    document.documentElement.dataset.theme = 'light';
    offset = 45 * minute;
    setTime(base + 14 * minute + 59_750);
    await until(() => times[1].textContent === '01:00', '45-minute server time reaches the next hour');
    checkHourFade(times[1], 'rgb(0, 0, 0)');
    configure({ plate: true, header: false, format: '12h', flash: false });
    check(faces[0].hidden && !faces[1].hidden && faces[1].textContent.includes('12:15 AM'), 'independent visibility and explicit 12-hour format');
    offset = 0;
    setTime(base + 12 * 60 * minute);
    await until(() => !faces[1].hasAttribute('data-dual'), 'clocks with the same local minute collapse to one');
    hidden = true; document.dispatchEvent(new Event('visibilitychange'));
    const last = calls;
    setTime(base + 15 * 60 * minute);
    await frame();
    check(faces[1].hidden && calls === last, 'hidden page does not request the clock');
    hidden = false; document.dispatchEvent(new Event('visibilitychange'));
    check(!faces[1].hidden && faces[1].textContent.includes('3:00 PM') && faces[1].getAnimations({ subtree: true }).length === 0,
      'returning from the background updates without replaying a flash');
    offset = 30 * minute;
    configure({ header: false, plate: true, format: '12h' });
    setTime(base + (11 * 60 + 59) * minute + 59_750);
    await until(() => faces[1].querySelector('time').textContent === '12:00 PM', '12-hour clock on the card reaches noon');
    await until(() => faces[1].querySelector('.window-clock__flare').getAnimations().length > 0, 'card animates at noon');
    checkFlashBounds(faces[1].querySelector('.window-clock__flare'), card, 'flash fits inside the enlarged card');
    setTime(base + (11 * 60 + 29) * minute + 59_750);
    const serverFlare = faces[1].querySelectorAll('.window-clock__flare')[1];
    await until(() => serverFlare.getAnimations().length > 0, 'server clock on the card animates at noon');
    checkFlashBounds(serverFlare, card, 'flash on the rightmost clock fits inside the enlarged card');
    configure({ header: false, plate: false });
    const disabled = calls;
    window.dispatchEvent(new Event('focus')); await frame();
    check(faces.every(face => face.hidden) && calls === disabled, 'disabled clocks do not sample on focus');
  } finally {
    delete document.hidden;
    header.destroy(); plate.destroy(); clock.destroy(); host.remove();
  }
}

function headerTitleCases() {
  const key = 'release-header-test';
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;inset:0 auto auto 0;width:840px';
  Registry.defineView(key, { factory: () => ({ mount() {}, unmount() {} }) });
  const extra = [];
  Registry.contribute(`bar:${key}:end`, { id: 'fixture.buttons', order: 10, render(slot) {
    for (let i = 0; i < 8; i++) {
      const button = slot.appendChild(document.createElement('button'));
      button.className = 'shell-btn';
      if (i >= 6) { button.hidden = true; extra.push(button); }
    }
  } });
  const shell = createShell(host, { type: 'view', view: key, bar: key }, {}, { mainBar: key });
  const html = document.documentElement, originalTheme = html.getAttribute('data-theme');
  const originalLanguage = Lang.choice();
  const bar = host.querySelector('.app-bar'), gap = bar.querySelector('.app-bar__gap');
  const title = gap.querySelector('.app-bar__title'), version = gap.querySelector('.app-bar__version');
  const start = bar.querySelector('.app-bar__slot--start'), end = bar.querySelector('.app-bar__slot--end');
  const rect = element => element.getBoundingClientRect();
  const reserved = rect(bar).width - rect(gap).width, height = rect(bar).height;
  const setGap = width => { host.style.width = `${reserved + width}px`; };
  const hasVersion = () => version.getClientRects().length > 0;
  try {
    check(version?.textContent === 'alpha version', 'the heading includes the alpha version label');
    for (const theme of ['dark', 'light']) {
      html.dataset.theme = theme;
      setGap(300);
      check(hasVersion() && getComputedStyle(version).color === getComputedStyle(title).backgroundColor,
        `${theme}: the alpha label shares the wordmark color`);
      const text = document.createRange();
      text.selectNodeContents(version);
      const [line] = text.getClientRects();
      check(text.getClientRects().length === 1 && line.left >= rect(title).right && line.right <= rect(gap).right,
        `${theme}: the entire alpha label fits on one line beside the wordmark`);
      for (const width of [210, 80, 0]) {
        setGap(width);
        check(!hasVersion() && rect(bar).height === height && rect(title).width <= width + 1 &&
          rect(start).right <= rect(end).left + 1 && rect(end).right <= rect(bar).right,
          `${theme}: a ${width}px middle gap leaves the toolbar clear`);
      }
      setGap(300);
      for (const button of extra) button.hidden = false;
      check(!hasVersion(), `${theme}: extra tools can reclaim the alpha label's space at the same width`);
      for (const button of extra) button.hidden = true;
      check(hasVersion(), `${theme}: the full heading returns when space frees up`);
    }
    Lang.choose('ru');
    check(version.textContent === 'alpha version' && version.parentElement.getAttribute('aria-label') === 'Intergentum alpha version',
      'the release wording and accessible heading stay the same in the Russian interface');
  } finally {
    Lang.choose(originalLanguage);
    if (originalTheme == null) html.removeAttribute('data-theme'); else html.setAttribute('data-theme', originalTheme);
    shell.destroy(); host.remove();
  }
}

function windowCameraCases() {
  function graph({ host, right, nodes, camera }) {
    const [clientWidth, clientHeight] = host;
    const width = clientWidth - Math.min(right, clientWidth * 0.9);
    const body = new Map(nodes.map((n, i) => [n.id, i]));
    const engine = {
      getCamera: () => camera,
      getViewInsets: () => ({ top: 0, right, bottom: 0, left: 0 }),
      bodiesInScreenRect: () => nodes.flatMap(({ shown }, i) => shown ? [`${i}.1`] : []),
      isNodeExpanded: ref => Boolean(nodes[Number.parseInt(ref, 10)]),
      screenRectOf(ref) {
        const n = nodes[Number.parseInt(ref, 10)];
        if (!n) return null;
        const w = 80 * camera.k, h = 100 * camera.k;
        return { w, h, x: (n.x - camera.cx) * camera.k + width / 2 - w / 2,
          y: (n.y - camera.cy) * camera.k + clientHeight / 2 - h / 2 };
      },
      flyToPoint(cx, cy, seconds, k) { camera = { cx, cy, seconds, k }; return true; },
    };
    const binding = { nodeOfActivity: id => body.get(id) ?? -1, activityOfNode: i => nodes[i]?.id };
    return { engine, host: { clientWidth, clientHeight }, binding };
  }
  const capture = g => captureWindowCamera(g.engine, g.host, g.binding, 'gui');
  const restore = (g, state) => restoreWindowCamera(g.engine, g.host, g.binding, state);
  const source = graph({ host: [1200, 900], right: 350, camera: { cx: 28, cy: -43, k: 3 },
    nodes: [{ id: 'gui', x: -110, y: -250, shown: false }, { id: 'agent', x: 0, y: 0, shown: true }] });
  const snapshot = capture(source);
  check(snapshot.anchors.map(a => a.id).join() === 'agent,gui', 'the subject nearest the center travels with a GUI fallback');
  const dest = graph({ host: [650, 400], right: 0, camera: { cx: 0, cy: 0, k: 0.5 },
    nodes: [{ id: 'gui', x: 80, y: 135 }, { id: 'agent', x: 1700, y: -80 }] });
  restore(dest, snapshot);
  let c = dest.engine.getCamera();
  check(c.cx === 1728 && c.cy === -123 && c.k === 3 && c.seconds === 0, 'a new viewport and origin preserve the subject offset and zoom');
  const fallback = graph({ host: [650, 400], right: 0, camera: { cx: 0, cy: 0, k: 1 },
    nodes: [{ id: 'gui', x: 500, y: 800 }] });
  restore(fallback, snapshot);
  c = fallback.engine.getCamera();
  check(c.cx === 638 && c.cy === 1007 && c.k === 3, 'a missing subject restores the camera relative to the GUI activity');
}

async function graphCases() {
  const enginePath = '/static/vendor/engine/';
  for (const path of (await (await fetch(enginePath + 'SCRIPTS.txt')).text()).trim().split('\n')) {
    await new Promise((resolve, reject) => {
      const script = document.createElement('script'); script.src = enginePath + path.trim();
      script.onload = resolve; script.onerror = reject; document.head.append(script);
    });
  }
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;inset:0';
  const router = createInputRouter(window);
  const engine = Intergentum.graph.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true, inputPort:router.port,
    config: { debugHud: false, accessValidator: true, linkLayoutEnabled: true, cameraStartOnGui: false, assetsBase: enginePath + 'assets/' } });
  engine.attach(host);
  const u = engine.universe, d = engine.demiurge;
  const step = (count = 1) => { for (let n = 0; n < count; n++) engine.step(1 / 60); };
  const slots = bodies => {
    u.scope.layoutRead++;
    try { return JSON.stringify(bodies.map(i => [u.get_layout_slot_x(i), u.get_layout_slot_y(i)])); }
    finally { u.scope.layoutRead--; }
  };
  const islands = () => u.stats.linkForce?.островов || 0;
  const spawn = (room, parent, id) => {
    const body = d.spawn({ preset: 'agent', roomId: room, parentId: parent, activityId: id, instant: true });
    if (parent >= 0) d.addEdge(parent, body, 0);
    return body;
  };
  try {
    engine.setLineageHeads(true);
    for (const orientation of ['h', 'v']) for (const count of [3, 5, 9]) {
      engine.clearWorld(); engine.setLinks([]);
      engine.setLayoutOrientation(orientation);
      const room = d.spawnRoom({ activityId: 'room', instant: true });
      const parent = spawn(room, -1, 'parent');
      const children = Array.from({ length: count }, (_, n) => spawn(room, parent, 'child-' + n));
      step(20);
      const baseline = slots(children), before = islands();
      const links = children.map(child => [parent, child, 1]);
      engine.setLinks(links); step();
      check(engine.getLinks().length === count && slots(children) === baseline && islands() === before,
        `${orientation}: ${count} parent-only links keep the tree slots`);
      engine.setEmitterLink(children[0], 'hidden'); step();
      check(islands() > before && u.lineagePath(parent, children[0]) === 0, 'hidden emitter edge turns the pair into a spring');
      engine.setEmitterLink(children[0], null); step();
      check(slots(children) === baseline, 'showing the emitter edge restores tree layout');
      engine.setLinks([...links, [children[0], children[2], 1]]); step();
      check(slots(children) !== baseline, 'sibling link still changes the layout');
      const after = slots(children), runs = islands();
      for (const zoom of [0.25, 0.6, 1.2, 1]) { engine.flyToPoint(100, 120, 0, zoom); step(); }
      check(slots(children) === after && islands() === runs, 'camera does not run the solver or change the slots');
    }
    engine.clearWorld(); engine.setLinks([]); engine.setLayoutOrientation('h');
    const room = d.spawnRoom({ activityId: 'room', instant: true });
    const a = spawn(room, -1, 'a'), mid = spawn(room, a, 'mid'), b = spawn(room, mid, 'b');
    const otherRoom = d.spawnRoom({ activityId: 'other-room', instant: true });
    const other = spawn(otherRoom, -1, 'other');
    d.addEdge(b, other, 0); step(16);
    check(u.lineagePath(a, mid) === 1 && u.lineagePath(mid, a) === -1, 'ancestor path keeps both directions');
    check(u.lineagePath(a, b) === 0, 'living intermediate body requires a dashed connection');
    check(u.lineagePath(b, other) === 0, 'room boundary requires a dashed connection');
    const beforeCrossRoom = islands();
    engine.setLinks([[b, other, 1]]); step();
    check(islands() === beforeCrossRoom, 'cross-room link does not run the solver');
    engine.setLinks([[a, b, 1], [b, other, 1]]); step();
    const beforeDeath = islands();
    d.kill(mid); step(50);
    const path = new Int32Array(16);
    check(u.lineagePath(a, b, path) === 2 && u.lineagePath(b, a) === -2 && path[0] !== path[1], 'the same link follows two edges when its intermediate body becomes a bead');
    check(beforeDeath > beforeCrossRoom && islands() === beforeDeath, 'morph to a bead retires the spring without new pairs');

    const ov = engine.overlay;
    await ov.loadDashStyle('fixture', 'assets/overlay/line-d/line-d-atlas.json', { blurM: 0.5, shadow: { frame: 18 } });
    const link = ov.addLink({ from: a, to: b, asset: 'fixture', arrow: 'both' });
    const linkSlot = ov._slot(link), asset = ov.assets[ov.asset[linkSlot]];
    await until(() => { step(); return asset.atlas.some(level => level.ok.w && level.ok.b); }, 'pulse atlas decoded');
    const pa = [0, 0], pb = [0, 0];
    Intergentum.graph.math.getWorldPos(u, a, pa); Intergentum.graph.math.getWorldPos(u, b, pb);
    for (const theme of ['dark', 'light']) for (const zoom of [0.35, 0.8]) {
      engine.setTheme(theme);
      engine.flyToPoint((pa[0] + pb[0]) / 2, (pa[1] + pb[1]) / 2, 0, zoom); step(2);
      const draw = () => engine.frame(performance.now());
      measurements.push({ theme, zoom, stats: { camera: engine.getCamera(), path: ov.lgN[linkSlot],
        edges: [...path.slice(0, 2)].map(edge => engine.dom._eHSt[edge] === engine.dom._eHFrame), from: pa, to: pb } });
      draw(); ov.glow(link, { ms: 700 }); ov.glow(link, { ms: 700, dir: 'back' });
      await until(() => { draw(); return ov._lgPulses?.slice(-2).length === 2 &&
        ov._lgPulses.slice(-2).every(p => p.rec?.el.style.backgroundImage); }, 'lineage pulses in both directions');
      const pulses = ov._lgPulses.slice(-2);
      const sizes = pulses.map(p => p.rec.el.getBoundingClientRect()).map(rect => [rect.width, rect.height]);
      measurements.push({ theme, zoom, pulse: sizes.map(values => values.map(Math.round)) });
      check(pulses[0].dir === 1 && pulses[1].dir === -1 && sizes.every(([w, h]) => w > 1 && h > 1 && Math.max(w, h) <= 48),
        `${theme}, zoom ${zoom}: lineage pulses remain bounded in both directions`);
    }

    const elements = new Map([['a', a], ['b', b]]);
    const highlight = createNodeHighlight(engine, { nodeOfActivity: id => elements.get(id) ?? -1 },
      { byId: new Map([['a', 0], ['b', 1]]), A: { kind: [KIND.AGENT, KIND.AGENT], id: ['a', 'b'] } }, 'fixture');
    try {
      Bus.set('settingsOf', { kind: 'activity', id: 'a' }, 'test');
      Bus.set('settingsQuiet', { kind: 'activity', id: 'a' }, 'test');
      Bus.set('hovered', { kind: 'activity', id: 'b' }, 'test');
      for (const zoom of [0.75, 1.5]) {
        engine.flyToPoint(pa[0], pa[1], 0, zoom); step(2);
        await until(() => { engine.frame(performance.now()); return host.querySelector('[data-node-outline]'); }, 'visible outline');
        const ring = host.querySelector('[data-node-outline]'), bounds = ring.getBoundingClientRect(), node = engine.screenRectOf(a);
        const frameRect = host.getBoundingClientRect();
        check(Math.abs(bounds.left - frameRect.left - node.x + 4) < 1 && Math.abs(bounds.width - node.w - 8) < 1
          && getComputedStyle(ring).borderLeftWidth === '2px', `outline maintains a two-pixel gap at zoom ${zoom}`);
      }
      const fills = () => engine.nodeFx.slot[b].list.filter(fx => fx.type.name === 'highlight' && !fx.stop);
      check(fills().length === 1 && engine.nodeFx.isLive(engine._outlineH), 'hover fill and settings outline coexist during color editing');
      const h = fills()[0].h;
      Bus.hover(42, { kind: 'activity', id: 'b' }, 'tree');
      Bus.set('hovered', null, 'test');
      await until(() => Bus.hovers().some(v => v.key === 42), 'second pointer takes over');
      check(fills().length === 1 && fills()[0].h === h, 'two pointers share the same live effect');
      Bus.hover(42, null, 'tree');
      await until(() => !Bus.hovers().some(v => v.key === 42), 'last pointer leaves');
    } finally { highlight.destroy(); }
    await until(() => { engine.frame(performance.now()); return !host.querySelector('[data-node-outline]'); }, 'outline disappears after closing settings');
    engine.flyToPoint((pa[0]+pb[0])/2, (pa[1]+pb[1])/2, 0, 0.35); step(2);
    const src = router.connect(), p = src.pointer(1), q = src.pointer(2), r = src.pointer(3);
    const first = engine.dom.cards.get(a), second = engine.dom.cards.get(b);
    const left = router.port.register(first._slot, {}), right = router.port.register(second._slot, {});
    left.focus(p.key); right.focus(q.key); left.focus(r.key);
    engine.flyToPoint(pa[0] + 100000, pa[1] + 100000, 0, 1); step(2);
    check(engine.dom.cards.get(a) === first && engine.dom.cards.get(b) === second &&
      engine.director.focusBodies.size === 3 && engine.dom.cards.size === 2 && engine.dom._liveDom === 2,
      'two offscreen cards protected by three independent foci');
    p.close(); q.close(); step(2);
    check(engine.dom.cards.get(a) === first && !engine.dom.cards.has(b), 'only the card without focus is recycled');
    left.close(); right.close(); src.close();
    check(engine.debug.check().length === 0 && !u._halted && !u.stats.nanTrap, 'engine coordinate scopes and invariants');
  } finally { engine.detach(); router.dispose(); host.remove(); }
}

function firstAgentCameraCases() {
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;inset:0';
  const engine = Intergentum.graph.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true,
    config: { debugHud: false, cameraStartOnGui: false, assetsBase: '/static/vendor/engine/assets/' } });
  engine.attach(host);
  const cam = createCameraOwner(engine, host);
  const A = { cap: 20, id: [], kind: [], emitter: [], present: [], created: [], flags: [], sgen: [], toolName: [], owner: [] };
  const byId = new Map(), flights = [];
  let changed, directorChanged;
  const mirror = { A, byId, guiActivityId: 'gui', alive: a => (A.flags[a] & AF.ALIVE) !== 0,
    watch(fn) { changed = fn; return () => { changed = null; }; } };
  const director = { on: false, watch(fn) { directorChanged = fn; return () => { directorChanged = null; }; } };
  const flight = createFirstAgentCamera({ engine, host, mirror, cam, director, binding: { nodeOfActivity: id => engine.bodyOfActivity(id) } });
  const originalFly = engine.flyTo.bind(engine);
  engine.flyTo = (ids, seconds, opts) => {
    if (seconds > 0) flights.push({ id: engine.debug.describe(ids[0]).activityId, expanded: engine.isNodeExpanded(ids[0]) });
    return originalFly(ids, seconds, opts);
  };
  const room = engine.demiurge.spawnRoom({ activityId: 'room', instant: true });

  function add(id, kind, parent = -1, { instant = true, gui = false } = {}) {
    const slot = A.id.length;
    byId.set(id, slot); A.id.push(id); A.kind.push(kind); A.emitter.push(parent); A.present.push(true); A.created.push(slot);
    A.flags.push(AF.ALIVE); A.sgen.push(1); A.toolName.push(gui ? 'launch_gui' : ''); A.owner.push(gui ? 'gui' : '');
    engine.demiurge.spawn({ activityId: id, preset: gui ? 'gui' : kind === KIND.AGENT ? 'agent' : 'tool', roomId: room,
      parentId: parent < 0 ? -1 : engine.bodyOfActivity(A.id[parent]), instant });
    return slot;
  }
  const notify = (...created) => changed({ created, resets: false });
  function settle() {
    for (let n = 0; n < 180; n++) { engine.step(1 / 60); flight.afterFrame(); }
  }
  function dead(...slots) {
    for (const a of slots) { A.flags[a] = 0; engine.demiurge.kill(engine.bodyOfActivity(A.id[a])); }
    notify();
  }
  try {
    const gui = add('gui', KIND.TOOL, -1, { gui: true }), other = add('other-gui', KIND.TOOL, -1, { gui: true });
    const maker = add('create_agent', KIND.TOOL, gui);
    notify(gui, other, maker, add('foreign', KIND.AGENT, other));
    settle();
    check(flights.length === 0, 'tools and agents of another GUI leave the camera in place');
    const first = add('first', KIND.AGENT, maker, { instant: false });
    dead(maker); notify(first);
    for (let n = 0; n < 30; n++) { engine.step(1 / 60); flight.afterFrame(); }
    check(!engine.isNodeExpanded(engine.bodyOfActivity('first')) && flights.length === 0, 'camera waits through the bead stage');
    settle();
    check(flights.length === 1 && flights[0].id === 'first' && flights[0].expanded, 'camera flies once after the first child becomes a card');
    const second = add('second', KIND.AGENT, gui);
    notify(second); settle();
    check(flights.length === 1, 'a living sibling prevents another flight');
    dead(first, second);
    const cancelled = add('cancelled', KIND.AGENT, gui, { instant: false });
    notify(cancelled); cam.userMoved(); settle();
    check(flights.length === 1, 'manual navigation cancels a pending flight');
    dead(cancelled);
    const next = add('next', KIND.AGENT, gui);
    notify(next); settle();
    check(flights.length === 2 && flights[1].id === 'next', 'the next child qualifies again after all siblings die');
    dead(next);
    const brief = add('brief', KIND.AGENT, gui, { instant: false });
    notify(brief);
    A.flags[brief] = 0; engine.demiurge.kill(engine.bodyOfActivity('brief'));
    const replacement = add('replacement', KIND.AGENT, gui);
    notify(replacement); settle();
    check(flights.length === 3 && flights[2].id === 'replacement', 'a dead target gives way to the next first child in the same update');
    dead(replacement);
    const restored = add('restored', KIND.AGENT, gui);
    changed({ created: [restored], resets: true }); settle();
    check(flights.length === 3, 'a snapshot does not replay the birth flight');
    dead(restored);
    notify(add('manual-director', KIND.AGENT, gui));
    director.on = true; directorChanged(true); settle();
    check(flights.length === 3, 'enabling the director hands the camera to it');
  } finally { flight.destroy(); cam.destroy(); engine.detach(); host.remove(); }
}

async function linkLifecycleCases() {
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;inset:0';
  const graph = createGraphView({ config: { assetsBase: '/static/vendor/engine/assets/' } }, {});
  graph.mount(host);
  const { engine } = graph, { universe: u, demiurge: d, overlay: ov, dom } = engine;
  const step = (count = 1) => { for (let n = 0; n < count; n++) engine.step(1 / 60); };
  const ids = ['parent', 'child', 'peer', 'tool', 'grandchild'];
  const byId = new Map(ids.map((id, i) => [id, i]));
  const A = { id: ids, room: ids.map(() => 0), present: ids.map(() => 1), flags: ids.map(() => AF.ALIVE),
    kind: [KIND.AGENT, KIND.AGENT, KIND.AGENT, KIND.TOOL, KIND.AGENT] };
  const room = d.spawnRoom({ activityId: 'links-room', instant: true });
  function spawn(id, emitter, preset = 'agent') {
    const body = d.spawn({ preset, roomId: room, parentId: emitter, activityId: id, instant: true });
    if (emitter >= 0) d.addEdge(emitter, body, 0);
    return body;
  }
  const parent = spawn('parent', -1), child = spawn('child', parent), peer = spawn('peer', parent);
  const tool = spawn('tool', parent, 'tool'), grandchild = spawn('grandchild', child);
  const pairs = [['parent', ['child']], ['child', ['parent', 'peer']]];
  const rights = new Map(pairs.map(([id, targets]) => [id, { targets, cross: [] }]));
  let pulse, changed;
  const layer = createLinksLayer(engine, { nodeOfActivity: id => d.bodyOfActivity(id) }, {
    A, byId, watch(fn) { changed = fn; return () => {}; },
  }, {
    rights, waits: new Map([['tool', { target: 'parent' }]]), canWrite: () => false,
    watch: () => () => {}, onPulse(fn) { pulse = fn; return () => {}; },
  }, host, () => {}, { has: () => true, watch: () => () => {} });
  function kill(id, body) {
    A.flags[byId.get(id)] &= ~AF.ALIVE;
    changed();
    d.kill(body);
    step();
    layer.tick(performance.now());
  }
  try {
    step(20);
    engine.flyTo([parent, child, peer, tool], 0);
    layer.tick(performance.now());
    const solid = layer.handleOf('parent', 'child'), dashed = layer.handleOf('child', 'peer');
    const waiting = layer.waitLines()[0].h;
    const route = new Int32Array(16);
    u.lineagePath(parent, child, route);
    const edge = route[0];
    const hasHead = side => !!dom._ehEls?.[2 * edge + side]?.el.parentNode;
    const visible = h => !!(ov.flags[ov._slot(h)] & Intergentum.graph.Overlay.F.VIS);
    await until(() => { step(); return hasHead(0) && hasHead(1) && visible(dashed) && visible(waiting); },
      'living parent/child heads, sibling arc and tool wait are painted');
    function strokePoint(el, along) {
      const style = getComputedStyle(el);
      const [ox, oy] = style.transformOrigin.split(' ').map(parseFloat);
      const local = new DOMPoint(along * parseFloat(style.width) - ox, parseFloat(style.height) / 2 - oy);
      const p = new DOMMatrix(style.transform).transformPoint(local);
      return [p.x + ox, p.y + oy];
    }
    check(engine.setEmitterLinkHot(child), 'the parent link can be highlighted');
    const camera = engine.getCamera(), waitSlot = ov._slot(waiting);
    for (const [theme, tone] of [['dark', 'w'], ['light', 'b']]) {
      engine.setTheme(theme);
      for (const zoom of [1, 0.7]) {
        engine.flyToPoint(camera.cx, camera.cy, 0, camera.k * zoom);
        const label = `${theme} theme at ${zoom * 100}% of fitted zoom`;
        await until(() => {
          step();
          const heads = ov._dstA[waitSlot]?.ar;
          return heads?.[0]?.el.style.backgroundImage.includes(`/clock_${tone}_`) && !!heads[1];
        }, `wait clock and target arrow are drawn in ${label}`);
        const clock = ov._dstA[waitSlot].ar[0].el.getBoundingClientRect();
        check(clock.width >= 14 && Math.abs(clock.width - clock.height) < 1,
          `wait clock is visible and round in ${label} (${Math.round(clock.width)} px)`);
        const endpoints = [[dom._eHX1[edge], dom._eHY1[edge]], [dom._eHX2[edge], dom._eHY2[edge]]];
        for (const [side, [x, y]] of endpoints.entries()) {
          const head = dom._ehEls[2 * edge + side];
          const strokes = [['shaft', dom.edgeEls[edge], side], ['highlight', dom._hotEdges.get(child).el, side],
            ['first head stroke', head.el, 0], ['second head stroke', head.el2, 0]];
          for (const [part, el, along] of strokes) {
            const [sx, sy] = strokePoint(el, along);
            check(Math.hypot(sx - x, sy - y) < 0.025, `lineage ${part} meets endpoint ${side} in ${label}`);
          }
        }
      }
    }
    const first = {}, second = {};
    engine.setEmitterLinkHot(child, first);
    engine.setEmitterLinkHot(peer, second);
    engine.setEmitterLinkHot(null);
    step();
    check(dom._hotEdges.get(child)?.el.isConnected && dom._hotEdges.get(peer)?.el.isConnected,
      'separate erasers can highlight two parent links, removing one shared highlight keeps the other');
    engine.setEmitterLinkHot(null, second);
    check(dom._hotEdges.has(child) && !dom._hotEdges.has(peer), 'only the matching eraser clears its parent link');
    engine.setEmitterLinkHot(null, first);
    pulse({ from: 'child', to: 'parent' });
    await until(() => { step(); return ov._lgPulses?.some(p => p.rec?.el.parentNode); }, 'active pulse is painted');
    const pulseSprite = ov._lgPulses.find(p => p.rec?.el.parentNode).rec.el;
    ov.hover({ h: solid }, { sx: (dom._eHX1[edge] + dom._eHX2[edge]) / 2, sy: (dom._eHY1[edge] + dom._eHY2[edge]) / 2 });
    const tip = ov._hovers.get(null).tip;
    check(tip.visible() && tip.el.isConnected, 'a living communication line can show a tooltip');
    kill('child', child);
    check((u.flags[child] & Intergentum.graph.Universe.F_ALIVE) && dom.edgeEls[edge]?.parentNode === dom.edgesLayer,
      'a dead child retains its ordinary genealogical edge');
    const stillShown = { heads: hasHead(0) || hasHead(1), arc: visible(dashed), pulse: !!pulseSprite.parentNode,
      liveHandle: ov.isLive(solid) };
    check(!Object.values(stillShown).some(Boolean), 'a dead child loses both kinds of communication edges in the same frame ' + JSON.stringify(stillShown));
    check(!tip.el.isConnected && !ov.isHovered(solid), 'a removed communication line loses its tooltip');
    kill('tool', tool);
    check(!ov.isLive(waiting), 'a completed wait tool loses its link in the same frame');

    const count = ov.liveN;
    pulse({ from: 'peer', to: 'child' });
    pulse({ from: 'tool', to: 'parent' });
    step();
    check(ov.liveN === count, 'late notices cannot recreate connections to dead endpoints');

    layer.setPending('parent', 'grandchild', true);
    layer.tick(performance.now());
    const overBead = layer.handleOf('parent', 'grandchild');
    step();
    check(ov.lgN[ov._slot(overBead)] === 2 && (dom._ehBits[edge] & 7) === 5,
      'the line between living endpoints still passes through a dead intermediate bead');

    engine.flyTo([grandchild, peer], 0); step(10);
    engine.startDrawLinks({ allow: [grandchild, peer] });
    const draw = engine.draw.get();
    const center = body => { const { x, y, w, h } = engine.screenRectOf(body); return [x + w / 2, y + h / 2]; };
    const target = center(peer);
    let completed = 0;
    engine.onLinkDrawn = () => { completed++; };
    check(draw.down(1, ...center(grandchild)), 'drag can start at a living agent');
    draw.move(...target);
    check(draw.ses?.tgt === peer, 'drag can snap to a living peer');
    const preview = draw.ses.h;
    kill('peer', peer);
    draw.up(...target);
    check(!draw.ses && !ov.isLive(preview) && completed === 0, 'death of a snapped target cancels the drag without creating a link');
    engine.stopDrawLinks();
  } finally {
    layer.destroy(); graph.unmount(); host.remove();
  }
}

async function graphControlsCases() {
  let inset = 120, panelChanged;
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;inset:0;width:min(800px,100vw);height:min(540px,100vh)';
  const graph = createGraphView({ config: { assetsBase: '/static/vendor/engine/assets/' } }, {
    mirror: createMirror(),
    panel: { get cover() { return inset; }, watch(fn) { panelChanged = fn; return () => {}; } },
  });
  graph.mount(host);
  graph.onShow();
  const group = host.querySelector('.graph-zoom');
  const [plus, minus] = [...group.querySelectorAll('button')];
  const logo = host.querySelector('.vbd-mark__button'), art = logo.querySelector('svg');
  const card = host.querySelector('.vbd-about');
  const camera = () => graph.engine.getCamera();
  const wait = (ms) => new Promise(resolve => setTimeout(resolve, ms));
  const pointer = (el, type, pointerType, x, y) => el.dispatchEvent(new PointerEvent(type,
    { pointerType, pointerId: 12, isPrimary: true, button: 0, buttons: type === 'pointerdown' ? 1 : 0,
      clientX: x, clientY: y, bubbles: true }));
  const surface = host.querySelector('.graph-surface'), initialTheme = Theme.get();
  let graphInput = 0;
  surface.addEventListener('pointerdown', () => { graphInput++; }, true);
  for (const button of [plus, minus]) {
    let captured;
    // Синтетический указатель стенда не зарегистрирован браузером как физический.
    button.setPointerCapture = (id) => { captured = id; };
    button.hasPointerCapture = (id) => captured === id;
    button.releasePointerCapture = () => { captured = null; };
  }
  try {
    await frame();
    const subtitle = host.querySelector('.director-sub__text');
    check(getComputedStyle(subtitle).display === 'none', 'empty director subtitle has no shadow');
    subtitle.textContent = 'Агент mock — в работе';
    surface.dispatchEvent(new PointerEvent('pointerenter', { pointerType: 'mouse' }));
    for (const theme of ['light', 'dark']) {
      Theme.set(theme);
      const shadow = getComputedStyle(subtitle, '::before'), face = getComputedStyle(subtitle, '::after');
      check(shadow.backgroundImage.includes(`shadow_${theme}_atlas.png`) && shadow.borderImageSource === 'none'
        && shadow.boxShadow === 'none' && shadow.filter === 'none',
        `${theme}: the director subtitle uses the full shadow sprite from the active atlas`);
      check(Number(shadow.zIndex) < Number(face.zIndex) && face.backgroundColor !== 'rgba(0, 0, 0, 0)'
        && face.borderRadius === getComputedStyle(subtitle).borderRadius && parseFloat(face.borderRadius) > 0,
        `${theme}: the rounded subtitle surface sits above its shadow`);
      for (const key of ['t', 'е']) {
        const free = document.dispatchEvent(new KeyboardEvent('keydown', { key, code: 'KeyT', bubbles: true, cancelable: true }));
        const { name, palette } = graph.engine.getTheme();
        check(free && Theme.get() === theme && name === theme && surface.dataset.theme === theme
          && document.documentElement.style.getPropertyValue('--app-bg') === palette.bg,
          `${key} over the graph leaves the ${theme} theme and application background intact`);
      }
    }
    subtitle.textContent = '';
    const space = new KeyboardEvent('keydown', { code: 'Space', key: ' ', bubbles: true, cancelable: true });
    document.dispatchEvent(space);
    check(space.defaultPrevented && graph.engine.input.space, 'Space over the graph still enables panning');
    document.dispatchEvent(new KeyboardEvent('keyup', { code: 'Space', key: ' ', bubbles: true }));
    check(!graph.engine.input.space, 'releasing Space ends keyboard panning');
    surface.dispatchEvent(new PointerEvent('pointerleave', { pointerType: 'mouse' }));
    const firstRight = group.getBoundingClientRect().right;
    inset = 180; panelChanged();
    check(firstRight - group.getBoundingClientRect().right === 60, 'graph zoom follows the visible edge');
    check(getComputedStyle(group).opacity === '0.2', 'idle graph zoom opacity is 20 percent');
    const point = plus.getBoundingClientRect();
    const x = point.left + point.width / 2, y = point.top + point.height / 2;
    group.dispatchEvent(new PointerEvent('pointerenter', { pointerType: 'mouse' }));
    await until(() => getComputedStyle(group).opacity === '0.9', 'hover reaches 90 percent opacity');
    const prev = camera();
    for (const pointerType of ['mouse', 'pen', 'touch']) {
      const before = camera().k;
      pointer(plus, 'pointerdown', pointerType, x, y);
      pointer(plus, 'pointerup', pointerType, x, y);
      plus.dispatchEvent(new MouseEvent('click', { detail: 1 }));
      check(Math.abs(camera().k / before - 1.12) < 1e-6, pointerType + ' tap zooms exactly one step');
    }
    check(graphInput === 0 && Math.abs(camera().cx - prev.cx) < 1e-6 && Math.abs(camera().cy - prev.cy) < 1e-6,
      'zoom remains centered in the visible rect and does not interact with the graph surface');

    pointer(plus, 'pointerdown', 'pen', x, y);
    await wait(380);
    const early = camera().k;
    await wait(150);
    const middle = camera().k;
    await wait(440);
    const late = camera().k;
    await wait(150);
    check(Math.log(camera().k / late) > Math.log(middle / early), 'held zoom gains speed over time');
    pointer(plus, 'pointerup', 'pen', -10, -10);
    await wait(650);
    const released = camera().k;
    await wait(100);
    check(camera().k === released, 'pointerup outside stops the held zoom');

    pointer(plus, 'pointerdown', 'touch', x, y);
    await wait(320);
    pointer(plus, 'pointercancel', 'touch', x, y);
    const canceled = camera().k;
    await wait(350);
    check(camera().k === canceled, 'pointer cancellation stops zoom immediately');

    check(plus.getAttribute('aria-label') === 'Zoom in' && minus.getAttribute('aria-label') === 'Zoom out',
      'zoom buttons are named in English');
    Lang.choose('ru');
    check(plus.getAttribute('aria-label') === 'Приблизить' && minus.getAttribute('aria-label') === 'Отдалить',
      'zoom button labels follow the selected language');
    Lang.choose('en');

    const badge = host.querySelector('.vbd-mark');
    const shine = () => badge.hasAttribute('data-shine');
    const flat = () => getComputedStyle(art).transform === 'matrix(1, 0, 0, 1, 0, 0)';
    const turnDuration = () => art.getAnimations().find(animation => animation.transitionProperty === 'transform')
      ?.effect.getTiming().duration;
    const enter = (el, relatedTarget = null) => el.dispatchEvent(new PointerEvent('pointerenter',
      { pointerType: 'pen', relatedTarget }));
    const leave = (el, relatedTarget = null) => el.dispatchEvent(new PointerEvent('pointerleave',
      { pointerType: 'pen', relatedTarget }));
    await until(() => getComputedStyle(art).opacity === '0.15', 'the resting VBD mark is translucent');
    enter(badge);
    await until(() => getComputedStyle(art).opacity === '1', 'hover makes the mark opaque');
    check(!flat() && card.hidden && !shine(), 'hover leaves the mark tilted with the card closed');

    logo.click();
    check(card.hidden && !shine() && turnDuration() === 350, 'click starts a 350 ms turn before showing the card');
    await until(() => !card.hidden, 'card starts to slide after the turn');
    check(flat() && !shine() && card.getAnimations().length === 1, 'the card slides after the mark is horizontal');
    await until(shine, 'shine starts after the card finishes sliding');
    const cardRect = card.getBoundingClientRect(), logoRect = art.getBoundingClientRect();
    check(card.getAnimations().length === 0 && cardRect.left < logoRect.left && cardRect.right > logoRect.right
      && cardRect.top < logoRect.top && logoRect.bottom < cardRect.bottom,
      'an inset in the card frames the horizontal logo');
    check(getComputedStyle(card).boxShadow === 'none'
      && getComputedStyle(card, '::before').backgroundImage.includes('shadow_')
      && getComputedStyle(logo.querySelector('.vbd-mark__glow')).backgroundImage.includes('glow_circle_neutral.png'),
      'the card shadow and logo glow use image assets');
    check(card.querySelectorAll('a[href^="mailto:"]').length === 2 && /Yekaterinburg/.test(card.textContent),
      'card contains the final city and both addresses');

    leave(badge, card.querySelector('a'));
    check(!card.inert && !card.hidden, 'moving into the card keeps its links reachable');
    leave(badge, host.querySelector('.graph-surface'));
    await frame();
    check(!shine() && !card.hidden && card.getAnimations().length === 1 && art.getAnimations().length >= 2
      && turnDuration() === 700, 'leaving starts sliding, the 700 ms return turn, and fading together');
    await until(() => card.hidden && getComputedStyle(art).opacity === '0.15', 'card closes and the mark fades');
    logo.click();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true, cancelable: true }));
    check(card.hidden && document.activeElement === logo, 'Escape cancels opening and restores focus');
  } finally { Theme.set(initialTheme); graph.onHide(); graph.unmount(); host.remove(); }
}

async function versionCardCases() {
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;inset:0';
  let updateVersion;
  const mark = installVbdMark(host, {
    watchKernelVersion(fn) { updateVersion = fn; fn(null); return () => { updateVersion = null; }; },
  });
  const card = host.querySelector('.vbd-about');
  const version = card.querySelector('.vbd-about__version');
  const subtitle = card.querySelector('.vbd-about__subtitle');
  const initialTheme = Theme.get();
  try {
    check(version.hidden, 'the version row is collapsed until the server supplies a version');
    host.querySelector('button').click();
    await until(() => !card.hidden, 'the version card is open');
    updateVersion('0.1.23');
    for (const [theme, lang, label] of [['dark', 'en', 'Version'], ['light', 'ru', 'Версия']]) {
      Theme.set(theme);
      Lang.choose(lang);
      const style = getComputedStyle(version);
      check(!version.hidden && version.textContent === label + ': 0.1.23', `${theme} card has a localized version`);
      check(version.previousElementSibling === card.querySelector('h2') && version.nextElementSibling === subtitle
        && parseFloat(style.fontSize) < parseFloat(getComputedStyle(subtitle).fontSize)
        && style.opacity === '0.75', `${theme} version is between the heading and description, smaller and at 75 percent`);
    }
    updateVersion('0.1.24');
    check(version.textContent === 'Версия: 0.1.24', 'a new backend version updates the open card');
    updateVersion(null);
    check(getComputedStyle(version).display === 'none', 'switching away from the backend collapses the version row');
  } finally { mark.destroy(); host.remove(); Theme.set(initialTheme); Lang.choose('en'); }
  check(updateVersion === null, 'the version subscription is removed with the card');
}

async function splitterCases() {
  const router = createInputRouter(window), source = router.connect();
  setInputPort(document, router.port);
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;left:8px;top:8px;width:600px;height:110px;z-index:10000';
  Registry.defineView('split-test', {factory: () => ({mount() {}, unmount() {}})});
  const layout = createLayout(host, {type:'split', children: [0,1,2,3].map(i => ({
    key:'c' + i, collapsible:true, node:{type:'view', view:'split-test'},
  }))});
  const a = source.pointer(0), b = source.pointer(1), c = source.pointer(2);
  const bars = [...host.querySelectorAll('.ctrl-splitter')];
  try {
    await frame(); await frame();
    const widths = () => [...host.querySelectorAll('.app-split__cell')].map(n => n.getBoundingClientRect().width);
    const before = widths();
    const x = bars.map(n => n.getBoundingClientRect().left + 3);
    const send = (device, type, clientX) => device.send({
      type, clientX, clientY:50, button:0, buttons:type === 'pointerup' ? 0 : 1,
    });
    check(send(a,'pointerdown',x[0]) && !send(b,'pointerdown',x[1]) && send(c,'pointerdown',x[2]),
      'adjacent splitters exclude a shared cell, disjoint pairs stay independent');
    send(a,'pointermove',x[0] + 30);
    send(c,'pointermove',x[2] - 25);
    await frame(); await frame();
    const after = widths();
    check([30,-30,-25,25].every((d,i) => Math.abs(after[i] - before[i] - d) < 1),
      'parallel divider moves preserve each pair total');
    layout.setCollapsed('c0', true);
    check(router.captures === 1 && !send(a,'pointerup',x[0]) && send(c,'pointerup',x[2]),
      'collapsing a cell releases its own divider only');
  } finally { layout.destroy(); router.dispose(); setInputPort(document,null); host.remove(); }
}

async function focusCases() {
  const router = createInputRouter(window, null, Tooltip.track);
  setInputPort(document, router.port);
  const host = document.body.appendChild(document.createElement('div'));
  host.style.cssText = 'position:fixed;left:8px;top:8px;width:340px;height:340px;z-index:10000';
  const box = host.appendChild(document.createElement('div'));
  box.style.height = '260px';
  const items = ['a','b','c','d'].map(id => ({ id, kind: 'file', level: 0, data: {label: id} }));
  const actions = [], batches = [], legacy = [];
  const menuActions = [];
  const tree = new TreeView({ host: box, items, onActivate: (_, id) => actions.push(id),
    onContextMenu: (_, id, at) => ContextMenu.open({ pointerKey:at.event.pointerId, x:at.x, y:at.y,
      items:[{id:'branch', label:'Branch ' + id, items:[{id:'run', label:'Run ' + id}]}],
      onSelect: cmd => menuActions.push([id, cmd]) }),
    onHover: (_, id, key) => Bus.hover(key, id ? {kind:'activity', id} : null, 'focus-tree') });
  tree.node.style.boxSizing = 'border-box';
  const field = TextField.lease(), button = Button.lease();
  field.mount(host, {}); button.mount(host, {label:'Action', onClick: () => actions.push('button')});
  const src = router.connect(), p = src.pointer(1), q = src.pointer(2);
  const kp = src.keyboard(1), kq = src.keyboard(2);
  kp.bind(p); kq.bind(q);
  const row = id => box.querySelector('[data-rowid="' + id + '"]');
  const send = (device, type, el) => {
    const r = el.getBoundingClientRect();
    return device.send({type, clientX:r.left + r.width / 2, clientY:r.top + r.height / 2,
      buttons:type === 'pointerdown' ? 1 : 0, button:0});
  };
  const off = Bus.watchHovers(batch => batches.push(batch));
  const unwatch = Bus.watch('hovered', v => legacy.push(v?.id ?? null));
  try {
    await until(() => row('d')?.getBoundingClientRect().height > 10, 'tree rows mounted');
    field.focus();
    Tooltip.attach(field.node, 'First'); Tooltip.attach(button.node, 'Second');
    send(p,'pointermove',field.input); send(q,'pointermove',button.node);
    await until(() => Tooltip.isVisible(p.key) && Tooltip.isVisible(q.key), 'independent tooltip timers');
    check(document.querySelectorAll('.ctrl-tooltip').length === 2, 'two tooltip targets');
    send(q,'pointermove',field.input);
    check(document.querySelectorAll('.ctrl-tooltip').length === 1 && Tooltip.isVisible(q.key), 'one tooltip per shared target');
    Tooltip.detach(field.node); Tooltip.detach(button.node);
    send(p, 'pointermove', row('c')); send(p, 'pointermove', row('a')); send(q, 'pointermove', row('b'));
    await until(() => batches.length && row('b').hasAttribute('data-hover-ext'), 'two tree hovers');
    check(batches[0].length === 2 && legacy.join() === 'b' && row('a').hasAttribute('data-hover-ext'),
      'one hover change per pointer and one legacy event in a frame');
    send(p,'pointerdown',row('a')); send(q,'pointerdown',row('b'));
    const cursors = () => [...document.querySelectorAll('.input-cursor')];
    check(cursors().length === 2 && cursors().every(c => c.hasAttribute('data-held') && getComputedStyle(c).pointerEvents === 'none')
      && cursors()[0].textContent !== cursors()[1].textContent, 'independent cursors identify captures without catching input');
    send(q,'pointerup',row('b')); send(p,'pointerup',row('a'));
    check(tree.focusedBy().length === 2 && field.hasFocus() && tree.getSelected().id === 'a',
      'two tree foci preserve native keyboard focus, both clicks accepted');
    kp.send({type:'keydown',code:'End'}); kq.send({type:'keydown',code:'ArrowDown'});
    check(tree.current(p.key).id === 'd' && tree.current(q.key).id === 'c' && tree.getSelected().id === 'a',
      'independent keyboard navigation does not change application selection');
    kp.send({type:'keydown',code:'ContextMenu'});
    kq.send({type:'keydown',code:'F10',shiftKey:true});
    check(ContextMenu.isOpen(p.key) && ContextMenu.isOpen(q.key) && field.hasFocus(),
      'two context menus, native focus unchanged');
    kp.send({type:'keydown',code:'ArrowRight'});
    kq.send({type:'keydown',code:'Escape'});
    check(ContextMenu.isOpen(p.key) && !ContextMenu.isOpen(q.key), 'Escape closes only the addressed menu');
    kp.send({type:'keydown',code:'Enter'});
    check(!ContextMenu.isOpen(p.key) && JSON.stringify(menuActions) === '[["d","run"]]' &&
      tree.hasFocus(p.key) && tree.hasFocus(q.key), 'submenu command returns to its own tree row');
    send(p,'pointerdown',field.input); send(p,'pointerup',field.input);
    check(!tree.hasFocus(p.key) && tree.hasFocus(q.key) && tree.hasAnyFocus() && field.hasFocus(p.key),
      'one pointer leaves the tree for a field');
    await until(() => Bus.hovers().length === 1, 'one hover survives');
    check(Bus.hovers()[0].key === q.key && row('b').hasAttribute('data-hover-ext'), 'other pointer keeps its row');
    tree.setItems([items[2],items[1],items[3]]);
    kq.send({type:'keydown', code:'Enter'});
    check(actions.join() === 'c', 'row identity survives reorder');
    kq.send({type:'keydown',code:'ContextMenu'});
    q.close();
    check(!ContextMenu.isOpen(q.key) && cursors().length === 1, 'disconnect removes only its own cursor and menu');
    await until(() => !Bus.hovers().length, 'last hover released');
    check(!tree.hasAnyFocus() && field.hasFocus(p.key) && legacy.at(-1) === null, 'disconnect only removes its own focus');
    send(p,'pointerdown',button.node); send(p,'pointerup',button.node);
    check(button.hasFocus(p.key) && field.hasFocus() && actions.join() === 'c,button', 'single activation with independent focus');
    const dialog = host.appendChild(document.createElement('dialog'));
    dialog.showModal();
    check(!kp.send({type:'keydown',code:'Enter'}) && !button.hasFocus(p.key), 'modal blocks background keyboard delivery');
    dialog.close();
    const touch = src.pointer(3, {pointerType:'touch'});
    send(touch,'pointerdown',field.input); send(touch,'pointerup',field.input);
    check(!field.hasFocus(touch.key) && cursors().length === 1, 'touch leaves no cursor or logical focus');
    tree.focus(p.key); tree.onHide();
    check(!tree.hasAnyFocus() && router.captures === 0, 'hiding a tree releases its focus and presses');
    const area = TextArea.lease(), another = src.pointer(4);
    area.mount(host, {value:'editing'});
    try {
      for (const ctrl of [field, area]) {
        ctrl.focus();
        ctrl.focus(p.key); ctrl.focus(another.key);
        ctrl.blur(); ctrl.blur(p.key);
        check(Capture.isHeld(ctrl.node) && ctrl.hasFocus(another.key), 'last logical focus still protects editor');
        ctrl.update({value:'external'});
        const editor = ctrl.node.querySelector('input,textarea');
        check(editor.value !== 'external', 'external update cannot overwrite a held field');
        ctrl.blur(another.key);
        check(!Capture.isHeld(ctrl.node), 'last blur releases editor');
        ctrl.focus(p.key); ctrl.unmount();
        check(!Capture.isHeld(ctrl.node) && !ctrl.hasFocus(p.key), 'unmount clears logical holds');
        ctrl.mount(host, {value:'fresh'});
        check(editor.value === 'fresh', 'reused editor accepts next binding');
      }
    } finally { TextArea.release(area); }
  } finally {
    Tooltip.detach(field.node); Tooltip.detach(button.node);
    off(); unwatch(); src.close(); tree.destroy(); TextField.release(field); Button.release(button);
    setInputPort(document, null); router.dispose(); host.remove();
  }
}

// Tab обрабатывает сам браузер. Стенд посылает настоящую клавишу через CDP.
globalThis.nativeTabStand = () => {
  const router = createInputRouter(window);
  setInputPort(document, router.port);
  const host = document.body.appendChild(document.createElement('div'));
  const src = router.connect(), p = src.pointer(1);
  const tree = new TreeView({host, items:[]}), field = TextField.lease(), button = Button.lease();
  field.mount(host, {}); button.mount(host, {label:'Action', onClick() {}});
  tree.focus(); button.focus(p.key);
  globalThis.focusTrace = () => [tree.hasFocus(), field.hasFocus(), button.hasFocus(), button.hasFocus(p.key)];
  globalThis.finishTabStand = () => {
    src.close(); tree.destroy(); TextField.release(field); Button.release(button);
    setInputPort(document, null); router.dispose(); host.remove();
  };
};

defineLanguages(); Lang.choose('en');
globalThis.contentTestDone = (async () => {
  await composerCases(); await clockCases(); headerTitleCases(); windowCameraCases(); await graphCases(); firstAgentCameraCases(); await linkLifecycleCases(); await graphControlsCases();
  await versionCardCases();
  await focusCases();
  await splitterCases();
})()
  .then(() => ({ ok: true, results, measurements }), error => ({ ok: false, error: error.stack, results, measurements }))
  .then(value => { document.querySelector('#results').textContent = JSON.stringify(value); return value; });
