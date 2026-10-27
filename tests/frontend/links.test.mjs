// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Макет связей как бекенд: уведомления, «кому может писать», стрелка человека — все случаи 2.7.
// Запуск: node tests/frontend/links.test.mjs
import { encodeCommand, decodeReply, encodeNotice, decodeNotice } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { INTENT, NOTICE } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { mockCommands } from './mock-commands.mjs';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

// кодек уведомления
{
  const n = await decodeNotice(encodeNotice({ kind: NOTICE.PULSE, value: { from: 'a', to: 'b', tool: 'send_message' } }));
  check(n.kind === 'pulse' && n.value.from === 'a' && n.value.to === 'b', 'уведомление туда-обратно');
}

async function run(opts = {}) {
  const notes = [];
  const src = createMockSource({ scenario: 'calm', seed: 5, manual: true, ...opts });
  const mc = mockCommands(src, { onNotice: (n) => notes.push(n) });
  await src.start(() => {}, mc.onNotice);
  src.pump();                                       // I-кадр
  await new Promise((r) => setTimeout(r, 0));
  let req = 0;
  const cmd = (intent, args) => mc.cmd(intent, args);
  const ticks = async (n) => { for (let i = 0; i < n; i++) src.pump(); await new Promise((r) => setTimeout(r, 0)); };
  return { src, notes, cmd, ticks };
}
const lastText = (src, id) => { const f = src.debugWorld().get(id).feed; return f.length ? f.at(-1).chunks.map((c) => c.text || '').join('') : ''; };
const texts = (src, id, n) => src.debugWorld().get(id).feed.slice(-n).map((m) => m.chunks.map((c) => c.text || '').join(''));

