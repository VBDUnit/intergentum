// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Браузерная интеграция: настоящий Worker → зеркало → binding → тики/DOM движка.
import { Clock } from '../../modules/gui/frontend/src/core/clock.js';
import { createMirror } from '../../modules/gui/frontend/src/mirror/mirror.js';
import { createCommands } from '../../modules/gui/frontend/src/link/commands.js';
import { createGraphBinding } from '../../modules/gui/frontend/src/views/graph/graph-binding.js';
import { graphWaves } from './graph-waves-browser.mjs';
import { testGraphPriority } from './graph-priority-browser.mjs';
import { testGraphReplacement } from './graph-replacement-browser.mjs';
import { testMarkerInsets } from './marker-insets-browser.mjs';
import { testRecorderTab, testRecordingCatalog } from './recorder-tab-browser.mjs';
const result = document.createElement('pre'); result.id = 'result'; document.body.append(result);
const errors = [];
window.addEventListener('error', (e) => errors.push(e.message));
window.addEventListener('unhandledrejection', (e) => errors.push(String(e.reason)));
const check = (v, message) => { if (!v) throw new Error(message); };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const until = async (fn) => { for (let n = 0; n < 400; n++) { if (fn()) return; await sleep(25); } throw new Error('timeout'); };
try {
  testGraphPriority(check);
  const host = document.querySelector('#app'); host.style.cssText = 'width:1000px;height:700px;position:relative';
  const engine = Intergentum.graph.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true,
    config: { debugHud: false, assetsBase: '/modules/gui/frontend/vendor/engine/assets/' } });
  engine.attach(host);
  const mirror = createMirror(), commands = createCommands(mirror), binding = createGraphBinding(engine, mirror);
  window.rewindDebug = () => ({ state: mirror.worldView.state, log: mirror.log.slice(-8), binding: binding.stats });
  Clock.add({ name: 'test-graph', order: 30, nextDueMs: () => 0,
    tick(now) { binding.flush(); engine.frame(now); } });
  mirror.start({ kind: 'mock', scenario: 'calm', seed: 7, streaming: 'changed', periodMs: 8 });
  await until(() => mirror.liveCount > 0);
  const tab = { module: 'timeline_demo', tab: 'timeline' };
  await commands.send('custom_tab_event', { ...tab, event: 'opened' });
  await sleep(1200);
  const publications = [];
  mirror.worldView.watch((s) => { if (s.phase === 'published') publications.push(s.intent); });
  async function seek(position, op = 'seek') {
    const intent = mirror.worldView.begin(); binding.holdAnimation();
    const r = await commands.send('custom_tab_call', { ...tab, op, args: { position }, world_view_intent: intent });
    check(r.status === 'done', 'команда отклонена');
    return intent;
  }
  let intent = await seek(undefined, 'watch');
  await until(() => mirror.worldView.state.phase === 'ready' && mirror.worldView.state.intent === intent);
  const base = mirror.worldView.state.shown.position;
  for (let round = 0; round < 5; round++) {
    const before = publications.length;
    const burst = [base, base - 1, base, base - 2, base - 1, base].map((p) => seek(Math.max(0, p)));
    const issued = await Promise.all(burst); intent = issued.at(-1);
    await until(() => mirror.worldView.state.phase === 'ready' && mirror.worldView.state.intent === intent);
    check(publications.slice(before).every((v) => v === intent), 'показана обогнанная цель');
    await sleep(100);
    const ids = [], u = engine.universe, d = engine.demiurge;
    for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && !d._isDissolving(i)) ids.push(d.meta[i].activityId);
    check(ids.length === new Set(ids).size, 'двойники в реальных телах движка');
    check(ids.length === mirror.byId.size, 'состав тел отличается от показанной модели');
    check(binding.stats.lost === 0 && binding.stats.undissolved === 0, 'потерянные/неудаляемые тела');
  }
  check(errors.length === 0, errors.join('\n'));
  await testGraphReplacement(check);
  const waves = await graphWaves(check, { gestures: true });
  check(waves.maxHeld > 0, 'test requires pinned beads');
  await graphWaves(check, { animated: false, orientation: 'h', links: true, theme: 'light', pins: false });
  await testMarkerInsets(check);
  await testRecorderTab(check);
  await testRecorderTab(check, true);
  await testRecordingCatalog(check);
  check(errors.length === 0, errors.join('\n'));
  result.textContent = 'PASS: worker, latest intent, mirror; layout waves and links; stock engine reset, nested rooms, captions, DOM edges, 1000/10000 bodies; marker insets; 30 rapid seeks; native + sandbox recorder button readiness/spinner/error';
} catch (e) { result.textContent = 'FAIL: ' + e.stack + '\n' + errors.join('\n') + '\n' + JSON.stringify(window.rewindDebug?.()); }
window.rewindTestDone = result.textContent;
