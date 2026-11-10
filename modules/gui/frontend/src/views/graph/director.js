// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕЖИССЁР-ОПЕРАТОР — камера сама показывает, где движуха (владелец, 21.10.2026; как камера GTA, когда отходишь от
   игры, но включается только вручную — кнопка с камерой в полосе над графом).

   Про модули режиссёр не знает ничего: всё, что он видит, — стандартная модель мира (рождения, смерти, изменения лент
   у любой активности) и импульсы связей «кто кому написал». Чей тул и зачем — ему всё равно.

   ТРИ СЛОЯ.
   1. Интерес (rankRegions — чистая функция, тесты). События греют активности («жар», полураспад HALF_MS); области:
      solo — агент, который много делает (и его горячие тулы); dialog — пара, пишущая друг другу (a — автор последнего
      письма, b — адресат); brood — родитель и только что родившиеся дети (всплеск рождений — «внезапное», p3); crowd —
      комната, где горячо у нескольких и они при этом пишут (идёт генерация — мета модуля инференса inference.phase;
      жар один не годится: его дают и полученное письмо, и рождение — спящий агент считался «активным», владелец 30.10;
      кучно вокруг самого горячего). Очки — жар × вес вида × новизна.
   2. Эпизод — какую область показывать. Темп мира (тихо / норма / кипит) задаёт длины эпизодов. Уйти раньше времени —
      только на границе плана и если новая область интереснее текущей в K раз и выше порога (гистерезис; порог после
      смены поднят и затухает). Следующую берём не жадно, а случайно из трёх лучших (softmax) — против пинг-понга; на
      прошлую область 25 с не возвращаемся (кроме внезапного). Внезапное прерывает план не раньше чем через 2 с.
   Общий план всего — не «вписать мир»: горячие ноды рамкой общего плана (не дальше, чем карточки полные).
   3. Идиома и оператор (director-shots.js): эпизод — серия планов (общий / средний / двойка / ближний) по идиоме вида
      области; переходы — плавно или склейкой по правилам крупности; на стоянке — медленный наезд, отъезд или дрейф.
      В диалоге ближний план автора кончается на импульсе — склейка на адресата (реакционный план).
   Субтитры внизу кадра — что показываем (меняются с эпизодом), на языке интерфейса (texts.js, directorTexts). Герой
   завершился посреди плана — субтитр сразу «А нет, он уже всё», подержать и уйти.
   Прилетели — проверить, видны ли герои; нет — догнать («а где они? а, вот они»), на стоянке — проверять дальше.
   Герои обычных сцен — только КАРТОЧКИ (узелки и тела, ещё летящие к месту, — нет: по ним кадр улетал в ×11). Сцены узелка
   нет: узелок — точка в несколько px, рядом с родителем-карточкой в кадре виден только родитель, а подпись говорит про
   тул (владелец, 21.10.2026: «показывает агента» — убрать).

   СУБТИТРЫ — два режима (переключатель в полосе; владелец, 22.10.2026: «вдруг выйдет стрёмно — откатиться»):
   - «события» (прежний): подпись области — с началом эпизода;
   - «рассказ» (по умолчанию): фраза на каждый план, когда камера прилетела, — комментатор (commentary/commentator.js): про
     событие или тезис о системе — по тому, что реально в кадре. Держится по времени чтения (план растягивается).
   Режим помнится (localStorage; нет памяти — «рассказ»).

   ТОЛЬКО GUI (владелец, 22.10.2026). В мире одна активность, и это GUI, — режиссёр показывает её статично (без
   перелётов и дрейфа): «Система ждёт пользователя». Пришёл новый мир в таком виде — режиссёр включается сам (бывшая
   автокамера «первого агента» стала частным случаем: человек создал агента — область появилась, камера поехала).
   Пока стоим на GUI, работа человека с ним (щелчок, ввод) режиссёра не выключает — камера не мешает; навигация — да.

   Выключается совсем, если человек тронул камеру (camera-owner.js), и кнопкой. Вкладку не видно — ждёт.

   createDirector({ engine, host, mirror, binding, links, lines, inView, cam, wake, isVisible }) → { on, setOn(v),
   toggle(), watch(fn), story, setStory(v), toggleStory(), watchStory(fn), tick(now), nextDueMs(now), debug(), destroy() } */

import { KIND } from '../../world/world.js';
import { Lang, t } from '../../core/lang/index.js';
import { createRng } from '../../core/rng.js';
import { shortId, activityLook, isGuiActivity } from '../activity-look.js';
import { directorTexts as DT, graphTexts } from './texts.js';
import { createCommentator } from './commentary/commentator.js';
import { pickTitle } from '../../files/settings/model.js';
import { pickIdiom, shotMs, SHOT_MIN_S, createOperator, BEAD_WORLD } from './director-shots.js';
import { NODE_SIZE } from './graph-binding.js';
import { attentionOf } from './attention.js';

// ── жар ──
const HALF_MS = 9000;                 // полураспад жара
// импульс — автору больше, чем адресату (урок HLTV: показывать действие, а не следствие)
const HEAT = { agentBorn: 6, toolBorn: 1.2, toolBornParent: 0.8, childBornParent: 2.5, died: 1.2, feedAgent: 0.7,
  feedTool: 0.4, feedToolParent: 0.3, pulse: 2.5, pulseFrom: 1.5, pulseTo: 1,
  // агент генерирует (мета модуля инференса inference.phase) — жар непрерывно, в секунду: модель думает, а лента может
  // не меняться (размышление приходит целиком в конце), — и пашущий агент для режиссёра остывал до «спящего»
  // (владелец 06.11). Установившийся жар ≈ generating · HALF_MS / ln 2 ≈ 10.
  generating: 0.8 };

/* Агент пишет — идёт генерация: полулокальная мета модуля инференса inference.phase — любая фаза, кроме queued (стоит
   в очереди к провайдеру, модель не генерирует; письмо головной 10.11); нет ключа — не пишет. */
export const isGenerating = (meta) => !!meta && meta.some((e) => e[2] === 'inference' && e[1] === 'inference.phase'
  && typeof e[3] === 'string' && e[3] !== 'queued');
