// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Канал команд: кодек 078 (команда и ответ туда-обратно) и макет как бекенд — просьба «язык на следующий старт»
//. Запуск: node tests/frontend/command.test.mjs
import { encodeCommand, decodeCommand, encodeReply, decodeReply } from '../../modules/gui/frontend/src/stream/command/codec.js';
import { INTENT, STATUS, NOTICE } from '../../modules/gui/frontend/src/stream/command/schema.js';
import { createCommands } from '../../modules/gui/frontend/src/link/commands.js';
import { createMockSource } from '../../modules/gui/frontend/src/stream/mock/mock-source.js';
import { createWorld, takeChanges, chunkText } from '../../modules/gui/frontend/src/world/world.js';
import { applyFrameBytes } from '../../modules/gui/frontend/src/world/apply.js';
import { mockCommands } from './mock-commands.mjs';

let failed = 0;
const check = (cond, what, detail) => { if (!cond) { failed++; console.log('FAIL', what, detail ?? ''); } else console.log('ok  ', what); };

// 1. Кодек
{
  const bytes = encodeCommand({ requestId: 7, intent: INTENT.CHANGE_LANGUAGE, args: { language: 'en', n: 3, raw: new Uint8Array([1, 2, 3]) } });
  check(bytes instanceof Uint8Array && bytes[0] === 0x09, 'команда — блок 078');
  const c = await decodeCommand(bytes);
  check(c.requestId === 7 && c.intent === 'change_language' && c.args.language === 'en' && c.args.n === 3 && c.args.raw[2] === 3, 'команда туда-обратно (строки, числа, байты)');
  const r = await decodeReply(encodeReply({ requestId: 7, status: STATUS.REFUSED, reason: 'forbidden', text: 'нельзя' }));
  check(r.requestId === 7 && r.status === 'refused' && r.reason === 'forbidden' && r.text === 'нельзя', 'ответ туда-обратно');
  let bad = false; try { await decodeCommand(encodeReply({ requestId: 1, status: 'accepted' })); } catch (e) { bad = true; }
  check(bad, 'ответ вместо команды — ошибка разбора');
}

// 1а. Клиент команд: команда-тул — accepted, итог уведомлением command_result (в т. ч. раньше ответа); функция — сразу
{
  const ls = { reply: [], notice: [] }, sent = [];
  const restarts = [];
  const mirror = { listen: (k, fn) => ls[k].push(fn), link: { send: (m) => sent.push(m), onRestart: (fn) => restarts.push(fn) } };
  const C = createCommands(mirror);
  const reply = (req, status, value = null) => ls.reply.forEach((f) => f({ req, status, reason: null, text: null, value }));
  const result = (request, status, value = null) => ls.notice.forEach((f) => f({ kind: NOTICE.COMMAND_RESULT, value: { request, status, reason: null, text: null, value } }));
  const p1 = C.send(INTENT.MESSAGE_REACH, { from: 'g' });
  reply(sent[0].req, 'done', { targets: ['a'] });
  const r1 = await p1;
  check(r1.status === 'done' && r1.value.targets[0] === 'a', 'клиент: функция — итог в ответе');
  const p2 = C.send(INTENT.CREATE_AGENT, { task: 'x' });
  reply(sent[1].req, 'accepted');
  let settled = false; p2.then(() => { settled = true; });
  await new Promise((ok) => setTimeout(ok, 0));
  check(!settled && C.pending() === 1, 'клиент: accepted — ещё не итог');
  result(sent[1].req, 'done', { activity: 'agent_1' });
  const r2 = await p2;
  check(r2.status === 'done' && r2.value.activity === 'agent_1', 'клиент: итог тула — из command_result');
  const p3 = C.send(INTENT.FS_LIST, { id: 1 });
  result(sent[2].req, 'refused');
  reply(sent[2].req, 'accepted');
  check((await p3).status === 'refused', 'клиент: command_result раньше ответа — не теряется');
  const p4 = C.send(INTENT.FS_LIST, { id: 2 });
  restarts.forEach((fn) => fn());
  const r4 = await p4;
  check(r4.status === 'error' && r4.reason === 'transport' && C.pending() === 0, 'клиент: воркер перезапущен — ожидание снято сразу');
}

