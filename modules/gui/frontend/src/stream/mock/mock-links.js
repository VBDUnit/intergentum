// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* МАКЕТ СВЯЗЕЙ — то, что в живой системе делает модуль gui поверх ядра, распознавателя, ролей и графов.
   Макет потока (mock-source.js) зовёт сюда; наружу — уведомления (NOTICE) и ответы
   на команды. Фронтенд ничего этого не знает: он видит только уведомления и ответы.

   - Права «кому может писать»: у каждого агента — тул send_message (своя комната) и межкомнатный
     interroom_send_message, каждый — «кому угодно» или список адресатов. У GUI — «кому угодно» (С-4).
     Раздаются при рождении агента — редко (DENSITY), чтобы граф не зарастал линиями: агент — своему эмиттеру, эмиттер —
     агенту, корневая комнаты — эмиттеру комнаты через стену (межкомнатный), совсем редко — сосед. «Кому угодно» на
     стенде — только у GUI (агентам — в тестах, ctx.anyShare). Права поменялись — уведомление GRANTS_CHANGED.
   - Импульс: агент шлёт сообщение адресату — тул send_message у отправителя (короткая инструментальная активность),
     сообщение в ленте адресата, уведомление PULSE (в живой системе — модуль gui по событию ядра о новой
     инструментальной активности и смыслу тула от его владельца, К-8).
   - Ожидание: тул wait_agent у ждущего с целью; конец — тул исчез (таймаут или цель исчезла) → WAIT on/off.
   - Человек натянул стрелку (2.6, 2.7): link_add (direction) → имитация graph_add_edge (тул у GUI, строка-
     право через модуль ролей — сообщение-право у отправителя в начале ленты: вставляется или правится) → сообщения
     обоим агентам от GUI (send_message у GUI) → GRANTS_CHANGED. Права, розданные при рождении, сообщений не имеют (упрощение).
   - Стёрка (7): link_remove → имитация graph_remove_edge: снимается то, что есть на самом деле — направление по списку
     или «кому угодно» (тогда — исключением except); сообщение-право правится или убирается; обоим — «больше не можешь
     общаться» → GRANTS_CHANGED. cancel_wait — тул ожидания прерывается. */

import { NOTICE, STATUS } from '../command/schema.js';

// Тексты бекенда (модуль gui) на языке ядра. Активность называется по виду — агент или тул (владелец, 13.10.2026: права на
// тулы общения бывают у любых активностей). Места: {to}, {from}, {other} — оборот «вид + id», {to:dat} — в падеже
// (nom | dat | ins | gen); {tool}, {list} — как есть. one / two — текст описания связи по умолчанию: его места
// ({to:dat}, {from}, {a}, {b}) заполняет фронтенд по той же договорённости (links/names.js).
const RU = {
  one: 'Пиши {to:dat}, когда это нужно для дела.',
  two: 'Общайтесь друг с другом, когда это нужно для дела.',
  canWrite: 'Теперь ты можешь писать {to:dat} с помощью тула {tool}.',
  canBeWritten: 'Теперь {from} может тебе писать.',
  dialog: 'Теперь вы с {other:ins} можете общаться: пиши ему с помощью тула {tool}.',
  // право на тул — сообщение в начале ленты (канон: имя тула, описание для модели, ограничения аргументов деревом утверждений)
  right: 'Право на тул {tool}: отправить сообщение агенту или тулу.\nОграничение аргумента «кому»: одно из [{list}].',
  noMoreWrite: 'Ты больше не можешь писать {to:dat}.',
  noMoreWritten: '{From} больше не может писать тебе.',
  noMoreDialog: 'Ты больше не можешь общаться с {other:ins}.',
  cancel: 'Отмена ожидания.',
  cancelled: 'Ожидание прервано пользователем.',
};
const EN = {
  one: 'Write to {to} when the work needs it.',
  two: 'Talk to each other when the work needs it.',
  canWrite: 'You can now write to {to} using the {tool} tool.',
  canBeWritten: '{From} can now write to you.',
  dialog: 'You and {other} can now talk to each other: write to them using the {tool} tool.',
  right: 'Right to the {tool} tool: send a message to an agent or a tool.\nRestriction on the "to" argument: one of [{list}].',
  noMoreWrite: 'You can no longer write to {to}.',
  noMoreWritten: '{From} can no longer write to you.',
  noMoreDialog: 'You can no longer talk to {other}.',
  cancel: 'Cancel the wait.',
  cancelled: 'The wait was cancelled by the user.',
};
const FORMS = {
  ru: { agent: { nom: 'агент', dat: 'агенту', ins: 'агентом', gen: 'агента' }, tool: { nom: 'тул', dat: 'тулу', ins: 'тулом', gen: 'тула' } },
  en: { agent: { nom: 'agent', dat: 'agent', ins: 'agent', gen: 'agent' }, tool: { nom: 'tool', dat: 'tool', ins: 'tool', gen: 'tool' } },
};
// Плотность прав макета (владелец, 12.10.2026: стрелок в 5 раз меньше) — доля от прежних вероятностей раздачи
const DENSITY = 0.2;
// Значение места — строка (как есть) или активность (оборот «вид + id» в падеже). {From} с заглавной — то же с заглавной.
let FORMS_NOW = FORMS.ru;
const fill = (s, p) => s.replace(/\{(\w+)(?::(nom|dat|ins|gen))?\}/g, (m, k, cas) => {
  const key = k[0].toLowerCase() + k.slice(1), v = p[key];
  if (v == null) return m;
  if (typeof v !== 'object') return String(v);
  const f = (FORMS_NOW[v.kind === 'tool' ? 'tool' : 'agent'] || FORMS_NOW.agent)[cas || 'nom'];
  const out = f + ' ' + v.id;
  return k[0] === k[0].toUpperCase() ? out[0].toUpperCase() + out.slice(1) : out;
});

