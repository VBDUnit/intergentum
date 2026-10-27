// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ТЕКСТЫ КОММЕНТАТОРА — субтитры режиссёра в режиме «рассказ» (вычитано владельцем 22.10.2026). Данные, не логика: выбирает commentator.js рядом.

   EVENTS — вариации подписей событий по виду сцены: [ru, en]; {a}, {b} — подписи активностей, {tool} — имя тула,
   {n} — число (значение-объект — множественное число по категориям).
   THESES — тезисы о системе: when — условия кадра (commentator.js, frameTags): список вариантов, вариант — список
   признаков, которые все должны быть в кадре; v — формулировки (берётся одна).

   Слово «нода» в субтитрах не встречается — это внутренний термин интерфейса (владелец, 22.10.2026).
   Подписи активностей («Агент 4») подставляются как есть, в именительном падеже, — фразы строятся так, чтобы другой
   падеж не понадобился («адресат {b}», «{a} ↔ {b}»), иначе выходит «пишет Агент 58». */

import { defineTexts } from '../../../core/lang/index.js';

const EV = {
  solo: [
    ['{a} — в работе', '{a} is at work'],
    ['{a} думает над задачей', '{a} is thinking it over'],
    ['{a} что-то пишет в свою ленту', '{a} is writing something into its feed'],
    ['{a}: работа кипит', '{a}: work in full swing'],
    ['{a} занят — лента растёт', '{a} is busy — the feed keeps growing'],
  ],
  soloTool: [
    ['{a} запустил тул {tool}', '{a} launched the {tool} tool'],
    ['{a} вызывает {tool}', '{a} calls {tool}'],
    ['{a} позвал на помощь {tool}', '{a} called {tool} for help'],
    ['{tool} работает — задание дал {a}', '{tool} is working — the task came from {a}'],
    ['{a} ждёт, что ответит {tool}', '{a} waits for {tool} to answer'],
  ],
  brood: [
    ['{a} запустил субагента тулом create_agent', '{a} launched a subagent with the create_agent tool'],
    ['{a} раздаёт задачи — новых агентов: {n}', '{a} hands out tasks — new agents: {n}'],
    ['{a} собирает команду: +{n}', '{a} is building a team: +{n}'],
    [{ one: '{a}: пополнение — {n} новый субагент', few: '{a}: пополнение — {n} новых субагента', many: '{a}: пополнение — {n} новых субагентов', other: '{a}: пополнение — {n} новых субагента' },
      { one: '{a}: reinforcements — {n} new subagent', other: '{a}: reinforcements — {n} new subagents' }],
    ['{a} делегирует: родилось {n}', '{a} delegates: {n} born'],
  ],
  dialog: [
    ['{a} написал — адресат {b}', '{a} wrote — to {b}'],
    ['{a} и {b} переписываются', '{a} and {b} are talking'],
    ['{a} отправил сообщение тулом send_message — адресат {b}', '{a} sent a message with the send_message tool — to {b}'],
    ['{a} ↔ {b}: идёт обмен сообщениями', '{a} ↔ {b}: messages going back and forth'],
    ['Весточка: {a} → {b}', 'A note: {a} → {b}'],
  ],
  link: [
    ['{a} и {b} связаны — могут писать друг другу', '{a} and {b} are linked — they may write to each other'],
    ['{a} вправе писать — адресат {b}', '{a} may write — to {b}'],
    ['Канал {a} → {b} открыт, но пока тихо', 'The {a} → {b} channel is open, but quiet for now'],
    ['{a} и {b} на связи', '{a} and {b} are in touch'],
  ],
  wait: [
    ['{a} ждёт: {b}', '{a} is waiting for {b}'],
    ['{a} ждёт ответа. Ответить должен {b}', '{a} awaits an answer. {b} has to reply'],
    ['{a} на паузе — ждёт, пока ответит {b}', '{a} is on hold until {b} replies'],
    ['Пока {b} не ответит, {a} стоит', 'Until {b} answers, {a} stands still'],
  ],
  crowd: [
    ['Оживление в комнате — активных агентов: {n}', 'Busy room — active agents: {n}'],
    ['В комнате движение — агентов за работой: {n}', 'The room is busy — agents at work: {n}'],
    ['Здесь работают сразу несколько агентов: {n}', 'Several agents at work here at once: {n}'],
    ['Комната гудит — активных: {n}', 'The room hums — active: {n}'],
  ],
  gone: [
    ['А нет, {a} уже всё', 'Oh — {a} is already done'],
    ['{a} закончил — ответ ушёл наверх', '{a} is done — the answer went up the tree'],
    ['{a} уже сдал работу', '{a} has already handed in its work'],
  ],
  bornAgent: [
    ['Родился {a}', '{a} is born'],
    ['Появился новый агент — {a}', 'A new agent appears — {a}'],
    ['{a} только что создан', '{a} has just been created'],
    ['Знакомьтесь: {a}', 'Meet {a}'],
  ],
  bornTool: [
    ['Запущен тул {a}', 'The {a} tool is launched'],
    ['Появился тул {a}', 'The {a} tool appears'],
    ['Пошёл в работу тул {a}', 'The {a} tool gets to work'],
  ],
  guiOnly: [
    ['Система ждёт пользователя', 'The system is waiting for the user'],
    ['Всё готово — ждём первую задачу', 'All set — waiting for the first task'],
    ['Пусто и тихо: напишите задачу в золотой тул', 'Empty and quiet: write a task in the golden tool'],
    ['Здесь пока только вы', 'So far it is just you here'],
  ],
};

