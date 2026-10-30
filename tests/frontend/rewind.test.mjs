// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// I-кадр «назад во времени» (перемотка записи, Б-18): узелок, которого в I-кадре прислали ещё живым, — та же
// активность, а не оживление. Слот и поколение те же: граф не растворяет и не рождает заново ветку на каждом шаге
// перемотки. Запуск: node tests/frontend/rewind.test.mjs
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { createWorld, takeChanges, AF } from '../../modules/gui/frontend/src/world/world.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

const AGENT = 'agent_a', TOOL = 'tool_t', CHILD = 'agent_c';
const act = (id, kind, emitter, us) => B.activity({ id, kind, emitter, createdUs: us });
const frame = (kind, number, base, recs) => encodeBlock([B.header({ kind, number, base, timeUs: 1 }), ...recs]);

const w = createWorld();
// мир: агент → тул create_agent → ребёнок; тул отработал и умер (узелок держит ребёнок)
await applyFrameBytes(w, frame('I', 1, null, [act(AGENT, 'agent', null, 1), act(TOOL, 'tool', AGENT, 2), act(CHILD, 'agent', TOOL, 3)]));
await applyFrameBytes(w, frame('P', 2, 1, [B.activityRemoved(TOOL, 'tool', null)]));
takeChanges(w);
const slot = w.byId.get(TOOL), sgen = w.A.sgen[slot], child = w.byId.get(CHILD);
check(!(w.A.flags[slot] & AF.ALIVE), 'тул — узелок');

// перемотка: опорный I, где тул ещё жив, и P, где он умирает
await applyFrameBytes(w, frame('I', 1, null, [act(AGENT, 'agent', null, 1), act(TOOL, 'tool', AGENT, 2), act(CHILD, 'agent', TOOL, 3)]));
await applyFrameBytes(w, frame('P', 2, 1, [B.activityRemoved(TOOL, 'tool', null)]));
const ch = takeChanges(w);
check(w.byId.get(TOOL) === slot && w.A.sgen[slot] === sgen, 'узелок в I-кадре — тот же слот и поколение', `${w.byId.get(TOOL)}/${slot}`);
check(!ch.goneActs.some((g) => g.id === TOOL || g.id === CHILD), 'ветка не ушла из модели', JSON.stringify(ch.goneActs));
check(w.A.emitter[child] === slot, 'ребёнок держится за тот же слот');
check(!(w.A.flags[slot] & AF.ALIVE), 'после P тул снова узелок');

// перемотка назад, до смерти тула: тот же слот, живой
await applyFrameBytes(w, frame('I', 1, null, [act(AGENT, 'agent', null, 1), act(TOOL, 'tool', AGENT, 2), act(CHILD, 'agent', TOOL, 3)]));
takeChanges(w);
check(w.byId.get(TOOL) === slot && (w.A.flags[slot] & AF.ALIVE), 'I до смерти — тот же слот, живой');

// вне I-кадра id узелка — оживление: замена слотом, как прежде
await applyFrameBytes(w, frame('P', 2, 1, [B.activityRemoved(TOOL, 'tool', null)]));
await applyFrameBytes(w, frame('P', 3, 2, [B.activityCreated(act(TOOL, 'tool', AGENT, 2))]));
const ch2 = takeChanges(w);
check(ch2.goneActs.some((g) => g.id === TOOL), 'P с id узелка — оживление заменой', JSON.stringify(ch2.goneActs));

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
