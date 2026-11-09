// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Кадр держит свои тела до конца применения (письмо сессии модулей 06.11: замирание при быстрой перемотке записи).
// I-кадр, где тело со знаком переходит от старых чанков к новым, а старые сбрасываются в этом же кадре: без удержания
// тело отпускалось посреди кадра, новые чанки смотрели на свободный слот, и следующее освобождение падало
// «bodies: слот N уже свободен» посреди I-кадра — мир оставался полусброшенным.
// Запуск: node tests/frontend/world-body-hold.test.mjs
import { createWorld, BODY } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { encodeBlock } from '../../modules/gui/frontend/src/stream/codec078/writer.js';
import * as B from '../../modules/gui/frontend/src/stream/frame/build.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

const ROOM = 'room_r', AGENT = 'agent_a';
const room = () => B.activity({ id: ROOM, kind: 'room', createdUs: 1, isRoot: true });
const agent = (msgs) => B.activity({ id: AGENT, kind: 'agent', emitter: ROOM, room: ROOM, createdUs: 2, feed: B.feed(msgs.length, msgs) });
const msg = (id, chunkId) => B.message(id, { authorKind: 'activity', author: AGENT, timeUs: 3, chunks: chunkId ? [B.binaryChunkRef(chunkId, 512, 1, { hint: 'image/png', ext: 'png' })] : [] });
const frame = (number, records, withBody) => encodeBlock([B.header({ kind: 'I', number, timeUs: number }),
  ...(withBody ? [B.bodyDeferred(1, 'tok_x', 512)] : []), ...records]);
const bodySlot = (w) => w.bodyByToken.get('tok_x');

const w = createWorld();
let r = await applyFrameBytes(w, frame(1, [room(), agent([msg('msg_1', 'chunk_1.png')])], true));
check(r.ok, 'I#1: тело со знаком, чанк старого сообщения на него ссылается');
const s = bodySlot(w);
check(s !== undefined && w.B.used[s] && w.B.refs[s] === 1, 'I#1: тело живо, одна ссылка', { s, refs: w.B.refs[s] });

let error = null;
try { r = await applyFrameBytes(w, frame(2, [room(), agent([msg('msg_2', 'chunk_2.png')])], true)); } catch (e) { error = e; }
check(!error && r.ok, 'I#2: то же тело переходит к новому чанку, старый сброшен — без исключения', error && error.message);
const s2 = bodySlot(w);
check(s2 !== undefined && w.B.used[s2] && w.B.refs[s2] === 1 && w.B.state[s2] === BODY.DEFERRED, 'I#2: тело живо, одна ссылка (новый чанк)', { s2, used: w.B.used[s2], refs: w.B.refs[s2] });

error = null;
try { r = await applyFrameBytes(w, frame(3, [room(), agent([msg('msg_3', null)])], false)); } catch (e) { error = e; }
check(!error && r.ok, 'I#3: чанк с телом ушёл — тело отпущено один раз, без «слот уже свободен»', error && error.message);
check(bodySlot(w) === undefined && !w.B.used[s2], 'I#3: тело освобождено, знак забыт');

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
