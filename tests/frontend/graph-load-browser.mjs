// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Прогон живёт в собственном документе. Никаких двух версий в продукте.
const query = new URLSearchParams(location.search);
const quick = query.has('quick');
const duration = quick ? 1800 : 60000;
const nextFrame = () => new Promise(resolve => requestAnimationFrame(resolve));
const percentile = (a, q) => a.slice().sort((x, y) => x - y)[Math.ceil(q * a.length) - 1];
const median = a => percentile(a, 0.5);

async function setup(mode) {
  const base = (mode === 'baseline' ? '/baseline' : '/static') + '/vendor/engine/';
  const manifest = await fetch(base + 'SCRIPTS.txt');
  if (!manifest.ok) throw Error('Missing engine ' + base);
  for (const path of (await manifest.text()).trim().split('\n')) {
    const script = document.createElement('script');
    script.src = base + path.trim();
    await new Promise((ok, no) => {
      script.onload = ok;
      script.onerror = () => no(Error(script.src));
      document.head.append(script);
    });
  }
  const router = mode === 'baseline' ? null : (await import('/static/src/core/input-router.js')).createInputRouter(window);
  const host = document.querySelector('#graph');
  const engine = Intergentum.graph.createEngine({inputPort: router?.port, autoRun: false, startScenario: false,
    hostLifecycle: true, config: {accessValidator: false, debugMode: false, debugHud: false, cameraStartOnGui: false, assetsBase: base + 'assets/'}});
  engine.attach(host);
  const {demiurge: d, universe: u, camera} = engine;
  let body;
  for (let r = 0; r < 750; r++) {
    const roomId = d.spawnRoom({activityId: 'room-' + r, instant: true});
    for (let j = 0; j < 39; j++) {
      const i = d.spawn({preset: 'agent', roomId, instant: true, activityId: r + '-' + j});
      if (r === 375 && !j) body = i;
    }
  }
  if (u.count !== 30000) throw Error('World size ' + u.count);
  for (let n = 0; n < 150; n++) engine.step(1 / 60);
  const r = engine.screenRectOf(body);
  const center = camera.screenToWorld(r.x + r.w / 2, r.y + r.h / 2, {});
  engine.flyToPoint(center.x, center.y, 0, 1);
  engine.step(1 / 60);
  const card = engine.dom.cards.get(body);
  if (!card?.isConnected) throw Error('Agent missing at ' + JSON.stringify(engine.screenRectOf(body)));
  return {engine, router, card, host, body};
}

