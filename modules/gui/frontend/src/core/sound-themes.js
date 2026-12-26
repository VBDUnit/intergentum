// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗВУКОВЫЕ ТЕМЫ — описание каждого набора звуков работы системы данными (решение владельца 03.11: «легко настраивать,
   кастомизировать и добавлять новые темы»). Код озвучки (views/graph/sound.js) ничего не знает о конкретных темах — он
   только читает эти описания; новая тема — новая запись здесь, её название в app/texts.js, иконка в src/icons и пакет assets/sounds/<пакет>.pack
   (tools/build_gui_sounds.py). Порядок записей — порядок в плашке громкости (app/sound-control.js).

   Тема:
     title     — название в плашке: ключ текста (тексты по языкам — app/texts.js, пространство `sound`);
     icon      — значок в плашке: src/icons/<icon>.svg;
     pack      — имя пакета, строка или функция от темы окна ('light' | 'dark');
     kinds     — громкость видов звука в движке, дБ (вид — у каждого звука, `kind`);
     sounds    — событие → звук (события — EVENTS ниже; нет записи — событие молчит);
     tokens    — как звучат токены агентов: voices 'many' (каждый агент своим голосом) | 'one' (один голос на всю
                 систему, не чаще gapMs; cutPrevious — прошлый пик гасить коротко, если ещё звучит);
     thinking  — то же для начала размышления, если оно звучит иначе (по умолчанию — tokens);
     toolTicks — тики работы тулов: gapMs — не чаще на один тул (сверх общего TICK_MIN_MS озвучки).

   Звук:
     file      — основа имени файла в пакете (по умолчанию — имя события); варианты — `основа_1` … `основа_N` подряд
                 с 1, сколько их в пакете, по кругу; нет нумерованных — один файл `основа`;
     variants  — брать не больше стольких вариантов (по умолчанию — все);
     phrases   — для agent_token: варианты сгруппированы по голосам, по perVoice подряд. Голос и регистр
                 закреплены за активностью, фразы случайны, без повтора подряд. intervalsMs — диапазон
                 интервалов между началами фраз каждого голоса, register — разброс скорости между особями,
                 minGain — нижняя граница амплитуды фразы (верхняя — 1);
     kind      — вид звука для движка (громкость вида — `kinds`; по умолчанию — `birth` / `death` / …);
     db        — поправка громкости этого звука, дБ;
     pitch     — разброс высоты на каждое проигрывание: { bag: [полутоны…] — выбор одним случайным (веса — повторами),
                 jitter: доля частоты плавно ± } (нет — ровно); высота меняется вместе со скоростью (пересэмплинг);
     dark      — то же поле `file` для тёмной темы окна (ночь — свой звук). */

// События озвучки (views/graph/sound.js): рождение, раскрытие узелка в ноду, смерть, «узелок растворился»; печать
// в ленту — токен ответа агента, размышление агента (один пик в начале блока), тик работы тула.
export const EVENTS = ['agent_birth', 'agent_unfold', 'agent_death', 'agent_gone', 'agent_token', 'agent_thinking',
  'tool_birth', 'tool_unfold', 'tool_death', 'tool_gone', 'tool_tick'];

// Разброс пиков по замеру записи Prey (владелец 03.11): пики 3,7–10,9 кГц, не по нотам, основная масса — ниже образца
// (−8…0 полутонов), выше — реже. Полутон → вес; сверху плавно ±3 % частоты (≈ ±½ полутона) — высоты между нотами.
const PREY_WEIGHTS = { '-8': 7, '-7': 8, '-6': 5, '-5': 4, '-4': 11, '-3': 6, '-2': 6, '-1': 6, 0: 4, 1: 1, 2: 2, 4: 4,
  5: 1, 6: 2, 7: 2, 8: 2, 9: 1, 10: 2 };
export const PREY_PITCH = Object.freeze({
  bag: Object.freeze(Object.entries(PREY_WEIGHTS).flatMap(([d, w]) => Array(w).fill(+d))),
  jitter: 0.03,
});

// Громкость видов (на слух владельца 03.11): пики токенов агента — −23 дБ; тики тулов — −15 (без второго понижения).
const TICK_DB = -23, TOOL_TICK_DB = -15;

