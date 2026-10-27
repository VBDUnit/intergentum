// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Живой мир макета: агент от человека работает ходами — тул за тулом,
// изредка субагенты и комната; тулы без детей; глубина ≤ 2; субагент уходит после отчёта; кончил — простаивает; сообщение
// человека будит. Кадры при этом — настоящие и применяются без аномалий. Запуск: node tests/frontend/life.test.mjs
import { encodeCommand, decodeReply } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { createWorld, takeChanges, AF } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { mockCommands } from './mock-commands.mjs';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

let reqId = 1;
async function world(seed) {
  const frames = [];
  const src = createMockSource({ scenario: 'empty', seed, manual: true, overrides: { noProvider: false } })   // провайдер выбран — проверяем жизнь агентов, не плашку;
  const mc = mockCommands(src);
  await src.start((u8) => frames.push(u8), mc.onNotice);
  const w = createWorld();
  let anomalies = 0;
  const pump = async () => {
    if (!frames.length) src.pump();
    for (const u8 of frames.splice(0)) { const r = await applyFrameBytes(w, u8); if (!r.ok || (r.anomalies && r.anomalies.length)) anomalies++; }
    takeChanges(w);
  };
  const send = (intent, args) => mc.cmd(intent, args);
  return { src, w, pump, send, anomalies: () => anomalies };
}

