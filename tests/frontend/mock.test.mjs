// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Макет потока → настоящие кадры → применитель → модель. Сверка модели с миром макета после сотен кадров.
// Запуск: node tests/frontend/mock.test.mjs [сценарий …]
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { createWorld, chunkText, takeChanges, AF, CHUNK, BODY } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';

const names = process.argv.slice(2).length ? process.argv.slice(2) : ['calm', 'busy', 'storm', 'longfeeds', 'stress30k'];
let failed = 0;

for (const scenario of names) {
  for (const streaming of scenario === 'calm' ? ['changed', 'appended'] : ['changed']) {
    const frames = [];
    const src = createMockSource({ scenario, seed: 7, manual: true, streaming });
    await src.start((u8) => frames.push(u8));
    const w = createWorld();
    let applyMs = 0, iMs = 0, maxP = 0, tails = 0, bytes = 0;
    const N = scenario === 'stress30k' ? 60 : 400;
    for (let i = 0; i < N; i++) {
      if (i > 0) src.pump();
      const u8 = frames.shift();
      bytes += u8.length;
      const t0 = performance.now();
      const r = await applyFrameBytes(w, u8);
      const dt = performance.now() - t0;
      if (!r.ok) { failed++; console.log('FAIL кадр не применён', r); break; }
      if (r.anomalies && r.anomalies.length) { failed++; console.log('FAIL аномалии', r.anomalies.slice(0, 3)); }
      if (r.kind === 'I') iMs = dt; else { applyMs += dt; maxP = Math.max(maxP, dt); }
      const ch = takeChanges(w);
      tails += ch.msgFlags.filter((f) => f & 4).length;
    }
    // сверка
    const mock = src.debugWorld();
    const problems = [];
    let alive = 0;
    for (let a = 0; a < w.A.top; a++) if (w.A.used[a] && (w.A.flags[a] & AF.ALIVE)) alive++;
    if (alive !== mock.size) problems.push(`живых ${alive}, у макета ${mock.size}`);
    let checked = 0;
    for (const m of mock.values()) {
      const a = w.byId.get(m.id);
      if (a === undefined) { problems.push(`нет ${m.id}`); continue; }
      if (m.kind === 'room' && m.rootId) continue;
      const feed = w.A.feed[a];
      if (feed.length !== m.feed.length) { problems.push(`${m.id}: лента ${feed.length} ≠ ${m.feed.length}`); continue; }
      for (let i = 0; i < feed.length; i++) {
        const mine = w.M.chunks[feed[i]];
        const want = m.feed[i].chunks;
        const texts = mine.filter((c) => w.C.kind[c] === CHUNK.TEXT).map((c) => chunkText(w, c)).join('|');
        const wantT = want.filter((c) => c.kind === 'text').map((c) => c.text).join('|');
        if (texts !== wantT) { problems.push(`${m.id}#${i}: текст расходится`); break; }
        const bins = mine.filter((c) => w.C.kind[c] === CHUNK.BINARY);
        if (bins.length !== want.filter((c) => c.kind === 'bin').length) problems.push(`${m.id}#${i}: вложения`);
        for (const c of bins) if (w.B.state[w.C.body[c]] !== BODY.DEFERRED) problems.push('тело не заглушка');
        checked++;
      }
    }
    let ghosts = 0;
    for (let a = 0; a < w.A.top; a++) if (w.A.used[a] && !(w.A.flags[a] & AF.ALIVE)) ghosts++;
    const s = src.stats();
    console.log(`${problems.length ? 'FAIL' : 'ok  '} ${scenario}/${streaming}: ${N} кадров, ${(bytes / 1024).toFixed(0)} КБ; `
      + `I ${iMs.toFixed(1)} мс; P среднее ${(applyMs / (N - 1)).toFixed(2)} мс, макс ${maxP.toFixed(1)} мс; `
      + `живых ${alive}, узелков ${ghosts}, сообщений ${w.M.live}, чанков ${w.C.live}, арена ${(w.arena.top / 1024).toFixed(0)} КБ; `
      + `хвостов ${tails}; сверено сообщений ${checked}; вырожденных ${s.degenerate}`);
    if (problems.length) { failed++; console.log('     ' + problems.slice(0, 5).join('\n     ')); }
    src.stop();
  }
}
console.log(failed ? `\n${failed} fail` : '\nвсё ok');
process.exitCode = failed ? 1 : 0;
