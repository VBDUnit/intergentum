// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Обороты «вид + id» для текстов связей (src/links/names.js): агент / тул, падежи, пары, шаблоны бекенда.
// Запуск: node tests/frontend/names.test.mjs
import { phrases, fillNames, who } from '../../modules/gui/frontend/src/links/names.js';
import { t } from '../../modules/gui/frontend/src/core/lang/index.js';
import { linkTexts as LT } from '../../modules/gui/frontend/src/links/texts.js';
import { KIND } from '../../modules/gui/frontend/src/world/world.js';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };
const A = KIND.AGENT, TL = KIND.TOOL;

let p = phrases(A, 'a1', TL, 't3', 'ru');
check(t(LT.lineOne, p, 'ru') === 'Агент a1 может слать сообщения тулу t3', 'ru: агент → тул', t(LT.lineOne, p, 'ru'));
check(t(LT.lineTwo, p, 'ru') === 'Агент a1 и тул t3 могут общаться', 'ru: пара разного вида', t(LT.lineTwo, p, 'ru'));
check(t(LT.lineWait, phrases(TL, 'w1', A, 'a2', 'ru'), 'ru') === 'Тул w1 ждёт агента a2', 'ru: ожидание');
p = phrases(A, 'a1', A, 'a2', 'ru');
check(t(LT.lineTwo, p, 'ru') === 'Агенты a1 и a2 могут общаться', 'ru: пара одного вида — множественное');
check(t(LT.snapTwo, p, 'ru') === 'Агент a1 сможет общаться с агентом a2', 'ru: творительный');
p = phrases(TL, 't1', TL, 't2', 'en');
check(t(LT.lineTwo, p, 'en') === 'Tools t1 and t2 can talk to each other', 'en: пара тулов', t(LT.lineTwo, p, 'en'));
check(t(LT.lineOne, phrases(A, 'a1', TL, 't3', 'en'), 'en') === 'Agent a1 can send messages to tool t3', 'en: агент → тул');
const kindOf = (id) => (id[0] === 't' ? TL : A);
check(fillNames('Пиши {to:dat}, когда это нужно для дела.', { to: 't3', from: 'a1' }, kindOf, 'ru') === 'Пиши тулу t3, когда это нужно для дела.', 'шаблон бекенда: {to:dat} → «тулу t3»');
check(fillNames('Write to {to} when the work needs it.', { to: 'a2' }, kindOf, 'en') === 'Write to agent a2 when the work needs it.', 'шаблон бекенда en');
check(who(TL, 't9', 'gen', 'ru') === 'тула t9', 'родительный тула');

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