// 2. Макет как бекенд: язык ядра на следующий старт
async function run(opts) {
  const frames = [];
  const src = createMockSource({ scenario: 'calm', seed: 3, manual: true, ...opts });
  const mc = mockCommands(src);
  await src.start((u8) => frames.push(u8), mc.onNotice);
  const w = createWorld();
  const pump = async () => { if (!frames.length) src.pump(); for (const u8 of frames.splice(0)) await applyFrameBytes(w, u8); return takeChanges(w); };
  return { src, w, pump, mc };
}
const gui = (w) => { const s = w.modules.get('gui'); const v = s && (s.p.length ? s.p[s.p.length - 1] : s.i); const o = {}; v.keys.forEach((k, i) => { o[k] = v.values[i]; }); return o; };
{
  const { src, w, pump, mc } = await run({ language: 'ru' });
  await pump();
  check(w.globals.get('kernel_language') === 'ru', 'макет: язык ядра ru');
  check(gui(w).kernel_language_next === 'ru' && [...gui(w).kernel_languages].join() === 'ru,en', 'макет: в состоянии gui — языки ядра и язык после перезапуска');
  const ok = await mc.cmd(INTENT.CHANGE_LANGUAGE, { language: 'en' }, { requestId: 1 });
  check(ok.status === 'done' && ok.requestId === 1, 'set_language en — принято');
  const ch = await pump();
  check(gui(w).kernel_language_next === 'en' && w.globals.get('kernel_language') === 'ru', 'после просьбы: после перезапуска en, сейчас ru');
  check(ch.modules && ch.modules.set.some(([n, v]) => n === 'gui' && v.kernel_language_next === 'en'), 'изменение состояния gui уходит пачкой обычным объектом');
  const no = await mc.cmd(INTENT.CHANGE_LANGUAGE, { language: 'fr' }, { requestId: 2 });
  check(no.status === 'refused' && no.reason === 'language_unsupported', 'set_language fr — отказ language_unsupported');
  const unk = await mc.cmd('fly_to_moon', {}, { requestId: 3 });
  check(unk.status === 'refused' && unk.reason === 'unknown_intent', 'незнакомое намерение — отказ');
  src.stop();
}
{
  // перезапуск «ядра»: новый макет без opts.language берёт настройку
  const { pump, w, src, mc } = await run({});
  await pump();
  check(w.globals.get('kernel_language') === 'en', 'перезапуск ядра: язык ядра — из настройки (en)');
  src.stop();
}

// 3. Сообщение человека в ленту активности (send_message): автор — GUI-активность, мета «от куратора»; агент отвечает
{
  const { src, w, pump, mc } = await run({});
  await pump();
  const acts = [...src.debugWorld().values()];
  // агент не отвечает и не ждёт тула (пустой слот ответа — инференс стоит: сообщение легло бы в очередь)
  const openSlot = (a) => a.feed.some((m) => m.slot && m.chunks.length === 0);
  const agent = acts.find((a) => a.kind === 'agent' && !a.reply && !openSlot(a));
  const waiting = acts.find((a) => a.kind === 'agent' && !a.reply && openSlot(a));
  const guiAct = acts.find((a) => a.kind === 'tool' && a.toolName === 'launch_gui');
  const send = async (requestId, args) => mc.cmd(INTENT.SEND_MESSAGE, args, { requestId });
  const ok = await send(10, { activity: agent.id, chunks: [{ kind: 'text', text: 'привет, **агент**' }] });
  check(ok.status === 'done', 'send_message — принято (чанки — список словарей в 078)', JSON.stringify(ok));
  await pump();
  const a = w.byId.get(agent.id);
  const feed = w.A.feed[a], last = feed[feed.length - 1], len0 = feed.length;
  const text = w.M.chunks[last].map((c) => chunkText(w, c)).join('');
  const meta = w.M.meta[last];
  check(text === 'привет, **агент**' && w.M.author[last] === guiAct.id, 'в ленте агента — сообщение от GUI-активности');
  check(meta && [...meta.values()].some((e) => e.name === 'gui.curator' && e.value === true), 'у сообщения мета «от куратора»');
  // отправка — тулом лентой GUI-активности (как у модуля gui): у GUI тул send_message, первое сообщение — аргументы
  const sendTool = [...src.debugWorld().values()].find((x) => x.kind === 'tool' && x.emitter === guiAct.id
    && x.toolName === (agent.room === guiAct.room ? 'send_message' : 'interroom_send_message') && x.feed[0] && x.feed[0].chunks[0].text === `target_activity_id: ${agent.id}`);
  check(!!sendTool, 'у GUI-активности — тул отправки с адресатом в аргументах');
  for (let i = 0; i < 6 && sendTool && src.debugWorld().get(sendTool.id) && src.debugWorld().get(sendTool.id).alive !== false; i++) { await new Promise((r) => setTimeout(r, 400)); await pump(); }
  const st = sendTool && w.byId.get(sendTool.id);
  check(st !== undefined && !(w.A.flags[st] & 1), 'тул отправки кончился — узелок у GUI', st !== undefined ? w.A.flags[st] : 'нет в модели');
  await new Promise((r) => setTimeout(r, 2100));
  await pump(); await pump();
  const feed2 = w.A.feed[a];
  check(feed2.length > len0 && w.M.author[feed2[feed2.length - 1]] === agent.id, 'агент начал отвечать');
  // ждёт тул: сообщение легло ниже пустого слота — в очередь, ответа нет, пока слот пуст
  if (waiting) {
    const n0 = waiting.feed.length;
    await send(11, { activity: waiting.id, chunks: [{ kind: 'text', text: 'ты тут?' }] });
    await new Promise((r) => setTimeout(r, 2100));
    await pump(); await pump();
    const tail = waiting.feed.slice(n0);
    check(openSlot(waiting) && tail.length === 1 && tail[0].author !== waiting.id, 'ждёт тул: сообщение человека — в очереди, агент молчит', JSON.stringify(tail.map((m) => m.author)));
  } else check(false, 'нашёлся агент, ждущий тул');
  const empty = await send(11, { activity: agent.id, chunks: [{ kind: 'text', text: '   ' }] });
  check(empty.status === 'refused' && empty.reason === 'empty_message', 'пустое — отказ empty_message');
  const gone = await send(12, { activity: 'agent_nobody', chunks: [{ kind: 'text', text: 'эй' }] });
  check(gone.status === 'refused' && gone.reason === 'activity_gone', 'нет активности — отказ activity_gone');
  src.stop();
}