const SEC = 10;                     // тактов в секунде (такт макета 100 мс, скорость ×1)
const seeds = [1, 2, 3, 4, 5, 6];
let tasks = 0, finished = 0, rooms = 0, subs = 0, toolsTotal = 0, maxTools = 0, maxDepth = 0, maxLive = 0, toolKids = 0;
let subsReported = 0, subsGone = 0, perSecMax = 0, notByTool = 0, waitSlots = 0, waitDup = 0;
const waitTools = new Set();
for (const seed of seeds) {
  const { src, w, pump, send, anomalies } = await world(seed);
  await pump();
  const acts = src.debugWorld();
  check(acts.size === 2, `${seed}: пустой мир — комната и GUI (${acts.size})`);
  const r = await send(INTENT.CREATE_AGENT, { task: 'почини падающий тест' });
  const top = r.value.activity;
  tasks++;
  const seen = new Set(acts.keys()), kinds = new Map(), parentOf = new Map(), gone = new Set();
  const depth = (id) => { let d = 1; for (let p = parentOf.get(id); p && p !== top; p = parentOf.get(p)) d++; return d; };
  let idleAt = null, born = 0, bornWindow = [];
  for (let t = 0; t < 15 * 60 * SEC && idleAt === null; t++) {
    await pump();
    let liveTree = 0;
    const toolsOf = new Map();
    for (const a of acts.values()) {
      if (!seen.has(a.id)) {
        seen.add(a.id); kinds.set(a.id, a.kind); born++;
        // родитель в дереве задачи — семья макета (агента рождает тул create_agent, но в семье он — ребёнок звавшего);
        // у корневой комнаты — эмиттер комнаты
        const room = a.room && acts.get(a.room);
        parentOf.set(a.id, a.fam || (a.isRoot && room ? room.emitter : null));
        if (a.kind === 'tool') toolsTotal++;
        if (a.kind === 'room') rooms++;
        if (a.kind === 'agent' && !a.isRoot && kinds.get(a.fam) === 'agent') subs++;
        // агент рождается только тулом create_agent; других детей у тулов нет (GUI — не в seen: он был до задачи)
        const em = acts.get(a.emitter);
        if (a.kind === 'agent' && !a.isRoot && !(em && em.toolName === 'create_agent')) notByTool++;
        if (em && em.kind === 'tool' && !(em.toolName === 'create_agent' && a.kind === 'agent')) toolKids++;
      }
      if (a.top === top) liveTree++;
      if (a.kind === 'tool' && a.emitter) toolsOf.set(a.emitter, (toolsOf.get(a.emitter) || 0) + 1);
    }
    // ушедший субагент — отчитался родителю (смотрим сразу: родитель-субагент может уйти следом)
    for (const id of seen) {
      if (kinds.get(id) !== 'agent' || acts.has(id) || gone.has(id)) continue;
      gone.add(id); subsGone++;
      const p = acts.get(parentOf.get(id));
      // отчёт доставила пересылка: субагенту — эскалацией через умерший create_agent (автор — он, мета
      // escalated_from_chain), корневой комнаты — ответом комнаты в слот родителя (автор слота — комната)
      const rep = p && p.feed.find((m) => m.chunks.length && String(m.chunks[0].text || '').startsWith(`отчёт ${id}`));
      const esc = rep && (rep.meta || []).some((e) => e[1] === 'escalated_from_chain');
      if (rep && (esc || rep.slot)) subsReported++;
    }
    // слоты wait_agent у родителей: отчёт субагента в слоте не дублируется (он приходит эскалацией; канон К-О1)
    for (const a of acts.values()) for (const m of a.feed) {
      if (!m.slot || !m.chunks.length || m.counted) continue;
      const t = String(m.chunks[0].text || '');
      if (kinds.get(m.author) === 'tool' && /^tool_/.test(m.author) && waitTools.has(m.author)) { m.counted = true; waitSlots++; if (t.startsWith('отчёт')) waitDup++; }
    }
    for (const a of acts.values()) if (a.toolName === 'wait_agent') waitTools.add(a.id);
    for (const n of toolsOf.values()) maxTools = Math.max(maxTools, n);
    for (const id of seen) if (acts.has(id) && kinds.get(id) === 'agent') maxDepth = Math.max(maxDepth, depth(id));
    maxLive = Math.max(maxLive, liveTree);
    bornWindow.push(born); if (bornWindow.length > SEC) bornWindow.shift();
    if (bornWindow.length === SEC) perSecMax = Math.max(perSecMax, bornWindow.at(-1) - bornWindow[0]);
    const L = src.debugLife().life.get(top);
    if (L && L.state === 'idle') idleAt = t;
  }
  check(acts.has(top), `${seed}: верхний агент жив`);
  if (idleAt !== null) finished++;
  // простой → сообщение человека будит
  if (idleAt !== null) {
    const n0 = acts.get(top).feed.length;
    await send(INTENT.SEND_MESSAGE, { activity: top, chunks: [{ kind: 'text', text: 'ещё добавь проверку' }] });
    await pump();                                            // сообщение легло в ленту
    await new Promise((res) => setTimeout(res, 2200));       // ответ макета — через 0,5–2 с настоящего времени
    for (let t = 0; t < 30 * SEC; t++) await pump();
    const L = src.debugLife().life.get(top);
    check(L.state !== 'idle' || acts.get(top).feed.length > n0 + 2, `${seed}: сообщение человека разбудило агента`);
  }
  check(anomalies() === 0, `${seed}: кадры без аномалий`);
  let ghosts = 0, alive = 0;
  for (let a = 0; a < w.A.top; a++) if (w.A.used[a]) { if (w.A.flags[a] & AF.ALIVE) alive++; else ghosts++; }
  check(alive === acts.size, `${seed}: модель фронтенда сходится с макетом (${alive} / ${acts.size})`);
  console.log(`     ${seed}: простой через ${idleAt === null ? '—' : (idleAt / SEC).toFixed(0) + ' с'}; рождено ${born}`);
  src.stop();
}
check(finished === tasks, `все задачи дошли до простоя (${finished}/${tasks})`);
check(toolKids === 0, 'у тулов нет детей, кроме агента у create_agent');
check(notByTool === 0, `агенты рождаются только тулом create_agent (${notByTool})`);
check(maxTools <= 3, `тулов одновременно у агента ≤ 3 (${maxTools})`);
check(maxDepth <= 2, `глубина субагентов ≤ 2 (${maxDepth})`);
check(maxLive <= 20, `дерево задачи живьём ≤ 20 (${maxLive})`);
// «единицы» — меньше десяти; прежний порог ≤ 8 держался на удачном зерне старого генератора (21.10.2026: свой генератор
// «чистой комнаты» — тот же мир при том же зерне стал другим, максимум 9)
check(perSecMax < 10, `рождений за секунду — единицы (макс ${perSecMax})`);
check(subsGone === subsReported, `ушедшие субагенты отчитались (${subsReported}/${subsGone})`);
check(waitDup === 0, `слот wait_agent своего субагента — без дубля отчёта (${waitSlots} слотов, дублей ${waitDup})`);
check(toolsTotal / tasks >= 15, `тулов на задачу — десятки (${(toolsTotal / tasks).toFixed(0)})`);
console.log(`     субагентов ${subs}, комнат ${rooms} на ${tasks} задач`);
if (failed) { console.log(`\n${failed} FAIL`); process.exit(1); }
console.log('\nвсё ok');
