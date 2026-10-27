// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КАК НАЗЫВАТЬ АКТИВНОСТЬ В ТЕКСТАХ СВЯЗЕЙ — по её виду: агент или тул (владелец, 13.10.2026). Права на тулы общения бывают
   у любых активностей, поэтому «агент» не пишем вслепую. Слова и падежи — в texts.js (links.who.*), здесь — только сборка
   оборота «вид + id».

   who(kind, id, case, lang) → «агенту a2»; case: nom | dat | ins | gen. phrases(kx, x, ky, y, lang) → подстановки для
   текстов: { X, Y, Yd, Yi, Yg, XY } (см. texts.js). fillNames(шаблон, { to, from, a, b }, kindOf, lang) — шаблон бекенда
   с местами {to}, {to:dat}, {from:ins}… (текст описания связи по умолчанию; язык — шаблона, schema.js NOTICE.CAPS). */

import { t } from '../core/lang/index.js';
import { linkTexts as LT } from './texts.js';
import { KIND } from '../world/world.js';

const FORMS = {
  agent: { nom: LT['who.agent.nom'], dat: LT['who.agent.dat'], ins: LT['who.agent.ins'], gen: LT['who.agent.gen'], pl: LT['who.agent.pl'] },
  tool: { nom: LT['who.tool.nom'], dat: LT['who.tool.dat'], ins: LT['who.tool.ins'], gen: LT['who.tool.gen'], pl: LT['who.tool.pl'] },
};
const cap = (s) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const formsOf = (kind) => (kind === KIND.TOOL ? FORMS.tool : FORMS.agent);

export function who(kind, id, cas = 'nom', lang) { return t(formsOf(kind)[cas] || formsOf(kind).nom, null, lang) + ' ' + id; }

export function phrases(kx, x, ky, y, lang) {
  const XY = kx === ky
    ? t(LT['who.pairSame'], { pl: t(formsOf(kx).pl, null, lang), a: x, b: y }, lang)
    : t(LT['who.pairMixed'], { a: who(kx, x, 'nom', lang), b: who(ky, y, 'nom', lang) }, lang);
  return { X: cap(who(kx, x, 'nom', lang)), Y: who(ky, y, 'nom', lang), Yd: who(ky, y, 'dat', lang), Yi: who(ky, y, 'ins', lang),
    Yg: who(ky, y, 'gen', lang), XY: cap(XY) };
}

export function fillNames(tpl, ids, kindOf, lang) {
  return String(tpl || '').replace(/\{(to|from|a|b)(?::(nom|dat|ins|gen))?\}/g, (m, k, cas) => (ids[k] ? who(kindOf(ids[k]), ids[k], cas || 'nom', lang) : m));
}

// вид активности по id из зеркала мира
export const kindOfIn = (mirror) => (id) => { const a = mirror.byId.get(id); return a === undefined ? KIND.AGENT : mirror.A.kind[a]; };