// 4. Новый агент от GUI (create_agent): ответ несёт id, агент в комнате GUI, задача — первым сообщением
{
  const { src, w, pump, mc } = await run({});
  await pump();
  const guiAct = [...src.debugWorld().values()].find((a) => a.kind === 'tool' && a.toolName === 'launch_gui');
  const r = await mc.cmd(INTENT.CREATE_AGENT, { task: 'собери отчёт' }, { requestId: 20 });
  check(r.status === 'done' && r.value && typeof r.value.activity === 'string', 'create_agent — принято, в ответе id агента', JSON.stringify(r));
  await pump();
  const a = w.byId.get(r.value.activity);
  const first = a !== undefined ? w.A.feed[a][0] : undefined;
  // как в системе: агента рождает тул create_agent у GUI (эмиттер — тул, в родословной — GUI); тул уже кончился
  const born = src.debugWorld().get(r.value.activity);
  check(a !== undefined && /^tool/.test(w.A.emitterId[a]) && born.lineage.some((c) => c[1] === guiAct.id && c[0] === 'tool')
    && born.lineage.at(-1)[3] === 'create_agent', 'агент родился тулом create_agent у GUI', JSON.stringify(born && born.lineage));
  // тул создания уже кончился, а агент — в зоне GUI (восходящая идентификация по родословной): его настройки читаются
  const st = await mc.cmd(INTENT.ACTIVITY_SETTINGS_GET, { activity: r.value.activity, module: 'gui', tab: 'look', language: 'ru' });
  check(st.status === 'done', 'агент от create_agent — в зоне GUI (настройки активности, не out_of_zone)', JSON.stringify(st));
  check(first !== undefined && w.M.chunks[first].map((c) => chunkText(w, c)).join('') === 'собери отчёт' && w.M.author[first] === guiAct.id, 'задача — первое сообщение от GUI');
  const empty = await mc.cmd(INTENT.CREATE_AGENT, { task: ' ' }, { requestId: 21 });
  // пустая задача при многих агентах в зоне GUI — нужна задача (приветствие — write-all.test)
  check(empty.status === 'refused' && empty.reason === 'task_required', 'пустая задача при многих агентах — task_required', JSON.stringify(empty));
  src.stop();
}

