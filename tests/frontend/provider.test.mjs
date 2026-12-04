// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Первый запуск: состояние инференса в кадрах, выбор через настройки, создание агента.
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
await pump();
check(w.globals.get('default_inference_provider') === '', 'пусто — провайдер не выбран');
const gui = [...src.debugWorld().values()].find((a) => a.kind === 'tool' && a.toolName === 'launch_gui');
check((await mc.cmd(INTENT.CREATE_AGENT, { task: 'x' })).reason === 'no_provider', 'без провайдера агента не создать');
const t = await mc.cmd(INTENT.PALETTE_TARGETS, { module: 'roles', palette: 'roles', item: 'researcher', candidates: [gui.id] });
check(t.status !== 'done' || !t.value.allow.includes(gui.id), 'без провайдера GUI — не цель броска', JSON.stringify(t));
const shape = await mc.cmd(INTENT.READ_SETTINGS, { target: 'inference' });
const cards = shape.value.settings.find(s => s.key === 'providers');
const choice = (await mc.cmd(INTENT.DEFAULT_PROVIDER_STATUS, {})).value.quick_provider;
check(choice === 'demo' && !!cards.value[choice], 'макет предлагает готового демопровайдера');
const r = await mc.cmd(INTENT.WRITE_SETTINGS, { target: 'inference', changes: [['default_provider', choice]] });
check(r.status === 'done', 'выбор готового провайдера', JSON.stringify(r));
check((await mc.cmd(INTENT.DEFAULT_PROVIDER_STATUS, {})).value.state === 'ready', 'демопровайдер готов');
for (let k = 0; k < 4; k++) await pump();
const prov = w.globals.get('default_inference_provider');
check(prov === choice, 'кадр принёс выбранного', prov);
check((await mc.cmd(INTENT.CREATE_AGENT, { task: 'x' })).status === 'done', 'теперь агент создаётся');
const connection = { family: 'OPENAI_CHAT', base_url: 'http://localhost:1234/v1' };
const configured = await mc.cmd(INTENT.WRITE_SETTINGS, { target: 'inference', changes: [
  ['providers', { studio: connection }], ['default_provider', 'studio'],
] });
check(configured.status === 'done', 'провайдера также можно добавить и выбрать через настройки');
check((await mc.cmd(INTENT.DEFAULT_PROVIDER_STATUS, {})).value.name === 'studio', 'применена настройка оператора');
src.stop();
console.log(failed ? `ПРОВАЛЕНО: ${failed}` : 'всё ок');
process.exit(failed ? 1 : 0);
