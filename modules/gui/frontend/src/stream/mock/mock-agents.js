// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Жизнь агентов макета «как на самом деле». Мир не бросает кость «родить ли кого-то»:
// каждый агент работает ходами — подумал (стрим размышления), сказал пару слов, позвал тул (обычно один, иногда пачку
// независимых), ждёт результат, следующий ход. Изредка — субагенты (родитель ждёт всех; субагент отчитывается и уходит)
// или комната (изолированная команда: корневой агент со своими субагентами). Верхний агент, созданный человеком, не
// умирает: кончил задачу — простаивает до следующего сообщения человека.
//
// Время — виртуальное: такт макета = periodMs × speed. Тесты крутят такты руками и получают тот же мир.
//
// ctx: acts, rnd, pick, words(n), dtSec, textChunk, thinkChunk, makeAct, created, kill, addMessage, msgRec, push, B,
//      canMother(m, kind), newRoom(parentRoom, emitter) → [room, root], agentByTool(parent, chunks, { born, done }) → тул,
//      waitFor(x, y, { returnResult }) → тул wait_agent (вызов и слот — сам), slotFor(caller, tool, call), say(a, chunks)
//      — последнее сообщение активности (её ответ: пересылка при смерти доставит), tokensPerAppend

// Тулы: [вид, срок мин, макс (с)]. bash иногда долгий (тесты, сборка).
const TOOL = {
  read: [0.2, 1.2], glob: [0.2, 0.8], grep: [0.3, 1.5], edit: [0.3, 1], write: [0.3, 1], todo: [0.1, 0.3],
  bash: [1, 20], web_search: [2, 5], web_fetch: [3, 8],
};
const ERR_RATE = 0.06;                         // доля вызовов с ошибкой
const MAX_BATCH = 3;                           // пачка тулов не больше 3 (владелец: тулов одновременно ≤ 3)
const ROOM_PER_TASK = 0.25;                    // комната — изредка: примерно раз на четыре задачи верхнего агента

const PATHS = ['src/app/main.js', 'src/world/world.js', 'src/world/apply.js', 'src/views/graph/graph-view.js',
  'src/views/feed/feed-view.js', 'src/panel/side-panel.js', 'src/stream/codec078/reader.js', 'docs/guide.md',
  'README.md', 'tests/world.test.mjs', 'src/styles/app.css', 'package.json', 'src/views/files/files-view.js'];
const DIRS = ['src/**/*.js', 'tests/*.mjs', 'docs/*.md', 'src/views/**', 'src/world/*.js'];
const GREPS = ['onNodeFreed', 'TODO', 'createWorld', 'applyFrameBytes', 'claimsPoint', 'feedCap', 'module_state'];
const CMDS = ['node tests/world.test.mjs', 'node tests/mock.test.mjs calm', 'npm run build', 'git status', 'git diff --stat',
  'node tests/feed.test.mjs', 'ls -la src/world'];
const QUERIES = ['binary frame format varint', 'ResizeObserver loop limit', 'typed arrays struct of arrays', 'container queries inline-size'];

