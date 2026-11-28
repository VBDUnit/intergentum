// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОДБОР ЦВЕТА АКТИВНОСТИ — чистые функции (без DOM): переводы sRGB ↔ OKLCH, подбор оттенка в лад с предком и
   соседями, чтение меты gui.color. Пользуется activity-color.js; проверяется тестами (tests/frontend/activity-settings.test.mjs). */

import { seedOf } from '../core/rng.js';

/* Раздача цветов (владелец, 10.11.2026): агентам — весь круг оттенков, насыщенно, но не вырвиглазно; тулам —
   холодные оттенки и бледнее (около 60 % насыщенности агента). Насыщенность раздаётся сразу «экранная»: на экран
   цвет идёт как есть — светлота по теме, насыщенность без потолка и сжатия (выбранный оператором вырвиглазный цвет
   и показывается вырвиглазным). Раздача — OKLCH: оттенки разной природы на одной насыщенности выглядят ровно. */
// холодные оттенки OKLCH для тулов: бирюза … сине-фиолетовый
export const COLD = [195, 285];
export const FULL = [0, 360];
// тулы: шаг отступа от соседа и наименьший зазор между братьями, градусы
const TOOL_STEP = 13, TOOL_GAP = 10;

/* Ряд оттенков агентов (владелец, 10.11.2026): братья берут по очереди первый свободный — сперва семь цветов радуги,
   затем середины между соседними, затем середины середин… Оттенки OKLCH: красный, оранжевый, жёлтый, зелёный, циан,
   синий, фиолетовый. «Свободный» — не ближе AGENT_GAP к оттенку живого брата; ряд кончился — первый же по кругу с
   отступом от хеша. Дети агента идут по тому же ряду, повёрнутому к оттенку родителя: первый — в тонах родителя,
   следующие — дальше по ряду. */
export const RAINBOW = [25, 55, 100, 145, 200, 260, 305];
const AGENT_GAP = 6;
/* Агентам не раздаются циан и синий (владелец, 10.11.2026): дуга оттенков OKLCH от RGB(0, 255, 128) до RGB(128, 0, 255)
   — 151.2° … 293.9° (замер hexToOklch; проверяет тест). Их отдают тулам — холодный ряд целиком внутри дуги. Выбранный
   оператором цвет не ограничен. */
export const AGENT_EXCLUDED = [151.2, 293.9];
const excluded = (h) => h > AGENT_EXCLUDED[0] && h < AGENT_EXCLUDED[1];
const RING = (() => {
  const out = [...RAINBOW];
  let ring = [...RAINBOW];
  for (let level = 0; level < 3; level++) {
    const next = [];
    for (let i = 0; i < ring.length; i++) {
      const x = ring[i], y = ring[(i + 1) % ring.length];
      const mid = ((x + ((((y - x) % 360) + 360) % 360) / 2) % 360);
      out.push(mid);
      next.push(x, mid);
    }
    ring = next;
  }
  return out;
})();
// ряд агентов без исключённой дуги: красный, оранжевый, жёлтый, зелёный, фиолетовый, затем середины…
export const AGENT_HUES = RING.filter((h) => !excluded(h));
const PRIMARY_COUNT = RAINBOW.filter((h) => !excluded(h)).length;

export function topAgentHues(mainRoom) {
  // Один случайный старт на мир: идентификатор главной комнаты одинаков во всех окнах и в кадрах записи.
  const start = mainRoom ? seedOf(mainRoom) % PRIMARY_COUNT : 0;
  if (!start) return AGENT_HUES;
  return [...AGENT_HUES.slice(start, PRIMARY_COUNT), ...AGENT_HUES.slice(0, start), ...AGENT_HUES.slice(PRIMARY_COUNT)];
}

// поворот ряда к родителю: первый ребёнок — на этом отступе от оттенка родителя (не сливается с ним)
const CHILD_SHIFT = 18;
export const L_THEME = { dark: 0.72, light: 0.6 }, L_MID = 0.66;
// насыщенность раздачи: агент — прежний потолок показа (0.13) +10 %, затем ещё +30 % (владелец, 10.11.2026); тул — около
// 60 % агента. Вне охвата экрана на светлоте темы — к краю охвата (oklchToHex).
export const C_AGENT = 0.186, C_TOOL = 0.112;

export const META_COLOR = 'gui.color';

// --- цвет: sRGB ↔ OKLCH ---
const lin = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const gam = (v) => (v <= 0.0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - 0.055);

export function hexToOklch(hex) {
  const m = /^#?([0-9a-f]{6})/i.exec(String(hex || ''));
  if (!m) return null;
  const n = parseInt(m[1], 16);
  const r = lin(((n >> 16) & 255) / 255), g = lin(((n >> 8) & 255) / 255), b = lin((n & 255) / 255);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const mm = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const L = 0.2104542553 * l + 0.793617785 * mm - 0.0040720468 * s;
  const A = 1.9779984951 * l - 2.428592205 * mm + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * mm - 0.808675766 * s;
  return { l: L, c: Math.hypot(A, B), h: ((Math.atan2(B, A) * 180) / Math.PI + 360) % 360 };
}