// 4а. Предки по родословной: в начальном мире тулы create_agent давно кончились — модель заводит их узелками по карточкам
// родословной, и у каждого агента есть эмиттер в модели (граф и дерево показывают цепочку «создатель → тул → агент»)
{
  const { src, w, pump } = await run({});
  await pump();
  const A = w.A;
  let agents = 0, viaGhost = 0, bad = [];
  for (let a = 0; a < A.top; a++) {
    if (!A.used[a] || A.kind[a] !== 1 || !(A.flags[a] & 1) || (A.flags[a] & 2)) continue;
    agents++;
    const e = A.emitter[a];
    if (e < 0) { bad.push(A.id[a] + ': нет эмиттера'); continue; }
    if (A.toolName[e] === 'create_agent' && !(A.flags[e] & 1)) {
      viaGhost++;
      if (A.emitter[e] < 0) bad.push(A.id[a] + ': у узелка тула нет эмиттера');
      if (A.holds[e] < 1) bad.push(A.id[a] + ': узелок никто не держит');
    }
  }
  check(agents > 10 && bad.length === 0, `у всех агентов есть эмиттер в модели (${agents})`, bad.slice(0, 5).join('; '));
  check(viaGhost > 10, `эмиттер — узелок тула create_agent по родословной (${viaGhost} из ${agents})`);
  src.stop();
}

// 5. Мешок загрузок: start → части → сообщение со ссылкой; сообщение раньше конца загрузки ждёт её; выброшенная — нет
{
  const { src, w, pump, mc } = await run({});
  await pump();
  const agent = [...src.debugWorld().values()].find((a) => a.kind === 'agent');
  let rq = 100;
  const cmd = (intent, args) => mc.cmd(intent, args);
  const big = await cmd(INTENT.UPLOAD_START, { name: 'huge.bin', hint: null, size: 1e9 });
  check(big.status === 'refused' && big.reason === 'upload_too_large', 'больше предела — отказ до передачи');
  const data = new Uint8Array(10).map((_, i) => i + 1);
  const st = await cmd(INTENT.UPLOAD_START, { name: 'data.bin', hint: 'application/octet-stream', size: 10 });
  check(st.status === 'done' && st.value && st.value.upload, 'upload_start — id загрузки');
  const up = st.value.upload;
  check((await cmd(INTENT.UPLOAD_PART, { upload: up, offset: 0, bytes: data.slice(0, 6) })).status === 'done', 'часть 1');
  const bad = await cmd(INTENT.UPLOAD_PART, { upload: up, offset: 0, bytes: data.slice(6) });
  check(bad.status === 'refused' && bad.reason === 'upload_offset', 'часть не по порядку — отказ');
  const sent = await cmd(INTENT.SEND_MESSAGE, { activity: agent.id, chunks: [{ kind: 'text', text: 'файл' }, { kind: 'upload', upload: up, name: 'data.bin', hint: 'application/octet-stream' }] });
  check(sent.status === 'done', 'сообщение со ссылкой на незаконченную загрузку — принято');
  await pump();
  const a = w.byId.get(agent.id);
  const textOf = (m) => w.M.chunks[m].map((c) => chunkText(w, c)).join('');
  const fileMsg = () => w.A.feed[a].find((m) => textOf(m) === 'файл');
  check(fileMsg() === undefined, 'пока загрузка не кончилась — сообщения нет');
  await cmd(INTENT.UPLOAD_PART, { upload: up, offset: 6, bytes: data.slice(6) });
  await pump();
  const last = fileMsg();
  const bins = last === undefined ? [] : w.M.chunks[last].filter((c) => w.C.kind[c] === 2);
  check(bins.length === 1 && w.C.id[bins[0]] === 'data.bin', 'загрузка кончилась — сообщение с вложением');
  const tok = src.debugWorld().get(agent.id).feed.find((m) => m.chunks.some((c) => c.kind === 'bin' && c.id === 'data.bin')).chunks.find((c) => c.kind === 'bin').token;
  const body = await src.fetchBody(tok);
  check(body.length === 10 && body[9] === 10, 'тело вложения — загруженные байты');
  const st2 = await cmd(INTENT.UPLOAD_START, { name: 'x.txt', hint: 'text/plain', size: 3 });
  await cmd(INTENT.UPLOAD_DISCARD, { upload: st2.value.upload });
  const miss = await cmd(INTENT.SEND_MESSAGE, { activity: agent.id, chunks: [{ kind: 'upload', upload: st2.value.upload, name: 'x.txt' }] });
  check(miss.status === 'refused' && miss.reason === 'upload_missing', 'выброшенная загрузка — отказ upload_missing');
  src.stop();
}

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nвсё прошло');
process.exit(failed ? 1 : 0);
