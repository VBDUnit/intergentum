// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗАГОЛОВОК АКТИВНОСТИ ПО МЕТЕ (решение владельца 29.10). Глобальные ключи меты активности — инструкция интерфейсу «покажи
   эту ноду так»; пишет кто угодно (например, счётчик токенов):
   - gui.caption_override — шаблон заголовка. Рендерит бекенд (шаблонизатор ядра, один раз на смену шаблона) и кладёт
     готовый текст полулокальной метой gui `gui.caption`; окно берёт его отсюда. Вместо {{original}} в тексте — метка
     ORIGINAL: её заменяем названием, которое окно показало бы само, на текущем языке;
   - gui.caption_progress — заполнение шапки, 0…100 (число или строка с числом); вне — прижимаем; не число — нет;
   - gui.caption_progress_color — цвет заливки: «#rgb», «#rrggbb» или «r,g,b» (0…255); нет или кривой — цвет движка
     по умолчанию (от фона ноды).
   Полулокальный ключ gui.function задаёт должность в исходном названии. Один текст для графа и дерева. */

import { t } from '../core/lang/index.js';
import { KIND } from '../world/world.js';
import { activityLook } from './activity-look.js';
import { graphTexts } from './graph/texts.js';

const OVERRIDE = 'gui.caption_override', CAPTION = 'gui.caption', PROGRESS = 'gui.caption_progress', COLOR = 'gui.caption_progress_color';
const FUNCTION = 'gui.function';
const OWNER = 'gui';
const ORIGINAL = '⟦original⟧';   // та же метка, что у бекенда (handlers/caption.py)
const DEFAULT_LOOK = { caption: null, progress: null, color: null, functionTitle: null };

export function readCaption(meta) {
  if (!meta) return DEFAULT_LOOK;
  let caption = null, progress = null, color = null, functionTitle = null, override = false;
  for (const [area, key, owner, value] of meta) {
    const name = String(key).toLowerCase();
    if (name === CAPTION && owner === OWNER && typeof value === 'string') caption = value;
    else if (name === FUNCTION && area === 'semilocal' && owner === OWNER && typeof value === 'string' && value.trim()) functionTitle = value;
    else if (area !== 'global') continue;
    else if (name === OVERRIDE) override = true;
    else if (name === PROGRESS) progress = percent(value);
    else if (name === COLOR) color = colorOf(value);
  }
  // шаблон сняли, а готовый текст ещё не убран бекендом — не показываем устаревший
  return { caption: override ? caption : null, progress, color, functionTitle };
}

function percent(v) {
  const n = typeof v === 'number' ? v : typeof v === 'string' && v.trim() !== '' ? Number(v) : NaN;
  if (!Number.isFinite(n)) return null;
  return Math.min(100, Math.max(0, n)) / 100;
}

const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i;
const TRIPLE = /^\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*$/;
function colorOf(v) {
  if (typeof v !== 'string') return null;
  const s = v.trim();
  if (HEX.test(s)) return s;
  const m = TRIPLE.exec(s);
  if (m && [m[1], m[2], m[3]].every((x) => +x <= 255)) return `rgb(${+m[1]}, ${+m[2]}, ${+m[3]})`;
  return null;
}

export function baseActivityCaption(A, a, functionTitle = null, look = activityLook(A, a)) {
  if (A.kind[a] === KIND.AGENT) {
    const id = look.title;
    return functionTitle ? `${functionTitle} ${id}` : t(graphTexts.agentKind, { id });
  }
  return functionTitle ? `${functionTitle} · ${A.toolName[a] || look.kind}` : look.kind;
}

export function activityCaption(A, a, values = readCaption(A.meta[a])) {
  const original = baseActivityCaption(A, a, values.functionTitle);
  return values.caption == null ? original : values.caption.split(ORIGINAL).join(original);
}
