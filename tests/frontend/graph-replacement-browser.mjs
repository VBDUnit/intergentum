// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Оснастка: настоящий движок, его такты и DOM; кадры 078, привязка и оформление GUI.
import { createGraphBinding } from '../../modules/gui/frontend/src/views/graph/graph-binding.js';
import { createCaptions } from '../../modules/gui/frontend/src/views/graph/caption.js';
import { buildSnapshot } from '../../modules/gui/frontend/src/views/activities/activity-tree-view.js';
import { Lang } from '../../modules/gui/frontend/src/core/lang/index.js';
import { defineLanguages } from '../../modules/gui/frontend/src/lang/index.js';
import { createWorld, takeChanges } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';
import { NOTICE } from '../../modules/gui/frontend/src/stream/command/schema.js';

export async function testGraphReplacement(check) {
  defineLanguages();
  const initialLanguage = Lang.choice();
  const host = document.createElement('div');
  host.style.cssText = 'width:1000px;height:700px;position:relative'; document.body.append(host);
  const engine = Intergentum.graph.createEngine({ autoRun: false, startScenario: false, hostLifecycle: true,
    config: { debugHud: false, accessValidator: true, enableAnimations: false,
      assetsBase: '/modules/gui/frontend/vendor/engine/assets/' } });
  engine.attach(host);
  let w = createWorld();
  const A = { cap: 0 }, watchers = new Set(), notices = new Set();
  const mirror = { A, get byId() { return w.byId; }, look: { link_len_mul: 1.2 },
    watch(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    listen(type, fn) { if (type === 'notice') notices.add(fn); return () => notices.delete(fn); }, freed() {} };
  const binding = createGraphBinding(engine, mirror), captions = createCaptions(engine, binding, mirror);
  const u = engine.universe, d = engine.demiurge;
  const header = (n) => B.header({ kind: 'I', number: n, base: null, timeUs: n });
  const activity = (id, kind, room, emitter, meta = B.meta()) => B.activity({ id, kind, room, emitter, meta, rootId: kind === 'room' ? (id === 'room' ? 'parent' : 'child') : null, createdUs: 1 });
  const decoration = B.meta([['global', 'gui.caption_override', null, 'custom'],
    ['local', 'gui.caption', 'gui', 'CUSTOM CAPTION'], ['global', 'gui.caption_progress', null, 50]]);
  const scene = (decorated, many = 0) => [activity('room', 'room', null, null),
    activity('parent', 'agent', 'room', 'room', decorated ? decoration : B.meta()),
    activity('nested', 'room', 'room', 'parent'), activity('child', 'agent', 'nested', 'nested'),
    ...Array.from({ length: many }, (_, k) => activity(`tool${k}`, 'tool', 'nested', k < 8 ? 'child' : `tool${Math.floor((k - 8) / 8)}`))];
  let serial = 0;
  async function replace(records) {
    w = createWorld();
    check((await applyFrameBytes(w, encodeBlock([header(++serial), ...records]))).ok, 'I frame');
    const changes = takeChanges(w);
    Object.assign(A, w.A, { present: w.A.used,
      meta: w.A.meta.map((m) => m ? [...m.values()].map((v) => [v.area, v.name, v.owner, v.value]) : []) });
    for (const fn of watchers) fn({ world: true, resets: true, created: changes.acts, attr: [], died: [], gone: [] });
    // Порядок production graph-view: очередь → оформление → полный кадр. Ещё такт — оформление новых тел.
    for (let n = 0; n < 4; n++) { binding.flush(); captions.sync(); engine.step(1 / 60); }
    check(engine.debug.check().length === 0, 'engine invariants: ' + JSON.stringify(engine.debug.check()));
    check(!u._halted && !u.stats.nanTrap, 'lifecycle/NaN guard');
    check(binding.stats.lost === 0 && binding.stats.undissolved === 0, 'lost or undissolved bodies');
    const ids = [];
    for (let i = 0; i < u.count; i++) if (u.flags[i] & 1) {
      ids.push(d.meta[i].activityId);
      const fact = [0, 0], target = [0, 0];
      Intergentum.graph.math.getWorldPos(u, i, fact); Intergentum.graph.math.localTargetToWorld(u, i, target);
      check([...fact, ...target].every(Number.isFinite), 'non-finite world coordinates');
    }
    check(ids.length === w.byId.size && new Set(ids).size === ids.length, 'projection body set');
    for (let e = 0; e < engine.dom.edgeEls.length; e++) if (engine.dom.edgeEls[e]?.parentNode) {
      check(e < u.edgeCount && u.edgeSrc[e] >= 0 && u.edgeDst[e] >= 0, 'orphan DOM edge');
      check((u.flags[u.edgeSrc[e]] & 1) && (u.flags[u.edgeDst[e]] & 1), 'DOM edge to missing body');
    }
  }
  try {
    await replace([...scene(false), activity('left', 'agent', 'room', 'parent'), activity('right', 'agent', 'room', 'parent')]);
    engine.setLinks([['left', 'right']]);
    const left = binding.nodeOfActivity('left'), right = binding.nodeOfActivity('right');
    const separation = () => {
      const a = [0, 0], b = [0, 0];
      engine.step(1 / 60);
      Intergentum.graph.math.localTargetToWorld(u, left, a);
      Intergentum.graph.math.localTargetToWorld(u, right, b);
      return Math.hypot(a[0] - b[0], a[1] - b[1]);
    };
    const setLength = value => {
      for (const fn of notices) fn({ kind: NOTICE.LOOK, value: { link_len_mul: value } });
    };
    check(engine.cfg.linkLenMul === 1.2, 'graph applies retained initial distance');
    const far = separation();
    setLength(1);
    const near = separation();
    check(engine.cfg.linkLenMul === 1 && near < far, 'live distance setting recalculates positions: ' + near + ' / ' + far);
    setLength(0);
    check(engine.cfg.linkLenMul === 1, 'graph rejects an invalid distance');
    setLength(1.2);
    check(separation() > near, 'setting reset recalculates positions');
    check(binding.nodeOfActivity('left') === left && binding.nodeOfActivity('right') === right, 'same nodes after changes');
    engine.setLinks([]);

    await replace(scene(true, 20));
    check(d.meta[binding.nodeOfActivity('parent')].kind === 'CUSTOM CAPTION', 'initial caption');
    const camera = engine.getCamera();
    for (let i = 0; i < 8; i++) {
      await replace(scene(true, i % 2 ? 20 : 0));
      check(d.meta[binding.nodeOfActivity('parent')].kind === 'CUSTOM CAPTION', 'caption after reset');
      check(d.meta[binding.nodeOfActivity('parent')].progress === 0.5, 'progress after reset');
      check(JSON.stringify(engine.getCamera()) === JSON.stringify(camera), 'camera changed by replacement');
    }
    await replace(scene(false));
    check(d.meta[binding.nodeOfActivity('parent')].progress == null, 'stale progress');
    check(d.meta[binding.nodeOfActivity('parent')].kind !== 'CUSTOM CAPTION', 'stale caption');

    const agentId = 'agent_valley_test';
    const toolId = 'tool_python_test';
    await replace([B.activity({ id: 'room', kind: 'room', rootId: agentId, createdUs: 1 }),
      activity(agentId, 'agent', 'room', 'room'),
      B.activity({ id: toolId, kind: 'tool', room: 'room', emitter: agentId, toolName: 'run_python', createdUs: 1 })]);
    const kind = (id) => d.meta[binding.nodeOfActivity(id)].kind;
    const defaultAgent = kind(agentId);
    const treeLabel = (id = agentId) => buildSnapshot(A, new Set()).items.find(item => item.id === id)?.data.label;
    check(treeLabel() === defaultAgent, 'the tree and node use the same default agent caption');
    const setMeta = (id, meta, resets = false) => {
      const slot = w.byId.get(id);
      A.meta[slot] = meta;
      for (const fn of watchers) fn({ resets, created: [], attr: [slot], died: [], gone: [] });
      binding.flush(); captions.sync(); engine.step(1 / 60);
    };
    const title = (value) => ['semilocal', 'gui.function', 'gui', value];
    setMeta(agentId, [title('Редактор сказок'), ['global', 'gui.caption_override', null, '{{original}} 25k/(~128k?)'],
      ['semilocal', 'gui.caption', 'gui', '⟦original⟧ 25k/(~128k?)']]);
    check(kind(agentId) === 'Редактор сказок valley 25k/(~128k?)', 'job title composes with the token caption');
    check(treeLabel() === kind(agentId), 'the tree shows the job title and token caption together');
    const override = ['global', 'gui.caption_override', null, '{{original}}'];
    const rendered = text => ['semilocal', 'gui.caption', 'gui', text];
    setMeta(agentId, [override, rendered('')]);
    check(kind(agentId) === '' && treeLabel() === '', 'an intentionally empty caption stays empty');
    const long = '<агент> |\n' + 'длинный заголовок '.repeat(30);
    setMeta(agentId, [override, rendered(long)]);
    check(kind(agentId) === long && treeLabel() === long, 'long captions and markup-like text stay literal');
    setMeta(agentId, [rendered(long)]);
    check(kind(agentId) === defaultAgent && treeLabel() === defaultAgent, 'removing the override ignores stale rendered metadata');
    setMeta(agentId, [override, rendered('⟦original⟧ 1k/8k')]);
    const language = Lang.current() === 'ru' ? 'en' : 'ru';
    Lang.choose(language);
    const translated = language === 'ru' ? 'Агент valley 1k/8k' : 'Agent valley 1k/8k';
    check(treeLabel() === translated && kind(agentId) === translated, 'translated original updates in both captions');
    Lang.choose(initialLanguage);
    setMeta(toolId, [['global', 'gui.function', 'other', 'Чужая должность']]);
    check(kind(toolId) === 'run_python', 'only GUI semilocal title is accepted');
    setMeta(toolId, [title('Проверка расчётов')]);
    check(kind(toolId) === 'Проверка расчётов · run_python', 'existing tool without a caption gets its job title');
    setMeta(toolId, [title('Проверка размеров')]);
    check(kind(toolId) === 'Проверка размеров · run_python', 'existing tool updates its job title');
    setMeta(toolId, [], true);
    check(kind(toolId) === 'run_python', 'a full frame in the same world can remove the title');
    setMeta(agentId, []);
    check(kind(agentId) === defaultAgent, 'removing title and caption restores the default');
    check(treeLabel(toolId) === 'run_python', 'tool rows keep their own label');

    // Функциональная проверка ёмкости, без аппаратно-зависимых порогов времени.
    for (const count of [1000, 10000]) {
      await replace(scene(false, count));
      await replace(scene(true));
      check(u.edgeCount === 1, 'large-to-small edge set');
    }
    await replace([]);
    check(!engine.dom.edgeEls.some((el) => el?.parentNode), 'edges after empty scene');
  } finally { Lang.choose(initialLanguage); captions.destroy(); binding.destroy(); engine.detach(); host.remove(); }
}
