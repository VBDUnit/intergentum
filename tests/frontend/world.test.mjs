// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Модель мира на golden-кадрах ядра: I-кадры загружаются, P поверх I применяется, узелки тают.
// Запуск: node tests/frontend/world.test.mjs
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createWorld, chunkText, takeChanges, sweepGhosts, freeGhost, AF, KIND, GHOST_FADE_MS, GHOST_FREE_MS, BODY } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { metaSet, metaValueOf } from '../../modules/gui/frontend/src/world/world.js';
import { T } from '../../modules/gui/frontend/src/stream/codec078/format.js';

import { GOLDEN as dir } from './paths.mjs';
const bin = (n) => new Uint8Array(readFileSync(join(dir, `case_${n}.bin`)));
let failed = 0;
const check = (cond, what) => { if (!cond) { failed++; console.log('FAIL', what); } else console.log('ok  ', what); };

function describe(w) {
  const A = w.A, out = [];
  for (let a = 0; a < A.top; a++) {
    if (!A.used[a]) continue;
    const feed = A.feed[a].map((m) => `${w.M.id[m]}[${w.M.chunks[m].map((c) => w.C.kind[c] === 1 ? JSON.stringify(chunkText(w, c)) : `bin${w.C.size[c]}:${w.B.state[w.C.body[c]]}`).join(',')}]`);
    out.push(`${A.id[a]} kind=${A.kind[a]} alive=${A.flags[a] & AF.ALIVE} em=${A.emitter[a]} room=${A.room[a]} root=${A.root[a]} holds=${A.holds[a]} feed=${feed.join(' ')}`);
  }
  return out.join('\n     ');
}

// 1. I-кадр с модулем
{
  const w = createWorld();
  const r = await applyFrameBytes(w, bin('world_with_module_i'));
  console.log('     ' + describe(w));
  check(r.ok && r.kind === 'I' && w.A.live === 3, 'I: три активности (комната, корневая, тул)');
  const room = w.byId.get('room_golden_0509199200_bcd_fixed_room'), root = w.byId.get('agent_golden_0509199200_bcd_fixed_root');
  check(w.A.kind[room] === KIND.ROOM && w.A.root[room] === root && w.A.room[root] === room, 'I: комната и её корневая связаны');
  check(w.A.holds[room] === 2, 'I: комнату держат корневая и тул в ней');
  check(w.globals.get('kernel_pause') === false && w.modules.get('mod_a').i, 'I: глобальные и состояние модуля');
  check(w.notifications.length === 1 && w.processes.size === 1 && w.facts.size === 1 && w.tools.size === 1, 'I: оповещение, процесс, факт, тул');
  const msg = w.A.feed[root][0];
  check(chunkText(w, w.M.chunks[msg][0]) === 'привет, мир', 'I: текст чанка из арены');
  const ch = takeChanges(w);
  check(ch.acts.length === 3 && ch.notifications.length === 1, 'изменения: три новые активности');
  check(takeChanges(w).acts.length === 0, 'изменения забраны');

  // P на базе 1 (golden P собран отдельно; база у него 1, мир тот же)
  const p = await applyFrameBytes(w, bin('p_with_every_record'));
  console.log('     ' + describe(w));
  check(p.ok, `P поверх I применился (аномалии: ${p.anomalies.join('; ') || 'нет'})`);
  // дописывание текста (0x021D, склейка ядра): чанк дописан, следом — новый чанк
  const m2 = w.msgById.get('msg_golden_0509199200_bcf_second_case');
  const texts2 = m2 === undefined ? [] : w.M.chunks[m2].map((c) => chunkText(w, c));
  check(texts2.join('|') === 'изменено дописано|после', 'P: текст дописан в конец чанка, после — новый чанк', texts2);
  const ch2 = takeChanges(w);
  console.log('     изменено активностей', ch2.acts.length, 'сообщений', ch2.msgs.length, 'флаги', ch2.msgFlags);
}

