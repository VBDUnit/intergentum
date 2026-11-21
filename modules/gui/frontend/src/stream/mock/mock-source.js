// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Макет потока: игрушечное «ядро», которое живёт само по себе и выдаёт НАСТОЯЩИЕ кадры 078 (I, P, вырожденный P).
// Стоит на месте транспорта: дальше кадры идут через тот же читатель и применитель, что и живой поток.
// Тела бинарных чанков в кадры не вкладывает (политика skip → отложенные тела со знаком) и отдаёт по запросу —
// как будет делать бекенд.
//
// Мир макета — обычные JS-объекты: это инструмент разработки, не горячий путь фронтенда.

import { encodeBlock } from '../codec078/writer.js';
import { createRng } from '../../core/rng.js';
import { decodeCommand, encodeReply, encodeNotice } from '../command/codec.js';
import { INTENT, STATUS, NOTICE, TOOL_INTENTS } from '../command/schema.js';
import * as B from '../frame/build.js';
import { SCENARIOS } from './scenarios.js';
import { makePng } from './png.js';
import { createMockLinks } from './mock-links.js';
import { createMockFs } from './mock-fs.js';
import { createMockAgents } from './mock-agents.js';
import { createMockSettings } from './mock-settings.js';
import { createMockActivitySettings } from './mock-activity-settings.js';
import { createMockActivityMenu } from './mock-activity-menu.js';
import { createMockPalettes, skillTexts, roleTexts, roleTitles } from './mock-palettes.js';
import { createMockAbout } from './mock-about.js';
import { createMockCustomTabs } from './mock-custom-tabs.js';
import { mockRender } from './mock-render.js';
import { createPoemReader } from './poems.js';

// цвета «оператора» в начальном мире макета
const MOCK_COLORS = ['#C0392B', '#2E86C1', '#8E44AD', '#16A085', '#D4AC0D'];


// «Настройки ядра» макета — живут дольше одного мира, как global_settings.toml у настоящего ядра: язык задаётся
// настройкой и применяется при старте (перезапуске) ядра. Команда «язык на следующий старт» меняет настройку,
// текущий язык мира — нет (040 §5.4). opts.language — начальное значение настройки (тесты).
export const SUPPORTED_LANGUAGES = Object.freeze(['ru', 'en']);
const KERNEL = { language: null };
const resolveLanguage = (setting) => (setting === 'auto' || !setting ? 'ru' : setting);   // «язык ОС» макета — русский

// поток случайных макета — генератор «чистой комнаты» (core/rng.js): одно зерно — тот же мир
function rng(seed) {
  const r = createRng(seed);
  return () => r.next();
}

