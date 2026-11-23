// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕЕСТР МОДЕЛЕЙ ЛЕНТ — одна модель (feed-model.js) на активность, общая для всех мест показа.

   - Счётчик ссылок: место показа берёт модель (acquire) и отдаёт (release). Отданная модель живёт ещё LINGER_MS:
     граф прокрутили туда-обратно — нода вернулась к готовой ленте, без новой подписки и без «пустой ленты» на кадр
     (иначе не восстановить позицию прокрутки). Висящих без мест — не больше LINGER_CAP (старые закрываются первыми).
   - Такт стрима: подписчик часов; пока есть что допечатывать — такт каждый кадр, иначе часы спят.
   - Кто автор (who): природа и подпись по зеркалу (activity-look.js — одно место с графом и деревом). Автор уже умер
     и ушёл из зеркала — короткое имя из id, природа «агент».
   - Тела вложений (bodies.js) и мешок загрузок (uploads.js) — тоже здесь: общие для всех лент; типы чанков либы
     регистрируются при создании. */

import { Clock } from '../../core/clock.js';
import { activityLook, shortId } from '../activity-look.js';
import { KIND } from '../../world/world.js';
import { createFeedModel } from './feed-model.js';
import { createBodies } from './bodies.js';
import { installChunkTypes } from './chunk-types.js';
import { createUploads } from './uploads.js';

const LINGER_MS = 20000;
const LINGER_CAP = 48;
const STOP_PHASES = new Set(['preparing', 'queued', 'sending', 'prefill', 'receiving', 'waiting_retry']);

export function createFeedModels(mirror, commands = null, colors = null) {
  const entries = new Map();     // id активности → { model, refs, idleSince }
  const typing = new Set();      // fn(id, символов ответа, символов размышления) — допечатано на экране (звук печати)
  const bodies = createBodies(mirror);
  const uploads = commands ? createUploads(commands) : null;   // мешок загрузок (вложения из поля ввода)
  installChunkTypes(bodies);

  function who(id) {
    const a = mirror.byId.get(id);
    if (a === undefined) return { nature: 'agent', name: shortId(id) };
    return { nature: mirror.A.kind[a] === KIND.TOOL ? 'tool' : 'agent', name: activityLook(mirror.A, a).title };
  }

  function sweep(now) {
    const idle = [];
    for (const [id, e] of entries) if (e.refs === 0) idle.push([id, e]);
    idle.sort((x, y) => x[1].idleSince - y[1].idleSince);
    for (let k = 0; k < idle.length; k++) {
      const [id, e] = idle[k];
      if (now - e.idleSince >= LINGER_MS || idle.length - k > LINGER_CAP) { e.model.close(); entries.delete(id); }
    }
  }

  const offClock = Clock.add({
    name: 'feeds', order: 15,                       // после зеркала (10), до представлений (20)
    tick(now) {
      for (const e of entries.values()) if (e.model.pending()) e.model.tick(now);
      if (entries.size) sweep(now);
    },
    nextDueMs() {
      let idle = false;
      for (const e of entries.values()) { if (e.model.pending()) return 0; if (e.refs === 0) idle = true; }
      return idle ? 1000 : Infinity;
    },
  });

  // Фаза генерации агента (модуль инференса, решение владельца 30.10): полулокальная мета активности агента
  // inference.phase — queued (ждёт места у провайдера, модель не генерирует) | preparing | sending | prefill | receiving |
  // waiting_retry, нет ключа — не генерирует;
  // inference.phase_progress — доля 0…1, если провайдер её даёт. → { phase, progress } | null
  function phaseOf(id) {
    const a = mirror.byId.get(id);
    const meta = a === undefined ? null : mirror.A.meta[a];
    if (!meta) return null;
    let phase = null, progress = null;
    for (const e of meta) {
      if (e[2] !== 'inference') continue;
      if (e[1] === 'inference.phase' && typeof e[3] === 'string') phase = e[3];
      else if (e[1] === 'inference.phase_progress' && typeof e[3] === 'number') progress = Math.max(0, Math.min(1, e[3]));
    }
    return phase ? { phase, progress } : null;
  }
  // След провала генерации (модуль инференса, письмо головной 10.11): полулокальная мета агента
  // inference.generation_failed — словарь { kind, provider, model, attempts, detail }; снимается удачной генерацией.
  // → обычный объект | null
  function failureOf(id) {
    const a = mirror.byId.get(id);
    const meta = a === undefined ? null : mirror.A.meta[a];
    if (!meta) return null;
    for (const e of meta) {
      if (e[2] !== 'inference' || e[1] !== 'inference.generation_failed') continue;
      const v = e[3];
      if (v instanceof Map) return Object.fromEntries(v);
      return v && typeof v === 'object' ? v : null;
    }
    return null;
  }
  // fn() — у активности поменялось что-то из записи (мета в том числе), она родилась или мир собран заново
  function watchActivity(id, fn) {
    const off = mirror.watch((ch) => {
      const a = mirror.byId.get(id);
      if (ch.resets || (a !== undefined && (ch.attr.includes(a) || ch.created.includes(a) || ch.died.includes(a)))) fn();
    });
    const offView = mirror.worldView?.watch(fn);
    return () => { off(); offView?.(); };
  }

  function canStop(id) {
    if (mirror.worldView && mirror.worldView.state.phase !== 'idle') return false;
    const a = mirror.byId.get(id);
    return a !== undefined && mirror.alive(a) && mirror.A.kind[a] === KIND.AGENT && STOP_PHASES.has(phaseOf(id)?.phase);
  }

  return {
    editorRich: () => mirror.messageEditorRich,
    bodies, uploads, who, phaseOf, failureOf, watchActivity, canStop,
    /* Печать на экране: fn(id активности, символов ответа, символов размышления) — каждый такт допечатки. → снять. */
    onTyping(fn) { typing.add(fn); return () => typing.delete(fn); },
    colors,                      // цвета активностей (activity-color.js): тон ленты — цвет её активности
    /* Модель ленты активности (подписка на зеркало — при первом взятии). */
    acquire(id) {
      let e = entries.get(id);
      if (!e) {
        e = { model: createFeedModel({ open: (fn) => mirror.openFeed(id, fn), who,
          onTyped: (answer, think) => { for (const fn of typing) fn(id, answer, think); } }), refs: 0, idleSince: 0 };
        entries.set(id, e);
      }
      e.refs++;
      return e.model;
    },
    release(id) {
      const e = entries.get(id);
      if (!e || e.refs === 0) return;
      if (--e.refs === 0) { e.idleSince = performance.now(); Clock.wake(); }
    },
    stats() {
      let live = 0, idle = 0, streams = 0;
      for (const e of entries.values()) { if (e.refs) live++; else idle++; if (e.model.pending()) streams++; }
      return { live, idle, streams };
    },
    destroy() { offClock(); for (const e of entries.values()) e.model.close(); entries.clear(); },
  };
}