// 2. Отложенные тела
for (const name of ['frame_with_deferred_bodies', 'frame_with_body_heads']) {
  const w = createWorld();
  await applyFrameBytes(w, bin(name));
  const a = w.byId.get('agent_golden_0509199200_bcd_fixed_root');
  const c = w.M.chunks[w.A.feed[a][0]][0];
  const b = w.C.body[c];
  const token = name.endsWith('heads') ? '0905' : '1992';
  check(w.B.state[b] === BODY.DEFERRED && w.B.size[b] === 512 && w.B.token[b] === token, `${name}: тело-заглушка, знак ${token}`);
  if (name.endsWith('heads')) check(w.B.head[b] && w.B.head[b].length === 64, `${name}: шапка 64 байта`);
}

// 3. Разрыв цепочки
{
  const w = createWorld();
  const r = await applyFrameBytes(w, bin('p_with_every_record'));
  check(!r.ok && r.reason === 'gap', 'P без I — разрыв');
}

// 4. Узелки: смерть, таяние, каскад
{
  const w = createWorld();
  await applyFrameBytes(w, bin('world_with_module_i'));
  const room = w.byId.get('room_golden_0509199200_bcd_fixed_room'), root = w.byId.get('agent_golden_0509199200_bcd_fixed_root');
  const tool = w.byId.get('tool_golden_0509199200_bcd_fixed_tool');
  // убиваем всех вручную (операции модели); тул (эмиттер — корневая) уходит первым
  const { killActivity } = await import('../../modules/gui/frontend/src/world/world.js');
  killActivity(w, room);
  killActivity(w, root);
  killActivity(w, tool);
  sweepGhosts(w, 1000);
  check(w.A.used[room] && w.A.used[root] && w.A.used[tool], 'узелки на месте сразу после смерти');
  sweepGhosts(w, 1000 + GHOST_FADE_MS);
  check((w.A.flags[tool] & AF.FADING) && !(w.A.flags[root] & AF.FADING), 'шаг 0: гаснет тул, корневую держит он');
  check(freeGhost(w, tool, w.A.sgen[tool]) && !w.A.used[tool], 'граф освободил тело тула');
  sweepGhosts(w, 1000 + GHOST_FADE_MS + 1);
  sweepGhosts(w, 1000 + 2 * GHOST_FADE_MS + 1);
  check(w.A.used[root] && (w.A.flags[root] & AF.FADING) && !(w.A.flags[room] & AF.FADING), 'шаг 1: корневая гаснет (запись жива), комнату держит корневая');
  check(!freeGhost(w, root, w.A.sgen[root] + 1), 'чужое поколение слота — не растворяем');
  check(freeGhost(w, root, w.A.sgen[root]) && !w.A.used[root], 'шаг 2: граф освободил тело — корневая ушла');
  sweepGhosts(w, 1000 + 2 * GHOST_FADE_MS + 2);
  sweepGhosts(w, 1000 + 3 * GHOST_FADE_MS + 3);
  check(w.A.used[room] && (w.A.flags[room] & AF.FADING), 'комната гаснет следом (каскад)');
  sweepGhosts(w, 1000 + 3 * GHOST_FADE_MS + 3 + GHOST_FREE_MS);
  check(!w.A.used[room], 'нет «освобождено» за GHOST_FREE_MS — уходит сама (страховка)');
  check(w.M.live === 0 && w.C.live === 0, 'сообщения и чанки освобождены');
}

// Записи скоупа в значении меты (спецификация кадра; решение архитектора 28.10): интерфейс видит значение без них
{
  const scope = { t: T.DICT, keys: ['kernel.scope', 'epoch', 'across_epochs', 'entered'], values: [true, 'e1', false, null] };
  const plain = { t: T.DICT, keys: ['epoch'], values: ['e1'] };
  check(metaValueOf(5).value === 5 && metaValueOf(5).has, 'скоупа нет — значение как есть');
  check(metaValueOf([3, scope]).value === 3, 'значение и запись скоупа — значение без записи');
  check(!metaValueOf([scope, scope]).has, 'ключ только со скоупами — «нет»');
  const list = [plain, plain];
  check(metaValueOf(list).value === list, 'список словарей без метки — обычное значение');
  let m = metaSet(null, 'global', 'compress.disable', null, [1, scope]);
  check(m && m.size === 1 && [...m.values()][0].value === 1, 'metaSet кладёт значение без записей');
  m = metaSet(m, 'global', 'compress.disable', null, [scope]);
  check(m === null, 'metaSet: ключ только со скоупами — убран');
}

console.log(failed ? `\n${failed} fail` : '\nвсё ok');
process.exitCode = failed ? 1 : 0;
