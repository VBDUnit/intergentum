// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · engine.js — сборка слоёв + ТИК. Реформа кадрового цикла.

   ДИСЦИПЛИНА ДВУХ СКОУПОВ. Порядок тика фиксирован и нарушаться не имеет права:

       1. отладочный генератор (churn) — ТОЛЬКО создаёт команды
       2. flush_commands()            — появление, смерть, ресайз, выпиливание мёртвых; будит дроссель
       3. calculate_targets_if_need() — СКОУП ЦЕЛЕЙ: укладка + стабилизация
       4. animate_fact_to_targets()   — СКОУП ФАКТА: единственное место, где двигается факт
       5. дроссель по предикату «все цели достигнуты»
       6. rebase_if_need()            — особая операция глобального сдвига мира
       7. render_to_dom()

   Почему именно так: цели физически не могут измениться ПОСЛЕ анимации, поэтому в DOM
   не может уйти кадр, в котором цели новые, а факт от прошлого шага. До реформы после анимации
   стояли отложенные события и уборка мусора, и каждая из них дописывала цели — работа
   стабилизатора молча отправлялась в мусор, а на экран уходило несогласованное состояние.

   ВРЕМЯ: dt РЕАЛЬНЫЙ (на 120 Гц шаг 8 мс, на 240 — 4 мс; анимация двигает на меньшее расстояние,
   а не пропускает шаги), кап сверху CFG.dtCap. Кап считается, а не выбирается на глаз: схема
   пружины устойчива при ω·dt ≤ 0.5, ω в шторм удваивается до 13.2, значит при 1/15 получилось бы
   0.88 (за границей), при 1/30 — 0.44 (с запасом). Никаких субтиков и аккумулятора: они делали
   поведение зависимым от того, сколько шагов влезло в кадр.

   ДРОССЕЛЬ: цели достигнуты → минимальный интервал между тиками растёт шагами до CFG.idleMaxSec;
   что-то не достигнуто ИЛИ пришла команда ИЛИ был ввод → wakeUpDude() сбрасывает в ноль. */