export function createMockSource(opts = {}) {
  const scenario = opts.scenario || 'calm';
  const overrides = opts.overrides || {};
  const sc = { ...SCENARIOS[scenario], ...overrides };
  const initialAgents = opts.initialAgents ?? null;
  const distribution = sc.distributedPopulation;
  const { agentsPerRoom: roomSize = distribution?.agentsPerRoom } = overrides;
  const agentsPerRoom = distribution && initialAgents >= distribution.minAgents ? roomSize : 0;
  if (!Number.isSafeInteger(agentsPerRoom) || agentsPerRoom < 0) {
    throw new RangeError('agentsPerRoom must be zero or a positive safe integer');
  }
  const initialMessages = agentsPerRoom > 0 ? (overrides.initialMessages ?? distribution.initialMessages) : sc.initialMessages;
  const roomPeers = new Map();   // макет большого мира: связи между соседними рабочими комнатами
  const rnd = rng(opts.seed ?? 1992);
  const period = opts.periodMs ?? 100;
  const streaming = opts.streaming || sc.streaming || 'changed';   // changed: склейка ядра (0x021D — только добавка); appended: новые чанки
  if (KERNEL.language === null || opts.language) KERNEL.language = opts.language || 'ru';
  const language = resolveLanguage(KERNEL.language);              // язык этого «запуска ядра» — неизменен до перезапуска

  const acts = new Map();            // id → активность макета
  const bodies = new Map();          // знак → байты
  const bag = new Map();             // мешок загрузок: id → загрузка (ниже)
  // Изменения мира от команд (не из такта): исполняются в начале такта — номера тел раздаются только при сборке кадра.
  const soon = [];
  let seq = 0, number = 0, timer = null, paused = false, onFrame = null, wantI = true;
  let gui = null;                    // GUI-активность этой сессии (корневая первой комнаты)
  let pending = [];                  // P-записи следующего кадра
  let worldPaused = false;          // пауза мира (kernel_pause): world_pause / world_resume окна
  let frameBodies = null;            // знак → номер тела в собираемом кадре
  const stats = { frames: 0, iFrames: 0, degenerate: 0, bytes: 0, records: 0, lastFrameBytes: 0 };
  const nowUs = () => Date.now() * 1000;
  const pick = (arr) => arr[Math.floor(rnd() * arr.length)];
  const nextId = (prefix) => `${prefix}_mock_${(++seq).toString(36)}`;
  // текст макета — стихи на языке мира, подряд (poems.js); своя случайность — выбор стихов не сдвигает остальной мир
  const cell = () => words(1).replace(/[,"]/g, '');   // слово для ячейки CSV — без запятых и кавычек
  const words = createPoemReader(rng((opts.seed ?? 1992) ^ 0x9e3), language);
  const pngs = [];
  // Связи — свой генератор: мир макета остаётся тем же, что и без связей (тесты на нём стоят).
  // Уведомления копятся за такт и уходят после кадра — фронтенд получает их после записей, на которые они ссылаются.
  let onNotice = null;
  const notices = [];
  const results = [];   // итоги команд-тулов (command_result): шлются после кадра, I-кадр их не сбрасывает
  const lrnd = rng((opts.seed ?? 1992) ^ 0x5eed);
  const links = createMockLinks({
    acts, gui: () => gui, rnd: lrnd, pick: (arr) => arr[Math.floor(lrnd() * arr.length)],
    crossRoomPeer: agentsPerRoom > 0 ? (a) => acts.get(roomPeers.get(a.room)) : null,
    makeAct: (...a) => makeAct(...a), created: (a) => created(a), kill: (a) => kill(a),
    addMessage: (...a) => addMessage(...a), msgRec: (m) => msgRec(m), textChunk: (t) => textChunk(t), words: (n) => words(n),
    push: (r) => pending.push(r), B, notice: (kind, value) => notices.push({ kind, value }),
    language: () => language, soon: (fn) => soon.push(fn), drawLinks: opts.drawLinks, eraseLinks: opts.eraseLinks,
    cancelWaits: opts.cancelWaits, linkTargets: opts.linkTargets, anyShare: opts.anyShare,
    canTool: (x) => agentsPerRoom > 0 ? canMother(x, 'tool') : (x.tools || 0) < toolCapOf(x),
    slotFor: (...a) => slotFor(...a), say: (...a) => say(...a),
    // сообщение в начало ленты (право на тул — по канону сообщение, обычно в начале ленты)
    insertMessage: (a, chunks, authorKind) => {
      const m = { id: nextId('msg'), authorKind, author: authorKind === 'activity' ? a.id : null, timeUs: nowUs(), gen: 1, chunks };
      a.feed.unshift(m);
      pending.push(B.messageInserted(a.id, 0, msgRec(m)));
      return m;
    },
    changeMessage: (a, m, chunks) => { m.chunks = chunks; m.gen++; pending.push(B.messageChanged(a.id, msgRec(m))); },
    removeMessage: (a, m) => { const i = a.feed.indexOf(m); if (i >= 0) { a.feed.splice(i, 1); pending.push(B.messageRemoved(a.id, m.id)); } },
  });
  // Файлы — свой генератор, как у связей: мир активностей от него не меняется.
  // opts.fsBudget — бюджет дерева в снапшоте (у ядра по умолчанию 4 МБ; стенд уменьшает, чтобы обрезка была видна).
  const fs = createMockFs({
    rnd: rng((opts.seed ?? 1992) ^ 0xf11e5), nowUs, budget: opts.fsBudget ?? 4 * 1024 * 1024,
    notify: (level, code, text) => pending.push(B.notification(nowUs(), level, code, 'files', text)),
  });
  // Файлы настроек ядра и модулей — корень «Настройки»
  const settings = createMockSettings({ nowUs, noProvider: !!sc.noProvider });
  // Настройки активности — вкладки от модулей; запись меты — записью кадра
  const actSettings = createMockActivitySettings({
    acts, gui: () => gui, inZone: (a) => inZone(a), nowUs,
    setMeta(a, area, name, owner, value) {
      a.meta = a.meta.filter((e) => !(e[1] === name && e[2] === owner));
      if (value === undefined) { pending.push(B.metaDeletedRec('activity', a.id, area, name, owner)); return; }
      a.meta.push([area, name, owner, value]);
      pending.push(B.metaSetRec('activity', a.id, area, name, owner, value));
    },
  });
  // Жизнь агентов «как на самом деле»: вместо рулетки рождений и смертей — ходы
  // агентов. Время — виртуальное: такт = periodMs × speed.
  const life = sc.life ? createMockAgents({
    acts, rnd, pick, words: (n) => words(n), dtSec: () => (period / 1000) * (sc.speed || 1),
    textChunk: (t) => textChunk(t), thinkChunk: (t) => thinkChunk(t), makeAct: (...a) => makeAct(...a),
    created: (a) => created(a), kill: (a) => kill(a), addMessage: (...a) => addMessage(...a), msgRec: (m) => msgRec(m),
    push: (r) => pending.push(r), B, canMother: (m, kind) => canMother(m, kind), newRoom: (...a) => newRoom(...a),
    agentByTool: (...a) => agentByTool(...a), waitFor: (x, y, o) => links.waitFor(x, y, { life: Infinity, ...o }),
    slotFor: (...a) => slotFor(...a), say: (...a) => say(...a),
  }) : null;
  // как у модуля файлов (tree_model.combine): словарь состояния, дерево — ключом tree, рядом — его прочее (диски)
  const fsValue = (st) => B.dict({ disks: B.dict({}), tree: B.dict(st.ops ? { used: st.used, cut: st.cut, ops: st.ops } : { budget: st.budget, used: st.used, cut: st.cut, entries: st.entries, more: st.more, looks: st.looks || [] }) });
  function flushNotices() {
    if (!onNotice) { notices.length = 0; results.length = 0; return; }
    for (const n of notices.splice(0)) onNotice(encodeNotice(n));
    for (const n of results.splice(0)) onNotice(encodeNotice(n));
  }

  // --- мир ----------------------------------------------------------------------------------------------------

  // Семья (владелец, 13.10.2026): у активности не больше 5–10 детей (своя граница у каждой — childCap), из них
  // одновременно не больше TOOLS_AT_ONCE тулов (в жизни — почти всегда один тул: позвали и ждут). В сценарии «пусто»
  // дерево каждого агента, созданного человеком, — не больше sc.treeCap активностей (top — этот агент; дерево — его
  // потомки вместе с комнатами). Счётчики живые: рождение +1, смерть −1 у родителя и у дерева.
  const TOOLS_AT_ONCE = 3;
  const crnd = rng((opts.seed ?? 1992) ^ 0xca95);
  const treeSize = new Map();          // id верхушки дерева (агент от человека) → сколько активностей в дереве
  const capOf = (a) => a.childCap || (a.childCap = 5 + Math.floor(crnd() * 6));
  // сколько тулов одновременно: обычно один (позвали и ждут), иногда два-три
  const toolCapOf = (a) => a.toolCap || (a.toolCap = Math.min(TOOLS_AT_ONCE, crnd() < 0.7 ? 1 : crnd() < 0.67 ? 2 : 3));
  // Может ли m родить ещё (вид — 'tool' / иной): граница детей, тулов, дерева.
  function canMother(m, kind) {
    if (!acts.has(m.id) || m.kids >= capOf(m)) return false;
    if (kind === 'tool' && m.tools >= toolCapOf(m)) return false;
    if (sc.treeCap && m !== gui && (treeSize.get(m.top) || 0) >= sc.treeCap) return false;
    return true;
  }

  // by — кто в семье макета родитель, если это не эмиттер: агента рождает тул create_agent (эмиттер — тул), а в семье
  // (границы детей и дерева) агент — ребёнок того, кто звал тул: тул короткий, агент остаётся.
  function makeAct(kind, { emitter = null, room = null, toolName = null, isRoot = false, by = null }) {
    const a = {
      id: nextId(kind), kind, emitter, room, toolName, owner: kind === 'tool' ? 'mock_tools' : null, isRoot,
      createdUs: nowUs(), meta: [], feed: [], rootId: null, isolation: kind === 'room' ? 'local' : null,
      lifeLeft: kind === 'tool' ? sc.toolLifeTicks * (0.5 + rnd()) : Infinity, reply: null, gen: 0,
      kids: 0, tools: 0, top: null, fam: null, lineage: [],
    };
    // цвет, выбранный оператором (вкладка «Внешний вид» модуля gui): мета полулокальная, владелец gui; у остальных
    // цвет подбирает GUI (activity-color.js)
    if (kind !== 'room' && rnd() < sc.colorRate) a.meta.push(['semilocal', 'gui.color', 'gui', MOCK_COLORS[Math.floor(rnd() * MOCK_COLORS.length)]]);
    // семья: родитель — by или эмиттер; у корневой комнаты — эмиттер комнаты (через комнату)
    const e = emitter ? acts.get(emitter) : null;
    const p = by || (e && e.kind !== 'room' ? e : null);   // корневая: эмиттер — комната, семьи у неё нет
    if (p) { p.kids++; if (kind === 'tool') p.tools++; a.fam = p.id; }
    const via = p || (isRoot && room ? acts.get(room) : null);
    a.top = via ? (via === gui ? a.id : via.top) : null;
    // родословная (ядро, _lineage_for): эмиттер из той же комнаты — его родословная и его карточка
    if (e && e.kind !== 'room' && e.room === room) a.lineage = [...e.lineage, [e.kind, e.id, e.room, e.toolName]];
    if (a.top) treeSize.set(a.top, (treeSize.get(a.top) || 0) + 1);
    acts.set(a.id, a);
    links.onAct(a);
    return a;
  }
  // Случайная мать из списка, которая может родить вид kind. Упёршихся в границу детей или дерева — из списка вон
  // (до конца шага им не освободиться); упёршихся только в тулы — пропустить. Никого — null.
  function pickMother(list, kind) {
    for (let tries = 0; list.length && tries < 64; tries++) {
      const k = Math.floor(rnd() * list.length), m = list[k];
      if (canMother(m, kind)) return m;
      if (canMother(m, 'agent')) continue;
      list[k] = list[list.length - 1]; list.pop();
    }
    return null;
  }
  function unfamily(a) {
    const p = a.fam ? acts.get(a.fam) : null;
    if (p) { p.kids--; if (a.kind === 'tool') p.tools--; }
    if (a.top) { const n = (treeSize.get(a.top) || 1) - 1; if (n > 0) treeSize.set(a.top, n); else treeSize.delete(a.top); }
  }

  // Комната и её корневая активность. Обычно у первой корневой комнаты процесса корневая — сама GUI-активность
  // (тул launch_gui модуля gui): агенты, созданные пользователем, — её дети.
  function newRoom(parentRoom = null, emitter = null, guiRoot = false) {
    const room = makeAct('room', { room: parentRoom, emitter, toolName: 'room' });
    // эмиттер корневой — сама комната, как у ядра (kernel/activities/manager.py)
    const root = guiRoot ? makeAct('tool', { emitter: room.id, room: room.id, isRoot: true, toolName: 'launch_gui' })
      : makeAct('agent', { emitter: room.id, room: room.id, isRoot: true });
    if (guiRoot) { root.owner = 'gui'; root.lifeLeft = Infinity; gui = root; }
    room.rootId = root.id;
    return [room, root];
  }

  // Кто может породить ребёнка: живые агенты и GUI (GUI порождает только агентов — «Создать агента»).
  function parents() {
    const out = [];
    for (const a of acts.values()) if (a.kind === 'agent') out.push(a);
    if (gui && acts.has(gui.id)) out.push(gui);
    return out;
  }

  function textChunk(text) { return { kind: 'text', id: null, text }; }
  function thinkChunk(text) { return { kind: 'text', id: null, text, thinking: true }; }

  // Агент рождается только тулом create_agent (как в системе: напрямую агент агента не порождает). Вызов — тул у
  // parent; агент появляется, пока тул жив (эмиттер агента — тул, родословная — через тул); тул вскоре кончается, агент
  // остаётся. seed — начальный мир: тул давно кончился. → тул; born(agent) — родился (задача уже в ленте),
  // done(agent | null) — тул кончился.
  function agentByTool(parent, chunks, { author = parent.id, meta = null, seed = false, born = null, done = null } = {}) {
    const t = makeAct('tool', { emitter: parent.id, room: parent.room, toolName: 'create_agent' });
    t.quiet = parent === gui; t.lifeLeft = Infinity;      // у GUI — служебный (ответ — итогом команды create_agent)
    const task = chunks.map((c) => c.text).filter(Boolean).join(' ');
    addMessage(t, [textChunk(task ? `task: ${task.slice(0, 160)}` : 'task: —')], 'none');
    let a = null;
    t.onEnd = () => { if (done) done(a && acts.has(a.id) ? a : null); };
    const birth = () => {
      if (!acts.has(t.id)) return;
      a = makeAct('agent', { emitter: t.id, room: parent.room, by: acts.has(parent.id) ? parent : null });
      const m = addMessage(a, chunks);
      m.author = author;
      if (meta) m.meta = meta;
      if (!seed) created(a);
      if (born) born(a);
      // итог тула — id созданного агента (канон роли: «ID созданного агента»), пересылка унесёт его в слот вызвавшего
      const r = addMessage(t, [textChunk(`создан агент ${a.id}`)], 'activity');
      if (!seed) pending.push(B.messageAdded(t.id, msgRec(r)));
      t.answered = true;
      t.lifeLeft = 2 + Math.floor(rnd() * 3);
    };
    if (seed) { birth(); kill(t); return t; }
    created(t);
    soon.push(birth);
    return t;
  }

  // Ответ агента стримом: сначала размышление (отдельный чанк-размышление), потом сам ответ.
  // Ответ агента пишется — у сообщения полулокальная мета инференса inference.token_receiving = true; дописан — false
  // (как у модуля инференса: по ней окно знает, что сообщение ещё пополняется).
  const RECEIVING = (on) => [['semilocal', 'inference.token_receiving', 'inference', on]];
  // Фаза генерации агента — полулокальная мета модуля инференса inference.phase на активности агента (как у
  // настоящего модуля: preparing → sending → prefill → receiving; кончил — ключа нет)
  function genPhase(a, phase) {
    a.meta = (a.meta || []).filter((e) => !(e[1] === 'inference.phase' && e[2] === 'inference'));
    if (phase == null) { pending.push(B.metaDeletedRec('activity', a.id, 'semilocal', 'inference.phase', 'inference')); return; }
    a.meta.push(['semilocal', 'inference.phase', 'inference', phase]);
    pending.push(B.metaSetRec('activity', a.id, 'semilocal', 'inference.phase', 'inference', phase));
  }
  function startReply(a) {
    const m = addMessage(a, [thinkChunk('')]);
    m.meta = RECEIVING(true);
    if (acts.has(a.id)) genPhase(a, 'receiving');
    a.reply = { m, left: sc.replyTokens * (0.5 + rnd()), think: sc.replyTokens * 0.3 * (0.5 + rnd()) };
    return m;
  }
  function endReply(a) {
    const m = a.reply && a.reply.m;
    a.reply = null;
    if (acts.has(a.id)) genPhase(a, null);
    if (!m || !a.feed.includes(m)) return;
    m.meta = RECEIVING(false);
    m.gen++;
    pending.push(B.messageChanged(a.id, msgRec(m)));
  }

  function addMessage(a, chunks, authorKind = 'activity') {
    const m = { id: nextId('msg'), authorKind, author: authorKind === 'activity' ? a.id : null, timeUs: nowUs(), gen: 1, chunks };
    a.feed.push(m);
    if (a.feed.length > sc.feedCap) {
      const gone = a.feed.shift();
      pending.push(B.messageRemoved(a.id, gone.id));
    }
    return m;
  }

  // Вложение: обычно картинка, иногда таблица (просмотрщика нет — плашка «Скачать»). id чанка по канону оканчивается
  // расширением.
  function attachment() {
    const token = `body_${(++seq).toString(36)}`;
    if (rnd() < 0.25) {
      const csv = new TextEncoder().encode(`слово,число\n${cell()},${Math.floor(rnd() * 100)}\n${cell()},${Math.floor(rnd() * 100)}\n`);
      bodies.set(token, csv);
      return { kind: 'bin', id: `${nextId('table')}.csv`, size: csv.length, token, hint: 'text/csv', ext: 'csv' };
    }
    const png = pick(pngs);
    bodies.set(token, png);
    return { kind: 'bin', id: `${nextId('picture')}.png`, size: png.length, token, hint: 'image/png', ext: 'png' };
  }

  // --- записи --------------------------------------------------------------------------------------------------

  function bodyNumber(token) {
    let n = frameBodies.get(token);
    if (n === undefined) { n = frameBodies.size + 1; frameBodies.set(token, n); }
    return n;
  }

  function chunkRec(c) {
    // размышление модели — отдельный текстовый чанк с полулокальной метой inference.field = 'thinking' (как у модуля инференса)
    if (c.kind === 'text') return B.textChunk(c.id, c.text, c.thinking ? { meta: B.meta([['semilocal', 'inference.field', 'inference', 'thinking']]) } : {});
    return B.binaryChunkRef(c.id, c.size, bodyNumber(c.token), { hint: c.hint, ext: c.ext });
  }

  function msgRec(m) {
    return B.message(m.id, { authorKind: m.authorKind, author: m.author, timeUs: m.timeUs, generation: m.gen,
      meta: B.meta(m.meta || []), chunks: m.chunks.map(chunkRec) });
  }

  function actRec(a) {
    const feedOwner = a.kind === 'room' && a.rootId;
    return B.activity({
      id: a.id, kind: a.kind, emitter: a.emitter, room: a.room, toolName: a.toolName, owner: a.owner, createdUs: a.createdUs,
      isRoot: a.isRoot, meta: B.meta(a.meta), feed: feedOwner ? null : B.feed(a.gen, a.feed.map(msgRec)),
      rootId: a.rootId, isolation: a.isolation, lineage: a.lineage.map((c) => B.lineageCard(...c)),
    });
  }

  function created(a) { pending.push(B.activityCreated(actRec(a))); if (a.kind === 'agent') emptyDirty = true; }

  // Пустой старт: «Создать агента» без задачи можно, пока живых агентов в зоне GUI не больше
  // настройки [create_agent].empty_max; иначе нужна задача. Фронтенд узнаёт заранее — возможность empty_task в CAPS
  // (шлётся при изменении; пересчёт — раз в такт, если агенты рождались / уходили или настройку поправили).
  let emptyDirty = true, emptySent = null;
  // Зона GUI — восходящая идентификация, как у ядра: активность в зоне, если GUI — она сама или стоит в её родословной
  // (родословная помнит и умерших: агента рождает тул create_agent, тул кончается, а цепочка «GUI → тул → агент» в
  // родословной остаётся). Родословная — в пределах комнаты; корневая комнаты и её родословная — через саму комнату
  // (комната живёт во внешней). Один хозяин проверки на весь макет: настройки активности, меню, порог пустого старта.
  function inZone(a) {
    if (!gui || !acts.has(gui.id)) return false;
    for (let x = a, k = 0; x && k < 256; k++) {
      if (x === gui || x.emitter === gui.id || x.lineage.some((c) => c[1] === gui.id)) return true;
      x = x.room ? acts.get(x.room) : null;
    }
    return false;
  }
  function zoneAgentCount() {
    let n = 0;
    for (const a of acts.values()) if (a.kind === 'agent' && inZone(a)) n++;
    return n;
  }
  function emptyAllowed() {
    const max = Number(settings.value('settings:gui', 'create_agent.empty_max'));
    return !Number.isFinite(max) || zoneAgentCount() <= max;
  }
  // Размер нод при рождении и настройки холста: [nodes] и [canvas] модуля gui → уведомление look; при
  // подключении (после I-кадра) и после правки settings.toml модуля gui
  function sendLook() {
    const n = (k) => Number(settings.value('settings:gui', 'nodes.' + k));
    const v = {};
    for (const k of ['agent', 'tool']) { const w = n(k + '_w'), h = n(k + '_h'); if (Number.isFinite(w) && Number.isFinite(h)) v[k + '_size'] = [w, h]; }
    const hint = settings.value('settings:gui', 'canvas.nav_hint');
    if (typeof hint === 'boolean') v.nav_hint = hint;
    const length = settings.value('settings:gui', 'canvas.link_len_mul');
    if (Number.isFinite(length) && length > 0) v.link_len_mul = length;
    notices.push({ kind: NOTICE.LOOK, value: v });
  }
  function syncEmptyCap() {
    if (!emptyDirty) return;
    emptyDirty = false;
    const v = emptyAllowed();
    if (v !== emptySent) { emptySent = v; notices.push({ kind: NOTICE.CAPS, value: { empty_task: v } }); }
  }

  // --- вызов тула и его ответ (канон: распознаватель + пересылка последнего сообщения) ---
  // Вызов: под сообщением-вызовом в ленте вызвавшего сразу пустой слот — 0 чанков, мета answer, автор — тул. Пока слот
  // пуст, инференс не идёт дальше него: всё, что легло ниже, — очередь (hasOpenSlot).
  function slotFor(caller, tool, call) {
    if (call) { const c = addMessage(caller, [textChunk(call)]); pending.push(B.messageAdded(caller.id, msgRec(c))); }
    const m = addMessage(caller, [], 'activity');
    m.author = tool.id;
    m.meta = [['semilocal', 'answer', 'recognizer', true], ['semilocal', 'recognizer.tool', 'recognizer', tool.toolName || '']];
    m.slot = true;
    pending.push(B.messageAdded(caller.id, msgRec(m)));
    return m;
  }
  const hasOpenSlot = (a) => a.feed.some((m) => m.slot && m.chunks.length === 0);
  // Ответ — последнее сообщение активности, пишет его она сама в свою ленту (тул — итог, агент — последняя реплика).
  function say(a, chunks) {
    const m = addMessage(a, chunks, 'activity');
    pending.push(B.messageAdded(a.id, msgRec(m)));
    return m;
  }
  // Пересылка при смерти: последнее непустое сообщение → слот в ленте эмиттера (автор слота — умершая); слота нет —
  // в конец ленты эмиттера; эмиттер мёртв — выше по родословной, ближайшему живому, с пометкой эскалации и цепочкой
  // умерших. Корневая комнаты — без пересылки (лента комнаты и есть её лента); комната пересылает ленту корневой.
  // Служебные тулы (quiet: тулы связей у GUI) — без ответа.
  function forward(a, last) {
    if (a.quiet || !last || (a.isRoot && a.kind !== 'room')) return;
    const chunks = last.chunks.map((c) => ({ ...c }));
    const e = a.emitter && acts.get(a.emitter);
    if (e) {
      const slot = e.feed.find((m) => m.slot && m.author === a.id && m.chunks.length === 0);
      if (slot) { slot.chunks = chunks; slot.gen++; pending.push(B.messageChanged(e.id, msgRec(slot))); return; }
      const m = addMessage(e, chunks, 'activity'); m.author = a.id;
      pending.push(B.messageAdded(e.id, msgRec(m)));
      return;
    }
    const chain = a.emitter ? [a.emitter] : [];
    let to = null;
    for (let i = a.lineage.length - 1; i >= 0 && !to; i--) { const y = acts.get(a.lineage[i][1]); if (y) to = y; else if (a.lineage[i][1] !== a.emitter) chain.push(a.lineage[i][1]); }
    if (!to) return;
    const m = addMessage(to, chunks, 'activity'); m.author = a.id;
    m.meta = [['global', 'escalated_from_chain', 'forwarding', true], ['global', 'escalated_chain', 'forwarding', chain]];
    pending.push(B.messageAdded(to.id, msgRec(m)));
  }
  const lastOf = (a) => {
    const feed = a.kind === 'room' && a.rootId && acts.get(a.rootId) ? acts.get(a.rootId).feed : a.feed;
    for (let i = feed.length - 1; i >= 0; i--) if (feed[i].chunks.length) return feed[i];
    return { chunks: [textChunk('(в ленте нет сообщений)')] };
  };

  // язык «ядра» макета — для его служебных строк
  const L2 = (ru, en) => (language === 'en' ? en : ru);
  // завершить немедленно (тул stop_activity): тулу — замечание обвязки «прервано принудительно» в его ленту (канон 020
  // §2), агенту — ничего; затем удаление (последнее сообщение — предку посмертной пересылкой)
  function stopNow(a) {
    if (!acts.has(a.id)) return;
    if (a.kind === 'tool') {
      const m = addMessage(a, [textChunk(L2(`исполнение тула ${a.toolName} прервано принудительно`, `execution of the ${a.toolName} tool was stopped forcibly`))], 'none');
      pending.push(B.messageAdded(a.id, msgRec(m)));
    }
    kill(a);
  }

  function kill(a) {
    if (!acts.has(a.id)) return;
    const last = lastOf(a);
    // Комната уносит своих членов (сначала члены).
    if (a.kind === 'room') for (const x of [...acts.values()]) if (x.room === a.id) kill(x);
    forward(a, last);
    acts.delete(a.id);
    unfamily(a);
    links.onKill(a);
    actSettings.forget(a.id);
    actMenu.forget(a.id);
    if (a.onEnd) { const f = a.onEnd; a.onEnd = null; f(); }
    if (life) life.onKill(a);
    if (a.kind === 'agent') emptyDirty = true;
    pending.push(B.activityRemoved(a.id, a.kind, a.room));
  }

  // --- такт мира -----------------------------------------------------------------------------------------------

  function step() {
    for (const fn of soon.splice(0)) fn();
    syncEmptyCap();
    const list = [...acts.values()];
    const agents = list.filter((a) => a.kind === 'agent');
    if (life) life.step();
    else if (sc.chain) chainStep();
    else births(parents());
    // смерти по сроку: тулы рулетки и служебные тулы связей (тулы жизни агентов ведёт она сама — срок у них бесконечный);
    // агенты и комнаты — изредка, только в рулетке
    for (const a of list) {
      if (!acts.has(a.id)) continue;
      if (a.kind === 'tool' && --a.lifeLeft <= 0) {
        if (!a.quiet && !a.answered) {     // итог — последним сообщением в своей ленте; пересылка унесёт его в слот
          const chunks = [textChunk(`итог ${a.toolName}: ${words(6)}`)];
          if (rnd() < sc.attachRate) chunks.push(attachment());
          say(a, chunks);
        }
        kill(a);
      } else if (life) continue;
      else if (a.kind === 'agent' && !a.isRoot && rnd() < sc.agentDeathRate) kill(a);
      else if (a.kind === 'room' && a.room && rnd() < sc.roomDeathRate) {
        // В большом мире случайный уход гасит одну рабочую комнату. Закрытие ветки остаётся действием оператора.
        if (agentsPerRoom === 0 || ![...acts.values()].some(child => child.kind === 'room' && child.room === a.id)) kill(a);
      }
    }
    links.step(sc);                      // кто-то пишет, кто-то ждёт (связи)
    // стриминг ответов
    for (const a of agents) {
      if (!acts.has(a.id)) continue;
      if (!a.reply && !hasOpenSlot(a) && rnd() < sc.replyStartRate) {   // пустой слот — инференс ждёт тул
        pending.push(B.messageAdded(a.id, msgRec(startReply(a))));
      } else if (a.reply) {
        const m = a.reply.m;
        if (!a.feed.includes(m)) { a.reply = null; continue; }
        const thinking = a.reply.think > 0;
        if (!thinking && a.reply.left <= 0) { endReply(a); continue; }   // ход без слов — только размышление
        const last = m.chunks.at(-1);
        const switching = !thinking && last && last.thinking;       // размышление кончилось — начинается ответ
        const lead = switching && a.reply.lead ? a.reply.lead : '';
        const piece = (last && last.text && !switching ? ' ' : '') + lead + words(sc.tokensPerAppend);
        if (streaming === 'appended' || switching) {
          const c = thinking ? thinkChunk(piece) : textChunk(piece);
          m.chunks.push(c);
          if (streaming === 'appended') pending.push(B.messageAppended(a.id, m.id, [chunkRec(c)]));
          else { m.gen++; pending.push(B.messageChanged(a.id, msgRec(m))); }
        } else {
          // склейка ядра (концепт 090, 1.15г): дописан конец текстового чанка — запись 0x021D, только добавка
          last.text += piece;
          pending.push(B.messageTextExtended(a.id, m.id, m.chunks.length - 1, last.id, piece));
        }
        if (thinking) a.reply.think -= sc.tokensPerAppend;
        else if ((a.reply.left -= sc.tokensPerAppend) <= 0) endReply(a);
      }
    }
    // мета и оповещения
    if (rnd() < sc.metaRate && agents.length) {
      const a = pick(agents);
      if (acts.has(a.id)) {
        // мета живёт: свой ключ макета (цвет меняет только оператор)
        const mood = Math.floor(rnd() * 360);
        a.meta = a.meta.filter((e) => e[1] !== 'mock.mood').concat([['global', 'mock.mood', 'mock', mood]]);
        pending.push(B.metaSetRec('activity', a.id, 'global', 'mock.mood', 'mock', mood));
      }
    }
    if (rnd() < sc.notifyRate) pending.push(B.notification(nowUs(), pick(['INFO', 'WARNING']), 'mock.tick', 'mock', words(5)));
    // счётчик — у каждого агента сразу (до трёх новых за такт), дальше растёт у случайного
    if (agents.length) {
      let fresh = 0;
      for (const a of agents) { if (a.tokK === undefined) { tokenCaption(a); if (++fresh >= 3) break; } }
      if (rnd() < 0.35) tokenCaption(pick(agents));
    }
  }

  // --- заголовок ноды по мете (gui.caption_*; модуль gui, 29.10) — как от счётчика токенов --------------------------
  // Настоящий модуль пишет глобальные gui.caption_override (шаблон) и gui.caption_progress; бекенд gui рендерит шаблон
  // и кладёт готовый текст полулокальной gui.caption с меткой исходного названия. Макет делает то же сразу.
  const CAPTION_ORIGINAL = '\u27e6original\u27e7', CONTEXT_K = 192;
  function setActMeta(a, area, name, owner, value) {
    a.meta = a.meta.filter((e) => !(e[1] === name && e[2] === owner));
    a.meta.push([area, name, owner, value]);
    pending.push(B.metaSetRec('activity', a.id, area, name, owner, value));
  }
  function tokenCaption(a) {
    if (!acts.has(a.id) || a === gui) return;
    a.tokK = Math.min(CONTEXT_K, (a.tokK || 4 + Math.floor(rnd() * 30)) + 1 + Math.floor(rnd() * 9));
    const tail = ` (${a.tokK}k/${CONTEXT_K}k)`;
    setActMeta(a, 'global', 'gui.caption_override', '', '{{original}}' + tail);
    setActMeta(a, 'semilocal', 'gui.caption', 'gui', CAPTION_ORIGINAL + tail);
    setActMeta(a, 'global', 'gui.caption_progress', '', Math.round((a.tokK / CONTEXT_K) * 100));
  }

  // Сценарий «цепочка» (scenarios.js): ветка агентов, каждый создан предыдущим; постояла — исчезла; пауза — снова.
  const chain = { phase: 'grow', wait: 0, list: [], asked: 0 };
  function chainStep() {
    const c = sc.chain;
    if (chain.wait > 0) { chain.wait--; return; }
    if (chain.phase === 'grow') {
      if (chain.list.length >= c.count) { chain.phase = 'hold'; chain.wait = c.holdTicks; return; }
      if (chain.asked > chain.list.length) return;                 // прошлый ещё не родился
      const parent = chain.list.length ? chain.list[chain.list.length - 1] : gui;
      if (!parent || !acts.has(parent.id)) { chain.list = []; chain.asked = 0; return; }
      const n = chain.list.length + 1;
      if (parent !== gui) {
        const m = addMessage(parent, [textChunk(`вызов create_agent: звено ${n}`)]);
        pending.push(B.messageAdded(parent.id, msgRec(m)));
      }
      chain.asked++;
      agentByTool(parent, [textChunk(`Задача: звено ${n} — создай следующего`)], { born: (a) => chain.list.push(a) });
      chain.wait = c.everyTicks - 1;
      return;
    }
    if (chain.phase === 'hold') {
      for (const a of chain.list.slice().reverse()) kill(a);       // с самого глубокого: ветка тает снизу вверх
      chain.list = []; chain.asked = 0;
      chain.phase = 'grow'; chain.wait = c.pauseTicks;
    }
  }

  // Рулетка рождений (все сценарии, кроме живых): мать — случайная из живых агентов и GUI, вид ребёнка — случайный.
  // Рождений за такт: целая часть ставки + ещё одно с вероятностью дробной (ставка меньше 1 тоже работает).
  function births(mothers) {
    const rate = sc.birthsPerTick * (0.5 + rnd());
    let n = Math.floor(rate) + (rnd() < rate - Math.floor(rate) ? 1 : 0);
    while (n-- > 0) {
      if (acts.size >= sc.maxActs) break;
      const r = rnd();
      const want = r < sc.roomRate ? 'room' : r < sc.roomRate + sc.agentRate ? 'agent' : 'tool';
      const parent = pickMother(mothers, want === 'tool' ? 'tool' : 'agent');
      if (!parent) break;
      const kind0 = parent === gui && want === 'tool' ? 'agent' : want;   // GUI создаёт только агентов
      if (kind0 === 'room' && parent !== gui) {
        const [room, root] = newRoom(parent.room, parent.id);
        created(room); created(root);
      } else {
        const kind = kind0 === 'room' ? 'agent' : kind0;
        const tool = kind === 'agent' ? agentByTool(parent, [textChunk(`Задача: ${words(8)}`)])
          : makeAct('tool', { emitter: parent.id, room: parent.room, toolName: pick(['read', 'write', 'search', 'run', 'fetch']) });
        if (kind === 'tool') created(tool);
        if (parent !== gui) slotFor(parent, tool, `вызов ${tool.toolName}: ${words(4)}`);
      }
    }
  }

  // --- состояние модуля gui и команды -------------------------------------------------------------------------
  // Состояние модуля gui в кадре (ВРЕМЕННО — пока модуль gui не определил своё): каждое значение — полное
  // состояние (и в I, и в P). kernel_languages — языки ядра; kernel_language_next — настройка «язык после перезапуска».

  // inference_provider — провайдер инференса по умолчанию (настройка ядра; '' — не выбран: плашка GUI просит выбрать),
  // inference_providers — какие есть (настройки модуля инференса) — ВРЕМЕННЫЕ имена, ПИСЬМО_БЕКЕНДУ_провайдер_по_умолчанию.md
  const providerNow = () => String(settings.value('settings:kernel/global', 'kernel.default_inference_provider') ?? '');
  const providersNow = () => {
    const p = settings.value('settings:inference', 'providers');
    return p && typeof p === 'object' ? Object.entries(p).map(([name, v]) => ({ name, family: (v && v.family) || '' })) : [];
  };
  const hasProvider = () => { const p = providerNow(); return !!p && providersNow().some((x) => x.name === p); };
  function guiState() {
    return B.dict({ sessions: 1, kernel_languages: [...SUPPORTED_LANGUAGES], kernel_language_next: KERNEL.language,
      inference_provider: providerNow(), inference_providers: providersNow().map((x) => B.dict(x)) });
  }

  // Команда фронтенда (канон, арх. gui, «Команды»): команда-функция отвечает сразу (done / refused); команда-ТУЛ — accepted
  // сразу, а итог тула — уведомлением command_result после кадра, в котором видны его изменения мира. Обработчик
  // команды-тула может вернуть обещание: итог — когда тул кончился (create_agent — когда агент родился).
  async function command(bytes) {
    let cmd;
    try { cmd = await decodeCommand(bytes); } catch (e) { return encodeReply({ requestId: -1, status: STATUS.ERROR, reason: 'bad_command', text: e.message }); }
    const { requestId, intent, args } = cmd;
    await new Promise((r) => setTimeout(r, 40 + rnd() * 80));   // как будто сеть
    const run = handlers[intent];
    if (!run) return encodeReply({ requestId, status: STATUS.REFUSED, reason: 'unknown_intent' });
    if (!TOOL_INTENTS.has(intent)) return encodeReply({ requestId, ...(await run(args || {})) });
    Promise.resolve().then(() => run(args || {}))
      .catch((e) => ({ status: STATUS.ERROR, reason: 'failed', text: String(e && e.message) }))
      .then((r) => results.push({ kind: NOTICE.COMMAND_RESULT, value: { request: requestId, status: r.status, reason: r.reason ?? null, text: r.text ?? null, value: r.value ?? null } }));
    return encodeReply({ requestId, status: STATUS.ACCEPTED });
  }
  const noSettings = (fn) => (args) => (settings.has(args.id) ? { status: STATUS.REFUSED, reason: 'settings_file' } : fn(args));
  let viewRevision = 0, viewIntent = 0;
  const handlers = {
    [INTENT.CHANGE_LANGUAGE](args) {
      const lang = args.language;
      if (lang !== 'auto' && !SUPPORTED_LANGUAGES.includes(lang)) return { status: STATUS.REFUSED, reason: 'language_unsupported' };
      KERNEL.language = lang;
      pending.push(B.moduleState('gui', 'p', guiState()));
      return { status: STATUS.DONE };
    },
    // провайдер по умолчанию: тул write_settings настроек ядра (как настоящий модуль gui — лентой GUI-активности)
    [INTENT.SET_DEFAULT_PROVIDER](args) {
      const name = String(args.provider || '');
      if (!providersNow().some((x) => x.name === name)) return { status: STATUS.REFUSED, reason: 'no_provider' };
      const w = settingsWritten('kernel/global', settings.write({ target: 'kernel/global', changes: [['kernel.default_inference_provider', name]] }));
      return w.status === STATUS.DONE ? { status: STATUS.DONE } : w;
    },
    [INTENT.SEND_MESSAGE]: (args) => sendMessage(args),
    [INTENT.CREATE_AGENT]: (args) => createAgent(args),
    [INTENT.MESSAGE_ALL]: (args) => messageAll(args),
    [INTENT.MESSAGE_REACH](args) {
      const t = links.reach(args.from);
      return t ? { status: STATUS.DONE, value: { targets: t } } : { status: STATUS.REFUSED, reason: 'activity_gone' };
    },
    [INTENT.UPLOAD_START]: (args) => uploadStart(args),
    [INTENT.UPLOAD_PART]: (args) => uploadPart(args),
    [INTENT.UPLOAD_DISCARD](args) { uploadDiscard(args.upload); return { status: STATUS.DONE }; },
    [INTENT.MESSAGE_TARGETS]: (args) => links.messageTargets(args),
    [INTENT.LINK_ADD]: (args) => links.linkAdd(args),
    [INTENT.LINK_REMOVE]: (args) => links.linkRemove(args),
    [INTENT.WAIT_CANCEL]: (args) => links.waitCancel(args),
    // вопрос рисования (2.8, Д-24); askMs — добавочная задержка ответа, для проверки ожидания и потолка
    async [INTENT.LINK_TARGETS](args) {
      if (opts.askMs) await new Promise((r) => setTimeout(r, opts.askMs));
      return links.linkTargets(args);
    },
    [INTENT.SETTINGS_LIST]: () => settings.list(),
    [INTENT.ACTIVITY_TABS]: () => actSettings.tabs(),
    [INTENT.ACTIVITY_SETTINGS_GET]: (args) => actSettings.get(args),
    [INTENT.ACTIVITY_SETTINGS_SET]: (args) => actSettings.set(args),
    [INTENT.ACTIVITY_MENU_GROUPS]: () => actMenu.groups(),
    [INTENT.ACTIVITY_MENU_STATE]: (args) => actMenu.state(args),
    [INTENT.ACTIVITY_MENU_CLICK]: (args) => actMenu.click(args),
    // меню записи дерева файлов: группы «модулей», их ответы — уведомлением; путь; проводника у макета нет
    [INTENT.FILES_MENU_GROUPS]: () => ({ status: STATUS.DONE, value: { groups: customTabs.filesMenuGroups() } }),
    [INTENT.FILES_MENU_STATE](args) {
      for (const m of Array.isArray(args.modules) ? args.modules : []) {
        notices.push({ kind: NOTICE.FILES_MENU_STATE, value: m.module === 'timeline_demo'
          ? { entry: args.id, module: m.module, ...customTabs.filesMenuState(args) } : { entry: args.id, module: m.module, error: 'no_function' } });
      }
      return { status: STATUS.DONE, value: {} };
    },
    [INTENT.FILES_MENU_CLICK](args) {
      const r = customTabs.filesMenuClick(args);
      if (r.open) notices.push({ kind: NOTICE.CUSTOM_TAB_OPEN, value: r.open });
      return { status: STATUS.DONE, value: { error: r.error } };
    },
    [INTENT.FS_PATH](args) {
      const path = fs.pathOf(args.id);
      return path ? { status: STATUS.DONE, value: { path } } : { status: STATUS.REFUSED, reason: 'not_found' };
    },
    [INTENT.FS_REVEAL]: () => ({ status: STATUS.REFUSED, reason: 'unavailable' }),
    [INTENT.PALETTE_LIST]: () => palettes.list(),
    [INTENT.PALETTE_ITEMS]: (args) => palettes.items(args),
    [INTENT.PALETTE_TARGETS]: (args) => palettes.targets(args),
    [INTENT.PALETTE_DROP]: (args) => palettes.drop(args),
    [INTENT.ABOUT]: () => about.about(),
    // вкладки модулей: вызов, события, мир модуля в окне (как gui: ключ world_view в ответе модуля — окну уведомление)
    [INTENT.CUSTOM_TAB_CALL](args) {
      if (args.world_view_intent != null && args.world_view_intent < viewIntent) return { status: STATUS.DONE, value: { value: null } };
      const r = customTabs.call(args);
      const answer = r.status === STATUS.DONE && r.value ? r.value.value : null;
      if (answer && typeof answer === 'object' && 'world_view' in answer) {
        viewRevision++; viewIntent = args.world_view_intent ?? viewIntent;
        notices.push({ kind: NOTICE.WORLD_VIEW, value: answer.world_view ?
          { module: args.module, ...answer.world_view, check_s: 2, revision: viewRevision, intent: viewIntent } :
          { revision: viewRevision, intent: viewIntent } });
      }
      return r;
    },
    [INTENT.CUSTOM_TAB_EVENT]: (args) => customTabs.event(args),
    [INTENT.WORLD_VIEW_FRAMES](args) {
      if (args.revision != null && args.revision !== viewRevision) return { status: STATUS.DONE, value: { stale: true, revision: viewRevision } };
      const r = customTabs.frames(args);
      if (r.value) r.value.revision = viewRevision;
      return r;
    },
    world_view_shown: (args) => ({ status: args.revision === viewRevision && args.intent === viewIntent ? STATUS.DONE : STATUS.REFUSED, value: {} }),
    [INTENT.ROLE_TITLES]() { return { status: STATUS.DONE, value: { titles: roleTitles() } }; },
    [INTENT.WORLD_PAUSE]() { worldPaused = true; pending.push(B.globalVar('kernel_pause', true)); return { status: STATUS.DONE, value: { paused: true } }; },
    [INTENT.WORLD_RESUME]() { worldPaused = false; pending.push(B.globalVar('kernel_pause', false)); return { status: STATUS.DONE, value: { paused: false } }; },
    [INTENT.WORLD_VIEW_LEAVE](args) {
      customTabs.leave(); viewIntent = args.intent ?? viewIntent;
      notices.push({ kind: NOTICE.WORLD_VIEW, value: { revision: ++viewRevision, intent: viewIntent } });
      return { status: STATUS.DONE, value: {} };
    },
    // щелчок в дереве файлов — «модулям», подписанным на щелчки (как gui: их функция с пультом; пульт может открыть
    // их вкладку — окну уведомление custom_tab_open)
    [INTENT.FILES_TREE_CLICK](args) {
      const open = customTabs.treeClick(args);
      if (open) notices.push({ kind: NOTICE.CUSTOM_TAB_OPEN, value: open });
      return { status: STATUS.DONE, value: {} };
    },
    [INTENT.BYE]: () => ({ status: STATUS.DONE, value: {} }),
    // файлы: дерево и чтение — модуль файлов; файлы настроек файловым тулам закрыты (канон) — только тулами настроек
    [INTENT.FS_LIST]: (args) => fs.list(args),
    [INTENT.FS_READ]: noSettings((args) => fs.read(args, makePng)),
    [INTENT.FS_READ_TEXT]: noSettings((args) => fs.readText(args)),
    [INTENT.FS_WRITE_TEXT]: noSettings((args) => writeText(args)),
    // тулы настроек (К-Н1): текст файла целиком, те же аргументы и ответы, что у текстовых тулов; target — id файла
    // тулы настроек: копия настроек и изменения (канон v26.131), как у настоящего модуля gui; target — имя модуля
    [INTENT.READ_SETTINGS]: (args) => settings.read(args),
    [INTENT.WRITE_SETTINGS]: (args) => settingsWritten(args.target, settings.write(args)),
    [INTENT.WRITE_SECRET_SETTING]: (args) => settings.writeSecret(args),
  };

  // Запись текста из редактора: модуль gui зовёт лентой GUI-активности тул write_file модуля
  // файлов, а для файла настроек — write_settings (К-Н1) — в мире это короткий тул у GUI. Большой текст — из мешка
  // загрузок (UTF-8).
  function writeText(args) {
    let text = args.text;
    if (args.upload != null) {
      const u = bag.get(args.upload);
      if (!u || u.got !== u.size) return { status: STATUS.REFUSED, reason: 'upload_missing' };
      const bytes = new Uint8Array(u.size);
      let at = 0; for (const p of u.parts) { bytes.set(p, at); at += p.length; }
      bag.delete(args.upload);
      text = new TextDecoder().decode(bytes);
    }
    const r = (settings.has(args.id) ? settings : fs).writeText({ id: args.id, text, expect: args.expect });
    if (args.id === 'settings:gui' && r.status === STATUS.DONE) { emptyDirty = true; sendLook(); }
    // провайдер по умолчанию или набор провайдеров поменялись (в том числе формой настроек) — новое состояние модуля gui
    if ((args.id === 'settings:kernel/global' || args.id === 'settings:inference') && r.status === STATUS.DONE) pending.push(B.moduleState('gui', 'p', guiState()));
    if (r.status === STATUS.DONE && gui && acts.has(gui.id)) soon.push(() => {
      if (!acts.has(gui.id)) return;
      const t = makeAct('tool', { emitter: gui.id, room: gui.room, toolName: settings.has(args.id) ? 'write_settings' : 'write_file' });
      t.lifeLeft = 6; t.quiet = true;
      created(t);
    });
    return r;
  }

  // Записали настройки окном: у модуля gui — новый вид нод, у ядра и инференса — провайдеры; в мире — короткий тул у GUI
  function settingsWritten(target, r) {
    if (r.status !== STATUS.DONE) return r;
    const id = 'settings:' + target;
    if (id === 'settings:gui') { emptyDirty = true; sendLook(); }
    if (id === 'settings:kernel/global' || id === 'settings:inference') pending.push(B.moduleState('gui', 'p', guiState()));
    if (gui && acts.has(gui.id)) soon.push(() => {
      if (!acts.has(gui.id)) return;
      const t = makeAct('tool', { emitter: gui.id, room: gui.room, toolName: 'write_settings' });
      t.lifeLeft = 6; t.quiet = true;
      created(t);
    });
    return r;
  }

  // Пункты меню активности от модулей. Ответы модулей — уведомлениями после кадра.
  const actMenu = createMockActivityMenu({
    acts, gui: () => gui, inZone: (a) => inZone(a),
    notice: (kind, value) => notices.push({ kind, value }),
    later: (ms, fn) => setTimeout(fn, ms),
    notify: (level, code, text) => soon.push(() => pending.push(B.notification(nowUs(), level, code, 'gui', text))),
    feedLen: (a) => a.feed.length,
    // тул от имени GUI (как запись файла): короткая активность у GUI; конец — работа над целевой активностью
    callTool(name, args, done) {
      soon.push(() => {
        if (!gui || !acts.has(gui.id)) { done(); return; }
        const t = makeAct('tool', { emitter: gui.id, room: gui.room, toolName: name });
        const target = acts.get(args.activity);
        if (name === 'stop_activity') {
          // немедленно (kernel_delete_activity_async(id, cancel=True)): у тула — «прервано принудительно» в его ленту,
          // агент — удаляется сразу; результат уходит предку посмертной пересылкой
          t.lifeLeft = 2; t.quiet = true; t.onEnd = () => { if (target) stopNow(target); done(); };
        } else { t.lifeLeft = 15; t.quiet = true; t.onEnd = () => { compressFeed(target); done(); }; }
        created(t);
      });
    },
    // «попросить закончить»: просьба — обычное сообщение от GUI (тул отправки лентой GUI); агент макета слушается —
    // подводит итог и через пару секунд завершается сам (настоящий агент — поведенчески, как решит модель)
    askFinish(a, text) {
      soon.push(() => {
        if (!acts.has(a.id) || !gui || !acts.has(gui.id)) return;
        links.sendFrom(gui, a, text, [['global', 'gui.curator', 'gui', true]]);
        setTimeout(() => soon.push(() => {
          if (!acts.has(a.id)) return;
          const m = addMessage(a, [textChunk(L2('Итог: работа завершена по просьбе оператора.', 'Summary: work finished at the operator’s request.'))]);
          pending.push(B.messageAdded(a.id, msgRec(m)));
          setTimeout(() => soon.push(() => kill(a)), 800);
        }), 2000);
      });
    },
    // «заблокировать все права» — операторский этаж: сообщение-запрет в начало ленты (макет)
    blockRights(a, on) {
      soon.push(() => {
        if (!acts.has(a.id)) return;
        if (on) {
          const m = { id: nextId('msg'), authorKind: 'none', author: null, timeUs: nowUs(), gen: 1, chunks: [textChunk('⛔ deny: * (оператор заблокировал все права)')], blockAll: true };
          a.feed.unshift(m);
          pending.push(B.messageInserted(a.id, 0, msgRec(m)));
        } else {
          const i = a.feed.findIndex((m) => m.blockAll);
          if (i >= 0) { const m = a.feed[i]; a.feed.splice(i, 1); pending.push(B.messageRemoved(a.id, m.id)); }
        }
      });
    },
  });
  // Палитры модулей: бросок → вызовы тулов лентой GUI-активности по очереди (модуль gui печатает их сам).
  const about = createMockAbout();   // рассказы и субтитры модулей — для демо-мира (mock-about.js)
  // Тулы бросков — у модулей skills / roles; они идемпотентны: уже было — ответ с пометкой «уже» (мета tool_noop — имя
  // ВРЕМЕННОЕ, решает архитектор; К-Г9 §3), итог броска — already.
  // без провайдера по умолчанию GUI — не цель бросков (бросок на GUI создаёт агента, а ему нечем думать)
  const palettes = createMockPalettes({
    acts, gui: () => (hasProvider() ? gui : null), inZone: (a) => inZone(a),
    callTool: (name, args) => new Promise((resolve) => soon.push(() => paletteTool(name, args, resolve))),
  });
  function paletteTool(name, args, resolve) {
    if (!gui || !acts.has(gui.id)) { resolve({ error: 'no_gui' }); return; }
    if (name === 'create_agent') {
      const r = roleTexts(args.role);
      agentByTool(gui, [textChunk(args.task || `Твоя роль — ${r.title}. ${r.text}`)], {
        meta: [['global', 'gui.curator', 'gui', true]],
        born: (a) => { a.role = args.role; if (life) life.begin(a, 'top', 0); else startReply(a); },
        done: (a) => resolve(a ? { value: a.id } : { error: 'activity_gone' }),
      });
      return;
    }
    const tool = makeAct('tool', { emitter: gui.id, room: gui.room, toolName: name });
    tool.lifeLeft = 3; tool.quiet = true;
    addMessage(tool, [textChunk(Object.entries(args).map(([k, v]) => `${k}: ${v}`).join('\n'))], 'none');
    created(tool);
    // ответ тула — его последнее сообщение; «уже было» — с пометкой
    const answer = (text, noop) => {
      const m = addMessage(tool, [textChunk(text)]);
      if (noop) m.meta = [['global', 'tool_noop', 'tools', true]];
      pending.push(B.messageAdded(tool.id, msgRec(m)));
    };
    const a = acts.get(args.activity_id || args.target_activity_id);
    if (!a) { answer('активности нет'); resolve({ error: 'activity_gone' }); return; }
    if (name === 'load_skill_for' || name === 'load_skill_for_interroom') {
      const sk = skillTexts(args.skill), has = a.skills || (a.skills = new Set());
      if (has.has(args.skill)) { answer(`${a.id} уже умеет «${sk.title}»`, true); resolve({ value: a.id, already: true, text: sk.title }); return; }
      has.add(args.skill);
      const m = addMessage(a, [textChunk(`**Навык «${sk.title}»**\n\n${sk.text}`)]);
      m.author = tool.id;
      m.meta = [['global', 'skill_name', 'skills', args.skill]];
      pending.push(B.messageAdded(a.id, msgRec(m)));
      answer(`навык «${sk.title}» загружен: ${a.id}`);
      resolve({ value: a.id });
      return;
    }
    if (name === 'assign_role' || name === 'assign_role_interroom') {
      const r = roleTexts(args.role);
      if (a.role === args.role) { answer(`${a.id} уже ${r.title}`, true); resolve({ value: a.id, already: true, text: r.title }); return; }
      for (const old of a.roleMsgs || []) { const i = a.feed.indexOf(old); if (i >= 0) { a.feed.splice(i, 1); pending.push(B.messageRemoved(a.id, old.id)); } }
      // как у модуля ролей: проза роли (type = system) и права её тулов (type = tool), у всех — полулокальная role
      const roleMeta = (type) => [['global', 'type', null, type], ['semilocal', 'role', 'roles', args.role]];
      const m = { id: nextId('msg'), authorKind: 'none', author: null, timeUs: nowUs(), gen: 1, chunks: [textChunk(`Роль: ${r.title}. ${r.text}`)],
        meta: roleMeta('system') };
      const right = { id: nextId('msg'), authorKind: 'none', author: null, timeUs: nowUs(), gen: 1,
        chunks: [textChunk('tool: send_message\ndescription: |\n  Write to another agent.\narguments:\n  text:\n    constraint: |\n      assert: const.true')],
        meta: roleMeta('tool') };
      // запрет — как rights.deny_text модуля ролей
      const deny = { id: nextId('msg'), authorKind: 'none', author: null, timeUs: nowUs(), gen: 1,
        chunks: [textChunk('tool: delete_file\ndeny: true\n')], meta: roleMeta('tool') };
      a.feed.unshift(right, deny, m); a.role = args.role; a.roleMsgs = [right, deny, m];
      pending.push(B.messageInserted(a.id, 0, msgRec(right)), B.messageInserted(a.id, 1, msgRec(deny)),
        B.messageInserted(a.id, 2, msgRec(m)));
      answer(`роль «${r.title}» назначена: ${a.id}`);
      resolve({ value: a.id });
      return;
    }
    answer('нет такого тула'); resolve({ error: 'no_tool' });
  }

  // сжатие (макет): все сообщения, кроме двух последних, — в одно «сжатое»
  function compressFeed(a) {
    if (!a || !acts.has(a.id) || a.feed.length < 4) return;
    const keep = a.feed.slice(-2), gone = a.feed.slice(0, -2);
    for (const m of gone) pending.push(B.messageRemoved(a.id, m.id));
    const sum = { id: nextId('msg'), authorKind: 'none', author: null, timeUs: nowUs(), gen: 1, chunks: [textChunk(`[сжато: ${gone.length} сообщений] ${words(12)}`)] };
    a.feed = [sum, ...keep];
    pending.push(B.messageInserted(a.id, 0, msgRec(sum)));
  }

  // --- мешок загрузок ---
  // id загрузки → { name, hint, size, got, parts, waiters }. Сообщение со ссылкой на незаконченную загрузку ждёт её
  // конца (waiters); выброшенная загрузка — вложение пропадает из ждущего сообщения.
  const UPLOAD_LIMIT = 20 * 1024 * 1024;

  function uploadStart(args) {
    const size = Number(args.size);
    if (!(size >= 0)) return { status: STATUS.REFUSED, reason: 'bad_upload' };
    if (size > UPLOAD_LIMIT) return { status: STATUS.REFUSED, reason: 'upload_too_large' };
    const id = `upload_${(++seq).toString(36)}_${Math.floor(rnd() * 1e9).toString(36)}`;
    bag.set(id, { name: String(args.name || 'file'), hint: args.hint || null, size, got: 0, parts: [], waiters: [] });
    return { status: STATUS.DONE, value: { upload: id } };
  }

  function uploadPart(args) {
    const u = bag.get(args.upload);
    if (!u) return { status: STATUS.REFUSED, reason: 'upload_missing' };
    const bytes = args.bytes instanceof Uint8Array ? args.bytes : new Uint8Array(0);
    if (args.offset !== u.got || u.got + bytes.length > u.size) return { status: STATUS.REFUSED, reason: 'upload_offset' };
    u.parts.push(bytes); u.got += bytes.length;
    if (u.got === u.size) for (const fn of u.waiters.splice(0)) fn(true);
    return { status: STATUS.DONE };
  }

  function uploadDiscard(id) {
    const u = bag.get(id);
    bag.delete(id);
    if (u) for (const fn of u.waiters.splice(0)) fn(false);
  }

  // Чанки намерения → чанки макета. Вложение — из мешка (загрузка уходит из мешка в сообщение). → { chunks, wait }:
  // wait — загрузки, которых надо дождаться; нет загрузки — { missing }.
  function takeChunks(list) {
    const out = [], wait = [];
    for (const c of Array.isArray(list) ? list : []) {
      if (!c) continue;
      if (c.kind === 'text' && typeof c.text === 'string' && c.text.trim()) out.push(textChunk(c.text));
      else if (c.kind === 'upload') {
        const u = bag.get(c.upload);
        if (!u) return { missing: true };
        const slot = { kind: 'bin', id: u.name, size: u.size, token: null, hint: u.hint, ext: (u.name.match(/\.([a-z0-9]{1,8})$/i) || [])[1] || null };
        out.push(slot);
        const fill = () => {
          const bytes = new Uint8Array(u.size);
          let at = 0; for (const p of u.parts) { bytes.set(p, at); at += p.length; }
          slot.token = `body_${(++seq).toString(36)}`;
          bodies.set(slot.token, bytes);
          bag.delete(c.upload);
        };
        if (u.got === u.size) fill(); else wait.push((done) => u.waiters.push((ok) => { if (ok) fill(); done(); }));
      }
    }
    return { chunks: out, wait };
  }

  // Сообщение готово, когда пришли все его загрузки; выброшенные по дороге — без них.
  function whenUploaded(wait, then) {
    if (!wait.length) { then(); return; }
    let left = wait.length;
    for (const w of wait) w(() => { if (--left === 0) then(); });
  }

  // Новый агент от GUI: в комнате GUI, задача — первое сообщение от GUI (мета «от куратора»); агент сразу отвечает.
  // Задача пустая и вложений нет — первое сообщение пишет модуль gui сам: шаблон [create_agent].empty_task рендером ядра
  // шаблон битый — отказ и оповещение оператору.
  function createAgent(args) {
    if (!gui || !acts.has(gui.id)) return { status: STATUS.REFUSED, reason: 'no_gui' };
    if (!hasProvider()) return { status: STATUS.REFUSED, reason: 'no_provider' };   // агенту нечем думать
    let task = typeof args.task === 'string' ? args.task.trim() : '';
    const att = takeChunks(args.chunks);
    if (att.missing) return { status: STATUS.REFUSED, reason: 'upload_missing' };
    if (att.wait.length) return { status: STATUS.REFUSED, reason: 'upload_unfinished' };   // плашка ждёт загрузки сама
    if (!task && !att.chunks.length) {
      if (!emptyAllowed()) return { status: STATUS.REFUSED, reason: 'task_required' };
      try { task = mockRender(settings.value('settings:gui', 'create_agent.empty_task') ?? '', { kernel_language: language }).trim(); } catch (e) {
        soon.push(() => pending.push(B.notification(nowUs(), 'WARNING', 'gui.empty_task_invalid', 'gui', String(e && e.message))));
        return { status: STATUS.REFUSED, reason: 'bad_empty_task', text: String(e && e.message) };
      }
      if (!task) return { status: STATUS.REFUSED, reason: 'empty_task' };
    }
    // тул create_agent лентой GUI-активности; итог команды — когда тул кончился (id агента — его ответ)
    return new Promise((resolve) => agentByTool(gui, [...(task ? [textChunk(task)] : []), ...att.chunks], {
      meta: [['global', 'gui.curator', 'gui', true]],
      born: (a) => { if (life) life.begin(a, 'top', 0); else startReply(a); },   // живой мир: агент берётся за задачу ходами
      done: (a) => resolve(a ? { status: STATUS.DONE, value: { activity: a.id } } : { status: STATUS.REFUSED, reason: 'activity_gone' }),
    }));
  }

  // Сообщение человека (через тул gui) в ленту активности: автор — GUI-активность, мета «от куратора» (имя меты —
  // ВРЕМЕННОЕ, решает бекенд; Р-3). Агент отвечает стримом через 0,5–2 с, тул — коротким итогом.
  function sendMessage(args) {
    const a = acts.get(args.activity);
    if (!a || a.kind === 'room') return { status: STATUS.REFUSED, reason: 'activity_gone' };
    if (!gui || !acts.has(gui.id)) return { status: STATUS.REFUSED, reason: 'no_gui' };
    const { chunks, wait, missing } = takeChunks(args.chunks);
    if (missing) return { status: STATUS.REFUSED, reason: 'upload_missing' };
    if (!chunks.length) return { status: STATUS.REFUSED, reason: 'empty_message' };
    whenUploaded(wait, () => soon.push(() => deliver(a, chunks)));
    return { status: STATUS.DONE };
  }
  // «Написать всем»: каждого перепроверить по правам GUI; вложения — одни на всех
  function messageAll(args) {
    if (!gui || !acts.has(gui.id)) return { status: STATUS.REFUSED, reason: 'no_gui' };
    const { chunks, wait, missing } = takeChunks(args.chunks);
    if (missing) return { status: STATUS.REFUSED, reason: 'upload_missing' };
    if (!chunks.length) return { status: STATUS.REFUSED, reason: 'empty_message' };
    const can = new Set(links.reach(gui.id) || []);
    const sent = [], refused = {};
    for (const id of Array.isArray(args.targets) ? args.targets : []) {
      if (!acts.has(id)) refused[id] = 'activity_gone';
      else if (!can.has(id)) refused[id] = 'no_right';
      else sent.push(id);
    }
    whenUploaded(wait, () => soon.push(() => { for (const id of sent) if (acts.has(id)) deliver(acts.get(id), chunks); }));
    return { status: STATUS.DONE, value: { sent, refused } };
  }
  // сообщение человека в ленту a (общее у send_message и message_all): модуль gui вызывает тул отправки лентой
  // GUI-активности — та же отправка, что у агентов (mock-links sendFrom): тул у GUI, кончается — узелок
  function deliver(a, chunks) {
    if (!acts.has(a.id) || !gui || !acts.has(gui.id)) return;
    links.sendFrom(gui, a, chunks.filter((c) => c.kind === 'text' || c.token), [['global', 'gui.curator', 'gui', true]]);
    const text = chunks.filter((c) => c.kind === 'text').map((c) => c.text).join(' ');
    if (a.ask) { answerAsk(a, text); return; }
    answer(a, text.slice(0, 40));
  }

  // --- вопрос человеку (тул ask_user модуля gui; стенд — кнопка консоли «спросить человека») ------------------------
  // Как у настоящего тула: вопрос — сообщение в своей ленте с метой gui.ask = { question, variants }; внимание к ноде —
  // мета gui.attention = { blink, icon } на самой активности (настоящий тул ставит её вызовом set_attention). Вид ноды —
  // view.js модуля gui; реестр видов — уведомлением tool_views, исходник — копия view.js, которую кладёт сборка стенда.
  const MOCK_TOOL_VIEWS = [{ id: 'gui.ask_user', module: 'gui', tools: ['ask_user'], title: { ru: 'Вопрос человеку', en: 'Question to the human' },
    wants_wheel: false, native: true, source_url: 'mock-views/gui.ask_user.js' }];
  // реестр видов — с каждым I-кадром (как hello у настоящего бекенда: I-кадр сбрасывает очередь уведомлений)
  const sendToolViews = () => notices.push({ kind: 'tool_views', value: { views: MOCK_TOOL_VIEWS } });
  // вкладки модулей — так же (образец «перемотка», mock-custom-tabs.js)
  const customTabs = createMockCustomTabs();
  const sendCustomTabs = () => notices.push({ kind: NOTICE.CUSTOM_TABS, value: { tabs: customTabs.registry() } });
  const ASK_SAMPLES = [
    ['Красить кнопку в синий или в зелёный?', ['Синий', 'Зелёный', 'Оставить как есть']],
    ['Можно удалить старые логи сборки (2,3 ГБ)?', ['Да', 'Нет']],
    ['Какой отчёт собрать к утру?', ['Краткий', 'Подробный', 'Оба']],
    ['Нашёл два варианта решения. Каким идти — быстрым или надёжным?', []],
  ];
  let askSeq = 0;
  function askUser() {
    const agents = [...acts.values()].filter((a) => a.kind === 'agent' && a !== gui && inZone(a) && canMother(a, 'tool'));
    if (!agents.length) return false;
    const agent = pick(agents);
    const [question, variants] = ASK_SAMPLES[askSeq++ % ASK_SAMPLES.length];
    const t = makeAct('tool', { emitter: agent.id, room: agent.room, toolName: 'ask_user' });
    t.lifeLeft = Infinity;
    t.meta.push(['semilocal', 'gui.attention', 'gui', B.dict({ blink: true, icon: 'question' })]);
    t.ask = { question, variants };
    created(t);
    slotFor(agent, t, `вызов ask_user: ${question}`);   // как у настоящего: вызов в ленте агента, под ним — слот ответа
    const lines = [question, ...(variants.length ? ['Варианты ответа:', ...variants.map((v, i) => `${i + 1}. ${v}`)] : [])];
    const m = addMessage(t, [textChunk(lines.join('\n'))]);
    m.meta = [['semilocal', 'gui.ask', 'gui', B.dict({ question, variants })]];
    t.ask.msg = m;
    pending.push(B.messageAdded(t.id, msgRec(m)));
    return true;
  }
  // Симулятор сам зовёт ask_user: первый вопрос — через ~15 с, дальше — раз в 40–60 с, пока нет неотвеченного.
  let askWaitMs = 15000;
  function autoAsk() {
    askWaitMs -= period;
    if (askWaitMs > 0) return;
    askWaitMs = 40000 + Math.floor(rnd() * 20000);
    for (const a of acts.values()) if (a.ask && !a.ask.answered) return;
    if (!askUser()) askWaitMs = 2000;                     // спросить некому (нет агента в зоне) — скоро ещё раз
  }
  function answerAsk(t, text) {
    setTimeout(() => soon.push(() => {
      if (!acts.has(t.id) || t.ask.answered) return;
      t.ask.answered = true;
      const m = t.ask.msg;
      m.meta = [['semilocal', 'gui.ask', 'gui', B.dict({ question: t.ask.question, variants: t.ask.variants, answer: text })]];
      m.gen++;
      pending.push(B.messageChanged(t.id, msgRec(m)));
      say(t, [textChunk(`Человек ответил: ${text}`)]);
      // тул кончается, ответ уходит агенту (пересылка — последнее сообщение ленты); answered — без общего «итога» по
      // сроку, иначе последним стал бы он, а не ответ человека
      t.lifeLeft = 4; t.answered = true;
    }), 400);
  }

  function answer(a, asked) {
    // агент получил сообщение: готовит запрос, отправляет, модель читает контекст — фазы видны в строке поля ввода
    if (a.kind === 'agent' && !a.reply && !hasOpenSlot(a)) {
      soon.push(() => { if (acts.has(a.id) && !a.reply) genPhase(a, 'preparing'); });
      setTimeout(() => soon.push(() => { if (acts.has(a.id) && !a.reply) genPhase(a, 'sending'); }), 250);
      setTimeout(() => soon.push(() => { if (acts.has(a.id) && !a.reply) genPhase(a, 'prefill'); }), 450);
    }
    setTimeout(() => soon.push(() => {
      if (!acts.has(a.id)) return;
      const phaseSet = a.kind === 'agent' && (a.meta || []).some((e) => e[1] === 'inference.phase' && e[3] !== 'receiving');
      const idle = () => { if (phaseSet && !a.reply) genPhase(a, null); };   // ответа не будет сейчас — фазы нет
      if (life && life.wake(a)) { idle(); return; }       // живой мир: простаивающий берётся за задачу, работающий учтёт
      if (a.kind === 'agent') {
        if (a.reply || hasOpenSlot(a)) { idle(); return; } // уже отвечает — допишет; ждёт тул — сообщение в очереди
        pending.push(B.messageAdded(a.id, msgRec(startReply(a))));
      } else {
        const r = addMessage(a, [textChunk(`принято: «${asked}» — ${words(5)}`)]);
        pending.push(B.messageAdded(a.id, msgRec(r)));
      }
    }), 500 + rnd() * 1500);
  }

  // --- кадры ---------------------------------------------------------------------------------------------------

  function frameI() {
    frameBodies = new Map();
    const records = [];
    for (const a of acts.values()) records.push(actRec(a));
    records.push(B.globalVar('kernel_pause', worldPaused));
    records.push(B.globalVar('kernel_language', language));   // язык ядра (kernel/language.py)
    records.push(B.moduleState('gui', 'i', guiState()));
    records.push(B.moduleState('files', 'i', fsValue(fs.stateI())));
    records.push(customTabs.recordI());
    pending = [];
    return assemble('I', records);
  }

  // I-кадр мира «в запись» модуля-образца перемотки: без следов в живом потоке (номер кадра, очередь записей, тела
  // кадра — как были)
  function recordFrame() {
    const keep = { number, pending, frameBodies };
    try { return frameI(); } finally { number = keep.number; pending = keep.pending; frameBodies = keep.frameBodies; }
  }

  function assemble(kind, records) {
    number++;
    const header = B.header({ kind, number, base: kind === 'I' ? null : number - 1, timeUs: nowUs(), bodiesPolicy: 'skip' });
    const bodyRecs = [];
    for (const [token, n] of frameBodies) bodyRecs.push(B.bodyDeferred(n, token, bodies.get(token).length));
    return encodeBlock([header, ...bodyRecs, ...records]);
  }

  function emit(bytes, kind) {
    stats.frames++;
    stats.bytes += bytes.length;
    stats.lastFrameBytes = bytes.length;
    if (kind === 'I') stats.iFrames++;
    if (bytes.length === 4) stats.degenerate++;
    onFrame(bytes);
  }

  function tick() {
    if (!onFrame) return;
    if (!opts.manual) timer = setTimeout(tick, period);
    if (paused) return;
    if (wantI) { wantI = false; emit(frameI(), 'I'); notices.length = 0; links.snapshot(); sendLook(); sendToolViews(); sendCustomTabs(); emptySent = null; emptyDirty = true; syncEmptyCap(); flushNotices(); return; }
    // Номера тел раздаются в момент сборки записи чанка — поэтому счёт тел кадра открывается до шага мира.
    frameBodies = new Map();
    if (!opts.manual) autoAsk();
    step();
    fs.step();
    const fsP = fs.stateP();
    if (fsP) pending.push(B.moduleState('files', 'p', fsValue(fsP)));
    const tabP = customTabs.step();
    if (tabP) pending.push(tabP);
    const records = pending;
    pending = [];
    // пустой P — как у ядра: номер кадра сдвигается и на нём (база следующего P — его номер)
    if (records.length === 0) { number++; emit(encodeBlock([]), 'P'); flushNotices(); return; }
    stats.records += records.length;
    emit(assemble('P', records), 'P');
    flushNotices();
    // «запись» модуля-образца перемотки: I-кадр мира на позиции (после кадра такта — номера тел у него свои)
    if (customTabs.wantsFrame()) customTabs.keepFrame(recordFrame());
  }

  // --- начальный мир -------------------------------------------------------------------------------------------

  function seedPopulation(mothers, goal) {
    let seededAgents = mothers.length - (mothers.includes(gui) ? 1 : 0);
    while (goal === null ? acts.size < sc.initial : seededAgents < goal) {
      // в начальном мире тул занят примерно у трети агентов (остальные свободны: пишут, ждут, отвечают)
      let kind0 = rnd() < 0.65 ? 'agent' : 'tool';
      let parent = pickMother(mothers, kind0);
      if (!parent && kind0 === 'tool') { kind0 = 'agent'; parent = pickMother(mothers, kind0); }   // тулы у всех заняты — субагент
      if (!parent) break;                                         // все упёрлись в границы семьи
      const kind = parent === gui ? 'agent' : kind0;
      if (kind === 'agent') agentByTool(parent, [textChunk(`Задача: ${words(8)}`)], {
        seed: true, born: (a) => { mothers.push(a); seededAgents++; },
      });
      else {
        const tool = makeAct('tool', { emitter: parent.id, room: parent.room, toolName: pick(['read', 'write', 'search']) });
        // У затравленных тулов разный возраст. Их окончания распределены по времени вместе с населением.
        if (agentsPerRoom > 0) tool.lifeLeft *= rnd() * initialAgents / Math.max(1, sc.initial);
      }
    }
    return seededAgents;
  }

  function seedRoomTree() {
    const [, operator] = newRoom(null, null, true);
    const count = Math.ceil(initialAgents / agentsPerRoom);
    const size = Math.floor(initialAgents / count), extra = initialAgents % count;
    const families = [[operator]];
    let seededRooms = 0, previousRoot = null;
    // Сначала заселяем комнату, затем её агенты открывают небольшую группу дочерних комнат.
    // Обход по уровням держит дерево неглубоким, а pickMother учитывает уже занятые места в семье.
    for (let parent = 0; parent < families.length && seededRooms < count; parent++) {
      const roots = [];
      while (roots.length < distribution.roomsPerBranch && seededRooms + roots.length < count) {
        const emitter = pickMother(families[parent], 'room');
        if (!emitter) break;
        roots.push(newRoom(emitter.room, emitter.id)[1]);
      }
      for (let i = 0; i < roots.length; i++) {
        const root = roots[i];
        if (seededRooms >= distribution.linkedRooms) {
          const peer = roots.length > 1 ? roots[(i + 1) % roots.length] : previousRoot;
          roomPeers.set(root.room, peer.id);
        }
        const family = [root];
        const goal = size + (seededRooms < extra ? 1 : 0);
        if (seedPopulation(family, goal) !== goal) throw new Error('Could not seed the requested room population');
        families.push(family);
        previousRoot = root;
        seededRooms++;
      }
    }
    if (seededRooms !== count) throw new Error('Could not place all rooms within family limits');

    // Население растёт вширь. Общий темп ответов и уходов берём из малого сценария.
    const rateScale = Math.min(1, Math.max(1, sc.initial) / initialAgents);
    sc.replyStartRate *= rateScale;
    sc.agentDeathRate *= rateScale;
    sc.roomDeathRate *= Math.min(1, sc.initialRooms / count);
  }

  function seedWorld() {
    if (agentsPerRoom > 0) {
      seedRoomTree();
    } else {
      const rooms = [];
      for (let i = 0; i < sc.initialRooms; i++) {
        // Остальные комнаты вложены под GUI, чтобы их агенты оставались в зоне оператора.
        const outer = i > 0 ? pick(rooms) : null;
        const [room] = newRoom(outer ? outer.id : null, outer ? outer.rootId : null, i === 0);
        rooms.push(room);
      }
      seedPopulation(parents(), initialAgents);
    }
    for (const a of acts.values()) {
      if (a.kind === 'room') continue;
      const n = Math.floor(initialMessages * (0.5 + rnd()));
      for (let i = 0; i < n; i++) {
        const chunks = [textChunk(words(5 + Math.floor(rnd() * 30)))];
        if (rnd() < sc.attachRate / 4) chunks.push(attachment());
        const own = rnd() < 0.5;
        if (own && a.kind === 'agent' && rnd() < 0.3) chunks.unshift(thinkChunk(words(10 + Math.floor(rnd() * 40))));
        addMessage(a, chunks, own ? 'activity' : 'none');
      }
    }
    links.seed();                         // пара ожиданий — тулы у ждущих (слоты — ниже, как у всех тулов)
    // тулы начального мира ещё работают: у вызвавших — вызов и пустой слот ответа (автор слота — тул)
    for (const t of acts.values()) {
      if (t.kind !== 'tool' || !t.emitter || t === gui) continue;
      const parent = acts.get(t.emitter);
      if (!parent || parent.kind !== 'agent') continue;
      addMessage(parent, [textChunk(`вызов ${t.toolName}: ${words(4)}`)]);
      const m = addMessage(parent, [], 'activity');
      m.author = t.id; m.slot = true; m.meta = [['semilocal', 'answer', 'recognizer', true], ['semilocal', 'recognizer.tool', 'recognizer', t.toolName || '']];
    }
  }

  return {
    async start(cb, noticeCb) {
      onFrame = cb;
      onNotice = noticeCb || null;
      for (let i = 0; i < 4; i++) {
        const png = await makePng(32 + i * 16, 24 + i * 8, i);
        if (onFrame !== cb) return;                       // источник сменился, пока готовили вложения
        pngs.push(png);
      }
      seedWorld();
      if (initialAgents !== null) {
        // Рождения задаются на весь мир, смерти и начало ответа — на одну активность.
        const scale = acts.size / Math.max(1, sc.initial);
        if (agentsPerRoom === 0) sc.birthsPerTick *= scale;
        sc.maxActs = Math.ceil(sc.maxActs * scale);
      }
      tick();
    },
    stop() { clearTimeout(timer); timer = null; onFrame = null; onNotice = null; },
    pump() { tick(); },                         // ручной такт (opts.manual: тесты, перемотка)
    // Для сверки в тестах: мир макета как есть.
    debugWorld: () => acts,
    debugLinks: () => links,
    debugFs: () => fs,
    // Отладка стенда: «правка файла снаружи» (агент поменял открытый файл)
    debug(op, args) {
      if (op === 'fs_touch') return settings.has(args && args.id) ? settings.debugTouch(args.id) : fs.debugTouch(args && args.id);
      if (op === 'ask_user') return askUser();
      // сообщение агента с заданным текстом (сверка отрисовки: { id, text, receiving })
      if (op === 'say' && args && acts.has(args.id)) {
        const a = acts.get(args.id), m = addMessage(a, [textChunk(String(args.text || ''))]);
        if (args.receiving != null) m.meta = RECEIVING(!!args.receiving);
        a.debugMsg = m;                                  // его дописывает 'extend'
        pending.push(B.messageAdded(a.id, msgRec(m)));
        return m.id;
      }
      // дописать хвост сообщения, заведённого 'say', как стрим ядра ({ id, text }); end — сообщение дописано
      if (op === 'extend' && args && acts.has(args.id)) {
        const a = acts.get(args.id), m = a.debugMsg && a.feed.includes(a.debugMsg) ? a.debugMsg : null, last = m && m.chunks.at(-1);
        if (!last) return false;
        if (args.text) { last.text += args.text; pending.push(B.messageTextExtended(a.id, m.id, m.chunks.length - 1, last.id, args.text)); }
        if (args.end) { m.meta = RECEIVING(false); m.gen++; pending.push(B.messageChanged(a.id, msgRec(m))); }
        return true;
      }
      return false;
    },
    debugLife: () => (life ? life.debug() : null),
    pause(on) { paused = on; },
    requestI() { wantI = true; },
    async fetchBody(token) {
      const b = bodies.get(token);
      if (!b) throw new Error(`тело ${token} неизвестно`);
      await new Promise((r) => setTimeout(r, 30 + rnd() * 120));    // как будто сеть
      return b.slice();
    },
    command,                                    // байты команды 078 → Promise<байты ответа 078>
    stats: () => ({ ...stats, activities: acts.size, scenario, initialAgents,
      streaming, language, languageNext: KERNEL.language }),
  };
}
