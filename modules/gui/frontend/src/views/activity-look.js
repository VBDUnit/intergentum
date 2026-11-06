// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КАК ПОДПИСАНА АКТИВНОСТЬ — одно место для графа и дерева.

   Подпись активности — данные, не текст интерфейса: позже её будет присылать бекенд (саммари
   по ленте от инференса, имя тула). Пока бекенд их не шлёт — то, что есть в модели: у агента — первое слово id, у тула — имя
   тула, у GUI-активности — «GUI» (имя тула launch_gui модуля gui). Через словарь не идёт, на смену языка не меняется. Когда
   подписи придут от бекенда, меняется только этот файл.

   Цвет комнаты — тоже здесь: детерминированный по id (до решения вопроса 12 о цветах), светлота и насыщенность
   постоянные, чтобы рамки были одного веса. Оттенок внешней комнаты — из хеша id; вложенная отходит от оттенка своей
   внешней на 118…158° (около золотого угла, разброс по хешу), иначе хеш мог дать соседям по вложенности почти один
   цвет; через уровень оттенки тоже расходятся (на 236…316°). */

import { KIND } from '../world/world.js';
import { seedOf } from '../core/rng.js';

const KIND_AGENT = KIND.AGENT, KIND_TOOL = KIND.TOOL;

export function isGuiActivity(A, a) {
  return A.kind[a] === KIND_TOOL && A.toolName[a] === 'launch_gui' && A.owner[a] === 'gui';
}

// Короткое имя активности — первое слово после префикса вида: `agent_dab_0617312985_405_blue_chariot` → «dab». Так
// агенты и консьерж называют друг друга в ленте («agent_dab»), и подпись ноды должна совпадать (письмо сессии ролей
// 06.11, трасса clove: в чате «dab» и «lisbon», а на нодах были «chariot» и «lace» — последнее слово). Префикса вида
// нет — последнее слово, как раньше.
const KIND_PREFIXES = new Set(['agent', 'tool', 'room', 'msg', 'chunk', 'mod', 'evt']);
export function shortId(id) {
  const s = String(id), parts = s.split('_');
  if (parts.length >= 2 && KIND_PREFIXES.has(parts[0]) && parts[1]) return parts[1];
  const k = s.lastIndexOf('_');
  return k >= 0 ? s.slice(k + 1) : s;
}

/* → { title, kind }: title — главная подпись (строка дерева, заголовок ноды), kind — вторая строка ноды (вид). */
export function activityLook(A, a) {
  if (isGuiActivity(A, a)) return { title: 'GUI', kind: 'gui' };
  if (A.kind[a] === KIND_TOOL) return { title: A.toolName[a] || shortId(A.id[a]), kind: A.toolName[a] || 'tool' };
  if (A.kind[a] === KIND_AGENT) return { title: shortId(A.id[a]), kind: 'agent' };
  return { title: A.toolName[a] || shortId(A.id[a]), kind: '' };
}

const KIND_ROOM = KIND.ROOM;

function roomHue(A, a, depth) {
  const seed = seedOf(A.id[a]);                       // core/rng.js
  const outer = A.room[a];
  if (depth > 64 || !(outer >= 0 && outer !== a && A.present[outer] && A.kind[outer] === KIND_ROOM)) return seed % 360;
  return (roomHue(A, outer, depth + 1) + 118 + seed % 41) % 360;   // ≈ золотой угол ±20°: и дед не совпадёт с внуком
}

export function roomTone(A, a) {
  return `oklch(0.66 0.12 ${roomHue(A, a, 0)})`;
}

/* Мета модуля gui у активности (полулокальная, владелец gui) → значение | undefined.
   Мета зеркала — список [область, имя, владелец, значение] или null. */
export function guiMeta(A, a, name) {
  const m = A.meta[a];
  if (!m) return undefined;
  for (const e of m) if (e[1] === name && e[2] === 'gui') return e[3];
  return undefined;
}
