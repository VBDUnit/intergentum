// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТЕКСТЫ КОММЕНТАТОРА — субтитры режиссёра в режиме «рассказ» (вычитано владельцем 22.10.2026). Данные, не логика: выбирает commentator.js рядом.

   EVENTS — вариации подписей событий по виду сцены: [ru, en]; {a}, {b} — подписи активностей, {tool} — имя тула,
   {n} — число (значение-объект — множественное число по категориям).
   Тезисы о системе здесь не живут: их пишут модули — `.gui/subtitles/` (общие о системе и ядре — у модуля gui),
   фронтенд берёт их командой about (module-lines.js).

   Слово «нода» в субтитрах не встречается — это внутренний термин интерфейса (владелец, 22.10.2026).
   Подписи активностей («Агент 4») подставляются как есть, в именительном падеже, — фразы строятся так, чтобы другой
   падеж не понадобился («адресат {b}», «{a} ↔ {b}»), иначе выходит «пишет Агент 58». */

import { defineTexts } from '../../../core/lang/index.js';

const EV = {
  solo: [
    ['{a} — в работе', '{a} is at work'],
    ['{a} думает над задачей', '{a} is thinking it over'],
    ['{a} что-то пишет в свою ленту', '{a} is writing something into its feed'],
    ['{a}: работа кипит', '{a}: work in full swing'],
    ['{a} занят — лента растёт', '{a} is busy — the feed keeps growing'],
  ],
  // тихий агент — сцена из розыгрыша «никого не забыть» (владелец 06.11): камера заглянула, но там пока тихо
  soloIdle: [
    ['{a} пока ничего не делает', '{a} is idle for now'],
    ['{a} ждёт своей очереди', '{a} is waiting for its turn'],
    ['{a}: сейчас тихо', '{a}: quiet for now'],
  ],
  soloTool: [
    ['{a} запустил тул {tool}', '{a} launched the {tool} tool'],
    ['{a} вызывает {tool}', '{a} calls {tool}'],
    ['{a} позвал на помощь {tool}', '{a} called {tool} for help'],
    ['{tool} работает — задание дал {a}', '{tool} is working — the task came from {a}'],
    ['{a} ждёт, что ответит {tool}', '{a} waits for {tool} to answer'],
  ],
  brood: [
    ['{a} запустил субагента тулом create_agent', '{a} launched a subagent with the create_agent tool'],
    ['{a} раздаёт задачи — новых агентов: {n}', '{a} hands out tasks — new agents: {n}'],
    ['{a} собирает команду: +{n}', '{a} is building a team: +{n}'],
    [{ one: '{a}: пополнение — {n} новый субагент', few: '{a}: пополнение — {n} новых субагента', many: '{a}: пополнение — {n} новых субагентов', other: '{a}: пополнение — {n} новых субагента' },
      { one: '{a}: reinforcements — {n} new subagent', other: '{a}: reinforcements — {n} new subagents' }],
    ['{a} делегирует: родилось {n}', '{a} delegates: {n} born'],
  ],
  ask: [
    ['{a} задался вопросом и ждёт ответа пользователя', '{a} has a question and waits for the user to answer'],
    ['{a} спрашивает пользователя тулом {tool} и ждёт ответа', '{a} asks the user with the {tool} tool and waits for the answer'],
    ['{a} ждёт, что ответит пользователь', '{a} waits for the user to answer'],
  ],
  dialog: [
    ['{a} написал — адресат {b}', '{a} wrote — to {b}'],
    ['{a} и {b} переписываются', '{a} and {b} are talking'],
    ['{a} отправил сообщение тулом send_message — адресат {b}', '{a} sent a message with the send_message tool — to {b}'],
    ['{a} ↔ {b}: идёт обмен сообщениями', '{a} ↔ {b}: messages going back and forth'],
    ['Весточка: {a} → {b}', 'A note: {a} → {b}'],
  ],
  link: [
    ['{a} и {b} связаны — могут писать друг другу', '{a} and {b} are linked — they may write to each other'],
    ['{a} вправе писать — адресат {b}', '{a} may write — to {b}'],
    ['Канал {a} → {b} открыт, но пока тихо', 'The {a} → {b} channel is open, but quiet for now'],
    ['{a} и {b} на связи', '{a} and {b} are in touch'],
  ],
  wait: [
    ['{a} ждёт: {b}', '{a} is waiting for {b}'],
    ['{a} ждёт ответа. Ответить должен {b}', '{a} awaits an answer. {b} has to reply'],
    ['{a} на паузе — ждёт, пока ответит {b}', '{a} is on hold until {b} replies'],
    ['Пока {b} не ответит, {a} стоит', 'Until {b} answers, {a} stands still'],
  ],
  crowd: [
    ['Оживление в комнате — активных агентов: {n}', 'Busy room — active agents: {n}'],
    ['В комнате движение — агентов за работой: {n}', 'The room is busy — agents at work: {n}'],
    ['Здесь работают сразу несколько агентов: {n}', 'Several agents at work here at once: {n}'],
    ['Комната гудит — активных: {n}', 'The room hums — active: {n}'],
  ],
  gone: [
    ['А нет, {a} уже всё', 'Oh — {a} is already done'],
    ['{a} закончил — ответ ушёл наверх', '{a} is done — the answer went up the tree'],
    ['{a} уже сдал работу', '{a} has already handed in its work'],
  ],
  bornAgent: [
    ['Родился {a}', '{a} is born'],
    ['Появился новый агент — {a}', 'A new agent appears — {a}'],
    ['{a} только что создан', '{a} has just been created'],
    ['Знакомьтесь: {a}', 'Meet {a}'],
  ],
  bornTool: [
    ['Запущен тул {a}', 'The {a} tool is launched'],
    ['Появился тул {a}', 'The {a} tool appears'],
    ['Пошёл в работу тул {a}', 'The {a} tool gets to work'],
  ],
  guiOnly: [
    ['Система ждёт пользователя', 'The system is waiting for the user'],
    ['Всё готово — ждём первую задачу', 'All set — waiting for the first task'],
    ['Пусто и тихо: напишите задачу в золотой тул', 'Empty and quiet: write a task in the golden tool'],
    ['Здесь пока только вы', 'So far it is just you here'],
  ],
};

// таблица текстов: ev_<вид>_<k>
const table = {};
for (const [kind, list] of Object.entries(EV)) list.forEach(([ru, en], k) => { table[`ev_${kind}_${k}`] = { ru, en }; });
const keys = defineTexts('commentary', table);

// → { вид: [ключ] }
export const EVENT_KEYS = Object.freeze(Object.fromEntries(Object.entries(EV).map(([kind, list]) => [kind, list.map((_, k) => keys[`ev_${kind}_${k}`])])));
