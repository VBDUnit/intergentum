// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · dom-backend.js — DOM-БЭКЕНД (слой C). Строит полотно, worldLayer, дебаг-панель.
   ОДНА точка записи в кадр (writeFrame). DOM строго write-only. Спрайт-реестр/пулы — каркас.
   M1: рендер тел (стаб-карточки: агент тёплый/скруглён, тул холодный/угол), рамки комнат
   с сетками (0°/45°), рёбра-полоски, мёртвые хвосты-бусины. Кэш последних значений — пропуск
   лишних записей. Температуры/пулы/фрустум — M3. */
(function (Graph) {
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  if (Graph.__loaded_dom_backend) { console.warn('[Intergentum] модуль dom_backend: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_dom_backend = 1;

  // конфиг — у экземпляра (this.cfg, отдаёт движок), модульного нет (06.10.2026, движок-компонент)
  const CLS = Graph.Universe.CLS;

  // палитра материалов (M1): тёплый агент, холодный тул, золото портала
  const C_AGENT = '#e0794a', C_TOOL = '#49b6c4', C_GOLD = '#e6a763';

  function DomBackend(cfg) {
    this.cfg = cfg || Graph.CONFIG;
    this.host = null; this.world = null; this.debug = null;
    this._wp = new Float32Array(2);   // 2D₁: скрэтч для getWorldPos
    this.roomsLayer = null; this.edgesLayer = null; this.cardsLayer = null;
    this._bars = null; this._txt = {};
    this.cards = new Map();   // idx → el
    this.roomEls = new Map(); // roomIdx → el
    this.edgeEls = [];        // per edge
    // ОРИЕНТАЦИЯ УКЛАДКИ: ставит setOrientation, горячий путь только читает.
    //   _eAx/_eAy — множители оси концов ребра ('h': грани лево/право; 'v': верх/низ) — без ветвлений в цикле рёбер;
    //   _rootRA/_rootRB — префикс/суффикс строки радиуса корневой (прямые углы со стороны грани комнаты);
    //   _rootMask — какие углы корневой скруглены [tl, tr, br, bl] (концы линий оверлея).
    this._eAx = 1; this._eAy = 0; this._rootRA = '0 '; this._rootRB = ' 0'; this._rootMask = [0, 1, 1, 0];
    this.sprites = Object.create(null);
    this.beads = new Map();      // G2-D · i → лёгкий элемент узелка (вне карточного пула)
    this._beadPool = [];
    // M6·C 2D₃: chunks-per-room с CSS transform = camera · matrix_room. Карточки внутри — в ЛОКАЛЬНЫХ координатах без KS-масштаба.
    // Шрифт/скругление/бордер — всё масштабируется единым CSS transform (canvas-based zoom, как Figma/ComfyUI).
    this.roomChunks = new Map();  // roomIdx | -1 → div
    this._chunkWillChange = false;// текущее will-change на чанках
    this._focusBody = -1;         // нода с фокусом ввода в содержимом (ставит слой ввода)
  }

  DomBackend.prototype.attach = function (host) {
    const CFG = this.cfg;
    this.host = host;
    this._hostCss = host.style.cssText;   // detach() вернёт хосту его собственные стили
    // КОМПОНЕНТ НЕ НАВЯЗЫВАЕТ ХОСТУ РАЗМЕР И ПОЛОЖЕНИЕ (06.10.2026): было width/height 100% + position: relative
    // поверх стилей хозяина — хост в контейнере без высоты схлопывался в 0, а position: fixed хозяина затирался.
    // Размер задаёт хозяин; движок только делает хост контейнером позиционирования, если тот статичен.
    if (getComputedStyle(host).position === 'static') host.style.position = 'relative';
    Object.assign(host.style, {
      overflow: 'hidden',
      background: 'var(--eng-bg)', userSelect: 'none', touchAction: 'none', cursor: 'grab',
    });
    // ПЛОСКОСТЬ КУРСОРА: cursor наследуется — смена inline-курсора на корне пересчитывала стили
    // всего графа. Плоскость — пустой элемент без детей ПОД миром: всё, что указатель не ловит (мир, карточки,
    // рамки, оверлей), пропускает его к ней, и курсор берётся с неё; захват указателя — тоже на ней. Курсор
    // корня — постоянный 'grab'. Над кромкой ноды слот уже глушится (Input._edgeSlot) — указатель попадает в плоскость.
    { const cel = document.createElement('div');
      cel.setAttribute('data-intergentum-cursor', '');
      cel.style.cssText = 'position:absolute;left:0;top:0;right:0;bottom:0;cursor:grab;';
      host.insertBefore(cel, host.firstChild); this.cursorEl = cel; }
    this.theme = 'dark';
    this._applyTheme('dark');
    const world = document.createElement('div');
    Object.assign(world.style, { position: 'absolute', left: '0', top: '0', width: '0', height: '0', transformOrigin: '0 0' });
    host.appendChild(world); this.world = world;
    this._wcTimer = 0;   // таймер снятия will-change после жеста
    this.roomGrids = [];
    this._lastScale = -1;

    // сетка — ЭКРАННЫЙ слой (viewport-размер), а не гигантский мировой div.
    // Рисунок двигается через background-position/size из единой точки записи. Без гигантских слоёв.
    const grid = document.createElement('div');
    Object.assign(grid.style, {
      position: 'absolute', inset: '0', pointerEvents: 'none', zIndex: '0',
      backgroundImage:
        'linear-gradient(to right, var(--eng-grid) 0 1px, transparent 1px),' +
        'linear-gradient(to bottom, var(--eng-grid) 0 1px, transparent 1px)',
      backgroundRepeat: 'repeat',
    });
    host.insertBefore(grid, world);   // позади мира
    this.gridEl = grid;

    // ЭКРАННЫй слой оверлеев комнат (между фоном и миром): заливка+сетка комнат при 1:1,
    // никогда не внутри scale(k) — поэтому без растра/муара/гигантских текстур.
    const rov = document.createElement('div');
    Object.assign(rov.style, { position: 'absolute', inset: '0', pointerEvents: 'none', zIndex: '0', overflow: 'hidden' });
    host.insertBefore(rov, world);
    this.roomOverlayLayer = rov;
    this.roomOverlays = new Map();
    this.roomRects = new Map();
    // ЕДИНЫЙ ИСТОЧНИК мировых прямоугольников рамок для ПРИЁМКИ.
    // Отличие от roomRects: там только ВИДИМЫЕ комнаты (при кулле/упрощении запись удаляется),
    // и аудит наложений по ним мерил почти пустоту и давал ложное зелёное.
    // Здесь — ВСЕ живые комнаты с содержимым, той же формулой, без зависимости от камеры.
    this.roomFrames = new Map();

    // сублои: комнаты (сзади) → рёбра → карточки
    this.roomsLayer = mkLayer(world);
    this.edgesLayer = mkLayer(world);
    // Д-43: рёбра на пути связи и их наконечники — свой слой БЕЗ общей альфы рёбер (edgeOp), их непрозрачность — lineageLinkOpacity
    this.edgesLinkLayer = mkLayer(world);
    this.cardsLayer = mkLayer(world);
    // Каждый слой ограничивает собственный z-index. Когда карточки
    // разных комнат перекрыты, матрицу комнаты получают её прямые дети.
    // Слот остаётся в том же DOM с фокусом, выделением и документом iframe.
    this.cardsLayer.style.isolation = this.roomsLayer.style.isolation = 'isolate';
    const stacking = document.createElement('style');
    stacking.textContent = `.eng-foreground-room > * {
      translate: var(--eng-room-offset);
      scale: var(--eng-room-scale);
      transform-origin: 0 0;
    }`;
    world.appendChild(stacking);
    // тоггл пина: один слушатель на слой (карточки переиспользуются пулом — слушатели на элементах
    // либо копились бы дублями, либо требовали снятия при освобождении)
    this.cardsLayer.addEventListener('mousedown', (ev) => {
      const btn = ev.target && ev.target.closest ? ev.target.closest('[data-pin]') : null;
      if (!btn) return;
      const card = btn.closest('div[style]');
      let i = -1, node = btn;
      while (node && i < 0) { if (node._body !== undefined) i = node._body; node = node.parentElement; }
      void card;
      if (i < 0 || !this._u || !(this._u.flags[i] & 1)) return;
      ev.stopPropagation(); ev.preventDefault();
      const u2 = this._u;
      // Б-4 · КЛИК ПИНА ЗОВЁТ ДВЕРЬ. БЫЛО: `u2.pinned[i] = u2.pinned[i] ? 0 : 1;` — прямая
      // запись в ленту мимо `set_pin_weight`, то есть мимо санитизации (минус/NaN → «пина нет»,
      // бесконечность → максимальный float32). Сегодня безвредно (пишется 0 или 1), но эту же
      // ленту возьмёт агрегатор и будет писать КАЖДЫЙ КАДР — два независимых писателя одной
      // величины затрут ручной пин автора, и искаться это будет долго.
      u2.set_pin_weight(i, u2.get_pin_weight(i) > 0 ? 0 : 1);
      if (u2.wake) u2.wake(i);
      if (this.onPinToggle) this.onPinToggle(i, u2.get_pin_weight(i));
    });
    // тема применялась ДО создания слоёв (edgesLayer был null, гард молча пропускал alpha слоя) —
    // переприменить после построения: alpha рёбер на слое обязана встать при attach
    this._applyTheme(this.theme);

    // ДИАГНОСТИЧЕСКИЙ ОВЕРЛЕЙ ЭКРАННЫХ КООРДИНАТ (запрос автора). Чистый экранный слой,
    // лежит ВНЕ графа: ПЕРЕД миром (world/карточки/рёбра), НО ПОЗАДИ HUD (z-index 10:
    // fps, слайдеры, кнопки churn). Своих координат не имеет — только то, что насчитал движок.
    // СЛОЙ ОВЕРЛЕЯ: неподвижный экранный div поверх мира, под диагностикой и HUD.
    // Границы — ровно экран (overflow:hidden), указатель не ловит: попадание считает ввод векторно.
    const ovl = document.createElement('div');
    Object.assign(ovl.style, { position: 'absolute', inset: '0', pointerEvents: 'none', zIndex: '4', overflow: 'hidden' });
    host.appendChild(ovl);
    this.overlayLayer = ovl;

    const dov = document.createElement('div');
    Object.assign(dov.style, { position: 'absolute', inset: '0', pointerEvents: 'none', zIndex: '5', overflow: 'hidden', display: 'none' });
    host.appendChild(dov);
    this.diagLayer = dov;
    this._diagPool = [];
    this._diagUsed = 0;
    this._diagOn = false;
    this._diagCnt = { full: 0, part: 0, geom: 0 };
    this._dwp = new Float32Array(2);   // свой скрэтч: _wp принадлежит горячему пути _bodies

    if (CFG.debugHud !== false) this._buildDebug();   // продакшен: CFG.debugHud = false
    return this;
  };

  function mkLayer(parent) {
    const l = document.createElement('div');
    Object.assign(l.style, { position: 'absolute', left: '0', top: '0', width: '0', height: '0' });
    parent.appendChild(l); return l;
  }

  // темы: только переменные на хосте — переключение мгновенное, ничего не перестраиваем.
  // РЁБРА: цвет элемента — ПОЛНОСТЬЮ непрозрачный ink; общая полупрозрачность — ОДНА на
  // СЛОЕ (edgeOp): дешевле для композитора и линии к агентам/тулам равны по яркости
  // (просьба автора). bead — цвет узелка: в светлой приглушён (чёрные точки слишком
  // контрастны на фоне низкоконтрастных нод — автор).
  // ВРЕМЕННО (09.10.2026, эксперимент автора «своё, не стоковое»): TMP_DESIGN — заливки нод одной светлоты и хромы, разный
  // только оттенок (агент тёплый, тул холодный), сетки вдвое тише, текст тёмной темы нейтральный. false — как было.
  const TMP_DESIGN = true;
  const TMP_NO_NODE_BORDER = true;
  const TMP_ROOM_CAP_PLAIN = true;   // ВРЕМЕННО (10.10.2026, эксперимент автора): подпись комнаты — только текст, без подложки   // ВРЕМЕННО (09.10.2026, эксперимент автора): ноды без обводки и без линии под шапкой
  const THEMES = {
    // mixK — множитель доли тона во ВСЕХ mix() (заливки нод/комнат, обводки, сетки комнат): тёмная = 1 (как было),
    // светлая = 1.6 (06.10.2026, запрос автора: светлая тема блёклая, ориентир — референс комнат). gridA — альфа фоновой сетки.
    // ВРЕМЕННО (09.10.2026, эксперимент автора «уйти от тёплого коричневого»): фон тёмно-серый. Было: bg: '#17150f'
    dark:  { bg: '#141414', text: TMP_DESIGN ? '#e4e5e8' : '#e7dcc9', textdim: TMP_DESIGN ? '#9b9ea6' : '#b9ac93',
             cardWarm: 'oklch(0.255 0.024 60)', cardCold: 'oklch(0.255 0.024 235)', grid: 'rgba(255,255,255,0.05)', ehi: 'rgba(255,255,255,1)', elo: 'rgba(255,255,255,1)', edgeOp: 0.18, bead: '#ffffff', ink: '#ffffff', inkRgb: '235,225,205', mixK: 1, gridA: 0.10 },
    light: { cardWarm: 'oklch(0.965 0.02 70)', cardCold: 'oklch(0.965 0.02 230)', bg: '#f1ece2', text: '#1f190f', textdim: '#4a4133', grid: 'rgba(40,30,10,0.07)', ehi: 'rgba(40,30,12,1)', elo: 'rgba(40,30,12,1)', edgeOp: 0.42, bead: 'rgba(40,30,12,.6)', ink: '#241a0c', inkRgb: '40,30,12', mixK: 1.6, gridA: 0.16 },
  };
  // ПАЛИТРА ТЕМ НАРУЖУ (10.10.2026, запрос фронтенда Д-4) — только чтение: Graph.THEMES.dark.bg и т.п.
  // Смену темы хозяин ловит событием engine.onThemeApplied(name, palette).
  Graph.THEMES = Object.freeze({ dark: Object.freeze(Object.assign({}, THEMES.dark)), light: Object.freeze(Object.assign({}, THEMES.light)) });
  // ШРИФТЫ (10.10.2026, запрос фронтенда Д-1): семейства — из CSS-переменных хоста с запасным значением, как цвета темы:
  // --eng-font-ui (подписи, текст, GUI) и --eng-font-mono (шапки карточек, подписи комнат, служебное, HUD). Наследуются
  // каскадом в оверлей и контролы. Размеры и начертания — свои у каждого места.
  DomBackend.prototype._applyTheme = function (name) {
    const t = THEMES[name] || THEMES.dark, s = this.host.style;
    s.setProperty('--eng-bg', t.bg); s.setProperty('--eng-text', t.text); s.setProperty('--eng-textdim', t.textdim);
    s.setProperty('--eng-grid', t.grid); s.setProperty('--eng-ehi', t.ehi); s.setProperty('--eng-elo', t.elo);
    s.setProperty('--eng-ink', t.ink);
    s.setProperty('--eng-card-warm', t.cardWarm); s.setProperty('--eng-card-cold', t.cardCold);
    s.setProperty('--eng-mixk', String(t.mixK));
    this.host.setAttribute('data-theme', name);   // каскад вложенных контролов читает тему с предка (контракт §7ж)
    this._gridA = t.gridA;
    s.setProperty('--eng-bead', t.bead);
    // Д-39: цвет полосы прогресса по умолчанию — сдвиг светлоты фона ноды; запасной — для фона без цвета (градиент)
    s.setProperty('--eng-prog-dl', name === 'light' ? '-0.09' : '0.10');
    s.setProperty('--eng-prog-fb', name === 'light' ? 'rgba(0,0,0,0.12)' : 'rgba(255,255,255,0.16)');
    { const G = this.cfg.guiStackSrc || {}, gs = (name === 'light' ? G.light : G.dark) || (name === 'light' ? 'assets/gui/gui_edge_light.png' : 'assets/gui/gui_edge_dark.png');
      s.setProperty('--eng-gui-stack', 'url("' + Graph.assetUrl(this.cfg, gs) + '")');
      // середина плашки — диагональный градиент двух цветов (решение автора 10.10.2026: 310 КБ спрайта — не вариант)
      const F = this.cfg.guiFace || {}, fc = (name === 'light' ? F.light : F.dark) || (name === 'light' ? ['#f1e6cb', '#dac296'] : ['#7a592a', '#3a2915']);
      s.setProperty('--eng-gui-face', 'linear-gradient(to bottom right, ' + fc[0] + ', ' + fc[1] + ')'); }
    if (this.edgesLayer) this.edgesLayer.style.opacity = String(t.edgeOp);   // общая альфа рёбер — на слое
    this._gridInk = t.inkRgb;
    this.theme = name;
    // ореолы узелков: только в тёмной теме — переключаем живые и пул
    const gd = name === 'light' ? 'none' : '';
    if (this.beads) this.beads.forEach(function (el) { el.firstChild.style.display = gd; });
    if (this._beadPool) this._beadPool.forEach(function (el) { el.firstChild.style.display = gd; });
    if (this.gridEl) { this._lastScale = -1; this._gridDirty = true; }   // пересчёт сеток под новый ink
    if (this.onThemeApplied) this.onThemeApplied(this.theme, Graph.THEMES[this.theme]);
  };
  DomBackend.prototype.toggleTheme = function () { this._applyTheme(this.theme === 'dark' ? 'light' : 'dark'); };
  // Подъём карточек и цепочек комнат. Общий предок получает высшую
  // отметку своих захватов. Повторный кадр не трогает неизменный DOM.
  DomBackend.prototype._raisePriority = function (u) {
    const old = this._raisedEls ||= new Map(), next = this._nextRaised ||= new Map();
    next.clear();
    for (let k = 0; k <= u._raised.length; k++) {
      const i = u.foregroundBody(k);
      if (i < 0) continue;
      const z = k + 2, card = this.cards.get(i);
      if (card) next.set(card, z);
      let r = u.roomIdx[i];
      for (let d = 0; r >= 0 && d < 32; d++, r = u.roomIdx[r]) {
        const el = this.roomEls.get(r);
        if (el) next.set(el, z);
      }
    }
    for (const el of old.keys()) if (!next.has(el)) {
      el.style.zIndex = '';
      this._shadowRaise(el, '');
    }
    for (const [el, z] of next) {
      if (old.get(el) !== z) el.style.zIndex = String(z);
      if (el._chunk) el._chunk._raisedFrame = this._frameNo;
      this._shadowRaise(el, String(z));
    }
    this._raisedEls = next; this._nextRaised = old;
  };
  // DIRECTOR П15 · кнопка пина в шапке видна только в ручном режиме; при переключении режима — показать/скрыть на живых карточках
  DomBackend.prototype._pinBtnVisibility = function () {
    const CFG = this.cfg;
    const show = CFG.directorAutoPins === false;
    this.cards.forEach((el) => { const b = el._chrome.querySelector('[data-pin]'); if (b) b.style.display = show ? '' : 'none'; });
  };

  DomBackend.prototype._buildDebug = function () {
    const CFG = this.cfg;
    const p = document.createElement('div');
    p.style.cssText = 'position:absolute;left:12px;top:12px;z-index:10;font:11px/1.5 var(--eng-font-mono, ui-monospace, monospace);' +
      'color:#cdbfa6;background:rgba(20,17,11,0.82);border:1px solid rgba(255,255,255,0.12);' +
      'border-radius:8px;padding:8px 10px;min-width:210px;pointer-events:none;';
    p.innerHTML = '<div style="letter-spacing:.14em;color:#e6a763;text-transform:uppercase;margin-bottom:6px;padding-right:24px;">Graph · engine M3</div>';
    // СКРЫТЬ/ПОКАЗАТЬ HUD (запрос автора 08.10.2026): мини-кнопка в углу; свёрнутый HUD — только кнопка
    { const tg = document.createElement('button');
      tg.style.cssText = 'position:absolute;top:6px;right:6px;width:20px;height:18px;padding:0;pointer-events:auto;cursor:pointer;' +
        'font:11px var(--eng-font-mono, ui-monospace, monospace);line-height:16px;color:#cdbfa6;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.12);border-radius:4px;';
      let hidden = false;
      const apply = () => {
        tg.textContent = hidden ? '+' : '–'; tg.title = hidden ? 'показать HUD' : 'скрыть HUD';
        // свой display у каждого ряда (flex/grid) — запомнить при скрытии и вернуть как был, не затирать в ''
        for (const ch of p.children) {
          if (ch === tg) continue;
          if (hidden) { if (ch._hudD === undefined) ch._hudD = ch.style.display; ch.style.display = 'none'; }
          else if (ch._hudD !== undefined) { ch.style.display = ch._hudD; ch._hudD = undefined; }
        }
        p.style.minWidth = hidden ? '0' : '210px'; p.style.padding = hidden ? '0' : '8px 10px';
        p.style.width = hidden ? '32px' : ''; p.style.height = hidden ? '30px' : '';
      };
      tg.addEventListener('pointerdown', (e) => e.stopPropagation());
      tg.addEventListener('click', (e) => { e.stopPropagation(); hidden = !hidden; apply(); });
      this._hudToggle = { el: tg, apply };
      setTimeout(() => { p.appendChild(tg); apply(); }, 0); }
    const mk = (label) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;justify-content:space-between;gap:12px;';
      const l = document.createElement('span'); l.textContent = label; l.style.color = '#8c8069';
      const v = document.createElement('span'); v.textContent = '—';
      row.appendChild(l); row.appendChild(v); p.appendChild(row); return v;
    };
    // многострочные строки HUD (стравливание, жест, director): значение правым столбцом, « · » → перенос строки (решение автора: HUD заслонял полэкрана)
    const mkMulti = (label) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;justify-content:space-between;gap:12px;align-items:flex-start;';
      const l = document.createElement('span'); l.textContent = label; l.style.cssText = 'color:#8c8069;flex:none;';
      const v = document.createElement('span'); v.style.cssText = 'text-align:right;white-space:pre-line;';
      let last = null;
      Object.defineProperty(v, 'textContent2', { set(s) { if (s === last) return; last = s; v.textContent = String(s).split(' · ').join('\n'); } });
      row.appendChild(l); row.appendChild(v); p.appendChild(row); return v;
    };
    this._txt.fps = mk('fps'); this._txt.p99 = mk('p99 ms'); this._txt.react = mk('react renders');
    this._txt.bodies = mk('bodies'); this._txt.awake = mk('awake'); this._txt.dom = mk('live dom');
    this._txt.zoom = mk('zoom'); this._txt.cksum = mk('checksum');
    // диагностика экранных координат: считается КАЖДЫЙ кадр, независимо от того, включён оверлей
    // или нет (числа нужны и без рамок; когда оверлей выключен — ни одной DOM-записи).
    this._txt.visFull = mk('in view');
    this._txt.visPart = mk('in view · part');
    this._txt.visGeom = mk('in view · geom');
    // СТАБИЛИЗАЦИЯ · ПРИБОР. Мировое остаточное смещение запиненной ноды после перекладки:
    // последнее / максимум за сессию. С выключенной стабилизацией обязан краснеть — это его
    // доказательство чувствительности (урок первой попытки: единственный краснеющий прибор был заглушён).
    this._txt.stab = mk('stab drift');
    this._txt.stabN = mk('stab pins/rooms');
    this._txt.track = mk('запись трассы');
    // СТРАВЛИВАНИЕ: что сделал последний кадр + замер по кнопке
    this._txt.relax = mkMulti('стравливание');
    this._txt.relaxM = mk('напряжение Σ/макс');
    // DIRECTOR · жест: сессия сейчас + счётчики за жизнь
    this._txt.gesture = mkMulti('жест');
    // DIRECTOR · автопины и ставки
    this._txt.director = mkMulti('director');
    const osc = document.createElement('div');
    osc.style.cssText = 'display:flex;align-items:flex-end;gap:1px;height:34px;margin-top:6px;';
    const N = CFG.telemetryWindow, bars = new Array(N);
    for (let i = 0; i < N; i++) { const b = document.createElement('div'); b.style.cssText = 'width:1px;height:34px;background:#e6a763;transform-origin:bottom;transform:scaleY(0.02);'; osc.appendChild(b); bars[i] = b; }
    p.appendChild(osc);
    // кнопка переключения темы (единственный интерактивный элемент HUD)
    const btn = document.createElement('button');
    btn.textContent = '◐ тема';
    btn.style.cssText = 'margin-top:8px;width:100%;pointer-events:auto;cursor:pointer;font:11px var(--eng-font-mono, ui-monospace, monospace);color:#cdbfa6;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.14);border-radius:6px;padding:4px 0;';
    btn.addEventListener('click', () => this.toggleTheme());
    p.appendChild(btn);
    // M2 · стресс-кнопки (синтетика тел) — через хуки движка
    const rowB = document.createElement('div');
    rowB.style.cssText = 'display:flex;gap:4px;margin-top:6px;';
    const bstyle = 'flex:1;pointer-events:auto;cursor:pointer;font:10px var(--eng-font-mono, ui-monospace, monospace);color:#cdbfa6;background:rgba(255,255,255,0.06);border:1px solid rgba(255,255,255,0.14);border-radius:5px;padding:4px 0;';
    var self = this;
    [['+10k', 10000], ['+30k', 30000], ['clear', 0], ['log', -1], ['churn', -2], ['diag', -3]].forEach(function (spec) {
      const b = document.createElement('button'); b.textContent = spec[0]; b.style.cssText = bstyle;
      if (spec[1] === -2 && self._churnOn) { b.style.color = '#e0574a'; }
      if (spec[1] === -3 && self._diagOn) { b.style.color = '#e0574a'; }
      b.addEventListener('click', () => {
        if (spec[1] === -1) { const s = self.tel ? self.tel.snapshot('dom=' + (self._liveDom | 0)) : ''; console.log('[Intergentum]', s); }
        else if (spec[1] === -2) { self._churnOn = !self._churnOn; b.style.color = self._churnOn ? '#e0574a' : '#cdbfa6'; if (self.onChurn) self.onChurn(self._churnOn); }
        else if (spec[1] === -3) {
          self._diagOn = !self._diagOn;
          b.style.color = self._diagOn ? '#e0574a' : '#cdbfa6';
          self.diagLayer.style.display = self._diagOn ? '' : 'none';
          if (!self._diagOn) self._diagRelease(0);   // выключили — снять все рамки
        }
        else if (self.onStress) self.onStress(spec[1]);
      });
      rowB.appendChild(b);
    });
    p.appendChild(rowB);

    // Крутилки физики (живая правка CFG): slotK 1..10, slotExp 0.5..2
    const mkSlider = (label, key, min, max, step) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;align-items:center;gap:6px;margin-top:4px;pointer-events:auto;';
      const l = document.createElement('span'); l.textContent = label;
      l.style.cssText = 'color:#8c8069;width:60px;flex:none;';
      const s = document.createElement('input'); s.type = 'range';
      s.min = String(min); s.max = String(max); s.step = String(step); s.value = String(CFG[key]);
      s.style.cssText = 'flex:1;accent-color:#e6a763;cursor:pointer;';
      const v = document.createElement('span'); v.textContent = Number(CFG[key]).toFixed(2);
      v.style.cssText = 'color:#e6a763;font-variant-numeric:tabular-nums;width:36px;text-align:right;flex:none;';
      s.addEventListener('input', () => {
        CFG[key] = parseFloat(s.value);
        v.textContent = Number(CFG[key]).toFixed(2);
        if (self.engine) self.engine.demiurge.relayoutForest();   // R27: переложить лес с новыми отступами/скоростью
      });
      row.appendChild(l); row.appendChild(s); row.appendChild(v); p.appendChild(row);
    };
    // Демиург перепишет padX/padY всем телам из этих констант на каждом relayout — слайдеры живые.
    mkSlider('ratePos',      'ratePos',      1,    20,     0.1);
    mkSlider('nodePadX',     'nodePadX',     0,    100,    1);
    mkSlider('nodePadY',     'nodePadY',     0,    100,    1);
    mkSlider('ghostPadX',    'ghostPadX',    0,    60,     1);
    mkSlider('ghostPadY',    'ghostPadY',    0,    60,     1);

    // СТАБИЛИЗАЦИЯ · тумблер + селектор алгоритма усреднения.
    // Переключение любого из двух пачкает весь лес через выравниватель — стабилизация сработает
    // тем же путём, что и на любом другом событии (отдельного входа для стенда нет).
    const rowS = document.createElement('div');
    rowS.style.cssText = 'display:flex;gap:4px;margin-top:6px;';
    const kick = () => { if (self.engine) { self.engine.demiurge.aligner.invalidateAll(); self.engine._forceWake = true; } };
    const bStab = document.createElement('button');
    bStab.style.cssText = bstyle;
    const syncStab = () => {
      bStab.textContent = 'стабил ' + (CFG.stabEnabled ? 'вкл' : 'ВЫКЛ');
      bStab.style.color = CFG.stabEnabled ? '#cdbfa6' : '#e0574a';
    };
    bStab.addEventListener('click', () => { CFG.stabEnabled = !CFG.stabEnabled; syncStab(); kick(); });
    syncStab();
    rowS.appendChild(bStab);
    const bAvg = document.createElement('button');
    bAvg.style.cssText = bstyle;
    const syncAvg = () => { bAvg.textContent = 'ср: ' + CFG.stabAvg; };
    bAvg.addEventListener('click', () => {
      const ns = Graph.Stabilizer ? Graph.Stabilizer.avgNames() : [CFG.stabAvg];
      const k = ns.indexOf(CFG.stabAvg);
      CFG.stabAvg = ns[(k + 1) % ns.length];
      syncAvg(); kick();
    });
    syncAvg();
    rowS.appendChild(bAvg);
    // ЗАПИСЬ ТРАССЫ ПИНА (запрос автора): каждый кадр — мировые координаты первого
    // запиненного тела в список. Включение обнуляет буфер — можно писать фрагменты подряд.
    const bTrk = document.createElement('button');
    bTrk.style.cssText = bstyle;
    const syncTrk = () => {
      bTrk.textContent = CFG.pinTrack ? '● запись' : '○ запись';
      bTrk.style.color = CFG.pinTrack ? '#e0574a' : '#cdbfa6';
    };
    bTrk.addEventListener('click', () => {
      CFG.pinTrack = !CFG.pinTrack;
      if (CFG.pinTrack) self._trackReset();
      else self._trackStop();
      syncTrk();
      if (self.engine) self.engine._forceWake = true;
    });
    syncTrk();
    rowS.appendChild(bTrk);
    // АНИМАЦИЯ вкл/выкл. Выкл — все фактические координаты и скаляры каждый кадр мгновенно
    // равны целевым: ничто не летит. Флаг живёт в CFG, его же выставляет проп enableAnimations
    // компонента графа — оверлей только переключает.
    const rowA = document.createElement('div');
    rowA.style.cssText = 'display:flex;gap:4px;margin-top:4px;';
    const bAnim = document.createElement('button');
    bAnim.style.cssText = bstyle;
    const syncAnim = () => {
      const on = CFG.enableAnimations !== false;
      bAnim.textContent = on ? 'анимация вкл' : 'анимация ВЫКЛ';
      bAnim.style.color = on ? '#cdbfa6' : '#e0574a';
    };
    bAnim.addEventListener('click', () => {
      CFG.enableAnimations = (CFG.enableAnimations === false);
      syncAnim();
      if (self.engine) { for (let i = 0; i < self.engine.universe.count; i++) self.engine.universe.wake(i); self.engine._forceWake = true; }
    });
    syncAnim();
    rowA.appendChild(bAnim);
    p.appendChild(rowA);
    this._syncAnimBtn = syncAnim;   // кнопка следит за флагом, если его меняют снаружи (проп)
    p.appendChild(rowS);

    // ══════ СТРАВЛИВАНИЕ НАПРЯЖЕНИЯ · РУЧКИ ══════
    // HUD — имитация будущего демиурга: кладёт ЗАПРОСЫ через set_relax_request, скоупов не открывает,
    // целей не пишет. Исполнит скоуп целей следующего кадра.
    const rowR = document.createElement('div');
    rowR.style.cssText = 'display:flex;gap:4px;margin-top:6px;flex-wrap:wrap;';
    const relaxAsk = (pinnedOnly) => {
      if (!self.engine) return;
      const u3 = self.engine.universe, f = CFG.relaxDebugFrac;
      for (let i = 0; i < u3.count; i++) {
        if (!(u3.flags[i] & 1)) continue;
        const isPin = u3.get_pin_weight(i) > 0;
        if (pinnedOnly ? isPin : !isPin) u3.set_relax_request(i, f);
      }
      self.engine.wakeUpDude();
    };
    const bRP = document.createElement('button'); bRP.style.cssText = bstyle; bRP.textContent = 'к укладке: пины';
    bRP.title = 'один запрос: запиненные тела подвинуть к укладочным на долю с ползунка';
    bRP.addEventListener('click', () => relaxAsk(true));
    const bRA = document.createElement('button'); bRA.style.cssText = bstyle; bRA.textContent = 'к укладке: все';
    bRA.title = 'один запрос: все НЕзапиненные — к укладочным на долю (пины — препятствия)';
    bRA.addEventListener('click', () => relaxAsk(false));
    const bRE = document.createElement('button'); bRE.style.cssText = bstyle;
    const syncRE = () => { bRE.textContent = self._relaxEvery ? '● каждый кадр' : '○ каждый кадр'; bRE.style.color = self._relaxEvery ? '#e0574a' : '#cdbfa6'; };
    bRE.title = 'пока включено — запрос всем незапиненным каждый кадр (имитация демиурга)';
    bRE.addEventListener('click', () => { self._relaxEvery = !self._relaxEvery; syncRE(); if (self.engine) self.engine.wakeUpDude(); });
    syncRE();
    const bRM = document.createElement('button'); bRM.style.cssText = bstyle; bRM.textContent = 'замер';
    bRM.title = 'посчитать напряжение всего мира (один раз, под скоупом чтения укладочных)';
    bRM.addEventListener('click', () => {
      if (!self.engine || !Graph.Relax) return;
      const S = self.engine.universe.scope; S.layoutRead++;
      let m;
      try { m = Graph.Relax.measure(self.engine.universe, CFG.relaxTensionEps); } finally { S.layoutRead--; }
      self._relaxMeasure = m;
      if (self._txt.relaxM) self._txt.relaxM.textContent = m.сумма.toFixed(1) + ' / ' + m.макс.toFixed(1) + ' · тел ' + m.вНапряжении + '/' + m.тел + ' · худшее ' + m.кто;
    });
    rowR.appendChild(bRP); rowR.appendChild(bRA); rowR.appendChild(bRE); rowR.appendChild(bRM);
    p.appendChild(rowR);
    // DIRECTOR · режим пиннинга: авто (кнопка пина в шапке скрыта) / ручной (отладка)
    { const row = document.createElement('div'); row.style.cssText = 'display:flex;gap:4px;margin-top:4px;flex-wrap:wrap;pointer-events:auto;';
      const bAP = document.createElement('button'); bAP.style.cssText = bstyle;
      const syncAP = () => { const on = CFG.directorAutoPins !== false; bAP.textContent = 'пины: ' + (on ? 'авто (director)' : 'ручные (отладка)'); bAP.style.borderColor = on ? '#e6a763' : '#5c5346'; bAP.style.color = on ? '#e6a763' : '#cdbfa6'; };
      bAP.title = 'авто: Director пинит крупное в кадре и стравливает по экранному размеру; ручные: кнопка ○ в шапке карточки, Director пины не трогает';
      bAP.addEventListener('click', () => { CFG.directorAutoPins = CFG.directorAutoPins === false; syncAP(); self._pinBtnVisibility(); if (self.engine) self.engine.wakeUpDude(); });
      syncAP(); row.appendChild(bAP); p.appendChild(row); }
    // РУЧКИ КОМПОНЕНТА для проверки руками (06.10.2026): упорядочить всё/видимое, общий план (плавно / мгновенно)
    { const row = document.createElement('div'); row.style.cssText = 'display:flex;gap:4px;margin-top:4px;flex-wrap:wrap;pointer-events:auto;';
      const mkB = (txt, fn) => { const b = document.createElement('button'); b.style.cssText = bstyle; b.textContent = txt; b.addEventListener('click', fn); row.appendChild(b); };
      // РЕЖИМ РИСОВАНИЯ СТРЕЛОК (стенд): вкл — параметры стенда (window.INTERGENTUM_DRAW_OPTS) или умолчания; подпись — по состоянию
      { const b = document.createElement('button'); b.style.cssText = bstyle;
        const sync = () => { const on = !!(self.engine && self.engine.isDrawingLinks && self.engine.isDrawingLinks()); b.textContent = 'рисование: ' + (on ? 'вкл' : 'выкл'); b.style.borderColor = on ? '#e6a763' : ''; };
        b.addEventListener('click', () => { const e = self.engine; if (!e || !e.startDrawLinks) return; if (e.isDrawingLinks()) e.stopDrawLinks(); else e.startDrawLinks(window.INTERGENTUM_DRAW_OPTS || {}); window.__erase = false; sync(); });
        self._syncDrawBtn = sync; sync(); row.appendChild(b); }
      // стенд «стёрка»: тот же режим рисования без источников (window.INTERGENTUM_ERASE_OPTS) — клик по линии решает хозяин
      if (typeof window !== 'undefined') mkB('стёрка', () => { const e = self.engine; if (!e || !e.startDrawLinks || !window.INTERGENTUM_ERASE_OPTS) return;
        if (e.isDrawingLinks() && window.__erase) { e.stopDrawLinks(); window.__erase = false; } else { e.startDrawLinks(window.INTERGENTUM_ERASE_OPTS); window.__erase = true; } });
      mkB('упорядочить всё', () => self.engine && self.engine.arrange(false));
      // ЗАПИСЬ ТРАЕКТОРИЙ (engine/recorder.js, отладка): вкл/выкл; после стопа — скачать файл записи
      if (Graph.Recorder) { const b = document.createElement('button'); b.style.cssText = bstyle; row.appendChild(b);
        const bd = document.createElement('button'); bd.style.cssText = bstyle; bd.textContent = 'скачать запись'; row.appendChild(bd);
        const sync = () => { const r = self.engine && self.engine.recorder; const on = !!(r && r.on); b.textContent = on ? '■ стоп записи' : '● запись'; b.style.color = on ? '#ff4b3e' : '#cdbfa6'; bd.style.display = r && r.last && !on ? '' : 'none'; };
        b.addEventListener('click', () => { if (self.engine) Graph.recorderOf(self.engine).toggle(); sync(); });
        bd.addEventListener('click', () => { const r = self.engine && self.engine.recorder; if (r) r.download(); });
        self._syncRecBtn = sync; sync(); }
      // ОРИЕНТАЦИЯ УКЛАДКИ: горизонтальная ↔ вертикальная, сразу переукладка
      { const b = document.createElement('button'); b.style.cssText = bstyle; row.appendChild(b);
        const sync = () => { b.textContent = CFG.layoutOrientation === 'v' ? 'укладка: ↓ верт.' : 'укладка: → гориз.'; };
        b.addEventListener('click', () => { const e = self.engine; if (e && e.setLayoutOrientation) e.setLayoutOrientation(CFG.layoutOrientation === 'v' ? 'h' : 'v'); sync(); });
        self._syncOrientBtn = sync; sync(); }
      // Д-43: связи вдоль родословной — наконечниками на линии
      { const b = document.createElement('button'); b.style.cssText = bstyle; row.appendChild(b);
        const sync = () => { b.textContent = CFG.lineageHeads ? 'родословная: наконечники' : 'родословная: дуги'; };
        b.addEventListener('click', () => { const e = self.engine; if (e && e.setLineageHeads) e.setLineageHeads(!CFG.lineageHeads); sync(); });
        sync(); }
      mkB('упорядочить видимое', () => self.engine && self.engine.arrange(true));
      mkB('упорядочить всё, кроме оторванных', () => self.engine && self.engine.arrange(false, { detached: false }));
      // ОТОРВАННЫЕ: переключить отрыв у приоритетной ноды (последней тронутой / выбранной перелётом).
      // СТЕНД (запрос автора 15.10.2026): вместе с отрывом прячется линия к эмиттеру — отрыв видно глазом; возврат — показывает.
      // Это две независимые ручки движка (setDetached / setEmitterLink); связывает их только эта кнопка стенда.
      mkB('оторвать / вернуть приоритетную', () => { const e = self.engine; if (!e) return; const p = e.universe.get_priority_body ? e.universe.get_priority_body() : -1; if (p < 0) return;
        const on = !e.isDetached(p); e.setDetached(p, on); if (e.setEmitterLink) e.setEmitterLink(p, on ? 'hidden' : null); });
      mkB('вернуть все оторванные', () => { const e = self.engine; if (!e) return; for (const i of e.detachedList()) { e.setDetached(i, false); if (e.setEmitterLink) e.setEmitterLink(i, null); } });
      mkB('общий план', () => self.engine && self.engine.flyTo(null));
      mkB('общий план · 0 с', () => self.engine && self.engine.flyTo(null, 0));
      mkB('к случайной ноде', () => {
        const e = self.engine; if (!e) return;
        const u = e.universe, CLSR = Graph.Universe.CLS.ROOM, pool = [];
        for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && u.cls[i] !== CLSR && u.get_target_morph(i) >= 0.5) pool.push(i);
        if (pool.length) e.flyTo([pool[(Math.random() * pool.length) | 0]]);
      });
      p.appendChild(row); }
    // ползунок доли — без перекладки (mkSlider зовёт relayoutForest, здесь это не нужно)
    { const row = document.createElement('div');
      row.style.cssText = 'display:flex;align-items:center;gap:6px;margin-top:4px;pointer-events:auto;';
      const l = document.createElement('span'); l.textContent = 'доля'; l.style.cssText = 'color:#8c8069;width:60px;flex:none;';
      const s = document.createElement('input'); s.type = 'range'; s.min = '0'; s.max = '1'; s.step = '0.01'; s.value = String(CFG.relaxDebugFrac);
      s.style.cssText = 'flex:1;accent-color:#e6a763;cursor:pointer;';
      const v = document.createElement('span'); v.textContent = Number(CFG.relaxDebugFrac).toFixed(2);
      v.style.cssText = 'color:#e6a763;font-variant-numeric:tabular-nums;width:36px;text-align:right;flex:none;';
      s.addEventListener('input', () => { CFG.relaxDebugFrac = parseFloat(s.value); v.textContent = CFG.relaxDebugFrac.toFixed(2); });
      row.appendChild(l); row.appendChild(s); row.appendChild(v); p.appendChild(row); }
    // ТЕНЬ ЛИНИЙ ОВЕРЛЕЯ (запрос автора 07.10.2026): непрозрачность фона всех составных ассетов — подобрать на глаз
    { const row = document.createElement('div');
      row.style.cssText = 'display:flex;align-items:center;gap:6px;margin-top:4px;pointer-events:auto;';
      const l = document.createElement('span'); l.textContent = 'тень'; l.style.cssText = 'color:#8c8069;width:60px;flex:none;';
      const ov = () => this.engine && this.engine.overlay;
      const cur = () => { const o = ov(); const x = o && o.getBackdropOpacity(); return x == null ? 0.25 : x; };
      const s = document.createElement('input'); s.type = 'range'; s.min = '0'; s.max = '1'; s.step = '0.01'; s.value = String(cur());
      s.style.cssText = 'flex:1;accent-color:#e6a763;cursor:pointer;';
      const v = document.createElement('span'); v.textContent = cur().toFixed(2);
      v.style.cssText = 'color:#e6a763;font-variant-numeric:tabular-nums;width:36px;text-align:right;flex:none;';
      s.addEventListener('input', () => { const x = parseFloat(s.value); v.textContent = x.toFixed(2); if (ov()) ov().setBackdropOpacity(x); });
      // ассет грузится после HUD — подтянуть значение, когда появится (без вмешательства, если автор уже крутил)
      let touched = false; s.addEventListener('pointerdown', () => { touched = true; });
      const sync = () => { if (touched) return; const o = ov(); const x = o && o.getBackdropOpacity(); if (x == null) { setTimeout(sync, 300); return; } s.value = String(x); v.textContent = x.toFixed(2); };
      setTimeout(sync, 300);
      // своя ручка на каждую тему: при смене темы показать значение новой
      let th = this.theme; setInterval(() => { if (this.theme !== th) { th = this.theme; touched = false; sync(); } }, 400);
      row.appendChild(l); row.appendChild(s); row.appendChild(v); p.appendChild(row); }
    // ШТРИХОВЫЕ ЛИНИИ (запрос автора 07.10.2026): высота середины (параллакс/размер/расфокус), порог расфокуса, размытие тени
    [['высота', 'heightK', 0, 0.6, 0.01], ['расфокус', 'blurM', 0.05, 2, 0.01], ['тень·разм', 'shadowFrame', 0, 29, 1],
      ['штрих', 'dashLen', 2, 120, 0.5], ['зазор', 'gapLen', 2, 120, 0.5],
      // волна (08.10.2026): хвост кометы (1 — симметричный колокол) и пик; действуют на НОВЫЕ волны
      ['линии', 'dashOp', 0, 1, 0.01], ['над нодой', 'overNode', 0, 1, 0.01], ['в·хвост', 'glowTail', 1, 6, 0.1], ['в·пик', 'glowPeak', 0.1, 1, 0.05]].forEach(([lab, key, mn, mx, stp]) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;align-items:center;gap:6px;margin-top:4px;pointer-events:auto;';
      const l = document.createElement('span'); l.textContent = lab; l.style.cssText = 'color:#8c8069;width:60px;flex:none;';
      const ov = () => this.engine && this.engine.overlay;
      const s = document.createElement('input'); s.type = 'range'; s.min = String(mn); s.max = String(mx); s.step = String(stp);
      s.style.cssText = 'flex:1;accent-color:#e6a763;cursor:pointer;';
      const v = document.createElement('span'); v.textContent = '—';
      v.style.cssText = 'color:#e6a763;font-variant-numeric:tabular-nums;width:36px;text-align:right;flex:none;';
      const fmt = (x) => (stp >= 1 ? String(Math.round(x)) : stp >= 0.5 ? Number(x).toFixed(1) : Number(x).toFixed(2));
      s.addEventListener('input', () => { const x = parseFloat(s.value); v.textContent = fmt(x); if (ov()) ov().setDashParam(key, x); });
      let touched = false; s.addEventListener('pointerdown', () => { touched = true; });
      const sync = () => { if (touched) return; const o = ov(); const x = o && o.getDashParam(key); if (x == null) { setTimeout(sync, 300); return; } s.value = String(x); v.textContent = fmt(x); };
      setTimeout(sync, 300);
      row.appendChild(l); row.appendChild(s); row.appendChild(v); p.appendChild(row);
    });
    // СТРАВЛИВАНИЕ ПРИ ДВИЖЕНИИ КАМЕРЫ (запрос автора 09.10.2026): ставки пана и зума (1/с) и потолок скорости цели
    // (мировые px/с) — прямо в конфиг экземпляра, действуют со следующего такта
    [['стр·пан', 'relaxPanRate', 0, 5, 0.05], ['стр·зум', 'relaxZoomRate', 0, 5, 0.05], ['стр·потол', 'relaxMaxSpeedPx', 0, 2000, 10]].forEach(([lab, key, mn, mx, stp]) => {
      const row = document.createElement('div');
      row.style.cssText = 'display:flex;align-items:center;gap:6px;margin-top:4px;pointer-events:auto;';
      const l = document.createElement('span'); l.textContent = lab; l.style.cssText = 'color:#8c8069;width:60px;flex:none;';
      const s = document.createElement('input'); s.type = 'range'; s.min = String(mn); s.max = String(mx); s.step = String(stp);
      s.style.cssText = 'flex:1;accent-color:#e6a763;cursor:pointer;';
      const v = document.createElement('span');
      v.style.cssText = 'color:#e6a763;font-variant-numeric:tabular-nums;width:36px;text-align:right;flex:none;';
      const fmt = (x) => (stp >= 1 ? String(Math.round(x)) : Number(x).toFixed(2));
      s.value = String(CFG[key]); v.textContent = fmt(CFG[key]);
      s.addEventListener('input', () => { const x = parseFloat(s.value); v.textContent = fmt(x); CFG[key] = x; });
      row.appendChild(l); row.appendChild(s); row.appendChild(v); p.appendChild(row);
    });
    // Д-43 · вид наконечников родословной — через ручку engine.setLineageHeadStyle (угол острия полный, длина штриха,
    // толщина × ребра, непрозрачность рёбер на пути связи; кнопка «непрозр. связи» включает/выключает свою непрозрачность)
    { const hs = () => this.engine && this.engine.getLineageHeadStyle ? this.engine.getLineageHeadStyle() : null;
      const b = document.createElement('button'); b.style.cssText = bstyle;
      const sync = () => { const st = hs(); b.textContent = st && st.linkOpacity != null ? 'непрозр. связи: своя' : 'непрозр. связи: как у рёбер'; };
      b.addEventListener('click', () => { const e = this.engine, st = hs(); if (e && st) e.setLineageHeadStyle({ linkOpacity: st.linkOpacity != null ? null : 1 }); sync(); });
      sync(); p.appendChild(b);
      [['остриё°', 'angleDeg', 10, 150, 1], ['длина', 'lenPx', 2, 80, 1], ['толщина', 'thick', 0.25, 4, 0.05], ['непрозр.', 'linkOpacity', 0, 1, 0.01]].forEach(([lab, key, mn, mx, stp]) => {
        const row = document.createElement('div');
        row.style.cssText = 'display:flex;align-items:center;gap:6px;margin-top:4px;pointer-events:auto;';
        const l = document.createElement('span'); l.textContent = lab; l.style.cssText = 'color:#8c8069;width:60px;flex:none;';
        const s = document.createElement('input'); s.type = 'range'; s.min = String(mn); s.max = String(mx); s.step = String(stp);
        s.style.cssText = 'flex:1;accent-color:#e6a763;cursor:pointer;';
        const v = document.createElement('span');
        v.style.cssText = 'color:#e6a763;font-variant-numeric:tabular-nums;width:36px;text-align:right;flex:none;';
        const fmt = (x) => (x == null ? '—' : (stp >= 1 ? String(Math.round(x)) : Number(x).toFixed(2)));
        const st0 = hs(); const x0 = st0 ? st0[key] : null; s.value = String(x0 == null ? 1 : x0); v.textContent = fmt(x0);
        s.addEventListener('input', () => { const e = this.engine; if (!e) return; const x = parseFloat(s.value); const o = {}; o[key] = x; e.setLineageHeadStyle(o); v.textContent = fmt(x); if (key === 'linkOpacity') sync(); });
        row.appendChild(l); row.appendChild(s); row.appendChild(v); p.appendChild(row);
      }); }
    // КОМПАКТНОСТЬ (запрос автора 15.10.2026): ряды кнопок переносятся в ширину панели (раньше панель растягивалась
    // по самому длинному ряду до ~60 % экрана); подряд идущие ползунки — сеткой в две колонки (каждый вдвое короче).
    p.style.maxWidth = '520px';
    { const kids = Array.from(p.children); let grid = null;
      for (const el of kids) {
        const isSlider = el.tagName === 'DIV' && !!el.querySelector('input[type=range]');
        if (!isSlider) { grid = null; continue; }
        if (!grid) { grid = document.createElement('div'); grid.style.cssText = 'display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);column-gap:12px;'; p.insertBefore(grid, el); }
        el.style.minWidth = '0';
        el.querySelector('input[type=range]').style.minWidth = '0';
        grid.appendChild(el);
      } }
    { const kids = p.querySelectorAll('div'); for (const el of kids) if (el.style.display === 'flex' && el.querySelector(':scope > button')) {
        el.style.flexWrap = 'wrap';
        // кнопка — своей ширины (подпись в одну строку), ряд переносится; остаток ряда делят поровну
        for (const b of el.querySelectorAll(':scope > button')) { b.style.flex = '1 1 auto'; b.style.whiteSpace = 'nowrap'; }
      } }

    this._bars = bars; this.host.appendChild(p); this.debug = p;
  };

  // ---------- ЕДИНАЯ точка записи ----------
  // M3: мировой слой НЕ масштабируется. Каждый видимый элемент позиционируется в экранных
  // координатах (world→screen), фрустум-куллинг + пулы + LOD. Нет гигантского scale(k)-слоя —
  // нет взрыва текстур ни на зум-ин, ни на зум-аут. Живой DOM = десятки-сотни, не тысячи.
  // sub-5 · единая точка записи (INVARIANT). Горячий путь НЕ читает layout: ни offsetWidth/Height,
  // ни getBoundingClientRect, ни getComputedStyle. Все геометрические первоисточники — SoA-буферы
  // Вселенной (posX/sizeW/…) + camera. Любое чтение DOM в writeFrame — принудительный layout, баг по
  // умолчанию. Кеш el._tr/._lo/… отсекает повторные style-записи когда тело осело (snap в Фазе A
  // гарантирует точное совпадение posX кадр-в-кадр → качаются только активные).
  DomBackend.prototype.writeFrame = function (camera, u, telemetry, demiurge) {
    const CFG = this.cfg;
    const t = telemetry;
    if (camera._dirty || this._gridDirty) { this._grid(camera); camera._dirty = false; this._gridDirty = false; }
    if (t) t.mark('rooms'); this._u = u; this._roomsRd(u); this._rooms(u, demiurge, camera); if (t) t.markEnd('rooms');
    if (t) t.mark('overlays'); this._roomOverlays(camera); if (t) t.markEnd('overlays');
    if (t) t.mark('bodies'); this._bodies(u, demiurge, camera); if (t) t.markEnd('bodies');
    this._raisePriority(u);
    // СЛОЙ ОВЕРЛЕЯ: после тел — факт свежий, вид узелков известен
    if (this.engine && this.engine.overlay && this.overlayLayer) { if (t) t.mark('links'); this.engine.overlay.frame(u, camera, this); if (t) t.markEnd('links'); }
    if (CFG.pinTrack) this._trackPin(u);   // трасса пина: одна выборка НА КАДР
    if (t) t.mark('chunks'); this._chunks(camera); if (t) t.markEnd('chunks');
    if (t) t.mark('edges'); this._edges(u, camera); if (t) t.markEnd('edges');
    this._diagScreenRects(u, camera);   // после _bodies: rd-матрицы и карты видимости кадра уже свежие
    if (this.debug) this._debug(camera, u, telemetry);
  };

  // M3 · двухфазный зум: одна transform-запись на комнату вместо N по карточкам.
  // Композиция: translate(-cx*k,-cy*k) scale(k/KS). Точка (lx,ly)=(posX*KS,posY*KS) внутри чанка
  // кладётся на экран в (posX*k-cx*k,posY*k-cy*k) = (posX-cx)*k — то же, что пер-карточка раньше.
  // will-change: во время жеста вкл (GPU-слой), после — выкл (память не съедаем постоянно).
  // M6·C 2D₂ · Transform чанка комнаты = camera · matrix_room. Для корневой (roomKey=-1): matrix=identity.
  // Для вложенной: чанк наследует масштаб/смещение своей комнаты — content внутри пишется в Local(комнаты)
  // и визуально масштабируется композицией. Один источник матриц (math.getRoomMatrix) для CSS-transform.
  DomBackend.prototype._chunks = function (cam) {
    const u = this._u;
    const out = this._chOut || (this._chOut = { sx: 0, tx: 0, ty: 0 });   // скрэтч (12.10.2026: без объекта и замыкания на кадр)
    const k = cam.scale, cx = cam.x, cy = cam.y;
    for (const [roomKey, ch] of this.roomChunks) {
      let sx = 1, tx = 0, ty = 0;
      if (roomKey >= 0 && u && (u.flags[roomKey] & 1) && u.cls[roomKey] === CLS.ROOM) {
        Graph.math.getRoomMatrix(u, roomKey, out);   // к2: одна матрица на движок
        sx = out.sx; tx = out.tx; ty = out.ty;
      }
      // 3.1 · ЧАНК НЕСЁТ И ЗУМ, И МАСШТАБ ВЛОЖЕННОСТИ. Приговор автора: «вложенность нод и зум
      // камеры — всё это делается только через scale и никак иначе». Матрица после 1.5 масштаба
      // не несёт (sx ≡ 1), поэтому множитель берётся из ленты напрямую.
      //
      // МАСШТАБ СОДЕРЖИМОГО, А НЕ САМОЙ КОМНАТЫ. Лента хранит масштаб тела КАК ЧЛЕНА СВОЕГО
      // РОДИТЕЛЯ: для комнаты это «насколько мелкая она в родительском пространстве», а её
      // содержимому нужен масштаб ВНУТРИ неё — вдвое меньший. Первая версия брала масштаб самой
      // комнаты, и координата делилась на масштаб тела: величины разные, расхождение ровно вдвое
      // на каждый уровень вложенности, накопление 2^глубина. Прибор Э17 «правда пикселя» показал
      // это числами: масштабТела 0.25 против масштабаЧанка 0.5, сдвиг позиции 1327px при зуме 1
      // и 5307px при зуме 4 (растёт пропорционально зуму — значит ошибка в множителе, не в сдвиге),
      // габарит вдвое шире ожидаемого. Корневые комнаты выглядели целыми потому, что у них обе
      // величины равны единице.
      const rsRoom = (roomKey >= 0 && u && u.rscale[roomKey] > 0)
        ? u.rscale[roomKey] * (u.roomIdx[roomKey] >= 0 ? 0.5 : 1)
        : 1;
      const finalScale = sx * k * rsRoom;
      const finalTx = tx * k - cx * k;
      const finalTy = ty * k - cy * k;
      const tr = 'translate(' + finalTx.toFixed(1) + 'px,' + finalTy.toFixed(1) + 'px) scale(' + finalScale.toFixed(5) + ')';
      const lift = this.roomChunks.size > 1 && ch._raisedFrame === this._frameNo;
      if (ch._tr === tr && ch._lift === lift) continue;
      if (!!ch._lift !== lift) ch.classList.toggle('eng-foreground-room', lift);
      ch._lift = lift; ch._tr = tr;
      if (lift) {
        ch.style.transform = '';
        ch.style.setProperty('--eng-room-offset', finalTx.toFixed(1) + 'px ' + finalTy.toFixed(1) + 'px');
        ch.style.setProperty('--eng-room-scale', finalScale.toFixed(5));
      } else ch.style.transform = tr;
    }
  };

  DomBackend.prototype._getChunk = function (roomKey) {
    let ch = this.roomChunks.get(roomKey);
    if (!ch) {
      ch = document.createElement('div');
      ch.style.cssText = 'position:absolute;left:0;top:0;transform-origin:0 0;';
      this.cardsLayer.appendChild(ch);
      this.roomChunks.set(roomKey, ch);
      // свежий чанк сразу получит transform в _chunks (кэш не матчится — он _chunkTr не совпадает с его ''), а также will-change
      ch.style.willChange = this._chunkWillChange ? 'transform' : 'auto';
      if (this._chunkTr) ch.style.transform = this._chunkTr;
    }
    return ch;
  };

  // экранные оверлеи комнат: заливка (перекрывает фон) + сетка, клип по экранному прямоугольнику
  DomBackend.prototype._roomOverlays = function (camera) {
    const CFG = this.cfg;
    const k = camera.scale;
    // скрыть оверлеи комнат, которых больше нет
    this.roomOverlays.forEach((ov, r) => { if (!this.roomRects.has(r)) ov.style.display = 'none'; });
    this.roomRects.forEach((rect, r) => {
      let ov = this.roomOverlays.get(r);
      if (!ov) {
        ov = document.createElement('div');
        ov.style.cssText = 'position:absolute;left:0;top:0;overflow:hidden;transform-origin:0 0;';
        this._bgSet(ov, mix(rect.tone, 0.08), 'backgroundColor');   // опакная заливка — перекрывает фоновую сетку внутри
        this.roomOverlayLayer.appendChild(ov);
        this.roomOverlays.set(r, ov);
        ov._k = -1;
      }
      if (ov.style.display === 'none') ov.style.display = '';
      // РК · оверлей (заливка+сетка) гаснет вместе с рамкой
      const rov2 = rect.op === undefined ? 1 : rect.op;
      if (ov._op !== rov2) { ov.style.opacity = rov2.toFixed(3); ov._op = rov2; }
      const sx = (rect.x - camera.x) * k, sy = (rect.y - camera.y) * k;
      const sw = rect.w * k, sh = rect.h * k;
      if (ov._sx !== sx || ov._sy !== sy) { ov.style.transform = 'translate(' + sx.toFixed(1) + 'px,' + sy.toFixed(1) + 'px)'; ov._sx = sx; ov._sy = sy; }
      if (ov._sw !== sw) { ov.style.width = sw.toFixed(1) + 'px'; ov._sw = sw; }
      if (ov._sh !== sh) { ov.style.height = sh.toFixed(1) + 'px'; ov._sh = sh; }
      // сетка пересчитывается только при смене зума/темы; фаза — по мировому углу комнаты
      if (ov._k !== k || ov._ang !== rect.angle) {
        ov._k = k; ov._ang = rect.angle;
        // мелкий зум: гасим сетку, ставим сплошную заливку под «плотность сетки издалека» (цвет ≈ усреднённая сетка)
        if (k < CFG.roomGridMinK) {
          ov.style.backgroundImage = 'none';
          this._bgSet(ov, mix(rect.tone, 0.12), 'backgroundColor');
        } else if (rect.angle) {
          this._bgSet(ov, mix(rect.tone, 0.08), 'backgroundColor');
          const tiers = this._gridTiers(k, 16), imgs = [];
          for (const t of tiers) {
            const cell = t.proj, col = mix(rect.tone, (TMP_DESIGN ? 0.08 : 0.16) * t.alpha), lo = (cell - 1).toFixed(2);
            imgs.push('repeating-linear-gradient(45deg,transparent 0 ' + lo + 'px,' + col + ' ' + lo + 'px ' + cell.toFixed(2) + 'px)');
            imgs.push('repeating-linear-gradient(135deg,transparent 0 ' + lo + 'px,' + col + ' ' + lo + 'px ' + cell.toFixed(2) + 'px)');
          }
          ov.style.backgroundImage = imgs.join(','); ov.style.backgroundSize = 'auto'; ov.style.backgroundPosition = '0 0';
        } else {
          this._bgSet(ov, mix(rect.tone, 0.08), 'backgroundColor');
          const res = this._gridImage(k, 16, function (a) { return mix(rect.tone, 0.16 * a); }, rect.x, rect.y);
          ov.style.backgroundImage = res.image; ov.style.backgroundSize = res.size; ov.style.backgroundPosition = res.position;
        }
      }
    });
  };

  // множитель видимости уровня: тонкие плавно проявляются, крупные плавно растворяются (мм→см)
  // Широкие рампы: fade-in 6→50px, fade-out 700→1300px — переход растянут на много октав зума.
  DomBackend.prototype._tierAlpha = function (proj) {
    const up = Graph.math.clamp((proj - 6) / 44, 0, 1);
    const down = Graph.math.clamp((1300 - proj) / 600, 0, 1);
    return Math.min(up, down);
  };
  // уровни сетки: шаги baseUnit*5^n, чей экранный размер в видимой полосе
  DomBackend.prototype._gridTiers = function (k, baseUnit) {
    const out = [];
    for (let n = -2; n <= 9; n++) {
      const step = baseUnit * Math.pow(5, n), proj = step * k;
      if (proj < 3 || proj > 1400) continue;
      const a = this._tierAlpha(proj);
      if (a > 0.01) out.push({ step: step, proj: proj, alpha: a });
    }
    return out;
  };

  // ЕДИНЫЙ билдер чёткой экранной сетки (фон + ортогональные комнаты).
  // linear-gradient + background-size: линия всегда твёрдый 1px в начале тайла — без ряби/муара (repeating-gradient рябит).
  DomBackend.prototype._gridImage = function (k, baseUnit, colorFn, phaseX, phaseY) {
    const tiers = this._gridTiers(k, baseUnit);
    const imgs = [], sizes = [], poss = [];
    for (const t of tiers) {
      const cell = t.proj, col = colorFn(t.alpha);
      const sz = cell.toFixed(3) + 'px ' + cell.toFixed(3) + 'px';
      const offx = ((-phaseX * k) % cell + cell) % cell, offy = ((-phaseY * k) % cell + cell) % cell;
      const ps = offx.toFixed(3) + 'px ' + offy.toFixed(3) + 'px';
      imgs.push('linear-gradient(to right,' + col + ' 0 1px,transparent 1px)'); sizes.push(sz); poss.push(ps);
      imgs.push('linear-gradient(to bottom,' + col + ' 0 1px,transparent 1px)'); sizes.push(sz); poss.push(ps);
    }
    return { image: imgs.join(','), size: sizes.join(','), position: poss.join(',') };
  };

  // экранная сетка фона: несколько уровней с плавным кроссфейдом
  DomBackend.prototype._grid = function (camera) {
    const k = camera.scale; this._k = k;
    const ink = this._gridInk || '235,225,205';
    const gA = (this._gridA || 0.10) * (TMP_DESIGN ? 0.5 : 1);
    const res = this._gridImage(k, 8, function (a) { return 'rgba(' + ink + ',' + (gA * a).toFixed(3) + ')'; }, camera.x, camera.y);
    const g = this.gridEl.style;
    g.backgroundImage = res.image; g.backgroundSize = res.size; g.backgroundPosition = res.position;
  };

  // M3: фрустум-куллинг + пулы + LOD. Карточки сидят в чанках (по комнатам) в координатах KS (ресеттл-scale).
  DomBackend.prototype._bodies = function (u, d, cam) {
    const CFG = this.cfg;
    this._d = d;
    const meta = d.meta, k = cam.scale, cx = cam.x, cy = cam.y, vw = cam.vw, vh = cam.vh, M = CFG.frustumMargin;
    const L0 = CFG.lodPx[0], L1 = CFG.lodPx[1], L2 = CFG.lodPx[2];
    // Фазность зума: пока k меняется — чанки тянут (мыло легально и кратко).
    // Когда k стоит resettleFrames кадров подряд — РЕСЕТТЛ: KS := k, все видимые переложены на новом KS
    // одной волной через _placeCard (cache-miss по KS тригерит перевёрстку и перепозицию). Чанки scale=1.
    if (k !== this._lastK) { this._lastK = k; } // 2D₃: KS-фазность убрана — canvas-zoom через CSS transform как Figma
    const frame = (this._frameNo = (this._frameNo | 0) + 1);
    if (this._wantMount) this._wantMount.length = 0;
    if (this._wantLod) this._wantLod.length = 0;
    // M5 · регулятор плотности. budget адаптивно ползёт между budgetFloor и CFG.domBudget по
    // перцентилю p95 из телеметрии. Инвариант «наглядность важнее fps»: не режем ниже budgetFloor
    // (иначе граф перестаёт нести функцию осведомления, ради которой существует). Инерция:
    // Shrink 6%/кадр под нагрузкой (быстрое проседание), grow 2%/кадр в запасе (осторожный возврат).
    // Бюджет СТАТИЧЕСКИЙ. Адаптивное сжатие по времени кадра убрано: время кадра зависит от
    // множества факторов (физика на 30k тел доминирует), и скрытие карточек его не лечит —
    // регулятор резал DOM за чужие тормоза и прижимался к полу при 40 видимых нодах.
    this._budget = CFG.domBudget;
    // M3 sub-3 · PER-ROOM CULLING. Комната в мире — AABB (roomRects, мир-коорды, заполнены _rooms до _bodies).
    // Строим карту roomVis[roomIdx]=1/0 за O(R). В телесном цикле — если комната не видна, тело пропускаем
    // сразу, без отдельного фрустум-теста. На 30k телах в 10 комнатах с видимыми 3 — отбрасываем 70% железом.
    // roomIdx=-1 (корни без комнат) — всегда видимы (выйдут в обычный фрустум-тест ниже).
    const roomVis = this._roomVis || (this._roomVis = new Uint8Array(u.count));
    if (roomVis.length < u.count) this._roomVis = new Uint8Array(u.count);
    const rv = this._roomVis;
    rv.fill(0);
    const wLeft = cx - M / k, wTop = cy - M / k, wRight = cx + (vw + M) / k, wBot = cy + (vh + M) / k;
    this.roomRects.forEach((rect, r) => {
      if (rect.x + rect.w < wLeft || rect.x > wRight || rect.y + rect.h < wTop || rect.y > wBot) return;
      rv[r] = 1;
    });
    // Приоритет бюджета DOM на фокус: проход 1 материализует то, что рядом с центром экрана,
    // проход 2 добивает периферию до потолка. Радиус — экранный, в мир делится на зум.
    const fx = cx + vw / (2 * k), fy = cy + vh / (2 * k), fRw = CFG.focusRadiusPx / k, fR2 = fRw * fRw;
    const budget = this._budget | 0;
    let live = 0;
    // M5 · агрегат «×N»: талли скрытых тел по комнатам. Считаем ТОЛЬКО тела, которые КОМНАТА видима
    // И тело в кадре, но выпало по lodCullPx (мелко) или по budget — то есть «видеть бы, но не можем».
    // Мёртвых, комнат-вне-фрустума, тел-вне-фрустума НЕ таллим — их не должно быть видно вообще.
    const hidden = this._hiddenByRoom || (this._hiddenByRoom = new Map());
    hidden.clear();
    const tallyHidden = (i) => {
      const rr = u.roomIdx[i]; if (rr < 0) return;
      hidden.set(rr, (hidden.get(rr) | 0) + 1);
    };
    // НОДА С ФОКУСОМ ВВОДА В СОДЕРЖИМОМ (решение автора, контракт §7ж): её карточка ВСЕГДА в DOM — отсев по видимости,
    // размеру, бюджету и ступень 3 её не снимают (скрытый элемент браузер лишает фокуса молча). Ставится первой.
    if (this._focusBody >= 0 && (!(u.flags[this._focusBody] & 1) || u.get_fact_morph(this._focusBody) < CFG.beadViewUntil)) {
      this._focusBody = -1; if (this.engine && this.engine.director) this.engine.director.focusBody = -1;   // нода умерла — фокусной нет
    }
    const fb = this._focusBody;
    if (fb >= 0 && fb < u.count && (u.flags[fb] & 1) && u.cls[fb] !== CLS.ROOM && u.get_fact_morph(fb) >= CFG.beadViewUntil) {
      Graph.math.getWorldPos(u, fb, this._wp);
      const ws = Graph.math.getWorldScale(u, fb), w = u.get_fact_size_w(fb) * ws, h = u.get_fact_size_h(fb) * ws;
      if (this.beads.has(fb)) this._releaseBead(fb, frame);
      this._placeCard(fb, u, cam, (this._wp[0] - w / 2 - cx) * k, (this._wp[1] - h / 2 - cy) * k, w * k, h * k, k, frame, true);
      live++;
    }
    for (let i = 0; i < u.count; i++) {
      if (u.cls[i] === CLS.ROOM) continue;
      if (!(u.flags[i] & 1)) { this._releaseView(i, frame); continue; }   // мёртвое — в пул
      if (i === fb && this.cards.has(i) && this.cards.get(i)._frame === frame) continue;   // уже поставлена как фокусная
      const ri = u.roomIdx[i];
      if (ri >= 0 && !rv[ri]) { this._releaseView(i, frame); continue; }  // комната вне фрустума
      // 2D₁ · posX/posY в Local тела; мировая позиция — через rd-матрицу (едет с рисуемой рамкой).
      Graph.math.getWorldPos(u, i, this._wp);
      const wpx = this._wp[0], wpy = this._wp[1];
      const ws = Graph.math.getWorldScale(u, i);
      const dwx = wpx - fx, dwy = wpy - fy;
      if (dwx * dwx + dwy * dwy > fR2) continue;                    // не фокус — во втором проходе
      const w = u.get_fact_size_w(i) * ws, h = u.get_fact_size_h(i) * ws;
      const sx = (wpx - w / 2 - cx) * k, sy = (wpy - h / 2 - cy) * k, sw = w * k, sh = h * k;
      // УЗЕЛКИ НЕ КУЛЛИМ по размеру: они ВСЕГДА мельче lodCullPx (12×12 мировых),
      // но это их нормальный вид, а не «слишком далеко чтобы различить». Без этого исключения
      // все мёртвые активности просто не рисуются — на экране остаются голые линии.
      if (sw < CFG.lodCullPx && u.get_target_morph(i) > 0.5) { this._releaseView(i, frame); continue; }
      if (sx > vw + M || sy > vh + M || sx + sw < -M || sy + sh < -M) { this._releaseView(i, frame); continue; }
      if (live >= budget) { this._releaseView(i, frame); tallyHidden(i); continue; }
      if (u.get_fact_morph(i) < CFG.beadViewUntil) {                          // G2-D · вид узелка, не карточка
        if (sw < CFG.beadCullPx) { this._releaseView(i, frame); continue; }   // мелочь при отдалении — скрыт
        if (this.cards.has(i)) this._releaseCard(i, frame);
        this._placeBead(i, u, frame); live++;
      } else {
        if (this.beads.has(i)) this._releaseBead(i, frame);
        this._placeCard(i, u, cam, sx, sy, sw, sh, k, frame); live++;
      }
    }
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1) || u.cls[i] === CLS.ROOM) continue;
      const el0 = this.cards.get(i);
      if (el0 && el0._frame === frame) continue;                    // уже размещено в проходе 1
      const ri = u.roomIdx[i];
      if (ri >= 0 && !rv[ri]) { this._releaseView(i, frame); continue; }
      Graph.math.getWorldPos(u, i, this._wp);
      const ws = Graph.math.getWorldScale(u, i);
      const w = u.get_fact_size_w(i) * ws, h = u.get_fact_size_h(i) * ws;
      const sx = (this._wp[0] - w / 2 - cx) * k, sy = (this._wp[1] - h / 2 - cy) * k, sw = w * k, sh = h * k;
      if (sw < CFG.lodCullPx && u.get_target_morph(i) > 0.5) { this._releaseView(i, frame); continue; }   // узелки не куллим — см. выше
      if (sx > vw + M || sy > vh + M || sx + sw < -M || sy + sh < -M) { this._releaseView(i, frame); continue; }
      if (live >= budget) { this._releaseView(i, frame); tallyHidden(i); continue; }
      if (u.get_fact_morph(i) < CFG.beadViewUntil) {                          // G2-D · вид узелка
        if (sw < CFG.beadCullPx) { this._releaseView(i, frame); continue; }
        if (this.cards.has(i)) this._releaseCard(i, frame);
        this._placeBead(i, u, frame); live++;
      } else {
        if (this.beads.has(i)) this._releaseBead(i, frame);
        this._placeCard(i, u, cam, sx, sy, sw, sh, k, frame); live++;
      }
    }
    this._liveDom = live;
    this._aggregates(cam);
    this._mountPending(u);   // содержимое: монтирования кадра в пределах бюджета времени (контракт §7ж)
    this._maintainPool(frame);
    this._auditPool(frame);   // К-1 · прибор трупов — ПОСЛЕ всех размещений/освобождений кадра
  };

  // К-1 · ПРИБОР ТРУПОВ ПУЛА (нитка-3; закон прибора: стоит ДО починки, неснимаемый).
  // Инвариант: всякий ВИДИМЫЙ элемент в чанках (display!=='none') обязан быть
  // (а) владением живой записи cards (cards.get(el._body)===el) и (б) получившим
  // трансформ В ЭТОМ кадре (el._frame===frame). Нарушитель = труп в экранных
  // координатах. Чтение только inline-style и структуры — layout не трогаем.
  // Без аллокаций в чистом кадре: колбэк создаётся один раз, записи — только при трупах.
  DomBackend.prototype._auditShadow = function (t, f) {
    const c = t._owner, ok = !!c && c._shadow === t && this.cards.get(c._body) === c && c._frame === f;
    if (ok) return;
    this._auditHits++;
    const a = this._u.stats.poolAudit;
    if (a.sample.length < 12) a.sample.push({ frame: f, тень: true, body: c ? c._body | 0 : -1, owned: !!c && c._shadow === t, elFrame: c ? c._frame | 0 : -1, tr: t._tr });
  };
  DomBackend.prototype._auditPool = function (frame) {
    const audit = this._u.stats.poolAudit || (this._u.stats.poolAudit = {
      frames: 0, corpses: 0, corpseFrames: 0, lastFrame: -1, sample: [], _mute: -999 });
    audit.frames++;
    this._auditFrame = frame;
    this._auditHits = 0;
    const fn = this._auditFn || (this._auditFn = (ch) => {
      const f = this._auditFrame;
      for (let el = ch.firstElementChild; el; el = el.nextElementSibling) {
        if (el.style.display === 'none') continue;
        // ТЕНИ (09.10.2026): подслой теней и поднятая тень приоритетной — свой инвариант: видимая тень принадлежит живой
        // карточке, которая назвала её своей и получила трансформ в этом кадре
        if (el === ch._sh) { for (let t = el.firstElementChild; t; t = t.nextElementSibling) if (t.style.display !== 'none') this._auditShadow(t, f); continue; }
        if (el._isShadow) { this._auditShadow(el, f); continue; }
        const own = this.cards.get(el._body) === el || this.beads.get(el._body) === el;   // G2-D · два законных владения
        if (!own || el._frame !== f) {
          this._auditHits++;
          const a = this._u.stats.poolAudit;
          if (a.sample.length < 12) a.sample.push({
            frame: f, body: el._body | 0, owned: own, elFrame: el._frame | 0,
            alive: this._u ? !!(this._u.flags[el._body] & 1) : null, tr: el._tr });
        }
      }
    });
    this.roomChunks.forEach(fn);
    if (this._auditHits) {
      audit.corpses += this._auditHits; audit.corpseFrames++; audit.lastFrame = frame;
      if (frame - audit._mute > 60) { audit._mute = frame; console.warn('[Graph К-1] ТРУПЫ ПУЛА: ' + this._auditHits + ' видимых слотов без тела, кадр ' + frame); }
    }
  };

  // ============ ДИАГНОСТИЧЕСКИЙ ОВЕРЛЕЙ ЭКРАННЫХ КООРДИНАТ (запрос автора) ============
  // Слой СТАТИЧЕН: inset:0, ни transform, ни scale, ни pan — он не участвует в графе и ничего
  // не наследует от мира. Каждая рамка позиционируется АБСОЛЮТНЫМИ экранными пикселями, которые
  // посчитал движок ТЕМИ ЖЕ выражениями, что фрустум-куллинг в _bodies:
  //     мировая позиция (math.getWorldPos) → визуальный масштаб (rscale) → (wp − size/2 − cam)·k
  // Ни одного собственного преобразования здесь нет — если рамка встала не на ноду, врёт движок,
  // а не оверлей. Это и есть смысл прибора.
  //
  // Классификация — по РЕАЛЬНОМУ вьюпорту (0..vw × 0..vh), БЕЗ frustumMargin: глаз считает то,
  // что на экране, а не то, что движок держит в запасе за краем.
  //   красная rgb(255,0,0) — нода целиком в поле зрения
  //   зелёная rgb(0,255,0) — видна частично (хоть один пиксель внутри)
  // Номер в рамке — СКВОЗНОЙ 1,2,3… в порядке обхода тел (тот же порядок, что у движка).
  //
  // РАМКА РИСУЕТСЯ ТОЛЬКО ДЛЯ ТОГО, ЧТО ДВИЖОК РЕАЛЬНО МАТЕРИАЛИЗОВАЛ в этом кадре
  // (cards/beads с _frame === текущий). Геометрический счёт «в кадре по координатам, но скрыто
  // куллом» (lodCullPx / beadCullPx / domBudget) идёт ОТДЕЛЬНОЙ строкой статистики (in view · geom) —
  // числом, а не шестнадцатью тысячами дивов: на +30k было 15871 рамка при live dom = 0,
  // то есть прибор становился крупнейшим потребителем DOM и ломал инвариант, который мерит.
  // Сверх этого — ЖЁСТКИЙ потолок diagCap с агрегатом «+N» в духе M5: прибор обязан
  // выживать на той нагрузке, ради которой существует.
  // ТОТ ЖЕ ПРОХОД — «В КАДРЕ ПО ГЕОМЕТРИИ» для хозяина (Д-22, 12.10.2026): при _ivOn пишет бит на тело (ноды и узелки, без
  // комнат; без отсева по мелкости — как engine.isOnScreen) и флаг _ivDirty, если набор или поколение сменились.
  // ЭКОНОМИЯ (12.10.2026): проход нужен только HUD и событию — без них его нет (раньше шёл каждый кадр и в продакшене).
  DomBackend.prototype._ivBufs = function (n) {
    let B = this._iv;
    if (!B || B.now.length < n) {
      const cap = Math.max(n, B ? B.now.length * 2 : 256), nb = { now: new Uint8Array(cap), gen: new Int32Array(cap), em: new Uint8Array(cap), emGen: new Int32Array(cap) };
      if (B) { nb.now.set(B.now); nb.gen.set(B.gen); nb.em.set(B.em); nb.emGen.set(B.emGen); }
      B = this._iv = nb;
    }
    return B;
  };
  DomBackend.prototype._diagScreenRects = function (u, cam) {
    const CFG = this.cfg;
    const IV = this._ivOn ? this._ivBufs(u.count) : null;
    if (!this.debug && !IV) return;
    const k = cam.scale, cx = cam.x, cy = cam.y, vw = cam.vw, vh = cam.vh;
    const on = this._diagOn, wp = this._dwp, M = Graph.math;
    const frame = this._frameNo | 0, CAP = CFG.diagCap | 0;
    let full = 0, part = 0, geom = 0, used = 0, over = 0, ivD = false;
    if (IV) for (let i = u.count; i < IV.now.length && IV.now[i]; i++) { IV.now[i] = 0; ivD = true; }   // мир сжался (clear)
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1) || u.cls[i] === CLS.ROOM) { if (IV && IV.now[i]) { IV.now[i] = 0; ivD = true; } continue; }
      Graph.math.getWorldPos(u, i, wp);
      // П-3: размер как нарисован (узелок — со сжатием): рамки диагностики и «в кадре» для хозяина — те же, что у isOnScreen
      const dsz = this._dsz || (this._dsz = new Float64Array(2));
      M.drawnBodyWorldSize(u, i, k, dsz);
      const w = dsz[0], h = dsz[1];
      const sx = (wp[0] - w / 2 - cx) * k, sy = (wp[1] - h / 2 - cy) * k, sw = w * k, sh = h * k;
      const out = sx >= vw || sy >= vh || sx + sw <= 0 || sy + sh <= 0 || !(sw > 0 && sh > 0);
      if (IV) { const v = out ? 0 : 1, g = u.gen[i] | 0; if (IV.now[i] !== v || (v && IV.gen[i] !== g)) { IV.now[i] = v; IV.gen[i] = g; ivD = true; } }
      if (out) continue;       // вне экрана — не наша нода
      geom++;
      // ОТОБРАЖАЕМАЯ нода = движок поставил её вид в ЭТОМ кадре (не остаток в пуле)
      const c = this.cards.get(i), b = c ? null : this.beads.get(i);
      const shown = (c && c._frame === frame) || (b && b._frame === frame);
      if (!shown) continue;
      const whole = sx >= 0 && sy >= 0 && sx + sw <= vw && sy + sh <= vh;
      if (whole) full++; else part++;
      if (!on) continue;
      if (used >= CAP) { over++; continue; }
      this._diagRect(used++, sx, sy, sw, sh, whole, full + part);
    }
    if (ivD) this._ivDirty = true;
    this._diagCnt.full = full; this._diagCnt.part = part; this._diagCnt.geom = geom;
    if (on) { this._diagRelease(used); this._diagOverflow(over, vw, vh); }
    this._diagUsed = used;
  };

  DomBackend.prototype._diagRect = function (n, sx, sy, sw, sh, whole, num) {
    const pool = this._diagPool;
    let el = pool[n];
    if (!el) {
      el = document.createElement('div');
      el.style.cssText = 'position:absolute;left:0;top:0;box-sizing:border-box;pointer-events:none;';
      const t = document.createElement('span');
      // читаемость числа без запрещённых эффектов (греп-этаж): плотная подложка вместо тени
      t.style.cssText = 'position:absolute;left:0;top:0;font:9px/1 var(--eng-font-mono, ui-monospace, monospace);' +
        'background:#000;padding:1px 2px;white-space:nowrap;';
      el.appendChild(t);
      el._t = t; el._css = ''; el._n = -1; el._col = '';
      pool[n] = el; this.diagLayer.appendChild(el);
    }
    if (el._hidden) { el.style.display = ''; el._hidden = false; }
    // ЧИСТАЯ запись: только абсолютные экранные px, посчитанные движком. Кэш отсекает повторы.
    const css = sx.toFixed(1) + ',' + sy.toFixed(1) + ',' + Math.max(1, sw).toFixed(1) + ',' + Math.max(1, sh).toFixed(1);
    if (el._css !== css) {
      el.style.left = sx.toFixed(1) + 'px'; el.style.top = sy.toFixed(1) + 'px';
      el.style.width = Math.max(1, sw).toFixed(1) + 'px'; el.style.height = Math.max(1, sh).toFixed(1) + 'px';
      el._css = css;
    }
    const col = whole ? 'rgb(255,0,0)' : 'rgb(0,255,0)';
    const bord = '1px solid ' + col;
    if (el._col !== bord) { el.style.border = bord; el._t.style.color = col; el._col = bord; }
    if (el._n !== num) { el._t.textContent = String(num); el._n = num; }
  };

  // потолок diagCap пробит — агрегат «+N рамок не показано» в углу (дух M5: overload → агрегат, не фриз)
  DomBackend.prototype._diagOverflow = function (over, vw, vh) {
    const CFG = this.cfg;
    let el = this._diagOverEl;
    if (!over) { if (el && !el._hidden) { el.style.display = 'none'; el._hidden = true; } return; }
    if (!el) {
      el = this._diagOverEl = document.createElement('div');
      el.style.cssText = 'position:absolute;right:8px;bottom:8px;font:11px/1.4 var(--eng-font-mono, ui-monospace, monospace);' +
        'color:rgb(255,0,0);background:rgba(0,0,0,.72);border:1px solid rgb(255,0,0);border-radius:4px;padding:2px 6px;';
      this.diagLayer.appendChild(el);
    }
    if (el._hidden) { el.style.display = ''; el._hidden = false; }
    const s = '+' + over + ' рамок сверх diagCap ' + (CFG.diagCap | 0);
    if (el._s !== s) { el.textContent = s; el._s = s; }
    void vw; void vh;
  };

  // отпустить хвост пула: скрываем (не удаляем) — churn/зум гоняют число рамок туда-сюда каждый кадр
  DomBackend.prototype._diagRelease = function (from) {
    const pool = this._diagPool;
    for (let i = from; i < pool.length; i++) {
      const el = pool[i];
      if (el && !el._hidden) { el.style.display = 'none'; el._hidden = true; }
    }
  };

  // M5 · «hotel»-глиф на комнату: плашка «×N» в правом верхнем углу комнаты, если тела
  // попали в кадр, но не материализированы (lodCullPx или budget). Перегрузка → агрегат,
  // не фриз; пусть пользователь видит, что там «ещё что-то есть».
  DomBackend.prototype._aggregates = function (cam) {
    const layer = this._aggLayer || (this._aggLayer = (function (self) {
      const l = document.createElement('div');
      l.style.cssText = 'position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:4;';
      self.host.appendChild(l);
      return l;
    })(this));
    const aggs = this._aggEls || (this._aggEls = new Map());
    const hidden = this._hiddenByRoom;
    const k = cam.scale, cx = cam.x, cy = cam.y;
    // скрыть отсутствующие
    aggs.forEach((el, r) => { if (!hidden || !hidden.has(r)) el.style.display = 'none'; });
    if (!hidden) return;
    hidden.forEach((n, r) => {
      const rect = this.roomRects.get(r);
      if (!rect || n <= 0) { const el = aggs.get(r); if (el) el.style.display = 'none'; return; }
      let el = aggs.get(r);
      if (!el) {
        el = document.createElement('div');
        el.style.cssText = 'position:absolute;left:0;top:0;padding:3px 8px;border-radius:9px;background:rgba(20,17,11,0.82);border:1px solid rgba(230,167,99,0.35);color:#e6a763;font:11px var(--eng-font-mono, ui-monospace, monospace);white-space:nowrap;transform-origin:100% 100%;';
        layer.appendChild(el); aggs.set(r, el);
      }
      if (el.style.display === 'none') el.style.display = '';
      const text = '×' + n + ' скрыто во избежание перегрузки DOM';
      if (el._text !== text) { el.textContent = text; el._text = text; }
      // анкор: правый-верхний угол комнаты — СНАРУЖИ (выше тайтла комнаты, так не оверлапает подпись и карточки).
      // transform-origin: 100% 100% — масштаб «к нижнему правому», плашка висит на углу комнаты вне её.
      const sx = (rect.x + rect.w - cx) * k, sy = (rect.y - cy) * k - 22;
      const s = Math.min(1, k * 1.6);
      const tr = 'translate(' + sx.toFixed(1) + 'px,' + sy.toFixed(1) + 'px) translate(-100%,0) scale(' + s.toFixed(3) + ')';
      if (el._tr !== tr) { el.style.transform = tr; el._tr = tr; }
    });
  };

  // раскладка одной карточки (LOD, размер, transform, opacity, бусины) — общая для обоих проходов бюджета
  // Карточка живёт внутри чанка комнаты, в локальных координатах (posX*KS, posY*KS). Своего transform: scale НЕТ —
  // рубер-scale во время жеста даёт чанк в _chunks. Кэш (_lw/_lh/_tr/_lo) отсекает лишние style-записи,
  // когда тело осело (снап в Фазе A гарантирует точное совпадение posX кадр-в-кадр).
  // M5 · LOD-гистерезис: пороги двигаем на ±lodHysteresis относительно текущей ступени, чтобы
  // на границе (тело покачивается вокруг lodPx[i]) карточка не мерцала между ступенями каждый кадр.
  // ВРЕМЕННО-ОТЛАДКА-МИРОВЫЕ-КООРДИНАТЫ · буфер покадрового пересчёта мировых координат карточки.
  const _dbgW2 = [0, 0];
  const _dbgL2 = [0, 0];   // ВРЕМЕННО-ОТЛАДКА-УКЛАДОЧНЫЕ

  // ── РЕЖИМ РИСОВАНИЯ СТРЕЛОК (draw-links.js) ──
  // вид запрещённых: множитель прозрачности тела (shadow — тени); правило — у режима, пишется там же, где прозрачность
  // Д-34: второе правило — цели перетаскивания (_dimDrop); оба включены — множители перемножаются
  DomBackend.prototype._dimK = function (i, shadow) { const D = this._dim, Q = this._dimDrop; return (D ? D.dimK(i, shadow) : 1) * (Q ? Q.dimK(i, shadow) : 1); };
  // мышь в содержимое нод не идёт (все слоты); снятие — слотам их режим по LOD. Один проход по карточкам на переключение.
  DomBackend.prototype.setSlotsBlocked = function (on) {
    on = !!on; if (this._slotsOff === on) return; this._slotsOff = on;
    for (const el of this.cards.values()) { const s = el._slot; if (!s) continue; const pe = !on && el._lod === 0 ? 'auto' : 'none'; if (s.style.pointerEvents !== pe) s.style.pointerEvents = pe; }
  };
  // Д-39 · ПОЛОСА ПРОГРЕССА В ШАПКЕ. Элемент — первым перед шапкой ([data-hdr]) в рамке: под текстом шапки, над фоном
  // карточки (у GUI — над слоями плашки). Карточка обрезает его своими скруглениями. Ширина — transform: scaleX от левого
  // края, перевёрстки шапки нет. Зовётся на пересборке рамки и при смене progV — не на кадр. Шапки нет на ступени (плашка,
  // голый прямоугольник, без рамки) — полосы нет, значение остаётся в мете (узелок развернулся — полоса вернулась).
  // Цвет по умолчанию — от фона ноды: светлее в тёмной теме, темнее в светлой (--eng-prog-dl ставит тема — смена темы
  // пересчитывает цвет без JS); фон без цвета (градиент GUI) — запасной --eng-prog-fb.
  DomBackend.prototype._progSync = function (el, m, rebuilt) {
    // Д-39б. rebuilt — рамку только что пересобрали (шапку искать заново: el._hdr); иначе — смена доли/цвета, шапка из кеша.
    // Элемент полосы создаётся при первом не-null progress и дальше не удаляется: нет шапки / null — display:none.
    // Пересборка рамки (innerHTML) отцепляет его — вставляется обратно тот же элемент.
    el._progV = (m && m.progV) | 0;
    const p = m ? m.progress : null;
    let bar = el._prog;
    if (rebuilt) el._hdr = el._chrome.querySelector('[data-hdr]');   // шапку — на каждой пересборке рамки, и без прогресса
    if (p == null && !bar) return;   // прогресса не было — элемента нет и не будет
    const hdr = el._hdr;
    const show = p != null && !!hdr && hdr.parentNode;
    if (!bar && !show) return;   // шапки на этой ступени нет — элемент создадим, когда появится
    if (!bar) {
      bar = el._prog = document.createElement('div');
      bar.style.cssText = 'position:absolute;left:0;top:0;width:100%;height:' + (this.cfg.nodeHeaderPx || 16) + 'px;transform-origin:0 0;pointer-events:none;';
      bar._sc = -1; bar._bg = ''; bar._on = true;
    }
    // Д-39в: на ступени «заголовок» (1) у ноды с прогрессом — только заливка: содержимое шапки скрыто (visibility, место
    // шапки то же, перевёрстки нет). Решается здесь — при пересборке рамки и на переходе «есть / нет прогресса»; смена доли
    // флаг не меняет — записи нет.
    const hideTxt = show && el._lod === 1;
    if (hdr && hdr._pHide !== hideTxt) { hdr.style.visibility = hideTxt ? 'hidden' : ''; hdr._pHide = hideTxt; }
    if (!show) { if (bar._on) { bar.style.display = 'none'; bar._on = false; } return; }
    if (bar.nextSibling !== hdr) hdr.parentNode.insertBefore(bar, hdr);
    if (!bar._on) { bar.style.display = ''; bar._on = true; }
    if (bar._sc !== p) { bar.style.transform = 'scaleX(' + p + ')'; bar._sc = p; }
    const base = el._bgBase;
    const col = (m && m.progressColor) || (base && REL_COLOR ? 'oklch(from ' + base + ' calc(l + var(--eng-prog-dl)) c h)' : 'var(--eng-prog-fb)');
    if (bar._bg !== col) { bar.style.background = col; bar._bg = col; }
  };
  // браузер умеет относительный цвет (oklch(from …)) — иначе цвет по умолчанию — запасной --eng-prog-fb темы
  const REL_COLOR = typeof CSS !== 'undefined' && CSS.supports && CSS.supports('color', 'oklch(from red l c h)');
  // цвет обводки: фон ноды, осветлённый в тёмной теме (светлота × 2) / затемнённый в светлой (темнота × 2)
  DomBackend.prototype._ringColor = function (base, i) {
    if (!base) return this.theme === 'light' ? '#000' : '#fff';
    return this.theme === 'light' ? 'oklch(from ' + base + ' calc(1 - (1 - l) * 2) c h)' : 'oklch(from ' + base + ' calc(l * 2) c h)';
  };
  DomBackend.prototype._placeCard = function (i, u, cam, sx, sy, sw, sh, k, frame, keepAlive) {
    const CFG = this.cfg;
    const d = this._d, m = d.meta[i], c = u.cls[i];
    const L0 = CFG.lodPx[0], L1 = CFG.lodPx[1], L2 = CFG.lodPx[2], H = CFG.lodHysteresis;
    let el = this.cards.get(i);
    const prevLod = el ? el._lod : -1;
    // гистерезис: если карточка уже была на ступени, порог перехода СДВИНУТ так, чтобы «уходить»
    // из ступени труднее, чем «входить». Например prevLod=0: чтобы уйти в 1 нужен sw < L0·(1-H).
    const l0 = prevLod === 0 ? L0 * (1 - H) : L0 * (1 + H);
    const l1 = prevLod === 1 ? L1 * (1 - H) : L1 * (1 + H);
    const l2 = prevLod === 2 ? L2 * (1 - H) : L2 * (1 + H);
    let lod = sw >= l0 ? 0 : sw >= l1 ? 1 : sw >= l2 ? 2 : 3;
    if (keepAlive && lod > 2) lod = 2;   // фокусная: ступени 3 нет — слот не скрывается, контрол не снимается
    if (!el) el = this._acquireCard(i, c, m, u);
    el._frame = frame;
    if (el._progV !== ((m && m.progV) | 0) && el._lod === lod && el._lookV === ((m && m.lookV) | 0)) this._progSync(el, m, false);   // Д-39: только доля/цвет
    if (el._lod !== lod || el._lookV !== ((m && m.lookV) | 0)) {
      const lod0 = el._lod, fl0 = !!el._frameless;
      this._setLod(el, lod, c, m, 1); el._lod = lod; el._lookV = (m && m.lookV) | 0;
      this._progSync(el, m, true);   // Д-39: рамку пересобрали — полоса прогресса заново под шапку
      // НОДА БЕЗ РАМКИ: смена LOD (гистерезис — общий, в выборе ступени) или рамку только что сняли → событие хозяину
      if (el._frameless && (lod0 !== lod || !fl0) && this.engine) this.engine._emitFrameless('onFramelessLod', i, lod, { contentLod: 2 - lod });
    }   // lookV — вид сменён на лету (setNodeLook)
    if (this.provider || (this._mounted && this._mounted.size)) this._contentFrame(i, el, lod, u);
    // 3.2 · КАРТОЧКА ПИШЕТСЯ В ЛОГИЧЕСКИХ ЕДИНИЦАХ. Масштаб вложенности несёт scale() чанка (3.1),
    // поэтому здесь ни одного множителя: width = 150px, кегль 11.5px, линия 1px — как задумано
    // классом. Ручное умножение каждого визуального свойства (моя ошибка 1.5) убито: оно давало
    // толщину обводки 32px при зуме 28 (пол Math.max(1, …) съедал компенсацию), устаревало при
    // зумировании внутри одной ступени детализации и не масштабировалось на контент нод.
    //
    // СТЫК ДВУХ МИРОВ — ОДНО ДЕЛЕНИЕ. Симуляция и раскладка живут в ОДНОМ плоском пространстве
    // (масштаб впечён в коробки и координаты — это требование стабилизации, смесь метрик её
    // трижды убивала). Рендер получает масштаб обратно как трансформ, значит координату надо
    // перевести из плоской в локальную координату комнаты: делением на масштаб тела.
    // Экранный результат тождественен прежнему: (плоская/rs) × (зум×rs) = плоская × зум.
    const rsc = u.rscale[i] > 0 ? u.rscale[i] : 1;
    const lw = u.get_fact_size_w(i), lh = u.get_fact_size_h(i);
    const lx = u.get_fact_pos_x(i) / rsc - lw / 2, ly = u.get_fact_pos_y(i) / rsc - lh / 2;
    if (el._lw !== lw || el._lh !== lh) { el.style.width = lw.toFixed(1) + 'px'; el.style.height = lh.toFixed(1) + 'px'; el._lw = lw; el._lh = lh; }
    this._slotSize(el, i, u);
    el._gx = lx; el._gy = ly;   // Д-41: геометрия для поворота вне кадра (_fxRot)
    const tr = this._cardTr(el);   // scale — в чанке; поворот (Д-41) — только пока el._rot ≠ 0
    if (el._tr !== tr) { el.style.transform = tr; el._tr = tr; }
    if (el._guiBack || (el._guiStack && el._lod === 0)) this._guiParallax(el, cam, sx, sy, sw, sh, lw);
    if (CFG.nodeShadow !== false && !el._frameless) this._shadowFor(el, lod, lw, lh, lx, ly, sw);
    else if (el._shadow) this._shadowRelease(el);   // без рамки — без тени
    const pin = u.get_pin_weight(i);
    // ВРЕМЕННО-ОТЛАДКА-МИРОВЫЕ-КООРДИНАТЫ · каждый кадр, без кэша по телу.
    // Выпиливается грепом по маркеру ВРЕМЕННО-ОТЛАДКА-МИРОВЫЕ-КООРДИНАТЫ.
    if (el._dbgw === undefined) el._dbgw = el._chrome.querySelector('[data-dbgw]') || null;
    if (el._dbgw) {
      Graph.math.getWorldPos(u, i, _dbgW2);
      const sTxt = _dbgW2[0].toFixed(1) + ' ' + _dbgW2[1].toFixed(1);
      if (el._dbgwTxt !== sTxt) { el._dbgw.textContent = sTxt; el._dbgwTxt = sTxt; }
    }
    // вторая строка: АБСОЛЮТНАЯ МИРОВАЯ ЦЕЛЬ — одним вызовом. Ручной обход цепочки до верхнего
    // предка и добор его якоря убраны: это делает сама localTargetToWorld.
    if (el._dbgt === undefined) el._dbgt = el._chrome.querySelector('[data-dbgt]') || null;
    if (el._dbgt) {
      Graph.math.localTargetToWorld(u, i, _dbgW2);
      const tTxt = _dbgW2[0].toFixed(1) + ' ' + _dbgW2[1].toFixed(1);
      if (el._dbgtTxt !== tTxt) { el._dbgt.textContent = tTxt; el._dbgtTxt = tTxt; }
    }
    // ВРЕМЕННО-ОТЛАДКА-УКЛАДОЧНЫЕ · третья строка (мировая укладочная + напряжение) и тултип на любом LOD
    // (узелок — точка без строк, ему — только тултип). Раз в 10 кадров. Прибор: читает укладочные под своим
    // открытием скоупа чтения, как стенды. Выпиливается грепом по маркеру ВРЕМЕННО-ОТЛАДКА-УКЛАДОЧНЫЕ.
    // Тултип (title) — только при cfg.debugNodeTooltip (по умолчанию выкл): в продакшне подсказки делает фронт своими стилями.
    if (Graph.Relax && ((frame % 10) === 0 || el._dbgl === undefined)) {
      if (el._dbgl === undefined) el._dbgl = el._chrome.querySelector('[data-dbgl]') || null;
      const S = u.scope; S.layoutRead++;
      let own = 0;
      try { Graph.math.localLayoutToWorld(u, i, _dbgL2); own = Graph.Relax.ownTension ? Graph.Relax.ownTension(u, i) : 0; } finally { S.layoutRead--; }
      Graph.math.localTargetToWorld(u, i, _dbgW2);
      const tn = Math.hypot(_dbgW2[0] - _dbgL2[0], _dbgW2[1] - _dbgL2[1]);
      const lTxt = _dbgL2[0].toFixed(1) + ' ' + _dbgL2[1].toFixed(1) + ' · напр ' + own.toFixed(1) + ' (абс ' + tn.toFixed(0) + ')';
      if (el._dbgl && el._dbglTxt !== lTxt) { el._dbgl.textContent = lTxt; el._dbglTxt = lTxt; }
      const tip = '#' + i + ' · цель ' + _dbgW2[0].toFixed(1) + ' ' + _dbgW2[1].toFixed(1) + '\nукладка ' + _dbgL2[0].toFixed(1) + ' ' + _dbgL2[1].toFixed(1) +
                  '\nнапряжение своё ' + own.toFixed(2) + ' px · абсолютное ' + tn.toFixed(2) + ' px' + (pin ? '\nпин ' + pin : '') + (u.get_target_morph(i) < 0.5 ? '\nузелок' : '');
      if (CFG.debugNodeTooltip === true) { if (el._tip !== tip) { el.title = tip; el._tip = tip; } }
      else if (el._tip) { el.removeAttribute('title'); el._tip = ''; }
    }
    if (el._pin !== pin) {
      el._pin = pin;
      const btn = el._chrome.querySelector('[data-pin]');
      if (btn) {
        btn.textContent = pin ? '●' : '○';
        btn.style.background = pin ? 'var(--eng-bead)' : 'transparent';
        btn.style.color = pin ? '#111' : 'var(--eng-textdim)';
      }
    }
    const o = u.get_fact_opacity(i) * (this._dim || this._dimDrop ? this._dimK(i, false) : 1);   // режим рисования: запрещённые бледнее
    if (el._lo !== o) { el.style.opacity = o.toFixed(3); el._lo = o; }
    // M4 морф: 0=узелок (круг), 1=нода (родной rad класса). Активно только на birth/death (~250мс),
    // снап в relax уронит на цель, _lm-кэш отсечёт повторы. На LOD3 не морфим (голая плашка).
    // Морфим НА ЛЮБОМ LOD: узелок всегда падает в LOD3, а именно ему скругление и нужно
    // (круг = агент, квадрат = тул). Гейт `_lod <= 2` делал все узелки квадратиками.
    // 2F §4.6 · кешируем ИТОГОВЫЙ радиус строкой, а не только morph. Радиус зависит ещё и от
    // _lw/_lh (меняются при смене LOD/размера): кеш только по morph оставлял бы старый радиус
    // при постоянном morph. Сравнение по строке → ни одной дублирующей записи в стиль.
    const mo = u.get_fact_morph(i);
    if (el._normRad !== undefined) {
      const t = mo < 0 ? 0 : (mo > 1 ? 1 : mo);
      const halfMin = Math.min(el._lw, el._lh) * 0.5;
      const r1 = (halfMin + (el._normRad - halfMin) * t).toFixed(1) + 'px';
      // КОРНЕВАЯ АКТИВНОСТЬ КОМНАТЫ: левые углы НЕ скругляются даже у агентной (правило автора)
      // — она обязана слипаться с гранью комнаты. Раньше этот лерп затирал заданную в _paintCard
      // форму «0 rad rad 0» одним значением на все четыре угла.
      const rr = el._isRoot ? (this._rootRA + r1 + ' ' + r1 + this._rootRB) : r1;   // 'h': правые углы, 'v': нижние
      if (el._lrr !== rr) { el.style.borderRadius = rr; el._lrr = rr; }
      el._radFrac = parseFloat(r1) / Math.max(1e-6, Math.min(el._lw, el._lh));   // доля меньшей стороны — для концов линий оверлея
    } else el._radFrac = 0;
  };

  // к2 (вердикт two_matrices §4.3) · rd-МАТРИЦА УДАЛЕНА. После к1 она стала тождественно
  // равна матрице ядра (рамка ушла из трансляции целиком), а после 1.5 обе стали чистой
  // трансляцией. Сведение оказалось не «одна функция с параметром-источником», а просто
  // ОДНОЙ функцией: параметр оказался ненужен. Рендер зовёт math.getRoomMatrix /
  // math.getWorldPos напрямую; демпфер применяется ТОЛЬКО к рисуемым граням обводки.

  // Пасс A · демпфер рисуемых граней ВСЕХ живых комнат (не только видимых) ДО основного прохода:
  // грани РОДИТЕЛЬСКОЙ цепи обязаны быть свежими независимо от порядка итерации и видимости
  // (скрытая рамка при видимом содержимом — легально). После к2 это ЕДИНСТВЕННОЕ, что осталось
  // от rd: сглаживание линии обводки, не система координат.
  DomBackend.prototype._roomsRd = function (u) {
    const CFG = this.cfg;
    const om = CFG.springOmega, sdt = CFG.dt;
    // свип мёртвых/переиспользованных слотов (gen-гард) — ВМЕСТО прежнего roomFrames.clear()
    // каждый кадр: clear обнулял состояние пружины каждый кадр — сглаживатель D был ПЛАЦЕБО
    // (rd инициализировался фактом заново → рисовался сырой факт; найдено замером jerk 60px).
    this.roomFrames.forEach((rf0, r0) => {
      if (!(u.flags[r0] & 1) || u.cls[r0] !== CLS.ROOM || rf0.gen !== (u.gen[r0] | 0)) this.roomFrames.delete(r0);
    });
    for (let r = 0; r < u.count; r++) {
      if (!(u.flags[r] & 1) || u.cls[r] !== CLS.ROOM) continue;
      const fx = u.get_fact_frame_lx(r), fy = u.get_fact_frame_ly(r);
      const fr2 = fx + u.get_fact_frame_w(r), fb2 = fy + u.get_fact_frame_h(r);
      const gx = u.get_target_frame_lx(r), gy = u.get_target_frame_ly(r);
      const gr2 = gx + u.get_target_size_w(r), gb2 = gy + u.get_target_size_h(r);
      // цель D-грани = max-наружу(факт, прогноз) — вердикт D_form
      const tl = gx < fx ? gx : fx, tt = gy < fy ? gy : fy;
      const tr3 = gr2 > fr2 ? gr2 : fr2, tb3 = gb2 > fb2 ? gb2 : fb2;
      let rf = this.roomFrames.get(r);
      if (!rf) { rf = { gen: u.gen[r] | 0, x: 0, y: 0, w: 0, h: 0, dx: 0, dy: 0, dw: 0, dh: 0, floor: 0 }; this.roomFrames.set(r, rf); }
      // ДОЛГ Э13 ЗАКРЫТ · ТРЕТИЙ НАБОР ЧИСЕЛ У КОМНАТЫ УДАЛЁН (требование автора: только цель и факт).
      //
      // Здесь стояла пружина на четырёх гранях рамки: восемь чисел состояния (dlx/dly/drx/dby +
      // скорости vl/vt/vr/vb), которые доезжали до фактических граней со сглаживанием. Это и был
      // третий набор — не цель и не факт, а собственная динамика рамки.
      //
      // Почему его можно удалить только теперь. Демпфер ставился против симптома «рамка дёргается
      // при рождении», и симптом был реален: в ту эпоху рамка участвовала в трансформации координат,
      // поэтому её ступенька телепортировала ВСЁ содержимое комнаты. К 1.6 обе причины мертвы —
      // рамка ушла из трансляции (rd-матрица стала тождественна матрице ядра), а сама рамка
      // считается по ЦЕЛЯМ содержимого, которые между перекладками стоят неподвижно.
      //
      // Что остаётся: грани рисуются прямо по факту. Гладкость НАСЛЕДУЕТСЯ от тел — они движутся
      // пружиной с плавным разгоном, а максимум непрерывных траекторий непрерывен (смена
      // тела-держателя даёт излом скорости, но не скачок позиции). Своей динамики рамке не нужно.
      let dl = fx, dt2 = fy, dr = fr2, db = fb2, floored = 0;
      void om; void sdt; void tl; void tt; void tr3; void tb3;
      if (fx < dl) { dl = fx; floored++; }
      if (fy < dt2) { dt2 = fy; floored++; }
      if (fr2 > dr) { dr = fr2; floored++; }
      if (fb2 > db) { db = fb2; floored++; }
      rf.floor = floored;
      if (floored) this._edgeFloor = (this._edgeFloor || 0) + floored;
      // поля-остатки удалённого демпфера не пишутся и не читаются: рисуемая рамка берёт тот же
      // доезжающий факт, что и всё остальное (см. пасс отрисовки)
    }
  };

  // G2-D · лёгкий рендер узелка: div (тело, opacity) > glow-спрайт (opacity=glow) + точка.
  // Двухуровневая прозрачность вложенностью: итог ореола = opacity × glow — ореол
  // физически не может быть ярче узелка. Живёт в чанке комнаты (Local-координаты,
  // зум через transform чанка), pointer-events:none — никакого карточного веса.
  DomBackend.prototype._placeBead = function (i, u, frame) {
    const CFG = this.cfg;
    let el = this.beads.get(i);
    if (!el) el = this._acquireBead(i, u);
    el._frame = frame;
    const rscB = u.rscale[i] > 0 ? u.rscale[i] : 1;   // 3.2 · тот же закон, что для карточки
    // ПОТОЛОК ЭКРАННОГО РАЗМЕРА УЗЕЛКА (beadMaxPx) — ПЛАВНАЯ ВЕЛИЧИНА, А НЕ БУЛЕАН (идея автора).
    // Узелок — служебная графика: бусина в пол-экрана смысла не несёт, а внимание отбирает.
    // Ограничение только сверху; мельчание и исчезновение при отдалении — за beadCullPx.
    //
    // Суть: узелок — величина ЭКРАННАЯ (размер задан в экранных пикселях, в мире зависит от зума
    // обратно), нода — МИРОВАЯ (размер фиксирован в мире, на экране зависит прямо). Переход
    // узелок↔нода есть переход между двумя системами координат, и переключать его булеаном нельзя —
    // на шве скачок. Сила потолка q: при q = 1 действует полностью (спокойный узелок, beadMaxPx),
    // при q = 0 не действует вовсе, между — СМЕСЬ ДВУХ ОТВЕТОВ. Систему координат не переключаем,
    // а смешиваем результаты — шва нет по построению.
    //
    // Это снимает прежний костыль «вспышка по признаку glow > 0.02»: отдельный признак события
    // не нужен, потолок отпускает сам.
    //
    // ВОДИТЕЛЬ q — МОРФ, нормированный на порог смены вида (решение автора).
    // Вид узелка живёт при morph < beadViewUntil (0.999), поэтому q = 1 − morph/beadViewUntil
    // проходит весь диапазон от 1 до 0 ровно за то время, пока узелок виден: вспышка раздувается
    // целиком, потолок отпускает к самому концу, подмена карточкой происходит в конце анимации.
    //
    // Прежние два варианта не работали: q = 1 − morph при пороге вида 0.5 держал потолок почти
    // включённым всю вспышку (q не опускался ниже 0.5), а привязка q к прогрессу РАЗМЕРА обрывала
    // раздувание там же, потому что вид всё равно подменялся на половине морфа.
    //
    // Арифметика: лерп размера между полным и упёртым тождествен лерпу множителя сжатия между
    // 1 и 1/превышение — S·(1 − q·(1 − 1/over)).
    //
    // ВАЖНО, чего здесь НЕТ: размер тела остаётся своей пружиной (sizeW едет к tgtW независимо).
    // Попытка сделать размер производной от морфа была отсебятиной и дала три дефекта разом:
    // вспышка обрывалась на половине (подмена вида при morph = 0.5 приходилась на середину
    // габарита), резкий доскок с ~80% (порог снапа, безвредный для позиций, съедал заметную долю
    // диапазона 0…1) и мгновенное обратное превращение (при смерти оба конца лерпа сходятся,
    // диапазон нулевой). Потолок и скорость размера — независимые вещи.
    const shrink = this._beadShrink(i, u);
    const w = u.get_fact_size_w(i) * shrink, h = u.get_fact_size_h(i) * shrink;
    if (el._lw !== w || el._lh !== h) {
      el._lw = w; el._lh = h;
      el.style.width = w.toFixed(1) + 'px'; el.style.height = h.toFixed(1) + 'px';
      const gm = CFG.beadGlowMult, gw = w * gm, gh = h * gm;
      const g = el.firstChild;
      g.style.width = gw.toFixed(1) + 'px'; g.style.height = gh.toFixed(1) + 'px';
      g.style.left = (-(gw - w) / 2).toFixed(1) + 'px'; g.style.top = (-(gh - h) / 2).toFixed(1) + 'px';
    }
    const tr = 'translate(' + (u.get_fact_pos_x(i) / rscB - w / 2).toFixed(1) + 'px,' + (u.get_fact_pos_y(i) / rscB - h / 2).toFixed(1) + 'px)';   // центр тот же, размер урезан
    if (el._tr !== tr) { el.style.transform = tr; el._tr = tr; }
    const pin = u.get_pin_weight(i);
    if (el._pin !== pin) {
      el._pin = pin;
      const btn = el.querySelector('[data-pin]');
      if (btn) {
        btn.textContent = pin ? '●' : '○';
        btn.style.background = pin ? 'var(--eng-bead)' : 'transparent';
        btn.style.color = pin ? '#111' : 'var(--eng-textdim)';
      }
    }
    const o = u.get_fact_opacity(i) * (this._dim || this._dimDrop ? this._dimK(i, false) : 1);   // режим рисования: запрещённые бледнее
    if (el._lo !== o) { el.style.opacity = o.toFixed(3); el._lo = o; }
    const gl = u.get_fact_glow(i);
    if (el._lg !== gl) { el.firstChild.style.opacity = gl.toFixed(3); el._lg = gl; }
  };
  // множитель сжатия узелка под потолком beadMaxPx (смысл и история — в комментарии _placeBead). Вынесено, чтобы
  // тот же размер видел слой оверлея: линия к узелку упирается в его видимый край, а не в полный габарит тела.
  DomBackend.prototype._beadShrink = function (i, u) {
    const camZ = (this.engine && this.engine.camera && this.engine.camera.scale > 0) ? this.engine.camera.scale : 1;
    return Graph.math.beadShrink(u, i, camZ);   // П-3: единственный источник — math.js (его же зовёт ввод)
  };
  // МИРОВОЙ ПРЯМОУГОЛЬНИК ТЕЛА [x0,y0,x1,y1] по ФАКТУ — то, что видит глаз: карточка, узелок (с потолком) или
  // рамка комнаты. Источник концов линий оверлея. false — тела нет / рамка не посчитана.
  DomBackend.prototype.bodyWorldRect = function (u, i, out4) {
    const CFG = this.cfg;
    if (!(i >= 0) || !(u.flags[i] & 1)) return false;
    if (u.cls[i] === CLS.ROOM) {
      const rf = this.roomFrames.get(i);
      if (!rf || !(rf.w > 0)) return false;
      out4[0] = rf.x; out4[1] = rf.y; out4[2] = rf.x + rf.w; out4[3] = rf.y + rf.h; return true;
    }
    const wp = this._rwp || (this._rwp = new Float32Array(2));
    Graph.math.getWorldPos(u, i, wp);
    const sz = this._rsz || (this._rsz = new Float64Array(2));
    Graph.math.drawnBodyWorldSize(u, i, (this.engine && this.engine.camera && this.engine.camera.scale > 0) ? this.engine.camera.scale : 1, sz);   // П-3
    const w = sz[0], h = sz[1];
    out4[0] = wp[0] - w / 2; out4[1] = wp[1] - h / 2; out4[2] = wp[0] + w / 2; out4[3] = wp[1] + h / 2;
    return true;
  };
  // РАДИУСЫ УГЛОВ ТЕЛА в мировых единицах [tl,tr,br,bl] — то, что сейчас нарисовано (для концов линий оверлея).
  // Карточка — из её текущего скругления (морф, корневая: левые прямые); узелок агента — круг; карточки нет в DOM — false.
  DomBackend.prototype.bodyCornerRadii = function (u, i, out4) {
    const CFG = this.cfg;
    if (!(i >= 0) || !(u.flags[i] & 1) || u.cls[i] === CLS.ROOM) return false;
    const ws = Graph.math.getWorldScale(u, i);
    let mn = Math.min(u.get_fact_size_w(i), u.get_fact_size_h(i)) * ws;
    if (u.get_fact_morph(i) < CFG.beadViewUntil) {
      if (u.subcls[i]) return false;                          // узелок инструмента — квадрат
      mn *= this._beadShrink(i, u); out4[0] = out4[1] = out4[2] = out4[3] = mn / 2; return true;
    }
    const el = this.cards.get(i);
    if (!el || !(el._radFrac > 0)) return false;
    const r = el._radFrac * mn;
    if (el._isRoot) { const Mk = this._rootMask; out4[0] = r * Mk[0]; out4[1] = r * Mk[1]; out4[2] = r * Mk[2]; out4[3] = r * Mk[3]; }
    else out4[0] = out4[1] = out4[2] = out4[3] = r;
    return true;
  };
  DomBackend.prototype._acquireBead = function (i, u) {
    const chunk = this._getChunk(u.roomIdx[i] >= 0 ? u.roomIdx[i] : -1);
    let el = this._beadPool.pop();
    if (!el) {
      el = document.createElement('div');
      el.style.cssText = 'position:absolute;left:0;top:0;pointer-events:none;';
      const g = document.createElement('div');
      g.style.cssText = 'position:absolute;background-size:contain;background-repeat:no-repeat;background-position:center;';
      const d2 = document.createElement('div');
      d2.style.cssText = 'position:absolute;inset:0;background:var(--eng-bead);';
      d2._bgBase = 'var(--eng-bead)'; d2._bgProp = 'background'; d2._bgW = 'var(--eng-bead)'; d2._fxDip = true;
      el.appendChild(g); el.appendChild(d2);
      chunk.appendChild(el);
    } else {
      el.style.display = '';
      if (el.parentNode !== chunk) chunk.appendChild(el);
    }
    // светлая тема: узелок цвета линий (--eng-ink), ореол — только в тёмной (решение автора)
    el.firstChild.style.display = this.theme === 'light' ? 'none' : '';
    // форма/температура по subcls (DESIGN §5a: агентное — круг+тёплый, инструментальное — квадрат+холодный)
    const sc = u.subcls[i];
    if (el._sc !== sc) {
      el._sc = sc;
      el.lastChild.style.borderRadius = sc ? '0' : '50%';
      el.firstChild.style.backgroundImage = 'url("' + Graph.assetUrl(this.cfg, 'assets/glow_circle_' + (sc ? 'cold' : 'hot') + '.png') + '")';
    }
    el._lw = -1; el._lh = -1; el._tr = ''; el._lo = -1; el._lg = -1;
    el._body = i;   // К-1 · обратная ссылка прибора трупов
    this.beads.set(i, el);
    return el;
  };
  DomBackend.prototype._releaseBead = function (i, frame) {
    const el = this.beads.get(i);
    if (!el) return;
    if (el.lastChild._fxG > 1) this._fxApply(el.lastChild, 1, null);
    el.style.display = 'none';
    this.beads.delete(i);
    if (this._dim) this._dim.viewChanged(i);
    el._rel = frame | 0;
    if (this._beadPool.length < 64) this._beadPool.push(el);
    else if (el.parentNode) el.parentNode.removeChild(el);
  };
  // НАРИСОВАНО ЛИ ТЕЛО в последнем кадре записи (Д-7, 11.10.2026) — то же решение, что принял рендер, без копии порогов:
  // нода/узелок — вид поставлен в ЭТОМ кадре (_frame, как у счёта in view), значит прошёл отсев по мелкости (lodCullPx,
  // beadCullPx), бюджет DOM и фрустум комнаты; комната — рамка показана (мелкая не исчезает, а упрощается). Погашенное
  // растворением (факт прозрачности ~0) — не нарисовано. Кадр поставлен с запасом за краем — «в кадре» проверяет engine.
  DomBackend.prototype.isDrawn = function (u, i) {
    if (!(u.flags[i] & 1) || !(u.get_fact_opacity(i) > 0.01)) return false;
    if (u.cls[i] === CLS.ROOM) { const el = this.roomEls.get(i); return !!el && el.style.display !== 'none'; }
    const f = this._frameNo | 0, c = this.cards.get(i), b = this.beads.get(i);
    return !!((c && c._frame === f) || (b && b._frame === f));
  };
  DomBackend.prototype._releaseView = function (i, frame) {   // единая точка снятия ЛЮБОГО вида тела
    if (this.cards.has(i)) this._releaseCard(i, frame);
    if (this.beads.has(i)) this._releaseBead(i, frame);
  };

  // пул: достать карточку класса (переиспользовать или создать), смонтировать под тело i.
  // M3 sub-4: три температуры (hot/warm/cold). Порядок: hot быстро (0 переписей при тот-же-lod),
  // warm — innerHTML пуст, DOM в чанке (нужен перенос при чужой комнате + setLod),
  // cold — detachнут, нужен appendChild + setLod. Нет ни одного — create.

  // ═══════════════ ТЕНИ НОД (09.10.2026, решение автора) ═══════════════
  // Спрайт размытого по Гауссу прямоугольника (assets/shadow, палитровые PNG с дизерингом), растянутый трансформом под
  // ноду. Набор — любые картинки: соотношение сторон и ЯДРО (прямоугольник, который ложится под ноду) вычисляются при
  // загрузке по альфе (половина пика по центральным сечениям — для гауссова размытия это край исходного
  // прямоугольника; разовое чтение пикселей офскрин, не рендер). Выбор — ближайший по |ln r − ln a| с гистерезисом;
  // вертикальная нода — горизонтальный спрайт, повёрнутый на 90° (матрица-транспонирование: размытие симметрично).
  // Скругление игнорируется (размытие его съедает). Смещения нет — ореол вокруг.
  // ГДЕ: подслой chunk._sh — первый ребёнок чанка комнаты, под всеми карточками; логические координаты карточки, пан и
  // зум двигают чанк — ноль записей. Тень приоритетной — переносится в стопку карточек перед своей карточкой с тем же
  // z-index (отбрасывает тень на соседей). ТОЛЬКО LOD 0; прозрачность плавно растёт по экранной ширине в полосе над
  // порогом ухода с LOD 0. Появление — в кадр подмены узелка карточкой (вспышка гаснет — тень есть).
  // ПУЛ: снятая — display:none в пул своего чанка (без выемки из DOM); в другом чанке пусто — из общего холодного
  // (одна вставка), потом создание. Запись — только при изменении (кэш строк). Ручки: cfg.nodeShadow (вкл),
  // nodeShadowOpDark / nodeShadowOpLight — множитель к пику спрайта своей темы, nodeShadowSet — файлы по темам.
  const SH_BAND = 0.3;   // ширина полосы появления над порогом ухода с LOD 0, доля порога
  // НАБОР ТЕНЕЙ ТЕМЫ — АТЛАС (решение автора 09.10.2026: при ресайзе тень пропадала на подгрузке нового спрайта).
  // cfg.nodeShadowSet[тема] — путь к описанию атласа { src, size: [W, H], rects: [[x, y, w, h], …] } (assets/shadow/*.json,
  // собирает инструмент). Одна картинка на тему: смена спрайта = смена background-position, без загрузки и декодирования.
  // Атлас держится раскодированным: 1 px элемент с прозрачностью 0.01 в слое карточек (как тёплый кэш пунктира).
  // Ядро каждого прямоугольника — по альфе при загрузке (разовое чтение пикселей офскрин, не рендер).
  DomBackend.prototype._shadowSprites = function (theme) {
    const C = this.cfg, desc = C.nodeShadowSet && C.nodeShadowSet[theme];
    if (!desc) return null;
    const S = this._shS || (this._shS = {});
    if (S[theme]) return S[theme].ready ? S[theme].list : null;
    const rec = S[theme] = { ready: false, list: [] }, self = this;
    fetch(Graph.assetUrl(C, desc)).then((r) => r.json()).then((J) => {
      J.src = Graph.assetUrl(C, J.src);   // путь внутри описания — тем же правилом
      const im = new Image();
      im.onload = () => {
        const AW = im.naturalWidth, AH = im.naturalHeight, c = document.createElement('canvas'); c.width = AW; c.height = AH;
        const g = c.getContext('2d'); g.drawImage(im, 0, 0);
        const d = g.getImageData(0, 0, AW, AH).data;
        for (const [rx, ry, W, H] of J.rects) {
          const A = (x, y) => d[4 * ((ry + y) * AW + rx + x) + 3];
          const row = (x) => { let s2 = 0; for (let k = -3; k <= 3; k++) s2 += A(x, Math.max(0, Math.min(H - 1, (H >> 1) + k))); return s2 / 7; };
          const col = (y) => { let s2 = 0; for (let k = -3; k <= 3; k++) s2 += A(Math.max(0, Math.min(W - 1, (W >> 1) + k)), y); return s2 / 7; };
          let pk = 0; for (let x = 0; x < W; x++) pk = Math.max(pk, row(x));
          let pv = 0; for (let y = 0; y < H; y++) pv = Math.max(pv, col(y));
          let x0 = 0, x1 = W - 1, y0 = 0, y1 = H - 1;
          while (x0 < W && row(x0) < pk / 2) x0++; while (x1 > 0 && row(x1) < pk / 2) x1--;
          while (y0 < H && col(y0) < pv / 2) y0++; while (y1 > 0 && col(y1) < pv / 2) y1--;
          const cw = x1 - x0 + 1, chh = y1 - y0 + 1;
          if (cw > 0 && chh > 0) rec.list.push({ src: J.src, AW, AH, ox: rx, oy: ry, W, H, cx: x0, cy: y0, cw, ch: chh, a: Math.log(cw / chh) });
        }
        rec.list.sort((p, q) => p.a - q.a);
        // тёплый кэш: атлас всегда отрисован — браузер не выгружает раскодированное
        const w = document.createElement('div');
        w.style.cssText = 'position:absolute;left:0;top:0;width:1px;height:1px;opacity:0.01;pointer-events:none;background-size:100% 100%;background-image:url("' + J.src + '");';
        if (self.cardsLayer) self.cardsLayer.appendChild(w);
        rec.ready = true;
        if (self.engine && self.engine.wakeUpDude) self.engine.wakeUpDude();
      };
      im.onerror = () => console.error('[Intergentum] тени: атлас не загружен', J.src);
      im.src = J.src;
    }).catch((e) => console.error('[Intergentum] тени: описание атласа не загружено', desc, e));
    return null;
  };
  DomBackend.prototype._shadowFor = function (el, lod, lw, lh, lx, ly, sw) {
    if (el._guiOn) { this._shadowRelease(el); return; }   // у GUI-скина своя тень — в спрайте бруска (без скина — без тени)
    const C = this.cfg, theme = this.theme === 'light' ? 'light' : 'dark';
    const L = lod === 0 ? this._shadowSprites(theme) : null;
    if (!L || !L.length || !(lw > 0 && lh > 0)) { this._shadowRelease(el); return; }
    const exit = C.lodPx[0] * (1 - C.lodHysteresis);
    let t = (sw - exit) / (exit * SH_BAND); t = t <= 0 ? 0 : (t >= 1 ? 1 : t * t * (3 - 2 * t));
    const op = t * (theme === 'light' ? (C.nodeShadowOpLight == null ? 0.6 : +C.nodeShadowOpLight) : (C.nodeShadowOpDark == null ? 0.5 : +C.nodeShadowOpDark));
    if (!(op > 0.002)) { this._shadowRelease(el); return; }
    // спрайт: горизонтальные (a ≥ 0) против соотношения ноды; вертикальная нода — поворот
    // ориентация набора — с допуском: ядро почти квадратного спрайта по альфе выходит 178×179 (a ≈ −0.006) — это квадрат
    const ln = Math.log(lw / lh), rot = ln < 0 && !L.some((q) => q.a < -0.05), want = rot ? -ln : ln;
    let best = L[0], bd = Infinity;
    for (const q of L) { const dd = Math.abs(q.a - want); if (dd < bd) { bd = dd; best = q; } }
    const cur = el._shSp;
    if (cur && cur !== best && L.indexOf(cur) >= 0 && Math.abs(cur.a - want) < bd + 0.1) best = cur;   // гистерезис ±10 %
    el._shSp = best;
    const sh = this._shadowAcquire(el);
    let a, b, c, d, e, f;
    if (!rot) { a = lw / best.cw; d = lh / best.ch; b = c = 0; e = lx - best.cx * a; f = ly - best.cy * d; }
    else { const sX = lw / best.ch, sY = lh / best.cw; a = 0; b = sY; c = sX; d = 0; e = lx - best.cy * sX; f = ly - best.cx * sY; }
    sh._trB = 'matrix(' + a.toFixed(5) + ',' + b.toFixed(5) + ',' + c.toFixed(5) + ',' + d.toFixed(5) + ',' + e.toFixed(1) + ',' + f.toFixed(1) + ')';
    const tr = this._shadowTr(el, sh);   // Д-41: тень поворачивается вместе с карточкой
    if (sh._tr !== tr) { sh.style.transform = tr; sh._tr = tr; }
    // спрайт в атласе: размер элемента — прямоугольник спрайта, картинка — весь атлас со сдвигом (без загрузки на смене)
    if (sh._sp !== best) {
      const st = sh.style;
      if (sh._src !== best.src) { st.backgroundImage = 'url("' + best.src + '")'; st.backgroundSize = best.AW + 'px ' + best.AH + 'px'; sh._src = best.src; }
      st.width = best.W + 'px'; st.height = best.H + 'px'; st.backgroundPosition = (-best.ox) + 'px ' + (-best.oy) + 'px';
      sh._sp = best;
    }
    sh._opBase = op;
    // вспышка фона (node-fx, канал shadowOp): в тёмной теме тень гаснет в противофазе вспышке (решение автора 10.10.2026)
    let opF = this.theme === 'light' || !(el._fxSh < 1) ? op : op * el._fxSh;
    if ((this._dim || this._dimDrop) && el._body >= 0) opF *= this._dimK(el._body, true);   // режим рисования: тень запрещённой слабее
    const os = opF >= 0.999 ? '' : opF.toFixed(3);
    if (sh._op !== os) { sh.style.opacity = os; sh._op = os; }
  };
  DomBackend.prototype._shadowAcquire = function (el) {
    let sh = el._shadow;
    const ch = el._chunk;
    if (sh && sh._chunk === ch) return sh;
    if (sh) this._shadowRelease(el);
    let lay = ch._sh;
    if (!lay || lay.parentNode !== ch) {
      lay = ch._sh = document.createElement('div');
      lay.style.cssText = 'position:absolute;left:0;top:0;pointer-events:none;';
      ch.insertBefore(lay, ch.firstChild); ch._shPool = [];
    }
    sh = ch._shPool.pop();
    if (!sh) {
      sh = (this._shCold || (this._shCold = [])).pop();
      if (!sh) { sh = document.createElement('div'); sh.style.cssText = 'position:absolute;left:0;top:0;transform-origin:0 0;background-repeat:no-repeat;pointer-events:none;'; }
      lay.appendChild(sh); sh._tr = ''; sh._op = null; sh._src = ''; sh._sp = null;
    }
    sh.style.display = ''; sh._chunk = ch; sh._isShadow = true; sh._owner = el;
    el._shadow = sh;
    return sh;
  };
  DomBackend.prototype._shadowRelease = function (el) {
    const sh = el && el._shadow; if (!sh) return;
    el._shadow = null; sh._owner = null;
    sh.style.zIndex = '';
    const ch = sh._chunk;
    sh.style.display = 'none';
    if (ch && ch._sh && ch._sh.parentNode === ch) {
      if (sh.parentNode !== ch._sh) ch._sh.appendChild(sh);
      if (ch._shPool.length < 32) { ch._shPool.push(sh); return; }
    }
    if (sh.parentNode) sh.parentNode.removeChild(sh);
    sh._chunk = null;
    const cold = this._shCold || (this._shCold = []);
    if (cold.length < 64) cold.push(sh);
  };
  // Поднятая тень рисуется непосредственно перед своей карточкой.
  DomBackend.prototype._shadowRaise = function (card, z) {
    const sh = card._shadow;
    if (!sh) return;
    if (sh.style.zIndex !== z) sh.style.zIndex = z;
    if (z) {
      if (card.parentNode && sh.nextSibling !== card) card.parentNode.insertBefore(sh, card);
    } else if (sh._chunk?._sh && sh.parentNode !== sh._chunk._sh) sh._chunk._sh.appendChild(sh);
  };
  DomBackend.prototype._acquireCard = function (i, cls, m, u) {
    const pool = this._pool || (this._pool = {});
    let b = pool[cls]; if (!b) b = pool[cls] = { hot: [], warm: [], cold: [] };
    const roomKey = u.roomIdx[i] >= 0 ? u.roomIdx[i] : -1;
    const chunk = this._getChunk(roomKey);
    let el = b.hot.pop() || b.warm.pop() || b.cold.pop();
    if (!el) {
      el = document.createElement('div');
      el.style.cssText = 'position:absolute;left:0;top:0;overflow:hidden;box-sizing:border-box;transform-origin:0 0;';
      // КАРТОЧКА = РАМКА + СЛОТ. Рамку (шапка, плашка, отладка) движок
      // перерисовывает на каждой смене LOD; СЛОТ — место вложенного контрола, движок его внутри НЕ ТРОГАЕТ никогда:
      // ни _setLod, ни пул (hot→warm) его содержимое не стирают. Слот — ниже шапки, до низа карточки, в логических px.
      const chrome = document.createElement('div');
      chrome.style.cssText = 'position:absolute;inset:0;';
      const slot = document.createElement('div');
      slot.style.cssText = 'position:absolute;left:0;top:' + (this.cfg.nodeHeaderPx || 16) + 'px;width:0;height:0;' +
        'overflow:hidden;user-select:text;-webkit-user-select:text;touch-action:auto;pointer-events:none;display:none;';
      slot.setAttribute('data-intergentum-slot', '');
      el.appendChild(chrome); el.appendChild(slot);
      el._chrome = chrome; el._slot = slot;
      chunk.appendChild(el);
    } else {
      el.style.display = '';
      if (el.parentNode !== chunk) chunk.appendChild(el);   // cold → re-attach; warm/hot → перенос при смене комнаты
    }
    el._chunk = chunk;
    el._lod = -1; el._tr = ''; el._lo = -1; el._lw = -1; el._lh = -1; el._slod = -1; el._sw = -1; el._sh = -1;
    const p = u.parentIdx[i];
    el._isRoot = u.roomIdx[i] >= 0 && (p < 0 || u.roomIdx[p] !== u.roomIdx[i]);
    el._meta = m;
    el._body = i;   // К-1 · обратная ссылка для прибора трупов: чей этот слот
    this.cards.set(i, el);
    return el;
  };

  // высвободить карточку → hot (недавное высвобождение, полное содержимое сохранено).
  DomBackend.prototype._releaseCard = function (i, frame) {
    const el = this.cards.get(i);
    if (!el) return;
    if (this._mounted && this._mounted.has(i)) this._unmount(i);   // контрол уходит из слота ДО того, как карточка уйдёт в пул
    this._shadowRelease(el);
    if (el._fxG > 1) this._fxApply(el, 1, null);
    el._fxSh = 1;
    if (el._rot) { el._rot = 0; el._tr = ''; }   // Д-41: из пула карточка выходит без поворота
    el._rotOwner = null;
    el.style.display = 'none';
    this.cards.delete(i);
    if (this._dim) this._dim.viewChanged(i);   // обводка режима рисования — вид ушёл
    const pool = this._pool || (this._pool = {});
    const b = pool[el._cls] || (pool[el._cls] = { hot: [], warm: [], cold: [] });
    el._rel = frame | 0;
    b.hot.push(el);
  };   // 2F · _releaseBeads удалён вместе с декоративными бусинами; вызов был огрызком и убивал кадровый цикл


  // Сервис пула: дренаж hot→warm (innerHTML очистить) и warm→cold (detach). Зовётся в конце _bodies.
  // Отдалённые бакеты не капая — hot/warm так и так переиспользуются первыми; cold через poolColdCap.
  DomBackend.prototype._maintainPool = function (frame) {
    const CFG = this.cfg;
    const pool = this._pool || (this._pool = {});
    const HA = CFG.poolHotAge, WA = CFG.poolWarmAge, CC = CFG.poolColdCap;
    for (const c in pool) {
      const b = pool[c];
      // hot → warm: элементы бакета LIFO; старые сидят в начале (index 0..). Смотрим hot[0] — если старый, качаем в warm.
      while (b.hot.length && frame - (b.hot[0]._rel | 0) > HA) {
        const el = b.hot.shift();
        el._chrome.innerHTML = ''; el._lod = -1; el._slod = -1;   // только рамка: слот пул не трогает
        el._dbgw = undefined; el._dbgt = undefined; el._pin = undefined;
        b.warm.push(el);
      }
      while (b.warm.length && frame - (b.warm[0]._rel | 0) > WA) {
        const el = b.warm.shift();
        if (el.parentNode) el.parentNode.removeChild(el);
        el._chunk = null;
        b.cold.push(el);
      }
      while (b.cold.length > CC) b.cold.shift();   // cap — старые выбрасываем (GC забирает)
    }
  };

  // ═══════════════ СОДЕРЖИМОЕ НОД · КОНТРАКТ «НОДА ↔ КОНТРОЛ» ═══════════════
  // provider = { acquire(nodeInfo) → control, release(control) }; control = { el, onShow(nodeId, ctx), onHide(nodeId),
  // onLODChanged(lod), canScroll(e) }. Пул экземпляров — у либы; здесь только «кто сейчас показан» (_mounted: тело → запись).
  // LOD НА ГРАНИЦЕ — НУМЕРАЦИЯ ЛИБЫ (решение автора): ctrlLod = 2 − lod движка; ступень 3 движка = контрола нет (onHide).
  // Показ — только там, где карточка уже стоит (видима, не узелок, lod ≤ 2): отсев по видимости — общий с карточками.
  // Монтирований за кадр — пока не потрачено cfg.contentMountBudgetMs (минимум одно), живых — не больше cfg.contentLiveCap.
  // Ошибки контрола не роняют кадр: ловятся, считаются, печатаются (u.stats.content).
  DomBackend.prototype.setContentProvider = function (p) {
    this._unmountAll();
    this.provider = p || null;
    this.cards.forEach((el) => { el._lod = -1; });   // рамка зависит от наличия фабрики — перерисовать на следующем кадре
  };
  DomBackend.prototype._cstats = function () {
    const st = this._u ? this._u.stats : (this._cst0 || (this._cst0 = {}));
    return st.content || (st.content = { показов: 0, скрытий: 0, сменLod: 0, ошибок: 0, живых: 0, ждут: 0, мсПоказовКадра: 0, последняяОшибка: null });
  };
  DomBackend.prototype._contentError = function (where, e) {
    const st = this._cstats(); st.ошибок++; st.последняяОшибка = where + ': ' + String(e && e.message || e);
    console.error('[Intergentum] содержимое ноды · ' + where + ':', e);
  };
  // идентификатор ноды для контрола: индекс тела + поколение (индекс переиспользуется после смерти — поколение нет)
  DomBackend.prototype._nodeId = function (u, i) { return i + '.' + (u.gen[i] | 0); };
  // кадр карточки: уже показан — довести LOD / снять; не показан — встать в очередь на показ
  DomBackend.prototype._contentFrame = function (i, el, lod, u) {
    const M = this._mounted || (this._mounted = new Map());
    const rec = M.get(i);
    if (rec) {
      if (rec.el !== el || rec.gen !== (u.gen[i] | 0) || (lod >= 3 && !el._frameless) || rec.provider !== this.provider) { this._unmount(i); }
      else {
        // СМЕНА LOD СОДЕРЖИМОГО — В ОЧЕРЕДЬ (13.10.2026, решение автора): не всем разом, а по cfg.contentLodPerFrame
        // (1) за кадр, в порядке отсева (видимые, центр экрана первым). Кадр карточки свой LOD меняет сразу; содержимое
        // догоняет. Очередь — только из видимых (сюда приходят только размещённые карточки), пересобирается каждый кадр.
        if (rec.lod !== lod) (this._wantLod || (this._wantLod = [])).push(i, lod);
        return;
      }
    }
    if ((lod >= 3 && !el._frameless) || !this.provider) return;
    (this._wantMount || (this._wantMount = [])).push(i);
  };
  // контекст для правил встраивающего (колесо и т.п.): { nodeId, lod (нумерация либы, −1 — контрола нет), control, event }
  DomBackend.prototype.contentContext = function (i, event) {
    const rec = this._mounted && this._mounted.get(i), el = this.cards.get(i);
    return { nodeId: rec ? rec.nodeId : (this._u ? this._nodeId(this._u, i) : String(i)), lod: el && el._lod <= 2 ? 2 - el._lod : -1,
             control: rec ? rec.control : null, event: event };
  };
  DomBackend.prototype._lodPending = function () {
    const Q = this._wantLod; if (!Q || !Q.length) return;
    const per = Math.max(1, (this.cfg.contentLodPerFrame | 0) || 1), st = this._cstats();
    let done = 0, k = 0;
    for (; k < Q.length && done < per; k += 2) {
      const rec = this._mounted && this._mounted.get(Q[k]), lod = Q[k + 1];
      if (!rec || rec.lod === lod) continue;
      rec.lod = lod; st.сменLod++; done++;
      try { if (rec.control.onLODChanged) rec.control.onLODChanged(2 - lod); } catch (e) { this._contentError('onLODChanged', e); }
    }
    st.ждутLod = (Q.length - k) / 2;
    if (k < Q.length && this.engine) this.engine.wakeUpDude();   // остаток — следующим кадром
  };
  DomBackend.prototype._mountPending = function (u) {
    this._lodPending();
    const W = this._wantMount, st = this._cstats();
    st.живых = this._mounted ? this._mounted.size : 0; st.ждут = 0; st.мсПоказовКадра = 0;
    if (!W || !W.length || !this.provider) return;
    const cap = (this.cfg.contentLiveCap | 0) || 40, budget = +this.cfg.contentMountBudgetMs || 4;
    const t0 = performance.now();
    let k = 0;
    for (; k < W.length; k++) {
      if (this._mounted.size >= cap) break;
      if (k > 0 && performance.now() - t0 >= budget) break;   // порядок W — порядок отсева: сначала центр экрана
      const i = W[k], el = this.cards.get(i);
      if (!el || this._mounted.has(i) || (el._lod >= 3 && !el._frameless)) continue;
      this._mount(i, el, u);
    }
    st.мсПоказовКадра = performance.now() - t0;
    st.живых = this._mounted.size;
    st.ждут = W.length - k;
    if (st.ждут > 0 && this._mounted.size < cap && this.engine) this.engine.wakeUpDude();   // остаток — следующим кадром
  };
  DomBackend.prototype._mount = function (i, el, u) {
    const m = (this._d && this._d.meta[i]) || {}, nodeId = this._nodeId(u, i), c = u.cls[i];
    const info = { id: nodeId, activityId: m.activityId != null ? m.activityId : null,
                   kind: c === CLS.TOOL ? 'tool' : c === CLS.ROOM ? 'room' : c === CLS.GUI ? 'gui' : 'agent', label: m.label || '' };
    const provider = this.provider;
    let control = null;
    try { control = provider.acquire(info); } catch (e) { this._contentError('acquire', e); return; }
    if (!control || !control.el) return;
    const self = this, eng = this.engine, H = this.cfg.nodeHeaderPx || 16;
    const rec = { control, provider, el, gen: u.gen[i] | 0, lod: el._lod, nodeId };
    this._mounted.set(i, rec);
    el._slot.appendChild(control.el);
    const live = () => self._mounted && self._mounted.get(i) === rec;
    const ctx = {
      w: el._sw, h: el._sh, lod: 2 - el._lod,
      // итоговый экранный масштаб слота: зум × вложенность комнат (тот же множитель, что у чанка комнаты)
      getScale: () => (live() && eng) ? Graph.math.getWorldScale(eng.universe, i) * eng.camera.scale : 0,
      emit: (type, payload) => { if (live() && eng && eng.onNodeEvent) eng.onNodeEvent(nodeId, type, payload); }
    };
    this._cstats().показов++;
    try { if (control.onShow) control.onShow(nodeId, ctx); } catch (e) { this._contentError('onShow', e); }
  };
  // снять контрол: onHide (движок не ждёт — контракт), вынуть el из слота, вернуть экземпляр либе
  DomBackend.prototype._unmount = function (i) {
    const rec = this._mounted && this._mounted.get(i); if (!rec) return;
    this._mounted.delete(i);
    this._cstats().скрытий++;
    try {
      const r = rec.control.onHide ? rec.control.onHide(rec.nodeId) : null;
      if (r && typeof r.catch === 'function') r.catch((e) => this._contentError('onHide (async)', e));
    } catch (e) { this._contentError('onHide', e); }
    const ce = rec.control.el;
    if (ce && ce.parentNode) ce.parentNode.removeChild(ce);
    try { if (rec.provider.release) rec.provider.release(rec.control); } catch (e) { this._contentError('release', e); }
  };
  DomBackend.prototype._unmountAll = function () {
    if (!this._mounted) return;
    for (const i of Array.from(this._mounted.keys())) this._unmount(i);
  };

  // РАЗМЕР СЛОТА (решение автора 06.10.2026, «размер во время анимации»). Слот — фиксированный КОНЕЧНЫЙ размер ноды
  // (цель), а не едущий факт: пока размер ноды анимируется (рождение, перекладка), содержимое лежит в карточке обрезанным
  // (overflow:hidden) и НЕ перевёрстывается на каждом кадре — новый размер приходит один раз, когда меняется цель.
  // Исключение — ресайз жестом этой ноды: тогда слот следует за фактом каждый кадр (там это и нужно).
  // Зум размер слота не меняет вовсе (логические px). Запись — только при изменении (кэш _sw/_sh).
  DomBackend.prototype._slotSize = function (el, i, u) {
    const s = el._slot; if (!s) return;
    const live = this.engine?.director?.bodyFor(i)?.kind === 'gesture';
    const w = live ? u.get_fact_size_w(i) : u.get_target_size_w(i);
    const hh = el._frameless ? 0 : (this.cfg.nodeHeaderPx || 16);
    const h = Math.max(0, (live ? u.get_fact_size_h(i) : u.get_target_size_h(i)) - hh);
    if (el._sw === w && el._sh === h && el._shh === hh) return;
    el._sw = w; el._sh = h;
    if (el._shh !== hh) { s.style.top = hh + 'px'; el._shh = hh; }
    s.style.width = w.toFixed(1) + 'px'; s.style.height = h.toFixed(1) + 'px';
    if (this._u) { const st = this._cstats(); st.размеровСлота = (st.размеровСлота | 0) + 1; }
  };

  // СЛОТ ПО СТУПЕНИ LOD (контракт §7ж). Указатель слот принимает ТОЛЬКО на LOD 0 — на более грубых клик проходит в граф
  // (решение автора). На ступени 3 слота нет вовсе (display:none) — контрола там нет. Атрибут формы — для каскада контролов
  // (warm — агентное, cold — инструментальное). Содержимое слота здесь не трогается.
  DomBackend.prototype._slotForLod = function (el, lod, cls) {
    const s = el._slot;
    const disp = lod >= 3 && !el._frameless ? 'none' : '', pe = lod === 0 && !this._slotsOff ? 'auto' : 'none';
    if (s.style.display !== disp) s.style.display = disp;
    if (s.style.pointerEvents !== pe) s.style.pointerEvents = pe;
    const shape = cls === CLS.TOOL ? 'cold' : 'warm';
    if (s.getAttribute('data-shape') !== shape) s.setAttribute('data-shape', shape);
  };

  // содержимое карточки по ступени LOD (0 полная · 1 заголовок · 2 плашка · 3 голый прямоугольник-тон)
  // s — масштаб раскладки (экр-px на 1 мир-px): все размеры кладём в финальных пикселях → резкий текст.
  DomBackend.prototype._setLod = function (el, lod, cls, m, s) {
    const CFG = this.cfg;
    // GUI-стопка между LOD 0 и 1 — без пересборки DOM: только показать/скрыть задние слои
    if (cls === CLS.GUI && el._cls === cls && el._guiStack && lod <= 1 && el._lod <= 1 && el._lookV === ((m && m.lookV) | 0)) { this._guiStackLod(el, lod); return; }
    el._cls = cls;
    el._frameless = !!(m && m.frameless);
    el._guiBack = null; el._fxOv = null; el._guiOn = false; el._guiStack = null; el._guiFadeOn = true;
    if (el._guiVars) { el.style.removeProperty('--eng-text'); el.style.removeProperty('--eng-textdim'); el._guiVars = false; }
    if (el.style.overflow !== 'hidden') el.style.overflow = 'hidden';
    this._slotForLod(el, lod, cls);
    if (el._frameless) {   // НОДА БЕЗ РАМКИ: фон, обводка, шапка — нет; виден только слот (на всех LOD)
      el.style.border = 'none'; el.style.borderRadius = '0'; el._normRad = 0; el._lrr = undefined;
      this._bgSet(el, 'transparent');
      if (el._chrome.innerHTML !== '') el._chrome.innerHTML = '';
      return;
    }
    const warm = (cls === CLS.AGENT || cls === CLS.GUI);
    // цвет ноды: свой (meta.tone — setNodeLook / spawn) или класса; заливка — смесь цвета с фоном темы
    const accent = (m && m.tone) || (cls === CLS.GUI ? C_GOLD : cls === CLS.TOOL ? C_TOOL : C_AGENT), own = !!(m && m.tone);
    // M3 sub-2 · LOD3 = ГОЛАЯ плашка тона класса: нет border, border-radius, innerHTML, вложенных лейаутов
    // Цвет несёт информацию о классе (тон агент/тул/gui) — за zoom-out видны зоны, а не серый муравейник.
    if (lod >= 3) {
      el.style.border = 'none';
      el.style.borderRadius = '0';
      this._bgSet(el, mix(accent, 0.35));
      if (el._chrome.innerHTML !== '') el._chrome.innerHTML = '';
      return;
    }
    const S = s || 1, px = (v) => (v * S).toFixed(2) + 'px';
    const isRoot = el._isRoot;
    // геометрия углов/границы — общая для LOD 0/1/2, масштабируется вместе с карточкой
    var bw = Math.max(1, (cls === CLS.GUI ? 2 : 1) * S).toFixed(2) + 'px';
    var hair = Math.max(1, S).toFixed(2) + 'px';
    var bcol = cls === CLS.GUI ? C_GOLD : mix(accent, 0.5);
    var rad = px(14);
    // M4 morph: числовой rad в пикселях для morph=1. warm (agent/gui) = 14·S, TOOL = 0 (прямой). При morph=0
    // _placeCard возьмёт min(w,h)/2 (круг) — линейный лерп даёт «узелок→карточка» в виде скругления углов.
    el._normRad = (cls === CLS.GUI || warm) ? parseFloat(rad) : 0;
    // Левые углы корневой активности прямые — см. то же правило в _placeCard.
    el.style.borderRadius = (cls === CLS.GUI || warm) ? (isRoot ? this._rootRA + rad + ' ' + rad + this._rootRB : rad) : '0';
    el._lrr = undefined;   // форма изменилась — сбросить кеш строки радиуса, иначе _placeCard промолчит
    // ВРЕМЕННО (09.10.2026, эксперимент автора): ноды без обводки. Вернуть — TMP_NO_NODE_BORDER = false
    if (TMP_NO_NODE_BORDER) el.style.border = 'none';
    else {
      el.style.border = bw + ' solid ' + bcol;
      el.style.borderLeft = isRoot ? 'none' : (bw + ' solid ' + bcol);
    }
    if (lod === 2) {
      // плашка: цветная шапка-полоса, без текста. Высота полосы = высота шапки полной карточки (CFG.nodeHeaderPx, логические px),
      // а не доля высоты ноды (решение автора 06.10.2026: было 26% — на высокой ноде полоса выходила толще настоящей шапки).
      this._bgSet(el, own ? mix(accent, 0.11) : TMP_DESIGN ? (warm ? 'var(--eng-card-warm)' : 'var(--eng-card-cold)') : (warm ? mix(accent, 0.11) : mix(C_TOOL, 0.07)));
      el._chrome.innerHTML = '<div style="height:' + px(CFG.nodeHeaderPx || 16) + ';background:' + accent + ';opacity:.5;"></div>';
      return;
    }
    if (cls === CLS.GUI && CFG.guiSkin !== false && lod <= 1) { this._guiSkin(el, lod, m); return; }
    if (cls === CLS.GUI) {
      this._bgSet(el, 'linear-gradient(160deg,#f0c079,#c67e2b)');   // градиент — не вспыхивает (база null)
      el._chrome.innerHTML = '<div style="text-align:center;font:700 ' + px(12) + ' var(--eng-font-ui, system-ui, sans-serif);color:#2a1806;padding:' + px(8) + ' ' + px(10) + ' ' + px(4) + ';">' + esc(m.label || 'Создать агента') + '</div>' +
        (lod === 0 ? '<div style="margin:0 ' + px(10) + ' ' + px(10) + ';border:' + hair + ' solid rgba(52,30,4,.5);border-radius:' + px(9) + ';background:rgba(20,11,2,.28);padding:' + px(6) + ' ' + px(10) + ';font:' + px(11) + ' var(--eng-font-ui, system-ui, sans-serif);color:rgba(244,234,218,.9);">…</div>' : '');
      return;
    }
    this._bgSet(el, own ? mix(accent, 0.11) : TMP_DESIGN ? (warm ? 'var(--eng-card-warm)' : 'var(--eng-card-cold)') : (warm ? mix(accent, 0.11) : mix(C_TOOL, 0.07)));
    // ШАПКА: высота CFG.nodeHeaderPx (логические → ×S), выравнивание CFG.nodeHeaderAlign; та же полоса — зона перемещения (resize-hit MOVE).
    const HH = CFG.nodeHeaderPx || 16, AL = CFG.nodeHeaderAlign || 'center';
    const just = AL === 'center' ? 'center' : AL === 'right' ? 'flex-end' : 'flex-start';
    const fontPx = Math.min(11.5, HH * 0.68);
    const header = '<div data-hdr="1" style="position:relative;display:flex;align-items:center;justify-content:' + just + ';gap:' + px(6) + ';height:' + px(HH) + ';box-sizing:border-box;padding:0 ' + px(10) + ';' + (TMP_NO_NODE_BORDER ? '' : 'border-bottom:' + hair + ' solid ' + mix(accent, 0.3) + ';') + 'font:' + px(fontPx) + ' var(--eng-font-mono, ui-monospace, monospace);line-height:1;color:var(--eng-textdim);white-space:nowrap;overflow:hidden;">' +
      '<span data-hdr-icon="1" style="width:' + px(Math.min(8, HH * 0.5)) + ';height:' + px(Math.min(8, HH * 0.5)) + ';flex:none;' + (warm ? 'border-radius:50%;' : '') + 'background:' + accent + ';"></span>' +
      '<span style="overflow:hidden;text-overflow:ellipsis;">' + esc(m.kind || '') + '</span>' +
      (lod === 0 ? '<button data-pin="1" title="закрепить: эта нода обязана стоять" style="' + (AL === 'right' ? '' : 'margin-left:auto;') + 'flex:none;' +
        'width:' + px(Math.min(15, HH - 2)) + ';height:' + px(Math.min(15, HH - 2)) + ';padding:0;line-height:1;cursor:pointer;pointer-events:auto;' +
        'font:' + px(10) + ' var(--eng-font-mono, ui-monospace, monospace);border-radius:' + px(4) + ';border:' + hair + ' solid ' + mix(accent, 0.45) + ';' +
        'background:transparent;color:var(--eng-textdim);' + (CFG.directorAutoPins !== false ? 'display:none;' : '') + '">○</button>' : '') +
      '</div>';
    // ВРЕМЕННО-ОТЛАДКА-МИРОВЫЕ-КООРДИНАТЫ · числа в СОДЕРЖАНИИ карточки, а не в шапке:
    // в шапке узких карточек они срезались. Текст пишется каждый кадр в _placeCard.
    // Выпиливается грепом по маркеру ВРЕМЕННО-ОТЛАДКА-МИРОВЫЕ-КООРДИНАТЫ.
    const dbg = lod === 0
      ? '<div data-dbgw="1" style="padding:0 ' + px(9) + ';font:' + px(11) + ' var(--eng-font-mono, ui-monospace, monospace);color:#e0a04a;white-space:nowrap;"></div>' +
        '<div data-dbgt="1" style="padding:0 ' + px(9) + ';font:' + px(11) + ' var(--eng-font-mono, ui-monospace, monospace);color:#ffffff;white-space:nowrap;"></div>' +
        '<div data-dbgl="1" style="padding:0 ' + px(9) + ';font:' + px(11) + ' var(--eng-font-mono, ui-monospace, monospace);color:#7fb3d5;white-space:nowrap;"></div>'
      : '';
    // С СОДЕРЖИМЫМ (фабрика задана) рамка — только шапка: строки отладки и подпись-заглушка лежали бы под контролом
    if (this.provider) { el._chrome.innerHTML = header; el._dbgw = null; el._dbgt = null; el._dbgl = null; el._pin = undefined; return; }
    const body = lod === 0 && warm && m.label
      ? '<div style="padding:' + px(9) + ';font:' + px(12) + ' var(--eng-font-ui, system-ui, sans-serif);color:var(--eng-text);">' + esc(m.label) + '</div>'
      : (lod === 0 ? '<div style="height:60%;"></div>' : '');
    el._chrome.innerHTML = header + dbg + body;
    el._dbgw = undefined;   // ВРЕМЕННО-ОТЛАДКА-МИРОВЫЕ-КООРДИНАТЫ: внутренности пересобраны — ссылка на спан протухла
    el._dbgt = undefined;
    el._dbgl = undefined;   // ВРЕМЕННО-ОТЛАДКА-УКЛАДОЧНЫЕ
    // То же самое для тогглера пина: кнопка только что создана заново с видом «выключено», а кэш el._pin
    // хранил старое значение — перерисовка пропускалась, и пин терял индикацию после смены LOD (зум).
    el._pin = undefined;
  };


  // M3: AABB комнат за ОДИН проход по телам (обход цепочки комнат), O(N·depth) вместо O(R·N).
  // Позиция рамки — экранная (translate + screen w/h), граница фикс 1.5px (не масштабируется).
  DomBackend.prototype._rooms = function (u, d, cam) {
    const CFG = this.cfg;
    const acc = this._roomAcc || (this._roomAcc = {});
    for (const r in acc) acc[r].has = false;
    for (let r = 0; r < u.count; r++) {
      if ((u.flags[r] & 1) && u.cls[r] === CLS.ROOM) {
        let a = acc[r]; if (!a) a = acc[r] = { minX: 0, minY: 0, maxX: 0, maxY: 0, has: false };
        a.minX = 1e9; a.minY = 1e9; a.maxX = -1e9; a.maxY = -1e9; a.has = false;
      }
    }
    const pad = CFG.roomPad;
    const FP = Graph.framePads(CFG), FL = FP.L, FT = FP.T, FR = FP.R, FB = FP.B;   // ориентация укладки (П-2)
    // 2D · padding — константа в room-space (Local(r) до умножения на собственный масштаб). В world она
    // умножается на getWorldScale(r) — та же цепь матриц, что и тела внутри (padding должен компаундиться по depth,
    // иначе на глубине d он в 2^d раз больше контента — баг K1 из letter_frame_padding_verdict).
    const roomPfs = this._roomPfs || (this._roomPfs = new Float32Array(u.count + 16));
    for (let i = 0; i < u.count; i++) {
      if (!(u.flags[i] & 1) || u.cls[i] === CLS.ROOM) continue;
      Graph.math.getWorldPos(u, i, this._wp);
      const ws = Graph.math.getWorldScale(u, i);
      const w = u.get_fact_size_w(i) * ws, h = u.get_fact_size_h(i) * ws;
      const l = this._wp[0] - w / 2, t = this._wp[1] - h / 2, rr = this._wp[0] + w / 2, b = this._wp[1] + h / 2;
      const a = acc[u.roomIdx[i]];   // ТОЛЬКО непосредственная комната
      if (a) { if (l < a.minX) a.minX = l; if (t < a.minY) a.minY = t; if (rr > a.maxX) a.maxX = rr; if (b > a.maxY) a.maxY = b; a.has = true; }
    }
    // 2D K1 fix · посчитать depth-scale каждой комнаты (без её собственного own_sx — padding учитывает только уровни ВЫШЕ).
    // Цепочка roomIdx с потолком — letter_canvas_freeze_protocol §2: легальных циклов без верхней границы больше не бывает.
    if (roomPfs.length < u.count) this._roomPfs = new Float32Array(u.count + 16);
    const pfsArr = this._roomPfs;
    for (let r = 0; r < u.count; r++) {
      if (!(u.flags[r] & 1) || u.cls[r] !== CLS.ROOM) continue;
      let s = 1, rc = u.roomIdx[r], hop = 0;
      while (rc >= 0 && hop < 32) { s *= 0.5; rc = u.roomIdx[rc]; hop++; }
      if (hop >= 32) console.warn('roomIdx chain > 32 at r=' + r + ' — dumping chain'); // потолок цепи
      pfsArr[r] = s;
    }
    // вложенные комнаты оборачиваются родителем С ЗАЗОРОМ: глубочайшие первыми,
    // каждая отдаёт РОДИТЕЛЮ свой padded-фрейм (не сырые тела) → родитель добавит свой pad вокруг.
    const rlist = this._roomDepth || (this._roomDepth = []);
    rlist.length = 0;
    for (let r = 0; r < u.count; r++) {
      if (!(u.flags[r] & 1) || u.cls[r] !== CLS.ROOM) continue;
      let dep = 0, rc = u.roomIdx[r]; while (rc >= 0) { dep++; rc = u.roomIdx[rc]; }
      acc[r].depth = dep; rlist.push(r);
    }
    rlist.sort((x, y) => acc[y].depth - acc[x].depth);
    for (let q = 0; q < rlist.length; q++) {
      const r = rlist[q], a = acc[r]; if (!a.has) continue;
      const pr = u.roomIdx[r], p = pr >= 0 ? acc[pr] : null;
      if (!p) continue;
      // 2D K1 · padding в world = FL × pfs(nested), т.к. в room-space (Local nested) padding = FL, а world сжат в pfs(nested) раз.
      const pfs = pfsArr[r] || 1;
      const fl = a.minX - FL * pfs, ft = a.minY - FT * pfs, frr = a.maxX + FR * pfs, fb = a.maxY + FB * pfs;
      if (fl < p.minX) p.minX = fl; if (ft < p.minY) p.minY = ft; if (frr > p.maxX) p.maxX = frr; if (fb > p.maxY) p.maxY = fb; p.has = true;
    }
    const k = cam.scale, cx = cam.x, cy = cam.y;
    for (let r = 0; r < u.count; r++) {
      if (!(u.flags[r] & 1) || u.cls[r] !== CLS.ROOM) continue;
      const a = acc[r];
      let el = this.roomEls.get(r);
      if (!a || !a.has) { if (el) el.style.display = 'none'; this.roomRects.delete(r); continue; }
      // Н-2' · РЕНДЕР БОЛЬШЕ НЕ СЧИТАЕТ ГАБАРИТ КОМНАТЫ (единый владелец — демиург);
      // acc[r] только «есть ли видимое содержимое». rd-пружины оттикали в _roomsRd (пасс A).
      // Приёмка читает ЧИСТЫЙ ФАКТ (rf.x/y/w/h — матрица ЯДРА); рисуемое (rf.dx/dy/dw/dh) —
      // rd-грани через rd-МАТРИЦУ (rd-цепь родителей): рамка и содержимое едут вместе.
      const mR = Graph.math.getRoomMatrix(u, r, this._mRoom || (this._mRoom = { sx: 1, tx: 0, ty: 0 }));
      const fx = u.get_fact_frame_lx(r), fy = u.get_fact_frame_ly(r);
      const rf = this.roomFrames.get(r);
      if (!rf) continue;   // не бывает (пасс A создал), страховка
      rf.x = mR.sx * fx + mR.tx; rf.y = mR.sx * fy + mR.ty;
      rf.w = u.get_fact_frame_w(r) * mR.sx; rf.h = u.get_fact_frame_h(r) * mR.sx;
      const mD = mR;   // к2: rd-матрица удалена — та же матрица, отличаются только рисуемые грани
      // ДОЛГ Э13 ДОБИТ · ПОЛЯ-ОСТАТКИ УДАЛЁННОГО ДЕМПФЕРА БОЛЬШЕ НЕ ЧИТАЮТСЯ.
      //
      // Здесь стояло чтение rf.fdl/fdt/fdr/fdb — четыре поля прежнего сглаживателя. Пружину и
      // скорости я удалил, а эти поля оставил, и рендер продолжал рисовать ИХ: они писались один
      // раз при создании записи и после не обновлялись никогда. То есть рисовался замороженный
      // снимок первого кадра, а при реапе создавалась новая запись — и рамка мгновенно прыгала на
      // свежий факт. Ровно тот скачок, который автор видел глазами («узелок пропал — ширина
      // комнаты мгновенно уменьшилась»), при уже сделанной правке габарита.
      //
      // Теперь рисуется ТОТ ЖЕ доезжающий факт, что и в rf.x/y/w/h: одна величина, одна истина.
      const dl = fx, dt2 = fy, dr = fx + u.get_fact_frame_w(r), db = fy + u.get_fact_frame_h(r);
      const x = mD.sx * dl + mD.tx, y = mD.sx * dt2 + mD.ty;
      const w = (dr - dl) * mD.sx, h = (db - dt2) * mD.sx;
      rf.dx = x; rf.dy = y; rf.dw = w; rf.dh = h;
      const m = d.meta[r], tone = m.tone || '#888';
      if (!el) {
        el = document.createElement('div');
        // pointer-events:none (06.10.2026): рамка комнаты — рисунок, жесты по ней решает Director геометрически (ResizeHit).
        // БЫЛО: рамка ловила указатель и, когда слой комнат оказывался над карточками, перекрывала содержимое всех нод
        // внутри — поле ввода переставало получать клик и курсор («TextBox стал Label»).
        el.style.cssText = 'position:absolute;left:0;top:0;box-sizing:border-box;background:transparent;pointer-events:none;';
        el.style.border = '1.5px solid ' + mix(tone, 0.6);
        const cap = document.createElement('div');
        // ПРИ СОЗДАНИИ — ТОЛЬКО СТРУКТУРА: ни одного значения, зависящего от тела.
        cap.style.cssText = 'position:absolute;left:0;top:0;display:flex;align-items:center;gap:6px;height:' + (CFG.roomHeaderPx || 16) + 'px;box-sizing:border-box;padding:0 10px;white-space:nowrap;font:' + Math.min(11, (CFG.roomHeaderPx || 16) * 0.68) + 'px/1 var(--eng-font-mono, ui-monospace, monospace);color:var(--eng-textdim);transform-origin:0 0;';
        el._cap = cap; el.appendChild(cap);
        this.roomEls.set(r, el); this.roomsLayer.appendChild(el);
      }
      // ЗАКОН АВТОРА · ВИД ПРИМЕНЯЕТСЯ ПРИ МОНТИРОВАНИИ ПОД ТЕЛО, А НЕ ПРИ СОЗДАНИИ ЭЛЕМЕНТА.
      //
      // Дефект, который это закрывает (симптом автора: сине-серая плашка подписи на оливковой
      // рамке): значения, зависящие от тела, запекались в cssText В ВЕТКЕ СОЗДАНИЯ. Элементы
      // переиспользуются после смерти комнаты, поэтому новый жилец получал плашку прошлого.
      // Моя первая правка обновляла только разметку — фон и две границы плашки оставались чужими,
      // то есть я починил мелкое и оставил то, что занимает всю плашку. Причина такой ошибки —
      // тон запечён СТРОКОЙ в четырёх местах, и обновление требует помнить весь список: тот же
      // сорт грабель, что список лент в free().
      //
      // Теперь мест нет — есть одна точка, и она исполняется на каждом монтировании. Отпечаток
      // вида включает ВСЁ, от чего зависит вид (поколение, тон, ярлык, pid), а не только ступень:
      // прежний кэш по ступени пропускал смену тона при том же уровне детализации.
      const vfp = (u.gen[r] | 0) + '|' + tone + '|' + (m.label || '') + '|' + (m.pid || '');
      if (el._vfp !== vfp) {
        el._cap.style.background = TMP_ROOM_CAP_PLAIN ? 'transparent' : mix(tone, 0.22);
        el._cap.style.borderRight = TMP_ROOM_CAP_PLAIN ? 'none' : '1px solid ' + mix(tone, 0.42);
        el._cap.style.borderBottom = TMP_ROOM_CAP_PLAIN ? 'none' : '1px solid ' + mix(tone, 0.42);
        el._cap.style.padding = TMP_ROOM_CAP_PLAIN ? '0 5px' : '0 10px';   // без подложки: левый отступ = верхнему
        el._cap.innerHTML = '<span style="width:8px;height:8px;flex:none;background:' + tone + ';"></span>' + esc(m.label || '') + (m.pid ? ' <span style="color:' + tone + ';">' + esc(m.pid) + '</span>' : '');
        el._vfp = vfp; el._rg = -1; el._mode = '';
      }
      if (el.style.display === 'none') el.style.display = '';
      // РК · рамка гаснет с телом комнаты (смерть комнаты → tgtOpacity=0 → плавное растворение)
      const rop = u.get_fact_opacity(r);
      if (el._rop !== rop) { el.style.opacity = rop.toFixed(3); el._rop = rop; }
      // ВСПЫШКА БЕЗ ЭФФЕКТОВ (закон автора «только авторские спрайты, эффекты
      // запрещены КЛАССОМ — они ЖРУТ»): glow модулирует ЯРКОСТЬ тона бордера/заливки
      // (plain color) — DESIGN §OKLCH «хрома — пик-метр активности: мгновенная атака,
      // релиз». box-shadow убит (был моим нарушением буквы запретов; blur жёг paint
      // каждый glow-кадр). Квантование — меньше строковых записей стиля.
      const rg = u.get_fact_glow(r);
      const rgq = ((rg * 50) | 0) / 50;
      if (el._rg !== rgq) {
        if (el._mode === 'simple') this._bgSet(el, mix(tone, 0.5 + 0.35 * rgq));
        else el.style.border = '1.5px solid ' + mix(tone, 0.6 + 0.4 * rgq);
        el._rg = rgq;
      }
      const sx = (x - cx) * k, sy = (y - cy) * k, sw = w * k, sh = h * k;
      if (el._sx !== sx || el._sy !== sy) { el.style.transform = 'translate(' + sx.toFixed(1) + 'px,' + sy.toFixed(1) + 'px)'; el._sx = sx; el._sy = sy; }
      if (el._sw !== sw) { el.style.width = sw.toFixed(1) + 'px'; el._sw = sw; }
      if (el._sh !== sh) { el.style.height = sh.toFixed(1) + 'px'; el._sh = sh; }
      // мелкая комната → простой сплошной прямоугольник (без сетки/уголка/оверлея), а НЕ исчезновение
      if (sw < CFG.roomCullPx && sh < CFG.roomCullPx) {
        if (el._mode !== 'simple') {
          this._bgSet(el, mix(tone, 0.5)); el.style.border = 'none';
          el._cap.style.display = 'none'; el._mode = 'simple'; el._rg = -1;
        }
        this.roomRects.delete(r);   // оверлей (заливка+сетка) выключаем — заливка теперь на самой рамке
        continue;
      }
      if (el._mode !== 'full') {
        this._bgSet(el, 'transparent'); el.style.border = '1.5px solid ' + mix(tone, 0.6);
        el._cap.style.display = ''; el._mode = 'full'; el._rg = -1;
      }
      // уголок держим читаемым, но не крупнее клетки: контр-масштаб при мелком зуме
      const capS = Math.min(1, k * 1.6);
      if (el._capS !== capS) { el._cap.style.transform = 'scale(' + capS.toFixed(3) + ')'; el._capS = capS; }
      // прямоугольник для экранного оверлея (заливка+сетка) — в мировых координатах
      let rrc = this.roomRects.get(r);
      if (!rrc) { rrc = { x: 0, y: 0, w: 0, h: 0, tone: tone, angle: 0 }; this.roomRects.set(r, rrc); }
      // СЕТКА ПО ВЛОЖЕННОСТИ (10.10.2026, решение автора): корневая — прямая, вложенная — 45°, дальше чередуются
      { let dp = 0, p = u.roomIdx[r]; while (p >= 0 && dp < 64) { dp++; p = u.roomIdx[p]; } rrc.angle = dp & 1 ? 45 : 0; }
      rrc.x = x; rrc.y = y; rrc.w = w; rrc.h = h; rrc.op = rop;
    }
  };

  // ── ЛИНИЯ К ЭМИТТЕРУ: режим по ноде (10.10.2026). Разрежённо: Map i → { g (поколение), m }; нет записи — умолчание
  // cfg.emitterLinkDefault. m: 0 'shown', 1 'hidden', 2 'hover'. Пусто и умолчание 'shown' — проверка в цикле рёбер не идёт.
  // есть ли линии «при наведении» — тогда смена наведения требует перерисовки рёбер
  DomBackend.prototype._emHoverAny = function (u) {
    if (this.cfg.emitterLinkDefault === 'hover') return true;
    for (const r of u.emitterModes.values()) if (r.mode === 2) return true;
    return false;
  };

  // ЗНАЧОК В ШАПКЕ (Д-12): попал ли указатель (координаты холста) в значок шапки карточки тела i. Значок — элемент
  // [data-hdr-icon] своей разметки шапки (LOD 0–1); где он стоит, решает вёрстка шапки (выравнивание, ширина подписи),
  // поэтому координаты берутся у браузера: одно чтение прямоугольника, только когда курсор уже над этой карточкой.
  // hostRect — прямоугольник холста (engine._hostRect). Поле попадания — cfg.headerIconHitPx (значок мелкий).
  DomBackend.prototype.headerIconAt = function (i, sx, sy, hostRect) {
    const el = this.cards.get(i);
    if (!el || el.style.display === 'none' || el._lod > 1 || !hostRect) return false;
    let ic = el._hdrIcon;
    if (!ic || !el.contains(ic)) ic = el._hdrIcon = el.querySelector('[data-hdr-icon]');
    if (!ic) return false;
    const r = ic.getBoundingClientRect();
    if (!(r.width > 0)) return false;
    const m = this.cfg.headerIconHitPx == null ? 3 : +this.cfg.headerIconHitPx;
    const x = sx + hostRect.left, y = sy + hostRect.top;
    return x >= r.left - m && x <= r.right + m && y >= r.top - m && y <= r.bottom + m;
  };

  // ОРИЕНТАЦИЯ УКЛАДКИ (П-7/П-8): один раз на переключение. Перекраску карточек вызывает движок (lookV++ у меты).
  DomBackend.prototype.setOrientation = function (o) {
    const V = o === 'v';
    this._eAx = V ? 0 : 1; this._eAy = V ? 1 : 0;
    this._rootRA = V ? '0 0 ' : '0 '; this._rootRB = V ? '' : ' 0';
    const Mk = this._rootMask; Mk[0] = 0; Mk[1] = V ? 0 : 1; Mk[2] = 1; Mk[3] = V ? 1 : 0;
    for (const el of this.cards.values()) el._lrr = undefined;   // строка радиуса — пересобрать в следующем кадре
    if (this._syncOrientBtn) this._syncOrientBtn();
  };
  // ═══ ПОПАДАНИЕ ПО ЛИНИИ К РОДИТЕЛЮ И ГОРЯЧЕЕ РЕБРО (Д-32) ═══
  DomBackend.prototype._growEdgeHit = function (n) {
    const c = Math.max(64, n * 2), F = () => new Float32Array(c);
    this._eHX1 = F(); this._eHY1 = F(); this._eHX2 = F(); this._eHY2 = F(); this._eHTh = F();
    this._eHSt = new Int32Array(c).fill(-1); this._eHList = new Int32Array(c); this._eHN = 0;
  };
  // ребро e — «линия к родителю»: приёмник — нода (не комната и не узелок: смерть = «нода умерла», отрывать нечего),
  // источник — её родитель, приёмник не растворяется
  DomBackend.prototype._isEmitterEdge = function (u, e) {
    const a = u.edgeSrc[e], b = u.edgeDst[e];
    if (a < 0 || b < 0 || !(u.flags[b] & 1) || u.cls[b] === CLS.ROOM || u.parentIdx[b] !== a || u.get_target_morph(b) < 0.5) return false;
    const d = this.engine && this.engine.demiurge;
    return !(d && d._isDissolving && d._isDissolving(b));
  };
  // ближайшая НАРИСОВАННАЯ в последнем кадре линия к родителю в пределах tolPx (экранные px холста) → индекс ребра | −1.
  // Дёшево: обходит только нарисованные (≤ бюджета), чистая геометрия отрезка.
  DomBackend.prototype.emitterEdgeAt = function (u, sx, sy, tolPx) {
    const n = this._eHN | 0; if (!n) return -1;
    const L = this._eHList, X1 = this._eHX1, Y1 = this._eHY1, X2 = this._eHX2, Y2 = this._eHY2, TH = this._eHTh;
    let best = -1, bd = Infinity;
    for (let k = 0; k < n; k++) {
      const e = L[k];
      const ax = X1[e], ay = Y1[e], dx = X2[e] - ax, dy = Y2[e] - ay, l2 = dx * dx + dy * dy;
      let t = l2 > 0 ? ((sx - ax) * dx + (sy - ay) * dy) / l2 : 0; t = t < 0 ? 0 : (t > 1 ? 1 : t);
      const px = ax + dx * t - sx, py = ay + dy * t - sy, dd = Math.sqrt(px * px + py * py) - TH[e] * 0.5;
      if (dd <= tolPx && dd < bd && this._isEmitterEdge(u, e)) { bd = dd; best = e; }
    }
    return best;
  };
  const EDGE_STROKE_W = 300, EDGE_STROKE_H = 50;
  function createEdgeStroke() {
    const el = document.createElement('div');
    el.style.cssText = `position:absolute;left:0;top:0;transform-origin:0 50%;width:${EDGE_STROKE_W}px;height:${EDGE_STROKE_H}px;pointer-events:none;`;
    return el;
  }
  // Левая середина полоски лежит в (x, y) при любом повороте и масштабе.
  function edgeStrokeTransform(x, y, dx, dy, len, thickness) {
    const angle = Math.atan2(dy, dx) * 180 / Math.PI;
    return 'translate(' + x.toFixed(2) + 'px,' + (y - EDGE_STROKE_H / 2).toFixed(2) + 'px) rotate(' + angle.toFixed(3) +
      'deg) scaleX(' + (len / EDGE_STROKE_W).toFixed(5) + ') scaleY(' + (thickness / EDGE_STROKE_H).toFixed(4) + ')';
  }
  // горячее ребро: одно на мир; рисуется ОТДЕЛЬНЫМ элементом поверх слоя рёбер (кэш обычных рёбер не трогается).
  // Тело умерло / переродилось / ребро исчезло — подсветка снимается сама; ребро не нарисовано (за кадром) — прячется.
  DomBackend.prototype.setHotEdge = function (u, b, e) { this._hotEdge = b >= 0 ? { b: b, g: u.gen[b] | 0, e: e } : null; };
  DomBackend.prototype._hotEdgeFrame = function (u, fr) {
    const H = this._hotEdge, CFG = this.cfg;
    if (H && (!(u.flags[H.b] & 1) || (u.gen[H.b] | 0) !== H.g || u.edgeDst[H.e] !== H.b || H.e >= u.edgeCount || !this._isEmitterEdge(u, H.e))) {
      this._hotEdge = null;
      if (this.engine && this.engine._emitterHotLost) this.engine._emitterHotLost(H.b, H.g);
    }
    const h = this._hotEdge;
    let el = this._hotEl;
    if (!h || this._eHSt[h.e] !== fr) { if (el && el.parentNode) el.parentNode.removeChild(el); return; }
    if (!el) el = this._hotEl = createEdgeStroke();
    const col = CFG.emitterLinkHotColor || 'var(--eng-text)';
    if (el._col !== col) { el.style.background = col; el._col = col; }
    if (el.parentNode !== this.edgesLayer || el !== this.edgesLayer.lastChild) this.edgesLayer.appendChild(el);   // поверх остальных
    const e = h.e, x1 = this._eHX1[e], y1 = this._eHY1[e], dx = this._eHX2[e] - x1, dy = this._eHY2[e] - y1, len = Math.sqrt(dx * dx + dy * dy);
    const th = Math.max(this._eHTh[e] * (+CFG.emitterLinkHotMul || 2.5), +CFG.emitterLinkHotMinPx || 3);
    const trs = edgeStrokeTransform(x1, y1, dx, dy, len, th);
    if (el._tr !== trs) { el.style.transform = trs; el._tr = trs; }
  };
  // Д-43 · НАКОНЕЧНИК НА РЕБРЕ РОДОСЛОВНОЙ — ДВА ШТРИХА той же толщины и цвета, что и ребро (решение автора 07.11.2026:
  // растр с атласа не держал пропорций). Остриё — ровно в концевую точку ребра (середина грани с морфом, посчитана этим же
  // циклом), остриём В получателя: бит 2 — у приёмника (по ребру), бит 1 — у источника (против ребра). Штрих — div 300×50
  // через transform, как само ребро; длина штриха — lineageHeadLenPx (экранные px) × min(1, толщина/edgeMaxPx·…) — не больше
  // 45 % ребра; угол раскрытия — lineageHeadDeg. Кэш строк: осевшая сцена — ноль записей.
  DomBackend.prototype._edgeHeads = function (e, bits, x1, y1, x2, y2, dx, dy, len, effTh, al, tone, fr, kind) {
    const CFG = this.cfg, ux = dx / len, uy = dy / len;
    const hl = Math.min((+CFG.lineageHeadLenPx || 20) * Math.max(1, effTh / 1.5) * 0.5 + effTh, len * 0.45);
    const hth = effTh * (CFG.lineageHeadThick > 0 ? +CFG.lineageHeadThick : 1);
    const half = (+CFG.lineageHeadDeg || 28) * Math.PI / 180, ca = Math.cos(half), sa = Math.sin(half);
    const bg = kind ? 'var(--eng-elo)' : 'var(--eng-ehi)', ops = al.toFixed(3);
    const E = this._ehEls || (this._ehEls = []), U = this._ehUsed || (this._ehUsed = []);
    const layer = (CFG.lineageLinkOpacity != null && this.edgesLinkLayer) ? this.edgesLinkLayer : this.edgesLayer;   // Д-43: как ребро связи
    for (let side = 0; side < 2; side++) {
      if (!(bits & (side ? 2 : 1))) continue;
      const key = 2 * e + side;
      let r = E[key];
      if (!r) {
        r = E[key] = { el: createEdgeStroke(), el2: createEdgeStroke(), tr: '', tr2: '', bg: '', op: '', fr: -1, used: false };
      }
      if (r.el.parentNode !== layer) { layer.appendChild(r.el); layer.appendChild(r.el2); }
      if (r.bg !== bg) { r.el.style.background = bg; r.el2.style.background = bg; r.bg = bg; }
      if (r.op !== ops) { r.el.style.opacity = ops; r.el2.style.opacity = ops; r.op = ops; }
      // остриё и направление ОТ острия назад, вдоль ребра: у приёмника — против ребра, у источника — по ребру
      const tx = side ? x2 : x1, ty = side ? y2 : y1, bx = side ? -ux : ux, by = side ? -uy : uy;
      // два штриха: направление назад, повёрнутое на ±half
      const d1x = bx * ca - by * sa, d1y = bx * sa + by * ca, d2x = bx * ca + by * sa, d2y = -bx * sa + by * ca;
      const t1 = edgeStrokeTransform(tx, ty, d1x, d1y, hl, hth);
      const t2 = edgeStrokeTransform(tx, ty, d2x, d2y, hl, hth);
      if (r.tr !== t1) { r.el.style.transform = t1; r.tr = t1; }
      if (r.tr2 !== t2) { r.el2.style.transform = t2; r.tr2 = t2; }
      r.fr = fr; if (!r.used) { r.used = true; U.push(key); }
    }
  };
  DomBackend.prototype._edges = function (u, cam) {
    const CFG = this.cfg;
    const k = cam.scale, cx = cam.x, cy = cam.y, vw = cam.vw, vh = cam.vh, M = CFG.frustumMargin;
    // слой рёбер НЕ масштабируется контейнером — мир→экран считается здесь вручную (x1=(wx-cx)*k).
    // поэтому мировую толщину даёт только явное умножение на k.
    // ДИСЦИПЛИНА КАРТОЧЕК ДЛЯ РЁБЕР (замер автора: 8601 скрытый div в слое при 29
    // видимых карточках; на зум-ауте тысячи style-записей/кадр → recalc многотысячного
    // дерева, пики до 6.5с): (1) невидимое ребро DETACHится из DOM (как cold-пул
    // карточек), в слое живёт ТОЛЬКО рисуемое; (2) transform пишется через кэш-строку —
    // на осевшей сцене ноль мутаций; (3) счётчики _edgeDrawn/_edgeWrites — канал прибора (Э9),
    // HUD больше не врёт про живой DOM.
    const sf = k, hideThin = CFG.edgeThick * k < CFG.edgeMinThick;
    let drawn = 0, writes = 0;
    const layer = this.edgesLayer;
    const hide = (ex2) => { if (ex2 && ex2.parentNode) ex2.parentNode.removeChild(ex2); };
    const fr = this._frameNo;
    const TH = CFG.edgeThick, EAX = this._eAx, EAY = this._eAy;
    const emAny = u.emitterModes.size || this.cfg.emitterLinkDefault !== 'shown', hb = this._hoverBody == null ? -1 : this._hoverBody;
    // Д-43: пометки «наконечник на ребре» (ставит оверлей); null — режим выкл, в цикле одна проверка байта
    const EHB = this.cfg.lineageHeads && this._ehN > 0 ? this._ehBits : null, ehTone = this.theme === 'light' ? 'b' : 'w';
    // Д-43: рёбра на пути связи (пометка оверлея) — своя непрозрачность lineageLinkOpacity; null/не число — как у остальных
    const EHO = this.cfg.lineageHeads && this._ehN > 0 && this.cfg.lineageLinkOpacity != null && this.cfg.lineageLinkOpacity === this.cfg.lineageLinkOpacity ? Math.max(0, Math.min(1, +this.cfg.lineageLinkOpacity)) : -1;
    const EHL = EHO >= 0 ? this._ehBits : null, linkLayer = this.edgesLinkLayer || this.edgesLayer;
    // ПОПАДАНИЕ ПО РЁБРАМ (Д-32, стёрка линии к родителю): экранные концы и толщина НАРИСОВАННЫХ в этом кадре рёбер —
    // для engine.emitterLinkAt и горячего ребра. Только запись в типизированные ленты, без ветвлений; рост — до цикла.
    if (!this._eHX1 || this._eHX1.length < u.edgeCount) this._growEdgeHit(u.edgeCount);
    const HX1 = this._eHX1, HY1 = this._eHY1, HX2 = this._eHX2, HY2 = this._eHY2, HTH = this._eHTh, HST = this._eHSt, HDL = this._eHList;
    for (let e = 0; e < u.edgeCount; e++) {
      const a = u.edgeSrc[e], b = u.edgeDst[e];
      const ex = this.edgeEls[e];
      // гейт — ТОЛЬКО «оба конца живые тела». Позиции берём из мира (не из карточек):
      // культнутый/за-краем конец всё равно имеет мировую позицию → линия идёт к нему, а не пропадает.
      if (a < 0 || b < 0 || !(u.flags[a] & 1) || !(u.flags[b] & 1) || hideThin) { hide(ex); continue; }
      // ЛИНИЯ К ЭМИТТЕРУ — режим входящего в ноду ребра (engine.setEmitterLink): скрыта / только при наведении на ноду или эмиттер
      if (emAny) { const md = u.emitterMode(b); if (md === 1 || (md === 2 && hb !== b && hb !== a)) { hide(ex); continue; } }
      // К-3б · концы ребра — СЕРЕДИНЫ СТОРОН: начало = правая грань источника, конец = левая
      // грань приёмника (поток порождения слева направо, DESIGN §5a). Ширина — в мире:
      // sizeW × worldScale тела. Позиции из мира, не из карточек (кулл не рвёт линию).
      // G2-D · конец ребра едет к ЦЕНТРУ по морфу: у ноды (morph=1) — середина грани,
      // у узелка (morph=0) — центр точки; лерп морфом — без скачка при переходе вида.
      const wsA = Graph.math.getWorldScale(u, a);
      const mA = u.get_fact_morph(a) < 0 ? 0 : (u.get_fact_morph(a) > 1 ? 1 : u.get_fact_morph(a));
      Graph.math.getWorldPos(u, a, this._wp);
      // ориентация (П-7): 'h' — правая грань источника → левая грань приёмника; 'v' — нижняя → верхняя. Множители оси, без if.
      const x1 = (this._wp[0] + u.get_fact_size_w(a) * 0.5 * mA * wsA * EAX - cx) * k, y1 = (this._wp[1] + u.get_fact_size_h(a) * 0.5 * mA * wsA * EAY - cy) * k;
      const wsB = Graph.math.getWorldScale(u, b);
      const mB = u.get_fact_morph(b) < 0 ? 0 : (u.get_fact_morph(b) > 1 ? 1 : u.get_fact_morph(b));
      Graph.math.getWorldPos(u, b, this._wp);
      const x2 = (this._wp[0] - u.get_fact_size_w(b) * 0.5 * mB * wsB * EAX - cx) * k, y2 = (this._wp[1] - u.get_fact_size_h(b) * 0.5 * mB * wsB * EAY - cy) * k;
      // фрустум-куллинг: если bbox сегмента целиком за пределами вьюпорта (+M) — не рисуем (перф на стрессе)
      if (drawn >= CFG.domBudget ||
          (x1 < -M && x2 < -M) || (x1 > vw + M && x2 > vw + M) ||
          (y1 < -M && y2 < -M) || (y1 > vh + M && y2 > vh + M)) { hide(ex); continue; }
      const dx = x2 - x1, dy = y2 - y1, len = Math.sqrt(dx * dx + dy * dy);
      if (len < 1) { hide(ex); continue; }
      let el = ex;
      if (!el) {
        el = createEdgeStroke();
        this.edgeEls[e] = el;
        el._kind = -1;
      }
      if (el._kind !== u.edgeKind[e]) {   // цвет по каналу; ОБНОВЛЯЕМ при смене kind (churn переиспользует слот-тумбстоун)
        el.style.background = u.edgeKind[e] ? 'var(--eng-elo)' : 'var(--eng-ehi)';
        el._kind = u.edgeKind[e];
      }
      if (el.style.display === 'none') el.style.display = '';
      // толщина компаундится по глубине комнаты (внутри комнаты ВСЁ меньше): ×getWorldScale(a)
      // ПОТОЛОК ТОЛЩИНЫ (edgeMaxPx). Слой рёбер не масштабируется контейнером — здесь effTh уже
      // в экранных пикселях, поэтому потолок применяется прямо. Снизу не ограничиваем: истончение
      // при отдалении — законное поведение, за исчезновение отвечает зум-фейд альфы.
      const effTh = Math.min(TH * sf * wsA, CFG.edgeMaxPx);
      // К-4 · Р-4 альфа ребра: alpha = zoomFade × min(opacity концов). Минимум — внутри канала
      // жизни (ребро не ярче тусклейшего конца; концы уже релаксируют во Вселенной —
      // плавность бесплатно); произведение — между независимыми затуханиями (даль × смерть).
      // zoomFade — непрерывная рампа по экранной толщине [minThick..2×minThick] вместо
      // бинарного порога (прежний порог = точка zoomFade≤0 — скрытие сохранено).
      const zf = effTh / CFG.edgeMinThick - 1;
      const zoomFade = zf <= 0 ? 0 : (zf >= 1 ? 1 : zf);
      let al = zoomFade * (u.get_fact_opacity(a) < u.get_fact_opacity(b) ? u.get_fact_opacity(a) : u.get_fact_opacity(b));
      if (EHL !== null && (EHL[e] & 4)) al *= EHO;   // Д-43: ребро родословной, по которому идёт связь — своя непрозрачность
      if (al <= 0.01) { hide(el); continue; }
      const lay = (EHL !== null && (EHL[e] & 4)) ? linkLayer : layer;   // Д-43: ребро связи — в слой без общей альфы
      if (el.parentNode !== lay) { lay.appendChild(el); writes++; }   // attach только видимого
      if (el._al === undefined || Math.abs(el._al - al) > 0.002) { el.style.opacity = al.toFixed(3); el._al = al; writes++; }
      const trs = edgeStrokeTransform(x1, y1, dx, dy, len, effTh);
      if (el._tr2 !== trs) { el.style.transform = trs; el._tr2 = trs; writes++; }   // осевшая сцена → ноль мутаций
      HX1[e] = x1; HY1[e] = y1; HX2[e] = x2; HY2[e] = y2; HTH[e] = effTh; HST[e] = fr; HDL[drawn] = e;
      drawn++;
      if (EHB !== null && (EHB[e] & 3)) this._edgeHeads(e, EHB[e], x1, y1, x2, y2, dx, dy, len, effTh, al, ehTone, fr, u.edgeKind[e]);
    }
    this._edgeDrawn = drawn; this._edgeWrites = writes; this._eHN = drawn; this._eHFrame = fr;
    // Д-43: наконечники, не тронутые в этом кадре (ребро скрыто, пометка снята), — из DOM; блики по родословной
    if (this._ehUsed && this._ehUsed.length) { const U = this._ehUsed; let w = 0; for (let q = 0; q < U.length; q++) { const r = this._ehEls[U[q]]; if (r.fr === fr) U[w++] = U[q]; else { if (r.el.parentNode) r.el.parentNode.removeChild(r.el); if (r.el2 && r.el2.parentNode) r.el2.parentNode.removeChild(r.el2); r.used = false; } } U.length = w; }
    if (this.engine && this.engine.overlay && this.engine.overlay._lgPulseDraw) this.engine.overlay._lgPulseDraw(this, fr, ehTone);
    if (this._hotEdge || this._hotEl) this._hotEdgeFrame(u, fr);
  };

  // ============ ТРАССА ПИНА В МИРОВЫХ КООРДИНАТАХ (прибор по запросу автора) ============
  // Одна выборка на КАДР (зовётся из writeFrame — единственной точки записи), тело — ПЕРВОЕ
  // среди запиненных. Координаты берутся тем же переходом, что и везде (math.getWorldPos) —
  // своих преобразований у прибора нет, иначе он мерил бы себя.
  // Список лежит в engine.stats.pinTrack; текст «X;Y» по строке на кадр — engine.stats.pinTrack.dump().
  DomBackend.prototype._trackBuf = function () {
    const CFG = this.cfg;
    const st = this._u.stats;
    return st.pinTrack || (st.pinTrack = {
      body: -1, n: 0, xs: [], ys: [], startTick: 0, cap: CFG.pinTrackCap,
      // второй канал: АБСОЛЮТНАЯ МИРОВАЯ ЦЕЛЬ пина в том же кадре (localTargetToWorld).
      // Отвечает на вопрос «якорь неверен ИЛИ пружины разъезжаются по пути»: если цель стоит,
      // а факт катается — виноват путь, а не счёт якоря.
      txs: [], tys: [],
      dump: function (from, to) {
        const a = from | 0, b = (to === undefined ? this.n : to) | 0;
        const out = new Array(Math.max(0, b - a));
        for (let k = a; k < b; k++) out[k - a] = this.xs[k].toFixed(3) + ';' + this.ys[k].toFixed(3);
        return out.join('\n');
      },
      csv: function () { return 'X;Y\n' + this.dump(); },
      // четыре колонки: факт и цель в мировых
      dumpFull: function (from, to) {
        const a = from | 0, b = (to === undefined ? this.n : to) | 0, out = [];
        for (let k = a; k < b; k++)
          out.push(this.xs[k].toFixed(3) + ';' + this.ys[k].toFixed(3) + ';' +
                   this.txs[k].toFixed(3) + ';' + this.tys[k].toFixed(3));
        return 'Xf;Yf;Xt;Yt\n' + out.join('\n');
      }
    });
  };
  DomBackend.prototype._trackReset = function () {
    const CFG = this.cfg;
    const T = this._trackBuf();
    T.body = -1; T.n = 0; T.xs.length = 0; T.ys.length = 0;
    T.txs.length = 0; T.tys.length = 0;
    T.startTick = this._u ? (this._u._tickNo | 0) : 0;
    T.cap = CFG.pinTrackCap;
  };
  DomBackend.prototype._trackStop = function () {
    const T = this._trackBuf();
    this._u.stats.pinTrackText = T.csv();
    console.log('[Graph трасса пина] тело ' + T.body + ', выборок ' + T.n +
      ' · текст в engine.stats.pinTrackText, список в engine.stats.pinTrack');
    if (T.n) console.log(this._u.stats.pinTrackText);
  };
  DomBackend.prototype._trackPin = function (u) {
    const T = this._trackBuf();
    if (T.n >= T.cap) return;
    // тело фиксируется на время записи; если умерло или распинили — ищем первое заново
    let i = T.body;
    if (i < 0 || !(u.flags[i] & 1) || !(u.get_pin_weight(i) > 0)) {
      i = -1;
      for (let k = 0; k < u.count; k++) {
        if (!(u.flags[k] & 1) || !(u.get_pin_weight(k) > 0) || u.cls[k] === CLS.ROOM) continue;
        i = k; break;
      }
      T.body = i;
      if (i < 0) return;
    }
    Graph.math.getWorldPos(u, i, this._dwp);
    T.xs.push(this._dwp[0]); T.ys.push(this._dwp[1]);
    Graph.math.localTargetToWorld(u, i, this._dwp);
    T.txs.push(this._dwp[0]);
    T.tys.push(this._dwp[1]);
    T.n++;
  };

  DomBackend.prototype._debug = function (camera, u, t) {
    const CFG = this.cfg;
    const fps = t.filled ? (1000 / Math.max(0.001, t.frameMs[(t.head - 1 + t.N) % t.N])) : 0;
    this._txt.fps.textContent = fps.toFixed(0);
    this._txt.p99.textContent = t.percentile(0.99).toFixed(2);
    this._txt.react.textContent = String(t.counters.reactRenders);
    this._txt.bodies.textContent = String(u.count - u.freelist.length);
    if (this._txt.awake) this._txt.awake.textContent = String(u.activeCount | 0);
    if (this._txt.visFull) this._txt.visFull.textContent = String(this._diagCnt.full | 0);
    if (this._txt.visPart) this._txt.visPart.textContent = String(this._diagCnt.part | 0);
    if (this._txt.visGeom) this._txt.visGeom.textContent = String(this._diagCnt.geom | 0);
    { const sb = u.stats.stab;
      if (sb && this._txt.stab) {
        this._txt.stab.textContent = sb.lastDrift.toFixed(2) + ' / ' + sb.maxDrift.toFixed(2);
        this._txt.stab.style.color = sb.enabled ? (sb.lastDrift > 1 ? '#e0574a' : '#cdbfa6') : '#8c8069';
        this._txt.stabN.textContent = (sb.enabled ? '' : 'ВЫКЛ · ') + sb.pins + '/' + sb.rooms + ' · ' + sb.avg;
      } }
    if (this._txt.relax) {
      const R = u.stats.relax;
      if (this._txt.gesture) {
        const D = u.stats.director, gestures = this.engine?.director?.probe() || [];
        this._txt.gesture.textContent2 = (gestures.map(pr => pr.kind + ' · тело ' + pr.i +
          (pr.zone ? ' · ' + pr.zone : '') + (pr.symmetric ? ' · симм' : '') + ' · в физике ' + pr.phys).join(' / ') || '—') +
          (D ? ' · жестов ' + D.жестов + ' · толчков ' + D.толчков + ' · перекладок ' + D.перекладокЗапрошено : '');
        this._txt.gesture.style.color = gestures.length ? '#e6a763' : '#cdbfa6';
      }
      if (this._txt.director) {
        const D = u.stats.director;
        this._txt.director.textContent2 = !D ? '—' : (CFG.directorAutoPins === false ? 'ручной режим' :
          'пинов ' + D.пинов + ' (+' + D.поставлено + '/−' + D.снято + ') · стравливается ' + D.стравливается + ' · ставка макс ' + D.ставкаМакс.toFixed(2) + '/с · камера ' + D.камера + ' · ' + D.tickMs.toFixed(2) + ' мс');
        this._txt.director.style.color = D && D.стравливается > 0 ? '#e6a763' : '#cdbfa6';
      }
      this._txt.relax.textContent2 = R ? ('зап ' + (R.запросов | 0) + ' · вед ' + (R.ведомых | 0) + ' · запис ' + (R.записей | 0) +
        ' · физ ' + (R.физика | 0) + (R.отсечка ? '(отсечка ' + R.отсечка + ')' : '') + ' · снимков ' + (R.снимков | 0)) : '—';
      this._txt.relax.style.color = (R && R.записей) ? '#e6a763' : '#cdbfa6';
      // «каждый кадр» — запрос на СЛЕДУЮЩИЙ кадр всем незапиненным. Запись входной ленты дверью, без скоупов — как клик пина.
      if (this._relaxEvery && this.engine) {
        const f = CFG.relaxDebugFrac;
        for (let i = 0; i < u.count; i++) if ((u.flags[i] & 1) && !(u.get_pin_weight(i) > 0)) u.set_relax_request(i, f);
        this.engine.wakeUpDude();
      }
    }
    if (this._txt.track) {
      const T = u.stats.pinTrack;
      this._txt.track.textContent = CFG.pinTrack
        ? ('● ' + (T ? T.n : 0) + ' кадр · тело ' + (T ? T.body : -1))
        : (T && T.n ? ('○ ' + T.n + ' записано') : '—');
      this._txt.track.style.color = CFG.pinTrack ? '#e0574a' : '#cdbfa6';
    }
    this._txt.dom.textContent = (this._liveDom | 0) + '+' + (this._edgeDrawn | 0) + 'e';
    this._txt.zoom.textContent = camera.scale.toFixed(3) + '×';
    if (this._txt.cksum) this._txt.cksum.textContent = ('00000000' + (u._checksum >>> 0).toString(16)).slice(-8);
    const bars = this._bars, N = t.N;
    for (let i = 0; i < t.filled; i++) {
      const idx = (t.head - t.filled + i + N * 2) % N, ms = t.frameMs[idx];
      const s = Math.max(0.02, Math.min(2, ms / 16.7));
      bars[i].style.transform = 'scaleY(' + s.toFixed(3) + ')';
      bars[i].style.background = ms > 16.7 ? '#e0574a' : '#e6a763';
    }
  };

  // Полный сброс представления (clear-кнопка): снять весь живой DOM и обнулить карты/пулы.
  // Иначе старые карточки/рамки/оверлеи остаются висеть (release идёт только внутри цикла по
  // живым телам, а после clear их нет). Слои чистим textContent'ом — быстрее remove по одному.
  // ОТСОЕДИНИТЬ РЕНДЕР (06.10.2026, движок-компонент): снять все созданные слои и HUD, вернуть хосту его стили.
  DomBackend.prototype.detach = function () {
    const host = this.host; if (!host) return;
    this.reset();
    for (const el of [this.cursorEl, this.gridEl, this.roomOverlayLayer, this.world, this.overlayLayer, this.diagLayer, this.debug, this._aggLayer]) if (el && el.parentNode === host) host.removeChild(el);
    this.overlayLayer = null; this.cursorEl = null;
    host.style.cssText = this._hostCss || '';
    host.removeAttribute('data-theme');
    this.host = null; this.world = null; this.debug = null; this._aggLayer = null;
  };
  DomBackend.prototype.reset = function () {
    this._unmountAll();
    this._focusBody = -1;
    this.cardsLayer.textContent = '';
    this.edgesLayer.textContent = '';
    if (this.edgesLinkLayer) this.edgesLinkLayer.textContent = '';
    this.roomsLayer.textContent = '';
    this.roomOverlayLayer.textContent = '';
    if (this._aggLayer) this._aggLayer.textContent = '';
    if (this._aggEls) this._aggEls.clear();
    if (this._hiddenByRoom) this._hiddenByRoom.clear();
    this.cards.clear();
    this.roomEls.clear();
    this.roomRects.clear();
    this.roomFrames.clear();
    this.roomOverlays.clear();
    this.edgeEls.length = 0;
    this._ehEls = []; this._ehUsed = []; this._ehN = 0;
    this._pool = {};
    this._roomAcc = {};
    this._liveDom = 0;
    this._lastScale = -1;
    this._gridDirty = true;
    // M3 · чанки удалены вместе с cardsLayer.textContent = '' — сбросить карту и кэш transform-строки
    this.roomChunks.clear();
    this._raisedEls?.clear(); this._nextRaised?.clear();
    this._shCold = []; this._shS = null;   // тени ушли вместе с чанками (и тёплый кэш атласа — перезаведётся)
    this._chunkTr = null;
    this._chunkWillChange = false;
    if (this._roomVis) this._roomVis.fill(0);
  };

  // ── ФОН, ДОСТУПНЫЙ ЭФФЕКТАМ (node-fx.js) ──
  // Базовый фон вспыхиваемого элемента пишется ТОЛЬКО здесь: элемент помнит базу (_bgBase) и свойство (_bgProp);
  // идёт вспышка (_fxG > 1) — новая база сразу пишется уже со вспышкой, смена LOD её не затирает. Градиент и
  // 'transparent' — база null: не вспыхивает.
  DomBackend.prototype._bgSet = function (el, base, prop) {
    const p = prop || 'background';
    el._bgBase = base && base !== 'transparent' && base.indexOf('gradient') < 0 ? base : null; el._bgProp = p;
    const s = el._bgBase && el._fxG > 1 ? this._fxColor(el._bgBase, el._fxG, el._fxDip) : base;
    if (el._bgW !== s) { el.style[p] = s; el._bgW = s; }
  };
  // усиление светлоты g в OKLCH (относительный цвет): тёмная — L·g с потолком, светлая — темнота × g
  DomBackend.prototype._fxColor = function (base, g, dip) {
    const G = g.toFixed(3);
    // узелок — наоборот нодам (решение автора 10.10.2026): тёмная тема — он светлый, мигает затемнением L / g;
    // светлая — он тёмный, мигает осветлением: темнота / g
    if (dip) return this.theme === 'light' ? 'oklch(from ' + base + ' calc(1 - (1 - l) / ' + G + ') c h)' : 'oklch(from ' + base + ' calc(l / ' + G + ') c h)';
    if (this.theme === 'light') {
      const kl = this.cfg.nodeFlashLightK == null ? 2 : +this.cfg.nodeFlashLightK;   // светлая — сильнее (автор: ×2)
      return 'oklch(from ' + base + ' max(0, calc(1 - (1 - l) * ' + (1 + (g - 1) * kl).toFixed(3) + ')) c h)';
    }
    const cap = this.cfg.nodeFlashLCap == null ? 0.75 : +this.cfg.nodeFlashLCap;
    // max(l, …): потолок не ТЕМНИТ уже светлое (узелок тёмной темы светлее потолка — вспышка его не трогает)
    return 'oklch(from ' + base + ' max(l, min(' + cap + ', calc(l * ' + G + '))) c h)';
  };
  // аппликатор канала bgGain: запись только при изменении (g квантуется до 1/200); owner — запись эффекта-хозяина
  DomBackend.prototype._fxApply = function (el, g, owner) {
    g = g > 1 ? Math.round(g * 200) / 200 : 1;
    el._fxOwner = g > 1 ? owner : null;
    // НОДА БЕЗ РАМКИ: красить нечего — событие хозяину при каждом изменении усиления (шаг 1/200); 1 — эффект кончился
    if (el._frameless) {
      if ((el._fxG || 1) === g) return 0;
      el._fxG = g; el._fxT = null;   // рамку вернут — перекрасить заново
      if (this.engine && el._body >= 0) this.engine._emitFrameless('onFramelessFx', el._body, g,
        { effects: owner && owner.list ? owner.list.map((f) => f.type.name) : [], theme: this.theme });
      return 0;
    }
    if ((el._fxG || 1) === g && el._fxT === this.theme) return 0;
    el._fxG = g; el._fxT = this.theme;
    const base = el._bgBase;
    if (!base) return this._fxOverlay(el, g);
    const s = g > 1 ? this._fxColor(base, g, el._fxDip) : base;
    if (s === el._bgW) return 0;
    el.style[el._bgProp || 'background'] = s; el._bgW = s;
    return 1;
  };

  // Д-41 · ПОВОРОТ КАРТОЧКИ (покачивание). Строка transform карточки: перенос; при повороте — перенос в центр, поворот,
  // перенос обратно (transform-origin карточки — 0 0). Тень (свой элемент в слое чанка) — тот же поворот вокруг центра карточки.
  DomBackend.prototype._cardTr = function (el) {
    const lx = el._gx, ly = el._gy, R = el._rot;
    if (!R) return 'translate(' + lx.toFixed(1) + 'px,' + ly.toFixed(1) + 'px)';
    const hw = el._lw / 2, hh = el._lh / 2;
    return 'translate(' + (lx + hw).toFixed(1) + 'px,' + (ly + hh).toFixed(1) + 'px) rotate(' + R + 'deg) translate(' + (-hw).toFixed(1) + 'px,' + (-hh).toFixed(1) + 'px)';
  };
  DomBackend.prototype._shadowTr = function (el, sh) {
    const R = el._rot;
    if (!R) return sh._trB;
    const cx = el._gx + el._lw / 2, cy = el._gy + el._lh / 2;
    return 'translate(' + cx.toFixed(1) + 'px,' + cy.toFixed(1) + 'px) rotate(' + R + 'deg) translate(' + (-cx).toFixed(1) + 'px,' + (-cy).toFixed(1) + 'px) ' + sh._trB;
  };
  // аппликатор канала rotDeg: запись только при изменении (квант 0.05°); owner — запись эффекта-хозяина. → число записей
  DomBackend.prototype._fxRot = function (el, deg, owner) {
    deg = Math.round(deg * 20) / 20;
    if (deg === 0) deg = 0;   // −0 → 0
    el._rotOwner = deg ? owner : null;
    if ((el._rot || 0) === deg || el._gx === undefined) return 0;
    el._rot = deg;
    let w = 0;
    const tr = this._cardTr(el);
    if (el._tr !== tr) { el.style.transform = tr; el._tr = tr; w++; }
    const sh = el._shadow;
    if (sh && sh._trB) { const st = this._shadowTr(el, sh); if (sh._tr !== st) { sh.style.transform = st; sh._tr = st; w++; } }
    return w;
  };
  // Отдельная обводка снаружи карточки. Размеры в экранных px: рамка
  // рисуется поверх мира и не зависит от масштаба CSS карточки.
  DomBackend.prototype._fxOutline = function (rec, card, opacity, rect, cam) {
    if (!(opacity > 0)) {
      if (!rec.outline) return 0;
      rec.outline.remove();
      rec.outline = null;
      return 1;
    }
    const gap = 2, stroke = 2, outside = gap + stroke;
    const k = cam.scale, w = (rect[2] - rect[0]) * k, h = (rect[3] - rect[1]) * k;
    let ring = rec.outline;
    if (!ring) {
      ring = rec.outline = document.createElement('div');
      ring.setAttribute('data-node-outline', '');
      this.overlayLayer.append(ring);
    }
    const scale = w / card._lw;
    const radius = [card.style.borderTopLeftRadius, card.style.borderTopRightRadius,
      card.style.borderBottomRightRadius, card.style.borderBottomLeftRadius].map(value => {
      const n = parseFloat(value);
      return n > 0 ? (n * scale + outside).toFixed(2) + 'px' : '0';
    }).join(' ');
    const x = (rect[0] - cam.x) * k - outside, y = (rect[1] - cam.y) * k - outside;
    const style = 'position:absolute;left:0;top:0;pointer-events:none;box-sizing:border-box;border:' + stroke +
      'px solid var(--eng-text);opacity:' + opacity.toFixed(3) + ';border-radius:' + radius +
      ';width:' + (w + 2 * outside).toFixed(2) + 'px;height:' + (h + 2 * outside).toFixed(2) +
      'px;transform:translate(' + x.toFixed(2) + 'px,' + y.toFixed(2) + 'px) rotate(' + (card._rot || 0) + 'deg)';
    if (ring._painted === style) return 0;
    ring._painted = style;
    ring.style.cssText = style;
    return 1;
  };
  // аппликатор канала shadowOp: множитель прозрачности тени карточки; только тёмная тема (светлая — без изменения)
  DomBackend.prototype._fxShadow = function (el, k) {
    k = k < 1 ? Math.round(k * 200) / 200 : 1;
    el._fxSh = k;
    const sh = el._shadow; if (!sh || sh._opBase == null) return 0;
    const o = this.theme === 'light' ? sh._opBase : sh._opBase * k, os = o >= 0.999 ? '' : o.toFixed(3);
    if (sh._op === os) return 0;
    sh.style.opacity = os; sh._op = os; return 1;
  };

  // вспышка элемента без заливки (GUI-скин): поверх крышки — прямоугольник белый (тёмная) / чёрный (светлая),
  // прозрачность ∝ усилению: (g − 1)·0.3, потолок 0.6 (g = 3 → 0.6)
  DomBackend.prototype._fxOverlay = function (el, g) {
    const ov = el._fxOv; if (!ov) return 0;
    const o = g > 1 ? Math.min(0.6, (g - 1) * 0.3) : 0, os = o.toFixed(3), col = this.theme === 'light' ? '#000' : '#fff';
    if (ov._o === os && ov._c === col) return 0;
    ov.style.opacity = os; ov._o = os;
    if (ov._c !== col) { ov.style.background = col; ov._c = col; }
    return 1;
  };

  // ── GUI-НОДА: СКЕВОМОРФНЫЙ СКИН (10.10.2026, канон Graph Design) ──
  // Два спрайта, оба 9-срезом (border-image: углы и кромки фиксированы, середина тянется — нода ресайзится):
  //   брусок (assets/gui/gui_back.png — node.png, обрезанный по бруску) — сзади, шире карточки на кромку;
  //   крышка (assets/gui/gui_cap.png = node_cap.png) — ровно по карточке.
  // Объём — параллакс: брусок смещается ОТ центра экрана по положению ноды на экране (в демо Graph Design — от курсора;
  // в жизни двигалась бы крышка, но интерфейс должен стоять — двигается задняя). Единицы — пиксели крышки × K
  // (cfg.guiSkinK: логических px на пиксель исходника; 0.385 — пропорции демо на пресете 240×104).
  // Вспышка — прямоугольник поверх крышки (_fxOverlay). Только LOD 0/1; дальше — обычная плашка.
  const GUI_BACK = { src: 'assets/gui/gui_back.png', W: 671, H: 303, padL: 0, padT: -1, padR: 0, padB: 1, slice: 62, mH: 6.4, mV: 15.8, maxX: 4.47, maxY: 3.72 };
  const GUI_CAP = { src: 'assets/gui/gui_cap.png', W: 655, H: 270, slice: 34, r: 30 };
  // 9-СРЕЗ ВНАХЛЁСТ (10.10.2026, автор: у border-image видны стыки): центр, 4 кромки, 4 угла — отдельные куски; кромки
  // и центр заходят под соседей на e логических px (продолжение того же линейного растяжения), углы — поверх всех.
  // Растяжение — процентами от куска (calc), поэтому ресайз ноды не переписывает ни одного куска.
  function nineHTML(S, c, e) {
    const W = S.W, H = S.H, k = S.slice, ax = [[0, k], [k, W - k], [W - k, W]], ay = [[0, k], [k, H - k], [H - k, H]];
    const pos = (i, n) => i === 0 ? 'X0:0;XS:' + c + 'px;' : i === 2 ? 'X1:0;XS:' + c + 'px;' : 'X0:' + (c - e) + 'px;X1:' + (c - e) + 'px;';
    const inner = (i, rng, N, c2) => {
      const a = rng[0], b = rng[1], span = b - a;
      if (i !== 1) return 'P:' + (-a * c2 / k).toFixed(3) + 'px;Z:' + (N * c2 / k).toFixed(3) + 'px;';
      return 'P:calc(' + e + 'px - (100% - ' + 2 * e + 'px) * ' + (a / span).toFixed(5) + ');Z:calc((100% - ' + 2 * e + 'px) * ' + (N / span).toFixed(5) + ');';
    };
    let out = '';
    const order = [[1, 1], [1, 0], [1, 2], [0, 1], [2, 1], [0, 0], [2, 0], [0, 2], [2, 2]];   // центр, кромки, углы
    for (const [ix, iy] of order) {
      const px = pos(ix).replace(/X0/g, 'left').replace(/X1/g, 'right').replace(/XS/g, 'width');
      const py = pos(iy).replace(/X0/g, 'top').replace(/X1/g, 'bottom').replace(/XS/g, 'height');
      const ix2 = inner(ix, ax[ix], W, c).replace('P:', 'left:').replace('Z:', 'width:');
      const iy2 = inner(iy, ay[iy], H, c).replace('P:', 'top:').replace('Z:', 'height:');
      if (ix === 1 && iy === 1 && S.faceVar) { out += '<div style="position:absolute;' + px + py + 'background:var(' + S.faceVar + ');"></div>'; continue; }
      out += '<div style="position:absolute;overflow:hidden;' + px + py + '">' + (S.cssVar
        ? '<div style="position:absolute;background:var(' + S.cssVar + ') 0 0 / 100% 100% no-repeat;' + ix2 + iy2 + '"></div>'
        : '<img src="' + S.src + '" alt="" draggable="false" style="position:absolute;max-width:none;' + ix2 + iy2 + '">') + '</div>';
    }
    return out;
  }
  // ВРЕМЕННО (10.10.2026, эксперимент автора «GUI-нода пошагово»): без спрайтов и без подложки, текст чёрный, фона нет.
  // Вернуть — TMP_GUI_BARE = false.
  const TMP_GUI_BARE = true;
  // СТОПКА (10.10.2026, шаг эксперимента автора): фон — N копий золотого бруска (gui_gold.png), передний — 9-срезом, растянутых по ноде без 9-среза.
  // Передний слой стоит ровно по ноде, задние смещаются параллаксом — чем дальше, тем сильнее (k/(N−1) · guiStackShiftPx).
  const GUI_GOLD = { src: 'assets/gui/gui_edge_dark.png', W: 230, H: 168, slice: 28 };   // спрайт — только кромки и углы; середина — градиент (--eng-gui-face)
  function stackHTML(CFG) {
    const N = Math.max(1, CFG.guiStackLayers | 0 || 1), S = Object.assign({}, GUI_GOLD, { cssVar: '--eng-gui-stack', faceVar: '--eng-gui-face' });
    // спрайт — по теме (--eng-gui-stack, ставит _applyTheme); углы прямые: GUI-нода — тул (решение автора), скругление 0
    const R = (CFG.guiStackRadiusPx > 0 ? +CFG.guiStackRadiusPx : 0) + 'px';
    const c = (S.slice * (CFG.guiStackK > 0 ? +CFG.guiStackK : 0.35)).toFixed(2);
    let h = '';
    // задние — первыми (ниже); тоже 9-срезом (автор 10.10.2026: при тупом растяжении грань-угол торца не совпадала с передним)
    for (let k = N - 1; k >= 1; k--)
      h += '<div data-gui-layer="' + k + '" style="position:absolute;inset:0;pointer-events:none;border-radius:' + R + ';overflow:hidden;will-change:transform;">' + nineHTML(S, +c, 1.5) + '</div>';
    // передний — на месте, по ноде, 9-срезом внахлёст (фаска не тянется)
    h += '<div data-gui-layer="0" style="position:absolute;inset:0;pointer-events:none;border-radius:' + R + ';overflow:hidden;">' + nineHTML(S, +c, 1.5) + '</div>';
    return h;
  }
  DomBackend.prototype._guiSkin = function (el, lod, m) {
    const CFG = this.cfg, K = CFG.guiSkinK > 0 ? +CFG.guiSkinK : 0.67, B = GUI_BACK, C = GUI_CAP;
    if (lod >= 2) return false;
    el.style.border = 'none'; el.style.borderRadius = '0'; el._normRad = 0; el._lrr = undefined;
    el.style.overflow = 'visible';
    this._bgSet(el, 'transparent');
    const exL = ((B.mH + B.padL) * K).toFixed(2), exR = ((B.mH + B.padR) * K).toFixed(2), eyT = ((B.mV + B.padT) * K).toFixed(2), eyB = ((B.mV + B.padB) * K).toFixed(2), bw = (B.slice * K).toFixed(2), cw = (C.slice * K).toFixed(2);
    el._chrome.innerHTML =
      (TMP_GUI_BARE ? stackHTML(CFG) : '<div data-gui-back="1" style="position:absolute;pointer-events:none;left:-' + exL + 'px;top:-' + eyT + 'px;right:-' + exR + 'px;bottom:-' + eyB + 'px;will-change:transform;">' + nineHTML(B, +bw, 1.5) + '</div>' +
      '<div style="position:absolute;pointer-events:none;inset:0;">' + nineHTML(C, +cw, 1.5) + '</div>') +
      '<div data-gui-fx="1" style="position:absolute;inset:0;pointer-events:none;border-radius:' + (TMP_GUI_BARE ? (CFG.guiStackRadiusPx > 0 ? +CFG.guiStackRadiusPx : 0) : (C.r * K).toFixed(2)) + 'px;opacity:0;background:#fff;"></div>' +
      // с содержимым (фабрика задана) — только заголовок в полосе шапки, поле ввода — дело контрола в слоте
      (this.provider
        ? (TMP_GUI_BARE ? '' : '<div data-hdr="1" style="position:absolute;left:0;right:0;top:0;height:' + (CFG.nodeHeaderPx || 16) + 'px;display:flex;align-items:center;justify-content:center;font:700 11px var(--eng-font-ui, system-ui, sans-serif);color:#2a1806;">' + esc(m.kind || 'Создать агента') + '</div>')
        : '<div style="position:absolute;inset:0;display:flex;flex-direction:column;gap:6px;padding:8px 14px 11px;">' +
          '<div style="text-align:center;font:700 12px var(--eng-font-ui, system-ui, sans-serif);color:#2a1806;">' + esc(m.kind || m.label || 'Создать агента') + '</div>' +
          (lod === 0 ? (TMP_GUI_BARE
            ? '<div style="padding:5px 9px;font:11px var(--eng-font-ui, system-ui, sans-serif);color:#1a120a;">' + esc(m.label || '') + '</div>'
            : '<div style="position:relative;flex:1;min-height:0;border-radius:8px;border:1px solid rgba(52,30,4,0.55);background:rgba(20,11,2,0.30);padding:5px 9px;font:11px var(--eng-font-ui, system-ui, sans-serif);color:rgba(244,234,218,0.94);">' + esc(m.label || '') + '</div>') : '') +
          '</div>');
    // текст содержимого — светлый в любой теме: фон GUI от темы не зависит (каскад переменных темы — на карточке)
    el.style.setProperty('--eng-text', '#1a120a'); el.style.setProperty('--eng-textdim', 'rgba(26,18,10,0.7)'); el._guiVars = true;
    el._guiOn = true;
    el._guiStack = null;
    if (TMP_GUI_BARE) { const L = el._chrome.querySelectorAll('[data-gui-layer]'), st = []; for (const d of L) { const k = +d.getAttribute('data-gui-layer'); if (k) { d._k = k; d._pt = ''; st.push(d); } } // нет задних слоёв (guiStackLayers = 1) — стопки нет: ни параллакса, ни LOD-переключения, код стопки не работает
      el._guiStack = st.length ? st : null; el._guiN = L.length; el._guiStackOn = !!el._guiStack; if (el._guiStack) this._guiStackLod(el, lod); }
    el._guiBack = TMP_GUI_BARE ? null : el._chrome.firstChild; if (el._guiBack) el._guiBack._pt = '';
    el._fxOv = el._chrome.querySelector('[data-gui-fx]'); el._fxOv._o = null; el._fxOv._c = '#fff';
    if (el._fxG > 1) this._fxOverlay(el, el._fxG);
    return true;
  };
  // LOD стопки: 0 — задние слои видны и едут; 1 — скрыты, параллакс не считается (передний 9-срез остаётся)
  DomBackend.prototype._guiStackLod = function (el, lod) { this._guiStackShow(el, lod === 0 && el._guiFadeOn !== false); };
  DomBackend.prototype._guiStackShow = function (el, on) {
    if (el._guiStackOn === on) return;
    el._guiStackOn = on;
    for (const d of el._guiStack) { d.style.display = on ? '' : 'none'; d._pt = ''; }
  };
  DomBackend.prototype._guiParallax = function (el, cam, sx, sy, sw, sh, lw) {
    const CFG = this.cfg, K = CFG.guiSkinK > 0 ? +CFG.guiSkinK : 0.67, R = CFG.guiParallaxRangePx > 0 ? +CFG.guiParallaxRangePx : 460;
    const cl = (v) => (v < -1 ? -1 : v > 1 ? 1 : v);
    const dx = cl((cam.vw / 2 - sx - sw / 2) / R), dy = cl((cam.vh / 2 - sy - sh / 2) / R);   // к центру экрана (автор: было наоборот)
    if (el._guiStack) {
      // сдвиг — ЭКРАННЫЕ px, постоянный при зуме (автор 10.10.2026): в логические — делим на масштаб карточки sw / lw
      // ГАШЕНИЕ ПРИ ОТДАЛЕНИИ (автор 10.10.2026: на отдалении резкий перескок): потолок сдвига ∝ экранной ширине ноды —
      // Ms = min(guiStackShiftPx, sw · guiStackShiftK), плавно к 0; Ms < 1 px — задние слои скрываются и не считаются
      // (гистерезис: показ снова с 1.25 px). DOM не перестраивается.
      const Ms = Math.min(CFG.guiStackShiftPx > 0 ? +CFG.guiStackShiftPx : 16, sw * (CFG.guiStackShiftK > 0 ? +CFG.guiStackShiftK : 0.02));
      const fo = el._guiFadeOn !== false ? Ms >= 1 : Ms >= 1.25;
      el._guiFadeOn = fo;
      this._guiStackShow(el, fo);
      if (!fo) return;
      const sc = lw > 0 && sw > 0 ? sw / lw : 1, M = Ms / sc, D = Math.max(1, el._guiN - 1);
      for (const d of el._guiStack) {
        const f = d._k / D, ts = 'translate(' + (dx * M * f).toFixed(2) + 'px,' + (dy * M * f).toFixed(2) + 'px)';
        if (d._pt !== ts) { d.style.transform = ts; d._pt = ts; }
      }
      return;
    }
    const t = 'translate(' + (dx * GUI_BACK.maxX * K).toFixed(2) + 'px,' + (dy * GUI_BACK.maxY * K).toFixed(2) + 'px)';
    const b = el._guiBack;
    if (b._pt !== t) { b.style.transform = t; b._pt = t; }
  };

  // --- утилиты ---
  function mix(color, amt, base) {
    // amt доли цвета поверх base (по умолчанию — фон темы) через color-mix
    // доля × --eng-mixk темы (тёмная 1 — прежний вид), потолок 100%: тема меняет контраст без перестройки DOM
    return 'color-mix(in oklab,' + (base || 'var(--eng-bg)') + ',' + color + ' min(100%, calc(var(--eng-mixk, 1) * ' + Math.round(amt * 100) + '%)))';
  }
  function esc(s) { return String(s).replace(/[&<>]/g, (c) => c === '&' ? '&amp;' : c === '<' ? '&lt;' : '&gt;'); }

  DomBackend.TMP_GUI_BARE = TMP_GUI_BARE;
  Graph.DomBackend = DomBackend;
})(window.Intergentum.graph);
