// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРЕДСТАВЛЕНИЕ «ДЕРЕВО АКТИВНОСТЕЙ» — TreeView библиотеки над зеркалом модели.

   Что показывает: то же, что граф. Дерево по эмиттерам (порядок — порядок рождения); комнаты — рамками
   (сама комната строкой не показывается — она только рамка, как в графе), внутри рамки — корневая активность
   комнаты и её потомки; вложенные комнаты — рамками внутри. Узелки — строками-узелками (вид 'node' либы) и
   держат своих живых потомков, как в графе. GUI-активность — строкой тула «GUI».

   Связь с остальными — через шину:
   - щелчок по строке / рамке → selected {kind: 'activity', id};
   - выделение из другого представления (граф: нода стала приоритетной; инспектор) → строка выделяется, свёрнутые
     предки раскрываются, дерево докручивает до неё (tree.reveal);
   - своя мышь над строкой (onHover либы) → hovered (граф подсвечивает ноду); наведение из другого представления
     (мышь над нодой в графе) → строка выглядит наведённой, только если она в видимой части (tree.setHovered —
     вне видимой части либа вида не показывает), дерево при этом не двигается и ничего не раскрывает;
   - двойной щелчок (onActivate либы) → 'open' (граф летит к ноде — живой и узелку одинаково);
   - мышь над строкой активности → подсказка «последнее сообщение» сбоку (last-message-tip.js; рамки комнат — без неё).
   Щелчки либа распознаёт по id строки, не по узлу DOM: перерисовка строк под потоком щелчков не теряет.

   Как обновляется: TreeView принимает полный снимок (items / rooms / guides) и сам сравнивает его с прошлым по id
   (рождения, смерти, морф «активность → узелок» анимирует сам). Снимок собирается из таблицы активностей зеркала,
   когда зеркало сообщило об изменениях, не чаще раза в REBUILD_MS и только пока дерево видно. Сворачивание ветки —
   стрелка у строки (onToggle); свёрнутые ветки в снимок не входят.

   Снимок, совпадающий с прошлым, не отдаётся — дереву нечего сравнивать. */

import { TreeView } from '../../../vendor/controls/l4/tree.js';
import { Clock } from '../../core/clock.js';
import { Bus } from '../../core/bus.js';
import { activityLook, roomTone, isGuiActivity } from '../activity-look.js';
import { activityCaption } from '../activity-caption.js';
import { KIND, AF } from '../../world/world.js';
import { bindText, t, Lang } from '../../core/lang/index.js';
import { activitiesTexts } from './texts.js';
import { createLastMessageTip } from './last-message-tip.js';

const FROM = 'tree';
const REBUILD_MS = 120;
const KIND_TOOL = KIND.TOOL, KIND_ROOM = KIND.ROOM, ALIVE = AF.ALIVE;
const ROOM_PREFIX = 'room:';