{
  const { src, notes, cmd, ticks } = await run({ language: 'ru' });
  const caps = notes.find((n) => n.kind === NOTICE.CAPS);
  check(caps && caps.value.draw_links === true && /\{to:dat\}/.test(caps.value.note_one.ru), 'после I-кадра: возможности (рисовать можно, текст описания по умолчанию)');
  const waits = notes.find((n) => n.kind === NOTICE.WAITS);
  check(waits && waits.value.list.length >= 1, 'после I-кадра: текущие ожидания', waits && waits.value.list.length);

  const world = src.debugWorld();
  const agents = [...world.values()].filter((a) => a.kind === 'agent');
  const r = await cmd(INTENT.MESSAGE_TARGETS, { activities: agents.map((a) => a.id) });
  const rights = r.value.rights;
  check(r.status === 'done' && Object.keys(rights).length === agents.length, 'message_targets — права всех агентов');
  const sample = Object.values(rights)[0];
  check(typeof sample.any === 'boolean' && Array.isArray(sample.targets) && Array.isArray(sample.cross), 'форма прав: any, targets, cross_any, cross');

  // пара агентов одной комнаты, которые друг другу писать не могут
  const L = src.debugLinks().debugRights();
  const can = (x, y) => { const q = L.get(x.id); return x.room === y.room ? q.send.has(y.id) || (q.any && !q.except.has(y.id)) : q.cross.has(y.id) || (q.crossAny && !q.except.has(y.id)); };
  let X = null, Y = null;
  for (const x of agents) for (const y of agents) if (!X && x !== y && x.room === y.room && !can(x, y) && !can(y, x)) { X = x; Y = y; }
  check(!!X, 'нашлась пара без прав');

  // случай 1: X → Y
  notes.length = 0;
  const a1 = await cmd(INTENT.LINK_ADD, { from: X.id, to: Y.id, direction: 'forward', note: 'Передай итог' });
  check(a1.status === 'done' && a1.value.added.join() === `${X.id}>${Y.id}`, 'случай 1: принято, добавлено X>Y');
  await ticks(1);
  check(can(X, Y) && !can(Y, X), 'случай 1: право X → Y');
  const tx = texts(src, X.id, 2), ty = lastText(src, Y.id);
  const first = (id) => { const f = src.debugWorld().get(id).feed; return f.length ? f[0].chunks.map((c) => c.text || '').join('') : ''; };
  check(/^Право на тул send_message/.test(first(X.id)) && first(X.id).includes(Y.id), 'случай 1: право на тул — сообщение в начале ленты X, Y в ограничении', first(X.id));
  check(!first(X.id).includes('Передай итог'), 'случай 1: текста человека в праве нет');
  check(tx.includes(`Теперь ты можешь писать агенту ${Y.id} с помощью тула send_message.\n\nПередай итог`), 'случай 1: отправителю X — «теперь ты можешь писать», потом текст человека', tx);
  check(ty === `Теперь агент ${X.id} может тебе писать.`, 'случай 1: получателю Y — только «теперь может тебе писать», без текста человека', ty);
  check(notes.some((n) => n.kind === NOTICE.GRANTS_CHANGED && n.value.activity === X.id), 'случай 1: уведомление «права X изменились»');
  check(notes.filter((n) => n.kind === NOTICE.PULSE && n.value.to === X.id || n.kind === NOTICE.PULSE && n.value.to === Y.id).length === 2, 'случай 1: два импульса от GUI (сообщения обоим)');

  // случай 6: снова X → Y — ничего
  const a6 = await cmd(INTENT.LINK_ADD, { from: X.id, to: Y.id, direction: 'forward', note: 'ещё' });
  check(a6.status === 'done' && a6.value.added.length === 0, 'случай 6: уже есть — ничего');

  // случай 2: Y → X при X → Y — стало общение
  const a2 = await cmd(INTENT.LINK_ADD, { from: Y.id, to: X.id, direction: 'forward', note: 'Отвечай по делу' });
  check(a2.value.added.join() === `${Y.id}>${X.id}`, 'случай 2: добавлено Y>X');
  await ticks(1);
  check(texts(src, Y.id, 3).includes(`Теперь вы с агентом ${X.id} можете общаться: пиши ему с помощью тула send_message.\n\nОтвечай по делу`), 'случай 2 (расширение до двусторонней): Y — «вы можете общаться», потом текст человека', texts(src, Y.id, 3));
  check(texts(src, X.id, 3).includes(`Теперь вы с агентом ${Y.id} можете общаться: пиши ему с помощью тула send_message.\n\nОтвечай по делу`), 'случай 2: X — тоже «вы можете общаться» и текст человека', texts(src, X.id, 3));

  // случай 3: диалог с нуля
  let P = null, Q = null;
  for (const x of agents) for (const y of agents) if (!P && x !== y && x.room === y.room && !can(x, y) && !can(y, x) && x !== X && y !== X) { P = x; Q = y; }
  const graphTools = (name) => [...src.debugWorld().values()].filter((a) => a.toolName === name);
  const before3 = new Set(graphTools('graph_add_edge').map((a) => a.id));
  const a3 = await cmd(INTENT.LINK_ADD, { from: P.id, to: Q.id, direction: 'both', note: 'Договоритесь' });
  check(a3.value.added.length === 2, 'случай 3: оба направления');
  const new3 = graphTools('graph_add_edge').filter((a) => !before3.has(a.id));
  check(new3.length === 1 && /direction: both/.test(new3[0].feed[0].chunks[0].text), 'случай 3: ОДИН вызов graph_add_edge с direction: both', new3.map((a) => a.feed[0] && a.feed[0].chunks[0].text).join(' | '));
  await ticks(1);
  check(texts(src, P.id, 3).includes(`Теперь вы с агентом ${Q.id} можете общаться: пиши ему с помощью тула send_message.\n\nДоговоритесь`), 'случай 3 (двусторонняя с нуля): P — «вы можете общаться», потом текст человека', texts(src, P.id, 3));
  check(texts(src, Q.id, 3).includes(`Теперь вы с агентом ${P.id} можете общаться: пиши ему с помощью тула send_message.\n\nДоговоритесь`), 'случай 3: Q — то же, с текстом человека');

  // случай 4: диалог, когда одно направление было
  let U = null, V = null;
  for (const x of agents) for (const y of agents) if (!U && x !== y && x.room === y.room && can(x, y) && !can(y, x)) { U = x; V = y; }
  if (U) {
    const a4 = await cmd(INTENT.LINK_ADD, { from: U.id, to: V.id, direction: 'both', note: '' });
    check(a4.value.added.join() === `${V.id}>${U.id}`, 'случай 4: добавлено только недостающее');
    await ticks(1);
    check(texts(src, U.id, 3).includes(`Теперь вы с агентом ${V.id} можете общаться: пиши ему с помощью тула send_message.`), 'случай 4: U — «вы можете общаться» (текста человека нет — поле пустое)', texts(src, U.id, 3));
    check(texts(src, V.id, 3).includes(`Теперь вы с агентом ${U.id} можете общаться: пиши ему с помощью тула send_message.`), 'случай 4: V — то же');
  }

  // стёрка: связь целиком (С-22, С-23)
  const beforeR = new Set(graphTools('graph_remove_edge').map((a) => a.id));
  const r1 = await cmd(INTENT.LINK_REMOVE, { from: X.id, to: Y.id });
  const newR = graphTools('graph_remove_edge').filter((a) => !beforeR.has(a.id));
  check(newR.length === 1 && /direction: both/.test(newR[0].feed[0].chunks[0].text), 'стёрка: ОДИН вызов graph_remove_edge с direction: both');
  check(r1.status === 'done' && r1.value.removed.length === 2, 'стёрка: двусторонняя X↔Y — убраны оба направления', JSON.stringify(r1.value));
  await ticks(1);
  check(!can(X, Y) && !can(Y, X), 'стёрка: прав больше нет');
  check(texts(src, X.id, 3).includes(`Ты больше не можешь общаться с агентом ${Y.id}.`), 'стёрка: X — «ты больше не можешь общаться»', lastText(src, X.id));
  check(!texts(src, X.id, 200).some((t) => t.startsWith('Право на тул send_message') && t.includes(Y.id)), 'стёрка: Y убран из права X');
  const r2 = await cmd(INTENT.LINK_REMOVE, { from: X.id, to: Y.id });
  check(r2.status === 'done' && r2.value.removed.length === 0, 'стёрка: связи нет — ничего');
  await cmd(INTENT.LINK_ADD, { from: X.id, to: Y.id, direction: 'forward', note: '' }); await ticks(1);
  await cmd(INTENT.LINK_REMOVE, { from: Y.id, to: X.id }); await ticks(1);
  check(texts(src, X.id, 5).includes(`Ты больше не можешь писать агенту ${Y.id}.`) && texts(src, Y.id, 5).includes(`Агент ${X.id} больше не может писать тебе.`), 'стёрка: односторонняя — тексты по направлению (порядок a/b неважен)', lastText(src, X.id));

  // отмена ожидания (С-24)
  let W = [...src.debugLinks().debugWaits().keys()][0];
  if (!W) { await ticks(300); W = [...src.debugLinks().debugWaits().keys()][0]; }
  if (W) {
    notes.length = 0;
    const feed = src.debugWorld().get(W).feed;
    const c1 = await cmd(INTENT.WAIT_CANCEL, { tool: W });
    check(c1.status === 'done', 'отмена ожидания — принято');
    await ticks(1);
    check(!src.debugWorld().has(W), 'отмена ожидания: тул ожидания завершился');
    check(feed.at(-1).chunks[0].text === 'Ожидание прервано пользователем.' && feed.at(-2).meta.some((e) => e[1] === 'wait.cancel'), 'отмена ожидания: «отмена» с меткой тула отмены и итог «прервано пользователем»');
    check(notes.some((n) => n.kind === NOTICE.WAIT && n.value.tool === W && !n.value.on), 'отмена ожидания: уведомление «ожидание закончилось»');
    const c2 = await cmd(INTENT.WAIT_CANCEL, { tool: W });
    check(c2.status === 'refused' && c2.reason === 'not_waiting', 'отмена несуществующего ожидания — отказ');
  } else check(false, 'нашлось ожидание для отмены');

  // отказы
  const bad = await cmd(INTENT.LINK_ADD, { from: X.id, to: X.id, direction: 'forward' });
  check(bad.status === 'refused' && bad.reason === 'bad_pair', 'петля — отказ');
  const gone = await cmd(INTENT.LINK_ADD, { from: X.id, to: 'agent_nope', direction: 'forward' });
  check(gone.status === 'refused' && gone.reason === 'activity_gone', 'нет агента — отказ');

  // ожидания и импульсы идут сами
  notes.length = 0;
  await ticks(600);
  check(notes.some((n) => n.kind === NOTICE.PULSE), 'импульсы идут');
  check(notes.some((n) => n.kind === NOTICE.WAIT && n.value.on) && notes.some((n) => n.kind === NOTICE.WAIT && !n.value.on), 'ожидания начинаются и кончаются');
  const ended = notes.filter((n) => n.kind === NOTICE.WAIT && !n.value.on).map((n) => n.value.tool);
  check(ended.every((t) => !src.debugWorld().has(t)), 'конец ожидания — тула больше нет');
  src.stop();
}

