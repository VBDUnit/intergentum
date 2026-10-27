// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Провайдер инференса по умолчанию не выбран: состояние
// модуля gui, отказ создать агента, выбор провайдера, отказ бросков палитр на GUI. Запуск: node tests/frontend/provider.test.mjs
import { INTENT } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { createWorld, takeChanges } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { mockCommands } from './mock-commands.mjs';

let failed = 0;
const check = (c, what, d) => { if (!c) { failed++; console.log('FAIL', what, d ?? ''); } else console.log('ok  ', what); };

const frames = [];
const src = createMockSource({ scenario: 'empty', seed: 7, manual: true });
const mc = mockCommands(src);
await src.start((u8) => frames.push(u8), mc.onNotice);
const w = createWorld();
const pump = async () => { if (!frames.length) src.pump(); for (const u8 of frames.splice(0)) await applyFrameBytes(w, u8); return takeChanges(w); };
// значение кадра (словари { t, keys, values }) → обычный объект — как его отдаёт зеркало
const plain = (v) => (Array.isArray(v) ? v.map(plain) : v && typeof v === 'object' && Array.isArray(v.keys) ? Object.fromEntries(v.keys.map((k, j) => [k, plain(v.values[j])])) : v);
const lastGui = () => { const s = w.modules.get('gui'); return s ? plain(s.p && s.p.length ? s.p[s.p.length - 1] : s.i) : null; };
const guiState = lastGui;
await pump();
let st = guiState();
check(st && st.inference_provider === '', 'пусто — провайдер не выбран', JSON.stringify(st));
check(st && Array.isArray(st.inference_providers) && st.inference_providers.some((p) => p.name === 'main'), 'провайдеры перечислены', JSON.stringify(st && st.inference_providers));
const gui = [...src.debugWorld().values()].find((a) => a.kind === 'tool' && a.toolName === 'launch_gui');
check((await mc.cmd(INTENT.CREATE_AGENT, { task: 'x' })).reason === 'no_provider', 'без провайдера агента не создать');
const t = await mc.cmd(INTENT.PALETTE_TARGETS, { module: 'roles', palette: 'roles', item: 'researcher', candidates: [gui.id] });
check(t.status !== 'done' || !t.value.allow.includes(gui.id), 'без провайдера GUI — не цель броска', JSON.stringify(t));
check((await mc.cmd(INTENT.SET_DEFAULT_PROVIDER, { provider: 'nope' })).reason === 'no_provider', 'чужое имя — отказ');
const r = await mc.cmd(INTENT.SET_DEFAULT_PROVIDER, { provider: 'main' });
check(r.status === 'done', 'выбор провайдера', JSON.stringify(r));
for (let k = 0; k < 4; k++) await pump();
const prov = (lastGui() || {}).inference_provider;
check(prov === 'main', 'кадр принёс выбранного', prov);
check((await mc.cmd(INTENT.CREATE_AGENT, { task: 'x' })).status === 'done', 'теперь агент создаётся');
src.stop();
console.log(failed ? `ПРОВАЛЕНО: ${failed}` : 'всё ок');
process.exit(failed ? 1 : 0);