const BROOD_MS = 30000;               // «только что родились» — окно для brood
const P3_MS = 10000, P3_BURST = 3;    // внезапное: ≥ P3_BURST рождений у одного родителя за P3_MS
// ── области ──
const MIN = { solo: 2.5, dialog: 3, brood: 2, crowdAgent: 1.2 };
const ASK_BASE = 6;                   // тул задался вопросом к человеку — тихо, но важно: кандидат всегда, и заметный
const WAIT_BASE = 3;                  // ожидание — кандидат всегда (базовый жар), очки скромнее активных областей
const LINK_MIN_WORLD = 900;            // связь короче (между центрами, в мире) — не сцена: дуга низкая, боке и параллакса нет
const LINK_BASE = 2;                  // связь без переписки — тоже кандидат (базовый жар), скромнее ожидания
const WEIGHT = { solo: 1, dialog: 1.35, brood: 1.25, crowd: 0.9, wait: 0.9, link: 0.8 };
// СЦЕНЫ СТРЕЛОК — квота: ожидание и связь тихие по природе и по жару не выигрывают никогда (замер v145: за минуты —
// ни одной; владелец: «ни разу не видел»). Поэтому в такой доле выборов берётся лучшая из них, если есть
const LINE_TYPES = new Set(['wait', 'link', 'dialog']);
const CROWD_MIN_AGENTS = 3, CROWD_MAX = 4, BROOD_MAX = 5, SOLO_TOOLS = 2;
// «недавно смотрели» — мягкое понижение (владелец 06.11: жёсткий запрет «не возвращаться 25 с» и новизна ×0,3 уводили
// камеру к бездельнику, пока другой пашет): сразу после показа ×(1 − NOVELTY_CUT), остывает за NOVELTY_MS
const NOVELTY_MS = 30000, NOVELTY_CUT = 0.5;
// ── эпизоды (ресерч §5.5) ──
const TEMPO = { top: 5, calm: 2, busy: 14 };   // темп — средний жар TOP самых горячих агентов (не сумма: она растёт с
                                                // размером мира); calm и ниже — тихо, busy и выше — кипит
const TIER = {                                  // по темпу: тихо → норма → кипит (между — плавно)
  shotK: [1.5, 1.0, 0.7],                       // множитель длительности планов
  epMin: [12000, 8000, 6000], epMax: [26000, 18000, 12000],
  gain: [1.3, 1.2, 1.2],                        // гистерезис: новая интереснее текущей во столько раз
  temp: [0.6, 0.3, 0.3],                        // «температура» случайного выбора из трёх лучших
};
const FLOOR_MIN = 3, FLOOR_HALF_MS = 10000;     // порог для смены: после смены ×1,5, затухает с полураспадом 10 с
// ВЫБОР СЛЕДУЮЩЕЙ СЦЕНЫ — розыгрыш по активности (владелец 06.11): вес сцены — очки^PICK.gamma; вероятность каждой —
// не больше PICK.maxP (камера никогда не залипает на одном) и не меньше min(PICK.minP, PICK.floorTotal / число сцен)
// (никого не забывает совсем; все «полы» вместе — не больше floorTotal). Кандидаты — все области слоя 1 и каждый
// агент-карточка, которого среди них нет, — «тихой» сценой с очками PICK.idle.
export const PICK = { maxP: 0.8, minP: 0.15, floorTotal: 0.3, gamma: 1.5, idle: 0.4 };
// сцена тихая (активность — очки без базового жара связи и ожидания — ниже QUIET.act): короче и уступает живой
const QUIET = { act: 1.5, epMs: 5000, yieldMs: 3000, gain: 1.5 };
const FRESH_MS = 60000;                         // область не видели столько — «новая»: первый план не ближний
const P3_AFTER_MS = 2000;                       // внезапное прерывает план не раньше
const LOOK_MS = 1500;                           // на стоянке — проверять, видны ли герои, так часто
const CATCH_MAX = 3;                            // догонять за план не больше стольких раз
const GONE_HOLD_MS = 2500;                      // «а нет, он уже всё» — подержать и уйти
// УЗЕЛКИ (завершившиеся активности) — редкая сцена: «это был тул такой-то» (владелец, 21.10.2026: раз в 5 реже обычного)
// каждый N-й эпизод — общий план всего мира; в маленьком мире (≤ SMALL_WORLD карточек) — чаще: областей там две-три, и
// без общего плана режиссёр часами качался между ними, не показывая остальных (владелец, 22.10.2026: «20 сцен подряд
// одни и те же двое»)
const ESTABLISH_EVERY = 6, ESTABLISH_EVERY_SMALL = 3, SMALL_WORLD = 12;
const TICK_MS = 500;
const GUI_RETELL_MS = 12000;
const CALM_LEAVE_MS = 3500;
const NEWCOMER_WAIT_MS = 8000;          // первого новенького ждём, пока развернётся его карточка, не дольше            // «всё тихо» прерывается появившимся интересным не раньше стольких после прилёта           // стоим на GUI — в «рассказе» фраза сменяется так часто
const STORY_KEY = 'fmaos.director.story';   // режим субтитров: '1' — рассказ, '0' — события
// Субтитр сцены — не на каждую смену сцены, а с этой вероятностью (владелец, 30.10: на каждую — надоедает; 02.11: 1/3 —
// скучно, 9/10). Решается один раз на эпизод; события внутри сцены (ушёл агент) и смена режима субтитров человеком — как
// прежде.
const SUB_CHANCE = 9 / 10;
const SUB_SWAP_MS = 440;              // субтитр гаснет столько, прежде чем смениться (transition .director-sub)

const lerp = (a, b, k) => a + (b - a) * k;
const tier = (arr, busy) => (busy < 0.5 ? lerp(arr[0], arr[1], busy * 2) : lerp(arr[1], arr[2], (busy - 0.5) * 2));

/* Жар с ленивым остыванием: id → { h, t }. */
function heatMap() {
  const m = new Map();
  const val = (e, now) => (e ? e.h * Math.pow(0.5, (now - e.t) / HALF_MS) : 0);
  return {
    add(id, v, now) { const e = m.get(id); const h = val(e, now) + v; m.set(id, { h, t: now }); },
    get(id, now) { return val(m.get(id), now); },
    entries(now) { const out = []; for (const [k, e] of m) { const v = val(e, now); if (v < 0.02) m.delete(k); else out.push([k, v]); } return out; },
    clear() { m.clear(); },
  };
}

/* СЛОЙ 1 — области и их очки. snap: { now, agents: [{ id, room }], tools: [{ id, emitter }], heat(id), pairs: [[a, b, h]],
   broods: [{ id, kids: [id], h, burst? }], shownAt(key) → время | undefined, pos?(id) → { x, y } | null } → [{ type, key, ids, score,
   heat, info }] по убыванию. pos — где нода (любые единицы): толкучку снимаем КУЧНО — самый горячий и ближайшие к нему
   горячие соседи, иначе кадр растягивается на всю комнату и нод не разобрать. */
