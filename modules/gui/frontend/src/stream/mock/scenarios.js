// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Сценарии макета потока. Скорости — на такт макета (по умолчанию 100 мс). Во всех сценариях у активности не больше
// 5–10 детей и одновременно не больше 3 тулов (семья — mock-source.js, canMother).
const base = {
  initial: 100, initialRooms: 4, initialMessages: 6, maxActs: 140,
  birthsPerTick: 2.5, roomRate: 0.03, agentRate: 0.15,
  toolLifeTicks: 30, agentDeathRate: 0.002, roomDeathRate: 0.0005,
  replyStartRate: 0.01, replyTokens: 200, tokensPerAppend: 16,
  attachRate: 0.15, metaRate: 0.02, colorRate: 0.04, notifyRate: 0.02, feedCap: 400,
};

// Темп рождений и смертей «как в жизни» — в 50 раз ниже, чем у «неспокойно»: рождений в 50 раз реже, тулы и агенты
// живут в 50 раз дольше. Ленты (стриминг ответов, вызовы и итоги) — прежние.
const SLOW = 50;

// Большая сцена растёт небольшими комнатами. Четыре ветви на комнату держат дерево неглубоким,
// а короткие ленты и локальные связи в первых четырёх комнатах ограничивают работу при открытии.
const distributedPopulation = Object.freeze({
  minAgents: 1000, agentsPerRoom: 16, roomsPerBranch: 4, linkedRooms: 4, initialMessages: 1,
});

export const SCENARIOS = Object.freeze({
  // Спокойно: ~100 активностей, рождения и смерти редки, пара стримящих агентов. Сценарий по умолчанию.
  calm: { ...base, birthsPerTick: base.birthsPerTick / SLOW, toolLifeTicks: base.toolLifeTicks * SLOW,
    agentDeathRate: base.agentDeathRate / SLOW, roomDeathRate: base.roomDeathRate / SLOW, distributedPopulation },
  // Пусто: только комната GUI с GUI-активностью. Сами активности не появляются. Человек создал агента («Создать
  // агента» на плашке GUI) — агент работает как настоящий: ходами, тул за тулом,
  // изредка субагенты и комната; кончил — простаивает до сообщения человека. Время — реальное (speed 1). Дерево каждого
  // такого агента — не больше treeCap активностей (граница безопасности; в обычной работе до неё не доходит).
  // Провайдер инференса по умолчанию не выбран (noProvider) — как после установки: плашка GUI сначала просит выбрать.
  empty: { ...base, noProvider: true, initial: 0, initialRooms: 1, initialMessages: 0, maxActs: 1000, life: true, speed: 1, treeCap: 20,
    tokensPerAppend: 3, replyStartRate: 0, metaRate: 0, notifyRate: 0, pulseRate: 0, waitRate: 0, attachRate: 0 },
  // Цепочка: золотая нода (GUI) создаёт агента тулом create_agent, тот — следующего и так далее — одна длинная ветка
  // из chain.count агентов, по одному каждые chain.everyTicks тактов (2 в секунду). Постояли chain.holdTicks — все
  // исчезают (с самого глубокого), пауза chain.pauseTicks — и снова. Тест рождений по цепочке и растворения ветки.
  chain: { ...base, initial: 0, initialRooms: 1, initialMessages: 0, maxActs: 100, birthsPerTick: 0, agentDeathRate: 0,
    roomDeathRate: 0, replyStartRate: 0, metaRate: 0, notifyRate: 0, pulseRate: 0, waitRate: 0, attachRate: 0, colorRate: 0,
    chain: { count: 20, everyTicks: 5, holdTicks: 200, pauseTicks: 100 } },
  // Неспокойно: ~100 активностей, но непрерывные рождения и смерти — проверка движка и дерева на постоянной смене.
  busy: { ...base, distributedPopulation },
  // Буря рождений и смертей.
  storm: { ...base, initial: 300, maxActs: 600, birthsPerTick: 6, toolLifeTicks: 8, agentDeathRate: 0.01, roomDeathRate: 0.004,
    replyStartRate: 0.03 },
  // Длинные ленты: мало активностей, тысячи сообщений.
  longfeeds: { ...base, initial: 12, initialRooms: 2, maxActs: 20, initialMessages: 1500, feedCap: 5000, birthsPerTick: 0.05,
    replyStartRate: 0.05 },
  // Нагрузка: 30 тыс. активностей, вялая жизнь.
  stress30k: { ...base, initial: 30000, initialRooms: 300, maxActs: 31000, initialMessages: 1, birthsPerTick: 3, toolLifeTicks: 100,
    replyStartRate: 0.0005, feedCap: 50 },
});
