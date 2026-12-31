// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПОДСВЕТКА НОДЫ ИЗВНЕ И МАРКЕР ОТКРЫТЫХ НАСТРОЕК — единственный хозяин engine.setHighlight (владелец, 15.10.2026).

   Заливка и обводка у движка — отдельные эффекты. Кто их хочет — сообщает через шину:
   - 'hovered' из другого представления (мышь над строкой дерева) — подсвечено наведённое, пока наведено;
   - 'settingsOf' — чьи настройки на виду в панели (ставит activity-settings/settings-focus.js): обведена её нода,
     а если нода за краем экрана — на неё указывает маркер у края (оверлей движка; щелчок по маркеру — перелёт);
   - 'settingsQuiet' — в работе поле с разметкой node_highlight = false (цвет): у комнаты снимается заливка,
     чтобы был виден её настоящий цвет. Обводка ноды сохраняется.
   - 'highlightGroup' — { ids: [id] }: подсвечены сразу несколько нод (наведение на «Написать всем» — получатели);
     у движка это отдельные эффекты 'highlight' на каждое тело (addNodeEffect), не
     одна-на-мир подсветка — с ней не спорят.
   Граф показывает свои наведения сам. Внешние наведения живут независимо.

   Тело ноды может появиться позже или смениться (рождение в такте графа, оживление) — sync() в такте графа сверяет;
   сменилось тело — маркер пересоздаётся на новое (цель маркера движок держит по телу). */

import { Bus } from '../../core/bus.js';
import { t, Lang } from '../../core/lang/index.js';
import { activityLook } from '../activity-look.js';
import { activitySettingsTexts as AT } from '../../activity-settings/texts.js';
import { KIND } from '../../world/world.js';

const STYLE = 'intergentum-settings-of';
const actId = (v) => (v && v.kind === 'activity' ? v.id : null);

export function createNodeHighlight(engine, binding, mirror, ownFrom) {
  const ov = engine.overlay;
  let settingsId = null, quietId = null;
  let marker = -1, markerBody = -1, outline = -1;
  const external = new Map();
  let groupIds = [], wantedIds = new Set();
  const group = new Map();          // тело → хэндл эффекта
  if (ov) ov.defineMarkerStyle(STYLE, {
    // стрелка движка (заглушка стенда): w — для тёмной темы, b — для светлой
    frames: [{ src: { w: 'assets/overlay/marker/arrow_w.png', b: 'assets/overlay/marker/arrow_b.png' } }],
    interval: 0, size: [36, 28], pivot: [1, 0.5], textAt: [0, 0.5],
  });

  const bodyOf = (id) => (id ? binding.nodeOfActivity(id) : -1);
  const label = () => {
    const a = settingsId ? mirror.byId.get(settingsId) : undefined;
    return t(AT.marker, { name: a !== undefined ? activityLook(mirror.A, a).title : settingsId || '' });
  };

  function dropMarker() {
    if (ov && marker >= 0 && ov.isLive(marker)) ov.remove(marker, { fadeMs: 200 });
    marker = -1; markerBody = -1;
  }
  // всё состояние → движок; зовётся на любое изменение
  function apply() {
    const own = bodyOf(settingsId), slot = mirror.byId.get(settingsId);
    const room = slot !== undefined && mirror.A.kind[slot] === KIND.ROOM;
    const hl = room && quietId !== settingsId ? own : -1;
    engine.setHighlight(hl >= 0 ? hl : null);
    outline = engine.setOutlineHighlight(own >= 0 && !room ? own : null);
    if (ov) {
      const body = bodyOf(settingsId);
      if (body !== markerBody || (body >= 0 && !ov.isLive(marker))) {
        dropMarker();
        if (body >= 0) { marker = ov.addMarker({ target: body, asset: STYLE, clickable: true, tooltip: 'hover', text: label() }); markerBody = body; }
      }
    }
    wantedIds = new Set([...groupIds, ...external.values()]);
    if (hl >= 0) wantedIds.delete(settingsId);
    applyGroup();
    engine.wakeUpDude();
  }
  // подсветка группы: снять лишние, добавить недостающие (тела — по текущей привязке)
  function applyGroup() {
    const want = new Set();
    for (const id of wantedIds) { const b = bodyOf(id); if (b >= 0) want.add(b); }
    for (const [b, h] of group) if (!want.has(b) || !engine.nodeFx.isLive(h)) { engine.removeNodeEffect(h); group.delete(b); }
    for (const b of want) if (!group.has(b)) { const h = engine.addNodeEffect(b, 'highlight'); if (h >= 0) group.set(b, h); }
  }
  // тела группы сменились (родилось, ушло, переродилось)? ноды без тела (свёрнута, нет в графе) — не в счёт
  const groupStale = () => {
    let n = 0;
    for (const id of wantedIds) { const b = bodyOf(id); if (b < 0) continue; if (!group.has(b) || !engine.nodeFx.isLive(group.get(b))) return true; n++; }
    return n !== group.size;
  };

  function updateHovers(changes) {
    for (const { key, value, from } of changes) {
      const id = from === ownFrom ? null : actId(value);
      if (id) external.set(key, id);
      else external.delete(key);
    }
    apply();
  }
  const offs = [
    Bus.watchHovers(updateHovers),
    Bus.watch('settingsOf', (v) => { settingsId = actId(v); apply(); }),
    Bus.watch('settingsQuiet', (v) => { quietId = actId(v); apply(); }),
    Bus.watch('highlightGroup', (v) => { groupIds = v && Array.isArray(v.ids) ? v.ids : []; apply(); }),
    Lang.watch(() => { if (marker >= 0 && ov && ov.isLive(marker)) ov.setMarker(marker, { text: label() }); }),
  ];
  settingsId = actId(Bus.get('settingsOf'));
  updateHovers(Bus.hovers());

  return {
    /* такт графа: тело родилось позже или сменилось */
    sync() {
      if (settingsId && (bodyOf(settingsId) !== markerBody || (outline >= 0 && !engine.nodeFx.isLive(outline)))) apply();
      else if ((wantedIds.size || group.size) && groupStale()) { applyGroup(); engine.wakeUpDude(); }
    },
    // отладка из консоли: на какое тело маркер
    get markerBody() { return ov && marker >= 0 && ov.isLive(marker) ? markerBody : -1; },
    destroy() { for (const off of offs) off(); dropMarker(); engine.setHighlight(null); engine.setOutlineHighlight(null); wantedIds.clear(); applyGroup(); },
  };
}