// английский и нет права рисовать
{
  const { src, cmd, notes } = await run({ language: 'en', drawLinks: false, eraseLinks: false, cancelWaits: false });
  const caps = notes.find((n) => n.kind === NOTICE.CAPS);
  check(caps.value.draw_links === false && caps.value.erase_links === false && caps.value.cancel_waits === false && caps.value.note_one.en.startsWith('Write to {to}'), 'нет прав: возможности выключены; текст описания по умолчанию есть и на английском');
  const agents = [...src.debugWorld().values()].filter((a) => a.kind === 'agent');
  const r = await cmd(INTENT.LINK_ADD, { from: agents[0].id, to: agents[1].id, direction: 'forward' });
  check(r.status === 'refused' && r.reason === 'no_right', 'нет права у GUI-активности — отказ no_right');
  const e = await cmd(INTENT.LINK_REMOVE, { from: agents[0].id, to: agents[1].id });
  check(e.status === 'refused' && e.reason === 'no_right', 'стёрка без права — отказ no_right');
  src.stop();
}

// стёрка двусторонней связи с агентом «кому угодно»: оба направления, обоим — «больше не можешь общаться»
{
  const { src, cmd, ticks } = await run({ language: 'ru', anyShare: 0.3 });
  const R = src.debugLinks ? src.debugLinks() : null;
  const agents = [...src.debugWorld().values()].filter((a) => a.kind === 'agent');
  const r = await cmd(INTENT.MESSAGE_TARGETS, { activities: agents.map((a) => a.id) });
  const rt = r.value.rights;
  const canW = (x, y) => { const v = rt[x.id]; if (!v) return false; return v.targets.includes(y.id) || (v.any && !(v.except || []).includes(y.id)); };
  let A = null, B = null;
  for (const x of agents) for (const y of agents) if (!A && x !== y && x.room === y.room && rt[x.id] && rt[x.id].any && !canW(y, x)) { A = x; B = y; }
  check(!!A, 'нашёлся агент «кому угодно» и пара к нему');
  if (A) {
    await cmd(INTENT.LINK_ADD, { from: A.id, to: B.id, direction: 'both', note: '' });
    await ticks(1);
    const e = await cmd(INTENT.LINK_REMOVE, { from: A.id, to: B.id });
    check(e.value.removed.length === 2, 'стёрка: убраны оба направления, и «кому угодно» тоже', JSON.stringify(e.value));
    await ticks(1);
    check(texts(src, A.id, 3).includes(`Ты больше не можешь общаться с агентом ${B.id}.`) && texts(src, B.id, 3).includes(`Ты больше не можешь общаться с агентом ${A.id}.`), 'стёрка: обоим — «ты больше не можешь общаться»');
    const r2 = await cmd(INTENT.MESSAGE_TARGETS, { activities: [A.id, B.id] });
    const v = r2.value.rights[A.id];
    check(v.any && v.except.includes(B.id), 'право A: «кому угодно, кроме B»', JSON.stringify(v));
  }
  src.stop();
}