export function rankRegions(snap) {
  const { now, heat } = snap;
  const out = [];
  const novelty = (key) => { const at = snap.shownAt(key); return at === undefined ? 1 : 1 - NOVELTY_CUT * Math.exp(-(now - at) / NOVELTY_MS); };
  // act — активность сцены: жар без постоянной базы (у связи и ожидания база держит их в кандидатах, но это не «шевелится»)
  const push = (type, key, ids, h, info, base = 0) => out.push({ type, key, ids, heat: h, act: h - base, score: h * WEIGHT[type] * novelty(key), info });

  const toolsOf = new Map();
  for (const x of snap.tools) { if (!toolsOf.has(x.emitter)) toolsOf.set(x.emitter, []); toolsOf.get(x.emitter).push(x.id); }

  // solo — агент и его самые горячие тулы; тул агента задался вопросом к человеку — герой плана он (snap.asking)
  for (const g of snap.agents) {
    const ha = heat(g.id);
    const tools = (toolsOf.get(g.id) || []).map((id) => [id, heat(id)]).sort((p, q) => q[1] - p[1]).slice(0, SOLO_TOOLS).filter((p) => p[1] > 0.05);
    const ask = (toolsOf.get(g.id) || []).find((id) => snap.asking && snap.asking.has(id)) || null;
    let h = ha + 0.5 * tools.reduce((s, p) => s + p[1], 0);
    if (ask) h += ASK_BASE;
    if (h < MIN.solo) continue;
    const hot = ask || (tools.length && tools[0][1] > ha * 0.5 ? tools[0][0] : null);
    const ids = [g.id, ...tools.map((p) => p[0])];
    if (ask && !ids.includes(ask)) ids.push(ask);
    push('solo', 'solo:' + g.id, ids, h, { a: g.id, tool: hot, ask: !!ask });
  }
  // dialog — пара по импульсам
  for (const [a, b, hp] of snap.pairs) {   // a — кто писал последним (автор), b — кому
    if (hp < MIN.dialog) continue;
    push('dialog', 'dialog:' + [a, b].sort().join('|'), [a, b], hp + 0.3 * (heat(a) + heat(b)), { a, b });
  }
  // wait — тул ждёт агента: по стрелке ожидания (сцена «вдоль стрелки»); a — кто ждёт (агент тула), b — кого
  const agentIds = new Set(snap.agents.map((g) => g.id));
  for (const [tool, target, owner, h0] of snap.waits || []) {
    // ждущий тул тихий по природе (жара почти нет) — само ожидание и есть повод: базовый вес WAIT_BASE, всегда кандидат
    const h = WAIT_BASE + heat(tool) + 0.5 * heat(target);
    // в кадре и тот, кто ждёт (агент тула), — о нём подпись; без него кадр — тул и цель, а «кто ждёт» за кадром
    const ids = owner && agentIds.has(owner) && owner !== target ? [tool, target, owner] : [tool, target];
    push('wait', 'wait:' + tool, ids, h, { a: owner || tool, b: target, tool, h: h0 }, WAIT_BASE);
  }
  // link — связь пары (право писать), по которой сейчас не переписываются: стрелка есть — есть что показать
  const talking = new Set(out.filter((r) => r.type === 'dialog').map((r) => r.key.slice(7)));
  for (const [a, b, len] of snap.links || []) {
    const k = [a, b].sort().join('|');
    if (talking.has(k) || !(len >= LINK_MIN_WORLD)) continue;   // соседей связывает короткая плоская стрелка — проезжать нечего
    push('link', 'link:' + k, [a, b], LINK_BASE + 0.5 * (heat(a) + heat(b)), { a, b }, LINK_BASE);
  }
  // brood — родитель и свежие дети
  for (const br of snap.broods) {
    if (br.kids.length < 2 || br.h < MIN.brood) continue;
    push('brood', 'brood:' + br.id, [br.id, ...br.kids.slice(-BROOD_MAX)], br.h, { a: br.id, n: br.kids.length });
    if ((br.burst || 0) >= P3_BURST) out[out.length - 1].p3 = true;   // всплеск рождений — внезапное (может прервать план)
  }
  // crowd — комната, где горячо у нескольких пишущих (busy: false — агент сейчас не генерирует; нет поля — не известно)
  const byRoom = new Map();
  for (const g of snap.agents) { const h = heat(g.id); if (h < MIN.crowdAgent || g.busy === false) continue; if (!byRoom.has(g.room)) byRoom.set(g.room, []); byRoom.get(g.room).push([g.id, h]); }
  for (const [room, list] of byRoom) {
    if (list.length < CROWD_MIN_AGENTS) continue;
    list.sort((p, q) => q[1] - p[1]);
    if (snap.pos) {   // кучно: от самого горячего — ближайшие
      const c = snap.pos(list[0][0]);
      if (c) {
        const d = (id) => { const q = snap.pos(id); return q ? Math.hypot(q.x - c.x, q.y - c.y) : Infinity; };
        const rest = list.slice(1).map((p) => [p, d(p[0])]).sort((x, y) => x[1] - y[1]).map((x) => x[0]);
        list.splice(1, list.length - 1, ...rest);
      }
    }
    // не сумма (в плотном мире она всегда побеждает и одиночек, и диалоги), а «как горячо в среднем × сколько их»
    const top = list.slice(0, CROWD_MAX), mean = top.reduce((s, p) => s + p[1], 0) / top.length;
    push('crowd', 'crowd:' + room, top.map((p) => p[0]), mean * Math.sqrt(list.length), { n: list.length });
  }
  out.sort((p, q) => q.score - p.score);
  return out;
}

/* Вероятности розыгрыша сцены (чистая функция, тесты): веса ≥ 0 → доли с порогами PICK. Один кандидат — 1.
   Доля i = clamp(t·вес_i, lo, hi), где t подобран так, чтобы доли сложились в 1 (сумма монотонна по t; при t = 0 —
   n·lo ≤ 1, при t → ∞ — n·hi ≥ 1, так что решение есть всегда): пропорционально весам, пока никто не упёрся в край. */
export function pickProbs(weights, opt = PICK) {
  const n = weights.length;
  if (!n) return [];
  if (n === 1) return [1];
  const lo = Math.min(opt.minP, opt.floorTotal / n), hi = Math.max(opt.maxP, 1 / n);
  const w = weights.map((v) => (v > 0 ? v : 0));
  const total = (t) => { let s = 0; for (const v of w) s += Math.min(hi, Math.max(lo, t * v)); return s; };
  let a = 0, b = 1;
  while (total(b) < 1 && b < 1e300) b *= 2;
  for (let k = 0; k < 100; k++) { const m = (a + b) / 2; if (total(m) < 1) a = m; else b = m; }
  const p = w.map((v) => Math.min(hi, Math.max(lo, b * v)));
  const s = p.reduce((x, y) => x + y, 0);
  return p.map((v) => v / s);                        // остаток округления — поровну по долям
}

