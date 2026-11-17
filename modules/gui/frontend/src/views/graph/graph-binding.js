// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ГРАФ НА МОДЕЛИ — привязка зеркала модели к движку графа.

   Что берёт: изменения зеркала (mirror.watch: created / died / attr / gone; I-кадр приходит ими же) и таблицу активностей A.
   Движок создан в режиме хозяина (hostLifecycle): ни одного решения о существовании тела он сам не принимает —
   все решения у модели мира (у неё данные и одни часы), привязка только исполняет:
   - рождение → demiurge.spawn / spawnRoom + ребро от эмиттера;
   - смерть (нода или комната) → kill: нода сдувается в бусину, у комнаты вспыхивает рамка; бусина висит, сама не тает;
   - узелок дотаял (флаг FADING — шаг 1 растворения, world.js) → dissolve: бусина гаснет, запись и лента в модели ещё
     живы; движок освободил тело (onNodeFreed, Д-26) → mirror.freed — модель отпускает запись (шаг 2), потом приходит
     gone. От кончиков: движок отказывает растворить тело с живым ребёнком, такое тело ждёт в списке и растворяется,
     когда уйдут дети;
   - уход из модели без шага 1 (I-кадр не принёс, страховка по времени, сброс мира) → dissolve;
   - оживление (ушёл узелок и в той же пачке пришла активность с тем же id) → dissolve бусины без гашения
     (fadeMs: 0; индекс движок освобождает через 2–3 такта — новое тело берёт другой) и обычное рождение.
   Позиций не задаёт (укладка — движок).

   Соответствие:
   - комната (вид room) → spawnRoom({ tone, label, emitter: нода эмиттера, parentRoom: тело внешней комнаты });
   - корневая активность комнаты → spawn с parentId = -1 и roomId = комната (движок сам делает её внутренним
     корнем комнаты);
   - прочие → spawn с parentId = нода эмиттера, если эмиттер в той же комнате (иначе — внутренний корень);
   - ребро addEdge(источник, нода, 0 агент | 1 тул): источник — эмиттер активности (в любой комнате), а у корневой
     комнаты — эмиттер самой комнаты (эмиттер корневой у ядра — сама комната; от комнаты ребра нет). Так же делает сам
     движок в spawnStress: ребро от ноды-эмиттера внешней комнаты к корню вложенной;
   - GUI-активность (тул launch_gui модуля gui) → пресет 'gui'.
   Эмиттер, пришедший позже ребёнка (ссылка разрешилась в модели потом), даёт только ребро.

   Готовая замена модели того же источника согласуется по полным ID: совместимые тела сохраняются, дети
   перепривязываются пакетом, отсутствующие тела удаляются от кончиков. Рождение тела имеет отдельный lifetime:
   ни повторный activityId, ни смена событийного u.gen не отнимают у хозяина владение прежним телом.

   Изменения копятся из такта зеркала. В такте графа (до engine.frame) накопленное уходит в движок ОДНОЙ командой
   через его очередь (demiurge.enqueue({op: 'exec'})): у движка единый вход событий — команды исполняются шагом 2
   его тика, а не в любой точке. Прямые вызовы spawn/kill снаружи тика — второй вход, так нельзя (testfeed.js). */

import { isGuiActivity, activityLook, roomTone, guiMeta, shortId } from '../activity-look.js';
import { t, Lang } from '../../core/lang/index.js';
import { graphTexts } from './texts.js';

/* Сколько держится погашенная анимация после последней просьбы (api.graph.holdAnimation вкладки модуля; просьба
   записки рекордера и владельца, 30.10: не дольше секунды). */
export const HOLD_ANIMATION_MS = 1000;
import { KIND, AF } from '../../world/world.js';
import { NOTICE } from '../../stream/command/schema.js';

const KIND_TOOL = KIND.TOOL, KIND_ROOM = KIND.ROOM, ALIVE = AF.ALIVE, FADING = AF.FADING;