(function (Graph) {
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  if (Graph.__loaded_engine) { console.warn('[Intergentum] модуль engine: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_engine = 1;

  // ДВИЖОК — КОМПОНЕНТ. Каждый экземпляр — самостоятельный мир:
  // свой конфиг (this.cfg), свои счётчики скоупов (this.scope), свои приборы (this.stats = universe.stats),
  // свои слушатели и rAF; detach() снимает всё. Модульного CFG нет — на странице может жить сколько угодно движков.
  //   options.config   — переопределения настроек поверх умолчаний (Graph.makeConfig): { enableAnimations: false, … }
  //   options.capacity — начальная ёмкость Вселенной (растёт сама)
  //   options.autoRun  — false: attach не запускает свой rAF-цикл, такт двигает хозяин вызовом engine.step(dtSec)
  //                      (стенды, офскрин-рендер, синхронизация нескольких движков). По умолчанию true.
  function Engine(options) {
    options = options || {};
    this.cfg = Graph.makeConfig(options.config);
    this.inputPort = options.inputPort || null;
    this.scope = Graph.makeScope();
    this.telemetry = new Graph.Telemetry(this.cfg);
    this.camera = new Graph.Camera(this.cfg);
    this.universe = new Graph.Universe(options.capacity || 1024, { cfg: this.cfg, scope: this.scope });
    this.debug = new Debug(this);         // отладка (Д-15): describe / find / check / show — только консоль и тесты
    this.stats = this.universe.stats;     // приборы экземпляра: relax, stab, stab2, director, input, poolAudit, lastError, …
    this.hostRenders = 0;                 // счётчик рендеров оболочки-хозяина (пишет хозяин; HUD показывает)
    this._subs = [];                      // подписки экземпляра (window/host/observer) — снимаются в detach()
    this._autoRun = options.autoRun !== false;
    // options.startScenario — false: attach не строит демо-мир (граф строит хозяин — из модели мира); clear в HUD тоже
    // не возвращает демо-сцену (запрос фронтенда Д-2). По умолчанию true.
    this._startScenario = options.startScenario !== false;
    // ТЕМА НАРУЖУ (запрос фронтенда Д-4): onThemeApplied(name, palette) — после каждого применения темы; palette —
    // Graph.THEMES[name] (только чтение). Текущая — engine.getTheme().
    this.onThemeApplied = null;
    this.demiurge = new Graph.Demiurge(this.universe);
    // options.hostLifecycle — true: жизнью тел управляет хозяин (патч 3): движок не растворяет бусины сам, не каскадит
    // смерти комнат, не судит комнату; растворение — demiurge.dissolve. По умолчанию false (стенды движка).
    this.demiurge.hostLifecycle = options.hostLifecycle === true;
    // СОБЫТИЯ ПОСЛЕ ТАКТА (патч 3): очередь, раздаётся в конце stable_tick — вне скоупов, обработчик может класть команды.
    this._evq = []; this._prioLast = -1; this._prioLastGen = -1; this._inTick = false; this._clearReq = false;
    //   onPriorityChanged(id | null, info) — info = { i, activityId, reason: 'pointer'|'resize'|'wheel'|'fly'|'host'|'death' }
    //   onNodeResized(id, info)            — info = { i, activityId, w, h } (логические), по отпусканию ресайза
    this.onPriorityChanged = null; this.onNodeResized = null;
    this.dom = new Graph.DomBackend(this.cfg);
    this.dom.onThemeApplied = (n, pal) => { const f = this.onThemeApplied; if (typeof f === 'function') { try { f(n, pal); } catch (e) { console.error('[Intergentum] onThemeApplied:', e); } } };
    // СОДЕРЖИМОЕ НОД (контракт §7ж): события контролов наружу — (nodeId, type, payload) => …; задаёт хозяин
    this.onNodeEvent = null;
    // ПРАВИЛО КОЛЕСА НАД СОДЕРЖИМЫМ (решение автора): (ctx) => 'content' | 'camera'; ctx = { nodeId, lod, control, event }.
    // null — колесо всегда камера. Частный случай: (c) => c.lod === 2 && c.control && c.control.canScroll(c.event) ? 'content' : 'camera'.
    this.wheelPolicy = null;
    // отладочный поставщик сцены (testfeed.js) — из набора отладки движка (debug-flag.js); выключен — null
    this.testfeed = Graph.TestFeed ? new Graph.TestFeed(this.demiurge) : null;
    // СЛОЙ ОВЕРЛЕЯ: линии и объекты поверх нод. Нет overlay.js — движок работает без слоя.
    // События наружу (задаёт хозяин): onOverlayClick(h, info), onOverlayHover(h | −1, info), onOverlayOrphan(h) —
    // тело конца умерло; без обработчика экземпляр удаляется сам.
    this.overlay = Graph.Overlay ? new Graph.Overlay(this) : null;
    // ЭФФЕКТЫ ТЕЛ (node-fx.js, 10.10.2026): вспышки фона и др.; ручки — addNodeEffect / removeNodeEffect / flashNode / stopFlash
    this.nodeFx = Graph.NodeFx ? new Graph.NodeFx(this) : null;
    // ЗВУК (audio.js, Д-40): выключен и ленив — до engine.audio.enable(true) контекста звука нет, работы ноль
    this.audio = Graph.Audio ? new Graph.Audio(this) : null;
    // РЕЖИМ РИСОВАНИЯ СТРЕЛОК (draw-links.js, 12.10.2026): ручки — startDrawLinks / stopDrawLinks; события — onLinkDrawn,
    // onLinkDrawCancelled. Нет файла на странице — ручки молча false.
    this.draw = Graph.DrawLinks ? new Graph.DrawLinks(this) : null;
    // ЦЕЛИ ПЕРЕТАСКИВАНИЯ (drag-targets.js, Д-34): nodeAt / setDropTargets / addDropTargets / dragPointer. Нет файла — ручки молча no-op.
    this.dragT = Graph.DragTargets ? new Graph.DragTargets(this) : null;
    this.onLinkDrawn = null; this.onLinkDrawCancelled = null;
    // наведение на допустимую цель во время протяжки (fromId, toId, info = { from, to, h, setTooltip(text), tooltip })
    this.onLinkDrawSnapEnter = null; this.onLinkDrawSnapLeave = null;
    if (this.testfeed) this.testfeed.overlay = this.overlay;
    this.onOverlayClick = null; this.onOverlayHover = null; this.onOverlayOrphan = null;
    // СОБЫТИЯ УКАЗАТЕЛЯ ПО ТЕЛАМ (10.10.2026; задаёт хозяин). id — «i.gen» (как onNodeEvent); info = { i, bead, rect, sx, sy },
    // rect — экранный прямоугольник тела {x, y, w, h} (холст). Наведение — одно на нодах и узелках (info.bead).
    //   onNodeHover(id | null, info)   — смена тела под курсором (null — ушли с тела)
    //   onNodeClick(id, info)          — клик без сдвига по ноде (узелок — прежний director.onBeadClick)
    //   onNodeDblClick(id, info)       — двойной клик; вернуть false — отменить перелёт камеры по умолчанию
    this.onNodeHover = null; this.onNodeClick = null; this.onNodeDblClick = null;
    //   onNodeIconClick(id, info)      — щелчок по значку в шапке ноды (Д-12), ПОСЛЕ onNodeClick; info += { x, y, event }
    this.onNodeIconClick = null;
    this.onNodePointerHover = null; // (ключ, info | null), включая уход конкретного указателя
    this._hovers = new Map();
    this._hoverCounts = new Map();
    // DIRECTOR: жесты над нодами; tick — первым шагом такта (Р3).
    this.director = Graph.Director ? new Graph.Director(this.universe, this.demiurge, this.camera) : null;
    if (this.director) this.director.onResizeEnd = (i, w, h) => this._queueResized(i, w, h);
    this._raf = 0;
    this._prevTick = 0;      // время последнего ИСПОЛНЕННОГО тика
    this._minInterval = 0;   // дроссель покоя (сек)
    this._running = false;
    this._tmp = { x: 0, y: 0 };
  }

  // Единственный способ сбросить дроссель. Зовут: flush_commands (были команды) и ввод (пан/зум/курсор).
  Engine.prototype.wakeUpDude = function () { this._minInterval = 0; };

  Engine.prototype.attach = function (host) {
    const CFG = this.cfg;
    this.dom.attach(host);
    this.dom.engine = this;
    this.demiurge._eng = this;   // Д-26: очередь событий движка для «тело освобождено»
    if (this.overlay) this.overlay.attach(this.dom.overlayLayer);
    this.universe.tel = this.telemetry;   // профайлер фаз
    this.dom.tel = this.telemetry;
    // хук стресс-кнопок HUD → TestFeed (0 = очистить и вернуть сцену с рефа)
    this.dom.onStress = (n) => {
      if (!this.testfeed) return;
      if (n === 0) { this.clearWorld(); if (this._startScenario) this.testfeed.runScenario();
        const S = this.scope; S.fact = 1; try { this.universe.migrateToLocal(); } finally { S.fact = 0; }
        this._armFit(); }
      else { this.testfeed.spawnStress(n); this._armFit(); }
      this.demiurge.aligner.invalidateAll();   // цели пересчитает шаг 3 — не звать укладку из ввода
      this.wakeUpDude();
    };
    // хук churn-ручки HUD → TestFeed (непрерывные рождения/смерти)
    this.dom.onChurn = (on) => { if (!this.testfeed) return; this.testfeed.churn = on ? CFG.churnRate : 0; this.wakeUpDude(); };
    // смена констант укладки со стенда: помечаем лес грязным, считает шаг 3
    this.dom.onLayout = (mode) => {
      CFG.layoutMode = mode;
      this.demiurge.aligner.invalidateAll();
      for (let i = 0; i < this.universe.count; i++) if (this.universe.wake) this.universe.wake(i);
      this.wakeUpDude();
    };
    this._resize();
    this._bindInput(host);
    // РАЗМЕР И ПОЛОЖЕНИЕ ХОСТА. Компонент живёт в любом контейнере, поэтому размер берётся у ХОСТА (ResizeObserver),
    // а не у окна; положение на странице (для экранных координат указателя) меняют ещё прокрутка и размер окна.
    const onGeom = () => { this._resize(); this.wakeUpDude(); };
    if (typeof ResizeObserver !== 'undefined') { this._ro = new ResizeObserver(onGeom); this._ro.observe(host); }
    this._on(window, 'resize', onGeom);
    this._on(window, 'scroll', () => { this._hostRect = host.getBoundingClientRect(); }, { capture: true, passive: true });
    if (this._startScenario && this.testfeed) this.testfeed.runScenario();          // стартовая сцена (холодный путь, вне тика)
    // Конверсия координат в Local(roomIdx) до первого тика — это ЗАПИСЬ ФАКТА, значит идёт
    // в скоупе факта (иначе set_fact_pos законно бросит исключение).
    { const S = this.scope; S.fact = 1; try { this.universe.migrateToLocal(); } finally { S.fact = 0; } }
    this.demiurge.aligner.invalidateAll();  // первый тик посчитает цели сам, в своём скоупе
    // камера: показать сцену целиком-ish
    this.camera.x = -80; this.camera.y = -120; this.camera.scale = 0.6;
    this.camera._dirty = true;
    // облёт по покою и при запуске (решение автора 10.10.2026): на GUI-ноду, если есть (cameraStartOnGui), иначе — сцена
    if (this.cfg.cameraStartOnGui !== false) this._armFit();
    this._running = true;
    this._prevTick = performance.now();

    const loop = (now) => {
      // СТРАЖ ЦИКЛА: исключение в кадре раньше умирало молча (rAF не перепланирован, панель жива →
      // выглядит как «зависло», улик ноль). Стек сохранён, смерть громкая, цикл СТОП.
      try { this.frame(now); } catch (e) {
        this.stats.lastError = { stack: String(e && e.stack || e), tick: this.universe._tickNo, when: Date.now() };
        console.error('[Intergentum] КАДРОВЫЙ ЦИКЛ МЁРТВ на тике ' + this.universe._tickNo + ':\n' + (e && e.stack || e));
        this._running = false;
        return;
      }
      this._raf = requestAnimationFrame(loop);
    };

    if (this._autoRun) this._raf = requestAnimationFrame(loop);
    return this;
  };
  // ── КАДР ЭКРАНА (10.10.2026: публичный — для внешнего глобального таймера при autoRun: false) ──
  // То же, что делает собственный цикл: анимации оверлея и эффекты тел — каждый кадр, мимо дросселя; тик мира — только
  // если прошёл минимальный интервал дросселя покоя (отметка времени при пропуске НЕ двигается — время не теряется).
  // now — performance.now() / отметка rAF, мс. Исключение не ловится: страж — у вызывающего (как у loop).
  Engine.prototype.frame = function (now) {
    if (!this._running) return false;
    // часы хозяина пошли назад или другая шкала времени — не застрять навсегда (now − prevTick < 0 вечно)
    if (now < this._prevTick) this._prevTick = now;
    if (this.overlay) this.overlay.animTick();
    if (this.nodeFx) this.nodeFx.tick(now);
    const panned = this.draw?.tick(now);   // протяжка стрелки: конец под курсором, прилипание, автопан; вход/выход вида
    if (this.dragT) this.dragT.tick(now, panned);   // цели перетаскивания: вид «не целей», автопан сессии
    if (this.audio && this.audio.on) this.audio.onFrame();   // Д-40: камера прыгнула — голоса досрочно
    if ((now - this._prevTick) / 1000 < this._minInterval) {
      // ЛЁГКИЙ ПРОХОД ПАРЕНИЯ: мир спит, а бусины в кадре парят — свой скоуп факта (скоуп целей закрыт) только для них
      // и обычный вывод (кэш рендера держит осевшую сцену без мутаций). Нет парящих в кадре — ноль работы.
      if (this._floatBusy) {
        const S = this.scope;
        if (S.targets === 0 && S.fact === 0) {
          const dt = Math.min(Math.max(0, (now - (this._floatFrameT || now)) / 1000), this.cfg.dtCap) * this.cfg.timeScale;
          S.fact = 1;
          try { this._floatStep(dt); } finally { S.fact = 0; }
          this.dom.writeFrame(this.camera, this.universe, this.telemetry, this.demiurge);
        }
      }
      this._floatFrameT = now;
      return false;
    }
    this._floatFrameT = now;
    const frameStart = now;
    let dtReal = (now - this._prevTick) / 1000;
    this._prevTick = now;
    if (!(dtReal > 0)) dtReal = 0;
    this.stable_tick(dtReal * this.cfg.timeScale);
    this.telemetry.pushFrame(performance.now() - frameStart);
    return true;   // тик мира исполнен
  };
  // СОСТОЯНИЕ СНА — для внешнего таймера, чтобы он мог уснуть сам. now — мс (как в frame).
  //   tickInMs — через сколько мс дроссель разрешит следующий тик мира (0 — сейчас; мир бодрствует, пока minInterval = 0)
  //   animBusy — оверлей или эффекты тел хотят каждый кадр экрана (мигание маркеров, вспышки)
  //   dueInMs  — когда звать frame в следующий раз: 0, если animBusy, иначе tickInMs
  // Ввод (указатель, колесо) будит движок сам (wakeUpDude) — внешний таймер должен проснуться и на события хоста.
  Engine.prototype.idleState = function (now) {
    const mi = this._minInterval, tickIn = Math.max(0, this._prevTick + mi * 1000 - now);
    const busy = !!((this.overlay && this.overlay.animBusy && this.overlay.animBusy()) || (this.nodeFx && this.nodeFx.busy()) || (this.draw && this.draw.busy()) || (this.dragT && this.dragT.busy()) || this._floatBusy);
    return { sleeping: mi > 0, minIntervalSec: mi, tickInMs: tickIn, animBusy: busy, dueInMs: busy ? 0 : tickIn };
  };
  // ОДИН ТАКТ ПО ВЫЗОВУ ХОЗЯИНА (при autoRun: false; при своём цикле тоже законно — тот же путь, что кадр).
  Engine.prototype.step = function (dtSec) { this.stable_tick(dtSec > 0 ? dtSec : 0); };

  // ─────────────────────────── ОДИН ТИК ───────────────────────────
  // ДВА ВРЕМЕНИ, и это принципиально:
  //   dtReal — сколько ВРЕМЕНИ ПРОШЛО на самом деле. По нему живут РАСПИСАНИЕ (разворот узелка,
  //            суд узелка) и ГЕНЕРАТОР СОБЫТИЙ (churn). Капа НЕТ.
  //   dtAnim — шаг АНИМАЦИИ, обрезанный капом устойчивости пружины.
  //
  // ПОЧЕМУ РАЗДЕЛЕНО (дефект, пойманный автором: «ноды ОЧЕНЬ редко появляются»): кап стоял на
  // ОБЩЕМ dt, и под дросселем получалось, что за 0.5 секунды реального времени мир проживал
  // 1/30 — время шло в 15 раз медленнее настенного. Кап нужен ТОЛЬКО пружине (чтобы не взорвалась
  // на большом шаге), а не времени мира.
  Engine.prototype.stable_tick = function (dtReal) {
    this._inTick = true;
    try { this._stableTick(dtReal); } finally { this._inTick = false; }
    this._flushEvents();
    if (this._clearReq) { this._clearReq = false; this.clearWorld(); }
  };
  Engine.prototype._stableTick = function (dtReal) {
    const CFG = this.cfg;
    const t = this.telemetry;
    const dtAnim = dtReal > CFG.dtCap ? CFG.dtCap : dtReal;
    const dtFade = dtReal > CFG.fadeDtCap ? CFG.fadeDtCap : dtReal;   // Д-9: линейные каналы — по настенному времени

    // 0. КАМЕРА: плавный перелёт (flyTo). До Director'а — он видит «камера двигается» и стравливает под шумок.
    this._flyStep();
    // 0½. УДЕРЖАНИЕ «УПОРЯДОЧИТЬ»: стабилизация выключена, пока факт не догонит цель (или таймаут).
    this._arrangeHoldStep(dtReal);

    // 0. DIRECTOR: указания ради пользователя (сейчас — сторож сессии жеста; потом пины/стравливание).
    //    Пишет только входные ленты; исполняют их шаги 3 и 4 этого же кадра. Пока идёт перемотка или удержание
    //    «упорядочить» — молчит (пины сняты; при выходе первым же тиком запинит что нужно).
    if (this.director && !this._scrub && !this._arrangeHold) this.director.tick(dtReal);
    if (this._arrangeOnce) this._applyArrange();

    // 1. Отладочный генератор. Только кладёт команды, ничего не считает и дроссель не будит:
    //    пробуждение получится естественным следствием того, что команды увидит шаг 2.
    if (this.testfeed) this.testfeed.step(dtReal);

    // 2. КОМАНДЫ: появление, смерть, ресайз, выпиливание догасших. Единственное место, где
    //    сущности создаются и уничтожаются. Мгновенная запись факта здесь легальна.
    this.universe.timeSec += dtReal;                 // расписание — по РЕАЛЬНОМУ времени
    if (this.demiurge.flush_commands()) this.wakeUpDude();
    if (this.input) this.input.checkTargets();

    // 3. СКОУП ЦЕЛЕЙ: укладка + стабилизация. Больше цели не пишет никто и нигде.
    const tk0 = performance.now();
    this.demiurge.calculate_targets_if_need(dtReal);
    { const v = performance.now() - tk0, a = t.emaAlpha; t.ph.targets = (t.ph.targets || 0) + (v - (t.ph.targets || 0)) * a; }
    // ОРИЕНТАЦИЯ: общий план по НОВЫМ целям (они посчитаны строкой выше) — один раз после переключения
    if (this._orientFit) { this._orientFit = false; this._overviewByTargets(CFG.cameraFlyDurSec); }

    // 4. СКОУП ФАКТА: единственное место, где двигается факт. Возвращает «все цели достигнуты».
    const an0 = performance.now();
    const goals = this.animate_fact_to_targets_calculation(dtAnim, dtFade);
    this.director?.consumed();
    // РАСПИСАНИЕ ДЕРЖИТ МИР БОДРСТВУЮЩИМ. Отложенное событие (разворот узелка в ноду, суд узелка)
    // ждёт СИМУЛИРОВАННОГО времени, а оно растёт только когда тик исполняется. Если считать мир
    // спящим, пока цели достигнуты, стартовая сцена застывает узелками навсегда: узелок стоит
    // на своей цели → дроссель усыпляет → время не идёт → разворот не срабатывает → узелок стоит.
    // Автор ловил это как «при запуске надо нажимать clear, чтобы появились ноды».
    const pending = this.demiurge._evLive > 0;
    { const v = performance.now() - an0, a = t.emaAlpha; t.ph.tick = (t.ph.tick || 0) + (v - (t.ph.tick || 0)) * a; }
    t.counters.ticks++;

    // 5. Дроссель покоя.
    // анимация оверлея (твин прозрачности, импульс, кадры) держит мир бодрствующим — иначе дроссель заморозит её
    if (goals && !pending && !this._fly && !this._arrangeHold && !(this.overlay && this.overlay.animating())) {   // перелёт камеры / удержание «упорядочить» — дроссель не растёт (полный fps)
      if (this._minInterval < CFG.idleMaxSec) this._minInterval += CFG.idleStepSec;
      if (this._minInterval > CFG.idleMaxSec) this._minInterval = CFG.idleMaxSec;
    } else this._minInterval = 0;

    // Авто-облёт (13.10.2026, решение автора, вариант «в»): GUI-нода появилась — камера СРАЗУ на неё (один раз, мгновенно,
    // ещё до того, как пользователь что-то увидел); по покою — плавная поправка, только если плашка заметно уехала. Без
    // GUI — по покою плавный перелёт на общий план. Любая навигация до покоя (пан, зум, перелёт снаружи) снимает облёт
    // целиком — см. _flyToView / cancelFly.
    if (this._fitArmed) {
      if (!this._fitPlaced && CFG.cameraStartOnGui !== false) {
        const g = this._guiBody();
        if (g >= 0 && this.universe.get_target_size_w(g) > 0) { this._fitPlaced = true; this._autoCam(() => this.flyTo([g], 0, { noPriority: true })); }
      }
      this._fitCalm = goals ? (this._fitCalm | 0) + 1 : 0;
      if (this._fitCalm >= CFG.fitCalmFrames) { this._fitArmed = false; this._fitScene(); }
    }

    // 6. Особая операция: глобальный сдвиг мира, если центр тяжести ушёл слишком далеко.
    this.rebase_if_need();

    // 6¼. Жест камеры человека — ход не чаще такта (Д-29); снимок камеры для начала следующего жеста
    this._camGestureFlush();

    // 6½. Наведённое тело ушло из-под неподвижного курсора (уехало, сжалось, умерло) — сообщить уход (как у оверлея).
    if (this.input) this.input.refreshHover();


    // 7. Вывод в DOM.
    this.telemetry.counters.reactRenders = this.hostRenders | 0;
    const wr0 = performance.now();
    this.dom._ivOn = typeof this.onInViewChanged === 'function';   // Д-22: проход «в кадре» ведёт рендер, только если слушают
    this.dom.writeFrame(this.camera, this.universe, this.telemetry, this.demiurge);
    { const v = performance.now() - wr0, a = t.emaAlpha; t.ph.write = (t.ph.write || 0) + (v - (t.ph.write || 0)) * a; }
    if (this.dom._ivOn) this._inViewSettle();
  };
  // ── «КТО В КАДРЕ» ПОСЛЕ ДВИЖЕНИЯ КАМЕРЫ (Д-22, 12.10.2026; решение автора: после пана / зума / перелёта) ──
  // Рендер ведёт набор «в кадре по геометрии» (ноды и узелки, без комнат, без отсева по мелкости — как isOnScreen) и
  // флаг смены. Пока камера едет (пан, зум, перелёт) — событие копится; в первом такте, где камера стоит, — одно
  // событие с итоговой разницей против прошлого события (тело, которое вошло и вышло за время пана, не попадает).
  // Камера стоит, а тела въехали / уехали сами (перекладка, рождение, смерть) — событие в том же такте.
  // onInViewChanged(entered: [id], left: [id], info { enteredIdx, leftIdx, total }); id — «i.gen» (ушедшее умершее — со
  // своим старым поколением). Первое событие после назначения обработчика — все, кто в кадре, во entered.
  Engine.prototype._inViewSettle = function () {
    const c = this.camera, L = this._ivCam || (this._ivCam = [NaN, NaN, NaN, NaN, NaN]);
    const moving = !!this._fly || L[0] !== c.x || L[1] !== c.y || L[2] !== c.scale || L[3] !== c.vw || L[4] !== c.vh;
    L[0] = c.x; L[1] = c.y; L[2] = c.scale; L[3] = c.vw; L[4] = c.vh;
    const D = this.dom;
    if (moving || !D._ivDirty) return;
    D._ivDirty = false;
    const B = D._iv; if (!B) return;
    const ent = [], lft = [], entI = [], lftI = [];
    let total = 0;
    for (let i = 0; i < B.now.length; i++) {
      const n = B.now[i], m = B.em[i];
      if (n) total++;
      if (!n && !m) continue;
      const same = n && m && B.gen[i] === B.emGen[i];
      if (same) continue;
      if (m) { lft.push(i + '.' + B.emGen[i]); lftI.push(i); }
      if (n) { ent.push(i + '.' + B.gen[i]); entI.push(i); }
      B.em[i] = n; B.emGen[i] = B.gen[i];
    }
    if (!ent.length && !lft.length) return;
    try { this.onInViewChanged(ent, lft, { enteredIdx: entI, leftIdx: lftI, total }); } catch (err) { console.error('[Intergentum] onInViewChanged:', err); }
  };
  // кто в кадре сейчас (по запросу): id «i.gen» нод и узелков, чей экранный прямоугольник пересекает экран
  Engine.prototype.inViewBodies = function () {
    const u = this.universe, CL = Graph.Universe.CLS, out = [];
    for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && u.cls[i] !== CL.ROOM && this.isOnScreen(i)) out.push(i + '.' + (u.gen[i] | 0));
    return out;
  };

  // ─────────────────────── СКОУП ФАКТА (шаг 4) ───────────────────────
  // Открывает флаг скоупа, двигает ВСЁ фактическое и возвращает признак «все цели достигнуты».
  // Внутри: тела и комнаты (позиции, размеры, прозрачность, морф, ореол) + факт-рамки комнат.
  // Читать цели здесь можно, писать цели — КАТЕГОРИЧЕСКИ НЕТ.
  // dtFade (необязательно) — шаг линейных каналов (ореол, растворение) по настенному времени; без него — dt (Д-9)
  Engine.prototype.animate_fact_to_targets_calculation = function (dt, dtFade) {
    const S = this.scope;
    if (S.targets !== 0) throw new Error('[Intergentum] ДИСЦИПЛИНА: идёт установка целевых значений');
    if (S.fact !== 0) throw new Error('[Intergentum] ДИСЦИПЛИНА: установка фактических значений уже начата');
    S.fact = 1;
    try {
      const bodiesCalm = this.universe.animate_fact_to_targets_calculation(dt, dtFade);
      this._floatStep(dt);   // закон парения бусин вне укладки — после тел (родители уже сдвинуты), до рамок
      const framesCalm = this.demiurge.update_room_frames_fact_to_targets_calculation(dt);
      return bodiesCalm && framesCalm;
    } finally { S.fact = 0; }
  };

  // ── ПАРЕНИЕ БУСИН. Зовётся ТОЛЬКО в открытом скоупе факта: из такта (выше) и из лёгкого
  // прохода кадра экрана (frame), когда тик мира дросселем пропущен. Признак «есть парящие в кадре» держит кадры экрана
  // (idleState.animBusy), но не будит мир: дроссель покоя парящих не видит.
  Engine.prototype._floatStep = function (dt) {
    const c = this.camera, v = this._floatView || (this._floatView = { x: 0, y: 0, scale: 1, vw: 0, vh: 0 });
    v.x = c.x; v.y = c.y; v.scale = c.scale; v.vw = c.vw; v.vh = c.vh;
    // холст без размера (хост не разложен) — в кадре никого: анимировать нечего, бусины стоят в своих точках
    const n = this.universe.float_fact_step(dt, v, this.demiurge._floatEnter);
    this._floatBusy = n > 0;
    this._floatT = performance.now();
    return n;
  };
  // ───────────────── REBASE: особая операция (шаг 6) ─────────────────
  // Такт 1 — посчитать, насколько всё убежало (среднее позиций КОРНЕВЫХ комнат, без веса).
  // Такт 2 — если длина вектора больше порога, ОДИН РАЗ сдвинуть мир вместе с камерой.
  Engine.prototype.rebase_if_need = function () {
    const CFG = this.cfg;
    const u = this.universe, CLSR = Graph.Universe.CLS.ROOM;
    let sx = 0, sy = 0, m = 0;
    for (let r = 0; r < u.count; r++) {
      if (!(u.flags[r] & 1) || u.cls[r] !== CLSR || u.roomIdx[r] >= 0) continue;
      sx += u.get_fact_pos_x(r); sy += u.get_fact_pos_y(r); m++;
    }
    if (!m) return false;
    sx /= m; sy /= m;
    if (!Number.isFinite(sx + sy)) return false;   // на грязных данных не работаем (NaN < R² = false проваливал защиту)
    const R = CFG.rebaseRadius;
    if (sx * sx + sy * sy < R * R) return false;   // ← ПРОВЕРКА ПЕРВОЙ: не нужно — выход без сирены

    if (CFG.debugMode) window.alert('ВЫРАВНИВАНИЕ!!!!');

    const S = this.scope;
    if (S.targets !== 0) throw new Error('[Intergentum] ДИСЦИПЛИНА: идёт установка целевых значений');
    if (S.fact !== 0) throw new Error('[Intergentum] ДИСЦИПЛИНА: идёт установка фактических значений');
    // СКОУП REBASE снимает взаимное исключение целей и факта (решение автора); сами скоупы открываются как обычно.
    S.rebase = 1; S.targets = 1; S.fact = 1; S.layoutWrite = 1; S.layoutRead = 1;
    try {
      this.global_move_world(-sx, -sy);
    } finally { S.targets = 0; S.fact = 0; S.layoutWrite = 0; S.layoutRead = 0; S.rebase = 0; }
    return true;
  };

  // Единомоментно смещает ВСЕ цели, ВСЕ факты и камеру. Визуально для пользователя не меняется
  // ничего (как в 3ds Max при сдвиге всего вместе с камерой) — кроме фазы фоновой сетки, которая
  // считается от камеры и один раз сдвинется.
  //
  // ПОЧЕМУ ОДИН ЛИНЕЙНЫЙ ПРОХОД, А НЕ ОБХОД ВСЕХ СУЩНОСТЕЙ С ПЕРЕХОДОМ В МИРОВЫЕ И ОБРАТНО:
  // координаты тела хранятся ОТНОСИТЕЛЬНО его комнаты, поэтому достаточно сдвинуть корневые
  // комнаты (и цель, и факт) плюс тела вне комнат плюс камеру — всё вложенное едет само.
  // В такой форме нет ни одного перехода между метриками, значит ошибиться негде.
  Engine.prototype.global_move_world = function (dx, dy) {
    const u = this.universe, CLSR = Graph.Universe.CLS.ROOM;
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      if (u.roomIdx[i] >= 0) continue;            // член какой-то комнаты — едет со своей комнатой
      u.set_fact_pos(i, u.get_fact_pos_x(i) + dx, u.get_fact_pos_y(i) + dy);                 // ФАКТ
      u.set_target_anchor(i, u.get_target_anchor_x(i) + dx, u.get_target_anchor_y(i) + dy);  // ЦЕЛЬ
      // УКЛАДОЧНАЯ едет с миром (решение автора): иначе у всех корневых ложное напряжение размером с радиус
      // ребейза. Rebase держит открытыми и запись, и чтение укладочных (скоупы вкладываются).
      u.set_layout_anchor(i, u.get_layout_anchor_x(i) + dx, u.get_layout_anchor_y(i) + dy);       // УКЛАДОЧНАЯ
      if (u.cls[i] === CLSR) u.matGen[i] = (u.matGen[i] | 0) + 1;
    }
    // ОТОРВАННЫЕ: их место — мировое, сдвиг мира везёт и его
    { const L = this.demiurge._det; if (L && L.length) { const S = this.scope, was = S.targets; if (!was) S.targets = 1;
      try { for (const i of L) if ((u.flags[i] & 1) && u.detached[i]) u.detached_shift_target(i, dx, dy); } finally { if (!was) S.targets = 0; } } }
    this.camera.x += dx; this.camera.y += dy; this.camera._dirty = true;
    return true;
  };

  // взвести облёт (запуск, clear, стресс-спаун из HUD)
  Engine.prototype._armFit = function () { this._fitArmed = true; this._fitCalm = 0; this._fitPlaced = false; };
  // камерой двигает сам облёт — это не «навигация пользователя», флаг облёта не снимать
  Engine.prototype._autoCam = function (fn) { this._autoFit = true; try { return fn(); } finally { this._autoFit = false; } };
  Engine.prototype._guiBody = function () {
    const u = this.universe, G = Graph.Universe.CLS.GUI;
    for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && u.cls[i] === G) return i;
    return -1;
  };
  // облёт по покою
  Engine.prototype._fitScene = function () {
    const u = this.universe, cam = this.camera;
    const g = this.cfg.cameraStartOnGui !== false ? this._guiBody() : -1;
    if (g >= 0) {
      // куда встала бы камера сейчас (сухой прогон того же расчёта, что у flyTo) — сравнить с тем, где она
      const D = this._dryFly = { cx: 0, cy: 0, k: 0 };
      try { this._autoCam(() => this.flyTo([g], 0, { noPriority: true })); } finally { this._dryFly = null; }
      if (!(D.k > 0)) return;
      const V = this._view(), cx = cam.x + (V.x + V.w / 2) / cam.scale, cy = cam.y + (V.y + V.h / 2) / cam.scale;
      const moved = Math.hypot(D.cx - cx, D.cy - cy) * cam.scale, diag = Math.hypot(V.w, V.h) || 1;
      // «заметно уехала»: центр — больше 2 % диагонали видимой части, масштаб — больше 3 %
      if (moved > 0.02 * diag || Math.abs(Math.log(D.k / cam.scale)) > 0.03) this._autoCam(() => this.flyTo([g], undefined, { noPriority: true }));
      return;
    }
    this._autoCam(() => this.flyTo(null, undefined, { noPriority: true }));
  };

  // ═══════════════════════ ПУБЛИЧНЫЕ РУЧКИ КОМПОНЕНТА (06.10.2026, решения автора) ═══════════════════════
  // Все ручки пишут только флаги/входные ленты; исполняет такт. Ни одна не открывает скоупов.
  //
  // ПЕРЕМОТКА ВРЕМЕНИ (тайм-слайдер хозяина): setScrubbing(true) — пока перематывают, всё мгновенно: анимация выкл
  // (факт = цель), стабилизация и стравливание выкл, Director молчит, пины СНЯТЫ. setScrubbing(false) — флаги
  // возвращаются, первым же тиком Director запинит что нужно (напряжения нет: факт = цель = укладка).
  Engine.prototype.setScrubbing = function (on) {
    const CFG = this.cfg;
    on = !!on;
    if (on === !!this._scrub) return;
    if (on) this.cancelInput('history');
    const u = this.universe;
    if (on) {
      // ПОДАВЛЕНИЕ, А НЕ ПРАВКА КОНФИГА (19.10.2026, разрешение автора): флаги стабилизаций и стравливания — выбор пользователя,
      // перемотка их не трогает; она ставит бит u.stabSuppress (1). Было: сохранить флаги → false → вернуть сохранённое; вместе с
      // удержанием «упорядочить» (тот же приём) порядок вызовов мог вернуть false навсегда (гонка, проход скрытой вкладки фронта).
      this._scrubSaved = { a: CFG.enableAnimations };
      CFG.enableAnimations = false;
      u.stabSuppress = (u.stabSuppress | 0) | 1;
      for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && u.get_pin_weight(i) > 0) u.set_pin_weight(i, 0);
      u.clear_relax_requests();
    } else {
      const s = this._scrubSaved || {};
      CFG.enableAnimations = s.a;
      u.stabSuppress = (u.stabSuppress | 0) & ~1;
    }
    this._scrub = on;
    for (let i = 0; i < u.count; i++) if (u.flags[i] & 1) u.wake(i);
    this.wakeUpDude();
  };

  // УПОРЯДОЧИТЬ: цель = укладка у ВСЕХ (visibleOnly=false) или у видимых (true). Делается следующим тиком: стравливание
  // долей 1.0 без потолка скорости и без физики (ровно на укладку). Потом — «удержание»: анимация идёт, стабилизация
  // и Director выключены, пока факт не догонит цель (или CFG.arrangeHoldMaxSec), иначе перекладка в этот момент
  // поставила бы пины на факт посреди пути (решение автора, вариант «б»). Пины снимаются; после удержания Director пинит.
  // opts.detached (по умолчанию true) — оторванные ноды тоже встают на место укладки
  // ── ОРИЕНТАЦИЯ УКЛАДКИ ──
  // 'h' — дети справа, корневые стопкой вниз; 'v' — дети снизу, корневые рядом вправо. Одна на весь движок.
  // Ручка пишет конфиг и флаги, скоупов не открывает: переукладку делает путь «упорядочить всё» (стабилизация молчит, пока
  // факт не доедет — иначе пины держали бы старые места), парящие места не меняют (оно в осях укладки — сами
  // окажутся под родителем), камера — общий план по новым целям сразу после скоупа целей этого такта.
  // ── Д-42 · СВЯЗИ ДЛЯ УКЛАДКИ (TZ_D42_v3_gibridnaya_ukladka.md) ──
  // pairs — [[refA, refB, вес], …] на весь мир, заменяет прежний набор. Ref — индекс, «i.gen» или activityId.
  // Хранение — по activityId, если он есть (нода, которой ещё нет, подождёт), иначе по «i.gen». Без направления;
  // дубликаты пары сливаются, веса складываются (потолок linkWeightCap). Учитываются только связи внутри одной комнаты.
  Engine.prototype._linkKey = function (ref) {
    if (typeof ref === 'number' || (typeof ref === 'string' && /^\d+\.\d+$/.test(ref))) {
      const i = this._resolve(ref); if (i < 0) return null;
      const a = this._actOf(i); return a != null ? 'a:' + a : 'b:' + i + '.' + (this.universe.gen[i] | 0);
    }
    return ref == null ? null : 'a:' + ref;
  };
  Engine.prototype.setLinks = function (pairs) {
    const CFG = this.cfg, cap = +CFG.linkWeightCap > 0 ? +CFG.linkWeightCap : 3, m = new Map();
    if (Array.isArray(pairs)) for (const p of pairs) {
      if (!Array.isArray(p)) continue;
      const ka = this._linkKey(p[0]), kb = this._linkKey(p[1]); if (!ka || !kb || ka === kb) continue;
      const w = p[2] == null ? (CFG.linkDefaultWeight == null ? 0.5 : +CFG.linkDefaultWeight) : +p[2]; if (!(w > 0)) continue;   // Д-42 v4: вес не передан — константа
      const k = ka < kb ? ka + '|' + kb : kb + '|' + ka;
      const e = m.get(k); if (e) e[2] = Math.min(cap, e[2] + w); else m.set(k, ka < kb ? [ka, kb, Math.min(cap, w)] : [kb, ka, Math.min(cap, w)]);
    }
    const L = Array.from(m.values()); L.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : (a[1] < b[1] ? -1 : a[1] > b[1] ? 1 : 0)));
    this._links = L;
    if (Graph.LinkForce) Graph.LinkForce.setKeys(this.universe, L);
    if (CFG.linkLayoutEnabled) { this.demiurge.aligner.invalidateAll(); this.wakeUpDude(); }
    return L.length;
  };
  Engine.prototype.getLinks = function () { return (this._links || []).map((e) => [e[0].slice(2), e[1].slice(2), e[2]]); };
  // вкл/выкл механики: весь лес — к пересчёту (выкл — укладка снова деревом, бит в бит)
  Engine.prototype.setLinkLayoutEnabled = function (on) {
    on = !!on; if (!!this.cfg.linkLayoutEnabled === on) return false;
    this.cfg.linkLayoutEnabled = on; this.demiurge.aligner.invalidateAll(); this.wakeUpDude(); return true;
  };
  Engine.prototype.setLinkLengthMultiplier = function (value) {
    if (!Number.isFinite(value) || value <= 0 || this.cfg.linkLenMul === value) return false;
    this.cfg.linkLenMul = value;
    if (this.cfg.linkLayoutEnabled) { this.demiurge.aligner.invalidateAll(); this.wakeUpDude(); }
    return true;
  };
  Engine.prototype.setLayoutOrientation = function (o) {
    o = o === 'v' ? 'v' : 'h';
    const CFG = this.cfg;
    if (CFG.layoutOrientation === o) return false;
    CFG.layoutOrientation = o;
    const u = this.universe, d = this.demiurge;
    if (this.dom && this.dom.setOrientation) this.dom.setOrientation(o);
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      const m = d.meta[i]; if (m) m.lookV = (m.lookV | 0) + 1;                            // перекраска карточки (скругление корневой)
    }
    this.arrange(false, { detached: CFG.orientationArrangeDetached === true });
    this._orientFit = true;
    return true;
  };
  // ОБЩИЙ ПЛАН ПО ЦЕЛЯМ (ориентация). flyTo([]) вписывает комнаты по ФАКТ-рамкам — в такт переключения они ещё старой
  // формы (столбец вместо ряда), и план выходил вдвое дальше (замер стенда В-9: зум 0.151 против 0.295). Здесь — корневые
  // комнаты по ЦЕЛИ (якорь + начало рамки + целевой размер) и тела вне комнат по цели. Тот же _flyToRect.
  Engine.prototype._overviewByTargets = function (durSec) {
    const u = this.universe, M = Graph.math, CLSR = Graph.Universe.CLS.ROOM, a = [0, 0], sz = [0, 0];
    let x0 = 1e18, y0 = 1e18, x1 = -1e18, y1 = -1e18, has = false;
    for (let i = 0; i < u.count; i++) {
      // корневые комнаты — целевой рамкой; тела (любой вложенности, кроме парящих) — своей целью: оторванная стоит вне
      // рамки укладки, а цель рамки в такт «упорядочить» её не видит (reframe молчит до конца удержания)
      if (!(u.flags[i] & 1) || (u.flags[i] & 128) || (u.cls[i] === CLSR && u.roomIdx[i] >= 0)) continue;
      M.localTargetToWorld(u, i, a);
      let l, t, w, h;
      if (u.cls[i] === CLSR) { l = a[0] + u.get_target_frame_lx(i); t = a[1] + u.get_target_frame_ly(i); w = u.get_target_size_w(i); h = u.get_target_size_h(i); }
      else { M.localToWorldSize(u, i, u.get_target_size_w(i), u.get_target_size_h(i), sz); w = sz[0]; h = sz[1]; l = a[0] - w / 2; t = a[1] - h / 2; }
      if (!(w > 0 && h > 0) || l !== l || t !== t) continue;
      if (l < x0) x0 = l; if (t < y0) y0 = t; if (l + w > x1) x1 = l + w; if (t + h > y1) y1 = t + h; has = true;
    }
    return has ? this._flyToRect(x0, y0, x1, y1, durSec) : false;
  };
  // Д-43 · связь вдоль родословной: наконечники на линии родословной вместо 3D-дуги (TZ_D43_nakonechniki_na_rodoslovnoy.md)
  Engine.prototype.setLineageHeads = function (on) {
    on = !!on;
    if (on !== this.cfg.lineageHeads && Graph.LinkForce?.hasLinks(this.universe)) this.demiurge.aligner.invalidateAll();
    this.cfg.lineageHeads = on;
    this.wakeUpDude();
    return on;
  };
  // Д-43 · ВИД НАКОНЕЧНИКОВ РОДОСЛОВНОЙ. o = { angleDeg, lenPx, thick, linkOpacity }: любое поле можно опустить.
  // angleDeg — ПОЛНЫЙ угол острия (между двумя штрихами), lenPx — длина штриха в экранных px, thick — толщина штриха ×
  // толщины ребра, linkOpacity — непрозрачность рёбер на пути связи 0…1 или null (как у остальных рёбер). → текущие значения.
  Engine.prototype.setLineageHeadStyle = function (o) {
    const C = this.cfg; o = o || {};
    if (o.angleDeg != null && +o.angleDeg > 0 && +o.angleDeg < 180) C.lineageHeadDeg = +o.angleDeg / 2;
    if (o.lenPx != null && +o.lenPx > 0) C.lineageHeadLenPx = +o.lenPx;
    if (o.thick != null && +o.thick > 0) C.lineageHeadThick = +o.thick;
    if ('linkOpacity' in o) C.lineageLinkOpacity = o.linkOpacity == null ? null : Math.max(0, Math.min(1, +o.linkOpacity));
    this.wakeUpDude();
    return this.getLineageHeadStyle();
  };
  Engine.prototype.getLineageHeadStyle = function () {
    const C = this.cfg;
    return { angleDeg: (+C.lineageHeadDeg || 28) * 2, lenPx: +C.lineageHeadLenPx || 20, thick: C.lineageHeadThick > 0 ? +C.lineageHeadThick : 1, linkOpacity: C.lineageLinkOpacity == null ? null : +C.lineageLinkOpacity };
  };
  Engine.prototype.getLayoutOrientation = function () { return this.cfg.layoutOrientation === 'v' ? 'v' : 'h'; };
  Engine.prototype.arrange = function (visibleOnly, opts) { this._arrangeOnce = { visible: !!visibleOnly, detached: !(opts && opts.detached === false) }; this.wakeUpDude(); };
  Engine.prototype._applyArrange = function () {
    const CFG = this.cfg;
    const u = this.universe, req = this._arrangeOnce, CLSR = Graph.Universe.CLS.ROOM;
    this._arrangeOnce = null;
    this.cancelInput('arrange');
    // УПОРЯДОЧИТЬ ВСЁ = полная перекладка леса при выключенной стабилизации: цели = чистая укладка, рамки по свежим членам,
    // стопка корневых сомкнута (автор: «корневые должны выравниваться» — стравливание к устаревшим размерам комнат
    // разрывов не смыкало). ВИДИМОЕ — стравливанием долей 1 (перекладка сдвинула бы и невидимое).
    const full = !req.visible;
    const sd = [0, 0];
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1)) continue;
      if (u.get_pin_weight(i) > 0) u.set_pin_weight(i, 0);
      if (full) continue;
      if (this.director) {
        if (u.cls[i] === CLSR) { if (u.roomIdx[i] < 0 && this.director._roomDistance(i) > 0) continue; }
        else { this.director._sizeAndDistance(i, sd); if (sd[1] > 0) continue; }
      }
      u.set_relax_request(i, 1);
    }
    // ОТОРВАННЫЕ с флагом: в такт перекладки их место не восстанавливается — встают на место укладки (все / видимые)
    { const d = this.demiurge, L = d._det;
      if (req.detached && L && L.length) {
        if (full) d._detArrange = { all: true, set: null };
        else {
          const set = new Set();
          for (const i of L) { if (!(u.flags[i] & 1)) continue; if (this.director) { this.director._sizeAndDistance(i, sd); if (sd[1] > 0) continue; } set.add(i); d.aligner.resized(i); }
          if (set.size) d._detArrange = { all: false, set };
        }
      } }
    if (full) { u.clear_relax_requests(); this.demiurge.aligner.invalidateAll(); }
    else this.demiurge._relaxRaw = true;   // этот кадр: без потолка и без физики (demiurge.relax_targets_calculation)
    u.stabSuppress = (u.stabSuppress | 0) | 2;   // удержание: бит 2 (флаги конфига не трогаем — см. setScrubbing)
    this._arrangeHold = { t: 0, frames: 0 };
    for (let i = 0; i < u.count; i++) if (u.flags[i] & 1) u.wake(i);
  };
  Engine.prototype._arrangeHoldStep = function (dt) {
    const CFG = this.cfg;
    const H = this._arrangeHold; if (!H) return;
    H.t += dt; H.frames++;
    if ((H.frames > 3 && this.universe.activeCount === 0) || H.t > (+CFG.arrangeHoldMaxSec || 3)) {
      this.universe.stabSuppress = (this.universe.stabSuppress | 0) & ~2;
      this._arrangeHold = null;
      this.wakeUpDude();
    }
  };

  // ПЕРЕЙТИ К: flyTo(ids, durSec). ids — массив id визуальных нод (индексы тел); пусто/null — общий план (всё).
  // Камера вписывает bounding box ЦЕЛЕЙ (где тела будут) с полем CFG.cameraFitPad. durSec = 0 — мгновенно (законно);
  // undefined — CFG.cameraFlyDurSec. Работает независимо от анимации/стабилизации графа (своё время, свой easing).
  // Любой ручной пан/зум прерывает перелёт (input.js → engine.cancelFly).
  // opts.noPriority — не делать ноду приоритетной (облёт сцены при запуске)
  Engine.prototype.flyTo = function (ids, durSec, opts) {
    const CFG = this.cfg;
    const u = this.universe, M = Graph.math, cam = this.camera, CLSR = Graph.Universe.CLS.ROOM;
    // ПЕРЕЛЁТ БЕЗ СМЕНЫ МАСШТАБА (Д-30, 15.10.2026; решение автора): opts.keepScale — центр на ноду, масштаб
    // текущий; нода другого уровня вложенности — масштаб × (масштаб её уровня ÷ масштаб уровня ОТСЧЁТА). Отсчёт — приоритетная
    // нода ДО перелёта (её настройки были открыты); приоритетной нет — масштаб не меняется. «Текущий» — финиш идущего перелёта,
    // если он есть (иначе в середине полёта масштаб отдалён горбом). Только одна нода (не комната); иначе — обычный flyTo.
    // Приоритет, горб отдаления, прерывание жестом — как у обычного. Автонаведение ведёт только центр (F.keepK).
    if (opts && opts.keepScale && !this._dryFly && ids && ids.length === 1) {
      const j = ids[0] | 0;
      if (j >= 0 && j < u.count && (u.flags[j] & 1) && u.cls[j] !== CLSR) {
        const ref = u.get_priority_body ? u.get_priority_body() : -1;
        // Д-31: opts.from — тело, от уровня которого считать масштаб (id или индекс). Щелчок по ноде в
        // графе делает её приоритетной ДО flyTo, и отсчёт «от приоритетной» давал отношение 1. Есть живой from — отсчёт
        // от него; нет или мёртв — как раньше, от приоритетной.
        let base = ref;
        if (opts.from != null) { const f = this._resolve(opts.from); if (f >= 0 && f < u.count && (u.flags[f] & 1)) base = f; }
        let k = this._fly && this._fly.to ? this._fly.to.k : cam.scale;   // перелёт по кривой (flyPath) финиша-точки не имеет
        if (base >= 0 && base !== j && base < u.count && (u.flags[base] & 1)) {
          const wr = M.getWorldScale(u, base), wj = M.getWorldScale(u, j);
          if (wr > 0 && wj > 0) k *= wj / wr;
        }
        if (!(opts && opts.noPriority)) {
          u._assignPriority(j, 'fly');
          u.set_relax_request(j, 0);
        }
        const a = [0, 0]; M.localTargetToWorld(u, j, a);
        const ok = this._flyToView(a[0], a[1], k, durSec);
        if (ok && this._fly) { this._fly.track = [j]; this._fly.trackT = performance.now(); this._fly.keepK = true; }
        return ok;
      }
    }
    // ПЕРЕЛЁТ К ОДНОЙ НОДЕ — она приоритетная (решение автора 06.10.2026): пользователь выбрал, с чем работать.
    // Та же дверь, что у Director.down и колеса над содержимым. Комната и несколько id — приоритет не трогают.
    if (ids && ids.length === 1 && !(opts && opts.noPriority)) {
      const j = ids[0];
      if (j >= 0 && j < u.count && (u.flags[j] & 1) && u.cls[j] !== CLSR) {
        u._assignPriority(j, 'fly');
        u.set_relax_request(j, 0);
      }
    }
    let minX = 1e18, minY = 1e18, maxX = -1e18, maxY = -1e18, has = false;
    const a = [0, 0], s = [0, 0];
    const add = (i) => {
      if (!(u.flags[i] & 1)) return;
      if (u.cls[i] === CLSR) {
        // КОМНАТА (корневая и вложенная): факт-рамка тем же путём, что у рендера и Director._roomDistance (getRoomMatrix комнаты).
        const m = M.getRoomMatrix(u, i, { sx: 1, tx: 0, ty: 0 });
        const x0 = m.sx * u.get_fact_frame_lx(i) + m.tx, y0 = m.sx * u.get_fact_frame_ly(i) + m.ty;
        const w = u.get_fact_frame_w(i) * m.sx, h = u.get_fact_frame_h(i) * m.sx;
        if (!(w > 0 && h > 0) || x0 !== x0 || y0 !== y0) return;
        minX = Math.min(minX, x0); minY = Math.min(minY, y0); maxX = Math.max(maxX, x0 + w); maxY = Math.max(maxY, y0 + h);
      } else {
        M.localTargetToWorld(u, i, a); M.localToWorldSize(u, i, u.get_target_size_w(i), u.get_target_size_h(i), s);
        // МИНИМУМ ВПИСЫВАНИЯ — В СИСТЕМЕ КООРДИНАТ НОДЫ (решение автора): «мелкость» — по логическим width/height
        // (от них зависит верстка), а не по мировому размеру: у вложенной ноды порог в мире меньше ровно на масштаб вложенности.
        const ref = (+CFG.cameraFitMinRefW || 240) * (+CFG.cameraFitMinMul || 0) * (M.getWorldScale(u, i) || 1);
        // GUI-НОДА — ОСОБЫЙ СТАТУС ПЕРЕЛЁТА (решение автора 10.10.2026): камера встаёт в cameraGuiFitK раз дальше —
        // плашка в центре с воздухом, а не во весь экран. Только при перелёте к заданным id (общий план — как есть).
        const gk = ids && ids.length && u.cls[i] === Graph.Universe.CLS.GUI ? Math.max(1, +CFG.cameraGuiFitK || 2) : 1;
        const hw = Math.max(s[0], ref) / 2 * gk, hh = Math.max(s[1], ref) / 2 * gk;
        minX = Math.min(minX, a[0] - hw); minY = Math.min(minY, a[1] - hh); maxX = Math.max(maxX, a[0] + hw); maxY = Math.max(maxY, a[1] + hh);
      }
      has = true;
    };
    if (ids && ids.length) { for (const i of ids) add(i | 0); }
    else { for (let i = 0; i < u.count; i++) if (u.cls[i] !== CLSR || u.roomIdx[i] < 0) add(i); }
    if (!has) return false;
    const ok = this._flyToRect(minX, minY, maxX, maxY, durSec);
    // АВТОНАВЕДЕНИЕ (13.10.2026, решение автора): перелёт к заданным телам (не общий план, не точка) помнит, к кому
    // летит, и каждый такт пересчитывает финиш тем же расчётом (_flyStep). Тел больше cfg.cameraFlyTrackMax (32) —
    // финиш считается один раз, как раньше: пересчёт рамки на каждый кадр по сотням тел — уже не копейки.
    if (ok && this._fly && !this._dryFly && ids && ids.length && ids.length <= (+CFG.cameraFlyTrackMax || 32)) {
      this._fly.track = Array.from(ids, (x) => x | 0); this._fly.trackT = performance.now();
    }
    return ok;
  };
  // ── ЗАКРЫТАЯ ЧАСТЬ ХОЛСТА (Д-14, 12.10.2026): хозяин сообщает, сколько px холста закрыто его панелями по краям.
  // Открытая часть нужна командам камеры и маркерам оверлея. Камера и проекция мира при смене не сдвигаются.
  Engine.prototype.setViewInsets = function (o) {
    const V = this._insets || (this._insets = { top: 0, right: 0, bottom: 0, left: 0 });
    o = o || {};
    let changed = false;
    for (const k of ['top', 'right', 'bottom', 'left']) {
      const x = +o[k], px = Number.isFinite(x) && x > 0 ? x : 0;
      if (V[k] !== px) { V[k] = px; changed = true; }
    }
    if (changed) this.wakeUpDude();
    return this.getViewInsets();
  };
  Engine.prototype.getViewInsets = function () { const V = this._insets; return V ? { top: V.top, right: V.right, bottom: V.bottom, left: V.left } : { top: 0, right: 0, bottom: 0, left: 0 }; };
  // видимая часть в экранных px холста: { x, y, w, h }; закрыто почти всё — не меньше 10 % холста по оси (команды не вырождаются)
  Engine.prototype._view = function () {
    const cam = this.camera, V = this._insets, o = this._viewR || (this._viewR = { x: 0, y: 0, w: 0, h: 0 });
    let l = 0, t = 0, r = 0, b = 0;
    if (V) { l = V.left; t = V.top; r = V.right; b = V.bottom; }
    const mw = cam.vw * 0.1, mh = cam.vh * 0.1;
    if (cam.vw - l - r < mw) { const s = (cam.vw - mw) / Math.max(1e-9, l + r); l *= s; r *= s; }
    if (cam.vh - t - b < mh) { const s = (cam.vh - mh) / Math.max(1e-9, t + b); t *= s; b *= s; }
    o.x = l; o.y = t; o.w = cam.vw - l - r; o.h = cam.vh - t - b;
    return o;
  };
  // АВТОПАН У КРАЯ — общий для протяжки связи и перетаскивания (решение автора 19.10.2026: край — край
  // ВИДИМОЙ части, setViewInsets). Скорость растёт к краю квадратично, потолок drawAutoPanMaxPx; курсор над полями хозяина
  // (внутри поля) — 0; за пределами холста — полная скорость (как было у протяжки, когда полей нет).
  // edgePx / maxPx — необязательные (протяжка передаёт свои opts.autoPanEdgePx / autoPanMaxPx), иначе — из конфига
  Engine.prototype._edgeAutoPanSpeed = function (sx, sy, out, edgePx) {
    const C = this.cfg, cam = this.camera, V = this._view(), M = Math.max(1, edgePx > 0 ? edgePx : (+C.drawAutoPanEdgePx || 48));
    const l = V.x, t = V.y, r = cam.vw - V.x - V.w, b = cam.vh - V.y - V.h;
    const ax = (d, ins) => (d >= M ? 0 : d >= 0 ? Math.pow(1 - d / M, 2) : (d < -ins ? 1 : 0));
    const vx = ax(V.x + V.w - sx, r) - ax(sx - V.x, l), vy = ax(V.y + V.h - sy, b) - ax(sy - V.y, t);
    if (out) { out[0] = vx; out[1] = vy; }
    return vx !== 0 || vy !== 0;
  };
  Engine.prototype._edgeAutoPan = function (sx, sy, dt, edgePx, maxPx) {
    if (this.input?.cameraBusy()) return false;
    const v = this._apv || (this._apv = [0, 0]), max = Math.max(0, maxPx != null ? +maxPx : (+this.cfg.drawAutoPanMaxPx || 480));
    if (!this._edgeAutoPanSpeed(sx, sy, v, edgePx) || !(max > 0)) return false;
    this.camera.pan(-v[0] * max * dt, -v[1] * max * dt);
    if (this.input) this.input._cameraChanged();
    return true;
  };
  // ── ЦЕЛИ ПЕРЕТАСКИВАНИЯ (Д-34) ──
  // нода под точкой хоста: только НАРИСОВАННЫЕ карточки (ноды, тулы, GUI), без узелков и комнат; зона — как нарисовано (П-3);
  // перекрытие — выше нарисованная позже. Нет ноды — null (решение автора 19.10.2026: как у остальных ручек с id; фронт просил −1).
  Engine.prototype.nodeAt = function (x, y) {
    const d = this.dom, u = this.universe, cam = this.camera, CLSR = Graph.Universe.CLS.ROOM, RH = Graph.ResizeHit;
    if (!d || !d.cards || !RH) return null;
    x = +x; y = +y; let best = -1;
    for (const [i, el] of d.cards) {
      if (i <= best || el.style.display === 'none' || !(u.flags[i] & 1) || u.cls[i] === CLSR || u.is_bead(i)) continue;
      if (u.get_fact_opacity(i) <= 0.01) continue;
      const s = RH.hitTest(u, i, cam, -1e9, -1e9).screen;
      if (Math.abs(x - s.cx) <= s.w / 2 && Math.abs(y - s.cy) <= s.h / 2) best = i;
    }
    return best >= 0 ? this.nodeIdOf(best) : null;
  };
  Engine.prototype.setDropTargets = function (o, owner) { return this.dragT ? this.dragT.set(o, owner) : false; };
  Engine.prototype.addDropTargets = function (list, owner) { return this.dragT ? this.dragT.add(list, owner) : 0; };
  Engine.prototype.dragPointer = function (x, y, owner, ev) { this.dragT?.pointer(x, y, owner, ev); };
  Engine.prototype.dragControl = function (owner, ev) { return this.dragT?.control(owner, ev) || false; };
  // ПЕРЕЛЁТ К МИРОВОМУ ПРЯМОУГОЛЬНИКУ: вписать с полем CFG.cameraFitPad (общая часть flyTo) — в видимую часть холста
  Engine.prototype._flyToRect = function (minX, minY, maxX, maxY, durSec) {
    const CFG = this.cfg, Vw = this._view();
    const pad = +CFG.cameraFitPad || 0.08, w = Math.max(1, maxX - minX), h = Math.max(1, maxY - minY);
    const k = Math.min(Vw.w / (w * (1 + 2 * pad)), Vw.h / (h * (1 + 2 * pad)));
    return this._flyToView((minX + maxX) / 2, (minY + maxY) / 2, k, durSec);
  };
  // ПЕРЕЛЁТ К МИРОВОЙ ТОЧКЕ (09.10.2026, маркер оверлея): точка — в центр видимой части; scale — масштаб на финише
  // (по умолчанию текущий). Приоритет не трогает.
  Engine.prototype.flyToPoint = function (x, y, durSec, scale) {
    if (!(x === x) || !(y === y)) return false;
    return this._flyToView(x, y, scale > 0 ? scale : this.camera.scale, durSec);
  };
  // ЕДИНСТВЕННОЕ МЕСТО, ГДЕ ЗАВОДИТСЯ ПЕРЕЛЁТ: центр (cx, cy) и масштаб k на финише; durSec = 0 — мгновенно
  Engine.prototype._flyToView = function (cx, cy, k, durSec) {
    const CFG = this.cfg, cam = this.camera;
    k = Math.max(CFG.zoomMin, Math.min(CFG.zoomMax, k));
    if (this._dryFly) { this._dryFly.cx = cx; this._dryFly.cy = cy; this._dryFly.k = k; return true; }   // сухой прогон облёта
    if (!this._autoFit) this._fitArmed = false;   // перелёт снаружи (хозяин, двойной клик, маркер…) — облёт при запуске снят
    const to = { cx: cx, cy: cy, k: k };
    const dur = durSec == null ? (+CFG.cameraFlyDurSec || 0) : +durSec;
    if (!(dur > 0)) { this._fly = null; this._setCam(to.cx, to.cy, to.k); this.wakeUpDude(); return true; }
    // «где камера сейчас» — та же видимая середина, что у _setCam (иначе перелёт начинался бы скачком)
    const V0 = this._view();
    this._fly = { from: { cx: cam.x + (V0.x + V0.w / 2) / cam.scale, cy: cam.y + (V0.y + V0.h / 2) / cam.scale, k: cam.scale }, to: to, dur: dur, t0: performance.now() };
    // ОТДАЛЕНИЕ В СЕРЕДИНЕ ПЕРЕЛЁТА (решение автора): расстояние перелёта в экранных px при стартовом масштабе ÷
    // диагональ вьюпорта = r; во сколько раз отдалиться в середине: 'half' → r/2, 'log' → ln r; clamp(1, cameraFlyZoomOutMax).
    // Профиль — в _flyStep (горб sin²(πt) в логарифме масштаба).
    { const F = this._fly, dist = Math.hypot(to.cx - F.from.cx, to.cy - F.from.cy) * F.from.k, diag = Math.hypot(V0.w, V0.h) || 1;
      const r = dist / diag, mode = CFG.cameraFlyZoomOutMode || 'half';
      let out = mode === 'log' ? Math.log(Math.max(r, 1e-9)) : (mode === 'half' ? r / 2 : r + (+CFG.cameraFlyZoomOutAdd || 0));   // 'plus' (по умолчанию): r + add (0.2: 1 экран → 1.2×)
      F.out = Math.max(1, Math.min(+CFG.cameraFlyZoomOutMax || 10, out)); }
    this.wakeUpDude();
    return true;
  };
  // ручной пан / зум (input → _cameraChanged) — тоже навигация: облёт при запуске снят
  // ── ЖЕСТ КАМЕРЫ ЧЕЛОВЕКА (Д-28 → Д-29, 13.10.2026): onCameraUser({ kind, pointerType, phase, dx, dy, zoom, gesture }) ──
  // phase: 'start' — первый сдвиг камеры в жесте; 'move' — по ходу, не чаще такта (сбор — в stable_tick); 'end' — конец.
  // dx, dy — накопленные с начала жеста, экранные px: куда уехала точка, что была в середине холста (пан пальцем вправо
  // на 20 px → dx = +20); zoom — во сколько раз изменился масштаб. Начало — по снимку камеры ДО первого сдвига
  // (_camSnap: обновляется в конце такта и после каждого жеста — движения не человека в жест не попадают).
  // Ключ жеста: запись указателя (пан, средняя кнопка, пробел) / объект щипка — конец по отпусканию; null (колесо,
  // трекпад) — серия без паузы дольше cfg.cameraUserGapMs, конец по таймеру. fly — start и end подряд.
  // Новый жест другого ключа или вида закрывает открытый.
  Engine.prototype._camSnapUpd = function () {
    const c = this.camera, S = this._camSnap || (this._camSnap = { x: 0, y: 0, k: 1 }); S.x = c.x; S.y = c.y; S.k = c.scale;
  };
  Engine.prototype._camInfo = function (G, phase) {
    const c = this.camera, vw = c.vw, vh = c.vh;
    return { kind: G.kind, pointerType: G.pt, phase, dx: (G.cx - c.x) * c.scale - vw / 2, dy: (G.cy - c.y) * c.scale - vh / 2, zoom: c.scale / G.k0, gesture: G.id };
  };
  Engine.prototype._camEmit = function (G, phase) {
    const f = this.onCameraUser; if (typeof f !== 'function') return;
    try { f(this._camInfo(G, phase)); } catch (e) { console.error('[Intergentum] onCameraUser:', e); }
  };
  Engine.prototype._camGesture = function (kind, pointerType, key) {
    let G = this._camG;
    if (G && (G.key !== key || G.kind !== kind || kind === 'fly')) { this._camGestureEnd(G.key); G = null; }
    if (!G) {
      const S = this._camSnap || (this._camSnapUpd(), this._camSnap), c = this.camera;
      G = this._camG = { kind, pt: pointerType || null, key, id: this._camGid = (this._camGid | 0) + 1, k0: S.k,
        cx: S.x + c.vw / 2 / S.k, cy: S.y + c.vh / 2 / S.k, dirty: false, tm: 0 };
      this._camEmit(G, 'start');
    } else G.dirty = true;
    if (kind === 'fly') this._camGestureEnd(key);
    else if (key == null) {   // серия колеса / трекпада: конец — пауза
      if (G.tm) clearTimeout(G.tm);
      G.tm = setTimeout(() => { if (this._camG === G) this._camGestureEnd(null); }, +this.cfg.cameraUserGapMs || 300);
    }
    this._camSnapUpd();
  };
  // закрыть открытый жест с этим ключом (отпустили указатель / щипок кончился / пауза колеса); чужой ключ — ничего
  Engine.prototype._camGestureEnd = function (key) {
    const G = this._camG; if (!G || G.key !== key) return;
    if (G.tm) clearTimeout(G.tm);
    this._camG = null;
    this._camEmit(G, 'end');
    this._camSnapUpd();
  };
  // ход жеста — не чаще такта (конец stable_tick)
  Engine.prototype._camGestureFlush = function () {
    const G = this._camG;
    if (G && G.dirty) { G.dirty = false; this._camEmit(G, 'move'); }
    this._camSnapUpd();
  };
  // Д-35 · ЧТЕНИЕ КАМЕРЫ: центр ВИДИМОЙ части в мире (с учётом setViewInsets) и масштаб — то же, что принимают flyToPoint / flyPath
  Engine.prototype.getCamera = function () {
    const cam = this.camera, V = this._view();
    return { cx: cam.x + (V.x + V.w / 2) / cam.scale, cy: cam.y + (V.y + V.h / 2) / cam.scale, k: cam.scale };
  };
  // Д-38 · ЗУМ С КЛАВИАТУРЫ (27.10.2026). factor > 1 — ближе, < 1 — дальше; к центру ВИДИМОЙ части (setViewInsets).
  // Как колесо: прерывает перелёт, режиссёру — «камеру тронули», наружу — жест человека (onCameraUser, kind 'keys';
  // серия вызовов без паузы дольше cfg.cameraUserGapMs — один жест). Плавность (разгон при удержании клавиши) — у хозяина.
  Engine.prototype.zoomBy = function (factor) {
    if (!(factor > 0) || !Number.isFinite(factor) || factor === 1) return;
    const V = this._view();
    this.camera.zoomAt(factor, V.x + V.w / 2, V.y + V.h / 2);
    if (this.input) { this.input._cameraChanged(); this.input._userCam('keys', 'keyboard', null); }
    this.wakeUpDude();
  };
  // Д-37.1 · ПЕРЕЛЁТ ПО КРИВОЙ С РОВНОЙ СКОРОСТЬЮ. keys — [{ x, y, k }] (центр видимой части в мире и масштаб), от 2 точек.
  // Кривая — Катмулл–Ром (центростремительный) через точки по (x, y) и ln k; камера не в первой точке — путь начинается
  // от текущего положения (без скачка). Скорость постоянна по ЭКРАННОЙ длине пути: ds² = (dx·k)² + (dy·k)² + (d ln k · диаг)²
  // (пан в px экрана + зум в px диагонали вида). Разгон и торможение — opts.easeSec (0.6 с) на концах, по трапеции скорости.
  // Без «горба» отдаления. Как обычный перелёт: отступы видимой части, прерывается вводом человека, новый перелёт заменяет.
  // opts.onDone() — доехал (не при прерывании). → true | false (меньше 2 точек, плохие числа, dur ≤ 0 — мгновенно в конец).
  Engine.prototype.flyPath = function (keys, durSec, opts) {
    const CFG = this.cfg, cam = this.camera;
    if (!Array.isArray(keys) || keys.length < 2) return false;
    const P = [];
    for (const q of keys) {
      const x = +q.x, y = +q.y, k = Math.max(CFG.zoomMin, Math.min(CFG.zoomMax, q.k > 0 ? +q.k : cam.scale));
      if (!(x === x && y === y)) return false;
      P.push([x, y, Math.log(k)]);
    }
    const c0 = this.getCamera();
    if (Math.hypot((P[0][0] - c0.cx) * c0.k, (P[0][1] - c0.cy) * c0.k) > 1 || Math.abs(P[0][2] - Math.log(c0.k)) > 1e-3) P.unshift([c0.cx, c0.cy, Math.log(c0.k)]);
    const dur = +durSec;
    const done = opts && typeof opts.onDone === 'function' ? opts.onDone : null;
    const last = P[P.length - 1];
    if (!(dur > 0)) { this._fly = null; this._setCam(last[0], last[1], Math.exp(last[2])); this.wakeUpDude(); if (done) done(); return true; }
    // выборка кривой и экранная длина (масштаб на отрезке — среднее концов)
    const V = this._view(), diag = Math.hypot(V.w, V.h), N = Math.max(64, 48 * (P.length - 1));
    const X = new Float64Array(N + 1), Y = new Float64Array(N + 1), Lk = new Float64Array(N + 1), S = new Float64Array(N + 1);
    const n = P.length - 1, pt = (i) => P[i < 0 ? 0 : (i > n ? n : i)];
    const dist = (a, b) => { const k = Math.exp((a[2] + b[2]) / 2); return Math.sqrt(Math.pow((b[0] - a[0]) * k, 2) + Math.pow((b[1] - a[1]) * k, 2) + Math.pow((b[2] - a[2]) * diag, 2)); };
    for (let j = 0; j <= N; j++) {
      const f = j / N * n, i = Math.min(n - 1, f | 0), t = f - i;
      const p0 = pt(i - 1), p1 = pt(i), p2 = pt(i + 1), p3 = pt(i + 2);
      // центростремительный Катмулл–Ром (α = ½): узлы по √длины — без петель и перехлёстов на неравных отрезках
      const t1 = Math.sqrt(Math.max(1e-6, dist(p0, p1))), t2 = t1 + Math.sqrt(Math.max(1e-6, dist(p1, p2))), t3 = t2 + Math.sqrt(Math.max(1e-6, dist(p2, p3)));
      const tt = t1 + (t2 - t1) * t, o = [0, 0, 0];
      for (let c = 0; c < 3; c++) {
        const A1 = (t1 - tt) / t1 * p0[c] + tt / t1 * p1[c];
        const A2 = (t2 - tt) / (t2 - t1) * p1[c] + (tt - t1) / (t2 - t1) * p2[c];
        const A3 = (t3 - tt) / (t3 - t2) * p2[c] + (tt - t2) / (t3 - t2) * p3[c];
        const B1 = (t2 - tt) / t2 * A1 + tt / t2 * A2, B2 = (t3 - tt) / (t3 - t1) * A2 + (tt - t1) / (t3 - t1) * A3;
        o[c] = (t2 - tt) / (t2 - t1) * B1 + (tt - t1) / (t2 - t1) * B2;
      }
      X[j] = o[0]; Y[j] = o[1]; Lk[j] = o[2];
      S[j] = j ? S[j - 1] + dist([X[j - 1], Y[j - 1], Lk[j - 1]], o) : 0;
    }
    let ease = opts && opts.easeSec != null ? Math.max(0, +opts.easeSec) : 0.6;
    if (ease * 2 > dur) ease = dur / 2;
    this._fly = { path: { X, Y, Lk, S, N, ease }, dur, t0: performance.now(), onDone: done };
    this.wakeUpDude();
    return true;
  };
  Engine.prototype._flyPathStep = function (F) {
    const now = performance.now(), T = F.dur, tau = Math.min(T, Math.max(0, (now - F.t0) / 1000)), P = F.path, a = P.ease;
    // трапеция скорости: разгон a секунд, ровный ход, торможение a секунд; доля пройденного пути u ∈ [0, 1]
    const span = T - a, u0 = a > 0 ? (tau < a ? tau * tau / (2 * a) : (tau > T - a ? span - Math.pow(T - tau, 2) / (2 * a) : tau - a / 2)) : tau;
    const u = span > 0 ? u0 / span : 1, s = u * P.S[P.N];
    let lo = 0, hi = P.N;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (P.S[m] <= s) lo = m; else hi = m; }
    const seg = P.S[hi] - P.S[lo], f = seg > 0 ? (s - P.S[lo]) / seg : 0;
    this._setCam(P.X[lo] + (P.X[hi] - P.X[lo]) * f, P.Y[lo] + (P.Y[hi] - P.Y[lo]) * f, Math.exp(P.Lk[lo] + (P.Lk[hi] - P.Lk[lo]) * f));
    if (tau >= T) { this._fly = null; if (F.onDone) { try { F.onDone(); } catch (err) { console.error('[Intergentum] flyPath.onDone', err); } } }
    this.wakeUpDude();
  };
  // совместимость: перелёт по щелчку человека (маркер) — жест fly
  Engine.prototype._emitCameraUser = function (kind, pointerType) { this._camGesture(kind, pointerType, null); };
  Engine.prototype.cancelFly = function () { this._fly = null; if (!this._autoFit) this._fitArmed = false; };
  // мировая точка (cx, cy) — в середину ВИДИМОЙ части холста (Д-14); без закрытых краёв — середина холста, как было
  Engine.prototype._setCam = function (cx, cy, k) {
    const cam = this.camera, V = this._view(); cam.scale = k; cam.x = cx - (V.x + V.w / 2) / k; cam.y = cy - (V.y + V.h / 2) / k; cam._dirty = true;
  };
  const EASE = {
    linear: (t) => t,
    cubicInOut: (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
    quadInOut: (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2),
    cubicOut: (t) => 1 - Math.pow(1 - t, 3)
  };
  Engine.prototype._flyStep = function () {
    const CFG = this.cfg;
    const F = this._fly; if (!F) return;
    if (F.path) { this._flyPathStep(F); return; }   // Д-37.1: перелёт по кривой
    const now = performance.now(), t = Math.min(1, (now - F.t0) / (F.dur * 1000));
    // АВТОНАВЕДЕНИЕ: финиш догоняет текущее положение целей (сухой прогон flyTo). Цели укладки прыгают при перекладке —
    // поэтому финиш не перескакивает, а подтягивается за cameraFlyTrackSec (экспонента; масштаб — в логарифме).
    if (F.track) {
      const D = this._dryFly = { cx: 0, cy: 0, k: 0 };
      try { this._autoCam(() => this.flyTo(F.track, 0, { noPriority: true })); } finally { this._dryFly = null; }
      const dt = Math.max(0, (now - F.trackT) / 1000); F.trackT = now;
      if (D.k > 0) {
        // к концу полёта сглаживание сжимается (τ·(1 − t)): камера садится ровно на цель, без хвоста отставания
        const tau = Math.max(1e-3, (+CFG.cameraFlyTrackSec || 0.15) * (1 - t)), a = t >= 1 ? 1 : 1 - Math.exp(-dt / tau), T = F.to;
        T.cx += (D.cx - T.cx) * a; T.cy += (D.cy - T.cy) * a;
        if (!F.keepK) T.k = Math.exp(Math.log(T.k) + (Math.log(D.k) - Math.log(T.k)) * a);   // keepScale: масштаб финиша зафиксирован при старте
      }
    }
    const e = (EASE[CFG.cameraFlyEase] || EASE.cubicInOut)(t);
    // ЗУМ — ОДНА ГЛАДКАЯ КРИВАЯ (решение автора 13.10.2026, вариант «б»): в логарифме масштаба — переход L0 → L1 тем же
    // сглаживанием e, что у панорамы, плюс «горб» отдаления −ln(F.out)·sin²(πt). У горба скорость 0 на концах и в
    // вершине, у перехода — 0 на концах: скорость зума нигде не рвётся. БЫЛО: «три ключа» — половинки easeIn / easeOut
    // встык, скорость в апогее мгновенно менялась с «полный ход на отдаление» на «полный ход на приближение».
    // cfg.cameraFlyZoomPower больше не читается.
    const L0 = Math.log(F.from.k), L1 = Math.log(F.to.k);
    const sb = Math.sin(Math.PI * t);
    const k = Math.exp(L0 + (L1 - L0) * e - (F.out > 1 ? Math.log(F.out) * sb * sb : 0));
    this._setCam(F.from.cx + (F.to.cx - F.from.cx) * e, F.from.cy + (F.to.cy - F.from.cy) * e, k);
    if (t >= 1) this._fly = null;
    this.wakeUpDude();
  };

  Engine.prototype._on = function (target, type, fn, opts) {
    target.addEventListener(type, fn, opts);
    this._subs.push([target, type, fn, opts]);
  };
  // ФАБРИКА СОДЕРЖИМОГО НОД (контракт §7ж): { acquire(nodeInfo) → control, release(control) }. null — снять всё.
  Engine.prototype.setContentProvider = function (provider) { this.dom.setContentProvider(provider); this.wakeUpDude(); };
  // ОТСОЕДИНИТЬ КОМПОНЕНТ: цикл, слушатели (свои и слоя ввода), наблюдатель размера, DOM рендера — всё.
  // После detach экземпляр не держит ни одной ссылки из страницы на себя; хост можно отдать другому движку.
  Engine.prototype.detach = function () {
    this._running = false;
    if (this.audio) this.audio.destroy();   // Д-40: контекст звука закрыть
    if (this._camG && this._camG.tm) clearTimeout(this._camG.tm);
    this._camG = null;
    this.draw?.clear();
    this._elPicks?.clear();
    if (this.dragT) this.dragT.clear();   // сессия перетаскивания: слушатели window сняты
    if (this._raf) cancelAnimationFrame(this._raf);
    this._raf = 0;
    if (this._ro) { this._ro.disconnect(); this._ro = null; }
    for (const [t, type, fn, opts] of this._subs) t.removeEventListener(type, fn, opts);
    this._subs.length = 0;
    if (this.input && this.input.dispose) this.input.dispose();
    this.input = null;
    if (this.overlay) this.overlay.detach();
    if (this.dom && this.dom.detach) this.dom.detach();
  };
  // БЛИЖАЙШИЕ ТОЧКИ ДВУХ НОД В МИРОВЫХ: ref — индекс тела или id ноды «i.gen».
  // Прямоугольники — фактические (карточка / узелок / рамка комнаты). out4 = [ax, ay, bx, by]; false — ноды нет.
  Engine.prototype.nodeClosestPoints = function (refA, refB, out4) {
    const u = this.universe, a = [0, 0, 0, 0], b = [0, 0, 0, 0];
    const res = (ref) => { if (typeof ref === 'number') return ref >= 0 && ref < u.count && (u.flags[ref] & 1) ? ref : -1;
      const p = String(ref).split('.'), i = +p[0] | 0; return i >= 0 && i < u.count && (u.flags[i] & 1) && (u.gen[i] | 0) === (+p[1] | 0) ? i : -1; };
    const ia = res(refA), ib = res(refB);
    if (ia < 0 || ib < 0 || !this.dom.bodyWorldRect(u, ia, a) || !this.dom.bodyWorldRect(u, ib, b)) return false;
    Graph.math.closestRectPoints(a[0], a[1], a[2], a[3], b[0], b[1], b[2], b[3], out4);
    return true;
  };
  // ── НАВЕДЕНИЕ И КЛИКИ ПО ТЕЛАМ (зовёт слой ввода; наружу — onNodeHover / onNodeClick / onNodeDblClick) ──
  Engine.prototype._bodyInfo = function (i, p) {
    const u = this.universe;
    // dissolving (Д-26): тело уже гаснет (растворение / смерть) — мышь ловит до конца гашения, реагировать ли — решает хозяин
    return { i, activityId: this._actOf(i), bead: u.get_target_morph(i) < 0.5, dissolving: this.demiurge._isDissolving(i), rect: this.screenRectOf(i), sx: p ? p.sx : 0, sy: p ? p.sy : 0 };
  };
  Engine.prototype._actOf = function (i) { const m = i >= 0 ? this.demiurge.meta[i] : null; return m && m.activityId != null ? m.activityId : null; };
  // Д-40 · ТЕЛА В ЭКРАННОМ ПРЯМОУГОЛЬНИКЕ → [id] (ноды и комнаты), по нарисованному (факт). Отсечка по рамкам комнат:
  // комната не задевает прямоугольник — её члены не проверяются. Синхронно, O(комнат + тел в задетых комнатах).
  // Аллоцирует результат — звать по событию, не в каждом кадре.
  Engine.prototype.bodiesInScreenRect = function (x, y, w, h) {
    const u = this.universe, cam = this.camera, dom = this.dom, k = cam.scale, CLSR = Graph.Universe.CLS.ROOM, out = [];
    if (!dom || !(w > 0 && h > 0)) return out;
    const x0 = cam.x + x / k, y0 = cam.y + y / k, x1 = cam.x + (x + w) / k, y1 = cam.y + (y + h) / k, r = this._bisR || (this._bisR = [0, 0, 0, 0]);
    const N = u.count, hit = this._bisH && this._bisH.length >= N ? this._bisH : (this._bisH = new Uint8Array(Math.max(N, 1024)));
    const ov = () => r[2] > x0 && r[0] < x1 && r[3] > y0 && r[1] < y1;
    for (let i = 0; i < N; i++) { hit[i] = 0; if ((u.flags[i] & 1) && u.cls[i] === CLSR && dom.bodyWorldRect(u, i, r) && ov()) hit[i] = 1; }
    for (let i = 0; i < N; i++) {
      if (!(u.flags[i] & 1)) continue;
      if (u.cls[i] === CLSR) { if (hit[i]) out.push(this.nodeIdOf(i)); continue; }
      const rm = u.roomIdx[i]; if (rm >= 0 && !hit[rm]) continue;
      if (dom.bodyWorldRect(u, i, r) && ov()) out.push(this.nodeIdOf(i));
    }
    return out;
  };
  // ссылка на тело: индекс | «i.gen» → индекс живого тела или −1 (устаревшее — −1, ручки тогда тихий no-op)
  Engine.prototype._resolve = function (ref) {
    const u = this.universe;
    if (typeof ref === 'number') return ref >= 0 && ref < u.count && (u.flags[ref] & 1) ? ref : -1;
    if (typeof ref === 'string') { const m = /^(\d+)\.(\d+)$/.exec(ref); if (!m) return -1; const i = +m[1]; return i < u.count && (u.flags[i] & 1) && (u.gen[i] | 0) === +m[2] ? i : -1; }
    return -1;
  };

  // ══════════════ ПАТЧ 3: РУЧКИ ХОЗЯИНА ══════════════
  Engine.prototype.bodyOfActivity = function (activityId) { return this.demiurge.bodyOfActivity(activityId); };
  // где тело на экране: { x, y, w, h } в координатах холста хоста (фактическая коробка); null — нет тела
  // МИРОВАЯ РАМКА КОМНАТЫ ПО ФАКТУ [x0,y0,x1,y1]: нарисованная (dom.bodyWorldRect — та же, что у оверлея и маркеров), не нарисована —
  // расчётом из факт-рамки через матрицу комнаты (тот же путь, что у flyTo). false — рамки нет.
  Engine.prototype._roomWorldRect = function (i, o4) {
    const u = this.universe, M = Graph.math;
    if (this.dom && this.dom.bodyWorldRect(u, i, o4)) return true;
    const m = M.getRoomMatrix(u, i, { sx: 1, tx: 0, ty: 0 });
    const x0 = m.sx * u.get_fact_frame_lx(i) + m.tx, y0 = m.sx * u.get_fact_frame_ly(i) + m.ty;
    const w = u.get_fact_frame_w(i) * m.sx, h = u.get_fact_frame_h(i) * m.sx;
    if (!(w > 0 && h > 0) || x0 !== x0 || y0 !== y0) return false;
    o4[0] = x0; o4[1] = y0; o4[2] = x0 + w; o4[3] = y0 + h; return true;
  };
  // ОБЩИЙ ПЛАН ЛИ СЕЙЧАС (Д-30): все корневые комнаты ЦЕЛИКОМ в видимой части холста (с учётом setViewInsets), по факту —
  // то, что видит глаз. Корневых нет — true (смотреть не на что, лететь незачем; решение автора). Не для каждого кадра.
  Engine.prototype.isOverview = function () {
    const u = this.universe, cam = this.camera, V = this._view(), CLSR = Graph.Universe.CLS.ROOM, R4 = [0, 0, 0, 0], eps = 0.5;
    const ord = u.get_root_order ? u.get_root_order() : [];
    for (let k = 0; k < ord.length; k++) {
      const r = ord[k];
      if (!(r >= 0 && r < u.count) || !(u.flags[r] & 1) || u.cls[r] !== CLSR || !this._roomWorldRect(r, R4)) continue;
      const a0 = (R4[0] - cam.x) * cam.scale, b0 = (R4[1] - cam.y) * cam.scale, a1 = (R4[2] - cam.x) * cam.scale, b1 = (R4[3] - cam.y) * cam.scale;
      if (a0 < V.x - eps || b0 < V.y - eps || a1 > V.x + V.w + eps || b1 > V.y + V.h + eps) return false;
    }
    return true;
  };
  // Комната — по факт-рамке (Д-30: раньше центр тела + размер, без смещения рамки frame_lx/ly — прямоугольник съезжал)
  Engine.prototype.screenRectOf = function (ref) {
    const i = this._resolve(ref); if (i < 0) return null;
    const u = this.universe;
    if ((u.flags[i] & 1) && u.cls[i] === Graph.Universe.CLS.ROOM) {
      const R4 = this._srR4 || (this._srR4 = [0, 0, 0, 0]), cam = this.camera;
      if (!this._roomWorldRect(i, R4)) return null;
      return { x: (R4[0] - cam.x) * cam.scale, y: (R4[1] - cam.y) * cam.scale, w: (R4[2] - R4[0]) * cam.scale, h: (R4[3] - R4[1]) * cam.scale };
    }
    if (!Graph.ResizeHit) return null;
    const r = Graph.ResizeHit.hitTest(this.universe, i, this.camera, -1e9, -1e9).screen;
    return r ? { x: r.cx - r.w / 2, y: r.cy - r.h / 2, w: r.w, h: r.h } : null;
  };
  // видно ли тело: экранный прямоугольник пересекает экран или лежит внутри (прозрачность и LOD не учитываются)
  Engine.prototype.isOnScreen = function (ref) {
    const r = this.screenRectOf(ref), c = this.camera;
    return !!r && r.w > 0 && r.h > 0 && r.x < c.vw && r.y < c.vh && r.x + r.w > 0 && r.y + r.h > 0;
  };
  // ВИДНО ЛИ ТЕЛО ПОЛЬЗОВАТЕЛЮ (Д-7): в кадре И нарисовано рендером в последнем кадре записи — отсев по мелкости,
  // бюджет, растворение решает сам рендер (dom.isDrawn), порогов здесь нет. Ответ — по последнему нарисованному кадру.
  Engine.prototype.isVisible = function (ref) {
    const i = this._resolve(ref);
    return i >= 0 && this.isOnScreen(i) && this.dom.isDrawn(this.universe, i);
  };
  // Карточка сменила вид узелка по тому же порогу, что использует рендер, в том числе за пределами экрана.
  Engine.prototype.isNodeExpanded = function (ref) {
    const i = this._resolve(ref), u = this.universe, U = Graph.Universe;
    return i >= 0 && !!(u.flags[i] & U.F_ACT_LIVE) && u.cls[i] !== U.CLS.ROOM &&
      u.get_fact_morph(i) >= this.cfg.beadViewUntil;
  };
  // ── ОТОРВАННЫЕ НОДЫ ──
  // setDetached(ref, on): on — нода перестаёт следовать укладке (место под неё резервируется, её цель стоит относительно
  // комнаты; толкается физикой ящиков, тащится и ресайзится мышью); off — мягко возвращается на место укладки.
  // Только ноды (не комнаты), только живые. Исполняется командой такта; true — команда принята.
  Engine.prototype.setDetached = function (ref, on) {
    const i = this._resolve(ref), u = this.universe;
    if (i < 0 || !(u.flags[i] & 1) || u.cls[i] === Graph.Universe.CLS.ROOM) return false;
    const d = this.demiurge, g = u.gen[i] | 0, v = on !== false;
    d.enqueue({ op: 'exec', run: () => { if ((u.gen[i] | 0) === g) d.setDetached(i, v); } });
    this.wakeUpDude();
    return true;
  };
  // оторвана ли (по ленте — после исполнения команды; команда этого такта ещё не видна)
  Engine.prototype.isDetached = function (ref) { const i = this._resolve(ref); return i >= 0 && !!(this.universe.flags[i] & 1) && !!this.universe.detached[i]; };
  // все оторванные (индексы тел)
  Engine.prototype.detachedList = function () { const L = this.demiurge._det, u = this.universe, o = []; if (L) for (const i of L) if ((u.flags[i] & 1) && u.detached[i]) o.push(i); return o; };
  // возвращается ли в укладку (мягкий возврат ещё идёт)
  Engine.prototype.isReturning = function (ref) { const i = this._resolve(ref), R = this.demiurge._detRet; return i >= 0 && !!R && R.some((e) => e.i === i && (this.universe.gen[i] | 0) === e.g); };
  // ПРИОРИТЕТ без перелёта: та же дверь, что у касания в графе (вес пина, медленное стравливание). null — снять.
  Engine.prototype.setPriority = function (ref) {
    const u = this.universe, i = ref == null ? -1 : this._resolve(ref);
    if (ref != null && i < 0) return false;
    if (u.get_priority_body() === i) return true;
    u._assignPriority(i, 'host');
    if (i >= 0) u.set_relax_request(i, 0);
    this.wakeUpDude();
    return true;
  };
  // ВИД НА ЛЕТУ: { label, kind, tone } у ноды, { label, tone, pid } у комнаты; null в поле — умолчание движка
  // НОДА БЕЗ РАМКИ (12.10.2026; кастомные скины): on = false — фон, шапка, обводка и тень не рисуются, видно только
  // содержимое — и на ВСЕХ LOD (контрол не снимается на дальнем зуме). Что делать на дальнем зуме и со вспышкой —
  // решает хозяин по событиям onFramelessLod / onFramelessFx. Тот же путь, что вид на лету (setNodeLook → lookV).
  // РЕСАЙЗ С ПРОПОРЦИЕЙ (12.10.2026): true — та, что при хвате; число — своя (ширина / высота, логические); false — свободно
  Engine.prototype.setResizeAspect = function (ref, a) {
    const i = this._resolve(ref); if (i < 0 || this.universe.cls[i] === Graph.Universe.CLS.ROOM) return false;
    this.universe.set_resize_aspect(i, a === true ? -1 : a === false || a == null ? 0 : a);
    return true;
  };
  Engine.prototype.setNodeFrame = function (ref, on) { return this.setNodeLook(ref, { frame: on !== false }); };
  // события тел без рамки: (id, value, info) — info = { i, bead, rect, … } (_bodyInfo) + extra
  Engine.prototype._emitFrameless = function (fn, i, value, extra) {
    const f = this[fn]; if (typeof f !== 'function') return;
    const info = this._bodyInfo(i, null); if (extra) Object.assign(info, extra);
    try { f(this.nodeIdOf(i), value, info); } catch (err) { console.error('[Intergentum] ' + fn + ':', err); }
  };
  Engine.prototype.setNodeLook = function (ref, look) {
    const i = this._resolve(ref); if (i < 0 || this.universe.cls[i] === Graph.Universe.CLS.ROOM) return false;
    const ok = this.demiurge.setLook(i, look); if (ok) this.wakeUpDude(); return ok;
  };
  Engine.prototype.setRoomLook = function (ref, look) {
    const i = this._resolve(ref); if (i < 0 || this.universe.cls[i] !== Graph.Universe.CLS.ROOM) return false;
    const ok = this.demiurge.setLook(i, look); if (ok) this.wakeUpDude(); return ok;
  };
  // РАЗМЕР НОДЫ СНАРУЖИ (логические единицы, лимиты ресайза). opts.animate (по умолчанию true) — доехать пружиной.
  // Исполняется командой такта (очередь демиурга) — вне скоупов, как любое рождение.
  Engine.prototype.setNodeSize = function (ref, w, h, opts) {
    const i = this._resolve(ref); if (i < 0) return false;
    const d = this.demiurge, g = this.universe.gen[i] | 0, an = !(opts && opts.animate === false);
    d.enqueue({ op: 'exec', run: () => { if ((this.universe.gen[i] | 0) === g) d.setSize(i, w, h, an); } });
    this.wakeUpDude();
    return true;
  };
  // СНОС МИРА целиком, мгновенно (без бусин и вспышек): мир, рендер, оверлей, эффекты, наведение, перелёт.
  // Из обработчика события или команды такта — откладывается до конца такта.
  Engine.prototype.clearWorld = function () {
    if (this._inTick) { this._clearReq = true; return; }
    this.cancelInput('world');
    if (Graph.LinkForce && Graph.LinkForce._regOf) { const s = Graph.LinkForce._regOf(this.universe); s.gEp = (s.gEp | 0) + 1; }   // Д-42 шаг 4: прошлое — недействительно
    if (this.cancelFly) this.cancelFly();
    this.dom.reset();
    if (this.overlay) this.overlay.clear();
    if (this.nodeFx) this.nodeFx.clear();
    this.demiurge.clear();
    this._hovers.clear(); this._hoverCounts.clear();
    this._hlH = -1; this._outlineH = -1;
    this._flushEvents();
    // Д-26: снос — одно событие на весь мир (по телам onNodeFreed не приходит)
    if (typeof this.onWorldCleared === 'function') { try { this.onWorldCleared(); } catch (e) { console.error('[Intergentum] onWorldCleared:', e); } }
    this.wakeUpDude();
  };
  Engine.prototype._queueResized = function (i, w0, h0) { this._evq.push({ t: 'rsz', i, g: this.universe.gen[i] | 0, w0, h0 }); };
  // РАЗДАЧА СОБЫТИЙ (конец такта; вне скоупов). Приоритет — наблюдением (дверей у него несколько: ввод, директор,
  // перелёт, хозяин), причина хранится с итоговым назначением.
  Engine.prototype._flushEvents = function () {
    const u = this.universe, cur = u.get_priority_body(), cg = cur >= 0 ? u.gen[cur] | 0 : -1;
    const reason = u.takePriorityReason();
    if (cur !== this._prioLast || cg !== this._prioLastGen) {
      const prev = this._prioLast, why = reason || (cur < 0 ? 'death' : 'pointer');
      this._prioLast = cur; this._prioLastGen = cg;
      const f = this.onPriorityChanged;
      if (typeof f === 'function') { try { f(cur >= 0 ? this.nodeIdOf(cur) : null, { i: cur, activityId: this._actOf(cur), reason: why, prev }); } catch (e) { console.error('[Intergentum] onPriorityChanged:', e); } }
    }
    if (!this._evq.length) return;
    const q = this._evq; this._evq = [];
    for (const ev of q) {
      // Д-26: тело освобождено (гашение кончилось, индекс свободен) — ровно один раз на тело
      if (ev.t === 'free') {
        const f = this.onNodeFreed;
        if (typeof f === 'function') { try { f(ev.id, { i: ev.i, activityId: ev.act, bead: ev.bead, reason: ev.reason }); } catch (e) { console.error('[Intergentum] onNodeFreed:', e); } }
        continue;
      }
      if (ev.t === 'unfold') {   // Д-40: разворот новорождённого узелка в ноду (тело живо и того же поколения)
        if (!(u.flags[ev.i] & 1) || (u.gen[ev.i] | 0) !== ev.g) continue;
        const f = this.onNodeUnfold;
        if (typeof f === 'function') { try { f(this.nodeIdOf(ev.i), { i: ev.i, activityId: this._actOf(ev.i) }); } catch (e) { console.error('[Intergentum] onNodeUnfold:', e); } }
        continue;
      }
      if (ev.t !== 'rsz') continue;
      const i = ev.i;
      if (!(u.flags[i] & 1) || (u.gen[i] | 0) !== ev.g) continue;
      const w = u.get_target_size_w(i), h = u.get_target_size_h(i);
      if (Math.abs(w - ev.w0) < 0.5 && Math.abs(h - ev.h0) < 0.5) continue;   // жест без изменения размера (перенос)
      const f = this.onNodeResized;
      if (typeof f === 'function') { try { f(this.nodeIdOf(i), { i, activityId: this._actOf(i), w, h }); } catch (e) { console.error('[Intergentum] onNodeResized:', e); } }
    }
  };
  // extra — доп. поля в info (onNodeIconClick: x, y, event)
  Engine.prototype._emitBody = function (fn, i, p, extra) {
    const f = this[fn]; if (typeof f !== 'function') return undefined;
    let info = i >= 0 ? this._bodyInfo(i, p) : null;
    if (info && extra) Object.assign(info, extra);
    try { return f(i >= 0 ? this.nodeIdOf(i) : null, info); } catch (err) { console.error('[Intergentum] ' + fn + ':', err); }
    return undefined;
  };
  // Обновление позиции внутри тела не меняет порядок. Старому подписчику
  // при уходе последнего изменившего цель возвращается предыдущее наведение.
  Engine.prototype._setHover = function (key, i, p) {
    const gen = this.universe.gen[i], old = this._hovers.get(key);
    if (!old && i < 0) return;
    if (old && old.i === i && old.gen === gen) { old.p = p; return; }
    const last = () => [...this._hovers.values()].at(-1);
    const prev = last();
    if (old) {
      this._hovers.delete(key);
      const n = this._hoverCounts.get(old.i) - 1;
      if (n) this._hoverCounts.set(old.i, n);
      else this._hoverCounts.delete(old.i);
    }
    if (i >= 0) {
      this._hovers.set(key, { i, gen, p });
      this._hoverCounts.set(i, (this._hoverCounts.get(i) || 0) + 1);
    }
    if (this.dom._emHoverAny(this.universe)) this.wakeUpDude();
    if (this.onNodePointerHover) {
      try { this.onNodePointerHover(key, i >= 0 ? this._bodyInfo(i, p) : null); }
      catch (err) { console.error('[Intergentum] onNodePointerHover:', err); }
    }
    const next = last();
    if (prev?.i !== next?.i || prev?.gen !== next?.gen) this._emitBody('onNodeHover', next?.i ?? -1, next?.p);
  };

  // ЭФФЕКТЫ ТЕЛ (node-fx.js). ref — индекс тела или id «i.gen» (нода, узелок, комната). → хэндл | −1
  Engine.prototype.addNodeEffect = function (ref, type, opts) { return this.nodeFx ? this.nodeFx.add(ref, type, opts) : -1; };
  Engine.prototype.removeNodeEffect = function (h, now) { return this.nodeFx ? this.nodeFx.remove(h, now) : false; };
  // вспышки фона: opts = { gain: 3, decayMs: 1000, pauseMs: 300, count: 3 (0 — до приоритета, −1 — до снятия), pow: 2.5, visibleOnly: true }
  Engine.prototype.flashNode = function (ref, opts) { return this.addNodeEffect(ref, 'flash', opts); };
  Engine.prototype.stopFlash = function (ref, now) { return this.nodeFx ? this.nodeFx.removeAll(ref, 'flash', now) : 0; };
  // Д-41 · покачивание: opts = { angleDeg: 10, periodMs: 900, count: 3 (0 — до приоритета, −1 — до снятия), pauseMs: 400, ease: 'cubic' | 'sine', visibleOnly: true }
  Engine.prototype.swayNode = function (ref, opts) { return this.addNodeEffect(ref, 'sway', opts); };
  Engine.prototype.stopSway = function (ref, now) { return this.nodeFx ? this.nodeFx.removeAll(ref, 'sway', now) : 0; };
  // РЕЖИМ РИСОВАНИЯ СТРЕЛОК: включить (повторный вызов — параметры последнего) / выключить
  // (посреди протяжки — отмена без событий). Отмена по Esc и т.п. — дело хозяина: он зовёт stopDrawLinks сам.
  Engine.prototype.startDrawLinks = function (opts, owner) { return this.draw ? this.draw.start(opts, owner) : false; };
  Engine.prototype.stopDrawLinks = function (owner) { return this.draw ? this.draw.stop(owner) : false; };
  Engine.prototype.isDrawingLinks = function (owner) { return !!this.draw?.get(owner); };
  // Д-24: отменить текущую протяжку, НЕ выходя из режима (Esc посреди протяжки); без протяжки — false
  Engine.prototype.cancelLinkDraw = function (owner) { return this.draw?.get(owner)?.cancelDraw() || false; };
  // текст тултипа у курсора во время протяжки (null — убрать); то же — info.setTooltip в onLinkDrawSnapEnter / Leave
  Engine.prototype.setDrawTooltip = function (txt, owner) { this.draw?.get(owner)?.setTooltip(txt); };
  // текст тултипа, пока режим включён, а протяжки нет (Д-17); null — без тултипа ожидания
  Engine.prototype.setDrawIdleTooltip = function (txt, owner) { this.draw?.get(owner)?.setIdleTooltip(txt); };
  // ТЕМА: 'dark' | 'light'. Палитра — Graph.THEMES (только чтение); событие — onThemeApplied.
  Engine.prototype.setTheme = function (name) {
    if (name !== 'dark' && name !== 'light') { console.warn('[Intergentum] setTheme: тема', name); return false; }
    this.dom._applyTheme(name); this.wakeUpDude(); return true;
  };
  Engine.prototype.getTheme = function () { const n = this.dom.theme; return { name: n, palette: Graph.THEMES[n] }; };
  // ПОДСВЕТКА ИЗВНЕ БЕЗ ПЕРЕЛЁТА (10.10.2026): одна на мир — например, мышь над строкой дерева. ref | null — снять.
  // Эффект тел 'highlight' (node-fx.js): ровное усиление фона с плавным входом и выходом. → хэндл | −1
  Engine.prototype.setHighlight = function (ref, opts) {
    return setSingleHighlight(this, ref, opts, '_hlH', 'highlight');
  };
  Engine.prototype.setOutlineHighlight = function (ref, opts) {
    return setSingleHighlight(this, ref, opts, '_outlineH', 'outline');
  };
  function setSingleHighlight(engine, ref, opts, field, type) {
    const fx = engine.nodeFx; if (!fx) return -1;
    const r = ref == null ? null : fx._ref(ref);
    const previous = engine[field], cur = fx.byH.get(previous);
    if (cur && r && cur.rec.i === r[0] && cur.rec.gen === r[1] && !cur.stop) return previous;
    if (cur) fx.remove(previous);
    engine[field] = r ? fx.add(ref, type, opts) : -1;
    return engine[field];
  }
  // ═══ ЛИНИЯ К РОДИТЕЛЮ — ПОПАДАНИЕ, ПОДСВЕТКА, ЩЕЛЧОК (Д-32, «стёрка линии к родителю») ═══
  // Линия к родителю — ребро графа «родитель → нода» (рисует dom-backend._edges). Комнаты не отдаются (не отрываются).
  //   emitterLinkAt(sx, sy, { tolPx, index }) → id «i.gen» ноды, чья линия под точкой (экранные px холста), иначе −1;
  //     только нарисованные в последнем кадре (скрытые, 'hover' не показанные, растворяющиеся — нет); ближайшая; index: true —
  //     индекс тела. Дёшево: только нарисованные рёбра.
  //   setEmitterLinkHot(ref | null) — горячая линия (толще, цветом текста темы); одна на мир; сама снимается со смертью / ребром.
  //   setEmitterLinkPick(false | { tolPx, canPick(id, info) → bool }) — ловлю делает движок: наведение → горячая + курсор
  //     (в режиме рисования — cursorOverLink) + onEmitterLinkHover(id | null, info); щелчок без увода (≤ 4 px) —
  //     onEmitterLinkClick(id, info), щелчок поглощён (ни пана, ни снятия выделения, ни протяжки). canPick — «можно ли»
  //     (нет — линия не ловится). info = { i, activityId, parent, parentId, parentActivityId, sx, sy }.
  Engine.prototype.emitterLinkAt = function (sx, sy, opts) {
    const u = this.universe, tol = opts && opts.tolPx != null ? +opts.tolPx : (+this.cfg.emitterLinkPickTolPx || 6);
    const e = this.dom && this.dom.emitterEdgeAt ? this.dom.emitterEdgeAt(u, +sx, +sy, tol) : -1;
    if (e < 0) return -1;
    const b = u.edgeDst[e];
    return opts && opts.index ? b : this.nodeIdOf(b);
  };
  Engine.prototype.setEmitterLinkHot = function (ref, owner = null) {
    const u = this.universe, D = this.dom; if (!D || !D.setHotEdge) return false;
    const i = ref == null ? -1 : this._resolve(ref);
    let e = -1;
    if (i >= 0) { const p = u.parentIdx[i]; for (let k = 0; k < u.edgeCount; k++) if (u.edgeDst[k] === i && u.edgeSrc[k] === p) { e = k; break; } }
    if (i >= 0 && e < 0) { D.setHotEdge(u, -1, -1, owner); this.wakeUpDude(); return false; }
    D.setHotEdge(u, i, e, owner);
    this.wakeUpDude();
    return true;
  };
  Engine.prototype.setEmitterLinkPick = function (opts, owner = null) {
    const picks = this._elPicks ??= new Map();
    if (!opts) { this._elPickHover(-1, null, owner); picks.delete(owner); return; }
    const pick = picks.get(owner) || { i: -1 };
    pick.tolPx = opts.tolPx != null ? +opts.tolPx : undefined;
    pick.canPick = typeof opts.canPick === 'function' ? opts.canPick : null;
    picks.set(owner, pick);
  };
  Engine.prototype._elInfo = function (i, p) {
    const u = this.universe, pr = u.parentIdx[i];
    return { owner: p?.owner ?? null, i, activityId: this._actOf(i), parent: pr, parentId: pr >= 0 ? this.nodeIdOf(pr) : null, parentActivityId: pr >= 0 ? this._actOf(pr) : null,
             sx: p ? p.sx : NaN, sy: p ? p.sy : NaN };
  };
  // ловля движком (из слоя ввода): тело под точкой с учётом canPick | −1
  Engine.prototype._elPickAt = function (p) {
    const P = this._elPicks?.get(p.owner ?? null); if (!P) return -1;
    const i = this.emitterLinkAt(p.sx, p.sy, { tolPx: P.tolPx != null ? P.tolPx : undefined, index: true });
    if (i < 0) return -1;
    if (P.canPick) { let ok = false; try { ok = !!P.canPick(this.nodeIdOf(i), this._elInfo(i, p)); } catch (e) { console.error('[Intergentum] canPick:', e); } if (!ok) return -1; }
    return i;
  };
  Engine.prototype._elPickHover = function (i, p, owner = p?.owner ?? null) {
    const pick = this._elPicks?.get(owner);
    if (!pick || (i === pick.i && (i < 0 || this.universe.gen[i] === pick.gen))) return;
    pick.i = i; pick.gen = this.universe.gen[i];
    this.setEmitterLinkHot(i >= 0 ? i : null, owner);
    const f = this.onEmitterLinkHover;
    if (typeof f === 'function') { try { f(i >= 0 ? this.nodeIdOf(i) : null, i >= 0 ? this._elInfo(i, p) : null, owner); } catch (e) { console.error('[Intergentum] onEmitterLinkHover:', e); } }
  };
  Engine.prototype._elPickClick = function (i, p) {
    const u = this.universe; if (!(i >= 0 && (u.flags[i] & 1))) return;
    const f = this.onEmitterLinkClick;
    if (typeof f === 'function') { try { f(this.nodeIdOf(i), this._elInfo(i, p)); } catch (e) { console.error('[Intergentum] onEmitterLinkClick:', e); } }
  };
  // рендер снял горячее ребро сам (нода умерла / ребро исчезло) — у ловли наведение тоже кончилось
  Engine.prototype._emitterHotLost = function (b, g, owner) {
    const pick = this._elPicks?.get(owner);
    if (pick?.i === b && pick.gen === g) this._elPickHover(-1, null, owner);
  };

  // ЛИНИЯ К ЭМИТТЕРУ (10.10.2026): ребро графа, входящее в ноду (её порождение). mode — 'shown' | 'hidden' | 'hover'
  // ('hover' — видна, пока курсор над нодой или её эмиттером). null — вернуть умолчание (cfg.emitterLinkDefault).
  Engine.prototype.setEmitterLink = function (ref, mode) {
    const r = this.nodeFx ? this.nodeFx._ref(ref) : (typeof ref === 'number' ? [ref, this.universe.gen[ref] | 0] : null);
    if (!r) return false;
    const u = this.universe;
    if (u.setEmitterMode(r[0], mode) && this.cfg.lineageHeads && Graph.LinkForce?.hasLinks(u) && u.roomIdx[r[0]] >= 0) {
      this.demiurge.aligner.markIsland(u.roomIdx[r[0]]);
    }
    this.wakeUpDude();
    return true;
  };
  // ══════════════ ОТЛАДКА (Д-15, 12.10.2026): только для консоли и тестов, рабочий путь не трогает ══════════════
  // engine.debug.describe(i) → описание тела (снимок, простой объект) | null; find(fn) → описания, где fn(описание) истинно;
  // check() → нарушения [{ i, activityId, problem }] (пусто — порядок); show(ref) — подсветить и долететь.
  // Читает только двери и ленты, ничего не пишет (кроме show: подсветка + перелёт — обычные ручки).
  function Debug(e) { this.e = e; }
  // traceDetached(true [, max = 200]) — хук записи цели оторванных: каждая запись (кроме «восстановить место») в консоль
  // со стеком (предупреждение «[Graph ОТОРВАННАЯ]»). false — выключить. Возвращает число пойманных записей.
  Debug.prototype.traceDetached = function (on, max) {
    const u = this.e.universe;
    if (on === false) { const n = u._detTrace ? u._detTrace.n : 0; u._detTrace = null; return n; }
    u._detTrace = { n: 0, max: max > 0 ? max : 200 };
    return 0;
  };
  Debug.prototype.describe = function (i) {
    const e = this.e, u = e.universe, d = e.demiurge, CL = Graph.Universe.CLS;
    if (!(i >= 0 && i < u.count) || !(u.flags[i] & 1)) return null;
    const m = d.meta[i] || null, room = u.cls[i] === CL.ROOM, inE = [], outE = [];
    for (let k = 0; k < u.edgeCount; k++) { if (u.edgeDst[k] === i) inE.push(u.edgeSrc[k]); if (u.edgeSrc[k] === i) outE.push(u.edgeDst[k]); }
    const f = u.flags[i];
    return {
      i, gen: u.gen[i] | 0, id: e.nodeIdOf(i), activityId: m ? m.activityId : null,
      what: room ? 'room' : (u.get_target_morph(i) < 0.5 ? 'bead' : 'node'),
      preset: room ? 'room' : (m && m.preset) || (u.cls[i] === CL.GUI ? 'gui' : null), label: m ? m.label || m.kind || '' : '',
      alive: !!(f & 32), dying: !!(f & 4), dissolving: d._isDissolving(i), dissolveByHost: !!(f & 64), floating: !!(f & 128), detached: !!u.detached[i],
      room: u.roomIdx[i], parent: u.parentIdx[i], inEdges: inE, outEdges: outE,
      rect: e.screenRectOf(i), visible: e.isVisible(i), priority: u.get_priority_body() === i,
      opacity: u.get_fact_opacity(i), morph: u.get_fact_morph(i)
    };
  };
  Debug.prototype.all = function () { const u = this.e.universe, out = []; for (let i = 0; i < u.count; i++) { const b = this.describe(i); if (b) out.push(b); } return out; };
  Debug.prototype.find = function (fn) { const all = this.all(); return typeof fn === 'function' ? all.filter((b) => { try { return !!fn(b); } catch (_) { return false; } }) : all; };
  Debug.prototype.check = function () {
    const e = this.e, u = e.universe, d = e.demiurge, out = [], act = (i) => (d.meta[i] ? d.meta[i].activityId : null);
    const live = (i) => i >= 0 && i < u.count && !!(u.flags[i] & 1);
    for (let k = 0; k < u.edgeCount; k++) {
      const a = u.edgeSrc[k], b = u.edgeDst[k];
      if (a < 0 || b < 0) continue;
      if (!live(a)) out.push({ i: b, activityId: act(b), problem: 'ребро ' + k + ' от свободного тела ' + a });
      if (!live(b)) out.push({ i: a, activityId: act(a), problem: 'ребро ' + k + ' к свободному телу ' + b });
    }
    for (let i = 0; i < u.count; i++) {
      if (!live(i)) continue;
      if (!d.meta[i]) out.push({ i, activityId: null, problem: 'живое тело без меты' });
      const p = u.parentIdx[i]; if (p >= 0 && !live(p)) out.push({ i, activityId: act(i), problem: 'родитель ' + p + ' свободен' });
      const r = u.roomIdx[i]; if (r >= 0 && !live(r)) out.push({ i, activityId: act(i), problem: 'комната ' + r + ' свободна' });
      // членство в укладке: счётчик детей-участников = пересчёт; у парящей детей-участников нет
      { let mk = 0; for (let c = u.firstChild[i], g = 0; c >= 0 && g <= u.count; c = u.nextSibling[c], g++) if (live(c) && !(u.flags[c] & 128)) mk++;
        if (mk !== u.memberKids[i]) out.push({ i, activityId: act(i), problem: 'счётчик детей-участников ' + u.memberKids[i] + ', по факту ' + mk });
        if ((u.flags[i] & 128) && mk > 0) out.push({ i, activityId: act(i), problem: 'парящая с детьми-участниками (' + mk + ')' }); }
    }
    if (d._byAct) for (const [id, i] of d._byAct) {
      if (!live(i)) out.push({ i, activityId: id, problem: 'карта активности указывает на свободное тело' });
      else if (act(i) !== id) out.push({ i, activityId: id, problem: 'карта активности указывает на тело активности ' + act(i) });
    }
    if (d._lostLog) for (const L of d._lostLog) out.push({ i: L.i, activityId: L.activityId, problem: 'освобождено без dissolve (режим хозяина), t=' + L.t.toFixed(2) + ' с' });
    return out;
  };
  Debug.prototype.show = function (ref) {
    const e = this.e, i = e._resolve(ref); if (i < 0) return false;
    e.setHighlight(i);
    return e.flyTo([i], undefined, { noPriority: true });
  };
  Graph.EngineDebug = Debug;

  // id ноды контракта («i.gen») по индексу тела
  Engine.prototype.nodeIdOf = function (i) { return this.dom._nodeId(this.universe, i);
  };

  Engine.prototype._resize = function () {
    const h = this.dom.host;
    this.camera.setViewport(h.clientWidth, h.clientHeight);
    this._hostRect = h.getBoundingClientRect();   // чтение геометрии только на resize, не в тике
  };

  // ВВОД — в engine/input.js (Graph.Input): Pointer Events → Director.down/move/up + камера.
  // Здесь только создание слоя; без input.js остаётся минимальный пан (лаборатория/стенды без мыши его не зовут).
  Engine.prototype.cancelInput = function (reason) {
    if (this.input) this.input.cancel(reason);
    else this.director?._finish(reason);
  };
  Engine.prototype._bindInput = function (host) {
    if (Graph.Input) { this.input = new Graph.Input(this, host); return; }
    let dragging = false, lx = 0, ly = 0;
    this._on(host, 'pointerdown', (e) => { dragging = true; lx = e.clientX; ly = e.clientY; host.setPointerCapture(e.pointerId); this.wakeUpDude(); });
    this._on(host, 'pointermove', (e) => { if (!dragging) return; this.camera.pan(e.clientX - lx, e.clientY - ly); lx = e.clientX; ly = e.clientY; this.wakeUpDude(); });
    const up = (e) => { dragging = false; try { host.releasePointerCapture(e.pointerId); } catch (_) {} };
    this._on(host, 'pointerup', up); this._on(host, 'pointercancel', up);
  };
  Graph.Engine = Engine;
  // фабрика компонента: Graph.createEngine({ config: {…}, capacity }) — каждый вызов даёт независимый экземпляр
  Graph.createEngine = function (options) { return new Graph.Engine(options); };
})(window.Intergentum.graph);