const THESES = [
  // активности
  { id: 'T1', when: [['agent'], ['tool']], v: [
    ['Каждый агент и тул здесь — живой чат («активность»)', 'Every agent and tool here is a live chat (an “activity”)'],
    ['Сообщения могут содержать картинки, форматирование, файлы и прочее', 'Messages can hold pictures, formatting, files and more'],
  ] },
  { id: 'T2', when: [['agent']], v: [
    ['Агенту можно написать сообщение прямо посреди работы', 'You can message an agent right in the middle of its work'],
    ['Вмешаться можно в любой момент: просто напишите агенту', 'You can step in at any moment: just write to the agent'],
    ['Когда вы пишете агенту, он думает, что ему пишет GUI-активность', 'When you write to an agent, it thinks the GUI activity is writing'],
  ] },
  { id: 'T3', when: [['agent', 'tool']], v: [
    ['У агента чат — чтобы общаться, а у тула это консоль и лог', 'An agent’s chat is for talking; a tool’s is a console and a log'],
    ['Агент — собеседник, тул — исполнитель: у обоих чат, но разный', 'An agent converses, a tool executes: both have a chat, but different ones'],
  ] },
  { id: 'T4', when: [['agent', 'tool']], v: [
    ['Агенты — тёплые и округлые, тулы — холодные и угловатые', 'Agents are warm and rounded, tools are cool and angular'],
    ['Скругления — у агентов, углы — у тулов. Цвет — тоже подсказка', 'Rounded corners mean agents, sharp ones mean tools. Colour is a hint too'],
  ] },
  { id: 'T5', when: [['beadAgent'], ['beadTool']], v: [
    ['Круглые бусины — бывшие агенты, квадратные — бывшие тулы', 'Round beads are former agents, square ones are former tools'],
    ['Бусина — след завершившейся активности', 'A bead is the trace of a finished activity'],
    ['Завершился — свернулся в бусину. Круглая — был агент, квадратная — тул', 'Finished — curled up into a bead. Round was an agent, square was a tool'],
  ] },
  // почти всё — тул
  { id: 'T6', when: [['birth'], ['kin']], v: [
    ['Создание агента — это тоже тул: create_agent', 'Creating an agent is a tool too: create_agent'],
    ['Субагентов агенты заводят сами — вызовом тула create_agent', 'Agents spawn subagents themselves — by calling the create_agent tool'],
  ] },
  { id: 'T7', when: [['tool']], v: [
    ['Почти всё здесь — вызов тула', 'Almost everything here is a tool call'],
    ['Вызов тула — это просто текст в ленте агента', 'A tool call is just text in the agent’s feed'],
    ['Агенты могут вызывать тулы, тулы тоже могут вызывать тулы', 'Agents can call tools, and tools can call tools too'],
  ] },
  { id: 'T8', when: [['gui']], v: [
    ['Золотой тул — это вы. Ваши действия с точки зрения системы делает он', 'The golden tool is you. To the system, it is the one acting for you'],
    ['Написали сообщение — на деле тул GUI вызвал тул send_message', 'You wrote a message — in fact the GUI tool called the send_message tool'],
  ] },
  { id: 'T9', when: [['gui']], v: [
    ['Интерфейс — тул одного из модулей, и он не обязательный', 'The interface is a tool of one of the modules, and it is optional'],
    ['Золотой тул — это мозг интерфейса, через который вы сейчас смотрите', 'The golden tool is the brain of the interface you are looking through'],
    ['GUI может быть и не один — у каждой комнаты свой', 'There can be more than one GUI — one per room'],
  ] },
  // связи и сообщения
  { id: 'T10', when: [['link']], v: [
    ['Связь агентов — это право на тул send_message: писать только вот этим', 'A link between agents is a right to send_message: write only to these'],
    ['Стрелка — это право общаться. Интерфейс рисует её, когда видит такое право', 'An arrow is a right to talk. The interface draws it when it sees that right'],
    ['Агентов можно соединять стрелками — тогда они общаются сами', 'Connect agents with arrows — and they talk on their own'],
  ] },
  { id: 'T11', when: [['link', 'many']], v: [
    ['Граница между статичным и динамичным графом агентов здесь размыта', 'The line between a static and a dynamic agent graph is blurred here'],
    ['Готовая схема из агентов и живое дерево могут жить в одной системе', 'A fixed agent scheme and a living tree can share one system'],
  ] },
  { id: 'T12', when: [['wait'], ['tool']], v: [
    ['Пока агент работает с тулом, сообщения ему встают в очередь. Её не существует, но она работает', 'While an agent works with a tool, messages to it queue up. The queue does not exist, yet it works'],
    ['Очередь сообщений возникает сама: инференс просто не шлёт то, что после работающего тула', 'The message queue emerges by itself: inference just doesn’t send what comes after a running tool'],
  ] },
  { id: 'T13', when: [['kin'], ['beadAgent'], ['beadTool']], v: [
    ['Завершилась активность — её последнее сообщение уходит первому существующему предку', 'When an activity ends, its last message goes to the nearest ancestor still there'],
    ['Так тулы «отвечают», а субагенты сдают работу. Одна механика на всё', 'That is how tools “answer” and subagents hand in work. One mechanism for all'],
  ] },
  { id: 'T14', when: [['agent']], v: [
    ['Права, роли и скиллы — это просто сообщения в ленте', 'Rights, roles and skills are just messages in the feed'],
    ['Роли и скиллы можно перетащить на агента из палитры', 'Roles and skills can be dragged onto an agent from a palette'],
  ] },
  // комнаты
  { id: 'T15', when: [['room']], v: [
    ['Комната — изолированный контейнер для активностей', 'A room is an isolated container for activities'],
    ['Снаружи комната — тул, а внутри — дерево со своим корнем', 'From outside a room is a tool; inside it is a tree with its own root'],
  ] },
  { id: 'T16', when: [['nestedRoom']], v: [
    ['Комнаты вкладываются друг в друга, как матрёшки', 'Rooms nest inside each other like matryoshka dolls'],
    ['Снаружи и внутри комнаты — одна и та же лента. Поэтому их можно вкладывать', 'Outside and inside a room is the very same feed. That is why rooms nest'],
  ] },
  { id: 'T17', when: [['room']], v: [
    ['Сама система для себя — тоже тул. Может запустить себя в комнате отдельным процессом', 'To itself, the system is a tool too. It can launch itself in a room as a separate process'],
  ] },
  // устройство
  { id: 'T18', when: [['always']], v: [
    ['Система построена из микроядра и модулей', 'The system is built from a microkernel and modules'],
    ['Модули в основном общаются с ядром, гораздо реже — между собой', 'Modules mostly talk to the kernel, much more rarely to each other'],
    ['Тулы в системе регистрируются модулями', 'Tools in the system are registered by modules'],
    ['Микроядро и модули — фундамент системы, а тулы и агенты — её главная часть', 'The microkernel and modules are the foundation; tools and agents are the heart of it'],
  ] },
  { id: 'T19', when: [['many']], v: [
    ['Многое здесь не запрограммировано в лоб, а возникает само — как экосистема', 'Much here is not coded head-on but emerges by itself — like an ecosystem'],
    ['Слаженная работа модулей эмерджентно создаёт функции, например, вызов тулов и очередь сообщений', 'Modules working together give rise to features such as tool calls and the message queue'],
  ] },
  { id: 'T20', when: [['birth'], ['kin']], v: [
    ['Первые агенты по умолчанию — прорабы: сами решают, кого позвать и с какой ролью', 'By default the first agents are foremen: they decide whom to call and with which role'],
    ['Прораб раздаёт задачи субагентам — и следит, чтобы сошлось', 'The foreman hands out tasks to subagents — and makes sure it all adds up'],
  ] },
  { id: 'T21', when: [['agent']], v: [
    ['Каждому агенту можно дать свою модель и свои параметры', 'Each agent can get its own model and its own settings'],
    ['Локальные и облачные модели работают здесь бок о бок', 'Local and cloud models work side by side here'],
  ] },
  { id: 'T22', when: [['agent']], v: [
    ['Длинный контекст сжимается сам', 'A long context compresses itself'],
    ['Чтобы агент не зациклился, за ним присматривает отдельный модуль', 'A separate module keeps an eye on agents so they don’t loop'],
  ] },
  { id: 'T23', when: [['many']], v: [
    ['Модуль бюджетов может рассчитывать токены и деньги и просить агентов быть экономнее', 'The budget module can count tokens and money and ask agents to be thriftier'],
  ] },
  { id: 'T24', when: [['always']], v: [
    ['Вся система сделана на голой стандартной библиотеке Питона. Скачал и запустил', 'The whole system runs on bare Python standard library. Download and run'],
    ['Система работает из коробки и не требует зависимостей', 'The system works out of the box with no dependencies'],
  ] },
  // мультимодальность
  { id: 'T25', when: [['media']], v: [
    ['Мультимодальный контент здесь работает нативно: в сообщениях текст и байты рядом', 'Multimodal content works natively here: text and bytes sit side by side in messages'],
    ['Картинки, звук, 3D и документы могут жить в ленте рядом с текстом', 'Pictures, sound, 3D and documents can live in the feed next to text'],
  ] },
  { id: 'T26', when: [['media']], v: [
    ['Модель не умеет картинки? Система сама найдёт, во что их сконвертировать', 'The model can’t read pictures? The system finds what to convert them into'],
    ['Ядро не знает типов контента — это знают модули. Нет модуля — нет и типа', 'The kernel knows no content types — modules do. No module, no type'],
  ] },
  // время
  { id: 'T28', when: [['always']], v: [
    ['Мир агентов можно поставить на паузу и отмотать назад', 'The world of agents can be paused and rewound'],
    ['Состояние системы пишется как видео: опорные кадры и изменения', 'System state is recorded like video: key frames and changes'],
  ] },
  { id: 'T29', when: [['always']], v: [
    ['Состояние системы передаётся в интерфейс непрерывным потоком', 'System state flows into the interface as a continuous stream'],
    ['Трансляция состояния системы в интерфейс сделана в специальном экономичном формате', 'System state is streamed to the interface in a special lean format'],
  ] },
  // сам граф
  { id: 'T30', when: [['many']], v: [
    ['Граф всё время перестраивается, но то, на что вы смотрите, стоит на месте', 'The graph keeps rearranging, yet what you look at stays put'],
    ['Активности плавно выравниваются под шумок — пока вы двигаете камеру', 'Activities quietly line up while you move the camera'],
  ] },
  { id: 'T31', when: [['many']], v: [
    ['Чтобы активности не налезали друг на друга, тут свой маленький физический движок', 'A small physics engine keeps activities from piling onto each other'],
  ] },
  { id: 'T32', when: [['small']], v: [
    ['Вдалеке карточки упрощаются — как модели в играх', 'Far away, cards get simpler — like models in games'],
    ['Мелкое рисуется проще: интерфейс выдерживает десятки тысяч активностей', 'Small things are drawn simpler: the interface copes with tens of thousands of activities'],
  ] },
  { id: 'T33', when: [['link'], ['wait']], v: [
    ['3D-линии с размытием — двумерные картинки штрихов, правильно расставленные в кадре', 'Blurred 3D lines are flat stroke pictures placed just right in the frame'],
    ['Боке-размытие штрихов — просто разные варианты плоских картинок', 'The bokeh on the strokes is just a set of flat pictures'],
  ] },
  { id: 'T34', when: [['calm']], v: [
    ['Когда ничего не меняется, интерфейс почти не тратит ресурсы', 'When nothing changes, the interface spends almost nothing'],
    ['Ничего не происходит — и кадров почти нет: экономия', 'Nothing happens — and there are almost no frames: savings'],
  ] },
  { id: 'T35', when: [['kin', 'many']], v: [
    ['Субагентов можно располагать справа от родителя или под ним — кнопка сверху', 'Subagents can sit to the right of their parent or below it — there’s a button at the top'],
  ] },
];

// таблица текстов: ev_<вид>_<k>, th_<id>_<k>
const table = {};
for (const [kind, list] of Object.entries(EV)) list.forEach(([ru, en], k) => { table[`ev_${kind}_${k}`] = { ru, en }; });
for (const th of THESES) th.v.forEach(([ru, en], k) => { table[`th_${th.id}_${k}`] = { ru, en }; });
const keys = defineTexts('commentary', table);

// → { вид: [ключ] }
export const EVENT_KEYS = Object.freeze(Object.fromEntries(Object.entries(EV).map(([kind, list]) => [kind, list.map((_, k) => keys[`ev_${kind}_${k}`])])));
// → [{ id, when, keys: [ключ] }]
export const THESIS_LIST = Object.freeze(THESES.map((th) => Object.freeze({ id: th.id, when: th.when, keys: th.v.map((_, k) => keys[`th_${th.id}_${k}`]) })));
