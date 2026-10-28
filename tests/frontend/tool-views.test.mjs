// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Виды нод тулов (решение владельца 28.10): маска имени тула, лента для вида, мета сообщения; вид ask_user модуля gui
// грузится как модуль скрипта и экспортирует mount. Запуск: node tests/frontend/tool-views.test.mjs
import { maskMatches, viewMessages, metaOf } from '../../modules/gui/frontend/src/views/graph/tool-view-data.js';

let failed = 0;
const check = (cond, what, extra) => { if (!cond) { failed++; console.log('FAIL', what, extra ?? ''); } else console.log('ok  ', what); };

check(maskMatches('ask_user', 'ask_user') && maskMatches('ASK_*', 'ask_user') && maskMatches('a?k_user', 'ask_user'), 'маска: имя, звёздочка, вопрос, без регистра');
check(!maskMatches('ask', 'ask_user') && !maskMatches('a.k_user', 'ask_user'), 'маска: целиком; точка — буквально');

const state = {
  order: [1, 2],
  msgs: new Map([
    [1, { id: 'm1', author: 'tool_x', timeUs: 1, chunks: [{ kind: 'text', text: 'Вопрос?' }, { kind: 'text', text: 'мысли', thinking: true }],
      meta: [{ area: 'semilocal', name: 'gui.ask', owner: 'gui', value: { question: 'Вопрос?', variants: ['да'] } }] }],
    [2, { id: 'm2', author: 'act_gui', timeUs: 2, chunks: [{ kind: 'binary', hint: 'image/png', size: 10 }], meta: [] }],
  ]),
};
const list = viewMessages(state, 'tool_x');
check(list.length === 2 && list[0].own && !list[1].own, 'лента: своё и чужое');
check(list[0].text === 'Вопрос?', 'текст — без размышлений');
check(list[1].chunks[0].kind === 'binary' && list[1].chunks[0].size === 10 && !('body' in list[1].chunks[0]), 'вложение — вид и размер, без тела');
check(metaOf(list[0], 'gui', 'gui.ask').variants[0] === 'да' && metaOf(list[0], 'other', 'gui.ask') === undefined, 'мета по владельцу и имени');

const view = await import('../../modules/gui/.gui/tool_views/ask_user/view.js');
check(typeof view.mount === 'function', 'вид ask_user: mount');

console.log(failed ? `\n${failed} FAIL` : '\nвсё ok');
process.exitCode = failed ? 1 : 0;
