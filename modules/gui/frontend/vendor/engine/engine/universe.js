// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · universe.js — ВСЕЛЕННАЯ (слой A). SoA-буферы, силы, релаксация, тик.
   Ни DOM, ни времени стены, ни Math.random. Worker-отделима by design.
   M1: force-based раскладка — притяжение к слоту справа от родителя + пружины рёбер +
   отталкивание соседей + удержание комнаты у полки. Никаких фазовых автоматов.
   Grid/сон/rebasing/герметичные комнаты — M2/M6. */
(function (Graph) {
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  if (Graph.__loaded_universe) { console.warn('[Intergentum] модуль universe: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_universe = 1;

  // КОНФИГ — у ЭКЗЕМПЛЯРА (this.cfg), не у страницы: модульного CFG нет.

  // классы тела (числом, не строкой): 0 gui-портал, 1 агент, 2 тул, 3 узелок, 4 комната
  // G1 · CLS.GHOST БОЛЬШЕ НЕ ИСПОЛЬЗУЕТСЯ (GHOSTS_PLAN §2.1): узелок — не класс, а геометрия.
  // Рендер различает точку/плашку по morph (0..1), форму — по subcls. Вселенная про узелки не знает.
  // Нумерацию НЕ меняем (слот 3 остаётся дырой) — ренумерация сломала бы существующие ссылки.
  const CLS = { GUI: 0, AGENT: 1, TOOL: 2, GHOST: 3, ROOM: 4 };

  function Universe(cap, ctx) {
    cap = cap || 1024;
    // КОНТЕКСТ МИРА (06.10.2026, движок-компонент): конфиг, счётчики скоупов, приборы — свои у каждой Вселенной.
    // Без контекста — контекст по умолчанию страницы (Graph.CONFIG / Graph.SCOPE): так живут стенды и лаборатория.
    // Движок всегда передаёт свой ({ cfg: Graph.makeConfig(), scope: Graph.makeScope() }).
    ctx = ctx || {};
    this.cfg = ctx.cfg || Graph.CONFIG;
    this.scope = ctx.scope || Graph.SCOPE;
    this.stats = {};   // приборы мира: relax, stab, stab2, stab3, reframe, director, input, poolAudit, lastDump, …
    this.cap = cap;
    this.count = 0;
    this.freelist = [];
    this._reap = [];         // M6·NaN П-3: reap-очередь — ПАРЫ (idx,gen) флат-буфером. При drainReap старые пары (gen мисматч) — выбрасываются

    const F = () => new Float32Array(cap);
    const I = () => new Int32Array(cap);
    this.posX_fact = F(); this.posY_fact = F(); this.velX_fact = F(); this.velY_fact = F();
    // МИРОВАЯ СКОРОСТЬ ЗАЛОЧЕННЫХ.
    // Пин ведётся ОДНОЙ пружиной в мировом пространстве вместо цепочки локальных — иначе
    // скорости всех комнат цепочки складываются и тащат его (ЗАМЕР: собственный путь пина = 0,
    // а комнаты прошли 104 и 65 px за секунду — пин уехал на 80 px).
    // ЛИШНЯЯ ИЗ ДВУХ СКОРОСТЕЙ ОБНУЛЯЕТСЯ КАЖДЫЙ КАДР: у незалоченного — мировая,
    // у залоченного — локальная. Поэтому конвертация скоростей НЕ НУЖНА и флаг «был запинен»
    // НЕ НУЖЕН: состояние не может устареть, оно пересоздаётся каждый кадр.
    this.worldVelX_fact = F(); this.worldVelY_fact = F();
    // Потерянная при округлении часть шага пружины. Геометрия читает только факт.
    this._carryX = F(); this._carryY = F();
    // СНИМОК мировой позиции пина, взятый ДО того как сдвинулся хоть один факт в этом кадре.
    // float64: это точка отсчёта для восстановления, её округлять нельзя.
    this.pinSnapX_fact = new Float64Array(cap); this.pinSnapY_fact = new Float64Array(cap);
    this.sizeW_fact = F(); this.sizeH_fact = F(); this.tgtW_target = F(); this.tgtH_target = F();
    this.opacity_fact = F(); this.tgtOpacity_target = F();
    this.morph_fact = F(); this.tgtMorph_target = F();
    // G1 · узелки. glow — opacity СПРАЙТА ореола, свой отдельный канал; в DOM множится на opacity тела
    // (вложенные div) → ореол ФИЗИЧЕСКИ не может быть ярче самого узелка. GHOSTS_PLAN §3.3.
    this.glow_fact = F(); this.tgtGlow_target = F();
    // Любая запись факта или цели вида возвращает тело в расчёт до полного совпадения.
    // Байт на слот сохраняет порядок индексов, в том числе у очереди удаления.
    this._appearancePending = new Uint8Array(cap);
    this.roomBoundsDirty = new Uint8Array(cap);   // изменился вклад нод в рамку комнаты
    this._stepPins = [];   // индексы пинов в порядке снимка, используются только внутри такта
    // G1 · личный отступ тела для раскладки, в OWN-units тела. Заменяет глобальные CFG.colGap/rowGap:
    // halfSpanX = (tgtW/2 + padX) × ownScale. Узелок жрёт меньше места чем нода. GHOSTS_PLAN §0/§6.
    this.padX = F(); this.padY = F();
    this.mass = F();
    this.hue = F(); this.chroma = F();
    this.flags = new Uint8Array(cap);      // бит0 = alive
    this.cls = new Uint8Array(cap);
    this.subcls = new Uint8Array(cap);     // G1 · 0 агент (круг, тёплый ореол) · 1 тул (квадрат, холодный). Неизменен от рождения
    // СТАБИЛИЗАЦИЯ · пин: «эта нода обязана стоять». 0 — нет, иначе ВЕС в усреднении смещений.
    // Float32: вес — величина НЕПРЕРЫВНАЯ и без потолка. Был Uint8Array — всего 0..255,
    // причём большое число при записи МОЛЧА переполнялось в ноль, то есть в «пина нет».
    // Вход движка стабилизации; кто ставит — не его дело (ручной тоггл сейчас, автоматизация потом).
    this.pinned = new Float32Array(cap);
    this.bucket = new Uint8Array(cap);     // G3 · индекс в LUT фазы wiggle (структурная константа между событиями)
    this.domSlot = I(); this.parentIdx = I();
    this.roomIdx = I();                    // членство в комнате (-1 корень)
    // G1 · сколько ПРЯМЫХ детей с opacity > LIVING_CHILD_THRESHOLD. Инвариант: узелок стоит пока >0,
    // гаснет когда 0. ТОЛЬКО локально — никаких обходов вверх по цепочке. Каскад растворения
    // волной от кончика к опоре вытекает из этого правила сам. GHOSTS_PLAN §9.
    this.livingChildCount = I();
    // БУСИНЫ ВНЕ УКЛАДКИ. memberKids — сколько ПРЯМЫХ детей-участников укладки
    // (тел без F_FLOAT, комнаты — всегда участники). Пишет ТОЛЬКО демиург (разрешение членства, рождение комнаты, реап);
    // правило участника: «нода ∨ memberKids > 0». floatHome — место парящей бусины: смещение от родителя в его метрике
    // (фактовая лента: пишется в скоупе факта при входе в парение, читается законом парения).
    this.memberKids = I();
    // МЕСТО ПАРЯЩЕЙ — В МЕТРИКЕ РОДИТЕЛЯ, по осям укладки (D — вдоль глубины, C — вдоль сиблингов), а не мировым смещением:
    //   D — от нарисованной грани родителя (K = 1) или от его центра (K = 0); C + F × (поперечный размер родителя − ghost).
    //   Размер родителя — ФАКТ (то, что нарисовано): родитель растёт/сжимается — бусина едет за гранью. Оси от ориентации
    //   не зависят — переключение места не пересчитывает. Пишет только set_float_home (скоуп факта).
    this.floatHomeD_fact = F(); this.floatHomeC_fact = F(); this.floatHomeF_fact = F(); this.floatHomeK_fact = F();
    // ОТОРВАННЫЕ НОДЫ. detached: 1 — нода оторвана (укладчик место резервирует, но её
    // цель не пишет). Пишет ТОЛЬКО демиург (команда setDetached, смерть, освобождение). detP*_target — МЕСТО: мировая цель
    // ноды (слоты впечены — мировые единицы). Едет только с НАСТОЯЩИМИ сдвигами своей корневой комнаты (их ловит такт сам —
    // см. демиург, «ОТОРВАННЫЕ НОДЫ») и со сдвигом мира (global_move_world). Двери — detached_save_target /
    // detached_restore_target / detached_shift_target, только в скоупе целей. detPlaceKnown = 0 — место ещё не снято (первый такт отрыва).
    // БЫЛО (первая версия, 15.10.2026): место относительно тела комнаты. Замер: стаб. 1 двигает якорь комнаты, гася сдвиг
    // укладки у пинов, — оторванную, которую укладка не двигала, утаскивало на сотни px за десяток перекладок.
    this.detached = new Uint8Array(cap);
    this.detPlaceKnown = new Uint8Array(cap);
    this.detPX_target = F(); this.detPY_target = F();
    this.depthFromLive = I();              // G3 · рёбер до ближайшего живого предка (волна вдоль цепочки)
    this.childOrder = I();                 // G3 · порядковый номер среди сиблингов (куст светлячков)
    // M4a: связный список детей — источник истины порядка сиблингов. НЕ полагаться на индексы:
    // freelist переиспользует, «порядок = порядок индексов» тихо ломается (баг-в-засаде).
    // Ленты Вселенной (свойство тел), ведёт Демиург на spawn/kill; законы не интерпретируют.
    this.firstChild  = new Int32Array(cap).fill(-1);
    this.lastChild   = new Int32Array(cap).fill(-1);
    this.nextSibling = new Int32Array(cap).fill(-1);
    this.prevSibling = new Int32Array(cap).fill(-1);
    this.slotDX_target = F(); this.slotDY_target = F();  // целевой офсет от родителя (слот)
    this.anchorX_target = F(); this.anchorY_target = F();// якорь полки (для комнат)
    // УКЛАДОЧНЫЕ — копия целей В ТОЙ ЖЕ ФОРМЕ: слот от tidy-родителя,
    // якорь корня. Пишет ТОЛЬКО снимок после укладчика (и rebase, сдвигая мир целиком). Читает ТОЛЬКО
    // стравливание. Напряжение = цель − укладочная; считается в мировых через walkChainToWorld(KIND.LAYOUT).
    this.laidSlotDX_layout = F(); this.laidSlotDY_layout = F();
    this.laidAnchorX_layout = F(); this.laidAnchorY_layout = F();
    // ЗАПРОС СТРАВЛИВАНИЯ — вход, как pinned: доля 0..1, 0 = запроса нет. Кладёт демиург/HUD в любой момент,
    // исполняет скоуп целей и снимает. relaxList — кого исполнять (не сканировать мир), как intentList.
    this.relaxFrac_input = F();
    this.relaxList = [];
    // КОРОБКА (план 1.1) — ЕДИНСТВЕННОЕ, что раскладка читает про размер.
    // Место, которое тело ЗАНИМАЕТ; sizeW/sizeH — что РИСУЕТСЯ, tgtW/tgtH — куда едет
    // рисуемое. Раскладке оба визуальных размера НЕДОСТУПНЫ.
    // Убита цепочка приоритетов reserve→tgt→size→100 (П-1 списка похорон): кто пишет
    // коробку — тот и решает, единственный источник, без фолбеков в раскладке.
    this.boxW_target = F(); this.boxH_target = F();
    // 1.5 · ВИЗУАЛЬНЫЙ МАСШТАБ ТЕЛА = произведение масштабов охватывающих комнат (0.5 на уровень).
    // Единственный носитель множителя вложенности: раскладка умножает на него коробки и пады
    // (масштаб ВПЕЧЁН в геометрию), рендер — кегль, толщины, радиусы, размер узелка.
    // Матрицы комнат после этого — ЧИСТАЯ ТРАНСЛЯЦИЯ (sx ≡ 1): множителя в них нет.
    // Пишется в _refreshPads (холодный путь перекладки), читается всеми.
    this.rscale = F();
    // M6 · frameLX/Y — «где interior root КОМНАТЫ стоит внутри её рамки» (локальные коорды, от верхне-левого угла
    // рамки). Нужен потому что скалярный tgtW/H НЕ восстанавливает якорь при асимметричном экстенте:
    // stackRootRooms кладёт корень в anchorY = cum + frameLY (не cum + h/2). Обновляется в _updateRoomReserves.
    this.frameLX_target = F(); this.frameLY_target = F();
    // 2G · ФАКТ-рамка комнаты: производная от фактических позиций/размеров членов (пишет демиург
    // каждый тик). У контейнера нет собственной плоти — факт габарита НЕ лерпит, он следует за телами
    // с их скоростью. tgt* остаётся ПРОГНОЗОМ для родительского tidy; рисуем — ФАКТ.
    this.factLX_fact = F(); this.factLY_fact = F(); this.factW_fact = F(); this.factH_fact = F();
    // M6·NaN П-3 контракт идентичности: gen[i] инкремент НА КАЖДОЕ alloc(i) — старые пары (idx,gen) в reap-очереди видят мисматч. inFree — защита от двойного free.
    this.gen = new Int32Array(cap);
    this.inFree = new Uint8Array(cap);
    this._priorityReason = null;
    this._raised = [];                 // [индекс, поколение] по порядку захватов
    this._returns = new Map();         // завершения до первой покрывающей перекладки
    this._layoutPriority = new Set();  // действует только внутри расчёта целей
    this._prioIdx = -1; this._prioGen = -1;   // приоритетное тело (последнее тронутое), см. set_priority_body
    // ПОРЯДОК КОРНЕВЫХ КОМНАТ (решение автора 05.10.2026) — явное состояние коллекции, не производное от геометрии.
    // Спаун — в конец; Director на up после перемещения — перестановка; бекенд — той же дверью set_root_order.
    this.rootOrder = [];

    // M6·C этап 1 — матричный кэш комнат (pull через matGen[r]).
    // matGen[r] инкрементится при движении/структурной перекладке комнаты; math.getRoomMatrix сравнивает сумму вдоль
    // цепи roomIdx с кэшированной — мисматч → пересборка. Не push (родитель не бегает по детям) — pull.
    this.matGen = new Int32Array(cap);
    this.matCachedChain = new Int32Array(cap);
    this.matSx = new Float32Array(cap);
    this.matTx = new Float32Array(cap);
    this.matTy = new Float32Array(cap);
    // Скрэтчи для math.getRoomMatrix/toWorld/toLocal (без аллокаций в горячем пути).
    this._mScratch0 = { sx: 1, tx: 0, ty: 0 };
    this._mScratch1 = { sx: 1, tx: 0, ty: 0 };

    // рёбра
    this.edgeSrc = new Int32Array(64);
    this.edgeDst = new Int32Array(64);
    this.edgeRest = new Float32Array(64);
    this.edgeKind = new Uint8Array(64);    // 0 активное · 1 приглушённое
    this.edgeCount = 0;
    this.edgeCap = 64;
    this.edgeFree = [];      // тумбстоуны рёбер (после kill) — переиспользуются addEdge, edgeCount не пухнет
    this.edgeIncoming = null;
    this.edgeIndexDirty = true;
    this.emitterModes = new Map();

    // ПОРЯДОК ОБХОДА «РОДИТЕЛИ РАНЬШЕ ДЕТЕЙ» (топологический). Цель ребёнка = ПОЗИЦИЯ РОДИТЕЛЯ + слот,
    // поэтому обход по индексу слота давал ребёнку УСТАРЕВШУЮ позицию родителя, если индекс родителя
    // больше: звено отставало на кадр, а при движении родителя каждый кадр — отставало хронически.
    // Дефект был пойман на вложенной комнате (тело 13, родитель 20): факт 179 при цели 159, разрыв 20 px,
    // и стабилизатор этот уже уехавший факт УЗАКОНИВАЛ — отсюда дрейф пина при нулевой невязке прибора.
    this._order = new Int32Array(cap);
    this._orderRank = new Int32Array(cap);
    this._byParent = (a, b) => this._orderRank[a] - this._orderRank[b];
    this._orderSeen = new Uint8Array(cap);
    this._orderStack = new Int32Array(cap);
    this._orderN = 0;
    this._orderDirty = 1;
    this.orderVersion = 0;

    // ОСТАТКИ ВЫПИЛЕННОЙ ФИЗИКИ УДАЛЕНЫ: силы (forceX/forceY),
    // подвижность (mobility — множитель фовеального трения), позиционная развязка MTV (sepX/sepY),
    // флаг перекрытия (overlap), временные счётчики детей (_ccount/_cidx) и hash-grid соседей.
    // Никто из них не читался: цели задаёт укладка, факт ведёт пружина, сил в движке нет.
    // Причина чистки, помимо порядка: забытая лента в реестре роста уже стоила NaN на 10k тел.

    this.dirty = new Int32Array(cap);
    this.dirtyN = 0;
    // M2: сон/пробуждение + активность
    // 0 — локальную пружину нужно посчитать, 1 — достигла цели в этом
    // такте, 2 — с прошлого такта осталась на месте. Запись любого входа
    // обнуляет счётчик. Пины идут по мировому снимку и не засыпают здесь.
    this.settle = new Int32Array(cap);
    // РК · смерть комнаты: событийные счётчики членства (пишет только демиург, контракт СМЕРТЬ_КОМНАТЫ)
    this.memberLive = new Int32Array(cap);   // живые АКТИВНОСТИ-члены (носители F_ACT_LIVE)
    this.memberTotal = new Int32Array(cap);  // живые ТЕЛА-члены (flags&1), включая узелки
    this.activeCount = 0;                   // бодрствующих тел (для idle-дросселя)
    this._tickNo = 0;
    this._checksum = 0;
    this._nanGuard = true;    // дев: первое NaN-тело → стоп симуляции + консоль (в прод выключить)
    this._halted = false;

    // M6 · NaN-охота: кольцевой буфер последних K событий жизненного цикла (spawn/free/reap).
    // Свидетель для дампа: кто занимал этот индекс до текущего жильца и когда съехал.
    this._lcCap = 128; this._lcHead = 0;
    this._lc = new Array(this._lcCap);
    for (let k = 0; k < this._lcCap; k++) this._lc[k] = null;

    // M6 · пофазовая финитность. Флаг + буфер имени последней успешной фазы —
    // при первом NaN называет фазу-производителя.
    this._phaseCheck = true;
    this._phaseName = 'init';

    // M6 · структурные ассерты жизненного цикла. Раз в N тиков — цепи parentIdx/roomIdx
    // не должны указывать на мёртвые индексы; при reap ссылок на убиваемого быть не должно.
    this._lifecycleAssert = false;  // OFF в живом кадре, ON в headless-регрессе (через engine.universe._lifecycleAssert = true)
    this._lifecycleEvery = 16;

    // НАМЕРЕНИЯ. Команды НЕ пишут ни целей, ни факта — они
    // кладут НАМЕРЕНИЕ, а скоуп целей и скоуп факта его читают и каждый ставит СВОЁ.
    // Мгновенность (стартовое состояние новорождённого, резкая вспышка ореола при смерти)
    // выражается именно так, а не прямой записью. Намерение — СТРУКТУРНАЯ лента, под запрет
    // прямого доступа не попадает (§2.2).
    //   0 — нет; 1 — родилась нода (узелком); 2 — родилась комната;
    //   3 — смерть развёрнутой ноды (схлоп в узелок + вспышка); 4 — вспышка без схлопа;
    //   5 — разворот узелка в ноду; 6 — растворение (цель прозрачности в ноль);
    //   7 — отмена растворения (узелок снова значим).
    this.intentKind = new Uint8Array(cap);
    this.intentX = new Float64Array(cap); this.intentY = new Float64Array(cap);
    this.intentW = new Float64Array(cap); this.intentH = new Float64Array(cap);
    // ЭМИТТЕР НАМЕРЕНИЯ «родился» — СВЯЗЬ, А НЕ СНИМОК (замер Э12).
    // Было: spawn копировал позицию родителя ЧИСЛОМ в intentX/Y. Пока такт доходил до скоупа
    // факта, родитель уезжал пружиной, и новорождённый садился туда, где родитель БЫЛ.
    // Замер Э12: промах ТОЖДЕСТВЕННО равен уезду родителя (расхождение 0.0px на 76 из 76,
    // худшее 8.7px). Стало: хранится ИНДЕКС эмиттера, позиция берётся в момент применения.
    // −1 — эмиттера нет (старт берётся из intentX/Y: локальный нуль своей комнаты или spec.x/y).
    this.intentEmitter = new Int32Array(cap).fill(-1);
    this.intentList = [];     // кого применять в этом тике (чтобы не сканировать весь мир)

    // ══════════════ АТРИБУТЫ РЕСАЙЗА (как в WinForms) ══════════════
    // Свойства ТЕЛА, а не состояние жеста. Минимум/максимум — в ЛОГИЧЕСКИХ единицах тела
    // (тех же, в каких хранятся sizeW/sizeH), не в экранных — иначе пределы менялись бы от зума.
    // 0 в max = «потолка нет»: свежий слот обнулён и сразу означает «без ограничения».
    this.canResize = new Uint8Array(cap);
    this.resizeMinW = new Float32Array(cap); this.resizeMinH = new Float32Array(cap);
    this.resizeMaxW = new Float32Array(cap); this.resizeMaxH = new Float32Array(cap);
    // ПРОПОРЦИЯ РЕСАЙЗА (12.10.2026): 0 — свободно; > 0 — своя (ширина / высота); −1 — та, что была при хвате
    this.resizeAspect = new Float32Array(cap);

    // ═══════════════ INSTANT-СЛОЙ: РУЧНОЕ МЕСТО НОДЫ ═══════════════
    // Отдельный слой ПОВЕРХ укладки и стабилизации: когда режим включён, место и размер
    // ноды задаются НАПРЯМУЮ и перекрывают всё, что посчитали укладчик и стабилизатор.
    // Величины СТРОГО в МИРОВЫХ координатах; x,y — ЦЕНТР ноды (закон проекта).
    //
    // Это РУЧКА, а не поведение: слой ничего не знает ни о жестах, ни о мыши, ни о том,
    // зачем его дёрнули. Кто и когда его включает — дело вышестоящих слоёв.
    //
    // ФЛАГ ОТДЕЛЬНОЙ ЛЕНТОЙ, а не «ноль = выключено»: координаты бывают отрицательными
    // и законно нулевыми (корневые комнаты штатно уходят в отрицательный Top).
    this.instant_node_mode = new Uint8Array(cap);
    // Указание можно снять и вернуть между двумя обходами. Место в списке
    // остаётся за индексом до уплотнения, само указание живёт до сброса.
    this._instantListed = new Uint8Array(cap);
    this._instantGen = new Int32Array(cap);
    this._instantDirty = false;
    this.instantList = [];                  // кого исполнять (как relaxList) — шаги instant не сканируют мир
    this.instant_world_node_x = new Float32Array(cap);
    this.instant_world_node_y = new Float32Array(cap);
    this.instant_world_node_width = new Float32Array(cap);
    this.instant_world_node_height = new Float32Array(cap);

    // СИМУЛИРОВАННОЕ ВРЕМЯ (секунды, накапливается в скоупе факта) — ЕДИНСТВЕННЫЙ источник
    // расписания отложенных событий. До реформы расписание шло в ТИКАХ при фиксированном шаге
    // 1/60; с реальным dt тик больше не равен 1/60 секунды, и «60 тиков» перестало быть секундой
    // (под дросселем — тридцать секунд). Детерминизм сохранён: headless-прогон даёт свой фиксированный dt.
    this.timeSec = 0;
  }
  Universe.CLS = CLS;
  // биты flags: 0=alive, 1=asleep, 2=dying (метка от Демиурга: «цель=гашение, автореап при сходимости»)
  // G1 · 3=no-mtv (тело не расталкивает соседей — узелки лёгкие), 4=resizing (пользователь тянет за угол).
  // Физика читает ФЛАГИ, НЕ класс — инвариант §0 GHOSTS_PLAN держится.
  const F_ALIVE = 1, F_SLEEP = 2, F_DYING = 4, F_NO_MTV = 8, F_RESIZING = 16, F_ACT_LIVE = 32, F_DISSOLVE = 64;
  // F_FLOAT (128, последний свободный бит) — тело НЕ участник укладки: парящая бусина.
  // Коробки у неё нет (0×0), слот 0, укладка / рамка комнаты / стабилизация её не видят. Пишет ТОЛЬКО демиург.
  const F_FLOAT = 128;
  // бит 64 (F_BIRTHING) умер на подэтапе 1.2: резерв места под новорождённого теперь —
  // сама коробка (boxW/boxH нодовые с рождения), отдельного состояния не требуется.
  Universe.F_ALIVE = F_ALIVE; Universe.F_SLEEP = F_SLEEP; Universe.F_DYING = F_DYING;
  Universe.F_NO_MTV = F_NO_MTV; Universe.F_RESIZING = F_RESIZING; Universe.F_ACT_LIVE = F_ACT_LIVE; Universe.F_DISSOLVE = F_DISSOLVE; Universe.F_FLOAT = F_FLOAT;

  // Возврат ячейки из свободного списка и повторный запуск после clear.
  // До публикации нового поколения очищаем каждую группу в своём скоупе.
  // У новой ячейки все числовые ленты изначально нулевые.
  function resetReusedSlot(u, i) {
    const S = u.scope;
    S.targets++;
    try {
      u.set_target_slot(i, 0, 0); u.set_target_anchor(i, 0, 0);
      u.set_target_size(i, 0, 0); u.set_target_box(i, 0, 0); u.set_target_frame_origin(i, 0, 0);
      u.set_target_opacity(i, 0); u.set_target_morph(i, 0); u.set_target_glow(i, 0);
      u.set_detached_target(i, 0, 0);
      S.layoutWrite++;
      try { u.set_layout_slot(i, 0, 0); u.set_layout_anchor(i, 0, 0); }
      finally { S.layoutWrite--; }
    } finally { S.targets--; }
    S.fact++;
    try {
      u.set_fact_pos(i, 0, 0); u.set_fact_vel(i, 0, 0); u.set_fact_world_vel(i, 0, 0);
      u.set_fact_pin_snap(i, 0, 0); u.set_fact_size(i, 0, 0); u.set_fact_frame(i, 0, 0, 0, 0);
      u.set_fact_opacity(i, 0); u.set_fact_morph(i, 0); u.set_fact_glow(i, 0);
      u.set_float_home(i, 0, 0, 0, 0);
    } finally { S.fact--; }
  }

  Universe.prototype.alloc = function () {
    if (this.scope.targets || this.scope.fact)
      throw new Error('[Intergentum] Рождение во время изменения координат');
    this._orderDirty = 1;      // структура дерева меняется → порядок обхода пересобрать
    let i;
    if (this.freelist.length) i = this.freelist.pop();
    else { i = this.count++; if (i >= this.cap) this._grow(); }
    this.detached[i] = 0;
    if (this.gen[i]) resetReusedSlot(this, i);
    this.detPlaceKnown[i] = 0;
    this.inFree[i] = 0;
    this.gen[i] = (this.gen[i] | 0) + 1;   // П-3: новый жилец — новая версия
    this.matGen[i] = (this.matGen[i] | 0) + 1;   // C·этап1: новая матрица (для комнат — реальная, для тел не важно)
    this.matCachedChain[i] = -1;                 // -1 никогда не совпадёт с суммой chain (int32) → первое чтение всегда пересчитывает
    this.flags[i] = 1;                       // alive, awake
    this._appearancePending[i] = 1;
    this.domSlot[i] = -1; this.parentIdx[i] = -1; this.roomIdx[i] = -1;
    this.firstChild[i] = -1; this.lastChild[i] = -1;
    this.nextSibling[i] = -1; this.prevSibling[i] = -1;
    this.mass[i] = 1; this.settle[i] = 0;
    this.memberLive[i] = 0; this.memberTotal[i] = 0;   // РК · чистые счётчики членства
    this.relaxFrac_input[i] = 0;
    this.rscale[i] = 1;
    this.padX[i] = 0; this.padY[i] = 0;
    this.subcls[i] = 0; this.bucket[i] = 0; this.pinned[i] = 0;
    this.canResize[i] = 0;
    this.resizeMinW[i] = 0; this.resizeMinH[i] = 0; this.resizeMaxW[i] = 0; this.resizeMaxH[i] = 0; this.resizeAspect[i] = 0;
    this.instant_node_mode[i] = 0;
    this.instant_world_node_x[i] = 0; this.instant_world_node_y[i] = 0;
    this.instant_world_node_width[i] = 0; this.instant_world_node_height[i] = 0;
    this.livingChildCount[i] = 0; this.depthFromLive[i] = 0; this.childOrder[i] = 0;
    this.memberKids[i] = 0;
    this._recordLC('spawn', i);
    return i;
  };
  Universe.prototype.free = function (i) {
    if (this.inFree[i]) return;   // П-3: двойной free запрещён
    if (this.instant_node_mode[i]) this.instant_reset_node_place(i);
    this._returns.delete(i);
    this._layoutPriority.delete(i);
    this._orderDirty = 1;
    // M6·NaN: обнулить цепи (не оставлять мусорные ссылки), чтобы чужие обходы видели -1, а не бывшего соседа.
    this.parentIdx[i] = -1; this.roomIdx[i] = -1;
    this.firstChild[i] = -1; this.lastChild[i] = -1;
    this.nextSibling[i] = -1; this.prevSibling[i] = -1;
    this.flags[i] = 0;
    this.inFree[i] = 1;
    this.freelist.push(i);
    this._recordLC('free', i);
  };

  // ═══════════════════════════════════════════════════════════════════════════════════════
  //  ДОСТУП К КООРДИНАТНЫМ ЛЕНТАМ — ЕДИНСТВЕННЫЕ ДВЕРИ
  //  Прямое обращение к лентам запрещено всему
  //  остальному коду; здесь — единственное место, где имена лент вообще упоминаются.
  //  set_* первым делом проверяет скоуп и БРОСАЕТ ИСКЛЮЧЕНИЕ, если вызван не оттуда.
  //  get_* проверок не делает — но существует, чтобы в коде не осталось имён лент
  //  (это и делает ручное переименование лент §2.5 работающей страховкой).
  // ═══════════════════════════════════════════════════════════════════════════════════════

  // Цели пишутся ТОЛЬКО в скоупе целей и ТОЛЬКО когда скоуп факта закрыт.
  // СКОУП REBASE (решение автора): открыт → взаимное исключение соседей снято, свой скоуп обязателен.
  Universe.prototype.check_target_scope = function () {
    const S = this.scope;
    if (S.targets <= 0 || (S.fact > 0 && !(S.rebase > 0)))
      throw new Error('[Intergentum] ДИСЦИПЛИНА: попытка записи ЦЕЛЕВЫХ значений вне скоупа целей (targets=' + S.targets + ', fact=' + S.fact + ')');
  };
  // Факт пишется ТОЛЬКО в скоупе факта и ТОЛЬКО когда скоуп целей закрыт.
  Universe.prototype.check_factial_scope = function () {
    const S = this.scope;
    if (S.fact <= 0 || (S.targets > 0 && !(S.rebase > 0)))
      throw new Error('[Intergentum] ДИСЦИПЛИНА: попытка записи ФАКТИЧЕСКИХ значений вне скоупа факта (targets=' + S.targets + ', fact=' + S.fact + ')');
  };

  // ─────────────────────────── ЦЕЛИ · чтение ───────────────────────────
  Universe.prototype.get_target_slot_x    = function (i) { return this.slotDX_target[i]; };
  Universe.prototype.get_target_slot_y    = function (i) { return this.slotDY_target[i]; };
  Universe.prototype.get_target_anchor_x  = function (i) { return this.anchorX_target[i]; };
  Universe.prototype.get_target_anchor_y  = function (i) { return this.anchorY_target[i]; };
  Universe.prototype.get_target_size_w    = function (i) { return this.tgtW_target[i]; };
  Universe.prototype.get_target_size_h    = function (i) { return this.tgtH_target[i]; };
  // УЗЕЛОК: тело-не-комната с целевым морфом < 0.5. Единственное определение для новых мест; старые копии
  // правила (`get_target_morph(i) < 0.5`) пока на месте — перевод на эту функцию отдельным шагом.
  Universe.prototype.is_bead = function (i) { return this.cls[i] !== CLS.ROOM && this.get_target_morph(i) < 0.5; };
  Universe.prototype.get_target_opacity   = function (i) { return this.tgtOpacity_target[i]; };
  Universe.prototype.get_target_morph     = function (i) { return this.tgtMorph_target[i]; };
  Universe.prototype.get_target_glow      = function (i) { return this.tgtGlow_target[i]; };
  Universe.prototype.get_target_box_w     = function (i) { return this.boxW_target[i]; };
  Universe.prototype.get_target_box_h     = function (i) { return this.boxH_target[i]; };
  Universe.prototype.get_target_frame_lx  = function (i) { return this.frameLX_target[i]; };
  Universe.prototype.get_target_frame_ly  = function (i) { return this.frameLY_target[i]; };

  // ─────────────────────────── ЦЕЛИ · запись ───────────────────────────
  Universe.prototype.set_target_slot = function (i, dx, dy) {
    this.check_target_scope();
    if (this._detTrace && this.detached[i]) this._detTraceHit(i, 'слот', this.slotDX_target[i], this.slotDY_target[i], dx, dy);
    this.settle[i] = 0;
    this.slotDX_target[i] = dx; this.slotDY_target[i] = dy;
  };
  // ХУК ОТЛАДКИ ОТОРВАННЫХ (запрос автора 15.10.2026): включён (engine.debug.traceDetached(true)) — любая запись цели
  // оторванной ноды, кроме её собственной двери «восстановить место», пишется в консоль со стеком. Выключен — одна проверка.
  Universe.prototype._detTraceHit = function (i, what, ox, oy, nx, ny) {
    if (this._detWriting) return;
    if (Math.abs(nx - ox) < 1e-6 && Math.abs(ny - oy) < 1e-6) return;
    const T = this._detTrace;
    if (T.n++ > T.max) return;
    const st = String(new Error().stack || '').split('\n').slice(2, 9).map((l) => l.trim().replace(/\(?(?:https?|file):\/\/[^)]*\/([^/)]+)\)?/, '$1')).join('\n    ');
    console.warn('[Graph ОТОРВАННАЯ] тело ' + i + ' · ' + what + ' (' + ox.toFixed(1) + ', ' + oy.toFixed(1) + ') → (' + nx.toFixed(1) + ', ' + ny.toFixed(1) +
      ') · такт ' + this._tickNo + ' · шаг ' + (this._phaseName || '?') + '\n    ' + st);
  };
  Universe.prototype.set_target_anchor = function (i, x, y) {
    this.check_target_scope();
    if (this._detTrace && this.detached[i]) this._detTraceHit(i, 'якорь', this.anchorX_target[i], this.anchorY_target[i], x, y);
    this.settle[i] = 0;
    this.anchorX_target[i] = x; this.anchorY_target[i] = y;
  };
  Universe.prototype.set_target_size = function (i, w, h) {
    this.check_target_scope();
    this._appearancePending[i] = 1;
    this.tgtW_target[i] = w; this.tgtH_target[i] = h;
  };
  Universe.prototype.set_target_opacity = function (i, v) {
    this.check_target_scope();
    this._appearancePending[i] = 1;
    this.tgtOpacity_target[i] = v;
  };
  // Учитываются локальные позиции и размеры нод. Движение самой комнаты
  // переносит всё содержимое целиком, вклад её рамки идёт в родителя отдельно.
  Universe.prototype.invalidateMemberBounds = function (i) {
    const r = this.roomIdx[i];
    if (r >= 0 && this.cls[i] !== CLS.ROOM) this.roomBoundsDirty[r] = 1;
  };
  Universe.prototype.set_target_morph = function (i, v) {
    this.check_target_scope();
    this._appearancePending[i] = 1;
    this.invalidateMemberBounds(i);
    this.tgtMorph_target[i] = v;
  };
  Universe.prototype.set_target_glow = function (i, v) {
    this.check_target_scope();
    this._appearancePending[i] = 1;
    this.tgtGlow_target[i] = v;
  };
  Universe.prototype.set_target_box = function (i, w, h) {
    this.check_target_scope();
    this.boxW_target[i] = w; this.boxH_target[i] = h;
  };
  Universe.prototype.set_target_frame_origin = function (i, lx, ly) {
    this.check_target_scope();
    this.frameLX_target[i] = lx; this.frameLY_target[i] = ly;
  };

  // ─────────────────────────── ФАКТ · чтение ───────────────────────────
  Universe.prototype.get_fact_pos_x    = function (i) { return this.posX_fact[i]; };
  Universe.prototype.get_fact_pos_y    = function (i) { return this.posY_fact[i]; };
  Universe.prototype.get_fact_vel_x    = function (i) { return this.velX_fact[i]; };
  Universe.prototype.get_fact_vel_y    = function (i) { return this.velY_fact[i]; };
  Universe.prototype.get_fact_size_w   = function (i) { return this.sizeW_fact[i]; };
  Universe.prototype.get_fact_size_h   = function (i) { return this.sizeH_fact[i]; };
  Universe.prototype.get_fact_opacity  = function (i) { return this.opacity_fact[i]; };
  Universe.prototype.get_fact_morph    = function (i) { return this.morph_fact[i]; };
  Universe.prototype.get_fact_glow     = function (i) { return this.glow_fact[i]; };
  Universe.prototype.get_fact_frame_lx = function (i) { return this.factLX_fact[i]; };
  Universe.prototype.get_fact_frame_ly = function (i) { return this.factLY_fact[i]; };
  Universe.prototype.get_fact_frame_w  = function (i) { return this.factW_fact[i]; };
  Universe.prototype.get_fact_frame_h  = function (i) { return this.factH_fact[i]; };

  // ─────────────────────────── ФАКТ · запись ───────────────────────────
  Universe.prototype.set_float_home = function (i, d, c, fC, k) {
    this.check_factial_scope();
    this.floatHomeD_fact[i] = d; this.floatHomeC_fact[i] = c; this.floatHomeF_fact[i] = fC; this.floatHomeK_fact[i] = k;
  };
  Universe.prototype.set_fact_pos = function (i, x, y) {
    this.check_factial_scope();
    this.settle[i] = 0;
    this.invalidateMemberBounds(i);
    this.posX_fact[i] = x; this.posY_fact[i] = y;
    this._carryX[i] = this._carryY[i] = 0;
  };
  Universe.prototype.set_fact_vel = function (i, vx, vy) {
    this.check_factial_scope();
    this.settle[i] = 0;
    this.velX_fact[i] = vx; this.velY_fact[i] = vy;
    if (vx === 0 && vy === 0) this._carryX[i] = this._carryY[i] = 0;
  };
  Universe.prototype.set_fact_size = function (i, w, h) {
    this.check_factial_scope();
    this._appearancePending[i] = 1;
    this.invalidateMemberBounds(i);
    this.sizeW_fact[i] = w; this.sizeH_fact[i] = h;
  };
  Universe.prototype.set_fact_opacity = function (i, v) {
    this.check_factial_scope();
    this._appearancePending[i] = 1;
    this.opacity_fact[i] = v;
  };
  Universe.prototype.set_fact_morph = function (i, v) {
    this.check_factial_scope();
    this._appearancePending[i] = 1;
    this.morph_fact[i] = v;
  };
  Universe.prototype.set_fact_glow = function (i, v) {
    this.check_factial_scope();
    this._appearancePending[i] = 1;
    this.glow_fact[i] = v;
  };
  Universe.prototype.set_fact_frame = function (i, lx, ly, w, h) {
    this.check_factial_scope();
    this.factLX_fact[i] = lx; this.factLY_fact[i] = ly; this.factW_fact[i] = w; this.factH_fact[i] = h;
  };

  // НАМЕРЕНИЕ: единственный способ для команд сказать «этому телу нужно такое-то состояние».
  // Структурная лента — пишется напрямую, без скоупов (§2.2).
  Universe.prototype.setIntent = function (i, kind, x, y, w, h) {
    if (!this.intentKind[i]) this.intentList.push(i);
    this.intentKind[i] = kind;
    this.intentX[i] = x || 0; this.intentY[i] = y || 0;
    this.intentW[i] = w || 0; this.intentH[i] = h || 0;
    this.intentEmitter[i] = -1;    // связь ставится отдельно, после setIntent
  };
  // Связь «родиться на ТЕЛЕ e». Позицию возьмёт скоуп факта в момент применения — актуальную.
  // Законно только в ОДНОЙ метрике (roomIdx совпадают): posX/posY живут в Local своей комнаты,
  // чужая метрика без перевода — тот самый «произвольный старт», который уже чинили.
  Universe.prototype.setIntentEmitter = function (i, e) {
    this.intentEmitter[i] = (e >= 0 && this.roomIdx[e] === this.roomIdx[i]) ? e : -1;
  };
  Universe.prototype.getIntent = function (i) { return this.intentKind[i]; };
  Universe.prototype.clearIntents = function () {
    const L = this.intentList;
    for (let k = 0; k < L.length; k++) this.intentKind[L[k]] = 0;
    L.length = 0;
  };

  // ─────────────── ВЕС ПИНА (вход движка стабилизации) ───────────────
  // Единственная законная дверь для записи веса. Ставит НЕ стабилизатор и не ресайз —
  // ставит верхний слой (сейчас ручной тоггл HUD, дальше автоматизация выбора пинов, ЭТАП 3).
  //
  // ЗАЩИТА ЗНАЧЕНИЯ (требование автора). Вес идёт прямо в делитель взвешенного усреднения,
  // поэтому мусор в нём отравляет якорь комнаты, а через якорь — весь мир:
  //   NaN      → сумма весов NaN → якорь NaN → координаты NaN у всей комнаты;
  //   Infinity → сумма Infinity → деление даёт NaN там же;
  //   минус    → веса могут взаимно сократиться в ноль → деление на ноль.
  // Всё это чинится молча и поздно, поэтому чиним на входе: отрицательное и нечисловое → 0
  // («на это тело не смотрим»), бесконечность → максимальный конечный float32.
  Universe.prototype.set_pin_weight = function (i, w) {
    this.settle[i] = 0;
    const v = +w;
    if (!(v > 0)) { this.pinned[i] = 0; return 0; }        // NaN, минус, ноль → пина нет
    if (v === Infinity) { this.pinned[i] = 3.4028234663852886e38; return this.pinned[i]; }
    this.pinned[i] = v;                                    // Float32Array сам округлит
    return this.pinned[i];
  };
  Universe.prototype.get_pin_weight = function (i) { return this.pinned[i]; };

  // ═══ ПОРЯДОК КОРНЕВЫХ КОМНАТ — двери (решение автора 05.10.2026) ═══
  // Массив индексов корневых в порядке стопки (сверху вниз). Читатели (demiurge.rootRoomsOrdered) фильтруют мёртвых и дописывают
  // недостающих в конец — массив может быть неполным/устаревшим, это законно.
  Universe.prototype.get_root_order = function () { return this.rootOrder; };
  // rootOrderV — версия порядка (растёт на каждой смене): демиург по ней узнаёт, что стопку пора переложить —
  // поводом перекладки больше не служит «пришла любая команда».
  Universe.prototype.set_root_order = function (arr) { this.rootOrder = Array.from(arr || [], (v) => v | 0); this.rootOrderV = (this.rootOrderV | 0) + 1; };
  Universe.prototype.root_order_append = function (r) { if (this.rootOrder.indexOf(r) < 0) { this.rootOrder.push(r); this.rootOrderV = (this.rootOrderV | 0) + 1; } };
  // Переставить комнату r на позицию pos (0 = верх); лишние вхождения убираются. Возвращает true, если порядок изменился.
  Universe.prototype.root_order_move = function (r, pos) {
    const o = this.rootOrder, from = o.indexOf(r);
    if (from >= 0) o.splice(from, 1);
    const p = Math.max(0, Math.min(pos | 0, o.length));
    o.splice(p, 0, r);
    if (from !== p) this.rootOrderV = (this.rootOrderV | 0) + 1;
    return from !== p;
  };

  // ═══ ПРИОРИТЕТНОЕ ТЕЛО — последнее, с которым взаимодействовал пользователь (решение автора 05.10.2026) ═══
  // ОДНА переменная Вселенной, не лента и не флаг у тела: «забыл снять» невыразимо — приоритет просто переходит к следующему
  // тронутому. Хранится пара (idx, gen): индекс переиспользуется freelist'ом, без поколения приоритет переехал бы на чужое тело.
  // ЗАЧЕМ. После ресайза фаза 1 ставила комнату под медиану всех пинов — ресайзнутая улетала на +429 px (трасса),
  // фаза 2 не возвращала (остаток 317). С весом pinPriorityWeight усреднение фазы 1 сходится на ней; в физике ящиков
  // пара «приоритетная ↔ ведомый» — уступает ведомый. Читать только через is_priority / get_pin_effective_weight.
  Universe.prototype._assignPriority = function (i, reason) {
    this.set_priority_body(i);
    this._priorityReason = reason;
  };
  Universe.prototype.set_priority_body = function (i) {
    this._priorityReason = null;
    if (!(i >= 0) || !(this.flags[i] & 1)) { this._prioIdx = -1; this._prioGen = -1; return; }
    this._prioIdx = i; this._prioGen = this.gen ? (this.gen[i] | 0) : 0;
  };
  Universe.prototype.is_priority = function (i) {
    return this._prioIdx === i && i >= 0 && (this.flags[i] & 1) && (!this.gen || (this.gen[i] | 0) === this._prioGen);
  };
  Universe.prototype.get_priority_body = function () { return this.is_priority(this._prioIdx) ? this._prioIdx : -1; };
  // Причина относится к той же записи, что и выбор. Смерть между
  // назначением и выдачей события отменяет причину прежнего поколения.
  Universe.prototype.takePriorityReason = function () {
    const why = this._priorityReason;
    this._priorityReason = null;
    return this._prioIdx >= 0 && !this.is_priority(this._prioIdx) ? 'death' : why;
  };
  // Общая шкала порядка для рендера и попадания. Нулевое место
  // принадлежит текущему выбору, над ним идут явные захваты.
  Universe.prototype.foregroundBody = function (k) {
    if (k === 0) return this.get_priority_body();
    const item = this._raised[k - 1];
    return (this.flags[item.i] & 1) && this.gen[item.i] === item.gen ? item.i : -1;
  };
  Universe.prototype.is_layout_priority = function (i) {
    return this.is_priority(i) || this._layoutPriority.has(i);
  };
  Universe.prototype.rootOfBody = function (i) {
    let r = this.roomIdx[i];
    for (let k = 0; r >= 0 && this.roomIdx[r] >= 0 && k < this.count; k++) r = this.roomIdx[r];
    return r;
  };
  // ЭФФЕКТИВНЫЙ вес пина для усреднений фазы 1: хранимый + приоритет. Булевы чтения «запинена ли» — по-прежнему get_pin_weight > 0.
  Universe.prototype.get_pin_effective_weight = function (i) {
    const w = this.pinned[i];
    if (!(w > 0)) return w;
    return this.is_layout_priority(i) ? w + (+this.cfg.pinPriorityWeight || 0) : w;
  };

  // ═══════════════ УКЛАДОЧНЫЕ · СКОУПЫ И ДВЕРИ ═══════════════
  // Запись — только внутри снимка (скоуп layoutWrite), который сам живёт внутри скоупа целей. Rebase держит
  // все скоупы разом — проходит без исключений. Чтение — только под скоупом стравливания (layoutRead):
  // это ЕДИНСТВЕННЫЕ get-двери с проверкой (решение автора).
  // Скоупы укладочных ВКЛАДЫВАЮТСЯ в скоуп целей и друг в друга (решение автора): rebase открывает оба,
  // чтобы сдвинуть укладочный якорь на d. Никаких обходов по сигнатуре.
  Universe.prototype.check_layout_write_scope = function () {
    const S = this.scope;
    if (!(S.layoutWrite > 0) || !(S.targets > 0))
      throw new Error('[Intergentum] ДИСЦИПЛИНА: попытка записи УКЛАДОЧНЫХ вне скоупа снимка (layoutWrite=' + S.layoutWrite + ', targets=' + S.targets + ')');
  };
  Universe.prototype.check_layout_read_scope = function () {
    const S = this.scope;
    if (!(S.layoutRead > 0))
      throw new Error('[Intergentum] ДИСЦИПЛИНА: попытка чтения УКЛАДОЧНЫХ вне скоупа стравливания (layoutRead=' + S.layoutRead + ')');
  };
  Universe.prototype.set_layout_slot = function (i, dx, dy) {
    this.check_layout_write_scope();
    this.laidSlotDX_layout[i] = dx; this.laidSlotDY_layout[i] = dy;
  };
  Universe.prototype.set_layout_anchor = function (i, x, y) {
    this.check_layout_write_scope();
    this.laidAnchorX_layout[i] = x; this.laidAnchorY_layout[i] = y;
  };
  Universe.prototype.get_layout_slot_x   = function (i) { this.check_layout_read_scope(); return this.laidSlotDX_layout[i]; };
  Universe.prototype.get_layout_slot_y   = function (i) { this.check_layout_read_scope(); return this.laidSlotDY_layout[i]; };
  Universe.prototype.get_layout_anchor_x = function (i) { this.check_layout_read_scope(); return this.laidAnchorX_layout[i]; };
  Universe.prototype.get_layout_anchor_y = function (i) { this.check_layout_read_scope(); return this.laidAnchorY_layout[i]; };

  // ─────────────── ЗАПРОС СТРАВЛИВАНИЯ (вход, скоупов не проверяет — как set_pin_weight) ───────────────
  // Санитизация: NaN/минус/ноль → запрос снят; больше 1 → 1. Ненулевой впервые → в relaxList.
  // ─────────────── ОТОРВАННЫЕ НОДЫ: МЕСТО ───────────
  // СОХРАНИТЬ: P = мировая цель ноды. ВОССТАНОВИТЬ: слот (якорь у корня) такой, что мировая цель = P + (ox, oy) — сдвиг
  // корневой комнаты, если он был настоящим (демиург). Родитель — по ТЕКУЩЕЙ цели (его могли переложить). Скоуп целей.
  Universe.prototype.set_detached_target = function (i, x, y) {
    this.check_target_scope();
    this.detPX_target[i] = x; this.detPY_target[i] = y;
    this.detPlaceKnown[i] = 1;
  };
  Universe.prototype.detached_save_target = function (i) {
    this.check_target_scope();
    const a = this._detA || (this._detA = [0, 0]);
    Graph.math.localTargetToWorld(this, i, a);
    if (!(a[0] === a[0]) || !(a[1] === a[1])) return false;
    this.set_detached_target(i, a[0], a[1]);
    return true;
  };
  Universe.prototype.detached_shift_target = function (i, dx, dy) {
    this.check_target_scope();
    if (this.detPlaceKnown[i]) { this.set_detached_target(i, this.detPX_target[i] + dx, this.detPY_target[i] + dy); }
  };
  Universe.prototype.detached_restore_target = function (i, ox, oy) {
    this.check_target_scope();
    const px = this.detPX_target[i], py = this.detPY_target[i];
    if (!this.detPlaceKnown[i]) return this.detached_save_target(i);   // место ещё не снято — снять, ничего не двигать
    const q = this._detQ || (this._detQ = [0, 0]), p = this.parentIdx[i];
    const wx = px + (ox || 0), wy = py + (oy || 0);
    // допуск 1e-6: круговой счёт «сохранить → восстановить» даёт шум последних разрядов — не будить тело ради него
    if (p >= 0 && (this.flags[p] & F_ALIVE)) {
      Graph.math.localTargetToWorld(this, p, q);
      const sx = wx - q[0], sy = wy - q[1];
      this._detWriting = true;
      try { if (Math.abs(sx - this.get_target_slot_x(i)) > 1e-6 || Math.abs(sy - this.get_target_slot_y(i)) > 1e-6) { this.set_target_slot(i, sx, sy); if (this.wake) this.wake(i); } }
      finally { this._detWriting = false; }
    } else {
      this._detWriting = true;
      try { if (Math.abs(wx - this.get_target_anchor_x(i)) > 1e-6 || Math.abs(wy - this.get_target_anchor_y(i)) > 1e-6) { this.set_target_anchor(i, wx, wy); if (this.wake) this.wake(i); } }
      finally { this._detWriting = false; }
    }
    if (ox || oy) { this.set_detached_target(i, wx, wy); }
    return true;
  };
  Universe.prototype.set_relax_request = function (i, f) {
    const v = +f;
    if (!(v > 0)) { this.relaxFrac_input[i] = 0; return 0; }
    const c = v > 1 ? 1 : v;
    if (!(this.relaxFrac_input[i] > 0)) this.relaxList.push(i);
    this.relaxFrac_input[i] = c;
    return c;
  };
  Universe.prototype.get_relax_request = function (i) { return this.relaxFrac_input[i]; };
  Universe.prototype.clear_relax_requests = function () {
    const L = this.relaxList;
    for (let k = 0; k < L.length; k++) this.relaxFrac_input[L[k]] = 0;
    L.length = 0;
  };

  // ════════════ АТРИБУТЫ РЕСАЙЗА · ДВЕРИ ════════════
  // min/max — ЛОГИЧЕСКИЕ единицы тела. 0 в max = без потолка.
  // Мусор (NaN, бесконечность, минус) гасится в ноль — то есть в «ограничения нет», а не в битый предел.
  Universe.prototype.set_resize_attrs = function (i, can, minW, minH, maxW, maxH) {
    const cl = function (v) { const x = +v; return Number.isFinite(x) && x > 0 ? x : 0; };
    this.canResize[i] = can ? 1 : 0;
    this.resizeMinW[i] = cl(minW); this.resizeMinH[i] = cl(minH);
    this.resizeMaxW[i] = cl(maxW); this.resizeMaxH[i] = cl(maxH);
  };
  Universe.prototype.get_can_resize   = function (i) { return this.canResize[i] !== 0; };
  Universe.prototype.set_resize_aspect = function (i, a) { const x = +a; this.resizeAspect[i] = x === -1 ? -1 : (Number.isFinite(x) && x > 0 ? x : 0); };
  Universe.prototype.get_resize_aspect = function (i) { return this.resizeAspect[i]; };
  Universe.prototype.get_resize_min_w = function (i) { return this.resizeMinW[i]; };
  Universe.prototype.get_resize_min_h = function (i) { return this.resizeMinH[i]; };
  Universe.prototype.get_resize_max_w = function (i) { return this.resizeMaxW[i]; };
  Universe.prototype.get_resize_max_h = function (i) { return this.resizeMaxH[i]; };

  // ════════════ INSTANT-СЛОЙ: ТРИ ЕДИНСТВЕННЫЕ ДВЕРИ ════════════
  // К instant_* лентам нельзя обращаться ниоткуда, кроме этих трёх функций (валидатор стережёт).
  // Скоупы целей/факта они НЕ проверяют: instant-ленты — ни цель, ни факт, это ВХОДНОЕ
  // УКАЗАНИЕ, которое читают оба скоупа. Поэтому ставить его можно в любой момент, хоть из обработчика ввода.

  // Включить ручное место. x,y — ЦЕНТР ноды в МИРОВЫХ; width,height — размер в МИРОВЫХ.
  // Защита: нечисловое или бесконечность в ЛЮБОМ из четырёх → режим НЕ включается вовсе
  // (лучше отказать, чем пустить NaN в координаты и отравить мир). Размер — строго положительный.
  // Координаты НЕ клампятся: отрицательные и нулевые законны.
  Universe.prototype.instant_set_node_place = function (i, x, y, width, height) {
    const X = +x, Y = +y, W = +width, H = +height;
    if (!Number.isFinite(X) || !Number.isFinite(Y)) return false;
    if (!Number.isFinite(W) || !Number.isFinite(H)) return false;
    if (!(W > 0) || !(H > 0)) return false;
    this.instant_world_node_x[i] = X;
    this.instant_world_node_y[i] = Y;
    this.instant_world_node_width[i] = W;
    this.instant_world_node_height[i] = H;
    if (!this._instantListed[i]) {
      this._instantListed[i] = 1;
      this.instantList.push(i);
      this._instantDirty = true;
    }
    this._instantGen[i] = this.gen[i];
    this.instant_node_mode[i] = 1;
    return true;
  };

  // Выключить ручное место. Сами величины гасим тоже — чтобы переиспользованный слот
  // не унаследовал чужие координаты. Список чистится лениво (instant_for_each выбрасывает выключенных).
  Universe.prototype.instant_reset_node_place = function (i) {
    this.instant_node_mode[i] = 0;
    this.instant_world_node_x[i] = 0; this.instant_world_node_y[i] = 0;
    this.instant_world_node_width[i] = 0; this.instant_world_node_height[i] = 0;
  };

  Universe.prototype.instant_clear = function () {
    for (const i of this.instantList) {
      this.instant_reset_node_place(i);
      this._instantListed[i] = 0;
    }
    this.instantList.length = 0;
  };

  // Обойти тела под instant (живые, режим вкл): fn(i, out4). По списку, не по миру — на 10k тел два полных
  // скана в кадр (цели + факт) стоили 0.23 мс (замер стенда Д-12). Выключенные и мёртвые уплотняются на ходу.
  Universe.prototype.instant_for_each = function (fn, out4) {
    const L = this.instantList;
    // Цель зависит от всей цепочки родителей, факт — от охватывающих
    // комнат. И те, и другие уже предшествуют ребёнку в parentOrder.
    if (L.length > 1 && (this._orderDirty || this._instantDirty)) {
      this.parentOrder();
      L.sort(this._byParent);
      this._instantDirty = false;
    }
    let w = 0;
    for (let k = 0; k < L.length; k++) {
      const i = L[k];
      if (!this.instant_node_mode[i] || this._instantGen[i] !== this.gen[i] || !(this.flags[i] & 1)) {
        this._instantListed[i] = this.instant_node_mode[i] = 0;
        continue;
      }
      L[w++] = i;
      this.instant_get_node_place(i, out4);
      fn(i, out4);
    }
    L.length = w;
  };

  // Прочитать. Выключено → null. Включено → числа кладутся в out4 (без аллокаций в горячем
  // пути) и возвращается out4; без out4 создаётся объект (удобно для ручных замеров).
  Universe.prototype.instant_get_node_place = function (i, out4) {
    if (!this.instant_node_mode[i] || this._instantGen[i] !== this.gen[i]) return null;
    if (out4) {
      out4[0] = this.instant_world_node_x[i];
      out4[1] = this.instant_world_node_y[i];
      out4[2] = this.instant_world_node_width[i];
      out4[3] = this.instant_world_node_height[i];
      return out4;
    }
    return { x: this.instant_world_node_x[i], y: this.instant_world_node_y[i],
             width: this.instant_world_node_width[i], height: this.instant_world_node_height[i] };
  };

  // ─────────────── МИРОВАЯ СКОРОСТЬ (только у залоченных) ───────────────
  Universe.prototype.get_fact_world_vel_x = function (i) { return this.worldVelX_fact[i]; };
  Universe.prototype.get_fact_world_vel_y = function (i) { return this.worldVelY_fact[i]; };
  Universe.prototype.set_fact_world_vel = function (i, vx, vy) {
    this.check_factial_scope();
    this.settle[i] = 0;
    this.worldVelX_fact[i] = vx; this.worldVelY_fact[i] = vy;
    if (vx === 0 && vy === 0) this._carryX[i] = this._carryY[i] = 0;
  };

  // ─────────────── СНИМОК МИРОВОЙ ПОЗИЦИИ ПИНА ───────────────
  // Берётся ДО первого движения факта в кадре, восстанавливается ПОСЛЕ общего прохода.
  Universe.prototype.get_fact_pin_snap_x = function (i) { return this.pinSnapX_fact[i]; };
  Universe.prototype.get_fact_pin_snap_y = function (i) { return this.pinSnapY_fact[i]; };
  Universe.prototype.set_fact_pin_snap = function (i, x, y) {
    this.check_factial_scope();
    this.pinSnapX_fact[i] = x; this.pinSnapY_fact[i] = y;
  };

  // M6·NaN: запись в кольцевой буфер событий жизненного цикла (свидетель для дампа).
  Universe.prototype._recordLC = function (kind, i) {
    this._lc[this._lcHead] = { t: this._tickNo, kind: kind, i: i };
    this._lcHead = (this._lcHead + 1) % this._lcCap;
  };
  Universe.prototype.dumpLC = function () {
    const out = [];
    for (let k = 0; k < this._lcCap; k++) {
      const e = this._lc[(this._lcHead + k) % this._lcCap];
      if (e) out.push(e);
    }
    return out;
  };

  // M6·NaN: при NaN/ассерте — полный дамп тела + цепь parentIdx/roomIdx + LC-буфер + фаза.
  Universe.prototype._nanDump = function (i, reason) {
    const dump = { reason: reason, tick: this._tickNo, phase: this._phaseName, i: i };
    const keys = ['flags','cls','parentIdx','roomIdx','domSlot',
      'posX_fact','posY_fact','velX_fact','velY_fact','sizeW_fact','sizeH_fact','tgtW_target','tgtH_target','slotDX_target','slotDY_target','anchorX_target','anchorY_target',
      'opacity_fact','tgtOpacity_target','morph_fact','tgtMorph_target','mass','boxW_target','boxH_target','rscale','frameLX_target','frameLY_target','factLX_fact','factLY_fact','factW_fact','factH_fact',
      'laidSlotDX_layout','laidSlotDY_layout','laidAnchorX_layout','laidAnchorY_layout',
      'firstChild','lastChild','nextSibling','prevSibling'];
    const rec = (idx) => { const o = { idx: idx }; for (const k of keys) o[k] = this[k][idx]; return o; };
    dump.body = rec(i);
    if (this.parentIdx[i] >= 0) dump.parent = rec(this.parentIdx[i]);
    // цепь roomIdx вверх
    const chain = []; let cur = this.roomIdx[i]; let guard = 0;
    while (cur >= 0 && guard++ < 32) { chain.push(rec(cur)); cur = this.roomIdx[cur]; }
    dump.roomChain = chain;
    dump.recentLifecycle = this.dumpLC().slice(-32);
    return dump;
  };

  // M6·NaN: пофазовая финитность — проверить posX/posY/sizeW/H/opacity/morph всех живых.
  // Автостоп + дамп при первом не-финитном. Фаза-производитель — это предыдущая выставленная _phaseName.
  Universe.prototype._phaseGuard = function (nextPhase) {
    if (this._halted || !this._phaseCheck) { this._phaseName = nextPhase; return; }
    const n = this.count, fl = this.flags;
    for (let i = 0; i < n; i++) {
      if (!(fl[i] & F_ALIVE)) continue;
      if (!(Number.isFinite(this.posX_fact[i]) && Number.isFinite(this.posY_fact[i]) &&
            Number.isFinite(this.sizeW_fact[i]) && Number.isFinite(this.sizeH_fact[i]) &&
            Number.isFinite(this.opacity_fact[i]) && Number.isFinite(this.morph_fact[i]))) {
        this._halted = true;
        const dump = this._nanDump(i, 'phase-finite-fail after ' + this._phaseName);
        console.error('[Intergentum] NaN после фазы ' + this._phaseName + ', i=' + i + ' тик=' + this._tickNo);
        console.error(JSON.stringify(dump, null, 2));
        this.stats.lastDump = dump;
        return;
      }
    }
    this._phaseName = nextPhase;
  };

  // M6·NaN: три структурных ассерта цепей. Каждые _lifecycleEvery тиков.
  //  — живой parentIdx указывает на живое тело
  //  — живой roomIdx — на живую ROOM, цепь конечна
  //  — живое ребро не держит мёртвого конца
  Universe.prototype._structAssert = function () {
    if (this._halted || !this._lifecycleAssert) return;
    const n = this.count, fl = this.flags, cls = this.cls;
    // 2G · ОБРАТНЫЙ страж достижимости: всё, достижимое по parentIdx от тела комнаты
    // (не спускаясь во вложенные комнаты), обязано быть ЧЛЕНОМ этой комнаты (roomIdx==r).
    // Прямой страж ловит «член вне дерева», этот — «в дереве чужак»: источник комнат-призраков.
    {
      const CLSR2 = Universe.CLS.ROOM;
      const st = this._revStack || (this._revStack = new Int32Array(4096));
      for (let r = 0; r < n; r++) {
        if (!(fl[r] & F_ALIVE) || cls[r] !== CLSR2) continue;
        let sp = 0;
        for (let c = this.firstChild[r]; c >= 0; c = this.nextSibling[c]) { if (sp < 4090) st[sp++] = c; }
        while (sp > 0) {
          const v = st[--sp];
          if (!(fl[v] & F_ALIVE)) continue;
          if (this.roomIdx[v] !== r) {
            this._halted = true;
            const dump = this._nanDump(v, 'reachable from room ' + r + ' but roomIdx=' + this.roomIdx[v]);
            this.stats.lastDump = dump; return;
          }
          if (cls[v] === CLSR2) continue;   // во вложенные не спускаемся — их юрисдикция своя
          for (let c = this.firstChild[v]; c >= 0; c = this.nextSibling[c]) { if (sp < 4090) st[sp++] = c; }
        }
      }
    }
    for (let i = 0; i < n; i++) {
      if (!(fl[i] & F_ALIVE)) continue;
      const par = this.parentIdx[i];
      if (par >= 0 && !(fl[par] & F_ALIVE)) {
        this._halted = true;
        const dump = this._nanDump(i, 'live body has dead parentIdx=' + par);
        console.error('[Intergentum] ASSERT: living i=' + i + ' has dead parentIdx=' + par); console.error(JSON.stringify(dump, null, 2));
        this.stats.lastDump = dump; return;
      }
      const rm = this.roomIdx[i];
      if (rm >= 0) {
        if (!(fl[rm] & F_ALIVE) || cls[rm] !== CLS.ROOM) {
          this._halted = true;
          const dump = this._nanDump(i, 'live body has dead/invalid roomIdx=' + rm);
          console.error('[Intergentum] ASSERT: living i=' + i + ' has bad roomIdx=' + rm); console.error(JSON.stringify(dump, null, 2));
          this.stats.lastDump = dump; return;
        }
        // цепь конечна
        let cur = this.roomIdx[rm], g = 0;
        while (cur >= 0 && g++ < 32) cur = this.roomIdx[cur];
        if (g >= 32) {
          this._halted = true;
          const dump = this._nanDump(i, 'roomIdx chain non-terminating');
          console.error('[Intergentum] ASSERT: roomIdx chain from i=' + i + ' looped'); console.error(JSON.stringify(dump, null, 2));
          this.stats.lastDump = dump; return;
        }
        // ИНВАРИАНТ ДОСТИЖИМОСТИ (фундамент под Н-2').
        //
        //   Каждый живой член комнаты достижим по parentIdx от ТЕЛА КОМНАТЫ, НЕ ПОКИДАЯ комнату.
        //
        // Почему это сильнее проверки габаритов: при нём членство по roomIdx и поддерево по
        // parentIdx — ОДНО МНОЖЕСТВО по построению. Дилемма «два определения содержимого комнаты»
        // (из-за которой два обхода расходились в 5.8×) не решается, а ПЕРЕСТАЁТ СУЩЕСТВОВАТЬ.
        //
        // Сироты (член без родителя-члена) — НЕЗАКОННОЕ состояние. Путь «умер родитель» вымер
        // механикой 2F (труп с живыми детьми не освобождается), путь «спаун с parentId=-1»
        // закрыт стражем в Demiurge.spawn.
        if (i !== rm) {
          let hop = i, steps = 0, ok = false;
          while (steps++ < 64) {
            const pp = this.parentIdx[hop];
            if (pp < 0) break;                      // дошли до корня леса, тело комнаты не встретив
            if (pp === rm) { ok = true; break; }     // дошли до тела своей комнаты
            if (this.roomIdx[pp] !== rm) break;      // вышли из комнаты раньше времени
            hop = pp;
          }
          if (!ok) {
            this._halted = true;
            const dump = this._nanDump(i, 'member of room ' + rm + ' NOT reachable from room body via parentIdx');
            console.error('[Intergentum] ASSERT: инвариант достижимости нарушен: i=' + i + ' член комнаты ' + rm +
              ', но по parentIdx до тела комнаты не дойти (parentIdx=' + this.parentIdx[i] + ')');
            console.error(JSON.stringify(dump, null, 2));
            this.stats.lastDump = dump; return;
          }
        }
      }
    }
    for (let e = 0; e < this.edgeCount; e++) {
      const a = this.edgeSrc[e], b = this.edgeDst[e];
      if (a < 0 || b < 0) continue;   // тумбстоун
      if (!(fl[a] & F_ALIVE) || !(fl[b] & F_ALIVE)) {
        this._halted = true;
        const dump = this._nanDump(a >= 0 ? a : b, 'live edge e=' + e + ' has dead end a=' + a + ' b=' + b);
        console.error('[Intergentum] ASSERT: live edge e=' + e + ' dead end'); console.error(JSON.stringify(dump, null, 2));
        this.stats.lastDump = dump; return;
      }
    }
  };

  // M6·NaN: ассерт НА REAP — ни одно живое тело/ребро не должно держать убиваемый индекс (третий ассерт).
  // Зовёт Демиург перед фактическим free(i).
  Universe.prototype.assertReapClean = function (i) {
    if (this._halted || !this._lifecycleAssert) return;
    const n = this.count, fl = this.flags;
    for (let k = 0; k < n; k++) {
      if (k === i || !(fl[k] & F_ALIVE)) continue;
      if (this.parentIdx[k] === i) {
        this._halted = true;
        const dump = this._nanDump(k, 'reap i=' + i + ' still held as parentIdx by living k=' + k);
        console.error('[Intergentum] ASSERT: reap i=' + i + ' held by parentIdx of k=' + k); console.error(JSON.stringify(dump, null, 2));
        this.stats.lastDump = dump; return;
      }
      if (this.roomIdx[k] === i) {
        this._halted = true;
        const dump = this._nanDump(k, 'reap i=' + i + ' still held as roomIdx by living k=' + k);
        console.error('[Intergentum] ASSERT: reap i=' + i + ' held by roomIdx of k=' + k); console.error(JSON.stringify(dump, null, 2));
        this.stats.lastDump = dump; return;
      }
    }
    for (let e = 0; e < this.edgeCount; e++) {
      const a = this.edgeSrc[e], b = this.edgeDst[e];
      if (a === i || b === i) {
        this._halted = true;
        const dump = this._nanDump(i, 'reap i=' + i + ' still held by edge e=' + e + ' (' + a + '->' + b + ')');
        console.error('[Intergentum] ASSERT: reap i=' + i + ' held by edge e=' + e); console.error(JSON.stringify(dump, null, 2));
        this.stats.lastDump = dump; return;
      }
    }
  };

  // M4 · death-обратка — УСТАРЕЛО (G2). Смерть теперь ведёт демиург: нода → узелок (цели),
  // узелок стоит пока есть живые дети, иначе tgtOpacity=0 и растворяется. F_DYING теперь
  // ставит САМА Вселенная по достижении порога — см. Фазу C. Оставлено как no-op-совместимость.
  Universe.prototype.markDying = function (i) {
    // 2F · истинный no-op: прежнее тело писало tgtOpacity=0 в обход демиурга (смерть без узелка).
    console.warn('[Intergentum] markDying устарел (G2): смерть ведёт Demiurge.kill. Вызов проигнорирован, i=' + i);
  };
  Universe.prototype.drainReap = function () {
    // П-3: пары (idx,gen). Ген мисматч → старая запись, скип.
    const q = this._reap; this._reap = [];
    const out = [];
    for (let k = 0; k < q.length; k += 2) {
      const idx = q[k], gn = q[k + 1];
      if (this.gen[idx] === gn && (this.flags[idx] & F_ALIVE)) out.push(idx);
    }
    return out;
  };

  Universe.prototype.addEdge = function (a, b, kind) {
    let e;
    if (this.edgeFree.length) e = this.edgeFree.pop();
    else {
      if (this.edgeCount >= this.edgeCap) {
        const n = this.edgeCap * 2;
        const gi = (arr) => { const x = new Int32Array(n); x.set(arr); return x; };
        const gf = (arr) => { const x = new Float32Array(n); x.set(arr); return x; };
        const gu = (arr) => { const x = new Uint8Array(n); x.set(arr); return x; };
        this.edgeSrc = gi(this.edgeSrc); this.edgeDst = gi(this.edgeDst);
        this.edgeRest = gf(this.edgeRest);
        this.edgeKind = gu(this.edgeKind); this.edgeCap = n;
      }
      e = this.edgeCount++;
    }
    this.edgeSrc[e] = a; this.edgeDst[e] = b;
    this.edgeKind[e] = kind || 0;
    this.edgeRest[e] = this.cfg.colGap;
    this.edgeIndexDirty = true;
    return e;
  };

  // M4: снять все рёбра, касающиеся тела (тумбстоун + в freelist); разбудить уцелевшие концы
  Universe.prototype.removeEdgesTouching = function (idx) {
    const free = this.edgeFree;
    for (let e = 0; e < this.edgeCount; e++) {
      if (this.edgeSrc[e] === idx || this.edgeDst[e] === idx) {
        const other = this.edgeSrc[e] === idx ? this.edgeDst[e] : this.edgeSrc[e];
        if (other >= 0) this.wake(other);
        this.edgeSrc[e] = -1; this.edgeDst[e] = -1;
        this.edgeIndexDirty = true;
        free.push(e);
      }
    }
    this.emitterModes.delete(idx);
  };

  const EMITTER_MODES = { shown: 0, hidden: 1, hover: 2 };
  const LINEAGE_LIMIT = 16;
  Universe.prototype.emitterMode = function (i) {
    const override = this.emitterModes.get(i);
    return override && override.gen === this.gen[i] ? override.mode : (EMITTER_MODES[this.cfg.emitterLinkDefault] ?? 0);
  };
  Universe.prototype.setEmitterMode = function (i, mode) {
    if (mode != null && !Object.hasOwn(EMITTER_MODES, mode)) return false;
    const before = this.emitterMode(i);
    if (mode == null) this.emitterModes.delete(i);
    else this.emitterModes.set(i, { gen: this.gen[i], mode: EMITTER_MODES[mode] });
    return before !== this.emitterMode(i);
  };
  Universe.prototype.clearEdges = function () {
    this.edgeCount = 0;
    this.edgeFree.length = 0;
    this.edgeIndexDirty = true;
    this.emitterModes.clear();
  };
  Universe.prototype._incomingEdges = function () {
    if (!this.edgeIncoming || this.edgeIncoming.length < this.count) {
      this.edgeIncoming = new Int32Array(this.cap);
      this.edgeIndexDirty = true;
    }
    const incoming = this.edgeIncoming;
    if (this.edgeIndexDirty) {
      incoming.fill(-1);
      for (let e = 0; e < this.edgeCount; e++) {
        const child = this.edgeDst[e];
        if (this.edgeSrc[e] >= 0 && child >= 0) incoming[child] = e;
      }
      this.edgeIndexDirty = false;
    }
    return incoming;
  };
  function walkLineage(u, incoming, desc, anc, edges, offset) {
    for (let k = 0; k < LINEAGE_LIMIT; k++) {
      const e = incoming[desc];
      if (e < 0 || u.emitterMode(desc) !== 0) break;
      if (edges) edges[offset + k] = e;
      const parent = u.edgeSrc[e];
      if (parent === anc) return k + 1;
      if (!(u.flags[parent] & F_ALIVE) || u.roomIdx[parent] !== u.roomIdx[anc] || !u.is_bead(parent)) break;
      desc = parent;
    }
    return 0;
  }
  // Знак указывает направление: плюс — a предок b, минус — b предок a. Рёбра пишутся от потомка.
  Universe.prototype.lineagePath = function (a, b, edges = null, offset = 0) {
    if (a === b || !(this.flags[a] & F_ALIVE) || !(this.flags[b] & F_ALIVE) ||
        this.cls[a] === CLS.ROOM || this.cls[b] === CLS.ROOM || this.roomIdx[a] !== this.roomIdx[b]) return 0;
    const incoming = this._incomingEdges();
    return walkLineage(this, incoming, b, a, edges, offset) || -walkLineage(this, incoming, a, b, edges, offset);
  };

  Universe.prototype._grow = function () {
    const oldCap = this.cap, n = this.cap * 2;
    // СТРАЖ ПОЛНОТЫ РЕЕСТРА (вердикт nan_verdict §4.1 — болезнь «реестр в двух экземплярах»).
    // Дефект, ради которого это поставлено: лента rscale была добавлена в конструктор и в free(),
    // но НЕ в этот список. На 10k ёмкость удваивается → чтение rscale за границей даёт undefined →
    // boxH × undefined = NaN в slotDY → структурный ассерт останавливал Вселенную. Асимметрия
    // осей (X цел, Y — NaN) объясняется тем, что X собирается сравнениями (NaN их не проходит,
    // максимум остаётся конечным), а Y — сложением, где NaN распространяется.
    // Страж ловит ЛЮБУЮ будущую забытую ленту, а не только эту: сверяет ДЛИНЫ всех лент
    // с ёмкостью после роста — то есть проверяет ФАКТ, а не полноту списка глазами.
    const F = (a) => { const b = new Float32Array(n); b.set(a); return b; };
    const I = (a) => { const b = new Int32Array(n); b.set(a); return b; };
    const Im1 = (a) => { const b = new Int32Array(n); b.set(a); b.fill(-1, oldCap); return b; };  // расширение → -1 (связи как в alloc)
    for (const k of ['posX_fact','posY_fact','velX_fact','velY_fact','sizeW_fact','sizeH_fact','tgtW_target','tgtH_target',
      'opacity_fact','tgtOpacity_target','morph_fact','tgtMorph_target','mass','hue','chroma','slotDX_target','slotDY_target','anchorX_target','anchorY_target',
      'boxW_target','boxH_target','rscale','frameLX_target','frameLY_target','factLX_fact','factLY_fact','factW_fact','factH_fact',
      'glow_fact','tgtGlow_target','padX','padY',                                    // G1 · узелки
      'floatHomeD_fact','floatHomeC_fact','floatHomeF_fact','floatHomeK_fact',     // бусины вне укладки
      'detPX_target','detPY_target',                                                 // оторванные ноды
      'laidSlotDX_layout','laidSlotDY_layout','laidAnchorX_layout','laidAnchorY_layout','relaxFrac_input'])   // укладочные + запрос
      this[k] = F(this[k]);
    for (const k of ['domSlot','parentIdx','roomIdx',
      'livingChildCount','depthFromLive','childOrder','memberLive','memberTotal','memberKids']) this[k] = I(this[k]);   // G1 · узелки · РК · вне укладки
    for (const k of ['firstChild','lastChild','nextSibling','prevSibling']) this[k] = Im1(this[k]);
    this.settle = I(this.settle);
    { const a = new Uint8Array(n); a.set(this._appearancePending); this._appearancePending = a; }
    this.roomBoundsDirty = new Uint8Array(n);   // рост меняет порядок, все рамки будут пересчитаны
    // INSTANT-СЛОЙ — тоже растёт (забытая лента в реестре уже стоила NaN на 10k тел)
    { const im = new Uint8Array(n); im.set(this.instant_node_mode); this.instant_node_mode = im; }
    { const a = new Uint8Array(n); a.set(this._instantListed); this._instantListed = a; }
    { const cr = new Uint8Array(n); cr.set(this.canResize); this.canResize = cr; }
    for (const k of ['resizeMinW', 'resizeMinH', 'resizeMaxW', 'resizeMaxH', 'resizeAspect'])
      { const a = new Float32Array(n); a.set(this[k]); this[k] = a; }
    for (const k of ['instant_world_node_x', 'instant_world_node_y',
                     'instant_world_node_width', 'instant_world_node_height'])
      { const a = new Float32Array(n); a.set(this[k]); this[k] = a; }
    // МИРОВАЯ СКОРОСТЬ и СНИМОК — тоже растут (забытая лента уже стоила NaN на 10k тел)
    this._carryX = F(this._carryX); this._carryY = F(this._carryY);
    this.worldVelX_fact = F(this.worldVelX_fact); this.worldVelY_fact = F(this.worldVelY_fact);
    for (const k of ['pinSnapX_fact', 'pinSnapY_fact'])
      { const a = new Float64Array(n); a.set(this[k]); this[k] = a; }
    // НАМЕРЕНИЯ — тоже растут (забытая лента в реестре роста уже стоила NaN на 10k тел)
    { const ik = new Uint8Array(n); ik.set(this.intentKind); this.intentKind = ik; }
    for (const k of ['intentX', 'intentY', 'intentW', 'intentH'])
      { const a = new Float64Array(n); a.set(this[k]); this[k] = a; }
    { const ie = new Int32Array(n).fill(-1); ie.set(this.intentEmitter); this.intentEmitter = ie; }
    this._instantGen = I(this._instantGen);
    this._order = I(this._order); this._orderStack = I(this._orderStack); this._orderRank = I(this._orderRank);
    { const os = new Uint8Array(n); os.set(this._orderSeen); this._orderSeen = os; }
    this._orderDirty = 1;
    this.gen = I(this.gen);                               // M6·NaN П-3
    const ifr = new Uint8Array(n); ifr.set(this.inFree); this.inFree = ifr;
    // M6·C этап 1 — матричный кэш (единый список роста)
    this.matGen = I(this.matGen); this.matCachedChain = I(this.matCachedChain);
    this.matSx = F(this.matSx); this.matTx = F(this.matTx); this.matTy = F(this.matTy);
    const u = new Uint8Array(n); u.set(this.flags); this.flags = u;
    const c = new Uint8Array(n); c.set(this.cls); this.cls = c;
    const sc = new Uint8Array(n); sc.set(this.subcls); this.subcls = sc;    // G1 · узелки
    { const known = new Uint8Array(n); known.set(this.detPlaceKnown); this.detPlaceKnown = known; }
    { const dt = new Uint8Array(n); dt.set(this.detached); this.detached = dt; }   // оторванные ноды
    const pn = new Float32Array(n); pn.set(this.pinned); this.pinned = pn;  // стабилизация · веса пинов
    const bk = new Uint8Array(n); bk.set(this.bucket); this.bucket = bk;    // G1 · узелки
    this.dirty = new Int32Array(n);
    this.cap = n;
    // СТРАЖ ПОЛНОТЫ: сверяем ФАКТ — длину каждой ПЕР-ТЕЛЬНОЙ ленты с новой ёмкостью.
    // Забытая лента ловится здесь, а не через NaN в геометрии кадром позже.
    // Ленты РЁБЕР (edge*) и рабочие стеки обхода растут своей функцией и законно короче —
    // это не реестр полноты, а разделение двух пространств (тела и рёбра), проверяемое грепом.
    // Страж только ОРЁТ: останавливать мир диагностике нельзя (первая же версия сделала это
    // ложно — приняла ленты рёбер за забытые ленты тел и погасила Вселенную).
    if (this._lifecycleAssert) {
      const short = [];
      for (const k in this) {
        if (k.indexOf('edge') === 0 || k.indexOf('_rev') === 0 || k.indexOf('attn') === 0) continue;
        const v = this[k];
        if (!v || typeof v.BYTES_PER_ELEMENT !== 'number') continue;
        if (v.length === oldCap) short.push(k + '=' + v.length);
      }
      if (short.length) console.error('[Intergentum] РЕЕСТР РОСТА НЕПОЛОН: ленты тел короче ёмкости ' + n + ' → ' + short.join(', ') +
        ' — чтение за границей даст undefined и NaN в геометрии');
    }
  };

  // M6·C 2D₁ · Миграция posX/posY тел в Local их roomIdx. Одноразовый вызов после сцены/спауна,
  // когда матрицы комнат уже устаканены. Считывает posX/posY как World и переписывает как Local.
  // Порядок: снизу вверх по цепи roomIdx — сначала внешние rooms корректно обновляют матрицы (свои posX
  // тоже в Local родителя, но у корневой parent=-1 → matrix — identity+translate(posX_мира), то есть tx уже
  // "мировая позиция корневой комнаты"; нам этого достаточно). Порядок тел безразличен, потому что чтение
  // матрицы через getRoomMatrix использует posX КОМНАТЫ, а комнаты сами тоже конвертируются.
  // Решение: сначала конвертируем только НЕ-ROOM тела (используя ТЕКУЩИЕ posX комнат как «мировые»),
  // потом ROOM тела корневые НЕ меняем (они уже в мире), вложенные ROOM конвертируем в Local родителя.
  Universe.prototype.migrateToLocal = function () {
    if (this._localSpace) return;   // идемпотентно
    const M = Graph.math, N = this.count;
    const out = { sx: 0, tx: 0, ty: 0 };
    for (let i = 0; i < N; i++) {
      if (!(this.flags[i] & 1) || this.cls[i] === CLS.ROOM) continue;
      const r = this.roomIdx[i];
      if (r < 0) continue;
      M.getRoomMatrix(this, r, out);
      this.set_fact_pos(i, (this.get_fact_pos_x(i) - out.tx) / out.sx, (this.get_fact_pos_y(i) - out.ty) / out.sx);
    }
    for (let r = 0; r < N; r++) {
      if (!(this.flags[r] & 1) || this.cls[r] !== CLS.ROOM) continue;
      const pr = this.roomIdx[r];
      if (pr < 0) continue;
      M.getRoomMatrix(this, pr, out);
      this.set_fact_pos(r, (this.get_fact_pos_x(r) - out.tx) / out.sx, (this.get_fact_pos_y(r) - out.ty) / out.sx);
      this.matGen[r] = (this.matGen[r] | 0) + 1;
    }
    this._localSpace = true;
  };

  // ПОЛЕ ВНИМАНИЯ УДАЛЕНО ЦЕЛИКОМ.
  // Фовеальное трение выпилено вместе с физикой, оставшиеся точки никто не читал, а само
  // внимание — часть ЭТАПА 3 (автоматизация стабилизации). Сейчас его нет и быть не должно.

  // Пересобрать порядок обхода: DFS от корней леса вниз по firstChild/nextSibling.
  // Гарантия: родитель стоит в списке РАНЬШЕ своих детей, значит за ОДИН проход анимации
  // вся цепочка сходится (ребёнок читает уже обновлённую позицию родителя).
  // Страховка: тела, не достижимые из корней (сироты при перелинковке), дописываются в хвост —
  // порядок для них хуже, но из анимации не выпадает никто.
  // Обход общий с анимацией. Родители предшествуют детям, без сортировки на такт.
  Universe.prototype.parentOrder = function () {
    if (this._orderDirty) this._rebuildOrder();
    return this._order;
  };
  Universe.prototype._rebuildOrder = function () {
    const n = this.count, ord = this._order, seen = this._orderSeen, stack = this._orderStack;
    const fl = this.flags, fc = this.firstChild, ns = this.nextSibling, par = this.parentIdx;
    seen.fill(0, 0, n);
    let m = 0, sp = 0;
    for (let i = 0; i < n; i++)
      if ((fl[i] & F_ALIVE) && par[i] < 0) stack[sp++] = i;
    while (sp > 0) {
      const v = stack[--sp];
      if (seen[v]) continue;
      seen[v] = 1; this._orderRank[v] = m; ord[m++] = v;
      for (let c = fc[v]; c >= 0; c = ns[c])
        if ((fl[c] & F_ALIVE) && !seen[c] && sp < stack.length) stack[sp++] = c;
    }
    for (let i = 0; i < n; i++) if ((fl[i] & F_ALIVE) && !seen[i]) { this._orderRank[i] = m; ord[m++] = i; }
    this._instantDirty = true;
    this.settle.fill(0, 0, n);   // при смене родителя меняется и источник цели
    this._orderN = m; this._orderDirty = 0;
    this.orderVersion++;
  };

  // разбудить тело (Демиург зовёт при спауне/смене целей у соседей)
  Universe.prototype.wake = function (i) {
    if (this.flags[i] & F_SLEEP) { this.flags[i] &= ~F_SLEEP; }
    this.settle[i] = 0;
  };

  // Цель ребёнка может оказаться между двумя координатами Float32. Если
  // уже стоим в ближайшей, пружине по этой оси остаётся погасить скорость.
  // Для пина переносим мировое смещение в исходную локальную систему.
  function springGap(x, delta, eps2) {
    return 2 * delta * delta >= eps2 && Math.fround(x + delta) === x ? 0 : delta;
  }

  // Далеко от начала координат целый шаг пружины иногда пропадает при
  // записи Float32. Копим только такие шаги к цели, до первого изменения оси.
  // Ниже eps/√2 по обеим осям работает обычный круговой порог снапа.
  function springPosition(u, i, x, y, nx, ny, dx, dy, eps2) {
    const stalledX = 2 * dx * dx >= eps2 && (nx - x) * dx > 0 && Math.fround(nx) === x;
    const stalledY = 2 * dy * dy >= eps2 && (ny - y) * dy > 0 && Math.fround(ny) === y;
    if (stalledX && u._carryX[i] * dx > 0) nx += u._carryX[i];
    if (stalledY && u._carryY[i] * dy > 0) ny += u._carryY[i];
    u.set_fact_pos(i, nx, ny);
    if (stalledX && u.get_fact_pos_x(i) === x) u._carryX[i] = nx - x;
    if (stalledY && u.get_fact_pos_y(i) === y) u._carryY[i] = ny - y;
  }

  // ═══════════════════ СКОУП ФАКТА (единственный) ═══════════════════
  // Двигает ВСЁ фактическое к целевому за шаг dt и возвращает признак «все цели достигнуты».
  // Цели здесь можно только ЧИТАТЬ. Зовётся из engine.animate_fact_to_targets_calculation,
  // который держит флаг скоупа. Проверяем его и в покое, когда записей может не быть.
  //
  // dt РЕАЛЬНЫЙ (кап в engine): на 120 Гц шаг вдвое мельче, движение вдвое короче, скорость та же.
  // dtFade — шаг ЛИНЕЙНЫХ каналов (ореол, падение прозрачности) по настенному времени (Д-9); не задан — dt (приёмки)
  Universe.prototype.animate_fact_to_targets_calculation = function (dt, dtFade) {
    const CFG = this.cfg;
    if (this._halted) return true;
    const n = this.count;
    const fl = this.flags;
    this.check_factial_scope();
    this._tickNo++;
    // timeSec НЕ здесь: расписание идёт по РЕАЛЬНОМУ времени и накапливается в engine.stable_tick,
    // а сюда приходит dt анимации (обрезанный капом). Смешивать их нельзя — под дросселем это
    // замедляло мир в 15 раз.
    const tel = this.tel;
    this._phaseName = 'tick-enter';
    if (this._lifecycleAssert && (this._tickNo % this._lifecycleEvery) === 0) this._structAssert();
    if (this._halted) return true;

    // Фаза A. Пружины ведут тела к целям, двигая родителей раньше детей.
    if (tel) tel.mark('layout');
    // M4a_a · Адаптивная скорость + snap — сохранены, но закон движения СМЕНЁН (цикл 0 «спокойный граф»):
    // ЭКСПОНЕНТА → КРИТИЧЕСКИ ДЕМПФИРОВАННАЯ ПРУЖИНА. У экспоненты скорость максимальна в первый
    // кадр после смены цели (16% пути/кадр при k=0.157) — глаз видел рывок (трасса: 71px/кадр,
    // константное отношение 0.843 — сигнатура экспоненты). У пружины скорость — состояние
    // (velX/velY), непрерывна всегда: плавный разгон, плавное торможение, смена цели на полпути
    // легальна. a = ω²·(цель−pos) − 2ω·v; полу-неявный Эйлер (v += a·dt; pos += v·dt),
    // Ускорение при перегрузке и ограничение шага описаны ниже.
    // Snap: близко К цели И медленно → точная постановка, v=0 (иначе не сходится checksum).
    const om0 = CFG.springOmega;
    const mref = CFG.movingRef;
    // Ф-1 (замер Э7а, вердикт 10k §4) · буст перегрузки — ОДИН на тик, от счётчика ПРОШЛОГО
    // тика. Было: om читал localMoving, инкрементируемый ПО ХОДУ цикла — скорость тела
    // зависела от его ПОЗИЦИИ В МАССИВЕ, а не от состояния сцены.
    const prevMoving = this.activeCount | 0;
    // Ф-1 · КЛАМП ГРАНИЦЫ УСТОЙЧИВОСТИ: полудискретный Шаг пружины неустойчив уже при
    // ω·dt≈0.8—1 (собственное число −1.6 → экспонента ×1.6/тик; замер Э7а: пик 6.5e15
    // при спауне 10k — буст заводил ω·dt в эту зону, а гвард «ω·dt≥1 → снап» охранял
    // НЕ ТУ границу). ω·dt ≤ 0.5 — математическая граница схемы (в 0.5 гашение скорости
    // dead-beat, монотонно), не тюнинг-константа. Закон Δpos=vel·dt точен — телепорт-
    // прибор харнесса держит его без переформулировки. Доезд на потолке ω=30 рад/с:
    // 99% за ~0.22с — «быстрое завершение под перегрузкой» (DESIGN §4) сохранено.
    const om = Math.min(om0 * (1 + prevMoving / mref), 0.5 / dt);
    const snapEps2 = CFG.snapEps * CFG.snapEps;
    const dt2 = dt * dt;
    // АНИМАЦИЯ ВЫКЛ (CFG.enableAnimations = false): факт мгновенно равен цели каждый кадр.
    const anim = CFG.enableAnimations !== false;

    // ════════ ПРОХОД 1: СНИМОК МИРОВЫХ ПОЗИЦИЙ ПИНОВ ════════
    // Строго ДО того, как сдвинулся хоть один факт, и ОТДЕЛЬНЫМ проходом — совмещать
    // со следующим НЕЛЬЗЯ: если комната лежит в массиве раньше своего пина, снимок взялся
    // бы от УЖЕ СДВИНУТОЙ цепочки, и точка отсчёта была бы потеряна.
    const s2 = this._pinScratch || (this._pinScratch = [0, 0]);
    const pins = this._stepPins, settle = this.settle;
    let pinCount = 0;
    if (anim) {
      // Заодно гасим неиспользуемую скорость. Снимок читает только позиции.
      // При смене типа пружины импульс по-прежнему не переносится между системами координат.
      for (let i = 0; i < n; i++) {
        if (settle[i] || !(fl[i] & F_ALIVE)) continue;
        if (!(this.get_pin_weight(i) > 0)) {
          if (!Object.is(this.get_fact_world_vel_x(i), 0) || !Object.is(this.get_fact_world_vel_y(i), 0))
            this.set_fact_world_vel(i, 0, 0);
          continue;
        }
        if (!Object.is(this.get_fact_vel_x(i), 0) || !Object.is(this.get_fact_vel_y(i), 0))
          this.set_fact_vel(i, 0, 0);
        Graph.math.localFactToWorld(this, i, this.get_fact_pos_x(i), this.get_fact_pos_y(i), s2);
        this.set_fact_pin_snap(i, s2[0], s2[1]);
        pins[pinCount++] = i;
      }
    }
    let localMoving = 0;
    const CLSR = CLS.ROOM;
    // ПОРЯДОК «РОДИТЕЛИ РАНЬШЕ ДЕТЕЙ» обязателен: цель ребёнка производна от ПОЗИЦИИ родителя.
    if (this._orderDirty) this._rebuildOrder();
    const ord = this._order, ordN = this._orderN;
    for (let k = 0; k < ordN; k++) {
      const i = ord[k];
      if (!(fl[i] & F_ALIVE)) continue;
      // ПРОХОД 2 ИДЁТ БЕЗ ПИНОВ: их ведёт проход 3 ОДНОЙ мировой пружиной.
      // Иначе локальная пружина обновит скорость по локальной цели, а позицию мы потом
      // перезапишем — скорость останется мусором.
      if (anim && this.get_pin_weight(i) > 0) continue;
      // ПАРЯЩИЕ (F_FLOAT) ведёт закон парения (float_fact_step), не цель: целевых у них нет (решение автора).
      // В счёт движущихся не входят — иначе вечно «едут» и бустят пружины всем.
      if (fl[i] & F_FLOAT) continue;
      const p = this.parentIdx[i];
      // Дети комнаты движутся в её координатах. У остальных цель зависит
      // от позиции родителя. Даже последний шаг родителя (1) должен дойти
      // до детей в этом проходе. Порядок обхода — от родителей к детям.
      if (anim && settle[i] && (p < 0 || this.cls[p] === CLSR || settle[p] === 2)) {
        if (settle[i] === 1) settle[i] = 2;
        continue;
      }
      // M6 · тело (в т.ч. КОМНАТА) с parentIdx>=0 — обычный узел tidy: цель = родитель.posX + slotDX/DY.
      // parentIdx<0 — корень леса: цель = собственный anchorX/Y (стопка корневых комнат пишет anchorY снаружи).
      let tx, ty;
      if (p < 0) {
        // Корневая комната хранит левый верхний угол, прочие тела — центр.
        // В обоих случаях якорь уже в нужной системе координат.
        tx = this.get_target_anchor_x(i); ty = this.get_target_anchor_y(i);
      } else if (this.cls[p] === CLSR) {
        // 2D₁ · граница метрики: interior root в Local своей комнаты. slotDX/DY уже в Local(комнаты). posX[p] в другой метрике — не участвует.
        tx = this.get_target_slot_x(i); ty = this.get_target_slot_y(i);
      } else {
        // Обычный tidy-ребёнок в той же Local, что и родитель.
        tx = this.get_fact_pos_x(p) + this.get_target_slot_x(i); ty = this.get_fact_pos_y(p) + this.get_target_slot_y(i);
      }
      const x = this.get_fact_pos_x(i), y = this.get_fact_pos_y(i);
      let dx = tx - x, dy = ty - y;
      if (!anim) {                       // анимация выключена — телепорт на цель, скорость в ноль
        tx = Math.fround(tx); ty = Math.fround(ty);
        if (x !== tx || y !== ty) {
          this.set_fact_pos(i, tx, ty);
          if (this.cls[i] === CLSR) this.matGen[i] = (this.matGen[i] | 0) + 1;
        }
        this.set_fact_vel(i, 0, 0);
        continue;
      }
      if (p >= 0 && this.cls[p] !== CLSR) {
        dx = springGap(x, dx, snapEps2);
        dy = springGap(y, dy, snapEps2);
      }
      const d2 = dx * dx + dy * dy;
      const vx = this.get_fact_vel_x(i), vy = this.get_fact_vel_y(i);
      const v2 = (vx * vx + vy * vy) * dt2;
      if (d2 < snapEps2 && v2 < snapEps2) {
        // Позиция и скорость сходятся независимо. Даже при совпадении позиции
        // надо погасить остаток скорости. Object.is различает +0 и −0 в ленте.
        tx = Math.fround(tx); ty = Math.fround(ty);
        if (!Object.is(x, tx) || !Object.is(y, ty)) {
          if (this.cls[i] === CLSR && (x !== tx || y !== ty)) this.matGen[i] = (this.matGen[i] | 0) + 1;
          this.set_fact_pos(i, tx, ty);
        }
        if (!Object.is(vx, 0) || !Object.is(vy, 0)) this.set_fact_vel(i, 0, 0);
        settle[i] = 1;
        continue;
      }
      const nvx = vx + (om * om * dx - 2 * om * vx) * dt;
      const nvy = vy + (om * om * dy - 2 * om * vy) * dt;
      this.set_fact_vel(i, nvx, nvy);
      springPosition(this, i, x, y, x + nvx * dt, y + nvy * dt, dx, dy, snapEps2);
      if (this.cls[i] === CLSR && (x !== this.get_fact_pos_x(i) || y !== this.get_fact_pos_y(i)))
        this.matGen[i] = (this.matGen[i] | 0) + 1;     // 2A: то же для промежуточных шагов
      localMoving++;
    }

    // ════════ ПРОХОД 3: МИРОВОЙ ШАГ ПРУЖИНЫ ЗАЛОЧЕННЫХ ════════
    // Суть всей работы: у пина ОДНА пружина вместо цепочки из N штук. Замер показал:
    // собственный путь пина был 0, а комнаты его цепочки прошли 104 и 65 px за секунду,
    // утащив его на 80 px. Здесь этого больше не происходит: восстанавливаем мировую позицию
    // из снимка (то есть отменяем всё движение цепочки) и делаем СВОЙ шаг к мировой цели.
    if (anim && pinCount) {
      const t2 = this._pinTScratch || (this._pinTScratch = [0, 0]);
      const l2 = this._pinLScratch || (this._pinLScratch = [0, 0]);
      for (let j = 0; j < pinCount; j++) {
        const i = pins[j];
        // ФАКТ: снимок, взятый ДО движения цепочки — именно он, а не текущая позиция
        const wx = this.get_fact_pin_snap_x(i), wy = this.get_fact_pin_snap_y(i);
        // ЦЕЛЬ: только из целевых величин (слоты + якорь) — закон дисциплины.
        // Она неподвижна между перекладками — пружине есть куда ехать без погони за целью.
        Graph.math.localTargetToWorld(this, i, t2);
        const x = this.get_fact_pos_x(i), y = this.get_fact_pos_y(i);
        const dx = springGap(x, t2[0] - wx, snapEps2), dy = springGap(y, t2[1] - wy, snapEps2);
        const vx = this.get_fact_world_vel_x(i), vy = this.get_fact_world_vel_y(i);
        let nx, ny, nvx, nvy;
        const d2 = dx * dx + dy * dy;
        const v2 = (vx * vx + vy * vy) * dt2;
        const snapped = d2 < snapEps2 && v2 < snapEps2;
        if (snapped) {
          // СНАП И ЗАСЫПАНИЕ ТОЖЕ В МИРОВЫХ: локальный порог здесь бессмыслен
          nx = t2[0]; ny = t2[1]; nvx = 0; nvy = 0;
        } else {
          nvx = vx + (om * om * dx - 2 * om * vx) * dt;
          nvy = vy + (om * om * dy - 2 * om * vy) * dt;
          nx = wx + nvx * dt; ny = wy + nvy * dt;
          localMoving++;
        }
        this.set_fact_world_vel(i, nvx, nvy);
        // ОБРАТНО В ЛОКАЛЬНЫЕ: вычитается УЖЕ НОВАЯ цепочка (после прохода 2) — именно так
        // компенсируется смещение комнат за этот кадр. Факт через факт — закон соблюдён.
        Graph.math.worldFactToLocal(this, i, nx, ny, l2);
        if (snapped) this.set_fact_pos(i, l2[0], l2[1]);
        else springPosition(this, i, x, y, l2[0], l2[1], dx, dy, snapEps2);
        if (this.cls[i] === CLSR && (x !== this.get_fact_pos_x(i) || y !== this.get_fact_pos_y(i)))
          this.matGen[i] = (this.matGen[i] | 0) + 1;
        // ЛОКАЛЬНАЯ СКОРОСТЬ ПИНА ОБНУЛЕНА проходом 1 и так и остаётся: пока тело залочено,
        // его состояние живёт в мировой скорости, локальная не используется.
      }
    }
    this.activeCount = localMoving;
    if (tel) tel.markEnd('layout');
    this._phaseGuard('layout->relax'); if (this._halted) return true;

    if (tel) tel.mark('relax');
    this.relaxCount = this._stepAppearance(dt, dtFade, anim);
    if (tel) tel.markEnd('relax');
    this._phaseGuard('relax->dirty'); if (this._halted) return true;

    // REBASE ЗДЕСЬ БОЛЬШЕ НЕ ЖИВЁТ. Он писал и цели, и факт всем телам изнутри анимации —
    // прямое нарушение обеих дисциплин. Теперь это особая операция отдельным шагом тика
    // (engine.rebase_if_need → global_move_world), после дросселя и до вывода в DOM.

    // Фаза D: dirty=alive + checksum + NaN-страж
    let d = 0, cs = 0 >>> 0;
    for (let i = 0; i < n; i++) if (fl[i] & F_ALIVE) {
      const x = this.get_fact_pos_x(i), y = this.get_fact_pos_y(i);
      if (this._nanGuard && !(Number.isFinite(x) && Number.isFinite(y))) {
        this._halted = true;
        console.error('[Intergentum] NaN в позиции i=' + i + ' на тике ' + this._tickNo);
        return;
      }
      this.dirty[d++] = i;
      cs = (Math.imul(cs ^ (x | 0), 2654435761) ^ (y | 0)) >>> 0;
    }
    this.dirtyN = d; this._checksum = cs;
    // ПРЕДИКАТ ПОКОЯ: ни одно тело не движется и ни один скаляр не доезжает.
    // Факт-рамки комнат добавляет к нему демиург (вторая половина скоупа факта).
    return this.activeCount === 0 && this.relaxCount === 0;
  };

  // Фаза C. Пока положение меняется, размер и остальные каналы могут уже
  // совпадать с целями. Сверяем их здесь, после шага всех пружин, включая пины.
  Universe.prototype._stepAppearance = function (dt, dtFade, anim) {
    const CFG = this.cfg, n = this.count, fl = this.flags;
    const boost = 1 + this.activeCount / CFG.movingRef;
    const ro = CFG.rateOpacity * dt * boost;
    const rm = CFG.rateMorph   * dt * boost;
    const rs = CFG.rateSize    * dt * boost;
    // СВОРАЧИВАНИЕ (цель меньше текущего) идёт своей ставкой: рождение и смерть раньше делили одну,
    // поэтому ускорение рождения ускоряло и смерть. Развели по направлению — калибруются независимо.
    const rsB = CFG.rateSizeBack  * dt * boost;
    const rmB = CFG.rateMorphBack * dt * boost;
    const snapEps = CFG.snapEps;
    const oSnap = !anim || ro >= 1, mSnap = !anim || rm >= 1, sSnap = !anim || rs >= 1;
    // G2 · glow — ЛИНЕЙНЫЙ канал (в отличие от opacity/morph/size). Причина: длительность
    // вспышки задана в мс и должна быть ПРЕДСКАЗУЕМОЙ — экспонента дала бы «почти погас,
    // но не совсем» бесконечно. Скорость разная на рост и на гашение — это проверка знака,
    // не автомат состояний.
    // Д-9: шаг — настенный (dtFade), длительности в мс выдерживаются и на медленных кадрах
    const dtL = dtFade > 0 ? dtFade : dt;
    const glowUp = anim ? dtL / (CFG.birthStickMs / 1000) : Infinity;
    const glowDn = anim ? dtL / (CFG.deathGlowFadeMs / 1000) : Infinity;
    // G2 · opacity: РОСТ — экспонента (быстрое проявление при рождении),
    // ПАДЕНИЕ — ЛИНЕЙНО со скоростью ghostFadePerSec. Падение бывает ровно в ОДНОМ
    // случае: одинокий узелок растворяется (цель ставит демиург). Линейность даёт ровно
    // заданные 5 секунд; экспонента тянула бы «почти ноль» бесконечно.
    const opFall = anim ? CFG.ghostFadePerSec * dtL : Infinity;
    const reapOp = CFG.ghostReapOpacity;
    const pending = this._appearancePending;
    let relaxActive = 0;
    for (let i = 0; i < n; i++) {
      if (!pending[i] || !(fl[i] & F_ALIVE)) continue;
      const op = this.get_fact_opacity(i), targetOp = this.get_target_opacity(i);
      const m = this.get_fact_morph(i), tm = this.get_target_morph(i);
      const w = this.get_fact_size_w(i), h = this.get_fact_size_h(i);
      const tw = this.get_target_size_w(i), th = this.get_target_size_h(i);
      const g = this.get_fact_glow(i), tg = this.get_target_glow(i);
      const sameMorph = Object.is(m, tm), sameSize = Object.is(w, tw) && Object.is(h, th);
      // Даже при полном совпадении каналов нулевая цель может требовать удаления.
      if (targetOp !== 0 && op === targetOp && g === tg && sameMorph && sameSize) { pending[i] = 0; continue; }

      const diff = targetOp - op;
      if (diff > 0) this.set_fact_opacity(i, (oSnap || diff < snapEps) ? targetOp : op + diff * ro);
      else if (diff < 0) this.set_fact_opacity(i, (-diff <= opFall) ? targetOp : op - opFall);
      // G2 · растворился до порога → в reap-очередь (Демиург сделает реальный free после тика).
      // Условие tgtOpacity===0 отсекает новорождённых (у них opacity=0, но цель=1).
      if (!(fl[i] & F_DYING) && targetOp === 0 && this.get_fact_opacity(i) <= reapOp) {
        // 2F · инвариант владения: tgtOpacity=0 легально пишет только демиург — узелкам и (РК) телам комнат.
        // F_DISSOLVE (64) — растворение по команде хозяина (demiurge.dissolve живой ноды, патч 3): законно, не аномалия
        if (tm > 0.5 && this.cls[i] !== CLS.ROOM && !(fl[i] & F_DISSOLVE)) console.error('[Intergentum] АНОМАЛИЯ: нода i=' + i + ' с tgtOpacity=0 — кто-то гасит живую в обход kill');
        fl[i] |= F_DYING; this._reap.push(i, this.gen[i]);
      }
      if (!sameMorph) {
        const d = tm - m;
        this.set_fact_morph(i, (mSnap || (d < snapEps && d > -snapEps)) ? tm : m + d * (d < 0 ? rmB : rm));
      }
      if (!sameSize) {
        // Направление и ставка независимы для осей, запись размера общая.
        const dw = tw - w, dh = th - h;
        this.set_fact_size(i,
          (sSnap || (dw < snapEps && dw > -snapEps)) ? tw : w + dw * (dw < 0 ? rsB : rs),
          (sSnap || (dh < snapEps && dh > -snapEps)) ? th : h + dh * (dh < 0 ? rsB : rs));
      }
      const dg = tg - g;
      if (dg > 0) this.set_fact_glow(i, (dg <= glowUp) ? tg : g + glowUp);
      else if (dg < 0) this.set_fact_glow(i, (-dg <= glowDn) ? tg : g - glowDn);
      // После записи берём округлённый факт из Float32. Один вклад на тело.
      if (this.get_fact_size_w(i) !== tw || this.get_fact_size_h(i) !== th ||
          this.get_fact_opacity(i) !== targetOp || this.get_fact_morph(i) !== tm ||
          this.get_fact_glow(i) !== tg) relaxActive++;
      // Даже уже прозрачное тело должно пройти проверку смерти.
      else if (targetOp !== 0) pending[i] = 0;
    }
    return relaxActive;
  };

  // ═══════════════ ЗАКОН ПАРЕНИЯ ═══════════════
  // Скоуп ФАКТА. Парящая бусина движется не к цели (целевых и укладочных у неё нет), а пружиной к ДВИЖУЩЕЙСЯ точке:
  //     точка(i, τ) = факт(родитель) + floatHome(i) + wiggle(i, τ)
  // Пружина та же (критическая, ω = springOmega): «палочка растёт» при рождении, скорость непрерывна при входе в укладку
  // и выходе из неё. Рёбра, мышь, «в кадре» читают факт — дрожат согласованно сами.
  // ФРУСТУМ (решение автора): анимируются только бусины в кадре (+ запас). За кадром факт ставится в точку без дрожи
  // и без пружины — чтобы при въезде камеры бусина была на месте, а не прилетала из старой. Фаза дрожи — функция часов
  // floatClock, скачка при въезде нет.
  // view = { x, y, scale, vw, vh } — камера (мир → экран), null — без отсева (все в кадре). enter — тела, вошедшие
  // в парение с прошлого шага (место в зазоре назначается здесь, один раз). Возвращает: сколько парящих в кадре.
  Universe.prototype.float_fact_step = function (dt, view, enter) {
    const C = this.cfg, n = this.count, fl = this.flags, CLSR = CLS.ROOM, M = Graph.math;
    this.check_factial_scope();
    if (this._orderDirty) this._rebuildOrder();
    if (enter && enter.length) { for (let k = 0; k < enter.length; k++) this._floatHome(enter[k]); enter.length = 0; }
    if (!(dt > 0)) dt = 0;
    this.floatClock = (this.floatClock || 0) + dt;
    const tau = this.floatClock, P = +C.floatPeriodSec || 1.6, A0 = +C.floatAmp || 0, TWO_PI = Math.PI * 2;
    const om = Math.min(+C.springOmega || 6.6, dt > 0 ? 0.5 / dt : 1e9), M2 = +C.floatViewMarginPx || 120;
    const w2 = this._flW2 || (this._flW2 = [0, 0]), ho = this._flHO || (this._flHO = [0, 0]);
    const EX = C.layoutOrientation === 'v' ? 0 : 1, EY = 1 - EX;   // оси укладки → мировые, один раз на шаг
    let inView = 0;
    for (let k = 0; k < this._orderN; k++) {
      const i = this._order[k];
      if (!(fl[i] & F_ALIVE) || !(fl[i] & F_FLOAT)) continue;
      const p = this.parentIdx[i];
      let bx = 0, by = 0;
      if (p >= 0 && (fl[p] & F_ALIVE) && this.cls[p] !== CLSR) { bx = this.get_fact_pos_x(p); by = this.get_fact_pos_y(p); }
      this._floatOff(i, EX, EY, ho); bx += ho[0]; by += ho[1];   // место — от ФАКТ-грани родителя (едет за его размером)
      let vis = true;
      if (view) {
        M.localFactToWorld(this, i, bx, by, w2);
        const sx = (w2[0] - view.x) * view.scale, sy = (w2[1] - view.y) * view.scale;
        vis = sx > -M2 && sy > -M2 && sx < view.vw + M2 && sy < view.vh + M2;
      }
      if (!vis) {   // за кадром: на месте, без дрожи и пружины
        if (this.get_fact_pos_x(i) !== bx || this.get_fact_pos_y(i) !== by) this.set_fact_pos(i, bx, by);
        this.set_fact_vel(i, 0, 0);
        continue;
      }
      inView++;
      if (A0 > 0) {
        const g = this.gen[i] | 0, h1 = M.hash01(i, g * 7 + 1), h2 = M.hash01(i, g * 7 + 2), h3 = M.hash01(i, g * 7 + 3), h4 = M.hash01(i, g * 7 + 4);
        const f1 = (0.8 + 0.4 * h1) / P, f2 = f1 * 1.5 * (0.9 + 0.2 * h2), A = A0 * (this.rscale[i] > 0 ? this.rscale[i] : 1);
        bx += A * Math.sin(TWO_PI * (f1 * tau + h3));
        by += A * 0.8 * Math.sin(TWO_PI * (f2 * tau + h4));
      }
      if (!(dt > 0)) continue;
      const dx = bx - this.get_fact_pos_x(i), dy = by - this.get_fact_pos_y(i);
      const vx = this.get_fact_vel_x(i), vy = this.get_fact_vel_y(i);
      const nvx = vx + (om * om * dx - 2 * om * vx) * dt, nvy = vy + (om * om * dy - 2 * om * vy) * dt;
      this.set_fact_vel(i, nvx, nvy);
      this.set_fact_pos(i, this.get_fact_pos_x(i) + nvx * dt, this.get_fact_pos_y(i) + nvy * dt);
    }
    this.floatInView = inView;
    return inView;
  };
  // СМЕЩЕНИЕ ПАРЯЩЕЙ ОТ ЦЕНТРА РОДИТЕЛЯ (мировые оси, локальные единицы комнаты) по его ФАКТ-размеру сейчас.
  // Полуразмер родителя — как у конца ребра: факт-размер × rscale × морф (у узелка — центр точки).
  Universe.prototype._floatOff = function (i, EX, EY, out) {
    const p = this.parentIdx[i];
    let hw = 0, hh = 0;
    if (this.floatHomeK_fact[i] > 0 && p >= 0 && (this.flags[p] & F_ALIVE)) {
      const m = this.get_fact_morph(p), s = (this.rscale[p] > 0 ? this.rscale[p] : 1) * (m < 0 ? 0 : (m > 1 ? 1 : m)) * 0.5;
      hw = this.get_fact_size_w(p) * s; hh = this.get_fact_size_h(p) * s;
    }
    const ghost = (+this.cfg.ghostW || 12) * (this.rscale[i] > 0 ? this.rscale[i] : 1);
    const d = hw * EX + hh * EY + this.floatHomeD_fact[i];
    const c = this.floatHomeC_fact[i] + this.floatHomeF_fact[i] * Math.max((hh * EX + hw * EY) * 2 - ghost, 0);
    out[0] = d * EX + c * EY; out[1] = d * EY + c * EX;
    return out;
  };
  Universe.prototype.get_float_home = function (i, out) {
    const EX = this.cfg.layoutOrientation === 'v' ? 0 : 1;
    return this._floatOff(i, EX, 1 - EX, out || [0, 0]);
  };
  // МЕСТО В ЗАЗОРЕ (один раз, при входе в парение). Смещение от родителя в его метрике, детерминированно (hash01).
  //   родитель — участник (нода / узелок-участник): зазор справа от его коробки, шириной в межколоночный зазор укладки
  //     (контур гарантирует: чужие поддеревья обходят его на всю высоту родителя). Колонки по числу ЖИВЫХ парящих
  //     сиблингов на момент входа: занятые места не уплотняются (никто не переезжает), освобождённые переиспользуются;
  //     переполнение уходит вправо (решение автора).
  //   родитель — парящая бусина (тул вызвал тул): правее неё на floatChainDX — цепочка растекается линией вправо.
  //   родитель — тело комнаты (корень острова): от локального нуля комнаты.
  Universe.prototype._floatHome = function (i) {
    if (!(this.flags[i] & F_ALIVE) || !(this.flags[i] & F_FLOAT)) return;
    const C = this.cfg, M = Graph.math, p = this.parentIdx[i], g = this.gen[i] | 0;
    const rs = this.rscale[i] > 0 ? this.rscale[i] : 1, ghost = (+C.ghostW || 12) * rs;
    const r1 = M.hash01(i, g * 11 + 5), r2 = M.hash01(i, g * 11 + 6);
    // В ОСЯХ УКЛАДКИ (D — глубина, C — сиблинги): в 'v' закон парения сам кладёт D вниз. Холодный путь: один раз на вход.
    // Число колонок (perCol) — по коробке родителя на момент входа; занятые места потом не переупаковываются.
    const V = C.layoutOrientation === 'v';
    if (p < 0 || !(this.flags[p] & F_ALIVE) || this.cls[p] === CLS.ROOM) {
      this.set_float_home(i, ghost * 2 + r1 * ghost * 2, (r2 - 0.5) * ghost * 6, 0, 0);
    } else if (this.flags[p] & F_FLOAT) {
      const dxc = (+C.floatChainDX || 34) * rs, jy = (+C.floatChainJitterY || 12) * rs;
      this.set_float_home(i, dxc + (r1 - 0.5) * dxc * 0.4, (r2 - 0.5) * 2 * jy, 0, 0);
    } else {
      const prs = this.rscale[p] > 0 ? this.rscale[p] : 1;
      const bwP = this.get_target_box_w(p) * prs, bhP = this.get_target_box_h(p) * prs;
      const H = Math.max(V ? bwP : bhP, ghost);
      const gap = (+C.floatGapPx || 14) * rs, step = (+C.floatColStep || 26) * rs;
      let nF = 0;
      for (let c = this.firstChild[p], gg = 0; c >= 0 && gg <= this.count; c = this.nextSibling[c], gg++)
        if (c !== i && (this.flags[c] & F_ALIVE) && (this.flags[c] & F_FLOAT)) nF++;
      const perCol = Math.max(1, Math.floor(H / (ghost * 2.4)));
      const col = Math.floor(nF / perCol);
      this.set_float_home(i, gap + ghost * 0.5 + col * step + r1 * step * 0.6, 0, r2 - 0.5, 1);   // от грани родителя
    }
  };
  // Совместимость: приёмки и headless-прогоны зовут tick(dt).
  Universe.prototype.tick = function (dt) { return this.animate_fact_to_targets_calculation(dt); };

  // \u0421\u0442\u0430\u0440\u044b\u0439 _maybeRebase \u0423\u0414\u0410\u041b\u0401\u041d: \u043e\u043d \u043f\u0438\u0441\u0430\u043b \u0438 \u0446\u0435\u043b\u0438, \u0438 \u0444\u0430\u043a\u0442 \u0432\u0441\u0435\u043c \u0442\u0435\u043b\u0430\u043c \u0438\u0437\u043d\u0443\u0442\u0440\u0438 \u0430\u043d\u0438\u043c\u0430\u0446\u0438\u0438 \u0438 \u043f\u0443\u0431\u043b\u0438\u043a\u043e\u0432\u0430\u043b\n  // \u0434\u0435\u043b\u044c\u0442\u0443 \u0434\u043b\u044f \u043a\u0430\u043c\u0435\u0440\u044b \u043e\u0442\u0434\u0435\u043b\u044c\u043d\u044b\u043c \u043a\u0430\u043d\u0430\u043b\u043e\u043c. \u0422\u0435\u043f\u0435\u0440\u044c \u044d\u0442\u043e \u043e\u0441\u043e\u0431\u0430\u044f \u043e\u043f\u0435\u0440\u0430\u0446\u0438\u044f \u043e\u0442\u0434\u0435\u043b\u044c\u043d\u044b\u043c \u0448\u0430\u0433\u043e\u043c \u0442\u0438\u043a\u0430:\n  // engine.rebase_if_need() \u2192 engine.global_move_world(dx, dy) \u2014 \u0441\u0434\u0432\u0438\u0433\u0430\u0435\u0442 \u043a\u043e\u0440\u043d\u0435\u0432\u044b\u0435 \u043a\u043e\u043c\u043d\u0430\u0442\u044b, \u0442\u0435\u043b\u0430 \u0432\u043d\u0435\n  // \u043a\u043e\u043c\u043d\u0430\u0442 \u0438 \u043a\u0430\u043c\u0435\u0440\u0443 \u043e\u0434\u043d\u0438\u043c \u043f\u0440\u043e\u0445\u043e\u0434\u043e\u043c (\u0432\u043b\u043e\u0436\u0435\u043d\u043d\u043e\u0435 \u0435\u0434\u0435\u0442 \u0441\u0430\u043c\u043e \u2014 \u0445\u0440\u0430\u043d\u0435\u043d\u0438\u0435 \u043e\u0442\u043d\u043e\u0441\u0438\u0442\u0435\u043b\u044c\u043d\u043e\u0435).

  Graph.Universe = Universe;
})(window.Intergentum.graph);