export function createMockLinks(ctx) {
  // ctx: acts, gui(), rnd, pick, makeAct, created, kill, addMessage, msgRec, textChunk, words, push(rec), B, notice(kind, value),
  //      language(), soon(fn), drawLinks, eraseLinks, cancelWaits (bool — права GUI-активности на graph_add_edge,
  //      graph_remove_edge, cancel_wait), removeMessage(activity, message), insertMessage(activity, chunks, authorKind) →
  //      сообщение (в начало ленты), changeMessage(activity, message, chunks), anyShare (доля агентов «кому угодно»),
  //      canTool(agent) — может ли агент сейчас позвать ещё тул (не больше 3 одновременно; mock-source.js, семья),
  //      linkTargets (с кем GUI может применять эти тулы: не задано — с кем угодно, как по умолчанию у тула gui;
  //      число 0…1 — только с такой долей активностей, для проверки ограничения)
  // id агента → { any, send: Set, cross: Set, crossAny, except: Set } — «кому угодно, кроме except» (стёрка связи с агентом,
  // который пишет кому угодно: право сужается исключением — в каноне это ещё одно утверждение в дереве ограничений)
  const rights = new Map();
  const waits = new Map();          // id тула ожидания → { from, target }
  let seeding = true;
  const L = () => { const en = ctx.language() === 'en'; FORMS_NOW = en ? FORMS.en : FORMS.ru; return en ? EN : RU; };

  const rightsOf = (id) => {
    let r = rights.get(id);
    if (!r) rights.set(id, (r = { any: false, send: new Set(), cross: new Set(), crossAny: false, except: new Set() }));
    return r;
  };
  const alive = (id) => ctx.acts.has(id);
  const isAgent = (a) => a && a.kind === 'agent';
  const sameRoom = (x, y) => x.room === y.room;
  const changed = (id) => { if (!seeding) ctx.notice(NOTICE.GRANTS_CHANGED, { activity: id }); };
  function grant(x, y) {   // x сможет писать y (по комнатам — нужный тул)
    const r = rightsOf(x.id);
    (sameRoom(x, y) ? r.send : r.cross).add(y.id);
    r.except.delete(y.id);
  }
  function can(x, y) {
    const r = rights.get(x.id);
    if (!r) return false;
    if (r.send.has(y.id) || r.cross.has(y.id) && !sameRoom(x, y)) return true;
    return (sameRoom(x, y) ? r.any : r.crossAny) && !r.except.has(y.id);
  }
  const toolFor = (x, y) => (sameRoom(x, y) ? 'send_message' : 'interroom_send_message');
  // Право на тул отправки — сообщение в начале ленты отправителя (канон: права — сообщения). Модуль ролей вставляет его
  // или правит; список адресатов опустел — сообщение убирается.
  const rightMsgs = new Map();      // `${id}|${tool}` → сообщение
  function syncRight(s, tool) {
    const key = s.id + '|' + tool, r = rights.get(s.id);
    const list = r ? [...(tool === 'send_message' ? r.send : r.cross)].filter(alive) : [];
    let m = rightMsgs.get(key);
    if (m && !s.feed.includes(m)) { m = null; rightMsgs.delete(key); }
    if (!list.length) { if (m) { ctx.removeMessage(s, m); rightMsgs.delete(key); } return; }
    const chunks = [ctx.textChunk(fill(L().right, { tool, list: list.join(', ') }))];
    if (m) ctx.changeMessage(s, m, chunks);
    else rightMsgs.set(key, ctx.insertMessage(s, chunks, 'none'));
  }

  // рождение активности (makeAct): права агенту и его создателю (звал тул create_agent; a.fam — родитель в семье макета)
  function onAct(a) {
    if (a.kind === 'tool' && a.toolName === 'launch_gui') { const r = rightsOf(a.id); r.any = true; r.crossAny = true; return; }
    if (!isAgent(a)) return;
    const r = rightsOf(a.id);
    // «кому угодно» на стенде — только у GUI (владелец, 13.10.2026); агентам — только в тестах (anyShare)
    if (ctx.rnd() < (ctx.anyShare || 0)) r.any = true;
    const e = ctx.acts.get(a.fam || a.emitter);
    const cross = ctx.crossRoomPeer?.(a);
    if (isAgent(e)) {
      const peer = cross || e;
      if (ctx.rnd() < DENSITY) grant(a, peer);
      if (ctx.rnd() < 0.6 * DENSITY) { grant(peer, a); changed(peer.id); }
    }
    const room = ctx.acts.get(a.room);
    if (room && room.rootId === a.id) {
      const re = ctx.acts.get(room.emitter);
      if (isAgent(re) && ctx.rnd() < DENSITY) { grant(a, re); if (ctx.rnd() < 0.5) { grant(re, a); changed(re.id); } }
    }
    if (ctx.rnd() < 0.25 * DENSITY) {
      let p = cross;
      if (!p) {
        const peers = [...ctx.acts.values()].filter((x) => isAgent(x) && x !== a && x !== e && x.room === a.room);
        if (peers.length) p = ctx.pick(peers);
      }
      if (p) { grant(p, a); changed(p.id); }
    }
  }

  // смерть активности (kill макета): ожидание кончилось; ждущие этой цели — их тулы завершаются
  function onKill(a) {
    rights.delete(a.id);
    const w = waits.get(a.id);
    if (w) { waits.delete(a.id); ctx.notice(NOTICE.WAIT, { tool: a.id, from: w.from, target: w.target, on: false }); }
    // цель ушла — тулы её ожидания отвечают и кончаются: ответ — её последнее сообщение (return_result) или «завершилась»
    for (const [tool, x] of waits) if (x.target === a.id) {
      const t = ctx.acts.get(tool);
      if (!t) continue;
      const chunks = waitAnswer(x, a);
      ctx.soon(() => { if (ctx.acts.has(t.id)) { ctx.say(t, chunks); ctx.kill(t); } });
    }
  }
  // Ответ тула ожидания (канон К-О1 владельца): return_result — прислать последнее сообщение цели; но если цель — потомок
  // ждущего и между ними только умершие (тул create_agent и т. п.), её последнее сообщение и так придёт к ждущему
  // пересылкой по мёртвой цепочке — тул его не дублирует.
  function waitAnswer(w, target) {
    const ids = target.lineage.map((c) => c[1]);
    const k = ids.lastIndexOf(w.from);
    const ownChain = k >= 0 && ids.slice(k + 1).every((id) => !ctx.acts.has(id));
    if (!w.returnResult || ownChain) return [ctx.textChunk(`${target.id} завершился`)];
    for (let i = target.feed.length - 1; i >= 0; i--) if (target.feed[i].chunks.length) return target.feed[i].chunks.map((c) => ({ ...c }));
    return [ctx.textChunk(`${target.id} завершился (в ленте нет сообщений)`)];
  }

  // --- такт мира: изредка кто-то пишет, кто-то начинает ждать ---
  // Единственная отправка сообщения в макете: x вызывает тул отправки (своя комната / межкомнатный) — короткая
  // активность у x, первое сообщение — аргументы (пишет ядро), сообщение — в ленту y; тул кончается → узелок у x.
  // content — текст или чанки (сообщение человека с вложениями — через GUI). → сообщение в ленте y.
  function sendFrom(x, y, content, meta) {
    const tool = ctx.makeAct('tool', { emitter: x.id, room: x.room, toolName: toolFor(x, y) });
    tool.lifeLeft = 3;
    tool.quiet = !isAgent(x);                 // тулы у GUI — служебные; у агента — вызов, слот и ответ «доставлено»
    ctx.addMessage(tool, [ctx.textChunk(`target_activity_id: ${y.id}`)], 'none');
    ctx.created(tool);
    if (!tool.quiet) { ctx.slotFor(x, tool, `вызов ${tool.toolName}: ${y.id}`); ctx.say(tool, [ctx.textChunk(`доставлено ${y.id}`)]); tool.answered = true; }
    const chunks = typeof content === 'string' ? [ctx.textChunk(content)] : content.map((c) => ({ ...c }));   // чанки — свои у каждой ленты
    const m = ctx.addMessage(y, chunks);
    m.author = x.id; m.authorKind = 'activity';
    if (meta) m.meta = meta;
    ctx.push(ctx.B.messageAdded(y.id, ctx.msgRec(m)));
    ctx.notice(NOTICE.PULSE, { from: x.id, to: y.id, tool: tool.toolName });
    return m;
  }

  // Вызов тула связей лентой GUI: короткая активность у GUI, первое сообщение — аргументы (его пишет ядро, YAML)
  function graphTool(name, x, y, direction, description = null) {
    const g = ctx.gui();
    // тулы связей парами (письмо сессии графов 02.11): ноды разных комнат — `_interroom`, флага в аргументах нет
    const tool = ctx.makeAct('tool', { emitter: g.id, room: g.room, toolName: x.room !== y.room ? name + '_interroom' : name });
    tool.lifeLeft = 4; tool.quiet = true;
    const args = [`from_activity_id: ${x.id}`, `to_activity_id: ${y.id}`, `direction: ${direction}`];
    if (description !== null) args.push(`description: ${JSON.stringify(description)}`);
    ctx.addMessage(tool, [ctx.textChunk(args.join('\n'))], 'none');
    ctx.created(tool);
    return tool;
  }

  // x ждёт y (тул wait_agent у x). returnResult — аргумент return_result (умолчание — да); по сроку — «время вышло»
  function startWait(x, y, returnResult = true) {
    const t = ctx.makeAct('tool', { emitter: x.id, room: x.room, toolName: 'wait_agent' });
    t.lifeLeft = 60 + ctx.rnd() * 240;
    waits.set(t.id, { from: x.id, target: y.id, returnResult });
    return t;
  }

  // x начинает ждать y: вызов wait_agent, слот в ленте x. life — срок в тактах (умолчание — как у случайных ожиданий)
  function waitFor(x, y, { life = null, returnResult = true } = {}) {
    const t = startWait(x, y, returnResult);
    if (life != null) t.lifeLeft = life;
    ctx.addMessage(t, [ctx.textChunk(`target_activity_id: ${y.id}${returnResult ? '' : '\nreturn_result: false'}`)], 'none');
    ctx.created(t);
    ctx.slotFor(x, t, `вызов wait_agent: ${y.id}${returnResult ? '' : ' (без ответа)'}`);
    ctx.notice(NOTICE.WAIT, { tool: t.id, from: x.id, target: y.id, on: true });
    return t;
  }

  function step(sc) {
    const agents = [...ctx.acts.values()].filter(isAgent);
    if (agents.length < 2) return;
    if (ctx.rnd() < (sc.pulseRate ?? 0.05)) {
      const x = ctx.pick(agents), r = rights.get(x.id);
      if (r && ctx.canTool(x)) {
        let to = [...r.send, ...r.cross].filter(alive).map((id) => ctx.acts.get(id));
        if (r.any || r.crossAny) to = to.concat(agents.filter((y) => y !== x && can(x, y)));
        if (to.length) sendFrom(x, ctx.pick(to), ctx.words(6));
      }
    }
    if (ctx.rnd() < (sc.waitRate ?? 0.012) && waits.size < 6) {
      const x = ctx.pick(agents);
      const near = agents.filter((y) => y !== x && y.room === x.room);
      const y = near.length ? ctx.pick(near) : null;
      if (y && ctx.canTool(x)) waitFor(x, y);
    }
  }

  // начальный мир: пара ожиданий (тулы — в I-кадре)
  function seed() {
    // пара ожиданий в начальном мире: ждут те, у кого есть свободный тул и сосед по комнате (не наугад — чтобы ожидания
    // были при любом раскладе случайных чисел)
    const agents = [...ctx.acts.values()].filter(isAgent);
    const can = agents.filter((x) => ctx.canTool(x) && agents.some((y) => y !== x && y.room === x.room));
    for (let k = 0; k < 2 && can.length; k++) {
      const x = can.splice(Math.floor(ctx.rnd() * can.length), 1)[0];
      startWait(x, ctx.pick(agents.filter((y) => y !== x && y.room === x.room)));
    }
    seeding = false;
  }

  // после I-кадра: всё, что фронтенду нужно знать сразу (подключение, переподключение)
  function snapshot() {
    ctx.notice(NOTICE.CAPS, { draw_links: ctx.drawLinks !== false, erase_links: ctx.eraseLinks !== false,
      // текст описания по умолчанию — на всех обязательных языках: его автор — человек, и показывается он на языке
      // интерфейса (владелец, 13.10.2026: переключил интерфейс на английский — а подсказка русская)
      cancel_waits: ctx.cancelWaits !== false, note_one: { ru: RU.one, en: EN.one }, note_two: { ru: RU.two, en: EN.two } });
    ctx.notice(NOTICE.WAITS, { list: [...waits].map(([tool, w]) => ({ tool, from: w.from, target: w.target })) });
  }

  // --- команды ---
  function messageTargets(args) {
    const out = {};
    for (const id of Array.isArray(args.activities) ? args.activities : []) {
      const r = rights.get(id);
      if (!r || !alive(id)) continue;
      out[id] = { any: r.any, targets: [...r.send].filter(alive), cross_any: r.crossAny, cross: [...r.cross].filter(alive), except: [...r.except].filter(alive) };
    }
    return { status: STATUS.DONE, value: { rights: out } };
  }

  // Человек натянул стрелку: X → Y (dialog — и Y → X). Бекенд сам смотрит, чего не хватает (2.7, случаи 1–7).
  // link_add { from, to, direction: forward (умолчание) | backward | both, note } — как graph_add_edge
  function linkAdd(args) {
    if (ctx.drawLinks === false) return { status: STATUS.REFUSED, reason: 'no_right' };
    const dir = args.direction ?? 'forward';
    if (dir !== 'forward' && dir !== 'backward' && dir !== 'both') return { status: STATUS.REFUSED, reason: 'bad_direction' };
    const dialog = dir === 'both';
    const g = ctx.gui();
    const [x, y] = (dir === 'backward' ? [args.to, args.from] : [args.from, args.to]).map((id) => ctx.acts.get(id));
    if (!g || !alive(g.id)) return { status: STATUS.REFUSED, reason: 'no_gui' };
    if (!isAgent(x) || !isAgent(y)) return { status: STATUS.REFUSED, reason: 'activity_gone' };
    if (x === y) return { status: STATUS.REFUSED, reason: 'bad_pair' };
    const had = { xy: can(x, y), yx: can(y, x) };
    const add = { xy: !had.xy, yx: dialog && !had.yx };
    if (!add.xy && !add.yx) return { status: STATUS.DONE, value: { added: [] } };   // случай 6
    const note = typeof args.note === 'string' ? args.note.trim() : '';
    ctx.soon(() => {
      if (!alive(x.id) || !alive(y.id)) return;
      const l = L();
      // ОДИН вызов graph_add_edge у GUI (канон: link_add → один вызов с direction) — только недостающие направления;
      // модуль ролей расширяет право отправителя каждого направления — сообщение-право в начале его ленты (вставить или
      // поправить). Текст человека — не здесь, а в сообщении ниже (2.7).
      const dir = add.xy && add.yx ? 'both' : add.xy ? 'forward' : 'backward';
      // описание — обязательный аргумент: текст человека или умолчание бекенда на языке системы
      graphTool('graph_add_edge', x, y, dir, note || (dir === 'both' ? l.two : fill(l.one, { to: dir === 'forward' ? y : x })));
      const edge = (s, t) => { grant(s, t); syncRight(s, toolFor(s, t)); };
      if (add.xy) edge(x, y);
      if (add.yx) edge(y, x);
      const now = { xy: had.xy || add.xy, yx: had.yx || add.yx };
      const both = now.xy && now.yx;
      // Сообщения (владелец, 12.10.2026): сначала конкретика, потом текст человека.
      // Стала двусторонней (с нуля или расширением) — обоим «теперь вы можете общаться» и текст человека.
      // Односторонняя — текст человека только тому, кто получил право писать; получателю — одна конкретика.
      const say = (to, text, withNote) => sendFrom(g, to, text + (withNote && note ? '\n\n' + note : ''), [['global', 'gui.curator', 'gui', true]]);
      if (both) {
        say(x, fill(l.dialog, { other: y, tool: toolFor(x, y) }), true);
        say(y, fill(l.dialog, { other: x, tool: toolFor(y, x) }), true);
      } else {
        const [s, t] = add.xy ? [x, y] : [y, x];                                 // односторонняя s → t
        say(s, fill(l.canWrite, { to: t, tool: toolFor(s, t) }), true);
        say(t, fill(l.canBeWritten, { from: s }), false);
      }
      if (add.xy) changed(x.id);
      if (add.yx) changed(y.id);
    });
    const added = [];
    if (add.xy) added.push(`${x.id}>${y.id}`);
    if (add.yx) added.push(`${y.id}>${x.id}`);
    return { status: STATUS.DONE, value: { added } };
  }

  // Стёрка: связь X–Y целиком, оба направления (С-22, С-23).
  function linkRemove(args) {
    if (ctx.eraseLinks === false) return { status: STATUS.REFUSED, reason: 'no_right' };
    const g = ctx.gui();
    const x = ctx.acts.get(args.from), y = ctx.acts.get(args.to);
    if (!g || !alive(g.id)) return { status: STATUS.REFUSED, reason: 'no_gui' };
    if (!isAgent(x) || !isAgent(y)) return { status: STATUS.REFUSED, reason: 'activity_gone' };
    // стираем то, что есть на самом деле — и по спискам, и «кому угодно» (тогда — исключением)
    const del = { xy: can(x, y), yx: can(y, x) };
    if (!del.xy && !del.yx) return { status: STATUS.DONE, value: { removed: [] } };
    ctx.soon(() => {
      if (!alive(x.id) || !alive(y.id)) return;
      const l = L();
      // ОДИН вызов graph_remove_edge у GUI с direction = both (канон: link_remove — связь целиком); модуль ролей сужает
      // право каждого направления — сообщение-право правится или уходит
      graphTool('graph_remove_edge', x, y, 'both');
      const unedge = (s, t) => {
        const r = rights.get(s.id);
        if (r) { r.send.delete(t.id); r.cross.delete(t.id); if (can(s, t)) r.except.add(t.id); }
        syncRight(s, toolFor(s, t));
      };
      if (del.xy) unedge(x, y);
      if (del.yx) unedge(y, x);
      const say = (to, text) => sendFrom(g, to, text, [['global', 'gui.curator', 'gui', true]]);
      if (del.xy && del.yx) {
        say(x, fill(l.noMoreDialog, { other: y }));
        say(y, fill(l.noMoreDialog, { other: x }));
      } else {
        const [s, t] = del.xy ? [x, y] : [y, x];
        say(s, fill(l.noMoreWrite, { to: t }));
        say(t, fill(l.noMoreWritten, { from: s }));
      }
      if (del.xy) changed(x.id);
      if (del.yx) changed(y.id);
    });
    const removed = [];
    if (del.xy) removed.push(`${x.id}>${y.id}`);
    if (del.yx) removed.push(`${y.id}>${x.id}`);
    return { status: STATUS.DONE, value: { removed } };
  }

  // Прервать ожидание (С-24): тул cancel_wait у GUI кладёт в ленту тула ожидания «отмена» со своей меткой; тул ожидания
  // прерывается — пишет итог и завершается (активность исчезает → WAIT off из onKill).
  function waitCancel(args) {
    if (ctx.cancelWaits === false) return { status: STATUS.REFUSED, reason: 'no_right' };
    const g = ctx.gui();
    const w = ctx.acts.get(args.tool);
    if (!g || !alive(g.id)) return { status: STATUS.REFUSED, reason: 'no_gui' };
    if (!w || !waits.has(w.id)) return { status: STATUS.REFUSED, reason: 'not_waiting' };
    ctx.soon(() => {
      if (!alive(w.id)) return;
      const l = L();
      const tool = ctx.makeAct('tool', { emitter: g.id, room: g.room, toolName: 'cancel_wait' });
      tool.lifeLeft = 3; tool.quiet = true;
      ctx.created(tool);
      const m = ctx.addMessage(w, [ctx.textChunk(l.cancel)]);
      m.author = tool.id; m.authorKind = 'activity';
      m.meta = [['global', 'wait.cancel', 'basic_tools', true]];     // метка тула отмены (имя — у владельца тула)
      ctx.push(ctx.B.messageAdded(w.id, ctx.msgRec(m)));
      const r = ctx.addMessage(w, [ctx.textChunk(l.cancelled)]);
      ctx.push(ctx.B.messageAdded(w.id, ctx.msgRec(r)));
      ctx.kill(w);
    });
    return { status: STATUS.DONE };
  }

  // С кем GUI-активность может применять тулы связей (2.8). В живой системе — распознаватель: право на тул и утверждение,
  // ограничивающее аргумент «целевая активность», прогоняется по всем активностям. Здесь — «с кем угодно» или доля.
  function targetsOf(salt) {
    const k = ctx.linkTargets;
    if (k == null) return { any: true };
    const pass = (id) => { let h = salt; for (let i = 0; i < id.length; i++) h = (h * 31 + id.charCodeAt(i)) >>> 0; return (h % 1000) / 1000 < k; };
    return { activities: [...ctx.acts.keys()].filter(pass) };
  }
  function linkTargets(args) {
    const g = ctx.gui();
    if (!g || !alive(g.id)) return { status: STATUS.REFUSED, reason: 'no_gui' };
    if (args.mode === 'erase') return { status: STATUS.DONE, value: { links: targetsOf(7), waits: targetsOf(13) } };
    if (args.mode === 'one') {
      // «к кому от X»: у каждого источника свой список (право может ограничивать получателя в зависимости от отправителя)
      if (!alive(args.from)) return { status: STATUS.REFUSED, reason: 'activity_gone' };
      let salt = 11; for (let i = 0; i < args.from.length; i++) salt = (salt * 31 + args.from.charCodeAt(i)) >>> 0;
      return { status: STATUS.DONE, value: { links: targetsOf(salt) } };
    }
    if (args.mode === 'two') return { status: STATUS.DONE, value: { links: targetsOf(3) } };
    return { status: STATUS.REFUSED, reason: 'bad_mode' };
  }

  // «Написать всем»: кому может писать from — по правам на тулы отправки. В живой системе модуль gui
  // спрашивает распознаватель о ВСЕХ тулах отправки (родителю, потомку, межкомнатные); в макете права только «кому
  // может писать» (send_message / межкомнатный), этого хватает.
  function reach(fromId) {
    const x = ctx.acts.get(fromId);
    if (!x) return null;
    const out = [];
    for (const y of ctx.acts.values()) if (y !== x && isAgent(y) && can(x, y)) out.push(y.id);
    return out;
  }

  return { onAct, onKill, step, seed, snapshot, messageTargets, reach, waitFor, sendFrom, linkAdd, linkRemove, waitCancel, linkTargets, debugRights: () => rights, debugWaits: () => waits };
}
