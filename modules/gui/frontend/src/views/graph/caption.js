// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗАГОЛОВОК НОДЫ ПО МЕТЕ (решение владельца 29.10). Глобальные ключи меты активности — инструкция интерфейсу «покажи
   эту ноду так»; пишет кто угодно (например, счётчик токенов):
   - gui.caption_override — шаблон заголовка. Рендерит бекенд (шаблонизатор ядра, один раз на смену шаблона) и кладёт
     готовый текст полулокальной метой gui `gui.caption`; окно берёт его отсюда. Вместо {{original}} в тексте — метка
     ORIGINAL: её заменяем названием, которое окно показало бы само, на текущем языке;
   - gui.caption_progress — заполнение шапки, 0…100 (число или строка с числом); вне — прижимаем; не число — нет;
   - gui.caption_progress_color — цвет заливки: «#rgb», «#rrggbb» или «r,g,b» (0…255); нет или кривой — цвет движка
     по умолчанию (от фона ноды).
   Полулокальный ключ gui.function задаёт должность в исходном названии. У большинства активностей этих ключей нет —
   работы нет: смотрим только родившиеся и изменённые. */

import { Lang } from '../../core/lang/index.js';
import { KIND } from '../../world/world.js';

const OVERRIDE = 'gui.caption_override', CAPTION = 'gui.caption', PROGRESS = 'gui.caption_progress', COLOR = 'gui.caption_progress_color';
const FUNCTION = 'gui.function';
const OWNER = 'gui';
const ORIGINAL = '⟦original⟧';   // та же метка, что у бекенда (handlers/caption.py)
const DEFAULT_LOOK = { caption: null, progress: null, color: null, functionTitle: null };

function read(meta) {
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

export function createCaptions(engine, binding, mirror) {
  const A = mirror.A;
  const applied = new Map();   // id активности → вид, уже переданный движку
  const pending = new Set();   // id активностей с ключами, у которых тела ещё нет

  function look(a, refreshLabel = false) {
    const id = A.id[a];
    if (!id || A.kind[a] === KIND.ROOM) return;
    const body = binding.nodeOfActivity(id);
    const v = read(A.meta[a]);
    const was = applied.get(id);
    const customized = v.caption != null || v.progress != null || v.functionTitle != null;
    pending.delete(id);
    if (!customized && !was) return;
    if (body < 0) { applied.delete(id); if (customized) pending.add(id); return; }
    const original = binding.kindOfActivity(id, v.functionTitle) || '';
    const label = v.caption != null ? v.caption.split(ORIGINAL).join(original) : original;
    const birth = binding.birthOfBody(body);
    const next = { body, birth, label, progress: v.progress, color: v.progress != null ? v.color : null };
    const newBody = !was || was.body !== body || was.birth !== birth;
    const patch = {};
    if (newBody || refreshLabel || was.label !== label) patch.kind = label;
    if (newBody || was.progress !== next.progress) patch.progress = next.progress;
    if (newBody || was.color !== next.color) patch.progressColor = next.color;
    if (Object.keys(patch).length) engine.setNodeLook(body, patch);
    if (customized) applied.set(id, next); else applied.delete(id);
  }

  for (const a of mirror.byId.values()) look(a);
  const offWatch = mirror.watch((ch) => {
    if (ch.world) applied.clear();
    for (const { id } of ch.gone || []) { applied.delete(id); pending.delete(id); }
    if (ch.resets || ch.world) {
      pending.clear();
      for (const a of mirror.byId.values()) look(a);
    } else {
      for (const list of [ch.created, ch.attr]) for (const a of list || []) look(a);
    }
    for (const a of ch.died || []) { applied.delete(A.id[a]); pending.delete(A.id[a]); }
  });
  // язык сменился — исходное название другое: перерисовать только свои заголовки
  const offLang = Lang.watch(() => {
    for (const id of [...applied.keys()]) {
      const a = mirror.byId.get(id);
      if (a !== undefined) look(a, true);
    }
  });

  return {
    /* такт графа: тело родилось позже или сменилось — применить заново */
    sync() {
      for (const [id, w] of applied) {
        const body = binding.nodeOfActivity(id);
        if (body === w.body && binding.birthOfBody(body) === w.birth) continue;
        const a = mirror.byId.get(id);
        if (a !== undefined) look(a);
      }
      for (const id of [...pending]) if (binding.nodeOfActivity(id) >= 0) { const a = mirror.byId.get(id); if (a !== undefined) look(a); else pending.delete(id); }
    },
    destroy() { offWatch(); offLang(); applied.clear(); pending.clear(); },
  };
}