// Размер нод агента и тула при рождении (логические единицы) — настройка модуля gui [nodes] (владелец, 15.10.2026),
// бекенд шлёт её уведомлением look; до него — умолчания ниже (агент: пресет движка 280×373 — ширина +20%, высота +30%,
// владелец 13.10.2026; тул — пресет движка). Ставится ручкой setNodeSize сразу после spawn — «размер разворота»; уже
// живые ноды не трогаем (их мог растянуть человек).
export const NODE_SIZE = { agent: [Math.round(280 * 1.2), Math.round(373 * 1.3)], tool: [220, 293] };
// Наименьший размер плашки GUI при ресайзе (владелец, 14.10.2026: мельче — заголовок, поле, «Создать агента» и строка
// ошибки налезают друг на друга). Логические единицы; пресет плашки — 805×397.
export const GUI_MIN_W = 440, GUI_MIN_H = 330;

export function createGraphBinding(engine, mirror, colors = null) {
  const d = engine.demiurge;
  const A = mirror.A;
  // Лимиты ресайза (ручка движка, ставятся при рождении тела): плашке GUI — свой минимум, остальным — по умолчанию.
  const defLimits = window.R26.Demiurge.defaultResizeLimits(engine.cfg);
  d.resizeLimits = (info) => (info.kind === 'gui' ? [GUI_MIN_W, GUI_MIN_H, defLimits[2], defLimits[3]] : defLimits);
  let nodeOf = new Int32Array(1024).fill(-1);     // слот активности → индекс тела движка
  let sgenOf = new Uint32Array(1024);             // поколение слота на момент рождения ноды
  let edgeOf = new Uint8Array(1024);              // ребро от эмиттера уже есть
  let slotOf = new Int32Array(1024).fill(-1);     // индекс тела движка → слот активности
  let bornOf = new Float64Array(1024);            // индекс тела → порядковый номер рождения (родитель всегда раньше детей)
  let deadOf = new Uint8Array(1024);              // индекс тела → 1, если тело уже убито (бусина): повторный kill движка — вторая вспышка смерти
  let born = 0;
  const size = { agent: NODE_SIZE.agent.slice(), tool: NODE_SIZE.tool.slice() };
  const okSize = (v) => Array.isArray(v) && v.length === 2 && v.every((x) => Number.isFinite(x) && x >= 40 && x <= 4000);
  const offLook = mirror.listen('notice', ({ kind, value }) => {
    if (kind !== NOTICE.LOOK || !value) return;
    if (okSize(value.agent_size)) size.agent = value.agent_size.slice();
    if (okSize(value.tool_size)) size.tool = value.tool_size.slice();
  });
  // Тело опознаём по индексу: в режиме хозяина движок тел сам не освобождает (только dissolve и clearWorld), индекс
  // наш до растворения. «i.gen» движка для этого не годится: поколение тела меняется и при жизни (kill в рождении).
  const pending = { created: new Set(), died: new Set(), attr: new Set(), gone: [], freed: false, world: false };   // I-кадр (resets) — те же gone / created / attr
  let reconcile = false;
  const stats = { spawned: 0, killed: 0, dissolved: 0, undissolved: 0, goneUnbound: 0, lost: 0, edges: 0, worlds: 0, instant: 0, freed: 0 };

  const off = mirror.watch((ch) => {
    if (ch.world) {
      // новый мир: всё прежнее сносится целиком (clearWorld в flush), уход старых активностей не нужен
      pending.world = true;
      reconcile = !!ch.reconcile;
      pending.gone.length = 0; pending.created.clear(); pending.died.clear(); pending.attr.clear();
      for (const a of ch.created) pending.created.add(a);
      for (const a of ch.died) pending.died.add(a);
      for (const a of ch.attr) pending.attr.add(a);
      return;
    }
    for (const g of ch.gone) pending.gone.push(g);
    for (const a of ch.created) pending.created.add(a);
    for (const a of ch.died) pending.died.add(a);
    for (const a of ch.attr) pending.attr.add(a);
  });

  function grow(arr, n, fill) {
    if (n < arr.length) return arr;
    const next = new arr.constructor(Math.max(n + 1, arr.length * 2));
    if (fill !== undefined) next.fill(fill);
    next.set(arr);
    return next;
  }

  // Проверяем конкретное рождение, а не обратный индекс activityId → тело: новый одноимённый экземпляр не должен
  // скрывать старый. Если индекс уже переиспользован, lifetime отличается — чужое тело не трогаем.
  const actOf = [];                               // индекс тела → id активности (на момент рождения)
  const lifetimeOf = [];                          // индекс тела → конкретное рождение, независимо от карты activityId
  const kindOfBody = [], roomOfBody = [];
  let lostWarned = false;
  const ours = (i, id) => i >= 0 && id != null && actOf[i] === id && lifetimeOf[i] === d.bodyLifetime(i);
  function lost(i, id, what) {
    stats.lost++;
    if (!lostWarned) { lostWarned = true; console.error(`[graph] тело ${i} активности ${id} пропало у движка без команды хозяина (${what}); такие тела не трогаем — см. stats.lost`); }
  }
  const live = (a) => a >= 0 && a < nodeOf.length && nodeOf[a] >= 0 && sgenOf[a] === A.sgen[a] && A.present[a] && ours(nodeOf[a], A.id[a]);
  const node = (a) => (live(a) ? nodeOf[a] : -1);

  function bind(a, i) {
    nodeOf = grow(nodeOf, a, -1); sgenOf = grow(sgenOf, a); edgeOf = grow(edgeOf, a);
    slotOf = grow(slotOf, i, -1); bornOf = grow(bornOf, i); deadOf = grow(deadOf, i);
    nodeOf[a] = i; sgenOf[a] = A.sgen[a]; edgeOf[a] = 0; slotOf[i] = a; bornOf[i] = ++born; actOf[i] = A.id[a]; deadOf[i] = 0;
    lifetimeOf[i] = d.bodyLifetime(i);
    kindOfBody[i] = A.kind[a]; roomOfBody[i] = A.room[a] >= 0 ? A.id[A.room[a]] : null;
    stats.spawned++;
  }

  // Родить ноду активности; эмиттер и комната — раньше (рекурсия по ссылкам, глубина ≤ высоты дерева).
  function ensure(a, guard) {
    if (live(a)) return nodeOf[a];
    if (!A.present[a] || guard > 64) return -1;
    const room = A.room[a] >= 0 ? ensure(A.room[a], guard + 1) : -1;
    const em = A.emitter[a] >= 0 && A.present[A.emitter[a]] ? ensure(A.emitter[a], guard + 1) : -1;
    if (A.kind[a] === KIND_ROOM) {
      const i = d.spawnRoom({ tone: roomTone(A, a), label: A.toolName[a] || shortId(A.id[a]), emitter: em >= 0 ? em : undefined,
        parentRoom: room >= 0 ? room : undefined, activityId: A.id[a], instant });
      bind(a, i);
      return i;
    }
    const sameRoom = em >= 0 && A.room[A.emitter[a]] === A.room[a];
    const gui = isGuiActivity(A, a), look = activityLook(A, a);
    const i = d.spawn({
      preset: gui ? 'gui' : A.kind[a] === KIND_TOOL ? 'tool' : 'agent',
      parentId: sameRoom ? em : -1,
      roomId: room,
      // подпись — данные (activity-look.js): у тула заголовка нет, вид = имя тула; у агента — короткое имя
      // (первое слово id)
      label: A.kind[a] === KIND_TOOL && !gui ? '' : look.title,
      kind: kindOf(a, look),
      activityId: A.id[a],
      // цвет ноды — цвет активности (activity-color.js); у GUI — свой золотой движка
      tone: !gui && colors ? colors.tone(A.id[a]) || undefined : undefined,
      instant,
    });
    bind(a, i);
    if (!gui && i >= 0) { const s = A.kind[a] === KIND_TOOL ? size.tool : size.agent; engine.setNodeSize(i, s[0], s[1], { animate: false }); }
    tryEdge(a, guard);
    metaLook(a);
    if (!(A.flags[a] & ALIVE) && i >= 0) { if (d.kill(i)) deadOf[i] = 1; stats.killed++; killedAtBirth.add(a); }
    return i;
  }

  // Вид ноды из меты модуля gui (настройки «Внешний вид», полулокальная мета; ставится при рождении и при смене меты):
  //   gui.detached — нода оторвана от укладки (true), нет / false — в укладке (setDetached, патч 32; комнаты не отрываются);
  //   gui.link_to_emitter — линия к эмиттеру: shown | hidden | attached | hover; нет — attached (владелец, 15.10.2026):
  //     «только если присоединена» — видна, пока нода в укладке, у оторванной скрыта. Движку — его режим
  //     (setEmitterLink): attached в укладке → null (умолчание движка, cfg.emitterLinkDefault = 'shown').
  // Движку отдаётся только изменившееся (sent: id активности → { detached, link } — отданные значения).
  const LINK_MODES = new Set(['shown', 'hidden', 'hover']);
  const sent = new Map();
  function metaLook(a) {
    const i = node(a);
    if (i < 0) return;
    const id = A.id[a];
    const detached = guiMeta(A, a, 'gui.detached') === true;
    const v = guiMeta(A, a, 'gui.link_to_emitter');
    const link = LINK_MODES.has(v) ? v : detached ? 'hidden' : null;
    const was = sent.get(id) || { detached: false, link: null };
    if (was.detached !== detached) engine.setDetached(i, detached);
    if (was.link !== link) engine.setEmitterLink(i, link);
    if (detached || link) sent.set(id, { detached, link }); else sent.delete(id);
  }

  // Откуда ведёт ребро в ноду активности: её эмиттер; у корневой комнаты — эмиттер комнаты. → слот или −1.
  // У корневой ядро ставит эмиттером саму комнату (kernel/activities/manager.py: корневая рождается с emitter_id =
  // id комнаты) — ребро от тела комнаты не рисуется (между комнатой и её корнем палок нет, владелец 30.10).
  function edgeSource(a) {
    const e = A.emitter[a];
    if (e >= 0 && A.present[e] && e !== a && A.kind[e] !== KIND_ROOM) return e;
    const r = A.room[a];
    if (r >= 0 && A.present[r] && A.root[r] === a) {
      const re = A.emitter[r];
      if (re >= 0 && A.present[re] && A.kind[re] !== KIND_ROOM) return re;
    }
    return -1;
  }

  function tryEdge(a, guard) {
    if (!live(a) || edgeOf[a] || A.kind[a] === KIND_ROOM) return;
    const src = edgeSource(a);
    if (src < 0) return;
    const em = ensure(src, guard + 1);
    if (em < 0) return;
    d.addEdge(em, nodeOf[a], A.kind[a] === KIND_TOOL ? 1 : 0);
    edgeOf[a] = 1;
    stats.edges++;
  }

  function kill(a) {
    const bound = a >= 0 && a < nodeOf.length ? nodeOf[a] : -1;
    const i = node(a);
    if (i < 0) { if (bound >= 0 && sgenOf[a] === A.sgen[a] && A.present[a]) lost(bound, A.id[a], 'kill'); return; }
    if (deadOf[i]) return;                         // уже бусина: I «назад во времени» прислал её живой, P снова убил (Б-18)
    if (d.kill(i)) { deadOf[i] = 1; stats.killed++; }
  }

  // Отдать накопленное движку одной командой (исполнится шагом 2 ближайшего тика). → было ли что отдавать.
  let queued = false;
  // Снос мира — вне тика движка (из такта графа до engine.frame): clearWorld из команды такта откладывается до конца
  // тика и снёс бы рождения той же команды. Снос убирает и очередь команд движка — недоисполненная наша команда
  // тоже уходит, её изменения относились к старому миру.
  function clearWorld() {
    pending.world = false;
    engine.clearWorld();
    queued = false;
    nodeOf.fill(-1); slotOf.fill(-1); edgeOf.fill(0); deadOf.fill(0); undissolved.clear(); fading.clear(); actOf.length = 0; sent.clear();
    loading = true;
    for (let a = 0; a < A.cap; a++) if (A.present[a]) pending.created.add(a);   // всё, что есть в новом мире
    stats.worlds++;
  }

  function flush() {
    if (pending.world && !reconcile) clearWorld();
    if (queued || !hasPending()) return false;
    queued = true;
    d.enqueue({ op: 'exec', run: () => { queued = false; apply(); } });
    engine.wakeUpDude();
    return true;
  }

  function hasPending() {
    return pending.world || pending.freed || pending.gone.length > 0 || pending.created.size > 0 || pending.died.size > 0 || pending.attr.size > 0;
  }

  // Шаг 1 растворения: узелок помечен FADING — гасим бусину. Тела нет (не родилось, пропало) — модели «освобождено»
  // сразу. fading — слоты, по которым dissolve уже попрошен (флаг держится до gone).
  const fading = new Set();
  function startFade(a) {
    if (fading.has(a)) return;
    fading.add(a);
    const i = a < nodeOf.length && nodeOf[a] >= 0 && sgenOf[a] === A.sgen[a] ? nodeOf[a] : -1;
    if (i < 0) { fading.delete(a); mirror.freed(a, A.sgen[a]); return; }
    dissolveBody(i, A.id[a]);
  }
  // Шаг 2: движок погасил и освободил тело — модель отпускает запись. Тела оживлений и ушедших без шага 1 здесь уже
  // отвязаны (slotOf = −1) — молчим.
  engine.onNodeFreed = (id, info) => {
    const i = info.i, a = i >= 0 && i < slotOf.length ? slotOf[i] : -1;
    if (a < 0 || nodeOf[a] !== i || sgenOf[a] !== A.sgen[a] || actOf[i] !== info.activityId || lifetimeOf[i] !== info.lifetime) return;
    slotOf[i] = -1; nodeOf[a] = -1; undissolved.delete(i); fading.delete(a);
    stats.freed++;
    if (A.present[a] && (A.flags[a] & FADING)) mirror.freed(a, A.sgen[a]);
    pending.freed = true;                          // ждавшие ухода детей — попробовать снова
  };

  // Растворить тело. Отказ движка (у тела живой ребёнок) — тело ждёт в undissolved, пока не уйдут дети.
  const undissolved = new Map();                  // индекс тела → id активности: ушли из модели, движок пока не растворил
  // Оживление (тот же id снова в мире) переназначает id на новое тело — старая бусина тогда уже не «наша» по id;
  // её растворяем в той же пачке до рождения нового (см. apply), поэтому проверка ours() её не задевает.
  function dissolveBody(i, id, fadeMs) {
    if (!ours(i, id)) { undissolved.delete(i); lost(i, id, 'dissolve'); return; }
    if (d.dissolve(i, fadeMs === 0 ? { fadeMs: 0 } : undefined)) { undissolved.delete(i); stats.dissolved++; }
    else undissolved.set(i, id);
  }

  // Применить накопленное — изнутри тика движка.
  // Загрузка мира (первая пачка после создания привязки или после сноса мира) — рождения instant: тела сразу
  // развёрнуты и уложены, без узелков, вспышек и полётов. Дальше — обычные рождения.
  let loading = true, instant = false;
  const killedAtBirth = new Set();               // слоты, убитые в ensure этой пачки (родились мёртвыми)
  // Анимация погашена (вкладка модуля мотает запись — api.graph.holdAnimation): не дольше HOLD_ANIMATION_MS от
  // последней просьбы; включает обратно только время — парной «включи» нет, сломанная вкладка не оставит окно без
  // анимации. Пока погашена: рождения мгновенные (как загрузка мира), растворения — за такт.
  let holdUntil = 0;
  const held = () => performance.now() < holdUntil;
  function apply() {
    if (pending.world && reconcile) { reconcileWorld(); return; }
    killedAtBirth.clear();
    const quiet = held();
    instant = (loading && pending.created.size > 0) || quiet;
    if (loading && pending.created.size > 0) loading = false;
    const hadGone = pending.gone.length > 0 || pending.freed;
    pending.freed = false;
    if (pending.gone.length) {
      // оживление: id ушедшего пришёл снова в этой же пачке — бусину убрать сразу
      const back = new Set();
      for (const a of pending.created) if (A.present[a]) back.add(A.id[a]);
      // от кончиков: тела растворяем в порядке, обратном рождению (ребёнок рождён позже родителя) — движок не
      // откажет из-за ребёнка, который уходит в этой же пачке
      const bodies = [];
      for (const g of pending.gone) {
        const a = g.slot;
        sent.delete(g.id);
        fading.delete(a);
        if (a >= nodeOf.length || nodeOf[a] < 0) { stats.goneUnbound++; continue; }
        const i = nodeOf[a];
        slotOf[i] = -1; nodeOf[a] = -1;
        bodies.push({ i, id: g.id, fast: back.has(g.id) });
      }
      bodies.sort((x, y) => bornOf[y.i] - bornOf[x.i]);
      for (const b of bodies) dissolveBody(b.i, b.id, b.fast || quiet ? 0 : undefined);
      pending.gone.length = 0;
    }
    // тела, ждавшие ухода детей, — после того как ушедшие дети растворены (дети уходят только через gone);
    // повторяем, пока есть успехи
    for (let progress = hadGone; progress && undissolved.size;) {
      const before = undissolved.size;
      for (const [i, id] of [...undissolved].sort((x, y) => bornOf[y[0]] - bornOf[x[0]])) dissolveBody(i, id);
      progress = undissolved.size < before;
    }
    // Перерождение: тело в графе разошлось с моделью, а слот тот же (I-кадр сохранил слот узелку, world.js
    // upsertActivity, Б-18) — тело бусиной, а активность жива, или тело уже гаснет, а таяние в модели снято. Воскресить
    // тело движок не умеет: бусину растворяем без гашения, гаснущее просто отпускаем, активность рождается заново.
    const reborn = [];
    for (const set of [pending.attr, pending.died]) for (const a of set) {
      if (a >= nodeOf.length || nodeOf[a] < 0 || sgenOf[a] !== A.sgen[a] || !A.present[a]) continue;
      const i = nodeOf[a];
      const dissolving = fading.has(a) && !(A.flags[a] & FADING);
      if (!dissolving && !(deadOf[i] && (A.flags[a] & ALIVE))) continue;
      slotOf[i] = -1; nodeOf[a] = -1; fading.delete(a); sent.delete(A.id[a]);
      if (!dissolving) dissolveBody(i, A.id[a], 0);
      reborn.push(a);
    }
    for (const a of reborn) ensure(a, 0);
    for (const a of pending.created) ensure(a, 0);
    // узелок, пришедший уже гаснущим (загрузка мира, снос), — сразу на шаг 1
    for (const a of pending.created) if (A.present[a] && (A.flags[a] & FADING)) startFade(a);
    // родилась уже мёртвой — убита в ensure; второй kill в такте рождения ломает рождение у движка (12.10.2026:
    // spawn + kill + kill → тело освобождается без dissolve)
    for (const a of pending.died) if (!killedAtBirth.has(a)) kill(a);
    killedAtBirth.clear();
    for (const a of pending.attr) {
      if (A.present[a] && (A.flags[a] & FADING)) { startFade(a); continue; }
      // ссылка разрешилась позже (эмиттер, комната, корневая): ребро, если его ещё нет; у комнаты — ребро её корневой
      if (A.kind[a] === KIND_ROOM) { const r = A.root[a]; if (r >= 0) tryEdge(r, 0); }
      else { tryEdge(a, 0); metaLook(a); }
    }
    pending.created.clear(); pending.died.clear(); pending.attr.clear();
    stats.undissolved = undissolved.size;
    if (instant) stats.instant++;
    instant = false;
  }

  // Новая модель того же источника: переназначаем слоты по полным ID, а тела сохраняем.
  // Никакой рекурсии удаления/повторного полного сканирования на каждый ушедший узел.
  function reconcileWorld() {
    pending.world = false; reconcile = false; instant = true;
    const previous = new Map(), owned = [];
    for (let i = 0; i < actOf.length; i++) if (ours(i, actOf[i])) {
      owned.push(i);
      const a = slotOf[i];
      if (a >= 0 && nodeOf[a] === i) previous.set(actOf[i], i);
    }
    nodeOf.fill(-1); slotOf.fill(-1); edgeOf.fill(0); fading.clear(); undissolved.clear();
    const kept = new Set(), active = [];
    for (let a = 0; a < A.cap; a++) if (A.present[a]) {
      active.push(a);
      const i = previous.get(A.id[a]), room = A.room[a] >= 0 ? A.id[A.room[a]] : null;
      if (i === undefined || kindOfBody[i] !== A.kind[a] || roomOfBody[i] !== room) continue;
      nodeOf = grow(nodeOf, a, -1); sgenOf = grow(sgenOf, a); edgeOf = grow(edgeOf, a);
      nodeOf[a] = i; slotOf[i] = a; sgenOf[a] = A.sgen[a]; kept.add(i);
      d.setBodyAlive(i, !!(A.flags[a] & ALIVE)); deadOf[i] = A.flags[a] & ALIVE ? 0 : 1;
    }
    // Все сохранившиеся уже привязаны: ensure не создаст копию из-за нового номера слота.
    for (const a of active) ensure(a, 0);
    const parents = [], edges = [];
    for (const a of active) {
      const i = node(a), room = node(A.room[a]), em = node(A.emitter[a]);
      const sameRoom = em >= 0 && A.room[A.emitter[a]] === A.room[a];
      parents.push({ i, parent: A.kind[a] === KIND_ROOM ? em : sameRoom ? em : room });
      const src = edgeSource(a);
      if (A.kind[a] !== KIND_ROOM && src >= 0 && node(src) >= 0) {
        edges.push([node(src), i, A.kind[a] === KIND_TOOL ? 1 : 0]); edgeOf[a] = 1;
      }
      metaLook(a);
      const look = activityLook(A, a), gui = isGuiActivity(A, a);
      engine.setNodeLook(i, { label: A.kind[a] === KIND_TOOL && !gui ? '' : look.title,
        kind: kindOf(a, look),
        ...(A.kind[a] === KIND_ROOM ? { tone: roomTone(A, a) } : !gui && colors ? { tone: colors.tone(A.id[a]) } : {}) });
    }
    if (!d.reparentBodies(parents)) throw new Error('graph: результирующее дерево тел некорректно');
    d.replaceEdges(edges);
    const removed = owned.filter((i) => !kept.has(i));
    for (const i of d.dissolveBodies(removed, { fadeMs: 0 })) undissolved.set(i, actOf[i]);
    stats.dissolved += removed.length - undissolved.size; stats.undissolved = undissolved.size;
    for (const id of sent.keys()) if (!mirror.byId.has(id)) sent.delete(id);
    pending.created.clear(); pending.died.clear(); pending.attr.clear(); pending.gone.length = 0; pending.freed = false;
    killedAtBirth.clear(); loading = false; instant = false;
  }

  // Заголовок ноды: у агента — «Агент 1b» на языке интерфейса (слово — интерфейс, имя из id — данные); у тула — имя
  // тула, у GUI — своё (activity-look.js). Язык сменился — заголовки агентов на лету.
  function kindOf(a, look = activityLook(A, a)) {
    return A.kind[a] === KIND.AGENT ? t(graphTexts.agentKind, { id: shortId(A.id[a]) }) : look.kind;
  }
  const offLang = Lang.watch(() => {
    for (let a = 0; a < nodeOf.length; a++) if (A.kind[a] === KIND.AGENT) { const i = node(a); if (i >= 0) engine.setNodeLook(i, { kind: kindOf(a) }); }
  });

  // Цвет активности поменялся (мета gui.color, тема) — вид ноды на лету. ids null — все тела.
  const offColors = colors ? colors.watch((ids) => {
    const each = (a) => { const i = node(a); if (i >= 0 && !isGuiActivity(A, a)) engine.setNodeLook(i, { tone: colors.tone(A.id[a]) }); };
    if (ids) { for (const id of ids) { const a = mirror.byId.get(id); if (a !== undefined) each(a); } }
    else for (let a = 0; a < nodeOf.length; a++) if (nodeOf[a] >= 0 && A.present[a] && A.kind[a] !== KIND_ROOM) each(a);
  }) : null;

  // Начальная загрузка: всё, что уже есть в зеркале.
  for (let a = 0; a < A.cap; a++) if (A.present[a]) pending.created.add(a);

  return {
    flush,
    stats,
    // погасить анимацию на HOLD_ANIMATION_MS от этого вызова (повторный — продлевает от себя)
    holdAnimation() { holdUntil = performance.now() + HOLD_ANIMATION_MS; },
    hasPending: () => !queued && hasPending(),
    // id активности → индекс тела движка (или −1); бусина — тоже тело активности
    nodeOfActivity(id) { const a = mirror.byId.get(id); return a === undefined ? -1 : node(a); },
    /* Активность тела (или null): своё тело — по записи рождения. */
    activityOfNode(i) { const id = actOf[i]; return ours(i, id) ? id : null; },
    /* Подпись шапки ноды активности, какой её ставит связка («Агент b», у тула — его вид); нет такой — null.
       Исходное название для заголовка по мете (caption.js). */
    kindOfActivity(id) { const a = mirror.byId.get(id); return a !== undefined ? kindOf(a) : null; },
    destroy() { off(); offLook(); offLang(); if (offColors) offColors(); engine.onNodeFreed = null; },
  };
}