export function createActivityTreeView(params, ctx) {
  const mirror = ctx && ctx.mirror;
  let tree = null, host = null, offClock = null, offs = [], visible = false, dirty = true, last = 0, syncing = false;
  let lastSig = null, revealId = null;
  const collapsed = new Set();
  const stats = { rebuilds: 0, skipped: 0, rows: 0, ms: 0 };
  let tip = null;   // подсказка «последнее сообщение» (только строка под мышью)

  function rebuild() {
    const t0 = performance.now();
    const snap = buildSnapshot(mirror.A, collapsed);
    const sig = signature(snap);
    if (sig !== lastSig) {
      lastSig = sig;
      tree.setItems(snap.items, snap.rooms, snap.guides);
      stats.rebuilds++;
    } else stats.skipped++;
    stats.rows = snap.items.length; stats.ms = performance.now() - t0;
    if (revealId) { const v = revealId; revealId = null; reveal(v); }
  }

  // Ссылка строки или рамки на активность: комната — рамка ('box', 'room:id'), остальное — строка.
  const ref = (id) => {
    const a = mirror.byId.get(id);
    return a !== undefined && mirror.A.kind[a] === KIND_ROOM ? ['box', ROOM_PREFIX + id] : ['row', id];
  };
  const idOf = (kind, id) => (kind === 'box' ? id.slice(ROOM_PREFIX.length) : id);

  // Раскрыть свёрнутых предков активности (цепочка как в снимке: эмиттер; у корневой и сирот комнаты — эмиттер
  // комнаты). → было ли что раскрывать.
  function expandTo(id) {
    const A = mirror.A;
    let a = mirror.byId.get(id), opened = false;
    for (let guard = 0; a !== undefined && a >= 0 && guard < 256; guard++) {
      const e = A.emitter[a], r = A.room[a];
      const isRoot = r >= 0 && A.present[r] && A.root[r] === a;
      let p = -1;
      if (A.kind[a] !== KIND_ROOM && !isRoot && e >= 0 && A.present[e] && e !== a && A.kind[e] !== KIND_ROOM) p = e;
      else if (A.kind[a] === KIND_ROOM && e >= 0 && A.present[e] && A.kind[e] !== KIND_ROOM) p = e;
      else if (r >= 0 && A.present[r]) p = r;
      if (p < 0) break;
      if (A.kind[p] !== KIND_ROOM && collapsed.delete(A.id[p])) opened = true;
      a = p;
    }
    return opened;
  }

  function reveal(id) {
    const [kind, rid] = ref(id);
    tree.reveal(rid, { align: 'nearest', kind });
  }

  const select = (v) => {
    if (syncing) return;
    if (!v) { Bus.set('selected', null, FROM); return; }
    const id = v.kind === 'box' ? v.id.slice(ROOM_PREFIX.length) : v.id;
    Bus.set('selected', { kind: 'activity', id }, FROM);
  };

  return {
    mount(h) {
      host = h;
      host.classList.add('activity-tree');
      const head = document.createElement('div');
      head.className = 'placeholder__head activity-tree__head';
      const title = document.createElement('span');
      title.className = 'placeholder__title';
      bindText(title, activitiesTexts.title);
      head.appendChild(title);
      const body = document.createElement('div');
      body.className = 'activity-tree__body';
      host.append(head, body);
      if (ctx && ctx.feeds) tip = createLastMessageTip(ctx.feeds, (id) => body.querySelector(`[data-rowid="${CSS.escape(id)}"]`));
      tree = new TreeView({
        host: body, items: [], rooms: [], guides: [],
        onSelect: select,
        onToggle: (id) => { if (collapsed.has(id)) collapsed.delete(id); else collapsed.add(id); dirty = true; Clock.wake(); },
        // двойной щелчок — перелёт к ноде, у живой и у узелка одинаково (владелец, 17.10.2026: «должно быть одинаково»,
        // как двойной щелчок по ноде и по вкладке); история во вкладке — меню «Открыть в панели»
        onActivate: (kind, id) => Bus.emit('open', { kind: 'activity', id: idOf(kind, id) }, FROM),
        onHover: (kind, id, key) => {
          Bus.hover(key, id ? { kind: 'activity', id: idOf(kind, id) } : null, FROM);
          // подсказка — только у строк активностей (не рамок, не служебных строк дерева)
          if (tip) tip.hover(key, kind === 'row' && mirror.byId.has(id) ? id : null);
        },
        // Меню активности по правому щелчку или клавише меню / Shift+F10 на выделенной (событие дерева
        // onContextMenu). Дерево само выделяет строку — меню про неё.
        onContextMenu: ctx && ctx.activityMenu ? (kind, id, at) => ctx.activityMenu(idOf(kind, id), at.x, at.y, typeof at.event.pointerId === 'object' ? at.event.pointerId : null) : undefined,
      });

      // Строки зависят только от состава и связей (рождения, смерти, уход, атрибуты); лента сообщений дереву не
      // нужна — на ней не пересобираемся.
      offs.push(Lang.watch(() => { dirty = true; Clock.wake(); }));   // подписи GUI и агентов зависят от языка
      offs.push(mirror.watch((ch) => {
        if (ch.created.length || ch.died.length || ch.gone.length || ch.attr.length || ch.resets) dirty = true;
      }));
      offs.push(Bus.watch('selected', (v, prev, from) => {
        if (from === FROM || !tree) return;
        syncing = true;
        try {
          if (!v || v.kind !== 'activity') { tree.setSelected(null, null); return; }
          const [kind, rid] = ref(v.id);
          tree.setSelected(kind, rid);
        } finally { syncing = false; }
        // строки ещё нет в снимке (свёрнутый предок; или активность только что родилась — пересборка впереди) —
        // докрутить после пересборки
        if (expandTo(v.id) || dirty) { revealId = v.id; dirty = true; Clock.wake(); }
        else reveal(v.id);
      }));
      const hovers = changes => {
        for (const { key, value, from } of changes) {
          const [kind, id] = from !== FROM && value?.kind === 'activity' ? ref(value.id) : [null, null];
          tree.setHovered(kind, id, key);
        }
      };
      offs.push(Bus.watchHovers(hovers));
      hovers(Bus.hovers());

      offClock = Clock.add({
        name: 'tree', order: 20,
        tick(now) {
          if (!visible || !dirty || now - last < REBUILD_MS) return;
          dirty = false; last = now;
          rebuild();
        },
        nextDueMs(now) { return visible && dirty ? Math.max(0, REBUILD_MS - (now - last)) : Infinity; },
      });
    },
    onShow() {
      visible = true;
      tree.onShow(null, {});
      dirty = true; last = 0; lastSig = null;   // скрытое дерево снимков не принимает — после показа отдаём заново
      Clock.wake();
    },
    onHide() { visible = false; if (tip) tip.hide(); if (tree) tree.onHide(); },
    unmount() {
      if (tip) { tip.destroy(); tip = null; }
      if (offClock) offClock();
      for (const off of offs) off();
      offs = [];
      if (tree) tree.destroy();
      tree = null;
    },
    get stats() { return stats; },
    /* Для стендов и отладки. */
    get tree() { return tree; },
  };
}