function oklchToRgb(L, C, h) {
  const a = C * Math.cos((h * Math.PI) / 180), b = C * Math.sin((h * Math.PI) / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  return [
    4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
    -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
  ];
}
// в охват sRGB — уменьшая насыщенность (оттенок и светлота на месте)
export function oklchToHex(L, C, h) {
  let c = C, rgb = oklchToRgb(L, c, h);
  for (let k = 0; k < 24 && rgb.some((v) => v < -1e-4 || v > 1 + 1e-4); k++) { c *= 0.9; rgb = oklchToRgb(L, c, h); }
  return '#' + rgb.map((v) => Math.round(Math.min(1, Math.max(0, gam(Math.min(1, Math.max(0, v))))) * 255).toString(16).padStart(2, '0')).join('');
}
export function hslHue(hex) {
  const n = parseInt(hex.slice(1), 16);
  const r = ((n >> 16) & 255) / 255, g = ((n >> 8) & 255) / 255, b = (n & 255) / 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), d = mx - mn;
  if (d < 1e-6) return 0;
  const h = mx === r ? ((g - b) / d) % 6 : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return Math.round((h * 60 + 360) % 360);
}

// --- подбор ---
// id → 32 бита, одинаково во всех окнах (core/rng.js, генератор «чистой комнаты»)
const hash = (s) => seedOf(s);
const frac = (h, k) => (((h >>> k) & 1023) / 1023);
const gap = (x, y) => { const d = Math.abs(x - y) % 360; return Math.min(d, 360 - d); };
// оттенок в диапазон: внутри — как есть; снаружи — ближайший край
function clampHue(h, [a, b]) {
  if (h >= a && h <= b) return h;
  return gap(h, a) <= gap(h, b) ? a : b;
}
// отражение внутри диапазона (отступы от соседа не выходят за край)
function fold(h, [a, b]) {
  const w = b - a;
  let x = ((h - a) % (2 * w) + 2 * w) % (2 * w);
  return a + (x <= w ? x : 2 * w - x);
}

// оттенок в диапазон природы: у агента — весь круг (по кругу), у тула — холодный ряд (отражением от краёв)
const into = (h, nature) => (nature === 'tool' ? fold(h, COLD) : ((h % 360) + 360) % 360);

/* Подобрать { h, c } для активности: nature — 'agent' | 'tool'; parent — { h, nature } предка или null; taken —
   оттенки уже раскрашенных соседей той же природы. Предок задаёт место на круге: агент — возле оттенка предка; тул —
   оттенок предка, сдвинутый в ближайшую точку холодного ряда (у тула от тула — возле оттенка предка). */
export function pickColor(id, nature, parent, taken, topHues = AGENT_HUES) {
  const hh = hash(id);
  const c = (nature === 'tool' ? C_TOOL : C_AGENT) + (frac(hh, 13) - 0.5) * 0.02;
  return { h: nature === 'tool' ? toolHue(hh, parent, taken) : agentHue(hh, parent, taken, topHues), c };
}

// агент: первый свободный оттенок ряда (у ребёнка — ряд, повёрнутый к родителю; попавший в исключённую дугу — к её
// ближнему краю, чтобы первый ребёнок остался в тонах родителя)
function agentHue(hh, parent, taken, topHues) {
  const turn = parent ? parent.h + CHILD_SHIFT - RAINBOW[0] : 0;
  for (const base of parent ? RING : topHues) {
    let cand = into(base + turn, 'agent');
    if (excluded(cand)) cand = gap(cand, AGENT_EXCLUDED[0]) <= gap(cand, AGENT_EXCLUDED[1]) ? AGENT_EXCLUDED[0] : AGENT_EXCLUDED[1];
    if (taken.every((x) => gap(x, cand) >= AGENT_GAP)) return cand;
  }
  // ряд кончился — случайный оттенок разрешённой дуги
  const width = 360 - (AGENT_EXCLUDED[1] - AGENT_EXCLUDED[0]);
  return into(AGENT_EXCLUDED[1] + frac(hh, 3) * width, 'agent');
}

// тул: холодный ряд; от предка — оттенок предка в холодном ряду; соседи — с отступом
function toolHue(hh, parent, taken) {
  let base = parent ? clampHue(parent.h, COLD) + (frac(hh, 5) - 0.5) * 16 : COLD[0] + frac(hh, 3) * (COLD[1] - COLD[0]);
  base = into(base, 'tool');
  for (let k = 0; k < 16; k++) {
    const off = k === 0 ? 0 : Math.ceil(k / 2) * TOOL_STEP * (k % 2 ? 1 : -1);
    const cand = into(base + off, 'tool');
    if (taken.every((x) => gap(x, cand) >= TOOL_GAP)) return cand;
  }
  return base;
}

// мета → { h, c } | null
export function readStored(meta) {
  if (!meta) return null;
  for (const e of meta) {
    if (e[1] !== META_COLOR || e[2] !== 'gui') continue;
    const v = e[3];
    if (typeof v === 'number' && Number.isFinite(v)) return { h: ((v % 360) + 360) % 360, c: C_AGENT, raw: oklchToHex(L_MID, C_AGENT, v) };
    const o = hexToOklch(v);
    if (o) return { h: o.h, c: o.c, raw: String(v).toUpperCase() };
  }
  return null;
}

// цвет на экран: светлота — темы, оттенок и насыщенность — как есть (вне охвата экрана — к краю охвата)
export function screen(col, L) {
  return oklchToHex(L, col.c, col.h);
}

