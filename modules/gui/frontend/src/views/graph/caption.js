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
   Заливку рисует движок (Д-39: setNodeLook({ progress, progressColor })). У большинства активностей этих ключей нет —
   работы нет: смотрим только родившиеся и изменённые. */

import { Lang } from '../../core/lang/index.js';
import { KIND } from '../../world/world.js';

const OVERRIDE = 'gui.caption_override', CAPTION = 'gui.caption', PROGRESS = 'gui.caption_progress', COLOR = 'gui.caption_progress_color';
const OWNER = 'gui';
const ORIGINAL = '⟦original⟧';   // та же метка, что у бекенда (handlers/caption.py)

// мета активности → { caption, progress, color } (каждое — значение или null)
function read(meta) {
  let caption = null, progress = null, color = null, override = false;
  if (!meta) return { caption, progress, color };
  for (const e of meta) {
    const name = String(e[1]).toLowerCase();
    if (name === CAPTION && e[2] === OWNER && typeof e[3] === 'string') caption = e[3];
    else if (e[0] !== 'global') continue;
    else if (name === OVERRIDE) override = true;
    else if (name === PROGRESS) progress = percent(e[3]);
    else if (name === COLOR) color = colorOf(e[3]);
  }
  // шаблон сняли, а готовый текст ещё не убран бекендом — не показываем устаревший
  return { caption: override ? caption : null, progress, color };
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
  const applied = new Map();   // id активности → { body, label, progress, color } — что движку уже отдано (label — подпись шапки, поле kind движка)
  const pending = new Set();   // id активностей с ключами, у которых тела ещё нет

  // исходное название — подпись шапки, какую ставит связка графа (шапку движок рисует из поля kind)
  const originalOf = (a) => binding.kindOfActivity(A.id[a]) || '';

  function look(a) {
    const id = A.id[a];
    if (!id || A.kind[a] === KIND.ROOM) return;
    const body = binding.nodeOfActivity(id);
    const v = read(A.meta[a]);
    const was = applied.get(id);
    if (!v.caption && v.progress == null && !was) return;          // ни ключей, ни следа прежних — работы нет
    pending.delete(id);
    if (body < 0) { applied.delete(id); if (v.caption || v.progress != null) pending.add(id); return; }   // тела нет — применим, когда родится (sync)
    const label = v.caption != null ? v.caption.split(ORIGINAL).join(originalOf(a)) : null;
    const next = { body, label, progress: v.progress, color: v.progress != null ? v.color : null };
    const patch = {};
    if (!was || was.body !== body || was.label !== label) patch.kind = label != null ? label : originalOf(a);
    if (!was || was.body !== body || was.progress !== next.progress) patch.progress = next.progress;
    if (!was || was.body !== body || was.color !== next.color) patch.progressColor = next.color;
    if (Object.keys(patch).length) engine.setNodeLook(body, patch);
    if (label == null && next.progress == null) applied.delete(id); else applied.set(id, next);
  }

  for (const a of mirror.byId.values()) look(a);
  const offWatch = mirror.watch((ch) => {
    if (ch.resets || ch.world) { applied.clear(); pending.clear(); for (const a of mirror.byId.values()) look(a); return; }
    for (const list of [ch.created, ch.attr]) for (const a of list || []) look(a);
    for (const a of ch.died || []) { applied.delete(A.id[a]); pending.delete(A.id[a]); }
  });
  // язык сменился — исходное название другое: перерисовать только свои заголовки
  const offLang = Lang.watch(() => {
    for (const id of [...applied.keys()]) { const a = mirror.byId.get(id); if (a !== undefined) { const w = applied.get(id); applied.set(id, { ...w, label: undefined }); look(a); } }
  });

  return {
    /* такт графа: тело родилось позже или сменилось — применить заново */
    sync() {
      for (const [id, w] of [...applied]) if (binding.nodeOfActivity(id) !== w.body) { const a = mirror.byId.get(id); if (a !== undefined) look(a); }
      for (const id of [...pending]) if (binding.nodeOfActivity(id) >= 0) { const a = mirror.byId.get(id); if (a !== undefined) look(a); else pending.delete(id); }
    },
    destroy() { offWatch(); offLang(); applied.clear(); pending.clear(); },
  };
}