// с кем можно (2.8): по умолчанию — с кем угодно; ограничено — список активностей, стёрке — ещё и ожидания
{
  const { src, cmd } = await run({ language: 'ru' });
  const d = await cmd(INTENT.LINK_TARGETS, { mode: 'two' });
  check(d.status === 'done' && d.value.links.any === true && !('waits' in d.value), 'link_targets two: по умолчанию — с кем угодно');
  const anyAgent = [...src.debugWorld().values()].find((a) => a.kind === 'agent');
  const t1 = await cmd(INTENT.LINK_TARGETS, { mode: 'one', from: anyAgent.id });
  check(t1.status === 'done' && t1.value.links.any === true, 'link_targets one от X: по умолчанию — к кому угодно');
  const e = await cmd(INTENT.LINK_TARGETS, { mode: 'erase' });
  check(e.value.links.any === true && e.value.waits.any === true, 'link_targets erase: связи и ожидания — с кем угодно');
  src.stop();
}
{
  const { src, cmd } = await run({ language: 'ru', linkTargets: 0.5 });
  const all = [...src.debugWorld().keys()];
  const d = await cmd(INTENT.LINK_TARGETS, { mode: 'two' });
  const L = d.value.links.activities;
  check(Array.isArray(L) && L.length > 0 && L.length < all.length && L.every((id) => all.includes(id)), 'link_targets ограничено: список части активностей', `${L && L.length} из ${all.length}`);
  const e = await cmd(INTENT.LINK_TARGETS, { mode: 'erase' });
  check(Array.isArray(e.value.links.activities) && Array.isArray(e.value.waits.activities), 'link_targets erase ограничено: два списка');
  const ag = [...src.debugWorld().values()].filter((a) => a.kind === 'agent').map((a) => a.id);
  const lists = await Promise.all(ag.slice(0, 4).map((x) => cmd(INTENT.LINK_TARGETS, { mode: 'one', from: x })));
  check(new Set(lists.map((r) => r.value.links.activities.join())).size > 1, '«к кому» зависит от источника');
  const bad = await cmd(INTENT.LINK_TARGETS, { mode: 'draw' });
  check(bad.status === 'refused', 'старый режим draw — отказ (теперь one / two)');
  src.stop();
}

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