async function trial(mode) {
  const {engine, router, card, host, body} = await setup(mode);
  const {stats} = engine.director;
  const varying = mode === 'varying';
  const source = mode === 'streams' || varying ? router.connect() : null;
  const hz = varying ? 500 : source ? 1000 : 125;
  const rect = engine.screenRectOf(body), start = card.getBoundingClientRect();
  const edges = varying ? ['right', 'left', 'bottom', 'top'] : source ? ['left', 'right'] : ['right'];
  const pointers = edges.map((edge, id) => {
    const vertical = edge === 'bottom' || edge === 'top';
    const center = vertical ? rect.x + rect.w / 2 : rect.y + rect.h / 2;
    const origin = vertical ? (edge === 'top' ? rect.y + 2 : rect.y + rect.h - 2)
      : (edge === 'left' ? rect.x + 2 : rect.x + rect.w - 2);
    const pointer = source?.pointer(id);
    const rate = {right: 0.0027, left: 0.0039, bottom: 0.0021, top: 0.0034}[edge];
    return {edge, origin, pos: origin, rate,
      send(type) {
        const sample = {clientX: vertical ? center : this.pos, clientY: vertical ? this.pos : center,
          button: type === 'pointermove' ? -1 : 0, buttons: type === 'pointerup' ? 0 : 1};
        if (pointer) {
          if (!pointer.send({type, ...sample})) throw Error('Refused ' + type + ' at ' + edge);
        } else {
          host.dispatchEvent(new PointerEvent(type, {bubbles: true, cancelable: true, pointerId: 1, pointerType: 'mouse', ...sample}));
        }
      }};
  });
  const hands = varying ? pointers.slice(0, 1) : pointers;
  for (const hand of hands) hand.send('pointerdown');
  if (stats.жестов !== hands.length) throw Error('Missed edge ' + JSON.stringify({rect, start, stats}));
  async function measure(ms, responses) {
    const before = {...stats};
    let sent = 0, pending = 0, maxQueue = 0, inputMs = 0, maxError = 0;
    const work = [], delays = [], received = [], intervals = [];
    const inputs = [], ticks = [], reads = [];
    const origin = performance.now();
    let last = origin;
    // Отсчёты имеют равномерные плановые сроки. После задержки досылаем все
    // просроченные движения, включая время ожидания в задержку ответа.
    function pump() {
      const now = performance.now();
      const due = Math.floor(Math.min(now - origin, ms) * hz / 1000);
      maxQueue = Math.max(maxQueue, (due - sent) * hands.length);
      while (sent < due) {
        const t = ++sent * 1000 / hz;
        for (const h of hands) {
          h.pos = h.origin + 34 * Math.sin(t * h.rate);
          const skipped = stats.moveДроссель;
          const arrival = performance.now();
          h.send('pointermove');
          if (stats.moveДроссель === skipped) {
            h.due = origin + t;
            h.arrival = arrival;
            h.expected = start[h.edge] + h.pos - h.origin;
            pending++;
          }
        }
      }
      inputMs += performance.now() - now;
    }
    let failure;
    const timer = setInterval(() => {
      try { pump(); } catch (e) { failure = e; clearInterval(timer); }
    }, 4);
    try {
      while (last - origin < ms) {
        await nextFrame();
        if (failure) throw failure;
        const now = performance.now();
        intervals.push(now - last);
        last = now;
        pump();
        const tick = performance.now();
        engine.frame(tick);
        const written = performance.now();
        const box = card.getBoundingClientRect();
        const end = performance.now();
        inputs.push(inputMs);
        ticks.push(written - tick);
        reads.push(end - written);
        work.push(end - tick + inputMs);
        inputMs = 0;
        if (!card.isConnected) throw Error('Detached card');
        for (const h of hands) if (h.due) {
          delays.push(end - h.due);
          received.push(end - h.arrival);
          maxError = Math.max(maxError, Math.abs(box[h.edge] - h.expected));
          h.due = null;
        }
      }
    } finally { clearInterval(timer); }
    const raw = stats.move - before.move;
    if (raw !== Math.floor(ms * hz / 1000) * hands.length || !delays.length || maxError > 1.1) {
      throw Error('Movement mismatch ' + JSON.stringify({raw, maxError, delays: delays.length, start, rect, end: card.getBoundingClientRect(), stats}));
    }
    const merged = pending - delays.length;
    if (router && merged !== stats.moveОбъединено - before.moveОбъединено) throw Error('Coalescing mismatch');
    if (responses) responses.push(...received);
    return {mode, hz, frames: work.length, raw, throttled: raw - pending, merged,
      representatives: delays.length, writes: stats.moveПрименено - before.moveПрименено, maxError,
      input95: percentile(inputs, 0.95), tick95: percentile(ticks, 0.95), read95: percentile(reads, 0.95),
      p95: percentile(work, 0.95), worst: Math.max(...work), longTasks: work.filter(v => v > 50).length,
      maxQueue, due95: percentile(delays, 0.95), response95: percentile(received, 0.95), late: received.filter(v => v > 2000 / 60).length,
      gap95: percentile(intervals, 0.95), worstGap: Math.max(...intervals)};
  }
  await measure(quick ? 1200 : 5000);
  let result;
  if (varying) {
    // Первый край удерживается всю минуту. Остальные присоединяются и
    // отпускаются без сброса мира, прогрева или перезапуска первого захвата.
    const phases = [1, 2, 4, 3, 2, 1], parts = [], responses = [];
    for (const count of phases) {
      while (hands.length < count) {
        const next = pointers[hands.length];
        next.send('pointerdown');
        hands.push(next);
      }
      while (hands.length > count) hands.pop().send('pointerup');
      if (router.captures !== count) throw Error('Capture mismatch ' + router.captures);
      parts.push({count, ...await measure(duration / phases.length, responses)});
    }
    // Каждый итоговый отсчёт имеет одинаковый вес, независимо от числа
    // одновременно удерживаемых краёв и количества кадров в отрезке.
    result = {mode, parts, response95: percentile(responses, 0.95),
      representatives: responses.length, late: responses.filter(v => v > 2000 / 60).length};
  } else result = await measure(duration);
  result.cards = engine.dom.cards.size;
  result.rooms = engine.dom.roomEls.size;
  result.ph = {...engine.telemetry.ph};
  for (const h of hands) h.send('pointerup');
  engine.step(1 / 60);
  if (stats.upВызовов !== pointers.length || stats.upХолостых || router?.captures) throw Error('Release mismatch');
  source?.close();
  // Вне интервала измерения. После отпускания даём пружинам до четырёх
  // секунд модельного времени. Первый тихий такт может предшествовать перекладке.
  if (mode !== 'baseline') {
    const u = engine.universe, maxSteps = 4 * 60;
    let steps = 0;
    while (steps < maxSteps && engine.idleState(performance.now()).minIntervalSec < engine.cfg.idleMaxSec) {
      engine.step(1 / 60);
      steps++;
    }
    if (u.activeCount || u.relaxCount || engine.idleState(performance.now()).minIntervalSec < engine.cfg.idleMaxSec) {
      throw Error('Graph still moving after release ' + JSON.stringify({steps, moving: u.activeCount, appearance: u.relaxCount}));
    }
    result.idleSteps = steps;
  }
  router?.dispose();
  engine.detach();
  return result;
}

async function run() {
  const results = [];
  async function one(mode) {
    const frame = document.createElement('iframe');
    const q = new URLSearchParams(query);
    q.set('mode', mode);
    frame.src = '?' + q;
    try {
      await new Promise(resolve => { frame.onload = resolve; document.body.append(frame); });
      const result = await frame.contentWindow.trialResult;
      window.progress = result;
      if (!result || result.error) throw Error(result?.error || 'No trial');
      results.push(result);
    } finally { frame.remove(); }
  }
  const varying = query.has('varying');
  await one(varying ? 'varying' : 'streams');
  const timely = results[0].response95 <= 2000 / 60;
  if (varying || query.has('streams')) return {ok: quick || timely, quick, results};
  for (let i = 0; i < (quick ? 1 : 5); i++) {
    for (const m of i % 2 ? ['current', 'baseline'] : ['baseline', 'current']) await one(m);
  }
  const score = mode => median(results.filter(r => r.mode === mode).map(r => r.p95));
  const baseline = score('baseline'), current = score('current'), limit = baseline * 1.1 + 0.5;
  const ok = quick || (current <= limit && timely);
  return {ok, quick, browser: navigator.userAgent, baseline, current, limit, results};
}

if (query.has('mode')) {
  window.trialResult = trial(query.get('mode')).catch(e => ({error: e.stack}));
} else {
  run().catch(e => ({ok: false, error: e.stack})).then(value => { window.contentTestDone = value; });
}
