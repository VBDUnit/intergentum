// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Один сборщик и последнее намерение. Зеркало держит опубликованное представление;
// рабочая модель до завершения всей цепочки недоступна представлениям и запросам тел.
import { createWorld } from './world.js';
import { applyFrameBytes } from './apply.js';

export const sameViewValue = (a, b) => {
  if (a === b) return true;
  if (!a || !b || typeof a !== 'object' || typeof b !== 'object') return false;
  const keys = Object.keys(a);
  return keys.length === Object.keys(b).length && keys.every((k) => sameViewValue(a[k], b[k]));
};

export const sameViewSource = (a, b) => !!a && !!b &&
  a.module === b.module && sameViewValue(a.source, b.source) && a.continuity === b.continuity;

export function createViewLoader({ load, publish, status, replacementWorld = createWorld,
  yieldTask = () => new Promise((r) => setTimeout(r, 0)) }) {
  let desired = null, generation = 0, intent = 0, running = false, disposed = false;
  let model = null, fresh = true, replacement = false, source = null, published = null;
  const current = (g) => !disposed && generation === g && desired && (desired.intent || 0) === intent;
  function invalidate(next) {
    intent = next; generation++;
    if (running) fresh = true;
    status({ phase: 'loading', intent });
  }
  async function pump() {
    if (running || disposed || !desired || (desired.intent || 0) !== intent) return;
    running = true;
    try {
      while (!disposed && desired && (desired.intent || 0) === intent) {
        const g = generation, spec = desired;
        let changed = fresh || !sameViewValue(published, spec);
        if (changed) status({ phase: 'loading', intent, spec });
        try {
          for (;;) {
            const batch = await load({ fresh, revision: spec.revision });
            if (!current(g)) { fresh = true; break; }
            if (batch.gone) { status({ phase: 'gone', intent, spec }); return; }
            if (batch.stale || (spec.revision != null && batch.revision !== spec.revision)) {
              fresh = true; return; // ждём уведомление новой цели
            }
            const frames = batch.frames || [];
            if ((fresh && !batch.reset) || (batch.reset && !frames.length)) throw new Error('world_view: ожидалась новая I/P-цепочка');
            if (batch.more && !frames.length) throw new Error('world_view: more без кадров');
            if (!changed && !frames.length) {
              // Проверка живости не является новой целью и не выключает готовую кнопку.
              status({ phase: 'ready', intent, spec }); return;
            }
            if (!changed) { changed = true; status({ phase: 'loading', intent, spec }); }
            if (batch.reset) { model = replacementWorld(spec); replacement = true; }
            if (!model) throw new Error('world_view: первая порция должна начинаться с reset');
            fresh = false;
            let yieldedAt = performance.now();
            for (const [index, bytes] of frames.entries()) {
              const result = await applyFrameBytes(model, bytes);
              if (!result.ok) throw new Error(`world_view: разрыв цепочки (${result.detail})`);
              if ((result.kind === 'I') !== (!!batch.reset && index === 0)) throw new Error('world_view: reset не соответствует цепочке I/P');
              // Даём worker принять новое намерение, не полагаясь на скорость декодера.
              // Не ставим отдельный таймер на каждый маленький P (браузер ограничивает частоту таймеров).
              if (index === frames.length - 1 || performance.now() - yieldedAt >= 8) {
                await yieldTask(); yieldedAt = performance.now();
              }
              if (!current(g)) break;
            }
            if (!current(g)) { fresh = true; break; }
            if (batch.more) continue;
            const accepted = await publish(model, { spec, replacement, intent });
            if (!current(g) || !accepted) { fresh = true; break; }
            replacement = false;
            published = spec;
            status({ phase: 'ready', intent, spec });
            return;
          }
        } catch (error) {
          fresh = true; model = null;
          if (current(g)) { status({ phase: 'error', intent, spec, error: error.message }); return; }
        }
      }
    } finally { running = false; }
  }
  return {
    invalidate,
    select(spec) {
      if (disposed) return;
      if (!sameViewSource(source, spec)) { fresh = true; model = null; source = spec; }
      if (!sameViewValue(desired, spec)) { generation++; desired = spec; }
      pump();
    },
    poll: pump,
    get busy() { return running; },
    dispose() { disposed = true; generation++; desired = null; model = null; },
  };
}