export function createMockAgents(ctx) {
  const life = new Map();        // id агента → состояние
  const tools = new Map();       // id тула → { a: тул, parent: id, left: с, fail, out: сообщение вывода | null }
  const waitOf = new Map();      // id тула wait_agent → id ждущего агента
  const sec = (lo, hi) => lo + ctx.rnd() * (hi - lo);
  const int = (lo, hi) => lo + Math.floor(ctx.rnd() * (hi - lo + 1));
  const alive = (id) => ctx.acts && ctx.acts.has(id);

  // --- начало работы ---
  // kind: 'top' — от человека; 'sub' — субагент; 'root' — корневой агент комнаты (команда). depth — глубина от верхнего.
  function begin(a, kind, depth, parent = null, roomId = null) {
    const turns = kind === 'top' ? int(20, 60) : kind === 'root' ? int(10, 25) : int(5, 18);
    life.set(a.id, { kind, depth, parent, roomId, turn: 0, turns, state: 'pause', t: sec(0.4, 1.5), waiting: new Set(),
      final: false, note: null, roomUsed: false, subs: 0 });
  }
  // Сообщение человека: простаивающий берётся за новую задачу; работающий учтёт его на следующем ходе.
  function wake(a) {
    const L = life.get(a.id);
    if (!L) return false;
    if (L.state === 'idle') { L.turn = 0; L.turns = int(8, 30); L.state = 'pause'; L.t = sec(0.5, 1.5); L.final = false; L.roomUsed = false; L.subs = 0; }
    else L.note = 'human';
    return true;
  }

  // Фаза хода по доле пройденного: разведка → план → работа → проверка.
  function phase(L) {
    if (L.kind === 'sub') return 'explore';              // субагент — разведчик: читает и ищет
    const f = L.turn / L.turns;
    if (f < 0.3) return 'explore';
    if (f < 0.36) return 'plan';
    if (f < 0.82) return 'work';
    return 'verify';
  }

  // --- ход: речь ---
  function speak(a, L) {
    const final = L.turn >= L.turns;
    L.final = final;
    const think = final ? int(15, 50) : phase(L) === 'plan' ? int(80, 200) : int(10, 60);
    // реплика между вызовами — в половине ходов, 10–40 слов (владелец 03.11: печатание ответа должно быть слышно)
    let say = final ? int(40, 140) : ctx.rnd() < 0.5 ? int(10, 40) : 0;
    let lead = '';
    if (!final && L.note === 'human') { lead = 'Учёл сообщение: '; say = Math.max(say, 8); }
    else if (!final && L.note === 'error') { lead = 'Не вышло — пробую иначе: '; say = Math.max(say, 6); }
    L.note = null;
    const chunks = [ctx.thinkChunk('')];
    const m = ctx.addMessage(a, chunks);
    a.reply = { m, think, left: say, lead };
    ctx.push(ctx.B.messageAdded(a.id, ctx.msgRec(m)));
    L.state = 'speak';
  }

  // --- ход: вызовы ---
  function toolFor(ph) {
    const r = ctx.rnd();
    if (ph === 'explore') return r < 0.4 ? 'read' : r < 0.65 ? 'grep' : r < 0.85 ? 'glob' : r < 0.93 ? 'web_search' : 'web_fetch';
    if (ph === 'plan') return 'todo';
    if (ph === 'work') return r < 0.45 ? 'edit' : r < 0.6 ? 'write' : r < 0.85 ? 'bash' : 'read';
    return r < 0.6 ? 'bash' : 'read';                    // verify
  }
  function argsOf(name) {
    switch (name) {
      case 'read': case 'edit': case 'write': return ctx.pick(PATHS);
      case 'glob': return ctx.pick(DIRS);
      case 'grep': return `"${ctx.pick(GREPS)}" ${ctx.pick(DIRS)}`;
      case 'bash': return ctx.pick(CMDS);
      case 'web_search': return ctx.pick(QUERIES);
      case 'web_fetch': return 'https://demo.lyrics/' + ctx.pick(['spring', 'sea', 'morning']);
      default: return ctx.words(5);
    }
  }
  function resultOf(name, args, fail) {
    if (fail) {
      switch (name) {
        case 'read': case 'edit': return `ошибка: ${args} — ${name === 'edit' ? 'строка для замены не найдена' : 'нет такого файла'}`;
        case 'bash': return `ошибка: ${args} — код выхода 1\n✗ ${ctx.words(5)}`;
        default: return `ошибка ${name}: ${ctx.words(4)}`;
      }
    }
    switch (name) {
      case 'read': return `${args}: ${int(20, 600)} строк`;
      case 'glob': return `${int(1, 40)} файлов`;
      case 'grep': return `${int(0, 25)} совпадений в ${int(1, 8)} файлах`;
      case 'edit': return `${args}: заменено ${int(1, 3)} места`;
      case 'write': return `${args}: записано ${int(1, 40)} КБ`;
      case 'bash': return `${args}\n✓ ${ctx.words(4)}`;
      case 'todo': return `план: ${int(3, 8)} пунктов`;
      default: return `${int(3, 10)} результатов: ${ctx.words(6)}`;
    }
  }

  function callTool(a, name) {
    const t = ctx.makeAct('tool', { emitter: a.id, room: a.room, toolName: name });
    t.lifeLeft = Infinity;                               // срок ведёт жизнь агентов, не общий такт
    const args = argsOf(name);
    // аргументы — первое сообщение в ленте тула
    ctx.addMessage(t, [ctx.textChunk(args)], 'none');
    ctx.created(t);
    const [lo, hi] = TOOL[name] || [0.5, 2];
    let left = sec(lo, hi);
    if (name === 'bash' && ctx.rnd() < 0.1) left = sec(20, 60);
    const fail = ctx.rnd() < ERR_RATE;
    tools.set(t.id, { a: t, parent: a.id, left, fail, args, out: null, nextLine: 1 });
    ctx.slotFor(a, t, `вызов ${name}: ${args}`);           // вызов и пустой слот ответа (распознаватель)
    return t.id;
  }

  // Субагент — как в системе: тул create_agent (короткий; эмиттер нового агента — он), его ответ «создан агент X»
  // пересылкой ложится в слот родителя. Отчёт субагента (его последнее сообщение) придёт родителю сам — пересылкой по
  // мёртвой цепочке, эскалацией (тул create_agent уже умер). Родитель ждёт его по-разному (как модель решит):
  // половина — тулом wait_agent (с ответом или без — ответ всё равно не продублируется: цель — его потомок через
  // умерший тул, канон К-О1), половина — просто ждёт эскалации.
  function callSub(a, L) {
    const task = `Задача: ${ctx.words(int(6, 14))}. Верни короткий отчёт.`;
    const t = ctx.agentByTool(a, [ctx.textChunk(task)], {
      born: (s) => begin(s, 'sub', L.depth + 1, a.id),
      done: (s) => {
        if (!alive(a.id)) return;
        if (s && life.get(a.id) === L) {
          if (ctx.rnd() < 0.5) {
            const w = ctx.waitFor(a, s, { returnResult: ctx.rnd() < 0.7 });
            waitOf.set(w.id, a.id);
            L.waiting.add(w.id);
          } else L.waiting.add(s.id);                       // ждёт эскалации отчёта (returned — в finish субагента)
        }
        returned(a.id, t.id);
      },
    });
    L.subs++;
    ctx.slotFor(a, t, `вызов create_agent: ${task}`);
    return t.id;
  }

  // Комната: изолированная команда; её корневой агент ведёт свою часть задачи и может звать субагентов.
  function callRoom(a, L) {
    const [room, root] = ctx.newRoom(a.room, a.id);
    const task = `Команде: ${ctx.words(int(8, 16))}.`;
    const tm = ctx.addMessage(root, [ctx.textChunk(task)]);
    tm.author = a.id;
    ctx.created(room); ctx.created(root);
    begin(root, 'root', L.depth + 1, a.id, room.id);
    L.roomUsed = true;
    ctx.slotFor(a, room, `вызов create_agent_room: ${task}`);   // ответ комнаты — последнее сообщение корневой
    return root.id;
  }

  function act(a, L) {
    const ph = phase(L);
    // субагенты и комната — в разведке и работе, не глубже 2
    if (L.depth < 2 && (ph === 'explore' || ph === 'work')) {
      if (L.kind === 'top' && !L.roomUsed && ph === 'work' && ctx.rnd() < ROOM_PER_TASK / (L.turns * 0.46)
        && ctx.canMother(a, 'agent')) {
        L.waiting.add(callRoom(a, L));
      } else if (L.subs < 3 && ctx.rnd() < (L.kind === 'sub' ? 0.015 : 0.05)) {
        const n = L.kind === 'sub' ? 1 : ctx.rnd() < 0.6 ? 1 : int(2, 3);
        for (let i = 0; i < n && ctx.canMother(a, 'tool'); i++) L.waiting.add(callSub(a, L));
      }
    }
    if (!L.waiting.size) {
      // пачка независимых — в разведке и проверке; в работе почти всегда по одному
      const batch = ph === 'explore' ? (ctx.rnd() < 0.55 ? 1 : int(2, MAX_BATCH)) : ph === 'verify' && ctx.rnd() < 0.2 ? 2 : 1;
      for (let i = 0; i < batch && ctx.canMother(a, 'tool'); i++) L.waiting.add(callTool(a, toolFor(ph)));
    }
    L.turn++;
    if (L.waiting.size) L.state = 'wait';
    else { L.state = 'pause'; L.t = sec(0.5, 1.5); }       // упёрся в границы семьи — просто следующий ход
  }

  // Ребёнок (тул или агент) вернулся: родитель ждёт остальных или начинает следующий ход.
  function returned(parentId, childId) {
    const L = life.get(parentId);
    if (!L || !L.waiting.delete(childId)) return;
    if (!L.waiting.size && L.state === 'wait') { L.state = 'pause'; L.t = sec(0.3, 1.2); }
  }

  function finish(a, L) {
    if (L.kind === 'top') { L.state = 'idle'; return; }
    // отчёт — последним сообщением в своей ленте, и уход; доставит его пересылка (субагенту — эскалацией через
    // умерший create_agent, корневой — ответом комнаты в слот родителя; корневая уносит свою комнату)
    ctx.say(a, [ctx.textChunk(`отчёт ${a.id}: ${ctx.words(int(12, 30))}`)]);
    L.state = 'done';
    const room = L.roomId && ctx.acts.get(L.roomId);
    ctx.kill(room || a);
    returned(L.parent, a.id);
  }

  // висит ли у агента неотвеченный вопрос человеку
  function asking(id) {
    for (const t of ctx.acts.values()) if (t.ask && !t.ask.answered && t.emitter === id) return true;
    return false;
  }

  // --- такт ---
  function step() {
    const dt = ctx.dtSec();
    for (const [id, x] of tools) {
      if (!alive(id)) { tools.delete(id); continue; }
      x.left -= dt;
      // долгий bash стримит вывод в ленту тула — строка раз в секунду
      if (x.a.toolName === 'bash' && x.left > 0 && (x.age = (x.age || 0) + dt) >= x.nextLine) {
        x.nextLine += 1;
        const line = `${ctx.words(int(2, 6))}`;
        if (!x.out) { x.out = ctx.addMessage(x.a, [ctx.textChunk(line)], 'none'); ctx.push(ctx.B.messageAdded(id, ctx.msgRec(x.out))); }
        else {   // склейка ядра: дописан конец текстового чанка (0x021D)
          const piece = '\n' + line, c0 = x.out.chunks[0];
          c0.text += piece;
          ctx.push(ctx.B.messageTextExtended(id, x.out.id, 0, c0.id, piece));
        }
      }
      if (x.left > 0) continue;
      tools.delete(id);
      // итог — последним сообщением в ленте тула; пересылка при смерти унесёт его в слот вызвавшего
      ctx.say(x.a, [ctx.textChunk(`итог ${x.a.toolName}: ${resultOf(x.a.toolName, x.args, x.fail)}`)]);
      if (x.fail) { const L = life.get(x.parent); if (L) L.note = 'error'; }
      ctx.kill(x.a);
      returned(x.parent, id);
    }
    for (const [id, L] of life) {
      const a = ctx.acts.get(id);
      if (!a) { life.delete(id); continue; }
      // спросил человека (ask_user — его подкидывает симулятор, mock-source.js) — ждёт ответа, новый ход не начинает
      if (L.state === 'pause') { if (asking(id)) continue; if ((L.t -= dt) <= 0) speak(a, L); }
      else if (L.state === 'speak') {
        if (a.reply) continue;                           // ещё стримит (поток ответов — mock-source.js)
        if (L.final) finish(a, L); else act(a, L);
      }
    }
  }

  // Активность ушла не своей смертью (комнату убрали, человек что-то стёр): её ждавший родитель не должен висеть.
  function onKill(a) {
    const p = waitOf.get(a.id);
    if (p) { waitOf.delete(a.id); returned(p, a.id); }
    const x = tools.get(a.id);
    if (x) { tools.delete(a.id); returned(x.parent, a.id); }
    const L = life.get(a.id);
    if (L) { life.delete(a.id); if (L.parent && L.state !== 'done') returned(L.parent, a.id); }
  }

  return { begin, wake, step, onKill, has: (id) => life.has(id), debug: () => ({ life, tools }) };
}
