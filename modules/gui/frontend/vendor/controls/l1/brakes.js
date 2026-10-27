// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Brakes — тормоза под нагрузкой. Замеряем длительность
// кадра тикера, ведём скользящее среднее и назначаем «уровень тормозов»
// по таблице. Контролы спрашивают Brakes.canDecor() / canRelax() и
// пропускают необязательную работу. Политика — таблица, не if-ы по коду:
// добавить пункт == строчку в POLICY.
//
// Гистерезис: повышаем уровень мгновенно (упало ниже плинтуса — сразу
// экономим), понижаем только после устойчиво хороших кадров (иначе будет
// «мигание» состояний, декор появится и тут же уйдёт).
//
// В M1/M2 сами контролы ещё не знают о тормозах — Brakes лишь публикует
// уровень и счётчики; StatusStrip и debug-панель стенда его покажут.

import {Ticker} from './ticker.js';

// budget/decor/relax:
//   budget — верхняя граница «нормы» уровня в мс на кадр
//   decor  — разрешена ли декоративная работа (анимации-подсвечивания)
//   relax  — режим релаксации: 'all' | 'visible' | 'critical'
//     all      — все пружины тикаются
//     visible  — только пружины, привязанные к видимому окну (флаг у элемента)
//     critical — только критичное (Capture: drag, ввод), остальные заморожены
const POLICY = [
  {level: 0, budget: 12,  decor: true,  relax: 'all'},
  {level: 1, budget: 24,  decor: false, relax: 'visible'},
  {level: 2, budget: Infinity, decor: false, relax: 'critical'},
];

const HISTORY = 30;           // сколько последних кадров держим
const COOLDOWN = 30;          // хороших кадров подряд до понижения уровня
const history = new Float32Array(HISTORY);
let hIdx = 0, hCount = 0;
let goodStreak = 0;

const state = {
  level: 0,
  policy: POLICY[0],
  frameMs: 0,
  avgMs: 0,
  since: 0,       // кадров в текущем уровне
};

function avg() {
  if (hCount === 0) return 0;
  let s = 0;
  for (let i = 0; i < hCount; i++) s += history[i];
  return s / hCount;
}

function chooseLevel(ms) {
  // Ищем самый низкий уровень, чей budget ещё не превышен.
  for (let i = 0; i < POLICY.length; i++) {
    if (ms <= POLICY[i].budget) return i;
  }
  return POLICY.length - 1;
}

function tick() {
  const ms = Ticker.stats.lastFrameMs;
  if (ms <= 0) return;
  history[hIdx] = ms;
  hIdx = (hIdx + 1) % HISTORY;
  if (hCount < HISTORY) hCount++;
  state.frameMs = ms;
  state.avgMs = avg();

  const wanted = chooseLevel(state.avgMs);
  state.since++;

  if (wanted > state.level) {
    // Повышение — мгновенное.
    state.level = wanted;
    state.policy = POLICY[wanted];
    state.since = 0;
    goodStreak = 0;
  } else if (wanted < state.level) {
    // Понижение — только после COOLDOWN хороших кадров подряд.
    goodStreak++;
    if (goodStreak >= COOLDOWN) {
      state.level = wanted;
      state.policy = POLICY[wanted];
      state.since = 0;
      goodStreak = 0;
    }
  } else {
    goodStreak = 0;
  }
}

// Brakes слушает конец кадра — регистрируемся в фазе measure (последней).
Ticker.register('measure', tick);

export const Brakes = {
  get level()   { return state.level; },
  get frameMs() { return state.frameMs; },
  get avgMs()   { return state.avgMs; },
  get since()   { return state.since; },
  get policy()  { return state.policy; },

  // Разрешено ли декоративное действие (пульсации, hover-подсветки, transition'ы декора).
  canDecor() { return state.policy.decor; },

  // Разрешена ли релаксация. `critical=true` — драги/ввод, тикают всегда.
  // `visible=true` — привязана к видимому окну.
  canRelax(critical, visible) {
    const mode = state.policy.relax;
    if (mode === 'all') return true;
    if (mode === 'visible') return critical || visible;
    /* critical */ return !!critical;
  },

  stats() {
    return {
      level:   state.level,
      frameMs: state.frameMs,
      avgMs:   state.avgMs,
      since:   state.since,
      policy:  state.policy,
    };
  },

  // Ручной сброс — для тестов и headless-прогона.
  _reset() {
    hIdx = 0; hCount = 0; goodStreak = 0;
    state.level = 0;
    state.policy = POLICY[0];
    state.frameMs = 0;
    state.avgMs = 0;
    state.since = 0;
  },
};