/* СЛОИ 2 и 3 — режиссёр. */
export function createDirector({ engine, host, mirror, binding, links, lines, inView, cam, wake, isVisible, theses = null }) {
  const A = mirror.A;
  const rng = createRng((Date.now() ^ (performance.now() * 1000)) >>> 0);
  const op = createOperator({ engine, host, rng, refCardH: () => NODE_SIZE.agent[1] });
  const heat = heatMap(), pairs = heatMap();
  const pairDir = new Map();         // ключ пары → { from, to } последнего импульса
  const kidsOf = new Map();          // id родителя → [{ id, t }] — рождения детей-агентов
  const shown = new Map();           // ключ области → когда ушли с неё
  const subs = new Set(), storySubs = new Set();
  let story = true;
  try { story = localStorage.getItem(STORY_KEY) !== '0'; } catch (e) { /* без памяти — рассказ */ }
  const teller = inView ? createCommentator({ engine, host, mirror, binding, lines, inView, rng, cardWorld: BEAD_WORLD, theses }) : null;
  let on = false, nextAt = 0, lastBusy = 0;
  let ep = null;                     // эпизод: { region, idiom, shots, i, epStart, shotStart, shotEnd, arriveAt, drifted, waitPulse }
  let episodes = 0, floor = FLOOR_MIN, floorAt = 0, recentIdioms = [], lastDecideAt = 0;
  let loneId = null, newcomer = null;   // мир из одной активности → родился новенький (см. newestOther)
  let autoArm = true;                // новый мир: включиться самому, если он из одной GUI (решается один раз)
  let pulseSeen = null;              // { from, to, t } последний импульс — для склейки на действии

  const generating = isGenerating;
  const idOf = (slot) => (slot >= 0 && A.present[slot] ? A.id[slot] : null);
  const alive = (slot) => A.present[slot] && mirror.alive(slot);
  const nodeOf = (id) => binding.nodeOfActivity(id);
  const hasBody = (id) => nodeOf(id) >= 0;
  // карточка, а не узелок: тело есть и в мире не меньше BEAD_WORLD
  const isCard = (id) => { const i = nodeOf(id); if (i < 0) return false; const r = engine.screenRectOf(i); return !!r && Math.max(r.w, r.h) / engine.getCamera().k >= BEAD_WORLD; };

  // ── события мира → жар ──
  const offMirror = mirror.watch((ch) => {
    const now = performance.now();
    if (ch.world) { heat.clear(); pairs.clear(); pairDir.clear(); kidsOf.clear(); shown.clear(); ep = null; autoArm = true; }
    // новый мир: первые активности могут прийти не с флагом мира, а следующими пачками — решаем по первой непустой
    if (autoArm && anyActivity()) { autoArm = false; if (guiOnly()) setOn(true); }
    for (const a of ch.created) {
      const id = A.id[a], parent = idOf(A.emitter[a]);
      if (A.kind[a] === KIND.AGENT) {
        heat.add(id, HEAT.agentBorn, now);
        if (parent) { heat.add(parent, HEAT.childBornParent, now); if (!kidsOf.has(parent)) kidsOf.set(parent, []); kidsOf.get(parent).push({ id, t: now }); }
      } else if (A.kind[a] === KIND.TOOL) {
        heat.add(id, HEAT.toolBorn, now);
        if (parent) heat.add(parent, HEAT.toolBornParent, now);
      }
    }
    for (const a of ch.died) { heat.add(A.id[a], HEAT.died, now); }
    for (const a of ch.feed) {
      if (A.kind[a] === KIND.AGENT) heat.add(A.id[a], HEAT.feedAgent, now);
      else { heat.add(A.id[a], HEAT.feedTool, now); const p = idOf(A.emitter[a]); if (p) heat.add(p, HEAT.feedToolParent, now); }
    }
  });
  const offPulse = links ? links.onPulse((p) => {
    if (!p || !p.from || !p.to) return;
    const now = performance.now(), key = [p.from, p.to].sort().join('|');
    pairs.add(key, HEAT.pulse, now);
    pairDir.set(key, { from: p.from, to: p.to });
    heat.add(p.from, HEAT.pulseFrom, now); heat.add(p.to, HEAT.pulseTo, now);
    pulseSeen = { from: p.from, to: p.to, t: now };
  }) : () => {};

  // ── снимок для слоя 1 ──
  function snapshot(now) {
    const agents = [], tools = [], cards = [], asking = new Set();   // asking — тулы, задавшиеся вопросом к человеку
    for (let a = 0; a < A.cap; a++) {
      if (!alive(a)) continue;
      const id = A.id[a];
      if (!isCard(id)) continue;   // узелки и тела, ещё летящие к месту, — не герои обычных сцен
      cards.push(id);
      if (A.kind[a] === KIND.AGENT) agents.push({ id, room: idOf(A.room[a]), busy: generating(A.meta[a]) });
      else if (A.kind[a] === KIND.TOOL) {
        const e = idOf(A.emitter[a]);
        if (e) tools.push({ id, emitter: e });
        const at = attentionOf(A.meta[a]);
        if (at && at.icon === 'question') asking.add(id);
      }
    }
    const live = new Set(agents.map((g) => g.id));
    const pl = [];
    for (const [k, h] of pairs.entries(now)) {
      const d = pairDir.get(k), [x, y] = k.split('|'), a = d ? d.from : x, b = d ? d.to : y;
      if (isCard(a) && isCard(b)) pl.push([a, b, h]);
    }
    const broods = [];
    for (const [pid, list] of kidsOf) {
      const fresh = list.filter((k) => now - k.t < BROOD_MS && live.has(k.id));
      if (!fresh.length) { kidsOf.delete(pid); continue; }
      kidsOf.set(pid, fresh);
      if (live.has(pid)) broods.push({ id: pid, kids: fresh.map((k) => k.id), h: heat.get(pid, now) + fresh.length, burst: fresh.filter((k) => now - k.t < P3_MS).length });
    }
    const pos = (id) => { const i = nodeOf(id); const r = i >= 0 ? engine.screenRectOf(i) : null; return r ? { x: r.x + r.w / 2, y: r.y + r.h / 2 } : null; };
    // ожидания со стрелкой (слой связей): тул и цель — карточки
    const waits = [];
    if (lines && lines.waitLines) for (const w of lines.waitLines()) {
      if (!isCard(w.tool) || !isCard(w.target)) continue;
      const a = mirror.byId.get(w.tool);
      waits.push([w.tool, w.target, a !== undefined ? idOf(A.emitter[a]) : null, w.h]);
    }
    const links = [];
    if (lines && lines.pairLines) {
      const k = engine.getCamera().k;
      for (const l of lines.pairLines()) {
        if (!isCard(l.a) || !isCard(l.b)) continue;
        const p = pos(l.a), q = pos(l.b);
        if (p && q) links.push([l.a, l.b, Math.hypot(q.x - p.x, q.y - p.y) / k]);   // длина в мире
      }
    }
    return { now, agents, tools, asking, cards, pairs: pl, broods, waits, links, heat: (id) => heat.get(id, now), shownAt: (k) => shown.get(k), pos };
  }

  // ── субтитры ──
  const sub = document.createElement('div');
  sub.className = 'director-sub';
  sub.setAttribute('aria-live', 'polite');
  const subText = document.createElement('span');
  subText.className = 'director-sub__text';
  sub.appendChild(subText);
  host.appendChild(sub);
  let subFn = null, subTimer = 0;
  const label = (id) => {
    const a = mirror.byId.get(id);
    if (a === undefined) return shortId(id);
    return A.kind[a] === KIND.AGENT ? t(graphTexts.agentKind, { id: shortId(id) }) : activityLook(A, a).title;
  };
  const toolName = (id) => { const a = mirror.byId.get(id); return a !== undefined ? (A.toolName[a] || shortId(id)) : shortId(id); };
  function caption(r) {
    if (!r) return '';
    if (r.type === 'overview') return t(r.calm ? DT.calm : DT.overview);
    if (r.type === 'gui') return t(DT.guiOnly);
    const i = r.info;
    if (r.type === 'solo' && i.born) return t(i.born === 'agent' ? DT.bornAgent : DT.bornTool, { a: label(i.a) });
    if (r.type === 'solo' && i.ask) return t(DT.ask, { a: label(i.a), tool: toolName(i.tool) });
    if (r.type === 'solo' && i.idle) return t(DT.soloIdle, { a: label(i.a) });
    if (r.type === 'solo') return i.tool ? t(DT.soloTool, { a: label(i.a), tool: toolName(i.tool) }) : t(DT.solo, { a: label(i.a) });
    if (r.type === 'dialog') return t(DT.dialog, { a: label(i.a), b: label(i.b) });
    if (r.type === 'link') return t(DT.link, { a: label(i.a), b: label(i.b) });
    if (r.type === 'brood') return t(DT.brood, { a: label(i.a), n: i.n });
    if (r.type === 'crowd') return t(DT.crowd, { n: i.n });
    if (r.type === 'wait') return t(DT.wait, { a: label(i.a), b: label(i.b) });
    return '';
  }
  // субтитр: fn → текст на текущем языке (меняется язык — переписываем); прежний гаснет, потом новый проявляется
  // (время гашения — transition в app.css)
  // субтитр без точки в конце (владелец, 27.10.2026): «…тулы.» → «…тулы»; многоточие и прочие знаки — как есть
  const bare = (s) => (/[^.]\.$/.test(s) ? s.slice(0, -1) : s);
  function show(fn, swapMs) {
    if (fn) { const raw = fn; fn = () => bare(raw()); }
    subFn = fn;
    const ins = engine.getViewInsets();
    sub.style.left = (ins.left || 0) + 'px'; sub.style.right = (ins.right || 0) + 'px';
    const text = fn ? fn() : '';
    clearTimeout(subTimer);
    const wasOn = sub.hasAttribute('data-on');
    sub.removeAttribute('data-on');
    if (!text) return;
    subTimer = setTimeout(() => { subText.textContent = text; if (on) sub.setAttribute('data-on', ''); }, wasOn ? (swapMs ?? SUB_SWAP_MS) : 0);
  }
  const say = (r) => show(r ? () => caption(r) : null);
  // параметры подписи области — лениво (подписи активностей — на текущем языке)
  function paramsOf(r) {
    const i = r.info || {};
    if (r.type === 'solo') return { a: label(i.a), tool: i.tool ? toolName(i.tool) : undefined, ask: !!i.ask };
    if (r.type === 'brood') return { a: label(i.a), n: i.n };
    if (r.type === 'crowd') return { n: i.n };
    if (r.type === 'dialog' || r.type === 'link' || r.type === 'wait') return { a: label(i.a), b: label(i.b) };
    return {};
  }
  // подпись события — текстом интерфейса; строка модуля — на языке окна (при смене языка show перепишет её сама)
  const sayLine = (l, pf) => show(() => (l.text ? pickTitle(l.text, Lang.current(), '') : t(l.key, pf ? pf() : l.params)));
  // «рассказ»: фраза плана — когда камера прилетела; нечего сказать — подпись области по-старому
  function tell(now, force = false) {
    ep.told = true; ep.toldAt = now;
    if (ep.mute && !force) { show(null); return; }
    const r = ep.region;
    const born = r.info && r.info.born && !ep.bornTold ? (r.info.born === 'agent' ? 'bornAgent' : 'bornTool') : null;   // новость — один раз за эпизод
    if (born) ep.bornTold = true;
    const l = teller.line({ type: born || (r.info && r.info.idle ? 'soloIdle' : r.type), params: r.type === 'overview' || r.type === 'gui' ? null : paramsOf(r),
      nodes: ep.nodes || r.ids.map(nodeOf).filter((n) => n >= 0), slide: !!ep.slide, calm: !!r.calm });
    if (!l) { say(r); return; }
    sayLine(l, !l.text && l.params ? () => paramsOf(r) : null);
    if (ep.shotEnd !== Infinity) ep.shotEnd = Math.max(ep.shotEnd, now + l.ms);   // дочитать
  }
  const offLang = Lang.watch(() => { if (subFn && on) subText.textContent = subFn(); });

  // герои плана, о которых субтитр: одиночка и семья — агент; пара — оба; комната — тот, кто в кадре крупно
  function subjectOf(e) {
    const r = e.region, i = r.info || {};
    if (r.type === 'solo' || r.type === 'brood') return [i.a];
    if (r.type === 'dialog' || r.type === 'link') return [i.a, i.b];
    return e.spec && e.spec.size === 'CU' && e.nodes ? (e.who || []) : [];
  }

  // ── кто в кадре у плана ──
  function whoIds(region, who, now) {
    const i = region.info || {}, ids = region.ids;
    const hottest = (list) => list.reduce((b, id) => (heat.get(id, now) > heat.get(b, now) ? id : b), list[0]);
    if (who === 'a') return [i.a];
    if (who === 'b') return [i.b];
    if (who === 'parent') return [i.a];
    if (who === 'kid') return [hottest(ids.slice(1))];
    if (who === 'hot') return [region.type === 'solo' ? i.a : hottest(ids)];
    return ids;
  }

  // ── план ──
  function playShot(now, between, busy, cutHere) {
    let spec = ep.shots[ep.i];
    // скольжение вдоль стрелки (director-shots.js, slideOf). Геометрию линии движок отдаёт, только если она нарисована в
    // прошлом кадре, — а стрелка, к которой ещё не подлетели, обычно за кадром. Тогда — подлёт двойкой (оба конца в
    // кадре — линия рисуется), и скольжение с места, когда прилетели (decide). Без анимаций — просто двойка.
    let slideH = null;
    if (spec.size === 'SLIDE') {
      const r = ep.region, h = r.type === 'wait' ? r.info.h : (lines && lines.handleOf ? lines.handleOf(r.info.a, r.info.b) : -1);
      const sl = op.slideOf(h);
      if (sl) {
        const fly = op.slideGo(sl, between);
        ep.shotStart = now; ep.arriveAt = now + fly; ep.shotEnd = now + fly + sl.sec * 1000 + 500;
        ep.spec = spec; ep.slide = sl; ep.slideStarted = false; ep.slideH = null; ep.told = false; ep.drifted = true; ep.fly = fly; ep.driftKind = 'slide';
        ep.frame = null; ep.nodes = r.ids.map(nodeOf).filter((n) => n >= 0); ep.who = r.ids; ep.waitPulse = null; ep.along = null;
        wake();
        return true;
      }
      if (h != null && h >= 0 && !op.reduced) slideH = h;
      spec = { size: 'S2', who: 'region', cut: null };
    }
    ep.slide = null; ep.slideH = slideH; ep.told = false;
    const ids = whoIds(ep.region, spec.who, now).filter(Boolean);
    const nodes = ids.map(nodeOf).filter((n) => n >= 0);
    if (!nodes.length) return false;
    const f = op.frameOf(nodes, spec.size);
    if (!f) return false;
    const fly = op.go(f, between, cutHere);
    let dur = shotMs(spec.size, nodes.length, tier(TIER.shotK, busy), rng);
    // впереди ещё планы идиомы — этот не съедает весь эпизод: остаток до epMax делится поровну (иначе длинная двойка
    // кончает эпизод по epMax, и скольжение после неё не наступает никогда)
    const rest = ep.shots.length - ep.i - 1;
    if (rest > 0) dur = Math.min(dur, Math.max(SHOT_MIN_S * 1000, (tier(TIER.epMax, busy) - (now - ep.epStart)) / (rest + 1) - fly));
    ep.shotStart = now; ep.arriveAt = now + fly; ep.shotEnd = now + fly + dur; ep.drifted = false;
    ep.spec = spec; ep.along = null; ep.fly = fly; ep.driftKind = null;
    ep.nodes = nodes; ep.frame = f; ep.catches = 0; ep.lookAt = 0;
    if (spec.size === 'S2' && nodes.length >= 1) {
      const ra = engine.screenRectOf(nodeOf(ep.region.info.a)), rb = engine.screenRectOf(nodeOf(ep.region.info.b));
      if (ra && rb) ep.along = { x: rb.x - ra.x, y: rb.y - ra.y };
    }
    ep.who = ids;
    ep.waitPulse = spec.cut === 'pulse' ? { from: ep.region.info.a, to: ep.region.info.b, since: now } : null;
    wake();
    return true;
  }

  // подпись новой сцены: молчит ли эпизод — жребий SUB_CHANCE; «рассказ» скажет фразу, когда камера прилетит (tell)
  function sceneCaption() {
    ep.mute = rng.next() >= SUB_CHANCE;
    if ((story && teller) || ep.mute) show(null); else say(ep.region);
  }
  function startEpisode(region, now, busy) {
    if (ep && ep.region.key !== region.key) shown.set(ep.region.key, now);
    episodes++;
    if (region.type === 'overview') {
      // общий план — не «вписать весь мир» (это далеко: карточки в силуэты), а горячие ноды (тихо — все агенты) рамкой
      // общего плана: 1/1,5 экрана и не дальше, чем карточки полные (director-shots.js, SIZE.WS)
      const snapNow = snapshot(now);
      // маленький мир — показать его весь: все карточки (агенты, тулы, GUI)
      let ids = snapNow.cards.length <= SMALL_WORLD ? snapNow.cards : snapNow.agents.filter((g) => snapNow.heat(g.id) >= MIN.crowdAgent).map((g) => g.id);
      if (!ids.length) ids = snapNow.agents.map((g) => g.id);
      const f = op.frameOf(ids.map(nodeOf).filter((i) => i >= 0), 'WS');
      const fly = f ? op.go(f, true) : op.overview(true);
      const dur = (region.calm ? 10000 : 5000) * tier(TIER.shotK, busy);
      ep = { region, shots: [], i: 0, epStart: now, shotStart: now, arriveAt: now + fly, shotEnd: now + fly + dur, drifted: true, spec: { size: 'WS' } };
      sceneCaption();
      wake();
      return;
    }
    const lastSeen = shown.get(region.key);
    const fresh = lastSeen === undefined || now - lastSeen > FRESH_MS;
    const idiom = pickIdiom(region.type, rng, recentIdioms, fresh);
    recentIdioms = [idiom.id, ...recentIdioms].slice(0, 2);
    ep = { region, idiom: idiom.id, shots: idiom.shots, i: 0, epStart: now };
    floor = FLOOR_MIN * 1.5; floorAt = now;
    sceneCaption();
    if (!playShot(now, true, busy)) ep = null;
  }

  // тихая сцена: активность ниже порога (общий план, GUI — не сцены героев, не тихие)
  const isQuiet = (r) => !!r && r.type !== 'overview' && r.type !== 'gui' && (r.act ?? r.heat ?? 0) < QUIET.act;
  // следующая сцена — розыгрыш по активности (PICK, pickProbs): кандидаты — области, кроме текущей, и тихие агенты
  function chooseNext(regions, now, busy, snap) {
    const cands = regions.filter((r) => !ep || r.key !== ep.region.key);
    if (snap) {
      const solo = new Set(cands.filter((r) => r.type === 'solo').map((r) => r.info.a));
      for (const g of snap.agents) {
        const key = 'solo:' + g.id;
        if (solo.has(g.id) || (ep && ep.region.key === key)) continue;
        cands.push({ type: 'solo', key, ids: [g.id], heat: 0, act: 0, score: PICK.idle, info: { a: g.id, idle: true } });
      }
    }
    if (!cands.length) return null;
    const probs = pickProbs(cands.map((r) => Math.pow(Math.max(r.score, 1e-6), PICK.gamma)));
    let x = rng.next(), k = 0;
    for (; k < cands.length - 1; k++) { x -= probs[k]; if (x < 0) break; }
    return cands[k];
  }
  function anyActivity() { for (let a = 0; a < A.cap; a++) if (A.present[a] && A.kind[a] !== KIND.ROOM) return true; return false; }
  // в мире одна активность (комнаты не в счёт), и это GUI → её id, иначе null
  // в мире ровно одна живая активность (комнаты не в счёт) → её слот, иначе -1
  function loneSlot() {
    let one = -1;
    for (let a = 0; a < A.cap; a++) {
      if (!A.present[a] || A.kind[a] === KIND.ROOM || !mirror.alive(a)) continue;
      if (one >= 0) return -1;
      one = a;
    }
    return one;
  }
  function guiOnly() { const a = loneSlot(); return a >= 0 && isGuiActivity(A, a) ? A.id[a] : null; }
  // ПЕРВЫЙ НОВЕНЬКИЙ (владелец, 22.10.2026): мир был из одной активности — и родилась новая. Это самое интересное:
  // показать её сразу, а не общий план и не рассказ про GUI. Новенький — самый свежий живой (агент важнее тула: агента
  // рождает тул create_agent, и тул обычно первый). Пока его карточка не развернулась — стоим, где стояли; не дождались
  // за NEWCOMER_WAIT_MS — дальше как обычно.
  function newestOther(oldId) {
    let best = -1, bestAgent = false;
    for (let a = 0; a < A.cap; a++) {
      if (!A.present[a] || A.kind[a] === KIND.ROOM || !mirror.alive(a) || A.id[a] === oldId) continue;
      const ag = A.kind[a] === KIND.AGENT;
      if (best < 0 || (ag && !bestAgent) || (ag === bestAgent && A.created[a] > A.created[best])) { best = a; bestAgent = ag; }
    }
    return best >= 0 ? A.id[best] : null;
  }
  function newbornRegion(id) {
    const a = mirror.byId.get(id), agent = a !== undefined && A.kind[a] === KIND.AGENT;
    return { type: 'solo', key: 'solo:' + id, ids: [id], info: { a: id, born: agent ? 'agent' : 'tool' }, score: 0, heat: 0 };
  }
  // стоять на GUI: средний план, без дрейфа, пока мир не изменится
  function startGui(id, now) {
    const i = nodeOf(id);
    if (i < 0) { ep = null; return; }
    const f = op.frameOf([i], 'MS'), fly = f ? op.go(f, true) : 0;
    ep = { region: { type: 'gui', key: 'gui', ids: [id], info: {}, score: 0, heat: 0 }, shots: [], i: 0, epStart: now, shotStart: now,
      arriveAt: now + fly, shotEnd: Infinity, drifted: true, spec: { size: 'MS' }, nodes: [i], frame: f, catches: 0, lookAt: 0, who: [id], told: false };
    sceneCaption();
    wake();
  }
  const overviewRegion = (calm) => ({ type: 'overview', key: 'overview', ids: [], score: 0, heat: 0, calm });

  function decide(now) {
    const snap = snapshot(now);
    // генерирует — греется непрерывно (HEAT.generating в секунду; пауза вкладки не копит жар — не больше двух тактов)
    const dt = lastDecideAt ? Math.min(now - lastDecideAt, 2 * TICK_MS) / 1000 : 0;
    lastDecideAt = now;
    if (dt > 0) for (const g of snap.agents) if (g.busy) heat.add(g.id, HEAT.generating * dt, now);
    const regions = rankRegions(snap);
    const hs = snap.agents.map((g) => snap.heat(g.id)).sort((p, q) => q - p).slice(0, TEMPO.top);
    const tempo = hs.length ? hs.reduce((s, h) => s + h, 0) / hs.length : 0;
    const busy = Math.min(1, Math.max(0, (tempo - TEMPO.calm) / (TEMPO.busy - TEMPO.calm)));
    lastBusy = busy;
    const curFloor = FLOOR_MIN + (floor - FLOOR_MIN) * Math.pow(0.5, (now - floorAt) / FLOOR_HALF_MS);

    // в мире только GUI — стоим на нём; появилось что-то ещё — эпизод GUI кончился, дальше как обычно
    const lone = loneSlot();
    if (lone >= 0) { loneId = A.id[lone]; newcomer = null; }
    else if (loneId) { newcomer = { since: now, old: loneId }; loneId = null; }
    if (newcomer) {
      const id = now - newcomer.since < NEWCOMER_WAIT_MS ? newestOther(newcomer.old) : null;
      if (!id) newcomer = null;
      else if (isCard(id)) { newcomer = null; startEpisode(newbornRegion(id), now, busy); return; }
      else return;                     // карточка ещё летит / разворачивается — стоим
    }
    const g = lone >= 0 && isGuiActivity(A, lone) ? A.id[lone] : null;
    if (g) { if (!ep || ep.region.type !== 'gui') { startGui(g, now); return; } }
    else if (ep && ep.region.type === 'gui') ep = null;

    if (!ep) { startEpisode(chooseNext(regions, now, busy, snap) || overviewRegion(true), now, busy); return; }

    // ── посреди плана ──
    if (now < ep.shotEnd) {
      const flying = now < ep.arriveAt;
      // герой завершился, пока его показывали — сразу сказать «а нет, он уже всё», подержать и уйти
      if (!ep.goneSaid && ep.region.type !== 'overview') {
        const subj = subjectOf(ep);
        const dead = subj.find((id) => { const a = mirror.byId.get(id); return a === undefined || !mirror.alive(a); });
        if (dead) {
          ep.goneSaid = true;
          if (story && teller) { const l = teller.event('gone', null); sayLine(l, () => ({ a: label(dead) })); }
          else show(() => t(DT.gone, { a: label(dead) }), SUB_SWAP_MS / 2);
          ep.shotEnd = Math.min(ep.shotEnd, now + GONE_HOLD_MS);
          ep.i = ep.shots.length - 1;   // эпизод кончается этим планом
          return;
        }
      }
      // скольжение: подлетели к началу стрелки — поехали вдоль неё
      if (ep.slide && !ep.slideStarted && !flying) { ep.slideStarted = true; op.slideRun(ep.slide); wake(); return; }
      // подлетели к стрелке двойкой — теперь она нарисована: скольжение отсюда (flyPath начнёт с текущего места)
      if (ep.slideH != null && !flying) {
        const sl = op.slideOf(ep.slideH);
        ep.slideH = null;
        if (sl) {
          ep.slide = sl; ep.slideStarted = true; ep.frame = null; ep.drifted = true; ep.driftKind = 'slide'; ep.told = false;
          ep.shotEnd = now + sl.sec * 1000 + 500;
          op.slideRun(sl);
          wake();
          return;
        }
      }
      // «рассказ»: фраза плана — когда прилетели (на GUI — время от времени новая)
      if (story && teller && !flying && (!ep.told || (ep.region.type === 'gui' && now - ep.toldAt > GUI_RETELL_MS))) tell(now);
      // прилетели (и дальше на стоянке) — видны ли герои? нет — догнать: «а где они? а, вот они»
      if (!flying && ep.nodes && ep.frame && ep.catches < CATCH_MAX && now >= ep.lookAt) {
        ep.lookAt = now + LOOK_MS;
        const nodes = ep.nodes.filter((i) => engine.screenRectOf(i));
        if (nodes.length && op.lost(nodes, ep.frame)) {
          const f = op.frameOf(nodes, ep.spec.size);
          if (f) {
            ep.catches++; ep.frame = f;
            const fly = op.catchUp(f);
            ep.arriveAt = now + fly; ep.drifted = false; ep.lookAt = now + fly + 200;
            ep.shotEnd = Math.max(ep.shotEnd, now + fly + 2500);
            wake();
            return;
          }
        }
      }
      // «всё тихо», а интересное появилось (например, первый агент после GUI) — не досиживать: дочитали — дальше
      if (ep.region.type === 'overview' && ep.region.calm && regions.length && !flying && now >= ep.arriveAt + CALM_LEAVE_MS) { ep.shotEnd = now; return; }
      // тихую сцену прерывает живая: через QUIET.yieldMs после начала эпизода, если есть сцена с активностью и заметно
      // выше очками — розыгрыш среди живых (живую тихая не прерывает никогда)
      if (isQuiet(ep.region) && !flying && now - ep.epStart >= QUIET.yieldMs) {
        const cur = regions.find((r) => r.key === ep.region.key), curScore = cur ? cur.score : ep.region.score || 0;
        const live = regions.filter((r) => r.key !== ep.region.key && !isQuiet(r) && r.score > QUIET.gain * curScore);
        const pick = live.length ? chooseNext(live, now, busy) : null;
        if (pick) { startEpisode(pick, now, busy); return; }
      }
      // внезапное — прерывает план через ≥ 2 с, не посреди перелёта
      const p3 = regions.find((r) => r.p3 && r.key !== ep.region.key);
      if (p3 && !flying && now - ep.shotStart >= P3_AFTER_MS) { startEpisode(p3, now, busy); return; }
      // склейка на действии: ждём импульс автора к адресату (не дольше плана)
      if (ep.waitPulse && pulseSeen && pulseSeen.t > ep.waitPulse.since && pulseSeen.from === ep.waitPulse.from && pulseSeen.to === ep.waitPulse.to && now - ep.shotStart >= 1500) {
        ep.shotEnd = now; ep.cutNext = true;   // следующий план — склейкой на действии
      } else {
        // движение на стоянке — после посадки
        if (!flying && !ep.drifted && now >= ep.arriveAt + op.DRIFT.delayMs) {
          ep.drifted = true;
          ep.driftKind = op.drift(ep.spec.size, ep.shotEnd - now - op.DRIFT.endMs, ep.along);
          wake();
        }
        return;
      }
    }

    // ── план кончился ──
    const epLen = now - ep.epStart;
    const epMin = tier(TIER.epMin, busy), epMax = tier(TIER.epMax, busy);
    const gone = ep.region.type !== 'overview' && !ep.region.ids.some(hasBody);
    const curNow = regions.find((r) => r.key === ep.region.key);
    const curScore = curNow ? curNow.score : 0;
    const next = chooseNext(regions, now, busy, snap);
    // тихая сцена (бездельник, спящая стрелка) — короче: дольше QUIET.epMs не держим
    const quiet = isQuiet(ep.region);
    // уйти раньше конца идиомы — гистерезис: заметно интереснее и выше порога
    const better = next && epLen >= (quiet ? Math.min(epMin, QUIET.yieldMs) : epMin) && next.score > tier(TIER.gain, busy) * curScore && next.score > curFloor;
    const more = ep.i + 1 < ep.shots.length;
    if (!gone && more && !better && epLen < (quiet ? Math.min(epMax, QUIET.epMs) : epMax)) {
      ep.i++;
      const cutHere = !!ep.cutNext; ep.cutNext = false;
      if (!playShot(now, false, busy, cutHere)) ep.shotEnd = now;   // герой плана ушёл — следующий план на следующем такте
      return;
    }
    // эпизод кончился — следующий; иногда общий план всего мира, совсем тихо — «Всё тихо»
    const every = snap.cards.length <= SMALL_WORLD ? ESTABLISH_EVERY_SMALL : ESTABLISH_EVERY;
    if (ep.region.type !== 'overview' && snap.agents.length && episodes % every === 0) { startEpisode(overviewRegion(false), now, busy); return; }
    startEpisode(next || overviewRegion(regions.length === 0), now, busy);
  }

  function tick(now) {
    if (!on || !isVisible() || document.hidden) return;
    if (now < nextAt) return;
    nextAt = now + TICK_MS;
    try { decide(now); } catch (e) { console.error('[режиссёр] упал:', e); setOn(false); }
  }

  function setOn(v) {
    v = !!v;
    if (v === on) return;
    on = v; ep = null; episodes = 0; nextAt = 0; recentIdioms = []; lastDecideAt = 0;
    if (!on) { clearTimeout(subTimer); sub.removeAttribute('data-on'); subFn = null; }
    for (const fn of subs) fn(on);
    if (on) wake();
  }
  // человек взял камеру — режиссёр выключается совсем (владелец); работа с картой, пока стоим на GUI, — не помеха
  const offCam = cam.onUser((kind) => { if (kind === 'node' && ep && ep.region.type === 'gui') return; setOn(false); });
  // мир пришёл до установки режиссёра
  if (mirror.world && anyActivity()) { autoArm = false; if (guiOnly()) setOn(true); }

  return {
    get on() { return on; },
    setOn, toggle() { setOn(!on); },
    watch(fn) { subs.add(fn); return () => subs.delete(fn); },
    // субтитры: «рассказ» (true) или «события» (false)
    get story() { return story; },
    setStory(v) {
      v = !!v;
      if (v === story) return;
      story = v;
      try { localStorage.setItem(STORY_KEY, v ? '1' : '0'); } catch (e) { /* без памяти */ }
      if (ep && on) { if (story && teller) tell(performance.now(), true); else say(ep.region); }
      for (const fn of storySubs) fn(story);
    },
    toggleStory() { this.setStory(!story); },
    watchStory(fn) { storySubs.add(fn); return () => storySubs.delete(fn); },
    tick,
    nextDueMs(now) { return on && isVisible() && !document.hidden ? Math.max(0, nextAt - now) : Infinity; },
    // для отладки из консоли: __graph.director.debug()
    debug() {
      const now = performance.now(), s = snapshot(now);
      return { on, story, guiOnly: guiOnly(), world: mirror.world, busy: +lastBusy.toFixed(2),
        episode: ep && { key: ep.region.key, idiom: ep.idiom || null, shot: ep.i, size: ep.spec && ep.spec.size, who: ep.spec && ep.spec.who, fly: ep.fly, drift: ep.driftKind, shotMs: Math.round(ep.shotEnd - ep.shotStart),
          catches: ep.catches || 0, gone: !!ep.goneSaid, k: ep.frame ? +ep.frame.k.toFixed(3) : null, camK: +engine.getCamera().k.toFixed(3),
          worldPx: (ep.nodes || []).map((i) => { const r = engine.screenRectOf(i); return r ? Math.round(Math.max(r.w, r.h) / engine.getCamera().k) : null; }),
          alive: (ep.who || []).map((id) => { const a = mirror.byId.get(id); return a !== undefined && mirror.alive(a); }),
          cardsPx: (ep.nodes || []).map((i) => { const r = engine.screenRectOf(i); return r ? Math.round(Math.max(r.w, r.h)) : null; }) },
        lineScenes: s.links.length + '/' + s.waits.length, regions: rankRegions(s).filter((r, j) => j < 12 || LINE_TYPES.has(r.type)).map((r) => ({ type: r.type, key: r.key, score: +r.score.toFixed(2), p3: !!r.p3, caption: caption(r) })) };
    },
    // для отладки и проверок стенда: начать эпизод с лучшей областью вида type и своими планами ([[размер, кто]])
    debugStart(type, shots) {
      const now = performance.now(), r = rankRegions(snapshot(now)).find((x) => x.type === type);
      if (!r || !on) return false;
      startEpisode(r, now, lastBusy);
      if (ep && shots) { ep.shots = shots.map(([size, who]) => ({ size, who, cut: null })); ep.i = 0; playShot(now, true, lastBusy); }
      return !!ep;
    },
    destroy() { setOn(false); storySubs.clear(); clearTimeout(subTimer); offMirror(); offPulse(); offLang(); offCam(); op.destroy(); sub.remove(); subs.clear(); },
  };
}