/* Снимок дерева из таблицы активностей зеркала. Связи — «дети по эмиттеру» односвязными списками в типизированных
   массивах (без объектов на узел), порядок — порядок рождения (время создания, затем слот). */
export function buildSnapshot(A, collapsed) {
  const cap = A.cap;
  const order = [];
  for (let a = 0; a < cap; a++) if (A.present[a]) order.push(a);
  order.sort((x, y) => (A.created[x] - A.created[y]) || (x - y));

  const first = new Int32Array(cap).fill(-1), lastK = new Int32Array(cap).fill(-1), next = new Int32Array(cap).fill(-1);
  const roomFirst = new Int32Array(cap).fill(-1), roomLast = new Int32Array(cap).fill(-1);   // содержимое комнаты: корни
  const roots = [];
  const push = (F, L, parent, a) => { if (L[parent] < 0) F[parent] = a; else next[L[parent]] = a; L[parent] = a; };
  const present = (x) => x >= 0 && x < cap && A.present[x];

  for (const a of order) {
    const e = A.emitter[a], r = A.room[a];
    if (A.kind[a] === KIND_ROOM) {
      if (present(e) && A.kind[e] !== KIND_ROOM) push(first, lastK, e, a);      // комната — ребёнок эмиттера
      else if (present(r)) push(roomFirst, roomLast, r, a);                     // вложенная без эмиттера — внутрь внешней
      else roots.push(a);
      continue;
    }
    const isRoot = present(r) && A.root[r] === a;
    if (!isRoot && present(e) && e !== a && A.kind[e] !== KIND_ROOM) push(first, lastK, e, a);
    else if (present(r)) push(roomFirst, roomLast, r, a);                       // корневая и сироты комнаты
    else roots.push(a);
  }

  const items = [], rooms = [], guides = [];
  const P = (it) => { items.push(it); return items.length - 1; };

  function roomBox(r, level, depth) {
    if (roomFirst[r] < 0) return;                       // пустая комната (корневая ещё не пришла) — рамки нет
    const id = ROOM_PREFIX + A.id[r];
    const spTop = P({ id: `sp:${id}:top`, kind: 'spacer' });
    const from = items.length;
    for (let c = roomFirst[r]; c >= 0; c = next[c]) {
      if (A.kind[c] === KIND_ROOM) roomBox(c, level + 1, depth + 1);
      else walk(c, level + 2, depth + 1);
    }
    const to = items.length - 1;
    const spBot = P({ id: `sp:${id}:bot`, kind: 'spacer' });
    rooms.push({ id, spacerTop: spTop, spacerBot: spBot, from, to, leftLevel: level + 1, depth, color: roomTone(A, r) });
  }

  // содержимое комнаты без рамки (одна верхняя комната)
  function roomContent(r, level, depth) {
    for (let c = roomFirst[r]; c >= 0; c = next[c]) {
      if (A.kind[c] === KIND_ROOM) roomBox(c, level - 1, depth + 1);
      else walk(c, level, depth);
    }
  }

  function walk(a, level, depth) {
    const alive = (A.flags[a] & ALIVE) === 1;
    const hasChildren = first[a] >= 0;
    const open = !collapsed.has(A.id[a]);
    const idx = P({
      id: A.id[a],
      kind: alive ? 'activity' : 'node',
      level,
      data: { label: rowLabel(A, a), sprite: A.kind[a] === KIND_TOOL ? 'tool' : 'agent', hasChildren, expanded: open },
    });
    if (!hasChildren || !open) return idx;
    const firstChild = items.length;
    for (let c = first[a]; c >= 0; c = next[c]) {
      if (A.kind[c] === KIND_ROOM) roomBox(c, level, depth);
      else walk(c, level + 1, depth);
    }
    if (items.length > firstChild) guides.push({ id: `g:${A.id[a]}`, from: firstChild, to: items.length - 1, parentLevel: level });
    return idx;
  }

  // Верхний уровень без лишнего отступа (владелец, 13.10.2026): строки верхних комнат — на уровне 0, рамка комнаты — в
  // левом поле на уровень раньше. Верхняя комната одна (обычно — комната GUI) — рамки нет вовсе: она ничего не отделяет.
  const topRooms = roots.filter((a) => A.kind[a] === KIND_ROOM);
  const lone = topRooms.length === 1 && roots.length === 1 ? topRooms[0] : -1;
  for (const a of roots) {
    if (a === lone) roomContent(a, 0, 0);
    else if (A.kind[a] === KIND_ROOM) roomBox(a, -2, 0);
    else walk(a, 0, 0);
  }
  return { items, rooms, guides };
}

function rowLabel(A, a) {
  if (A.kind[a] === KIND.AGENT) return activityCaption(A, a);
  return isGuiActivity(A, a) ? t(activitiesTexts.gui) : activityLook(A, a).title;
}

/* Подпись снимка: всё, что дерево рисует (строки, рамки, направляющие). Строка, а не хэш, — сравнение точное. */
function signature(snap) {
  let s = '';
  for (const it of snap.items) {
    const d = it.data;
    s += it.id + '|' + it.kind + '|' + (it.level ?? '') + (d ? '|' + d.label.length + ':' + d.label + '|' + d.sprite + '|' + (d.hasChildren ? 1 : 0) + (d.expanded ? 1 : 0) : '') + '\n';
  }
  for (const r of snap.rooms) s += 'R' + r.id + '|' + r.from + '|' + r.to + '|' + r.spacerTop + '|' + r.spacerBot + '|' + r.leftLevel + '|' + r.depth + '|' + r.color + '\n';
  for (const g of snap.guides) s += 'G' + g.id + '|' + g.from + '|' + g.to + '|' + g.parentLevel + '\n';
  return s;
}
