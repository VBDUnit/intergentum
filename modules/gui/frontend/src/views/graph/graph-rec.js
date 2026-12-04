// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗАПИСЬ ДВИЖЕНИЙ ДВИЖКА (отладка, владелец 19.10.2026: «записать движения и выслать файлом автору движка»).

   Единственный владелец доступа к записи траекторий движка (Graph.recorderOf, engine/recorder.js — ручка движка): граф
   отдаёт сюда свой движок при монтировании, прибор консоли «Запись» зовёт отсюда. Сама запись — целиком у движка
   (покадрово: факт / цель / размер / пин / флаги объектов, камера, ввод, действия; формат intergentum-rec-1, JSON).

   Сохранение файла: в артефакте — способностью страницы `downloads` (зритель подтверждает сохранение); на локальном
   стенде (способности нет) — обычной ссылкой-скачиванием. */

const MAX_OBJECTS = 1024;   // у движка по умолчанию 256 — «спокойно ~100» с тулами и узелками больше

let engine = null;
const rec = () => (engine && window.Intergentum.graph && window.Intergentum.graph.recorderOf ? window.Intergentum.graph.recorderOf(engine) : null);

export const GraphRec = {
  attach(e) { engine = e; },
  detach(e) { if (engine === e) { const r = rec(); if (r && r.isOn()) r.stop(); engine = null; } },
  get ready() { return !!rec(); },
  get on() { const r = rec(); return !!(r && r.isOn()); },
  start() { const r = rec(); return !!(r && r.start({ maxObjects: MAX_OBJECTS })); },
  stop() { const r = rec(); return r ? r.stop() : null; },
  // что идёт / что записано — для прибора
  info() {
    const r = rec();
    if (!r) return null;
    if (r.isOn()) return { on: true, sec: (performance.now() - r.t0) / 1000, frames: r.frames.length, objs: r.objs.length, full: r.full };
    const L = r.last;
    return { on: false, last: L ? { date: L.date, sec: L.durSec, frames: L.frames.length, objs: L.objs.length, full: L.cfg && L.cfg.full } : null };
  },
  // → Promise<{ ok, bytes?, name?, reason? }>; reason — код: no_record
  async save() {
    const r = rec(), L = r && r.last;
    if (!L) return { ok: false, reason: 'no_record' };
    const name = 'intergentum_rec_' + L.date.replace(/[:.]/g, '-').slice(0, 19) + '.json';
    const blob = new Blob([JSON.stringify(L)], { type: 'application/json' });
    const u = URL.createObjectURL(blob), a = document.createElement('a');
    a.href = u; a.download = name; document.body.appendChild(a); a.click();
    setTimeout(() => { URL.revokeObjectURL(u); a.remove(); }, 5000);
    return { ok: true, bytes: blob.size, name };
  },
};
