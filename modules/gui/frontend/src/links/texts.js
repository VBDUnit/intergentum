// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Тексты связей и режима рисования. Тексты сообщений агентам — не
   здесь: их пишет бекенд на языке ядра (2.7).

   Активность называем по её виду — агент или тул (владелец, 13.10.2026: права на тулы общения бывают у любых
   активностей). Подстановки — уже готовые обороты из links/names.js: {X} — «Агент a1» / «Тул t3» (с заглавной, начало
   фразы), {Y} — «агент a2» (именительный), {Yd} — «агенту a2» (дательный), {Yi} — «агентом a2» (творительный), {Yg} —
   «агента a2» (родительный), {XY} — «Агенты a1 и a2» / «Агент a1 и тул t3». В английском падежей нет — все формы
   «agent a2», но места те же (паритет подстановок). */

import { defineTexts } from '../core/lang/index.js';

export const linkTexts = defineTexts('links', {
  // подсказки кнопок: что делает (клавиша) + как оставить включённым (один щелчок — на одно действие)
  one: { en: 'One-way link: one agent can write to another (A)\nDouble-click, or press A twice, to draw several links in a row',
    ru: 'Односторонняя связь: один агент может писать другому (A)\nДвойной щелчок или A дважды — чтобы нарисовать несколько связей подряд' },
  two: { en: 'Two-way link: agents can talk to each other (Shift+A)\nDouble-click, or press Shift+A twice, to draw several links in a row',
    ru: 'Двусторонняя связь: агенты могут общаться друг с другом (Shift+A)\nДвойной щелчок или Shift+A дважды — чтобы нарисовать несколько связей подряд' },
  idleOne: { en: 'Draw a line from the agent who will be able to write to the one who will receive, or press Esc to cancel',
    ru: 'Начертите линию от того, кто сможет писать, к тому, кто будет получателем, или Esc для отмены' },
  idleTwo: { en: 'Connect the agents that need to talk with a line, or press Esc to cancel',
    ru: 'Соедините линией агентов, которым нужна связь, или Esc для отмены' },
  dragOne: { en: '{X} will be able to write to whoever you point at', ru: '{X} сможет писать тому, на кого укажете' },
  snapOne: { en: '{X} will be able to write to {Yd}', ru: '{X} сможет писать {Yd}' },
  dragTwo: { en: '{X} will be able to talk with whoever you point at', ru: '{X} сможет общаться с тем, на кого укажете' },
  snapTwo: { en: '{X} will be able to talk with {Yi}', ru: '{X} сможет общаться с {Yi}' },
  erase: { en: 'Erase a link: forbid agents to talk, cancel a wait or stop aligning a node with its parent (E)\nDouble-click, or press E twice, to erase several in a row',
    ru: 'Стереть связь: запретить агентам общаться, отменить ожидание или перестать выравнивать ноду относительно родителя (E)\nДвойной щелчок или E дважды — чтобы стереть несколько подряд' },
  idleErase: { en: 'Click a link between agents or a wait line to remove it, a line to the parent to stop aligning the node with it, or press Esc to cancel',
    ru: 'Щёлкните по связи между агентами или по линии ожидания, чтобы убрать её, по линии к родителю — чтобы перестать выравнивать ноду относительно него, или нажмите Esc для отмены' },
  // стёрка по линии к родителю (Д-32): подсказка у курсора и отказ. Только вид графа — на работу агента не влияет
  lineParent: { en: '{X}: stop aligning with the parent — only the graph view, the work is not affected', ru: '{X}: перестать выравнивать относительно родителя — только вид графа, на работу не влияет' },
  notDetached: { en: 'Alignment not turned off: {reason}.', ru: 'Выравнивание не выключено: {reason}.' },
  'reason.out_of_zone': { en: 'it is outside this GUI session\'s zone', ru: 'это вне зоны этой сессии GUI' },
  // связь не удалена / ожидание не прервано: {reason} — одна из причин ниже
  notRemoved: { en: 'Link not removed: {reason}.', ru: 'Связь не удалена: {reason}.' },
  notCancelled: { en: 'Wait not cancelled: {reason}.', ru: 'Ожидание не прервано: {reason}.' },
  // нарисовали то, что уже есть (С-14): линии могло не быть видно — у агента право «кому угодно»
  alreadyOne: { en: '{X} can already write to {Yd}', ru: '{X} уже может писать {Yd}' },
  alreadyTwo: { en: '{XY} can already talk to each other', ru: '{XY} уже могут общаться' },
  // односторонняя (Д-24): отпустили на агенте, которому от этого источника нельзя; бекенд не ответил «к кому» вовремя
  cannotOne: { en: '{X} cannot be given the right to write to {Yd}', ru: '{X} нельзя дать право писать {Yd}' },
  noteBusy: { en: 'Another link is awaiting confirmation. Draw your link again when the field is free.', ru: 'Уже открыто пояснение к связи. Когда поле освободится, проведите свою линию ещё раз.' },
  pending: { en: 'This action is awaiting confirmation', ru: 'Действие уже ожидает подтверждения' },
  askTimeout: { en: 'The backend did not answer in time whom {X} may write to; try again', ru: 'Бекенд не успел ответить, кому {X} может писать, — попробуйте ещё раз' },
  'reason.not_waiting': { en: 'the wait has already finished', ru: 'ожидание уже закончилось' },
  notePlaceholder: { en: 'Why this link: when and what to write', ru: 'Зачем эта связь: когда и что писать' },
  noteHint: { en: 'Enter — create the link, Esc — cancel', ru: 'Enter — создать связь, Esc — отмена' },
  // связь не создана: {reason} — одна из причин ниже
  notMade: { en: 'Link not created: {reason}.', ru: 'Связь не создана: {reason}.' },
  'reason.no_right': { en: 'this GUI session has no right to change links', ru: 'у этой сессии GUI нет права менять связи' },
  'reason.activity_gone': { en: 'one of the two is gone', ru: 'одного из двух больше нет' },
  'reason.bad_pair': { en: 'nothing can be linked to itself', ru: 'нельзя связать с самим собой' },
  'reason.no_gui': { en: 'the GUI session has finished', ru: 'сессия GUI завершилась' },
  'reason.timeout': { en: 'the backend did not answer', ru: 'бекенд не ответил' },
  'reason.other': { en: '{text}', ru: '{text}' },
  // подсказка у курсора над линией (Д-23)
  lineOne: { en: '{X} can send messages to {Yd}', ru: '{X} может слать сообщения {Yd}' },
  lineTwo: { en: '{XY} can talk to each other', ru: '{XY} могут общаться' },
  lineWait: { en: '{X} is waiting for {Yg}', ru: '{X} ждёт {Yg}' },
  // вид активности по падежам (links/names.js); pl — множественное, для пары одного вида
  'who.agent.nom': { en: 'agent', ru: 'агент' },
  'who.agent.dat': { en: 'agent', ru: 'агенту' },
  'who.agent.ins': { en: 'agent', ru: 'агентом' },
  'who.agent.gen': { en: 'agent', ru: 'агента' },
  'who.agent.pl': { en: 'agents', ru: 'агенты' },
  'who.tool.nom': { en: 'tool', ru: 'тул' },
  'who.tool.dat': { en: 'tool', ru: 'тулу' },
  'who.tool.ins': { en: 'tool', ru: 'тулом' },
  'who.tool.gen': { en: 'tool', ru: 'тула' },
  'who.tool.pl': { en: 'tools', ru: 'тулы' },
  'who.pairSame': { en: '{pl} {a} and {b}', ru: '{pl} {a} и {b}' },
  'who.pairMixed': { en: '{a} and {b}', ru: '{a} и {b}' },
});