// Восемь голосов прослушанного леса. У каждого свой темп: короткая перекличка чаще, длинные трели реже.
// Нумерация agent_token в пакете по голосам: 1–5, 6–10, …, 36–40. Внутри голоса сохраняем рисунок песни.
const BIRD_PHRASES = {
  perVoice: 5, register: 0.055, minGain: 0.7,
  intervalsMs: [
    [1100, 2300], [950, 2350], [900, 1950], [900, 2150],
    [1350, 2950], [950, 2200], [1000, 2500], [1350, 2900],
  ],
};

// Общее у скайфай-тем: пакет — по теме окна; звуки событий — одноимённые файлы; тики тулов — с разбросом Prey.
const SCIFI_PACK = (theme) => `scifi_${theme}`;
const SCIFI_LIFE = {
  agent_birth: {}, agent_unfold: {}, agent_death: {}, agent_gone: {},
  tool_birth: {}, tool_unfold: {}, tool_death: {}, tool_gone: {},
  tool_tick: { kind: 'tool_tick', pitch: PREY_PITCH },
};

export const SOUND_THEMES = {
  // пик Prey: один вариант, высота каждого пика — по замеру Prey; каждый агент — своим голосом
  scifi_random: {
    title: 'sound.setScifiRandom', icon: 'sound-random', pack: SCIFI_PACK,
    kinds: { tick: TICK_DB, tool_tick: TOOL_TICK_DB },
    sounds: { ...SCIFI_LIFE,
      agent_token: { kind: 'tick', variants: 1, pitch: PREY_PITCH },
      agent_thinking: { file: 'agent_token', kind: 'tick', variants: 1, pitch: PREY_PITCH } },
    tokens: { voices: 'many' },
    toolTicks: { gapMs: 0 },
  },
  // пик Prey: один вариант, ровная высота; один голос на всю систему (созвучие чистых пиков даёт биения — «скрежет»)
  scifi_same: {
    title: 'sound.setScifiSame', icon: 'sound-same', pack: SCIFI_PACK,
    kinds: { tick: TICK_DB, tool_tick: TOOL_TICK_DB },
    sounds: { ...SCIFI_LIFE,
      agent_token: { kind: 'tick', variants: 1 },
      agent_thinking: { kind: 'tick' } },
    tokens: { voices: 'one', gapMs: 110, cutPrevious: true },
    toolTicks: { gapMs: 0 },
  },
  // короткий тик: все варианты по кругу, ровная высота, один голос; тик на 8 дБ громче пика (владелец 03.11)
  scifi_tick: {
    title: 'sound.setScifiTick', icon: 'sound-tick', pack: SCIFI_PACK,
    kinds: { tick: TICK_DB + 8, tool_tick: TOOL_TICK_DB },
    sounds: { ...SCIFI_LIFE,
      agent_token: { file: 'agent_token_v4', kind: 'tick' },
      agent_thinking: { file: 'agent_thinking_v4', kind: 'tick' } },
    tokens: { voices: 'one', gapMs: 110, cutPrevious: true },
    toolTicks: { gapMs: 0 },
  },
  // Лес: у каждого агента своя птица. Размышления — прежний одиночный звук, ночью смерть агента — сова.
  birds: {
    title: 'sound.setBirds', icon: 'sound-birds', pack: 'birds',
    kinds: { tick: -15, tool_tick: TOOL_TICK_DB },
    sounds: {
      agent_birth: {}, agent_unfold: {}, agent_death: { dark: 'night_owl' }, agent_gone: {},
      agent_token: { kind: 'tick', phrases: BIRD_PHRASES, pitch: { jitter: 0.028 } },
      agent_thinking: { kind: 'tick' },
      tool_birth: { db: -10 }, tool_unfold: { db: -10 }, tool_death: {}, tool_gone: {},
      tool_tick: { kind: 'tool_tick' },
    },
    tokens: { voices: 'many' },
    thinking: { voices: 'one', gapMs: 320, cutPrevious: false },
    toolTicks: { gapMs: 320 },
  },
};

export const DEFAULT_THEME = 'scifi_same';
