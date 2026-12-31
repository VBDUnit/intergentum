// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Reel — виртуализация ленты по якорю и окну.
// Фактическую позицию задаёт строка и её смещение внутри вьюпорта.
// Для измеренного списка тумб использует сумму высот, для холодного —
// индексы с долями внутри элементов.
// Кэш высот переживает снятие DOM и сопровождает вставки/удаления.
//
// Фазовый контракт как у Virt: мутации в apply/relax, запись в write,
// layout-чтения в measure. Единственный писатель transform окна — _pump.

import {Ticker} from './ticker.js';
import {inputPort, scrollEditable, wheelUnit} from './input.js';
import {Brakes} from './brakes.js';
import {IdSpringBank} from './id_spring_bank.js';
import {bitFill, bitAdd, bitPrefix, bitFind} from './bit.js';

const DEFAULT_ROW_PX = 40;           // первичная оценка высоты, пока ещё нечего мерить
const RO_BORDER = {box: 'border-box'};

export class Reel {
  constructor(opts) {
    this.opts       = opts;
    this._estimate = opts.estimateHeight || (() => DEFAULT_ROW_PX);
    this.host       = opts.host;
    this.renderItem = opts.renderItem;   // (i, parent) → handle {node}
    this.releaseItem= opts.releaseItem;  // (handle) → void
    // Запас окна в экранах сверху и снизу (вердикт: экран запаса на каждую
    // сторону; порог переякоривания — кромка, порог дозагрузки — раньше).
    this.padScreens = opts.padScreens === undefined ? 1 : +opts.padScreens;

    if (this.host.style.overflow !== 'hidden') this.host.style.overflow = 'hidden';

    // Окно — единственный движимый слой. Элементы внутри стоят в его
    // локальных координатах [0, winH); движется сам слой.
    const win = document.createElement('div');
    win.style.position = 'absolute';
    win.style.left = '0';
    win.style.right = '0';
    win.style.top = '0';
    win.style.willChange = 'transform';
    this.host.appendChild(win);
    this.win = win;

    this.count = 0;
    // Кэш высот строк: hpx[i] > 0 — измерено, 0 — неизвестно. _hpxN — сколько
    // строк он описывает (обычно = count). hknown/htotal — счётчик и сумма.
    this.hpx     = new Float32Array(0);
    this.htree   = new Float64Array(1);
    this._hpxN   = 0;
    this.hknown  = 0;
    this._hpxTail = false;
    // Множитель запаса от клиента (LOD 1 — 0: в DOM только видимое).
    this._padScale = 1;

    // Окно: [first..last] смонтированы, их высоты в px.
    this.first = 0;
    this.last  = -1;
    this.mounted = new Map();          // i → handle
    this.heights = new Float32Array(0); // px, ТОЛЬКО для смонтированных
    this.offsets = new Float32Array(0); // px от верха окна, накопительно
    // Теневая копия «что последний раз ЗАПИСАНО в DOM». Модель (offsets)
    // меняется в measure, а transform пишется в write следующего кадра —
    // значит между ними есть легальный разрыв в один кадр. Инвариант
    // обязан сверять DOM с ТЕМ, что в него писали, а не с ещё не
    // выложенной моделью — иначе он краснеет по построению на каждое
    // изменение высот.
    this.offsetsShown = new Float32Array(0);
    this.shownFirst = 0;
    this.shownLast  = -1;
    this._scratch = new Float32Array(0); // буфер переноса при сдвиге окна
    this.winH = 0;

    // Якорь: индекс + экранная Y его верха. Шов переякоривания обязан
    // держать эту Y неизменной (инвариант И-Ф3).
    this.anchor = 0;
    // Пиксельное смещение внутри окна: сколько px окна ушло выше кромки.
    this.winY = 0;
    this._winDirty = true;
    this._structDirty = true;
    // Позиции жителей окна грязны: transform пишется ТОЛЬКО в write
    // (_pump), как и в Virt. Без этого флага _recomputeOffsets менял бы
    // модель, не трогая DOM, и модель уезжала от картинки навсегда.
    this._posDirty = true;

    // Снэп к хвосту: прилипли — новые элементы доматывают ленту.
    this.stick = true;

    this._vh = 0;
    // Заслонки (Л-8): хозяин сообщает, сколько пикселей ленты сверху и снизу
    // закрыто чужим (поле ввода поверх, плашка, клавиатура). _vh — ВИДИМАЯ
    // высота: высота хоста минус заслонки; вся геометрия (хвост, кламп,
    // запас окна, доля тумба) считает от неё. Окно сдвинуто на верхнюю
    // заслонку, так что «верх видимого» — это winY, как и без заслонок.
    this._hostVh = 0;
    this._insetT = 0;
    this._insetB = 0;
    this._insetSnap = false;
    this._teleported = false;
    // Выгруженное состояние: ни одного жителя в DOM. Для LOD 0, где
    // лента — просто прямоугольник: таких лент на экране может быть сотни,
    // и прятать их visibility нельзя — узлы остались бы в документе.
    this.suspended = false;
    // Шов переякоривания: разница экранной Y якоря ДО и ПОСЛЕ пересборки
    // в ОДНОМ кадре. Инварианту нельзя сравнивать между кадрами: между
    // кадрами прокрутка легально сдвинула winY, и Y якоря ОБЯЗАНА
    // измениться ровно на шаг прокрутки — это не разрыв шва.
    this._seamError = 0;
    // Трасса попыток прокрутки и пересборок — кольцо на 40 записей.
    // Нужна, чтобы видеть ПОЧЕМУ лента не едет, а не гадать.
    this.trace = [];
    this.traceCap = 40;
    // Плавный доезд к хвосту. Снэп прижимает winY к maxY, и раньше это
    // было мгновенным присваиванием: новое сообщение дёргало ленту
    // скачком. Теперь скачок отдаётся пружине — один канал 'y', тот же
    // IdSpringBank, что держит возврат к кромке в дереве.
    // Пружина ВСЕГДА уступает пользователю: любой ввод её обрывает
    // (см. _cancelGlide), потому что двух писателей winY быть не может.
    this._glide = new IdSpringBank({k: opts.glideK || 0.22, eps: 0.5});
    this._gliding = false;
    // Выключатель: без него снэп мгновенный, как было.
    this.glideSnap = opts.glideSnap !== false;
    // Кадры, в которых winY двигала пружина, а не ввод. И-Ф2 обязана
    // считать это законным изменением доли, иначе полиция краснеет на
    // каждую анимацию.
    this.gliding = false;

    // Окно собрано, но ещё НЕ измерено: высоты в нём — засеянные оценки
    // от прежнего окна, значит offsets заведомо неверны. Пока флаг
    // снят, выравнивание остаётся «липким» и winY переосновывается каждый
    // раз, когда офсеты пересчитаны по ФАКТИЧЕСКИМ высотам.
    this._measuredWin = false;

    // ── ИЗМЕРЕНИЕ ПО ГРЯЗИ ──────────────────────────────────────────
    // Раньше measure читал высоту контейнера и ВСЕХ смонтированных строк
    // на каждом кадре, кто бы его ни запросил (анимация дерева, крутилка,
    // панорама графа). На 50 лентах × ~30 строк это полторы тысячи чтений
    // раскладки за кадр впустую — ровно то, ради чего либа пишется с нуля.
    // Мерил я всё потому, что высота строки может поменяться без всякого
    // сигнала: догрузилась картинка, песочница попросила другую высоту,
    // подъехал шрифт, сменилась ширина ленты, LOD.
    // Теперь сигнал есть: браузерный наблюдатель размеров сам сообщает
    // новый размер элемента ПОСЛЕ раскладки, без лишнего чтения с нашей
    // стороны. Он висит на контейнере и на каждой смонтированной строке и
    // ТОЛЬКО записывает размер и просит кадр. Писатель высот по-прежнему
    // один — фаза measure. В покое лента не делает ничего.
    //
    // Заодно наблюдатель отдаёт размер РАСКЛАДКИ, а не экранный: под
    // масштабом графа getBoundingClientRect вернул бы высоты, умноженные на
    // зум, а смещения строк живут в локальных пикселях окна — лента
    // разъехалась бы ровно в тот момент, когда граф её отдалит.
    this._pendingH = new Map();     // узел → высота из наблюдателя
    // Последняя ПРИНЯТАЯ высота — на УЗЛЕ, а не в ячейке окна. Ячейки
    // heights[k] адресуются относительно first, и пересборка/сдвиг окна их
    // перекладывает. Пока measure перемерял всё каждый кадр, любое
    // рассогласование k само исцелялось; по грязи — нет: наблюдатель шлёт
    // размер только при ИЗМЕНЕНИИ, и строка, чья ячейка после пересборки
    // получила чужое значение или засев оценкой, держала бы ложь вечно
    // (залипшее «И-Ф1 i=5 dH=60» после смены LOD). Высота принадлежит узлу —
    // при каждой пересборке ячейки восстанавливаются из узлов.
    this._nodeH = new WeakMap();
    this._nodeBlockInset = new WeakMap(); // разница между border-box и content-box из того же замера
    this._awaiting = new Set();     // узлы, чей первый размер ещё не пришёл
    this._hostDirty = true;
    this._ro = (typeof ResizeObserver === 'function')
      ? new ResizeObserver((entries) => this._onResize(entries))
      : null;
    if (this._ro) this._ro.observe(this.host);

    this._unregWrite   = Ticker.register('write',   () => this._pump());
    this._unregMeasure = Ticker.register('measure', () => this._measure());

    // Перетаскивание файлов на ленту — ПО УМОЛЧАНИЮ ВЫКЛ. Лента ничего НЕ
    // обрабатывает: показывает «сюда можно бросить» и отдаёт файлы наружу.
    // Куда их девать (переадресовать в поле ввода) — решает фронтенд, не мы.
    if (opts.dnd) this._wireDnd();

    // ── ПОЛИТИКА ВВОДА: лента НЕ решает сама, а спрашивает ─────────
    // Лента живёт в ноде графа, а граф таскается мышью и зумится колесом.
    // Если лента безусловно гасит колесо — пользователь крутит над нодой,
    // ждёт зума, а получает прокрутку сообщений. Поэтому всё, что может
    // сцепиться с графом, вынесено в настройки — будет чем подкрутить
    // при стыковке, а не придётся переписывать либу.
    //
    //   wheelMode:
    //     'own'      — лента всегда берёт колесо (одиночная лента во вкладке)
    //     'edge'     — берёт, пока есть куда крутить; дошла до края — отдаёт
    //                  выше (поведение вложенных областей, привычное глазу)
    //     'ctrl-out' — без Ctrl крутит лента, с Ctrl уходит графу (зум)
    //     'never'    — лента колесо не трогает вовсе, крутится скроллбаром
    //   claimWheel(e) / claimPointer(e) — полный контроль: граф решает по
    //     своему состоянию (идёт ли жест, каков масштаб, активна ли нода).
    //     Вернул false — лента событие не берёт и НЕ гасит.
    //   minScale — ниже этого масштаба лента ввод не берёт вовсе: на мелком
    //     зуме нода — плашка, прокрутка внутри бессмысленна, а случайные
    //     перехваты вредны. Масштаб сообщает граф через setScale().
    //   wheelStep — множитель шага колеса (разные мыши дают разные deltaY).
    this.input = Object.assign({
      wheelMode: 'own',
      wheelStep: 1,
      minScale: 0,
      claimWheel: null,
      claimPointer: null,
    }, opts.input || {});
    this._scale = 1;
    this._wireWheel(opts);
  }

  // ── Заслонки (Л-8) ──────────────────────────────────────────
  // setInsets({top, bottom}, {pin}) — px, закрытые сверху/снизу. Только
  // переданные ключи меняются. Поведение:
  //   прижаты к хвосту — хвост ЕДЕТ ВМЕСТЕ С КРОМКОЙ заслонки, без пружины
  //     (заслонку двигает хозяин, хоть каждый кадр — лента идёт за ней точно,
  //     последнее сообщение не ныряет под поле ввода);
  //   читают историю — pin: 'bottom' (по умолчанию) держит у видимого низа то,
  //     что там было (как мессенджер при открытии клавиатуры); 'top' — держит
  //     верх, низ просто закрывается.
  // Чтений раскладки здесь нет: высота хоста — из кэша measure.
  setInsets(o, opt) {
    if (!o) return;
    const num = (v, cur) => (v == null ? cur : Math.max(0, +v || 0));
    const T = num(o.top, this._insetT), B = num(o.bottom, this._insetB);
    if (T === this._insetT && B === this._insetB) return;
    const pin = opt && opt.pin === 'top' ? 'top' : 'bottom';
    const stuck = this.stick && !this.pauseStick;
    const vhOld = this._vh;
    this._insetT = T; this._insetB = B;
    if (this._hostVh > 0) {
      const vh = Math.max(0, this._hostVh - T - B);
      if (!stuck && pin === 'bottom') {
        // winY' = winY + (vhOld − vh): видимый низ остаётся на том же контенте.
        // Выравнивание переводится в keep от ТЕКУЩЕЙ экранной Y якоря (после
        // телепорта оно ещё 'start' до первого замера) и сдвигается на d;
        // winY пишем тоже — пересборка окна снимает шов с него.
        const ak = this.anchor - this.first;
        if (this._anchorAlign !== 'end' && ak >= 0 && ak <= this.last - this.first) {
          this._cancelGlide();
          const d = vhOld - vh;
          this._anchorScreenY = this.offsets[ak] - this.winY - d;
          this._anchorAlign = 'keep';
          this.winY += d;
        }
      }
      this._vh = vh;
    } else {
      this._hostDirty = true;
    }
    if (stuck) this._insetSnap = true;
    this._winDirty = true;
    this._structDirty = true;
    Ticker.request();
  }
  get insets() { return {top: this._insetT, bottom: this._insetB}; }
  get visibleHeight() { return this._vh; }

  // Отсечение строки видимой областью в локальных CSS-пикселях.
  itemViewport(index) {
    if (this._vh <= 0 || index < this.first || index > this.last) return null;
    const k = index - this.first;
    const rowHeight = this.heights[k];
    const y = this.offsets[k] - this.winY;
    if (y >= this._vh || y + rowHeight <= 0) return null;
    const item = this.mounted.get(index);
    const node = item?.node || item;
    const blockInset = this._nodeBlockInset.get(node);
    return {
      clipTop: Math.max(0, -y),
      clipBottom: Math.max(0, y + rowHeight - this._vh),
      rowHeight,
      contentHeight: blockInset === undefined ? undefined : this._nodeH.get(node) - blockInset,
      viewHeight: this._vh,
    };
  }


  // Масштаб от графа. Тот же канал, что у IframeHost.setViewport: лента
  // не читает чужую матрицу и не трогает layout — ей говорят.
  setScale(s) { this._scale = +s || 1; }

  // Можно ли брать этот ввод. Общая точка для колеса, тумба и жестов:
  // одна политика, а не три разных условия в трёх местах.
  claims(kind, e) {
    if (this._scale < this.input.minScale) return false;
    const cb = kind === 'wheel' ? this.input.claimWheel : this.input.claimPointer;
    if (cb && cb(e, this) === false) return false;
    return true;
  }

  canScroll(dy) {
    if (!this.count || this.suspended || !dy) return false;
    if (dy < 0) return this.first > 0 || this.winY > 0.5;
    return this.last < this.count - 1 || this.winY < this.winH - this._vh - 0.5;
  }

  _wireWheel({lineHeight, beforeScroll}) {
    const onWheel = (e) => {
      const m = this.input.wheelMode;
      if (e.defaultPrevented || this.suspended || m === 'never' || !this.claims('wheel', e)) return false;
      if (m === 'ctrl-out' && (e.ctrlKey || e.metaKey)) return false;
      if (scrollEditable(e)) return true;
      const dy = e.deltaY * wheelUnit(e, lineHeight?.() || 16, this._vh) * (this.input.wheelStep || 1);
      if (!dy || (m === 'edge' && !this.canScroll(dy))) return false;
      e.preventDefault?.();
      if (beforeScroll?.(e) !== false) this.scrollBy(dy);
      return true;
    };
    const surface = inputPort(this.host.ownerDocument)?.register(this.host, {observe: true, wheel: onWheel});
    this.host.addEventListener('wheel', onWheel, {passive: false});
    this._wheelOff = () => {
      surface?.close();
      this.host.removeEventListener('wheel', onWheel);
    };
  }

  _wireDnd() {
    const hasFiles = (dt) => !!dt && Array.prototype.indexOf.call(dt.types || [], 'Files') >= 0;
    // Лента НЕ претендует на перетаскивание внутри редактируемого поля: в строке
    // правки живёт композер, и его собственный перенос атомов — его дело.
    const foreign = (e) => {
      const t = e.target;
      return !!(t && t.closest && t.closest('[contenteditable="true"]'));
    };
    let depth = 0;
    const enter = (e) => {
      if (foreign(e) || !hasFiles(e.dataTransfer)) return;
      depth++;
      this.host.dataset.drop = '';
      if (this.opts.onFilesDragEnter) this.opts.onFilesDragEnter(e);
    };
    // Гасить на КАЖДОМ dragover, иначе drop не придёт. Ни одного касания
    // DOM здесь: событие летит с частотой кадров.
    const over = (e) => {
      if (foreign(e) || !hasFiles(e.dataTransfer)) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
    };
    // dragleave врёт на дочерних узлах — считаем входы/выходы.
    const leave = (e) => {
      if (foreign(e) || !hasFiles(e.dataTransfer)) return;
      if (--depth > 0) return;
      depth = 0;
      delete this.host.dataset.drop;
      if (this.opts.onFilesDragLeave) this.opts.onFilesDragLeave(e);
    };
    const drop = (e) => {
      if (foreign(e)) return;
      const dt = e.dataTransfer;
      if (!dt) return;
      let raw = dt.files && dt.files.length ? Array.prototype.slice.call(dt.files) : [];
      if (!raw.length && dt.items) {
        raw = Array.prototype.filter.call(dt.items, (it) => it.kind === 'file')
          .map((it) => it.getAsFile()).filter(Boolean);
      }
      // Гасим дефолт на ЛЮБОМ файловом сбросе: иначе браузер вставит имя
      // файла текстом (или уйдёт открывать его вместо страницы).
      if (!hasFiles(dt) && !raw.length) return;
      e.preventDefault();
      depth = 0;
      delete this.host.dataset.drop;
      const list = raw.filter((f) => f.size > 0 || f.type);
      if (this.opts.onFilesDrop) this.opts.onFilesDrop(list, e);
    };
    this.host.addEventListener('dragenter', enter);
    this.host.addEventListener('dragover',  over);
    this.host.addEventListener('dragleave', leave);
    this.host.addEventListener('drop',      drop);
    this._dnd = {enter, over, leave, drop};
  }

  // Освобождение жителя окна: снять наблюдение ДО возврата в пул, иначе
  // узел, уехавший к другой ленте, продолжит слать размеры сюда.
  _rel(h) {
    const node = h && (h.node || h);
    if (node && this._ro) {
      this._ro.unobserve(node);
      this._pendingH.delete(node);
      this._awaiting.delete(node);
    }
    // Узел уходит в пул и вернётся с ДРУГИМ содержимым — его прошлая высота
    // ничего не значит. Новый размер принесёт первое наблюдение.
    if (node) {
      this._nodeH.delete(node);
      this._nodeBlockInset.delete(node);
    }
    this.releaseItem(h);
  }

  _watch(node) {
    if (!this._ro) return;
    this._awaiting.add(node);
    // border-box: высота строки — с её отступами (зазор до соседа живёт в
    // padding). По умолчанию наблюдатель смотрит content-box и молчит, когда
    // меняется только padding — так отвалилась шапка развёрнутой группы
    // (нижний зазор плашки снят, а высота строки осталась старой, Л-39).
    this._ro.observe(node, RO_BORDER);   // первый размер наблюдатель шлёт сам
  }

  // Л-18: колбэк наблюдателя — после раскладки, до отрисовки. Высоты строк
  // применяются ЗДЕСЬ, позиции пишутся сразу: этот кадр уже рисуется с
  // настоящими высотами (раньше — следующим кадром тикера, а этот —
  // по оценкам). Пишутся только transform — раскладку они не грязнят.
  // Окно здесь не пересобирается (новые узлы в колбэке наблюдателя дали бы
  // «loop completed with undelivered notifications») — это следующим кадром.
  _onResize(entries) {
    let any = false, rows = false;
    for (const e of entries) {
      if (e.target === this.host) {
        this._hostVhRO = this.host.clientHeight;   // в колбэке — без принуждения
        this._hostDirty = true; any = true; continue;
      }
      const b = e.borderBoxSize && e.borderBoxSize[0];
      const hh = b ? b.blockSize : e.target.offsetHeight;
      this._pendingH.set(e.target, hh);
      this._nodeBlockInset.set(e.target, Math.max(0, hh - e.contentRect.height));
      any = rows = true;
    }
    if (rows && !this.suspended) {
      this._measure();
      const sd = this._structDirty;
      this._structDirty = false;
      this._pump(true);
      this._structDirty = sd;
    }
    if (any) Ticker.request();
  }

  // Смонтировать окно СЕЙЧАС (пробуждение, смена LOD): строки появляются в
  // этом кадре, высоты им даст наблюдатель до отрисовки. Не звать из
  // колбэка ResizeObserver.
  flushNow() {
    if (this.suspended || !this._structDirty) return;
    this._pump();
  }

  destroy() {
    if (this._ro) { this._ro.disconnect(); this._ro = null; }
    if (this._wheelOff) { this._wheelOff(); this._wheelOff = null; }
    const d = this._dnd;
    if (d) {
      this.host.removeEventListener('dragenter', d.enter);
      this.host.removeEventListener('dragover',  d.over);
      this.host.removeEventListener('dragleave', d.leave);
      this.host.removeEventListener('drop',      d.drop);
      this._dnd = null;
    }
    for (const h of this.mounted.values()) this._rel(h);
    this.mounted.clear();
    this._unregWrite();
    this._unregMeasure();
    if (this.win.parentNode) this.win.parentNode.removeChild(this.win);
  }

  // ── Модель ────────────────────────────────────────────────────
  setCount(n) {
    n = n | 0;
    // Кэш высот следует за числом строк. Вставки/удаления в середине клиент
    // сообщает applyInsert/applyRemove (тогда _hpxN уже = n). Рост в хвост —
    // только по заявке expectTail(): необъяснённая смена числа строк значит,
    // что индексы сдвинулись неизвестно где, и чужие высоты хуже незнания.
    if (n !== this._hpxN) {
      if (!this._hpxTail) this._hpxClear();
      this._hpxResize(n);
    }
    this._hpxTail = false;
    this.count = n;
    if (this.anchor > n - 1) this.anchor = Math.max(0, n - 1);
    this._structDirty = true;
    Ticker.request();
  }

  // Индексы прежних строк в новой проекции. Жители перемещаются вычислением
  // координат, с сохранением подключённых DOM-узлов.
  reconcileRows(count, indices, dirty = new Set(), preferred) {
    const moved = indices.some((next, old) => next !== old);
    if (!moved && count === this.count && !dirty.size) return;
    const view = this.captureView();
    const fraction = this.fraction();
    let next = preferred >= 0 ? preferred : indices[view.row], screenY = view.screenY;
    if (moved && !view.stick && indices[view.row] === undefined) {
      // Prefer a surviving visible neighbour at its own screen position.
      const forward = indices.findIndex((i, old) => old >= view.row && i !== undefined);
      if (!(next >= 0)) next = forward >= 0 ? indices[forward] :
        indices.slice(0, view.row).reverse().find(i => i !== undefined);
      const old = next === undefined ? -1 : indices.indexOf(next);
      if (old >= this.first && old <= this.last && old >= 0) {
        const k = old - this.first;
        const y = this.offsets[k] - this.winY;
        screenY = y < this._vh && y + this.heights[k] > 0 ? y : 0;
      } else screenY = Math.max(0, Math.min(this._vh, screenY));
    }
    if (moved) {
      const heights = new Float32Array(count);
      const mounted = new Map();
      for (let old = 0; old < indices.length; old++) {
        const next = indices[old];
        const h = this.mounted.get(old);
        if (next === undefined) {
          if (h) this._rel(h);
        } else {
          heights[next] = this.hpx[old];
          if (h) {
            (h.node || h).dataset.ridx = String(next);
            mounted.set(next, h);
          }
        }
      }
      this.mounted = mounted;
      this._hpxCap(count);
      this.hpx.fill(0);
      this.hpx.set(heights);
      this._hpxN = count;
      this._hpxRebuild();
      this.first = 0;
      this.last = -1;
      this._cancelGlide();
    }
    this.expectTail();
    this.setCount(count);
    for (const i of dirty) this.forgetRow(i);
    if (!count) {
      this._point = null;
      this._rankPart = null;
      return;
    }
    if (view.stick && (moved || this.last < 0 || this.last < count - 2)) {
      this.scrollToEnd();
    } else if (moved) {
      if (next === undefined) this.scrollToRank(fraction * (count - 1));
      else this.restoreView({...view, row: next, screenY, point: indices[view.row] === next ? view.point : null});
    }
  }

  // Выгрузить/вернуть жителей. Состояние ленты (якорь, winY, высоты) живёт
  // в модели, не в DOM, поэтому возврат восстанавливает точно то же место.
  setSuspended(on) {
    on = !!on;
    if (this.suspended === on) return;
    this.suspended = on;
    this._hostDirty = true;
    if (on) {
      for (const h of this.mounted.values()) this._rel(h);
      this.mounted.clear();
      this.heights.fill(0);
      this.shownLast = -1;
      this._measuredWin = false;
      this.win.style.transform = 'translateY(' + this._insetT.toFixed(1) + 'px)';
    } else {
      this._anchorAlign = 'keep';
      this._structDirty = true;
      this._winDirty = true;
      this._wakeSnap = true;
    }
    Ticker.request();
  }

  // Перемонтировать один элемент окна. Нужно для правила «грязность строки
  // включает смену верхнего соседа»: вставка между двумя сообщениями одного
  // автора меняет шапку у нижнего, хотя сам он не менялся.
  // Перерисовка содержимого — НЕ «высота неизвестна» (Л-40, письмо gui).
  // Прежний замер остаётся в силе — и в окне (heights), и в кэше (hpx), —
  // пока наблюдатель не пришлёт новый: новый житель засевается им же
  // (_rebuildWindow берёт hpx), окно и тумб не дёргаются на кадр оценки.
  // Раньше высота забывалась: кадр по среднему — лента прыгала у низа/якоря,
  // тумб менял высоту. Забывают только структурные события (applyInsert/
  // applyRemove, relayout, invalidateAll, forgetHeights).
  invalidateRow(i) {
    const h = this.mounted.get(i);
    if (!h) return;
    this._rel(h);
    this.mounted.delete(i);
    this._structDirty = true;
    Ticker.request();
  }

  // СТРУКТУРНЫЙ СДВИГ. Обязателен при вставке/удалении строк: без него
  // смонтированные строки сохраняют СТАРЫЕ индексы, а содержимое под ними
  // уезжает — в окне живёт чужой житель, появляются дубли в соседних
  // слотах, а окно схлопывается (измеренные высоты тоже принадлежат не тем
  // строкам). Это третий рецидив ошибки, дважды чинившейся в дереве
  // (remap при прунинге и в setItems), и он подтверждает НЕЛЬЗЯ-7:
  // индекс сам по себе не адресует содержимое, его надо сопровождать.
  //
  // Вставка ниже окна ничего не требует — поэтому добавление в хвост
  // (основная нагрузка ленты) остаётся бесплатным.
  //
  // Клиент вызывает ДО setCount — индекс в СТАРОМ пространстве строк.
  // Имя повелительное: это ОПЕРАЦИЯ («примени вставку к окну»), а не
  // обработчик события «вставили там-то».
  applyInsert(at, n) {
    at = at | 0; n = (n | 0) || 1;
    this._hpxInsert(at, n);
    if (this.last < this.first) return;             // окно пусто
    if (at > this.last) return;                     // ниже окна — не наше дело
    // Вставка выше окна: всё окно целиком едет на n вниз, состав тот же —
    // перекладываем ключи mounted и сдвигаем границы, ничего не пересобирая.
    if (at <= this.first) {
      const next = new Map();
      for (const [i, h] of this.mounted) {
        const node = h.node || h;
        node.dataset.ridx = String(i + n);
        next.set(i + n, h);
      }
      this.mounted = next;
      this.first += n;
      this.last  += n;
      this.anchor += n;
      this._structDirty = true;
      Ticker.request();
      return;
    }
    // Вставка ВНУТРЬ окна: ниже точки всё сдвинулось, а сама новая строка
    // ещё не смонтирована. Сдвигаем только хвост, верх окна остаётся как есть.
    const next = new Map();
    for (const [i, h] of this.mounted) {
      if (i < at) { next.set(i, h); continue; }
      const node = h.node || h;
      node.dataset.ridx = String(i + n);
      next.set(i + n, h);
    }
    this.mounted = next;
    this.last += n;
    if (this.anchor >= at) this.anchor += n;
    // Измеренные высоты хвоста тоже сдвигаются; освободившиеся места
    // обнуляем — _rebuildWindow смонтирует и измерит их заново.
    const k0 = at - this.first;
    const cnt = this.last - this.first + 1;
    if (this.heights.length < cnt) {
      const nh = new Float32Array(Math.max(16, cnt * 2));
      nh.set(this.heights.subarray(0, Math.min(this.heights.length, cnt)));
      this.heights = nh;
      this.offsets = new Float32Array(nh.length);
    }
    for (let k = cnt - 1; k >= k0 + n; k--) this.heights[k] = this.heights[k - n];
    for (let k = k0; k < k0 + n && k < cnt; k++) this.heights[k] = 0;
    this._structDirty = true;
    Ticker.request();
  }

  // Симметрично: удаление n строк с позиции at (старое пространство).
  applyRemove(at, n) {
    at = at | 0; n = (n | 0) || 1;
    this._hpxRemove(at, n);
    if (this.last < this.first) return;
    if (at > this.last) return;
    // Удалённые жители окна освобождаются, остальные перенумеруются.
    const next = new Map();
    for (const [i, h] of this.mounted) {
      if (i < at) { next.set(i, h); continue; }
      if (i < at + n) { this._rel(h); continue; }
      const node = h.node || h;
      node.dataset.ridx = String(i - n);
      next.set(i - n, h);
    }
    this.mounted = next;
    if (at <= this.first) {
      const cut = Math.min(n, this.first - at);
      this.first = Math.max(0, this.first - cut);
    }
    this.last = Math.max(this.first - 1, this.last - n);
    if (this.anchor >= at + n) this.anchor -= n;
    else if (this.anchor >= at) this.anchor = at;
    // Высоты после удаления доверять нельзя — перемерим окно.
    this.heights.fill(0);
    this._measuredWin = false;
    this._structDirty = true;
    Ticker.request();
  }

  // Смена ШИРИНЫ ленты (Л-17). Строки НЕ снимаются: invalidateAll отдавал
  // их в пул, а пересобирал только следующим кадром тикера — браузер
  // успевал нарисовать пустую ленту; новые строки получали высоты-оценки,
  // прижатая лента ехала к ложному хвосту пружиной, а следующий кадр
  // (настоящие высоты) уводил её на экраны, пока пружина не довозила назад.
  // На каждом пикселе ресайза.
  //
  // Зовёт клиент из колбэка СВОЕГО ResizeObserver — после раскладки, до
  // отрисовки. Наблюдатель Reel создан раньше, поэтому его колбэк в этом
  // кадре уже отработал: новые высоты строк лежат в _pendingH (точные,
  // borderBox). Строки без записи свою высоту не меняли. read: true — DOM
  // сменили ПОСЛЕ раскладки (клиент переключил узкий режим) — высоты читаются
  // заново; точные значения наблюдатель всё равно пришлёт следом.
  // Позиция: прижаты — хвост у кромки без пружины; иначе якорь остаётся на
  // своей экранной Y. Позиции пишутся сразу — эта же отрисовка уже верная.
  relayout(opt) {
    if (this.suspended || this.mounted.size === 0 || !this._ro) { this.invalidateAll(); return; }
    const read = !!(opt && opt.read);
    const n = this.last - this.first + 1;
    const ak = this.anchor - this.first;
    const screenY = (ak >= 0 && ak < n) ? this.offsets[ak] - this.winY : (this._anchorScreenY || 0);
    this._cancelGlide();
    this._hostDirty = false;
    this._hostVh = this.host.clientHeight;
    this._vh = Math.max(0, this._hostVh - this._insetT - this._insetB);
    // Ширина сменилась — высоты вне окна устарели. Окно перезапишет своё
    // в _recomputeOffsets ниже.
    this._hpxClear();
    for (const [i, h] of this.mounted) {
      const node = h.node || h;
      const k = i - this.first;
      if (k < 0 || k >= n) continue;
      let hh;
      if (read) hh = node.offsetHeight;
      else {
        hh = this._pendingH.get(node);
        if (hh === undefined) continue;
      }
      this._pendingH.delete(node);
      this._awaiting.delete(node);
      this._nodeH.set(node, hh);
      this.heights[k] = hh;
    }
    if (ak >= 0 && ak < n) {
      this._anchorAlign = 'keep';
      this._anchorScreenY = screenY;
      this._resolvePoint();
    }
    // Прижаты — снэп к хвосту без пружины (тот же флаг, что у заслонки).
    if (this.stick && !this.pauseStick && this.last >= this.count - 1) this._insetSnap = true;
    this._recomputeOffsets();
    const wantPad = this._vh * 0.5 * Math.min(1, this._padScale);
    if ((this.winH - (this.winY + this._vh) < wantPad && this.last < this.count - 1) ||
        (this.winY < wantPad && this.first > 0)) this._structDirty = true;
    // Записать сейчас, но окно НЕ пересобирать: новые строки в колбэке
    // наблюдателя дали бы «loop completed with undelivered notifications».
    // Догрузка краёв — следующим кадром, за кромкой видимого.
    const sd = this._structDirty;
    this._structDirty = false;
    this._pump();
    this._structDirty = sd;
    Ticker.request();
  }

  // Клиент сейчас поменяет вид строк на месте (LOD, тема) — высоты придут от
  // наблюдателя в этом же кадре. Держать то, что на экране: у хвоста — хвост
  // у кромки без пружины, иначе якорь на своей экранной Y.
  holdPosition() {
    const n = this.last - this.first + 1;
    const ak = this.anchor - this.first;
    if (this._gliding) this._cancelGlide();
    if (ak >= 0 && ak < n) {
      this._anchorScreenY = this.offsets[ak] - this.winY;
      this._anchorAlign = 'keep';
    }
    if (this.stick && !this.pauseStick && this.last >= this.count - 1) this._insetSnap = true;
  }

  // Инвалидировать всё окно: высоты стали ложью (тема, смена набора).
  // Якорь и его экранная Y сохраняются. Смена ширины — relayout.
  invalidateAll() {
    for (const h of this.mounted.values()) this._rel(h);
    this.mounted.clear();
    this.heights.fill(0);
    this._hpxClear();
    this._measuredWin = false;
    this._anchorAlign = 'keep';
    this._structDirty = true;
    Ticker.request();
  }

  // Полнота замеров определяет доступность пиксельной шкалы.
  isExact() { return this.count > 0 && this._hpxFull(); }
  _hpxFull() { return this._hpxN === this.count && this.hknown >= this.count; }
  _pxAbove() { return bitPrefix(this.htree, this.first - 1); }

  pxTotal() { return bitPrefix(this.htree, this.count - 1); }
  pxPosition() {
    return Math.max(0, Math.min(this._pxAbove() + this.winY, this.pxRange()));
  }
  pxRange() { return Math.max(0, this.pxTotal() - this._vh); }
  // Logical position within the mounted window, including progress through a tall row.
  rankAt(y) {
    if (this.last < this.first) return 0;
    if (y >= this.winH) return this.last + 1;
    let lo = 0, hi = this.last - this.first;
    while (lo < hi) {
      const mid = Math.ceil((lo + hi) / 2);
      if (this.offsets[mid] <= y) lo = mid; else hi = mid - 1;
    }
    const within = Math.max(0, y - this.offsets[lo]);
    return this.first + lo + Math.min(1, within / (this.heights[lo] || 1));
  }

  scrollMetrics(exact = this.isExact()) {
    if (exact) return {total: this.pxTotal(), viewport: this._vh, value: this.pxPosition()};
    const value = this.rankAt(this.winY);
    return {total: this.count, viewport: this.rankAt(this.winY + this._vh) - value, value};
  }

  scrollToRank(value) {
    if (!this.count) return;
    const rank = Math.max(0, Math.min(this.count - 1e-8, value));
    const i = Math.floor(rank);
    const h = this.hpx[i] || this._estimate(i);
    this.beginReading(i);
    this.anchorAt(i, -(rank - i) * h);
    this._rankPart = rank - i;
  }

  fraction() {
    const {total, viewport, value} = this.scrollMetrics();
    return total > viewport ? value / (total - viewport) : 0;
  }

  _tr(what, extra) {
    const r = {
      t: Math.floor(performance.now()), what,
      winY: +this.winY.toFixed(1), winH: +this.winH.toFixed(1),
      maxY: +Math.max(0, this.winH - this._vh).toFixed(1), vh: this._vh,
      first: this.first, last: this.last, anchor: this.anchor, count: this.count,
      align: this._anchorAlign, sd: !!this._structDirty, mw: !!this._measuredWin,
    };
    if (extra) Object.assign(r, extra);
    this.trace.push(r);
    if (this.trace.length > this.traceCap) this.trace.shift();
  }

  traceText() {
    return this.trace.map(r =>
      `${r.t} ${r.what} winY=${r.winY}/${r.maxY} winH=${r.winH} vh=${r.vh} ` +
      `w=[${r.first}..${r.last}] a=${r.anchor} align=${r.align}` +
      (r.sd ? ' SD' : '') + (r.mw ? '' : ' !mw') +
      (r.dy !== undefined ? ` dy=${r.dy}` : '') +
      (r.over !== undefined ? ` over=${r.over}` : '') +
      (r.act !== undefined ? ` →${r.act}` : '')
    ).join('\n');
  }

  // Прокрутка на dy пикселей внутри окна. Выход за кромку — переякоривание
  // (синхронно, в этом же кадре: контент уже в DOM, мерить есть что).
  // Поставить якорь на строку k, удержав её экранную Y. Нужно, когда клиент
  // ПЕРЕПРОЕЦИРОВАЛ модель (свернул/развернул группу) и индексы строк
  // сдвинулись: без этого якорь остался бы на прежнем индексе, где теперь
  // живёт другая строка.
  beginReading(row, target) {
    this._cancelGlide();
    this.stick = false;
    if (row >= this.first && row <= this.last) {
      this.anchorAt(row, this.offsets[row - this.first] - this.winY);
      if (target) this._point = this.mounted.get(row)?.capturePoint?.(0, target);
    }
  }

  anchorAt(k, screenY) {
    if (this.count === 0) return;
    if (k < 0) k = 0; else if (k > this.count - 1) k = this.count - 1;
    this._point = null;
    this._rankPart = null;
    this.anchor = k;
    this._anchorScreenY = screenY || 0;
    this._anchorAlign = 'keep';
    this._structDirty = true;
    Ticker.request();
  }

  // Снимок позиции для договора жизненного цикла (l1/lifecycle.js).
  // Индекс — СТРОКИ: клиент переводит его в id сообщения сам, потому что
  // после возвращения индексы могут быть другими (вставки, сжатие).
  //   {row, screenY, stick}
  captureView() {
    if (this.count === 0) return {row: 0, screenY: 0, stick: true};
    const k = this.anchor - this.first;
    const screenY = (k >= 0 && k <= this.last - this.first)
      ? this.offsets[k] - this.winY
      : (this._anchorScreenY || 0);
    return {row: this.anchor, point: this._point && {...this._point}, screenY: +screenY.toFixed(1), stick: !!this.stick};
  }

  // Обратное: был прижат к хвосту — к хвосту, иначе строку на ту же высоту.
  restoreView(v) {
    if (!v || this.count === 0) return;
    if (v.stick) { this.scrollToEnd(); return; }
    this.stick = false;
    this.anchorAt(v.row | 0, +v.screenY || 0);
    this._point = v.point && {...v.point};
  }

  // Прервать доезд: пользователь взял управление. Позиция остаётся там,
  // где пружина её оставила — никаких прыжков к цели.
  _cancelGlide() {
    if (!this._gliding) return;
    this._glide.release('y');
    this._gliding = false;
    this.gliding = false;
  }

  // Пустить winY к цели пружиной. Вызывается только из _recomputeOffsets,
  // где живёт вся геометрия.
  _glideTo(target) {
    if (Math.abs(target - this.winY) < 0.5) { this._cancelGlide(); this.winY = target; return; }
    if (!this._gliding) {
      this._glide.ensure('y', this.winY);
      this._gliding = true;
    }
    this._glide.setTarget('y', target);
    Ticker.request();
  }

  // Тик пружины доезда. Клиент дёргает из relax своего каркаса — как
  // TreeAnim в дереве. Возвращает true, пока едет.
  tickGlide() {
    if (!this._gliding) return false;
    const active = this._glide.tick();
    this.gliding = true;
    this.winY = this._glide.current('y');
    this._winDirty = true;
    if (!active) {
      this.winY = this._glide.target('y');
      this._glide.release('y');
      this._gliding = false;
    }
    // Окно могло исчерпаться, пока едем — пересобрать границы.
    this._clampAndReanchor();
    return active;
  }

  scrollTouch(dy) {
    if (dy < 0 && this.first === 0 && this.winY <= 0) return false;
    if (dy > 0 && this.last >= this.count - 1 && this.winY >= this.winH - this.visibleHeight) return false;
    this.scrollBy(dy);
    return true;
  }

  scrollBy(dy) {
    this._cancelGlide();
    const y0 = this.winY;
    this.winY += dy;
    // Флик колесом может заказать сдвиг больший, чем всё окно. Доехать
    // туда переякориванием нельзя в принципе: контента между старой и
    // новой позицией в DOM нет, мерить нечем — окно сдвигалось бы на пару
    // элементов за кадр и не успевало за колесом: лента «заклинивает»
    // и дёргается вверх-вниз, а якорь шатается между двумя индексами.
    // Промах больше экрана — телепорт по оценке (тот же ход, что в
    // просмотрщике огромного файла: прыгнул — прочитал вокруг нового места).
    const maxY = Math.max(0, this.winH - this._vh);
    let over = 0;
    if (this.winY > maxY && this.last < this.count - 1) over = this.winY - maxY;
    else if (this.winY < 0 && this.first > 0)           over = this.winY;
    if (Math.abs(over) > this._vh && this._vh > 0) {
      const n = this.last - this.first + 1;
      const avg = (n > 0 && this.winH > 0) ? this.winH / n : DEFAULT_ROW_PX;
      const di = Math.round(over / avg);
      this._tr('wheel', {dy, over: +over.toFixed(1), act: 'teleport ' + di});
      this.teleportTo(this.anchor + di, 'start');
      this._updateStick();
      Ticker.request();
      return;
    }
    this._clampAndReanchor();
    this._tr('wheel', {dy, over: +over.toFixed(1),
                       act: (this.winY === y0 ? 'СТОП' : 'ok')});
    this._winDirty = true;
    this._updateStick();
    Ticker.request();
  }

  scrollToFraction(f) {
    if (this.isExact()) { this.scrollToPixel(f * this.pxRange()); return; }
    if (f >= 1) { this.scrollToEnd(); return; }
    const {total, viewport} = this.scrollMetrics(false);
    this.scrollToRank(f * Math.max(0, total - viewport));
  }

  // Обратное отображение той же суммы, что рисует бегунок. Пиксели
  // внутри окна имеют фактическую геометрию, за окном цель — строка
  // и смещение внутри неё из кэша/оценки.
  scrollToPixel(y) {
    if (!this.count || !Number.isFinite(y)) return;
    this._cancelGlide();
    const range = this.pxRange();
    const Y = Math.max(0, Math.min(range, y));
    if (range > 0 && Y >= range && this.last < this.count - 1) { this.scrollToEnd(); return; }
    if (Math.abs(Y - this.pxPosition()) < 0.001) return;
    const local = Y - this._pxAbove();
    if ((local >= 0 || this.first === 0) && (local < this.winH || this.last >= this.count - 1)) {
      this.winY = local;
      this._clampAndReanchor();
      this._updateStick();
      this._winDirty = true;
    } else {
      const idx = Math.min(bitFind(this.htree, Y), this.count - 1);
      this.anchorAt(idx, bitPrefix(this.htree, idx - 1) - Y);
      this._teleported = true;
      this.stick = false;
    }
    Ticker.request();
  }

  // Телепорт: снести окно и собрать заново вокруг idx.
  teleportTo(idx, align) {
    if (this.count === 0) return;
    if (idx < 0) idx = 0; else if (idx > this.count - 1) idx = this.count - 1;
    this._point = null;
    this._rankPart = null;
    this.anchor = idx;
    this._cancelGlide();
    this.stick = false;
    this._anchorAlign = align || 'start';
    this._anchorScreenY = undefined;
    this._structDirty = true;
    this._teleported = true;
    Ticker.request();
  }

  scrollToEnd() {
    this.teleportTo(this.count - 1, 'end');
    this.stick = true;
  }

  _updateStick() {
    // Правка сообщения приостанавливает снэп: иначе пришедшее сообщение
    // увезёт ленту от открытого редактора (§19 п.11).
    if (this.pauseStick) { this.stick = false; return; }
    // «Прилипли» = последний элемент смонтирован и мы у дна окна.
    // Пока пружина едет К ДНУ, winY ещё в пути — и без этого случая stick
    // сбрасывался посреди доезда (пересборка окна дёргает _updateStick),
    // так что СЛЕДУЮЩЕЕ сообщение ленту уже не доматывало: анимация сама
    // же ломала снэп. Отсюда «работает в 10% случаев» — везло, когда
    // сообщение приходило после сходимости.
    if (this._gliding && this.last >= this.count - 1 &&
        Math.abs(this._glide.target('y') - Math.max(0, this.winH - this._vh)) < 1) {
      this.stick = true;
      return;
    }
    const atEnd = this.count > 0 && this._awaiting.size === 0 && this.last === this.count - 1 &&
                  this.winY >= this.winH - this._vh - 2;
    this.stick = atEnd;
  }

  // Переякоривание: якорь становится тем элементом, чей верх ближе всего
  // к верхней кромке вьюпорта, а winY пересчитывается так, чтобы его
  // экранная Y не изменилась. Это тот же шов, что заморозка в дереве.
  _clampAndReanchor() {
    this._point = null;
    this._rankPart = null;
    const maxY = Math.max(0, this.winH - this._vh);
    let needStruct = false;
    if (this.winY < 0) {
      if (this.first > 0) needStruct = true; else this.winY = 0;
    } else if (this.winY > maxY) {
      if (this.last < this.count - 1) needStruct = true; else this.winY = maxY;
    }
    // Якорь — элемент под верхней кромкой; ищем по локальным офсетам.
    const n = this.last - this.first + 1;
    if (n > 0) {
      let lo = 0, hi = n - 1, k = 0;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (this.offsets[mid] <= this.winY) { k = mid; lo = mid + 1; }
        else hi = mid - 1;
      }
      this.anchor = this.first + k;
      // Экранная Y якоря — то, что обязано выжить через переякоривание.
      this._anchorScreenY = this.offsets[k] - this.winY;
      this._anchorAlign = 'keep';
    }
    if (needStruct) this._structDirty = true;
  }

  // ── Кэш высот строк (Л-38) ────────────────────────────────────
  setPadScale(k) {
    k = +k; if (!(k >= 0)) k = 1;
    if (k === this._padScale) return;
    this._padScale = k;
    this._structDirty = true;
    Ticker.request();
  }
  // Клиент: содержимое строки ВНЕ окна сменилось — замера не будет, пока она
  // не вернётся в окно; прежняя высота устарела → оценка (тумб — оценочный).
  // Для жителя окна не нужно: invalidateRow держит старый замер до нового.
  forgetRow(i) { if (!this.mounted.has(i)) this._hpxForget(i); }
  // Клиент: следующий setCount меняет только хвост (дозапись) — кэш сохранить.
  expectTail() { this._hpxTail = true; }
  // Клиент перестроил строки так, что индексы не сопровождаются — забыть всё.
  forgetHeights() { this._hpxClear(); }
  _hpxCap(n) {
    if (this.hpx.length >= n) return;
    const cap = Math.max(64, n * 2);
    const nh = new Float32Array(cap);
    nh.set(this.hpx.subarray(0, this._hpxN));
    this.hpx = nh;
    this.htree = new Float64Array(cap + 1);
    bitFill(this.htree, this.hpx, DEFAULT_ROW_PX);
  }
  // Пересобрать BIT и счётчики по hpx[0.._hpxN). O(ёмкость), без аллокаций —
  // только на структурных событиях (вставка/удаление в середине).
  _hpxRebuild() {
    bitFill(this.htree, this.hpx, DEFAULT_ROW_PX);
    let known = 0;
    for (let i = 0; i < this._hpxN; i++) if (this.hpx[i] > 0) known++;
    this.hknown = known;
  }
  _hpxResize(n) {
    if (n > this._hpxN) {
      // Рост хвоста: новые строки неизвестны, префиксная сумма уже содержит оценку для новых строк.
      this._hpxCap(n);
      this.hpx.fill(0, this._hpxN, n);
      this._hpxN = n;
    } else {
      for (let i = n; i < this._hpxN; i++) {
        const v = this.hpx[i];
        if (v > 0) { bitAdd(this.htree, i, DEFAULT_ROW_PX - v); this.hknown--; this.hpx[i] = 0; }
      }
      this._hpxN = n;
    }
  }
  _hpxInsert(at, n) {
    if (at < 0) at = 0;
    if (at >= this._hpxN) { this._hpxResize(this._hpxN + n); return; }
    this._hpxCap(this._hpxN + n);
    this.hpx.copyWithin(at + n, at, this._hpxN);
    this.hpx.fill(0, at, at + n);
    this._hpxN += n;
    this._hpxRebuild();
  }
  _hpxRemove(at, n) {
    if (at < 0 || at >= this._hpxN) return;
    if (at + n > this._hpxN) n = this._hpxN - at;
    this.hpx.copyWithin(at, at + n, this._hpxN);
    this.hpx.fill(0, this._hpxN - n, this._hpxN);
    this._hpxN -= n;
    this._hpxRebuild();
  }
  _hpxForget(i) {
    if (i < 0 || i >= this._hpxN) return;
    const v = this.hpx[i];
    if (v <= 0) return;
    this.hpx[i] = 0;
    bitAdd(this.htree, i, DEFAULT_ROW_PX - v);
    this.hknown--;
  }
  _hpxClear() {
    if (this.hknown === 0) return;
    this.hpx.fill(0, 0, this._hpxN);
    bitFill(this.htree, this.hpx, DEFAULT_ROW_PX);
    this.hknown = 0;
  }
  // Окно → кэш: ИЗМЕРЕННЫЕ высоты жителей. O(окно), без аллокаций.
  // Л-39: в heights[] лежат и оценки (засев средним до первого наблюдения),
  // а в кэш — только замер. Признак замера — _nodeH: пишется на наблюдении,
  // стирается при возврате узла в пул. Иначе оценка считалась известной
  // высотой: тумб «точный» по средним, а на пересборке окна (драг тумба —
  // каждый кадр) кэш качался между средним и замером — высота тумба скакала,
  // перевод доли в пиксель промахивался.
  _hpxSyncWindow(n) {
    if (this._hpxN !== this.count) return;
    const f = this.first, hp = this.hpx;
    for (let k = 0; k < n; k++) {
      const i = f + k;
      if (i >= this._hpxN) break;
      const m = this.mounted.get(i);
      if (!m) continue;
      const h = this._nodeH.get(m.node || m);
      if (!(h > 0)) continue;
      const old = hp[i];
      if (Math.abs(h - old) <= 0.05) continue;
      if (old === 0) this.hknown++;
      hp[i] = h;
      bitAdd(this.htree, i, hp[i] - (old || DEFAULT_ROW_PX));
    }
  }

  // ── Фазы ──────────────────────────────────────────────────────
  _measure() {
    if (this.suspended) return;
    // Без наблюдателя (очень старый движок) — прежний честный путь.
    if (!this._ro) { this._measureAll(); return; }
    if (this._hostDirty) {
      this._hostDirty = false;
      // Высота хоста — от наблюдателя (Л-18); чтение — только до его первого ответа.
      this._hostVh = this._hostVhRO !== undefined ? this._hostVhRO : this.host.clientHeight;
      const vh = Math.max(0, this._hostVh - this._insetT - this._insetB);
      if (vh !== this._vh) { this._vh = vh; this._structDirty = true; Ticker.request(); }
    }
    if (!this.stick && this._point == null && this._rankPart == null &&
        !this._structDirty && !this._winDirty && !this._pendingH.size && this._anchorScreenY < -1) {
      const h = this.mounted.get(this.anchor);
      this._point = h?.capturePoint?.(-this._anchorScreenY + 1) || false;
    }
    if (this._pendingH.size === 0) {
      // Ничего не менялось. Окно считается измеренным, когда пришли
      // первые размеры всех жителей.
      if (this._awaiting.size === 0 && this.mounted.size) { this._measuredWin = true; this._wakeSnap = false; }
      return;
    }
    // Проснулись у хвоста: оценки → факт приходят первыми замерами, и хвост
    // ставится на кромку сразу, без пружины (иначе кадр-два доезда).
    const wakeSnap = this._wakeSnap && this.stick && !this.pauseStick && !this._insetSnap;
    if (wakeSnap) this._insetSnap = true;
    let changed = false;
    for (const [node, hh] of this._pendingH) {
      this._awaiting.delete(node);
      this._nodeH.set(node, hh);
      const i = +node.dataset.ridx;
      if (this.mounted.get(i) == null) continue;
      const mh = this.mounted.get(i);
      if ((mh.node || mh) !== node) continue;
      const k = i - this.first;
      if (k < 0 || k >= this.heights.length) continue;
      if (i === this.anchor && this._resolvePoint()) changed = true;
      if (Math.abs(this.heights[k] - hh) > 0.05) { this.heights[k] = hh; changed = true; }
    }
    this._pendingH.clear();
    if (changed) this._afterHeights();
    else this._hpxSyncWindow(this.last - this.first + 1);  // замер мог совпасть с оценкой
    if (wakeSnap) this._insetSnap = false;   // только свой флаг: заслонка ставит его сама
    if (this._awaiting.size === 0) { this._measuredWin = true; this._wakeSnap = false; }
  }

  // Резервный путь: мерить всё окно. Только когда наблюдателя нет.
  _resolvePoint() {
    if (this.stick || !this._point) return;
    const top = this.mounted.get(this.anchor)?.pointOffset?.(this._point);
    if (!Number.isFinite(top)) { this._point = null; return; }
    const delta = this._point.top - top;
    this._anchorScreenY += delta;
    this._point.top = top;
    return Math.abs(delta) > 0.05;
  }

  _measureAll() {
    this._hostVh = this.host.clientHeight;
    const vh = Math.max(0, this._hostVh - this._insetT - this._insetB);
    if (vh !== this._vh) { this._vh = vh; this._structDirty = true; Ticker.request(); }
    if (this.mounted.size === 0) return;
    let changed = false;
    for (const [i, h] of this.mounted) {
      const node = h.node || h;
      const hh = node.offsetHeight;
      this._nodeH.set(node, hh);
      const k = i - this.first;
      if (k < 0 || k >= this.heights.length) continue;
      if (i === this.anchor && this._resolvePoint()) changed = true;
      if (Math.abs(this.heights[k] - hh) > 0.05) { this.heights[k] = hh; changed = true; }
    }
    if (changed) this._afterHeights();
    else this._hpxSyncWindow(this.last - this.first + 1);
    this._measuredWin = true;
  }

  _afterHeights() {
    this._recomputeOffsets();
    // Пересборка границ — ТОЛЬКО когда окно перестало держать запас
    // вокруг вьюпорта. Безусловная пересборка на любое изменение высот
    // давала вечный 2-цикл: засев оценкой → замер факта → пересборка.
    const wantPad = this._vh * 0.5 * Math.min(1, this._padScale);
    const below = this.winH - (this.winY + this._vh);
    const above = this.winY;
    if ((this.winH < this._vh && this.first > 0) ||
        (below < wantPad && this.last < this.count - 1) ||
        (above < wantPad && this.first > 0)) {
      this._structDirty = true;
    }
    Ticker.request();
  }

  _recomputeOffsets(previousAnchorOffset) {
    // Снэп к хвосту: были прижаты ДО пересчёта — останемся прижатыми
    // после. Стрим растит высоту последнего сообщения, и без этого хвост
    // уползал бы из-под кромки.
    const stickBefore = this.stick && this.last >= this.count - 1;
    // Пока пружина едет, цель — хвост, и переосновывать winY по якорю
    // нельзя: это два писателя одной величины.
    const glidingNow = this._gliding;
    const n = this.last - this.first + 1;
    const ak0 = this.anchor - this.first;
    const anchorOffOld = previousAnchorOffset === undefined
      ? (ak0 >= 0 && ak0 < n ? this.offsets[ak0] : null) : previousAnchorOffset;
    let acc = 0;
    for (let k = 0; k < n; k++) { this.offsets[k] = acc; acc += this.heights[k]; }
    this.winH = acc;
    this._hpxSyncWindow(n);
    // Офсеты сменились → трансформы жителей устарели. Перепишет write.
    this._posDirty = true;
    // Переоснование winY после смены офсетов — для ВСЕХ трёх режимов,
    // а не только 'keep'. Причина: сразу после телепорта высоты новых
    // жителей — оценки для неизмеренных строк, т.е. offsets врут, и winY,
    // выставленный по ним, промахивался на разницу оценки и факта (до
    // четверти вьюпорта, причём величина зависела от того, где был
    // пользователь ДО прыжка). Инварианты этого не ловили: модель и DOM
    // были согласованы, неверна была сама модель.
    const ak = this.anchor - this.first;
    // Заслонка сдвинулась, а мы у хвоста: идём за кромкой точно, без пружины.
    const insetSnap = this._insetSnap;
    this._insetSnap = false;
    if (glidingNow && insetSnap) this._cancelGlide();
    if (glidingNow && !insetSnap) {
      // Пружина ведёт — уточняем цель под новую высоту окна. Но сначала
      // переносим ТЕКУЩУЮ позицию пружины на сдвиг якоря: строки выше него
      // сменили высоту (оценка → факт), и без переноса winY остался бы в
      // старых координатах — лента скакала бы на сумму разниц (экраны), а
      // пружина потом довозила назад.
      if (anchorOffOld != null) {
        const d = this.offsets[ak0] - anchorOffOld;
        if (Math.abs(d) > 0.05) {
          this.winY += d;
          this._glide.setImmediate('y', this.winY);
          this._winDirty = true;
        }
      }
      this._glide.setTarget('y', Math.max(0, this.winH - this._vh));
      this._posDirty = true;
      this._seamIntentional = true;
      return;
    }
    if (!this.stick && this._rankPart != null && ak >= 0 && ak < n) {
      this._anchorScreenY = -this._rankPart * this.heights[ak];
      if (this.hpx[this.anchor]) this._rankPart = null;
    }
    if (this._anchorAlign === 'end') {
      this.winY = Math.max(0, this.winH - this._vh);
    } else if (this._anchorAlign === 'keep' && this._anchorScreenY !== undefined) {
      if (ak >= 0 && ak < n) this.winY = this.offsets[ak] - this._anchorScreenY;
    } else if (ak >= 0 && ak < n) {
      this.winY = this.offsets[ak];   // 'start'
    }
    const maxY = Math.max(0, this.winH - this._vh);
    const wanted = this.winY;
    if (this.winY < 0) this.winY = 0; else if (this.winY > maxY) this.winY = maxY;
    if (stickBefore) {
      // Прижаты к хвосту. Доезжаем пружиной, а не скачком — но только
      // если разрыв заметен и мы не в телепорте (там позиция задана
      // намеренно и анимировать нечего).
      const gap = maxY - this.winY;
      // Плавный доезд к хвосту — ДЕКОР: полезен, но смысла не несёт.
      // Под тормозами прыгаем сразу: пружина требует кадров каждый тик,
      // а именно кадров и не хватает.
      if (this.glideSnap && Brakes.canDecor() && !this._teleported && !insetSnap &&
          gap > 0.5 && gap < this._vh * 2) {
        this._glideTo(maxY);
      } else {
        this._cancelGlide();
        this.winY = maxY;
      }
    }
    // Кламп съел поправку режима keep — значит удержать якорь на месте
    // физически невозможно (упёрлись в границу окна). Тогда якорь
    // ПЕРЕВЫВОДИМ из склампленного winY, и шов считается намеренным.
    // Без этого поправка терялась каждый кадр, и _seamError не сходился
    // к нулю никогда.
    this._seamIntentional = false;
    if (this._measuredWin && Math.abs(this.winY - wanted) > 0.5) {
      this._seamIntentional = true;
      let lo = 0, hi = n - 1, kk = 0;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (this.offsets[mid] <= this.winY) { kk = mid; lo = mid + 1; }
        else hi = mid - 1;
      }
      this._point = null;
      this._rankPart = null;
      this.anchor = this.first + kk;
      this._anchorScreenY = this.offsets[kk] - this.winY;
      this._anchorAlign = 'keep';
    }
    // Как только окно измерено фактически — выравнивание «застывает» в keep,
    // чтобы дальнейшая прокрутка не возвращала к цели телепорта.
    if (this._measuredWin && this._anchorAlign !== 'keep' && ak >= 0 && ak < n) {
      this._anchorScreenY = this.offsets[ak] - this.winY;
      this._anchorAlign = 'keep';
    }
    this._winDirty = true;
  }

  _pump(measuredRows = false) {
    if (this._structDirty) { this._structDirty = false; this._rebuildWindow(); }
    const painted = this._posDirty || this._winDirty;
    // Единственный писатель transform жителей окна — здесь.
    if (this._posDirty) {
      this._posDirty = false;
      const n = this.last - this.first + 1;
      if (this.offsetsShown.length < n) this.offsetsShown = new Float32Array(Math.max(16, n * 2));
      for (const [i, h] of this.mounted) {
        const node = h.node || h;
        const k = i - this.first;
        if (k < 0 || k >= this.offsets.length) continue;
        node.style.transform = 'translateY(' + this.offsets[k].toFixed(1) + 'px)';
      }
      // Тень обновляется РЯДОМ с записью — одним движением.
      for (let k = 0; k < n; k++) this.offsetsShown[k] = this.offsets[k];
      this.shownFirst = this.first;
      this.shownLast  = this.last;
    }
    if (this._winDirty) {
      this._winDirty = false;
      this.win.style.transform = 'translateY(' + (this._insetT - this.winY).toFixed(1) + 'px)';
    }
    if (painted || measuredRows) this.opts.onViewportChange?.();
  }

  // Собрать окно вокруг якоря: экран запаса сверху и снизу.
  // Оценка «сколько элементов в экран» берётся из уже измеренного окна
  // (средняя высота), на первом кадре — из estimate.
  _rebuildWindow() {
    if (this.suspended) return;
    // Экранная Y якоря ДО пересборки — вторая точка шва.
    const alignAtEntry = this._anchorAlign;
    const akOld = this.anchor - this.first;
    const seamBefore = (this.last >= this.first && akOld >= 0 && akOld < this.offsets.length)
      ? this.offsets[akOld] - this.winY : null;
    if (this.count === 0) {
      for (const h of this.mounted.values()) this._rel(h);
      this.mounted.clear();
      this.first = 0; this.last = -1; this.winH = 0; this.winY = 0;
      return;
    }
    const vh = this._vh || 1;
    const oldFirst = this.first, oldLast = this.last;

    // Границы окна считаются ПИКСЕЛЯМИ от якоря, а НЕ количеством
    // элементов. Оценка «perScreen штук в экране» врёт всегда, когда один
    // элемент сам больше экрана: якорь законно стоит на месте (winY всё
    // ещё внутри него), значит last не двигается, maxY не растёт, и кламп
    // упирает ленту в невидимую стену — ровно то, что показала трасса:
    // пересборка выдавала то же окно [328..333] и тот же якорь 330.
    // Для границ окна используем измерения жителей, затем кэш и подсказку клиента.
    const heightAt = (i) => {
      const k = i - oldFirst;
      if (oldLast >= oldFirst && k >= 0 && k <= oldLast - oldFirst && this.heights[k] > 0) {
        return this.heights[k];
      }
      if (i < this._hpxN && this.hpx[i] > 0) return this.hpx[i];
      return this._estimate(i);
    };
    // За кадр можно добавить до 200 новых строк с каждой стороны. Уже
    // смонтированные жители не расходуют бюджет следующего добора.
    const capDown = Math.max(this.anchor, oldLast) + 200;
    const capUp = Math.min(this.anchor, oldLast < oldFirst ? this.anchor : oldFirst) - 200;
    // ТОРМОЗА: запас окна — первое, чем можно пожертвовать под нагрузкой.
    // Он нужен, чтобы прокрутка не показывала пустоту на кромке, но когда кадр
    // и так не укладывается, лишние смонтированные строки — чистый убыток:
    // каждая стоит и измерения, и стилей. На уровне 2 запас почти обнуляется:
    // лучше мелькнувшая пустота на краю, чем стоячий кадр.
    const padK = Brakes.level === 0 ? 1 : (Brakes.level === 1 ? 0.5 : 0.15);
    const padPx = vh * this.padScreens * padK * this._padScale;
    // Интервал экрана относительно верха якоря. Запас добавляется с обеих
    // сторон интервала. Если снизу достигли конца ленты, экран смещается вверх.
    const anchorH = heightAt(this.anchor);
    let top = alignAtEntry === 'end' ? anchorH - vh : -(this._anchorScreenY || 0);
    const needDown = top + vh + padPx;
    let last = this.anchor, accDown = anchorH;
    while (last < this.count - 1 && accDown < needDown && last < capDown) {
      accDown += heightAt(++last);
    }
    if (last === this.count - 1) top = Math.min(top, accDown - vh);
    const needUp = padPx - top;
    let first = this.anchor, accUp = 0;
    while (first > 0 && accUp < needUp && first > capUp) {
      first--;
      accUp += heightAt(first);
    }
    if (first < 0) first = 0;
    if (last > this.count - 1) last = this.count - 1;
    // Отпустить ушедших, смонтировать пришедших. Пул — у клиента.
    for (const [i, h] of this.mounted) {
      if (i < first || i > last) { this._rel(h); this.mounted.delete(i); }
    }
    const n = last - first + 1;
    if (this.heights.length < n) {
      const cap = Math.max(16, n * 2);
      const nh = new Float32Array(cap); nh.set(this.heights);
      this.heights = nh;
      this.offsets = new Float32Array(cap);
      this._scratch = new Float32Array(cap);
    }

    // Перенос высот на новые ЛОКАЛЬНЫЕ индексы. heights[] индексируется
    // как i−first, и при сдвиге окна высота прежнего жителя досталась бы
    // новому и считалась измеренной — кадр жил бы с чужими высотами.
    const lo = Math.max(first, oldFirst);
    const hi = Math.min(last, oldLast);
    if (oldLast >= oldFirst && hi >= lo) {
      const sc = this._scratch;
      for (let i = lo; i <= hi; i++) sc[i - lo] = this.heights[i - oldFirst];
      this.heights.fill(0, 0, n);
      for (let i = lo; i <= hi; i++) this.heights[i - first] = sc[i - lo];
    } else {
      this.heights.fill(0, 0, n);
    }

    this.first = first;
    this.last  = last;
    // Новое окно ещё не измерено, если в нём появились новые жители.
    if (first !== oldFirst || last !== oldLast) this._measuredWin = false;
    for (let i = first; i <= last; i++) {
      let h = this.mounted.get(i);
      if (!h) {
        h = this.renderItem(i, this.win);
        this.mounted.set(i, h);
        this._watch(h.node || h);
      }
      const node = h.node || h;
      node.style.position = 'absolute';
      node.style.left = '0';
      node.style.right = '0';
      node.dataset.ridx = String(i);
      // Высоту элемента Reel не пишет, а ЧИТАЕТ в measure — отличие от
      // Virt, где высоту диктует модель. Здесь модель высоты не знает.
      // Истина о высоте — на узле. Есть принятая — ставим её, даже если
      // ячейка уже чем-то заполнена (пересборка могла переложить в неё
      // значение соседа). Нет — засев оценкой до первого наблюдения.
      // Л-39: до первого наблюдения — высота из кэша строк, и только если
      // её нет — среднее. Раньше всегда среднее, и оно затирало в кэше
      // настоящую высоту (см. _hpxSyncWindow).
      const known = this._nodeH.get(node);
      if (known !== undefined) this.heights[i - first] = known;
      else if (i < this._hpxN && this.hpx[i] > 0) this.heights[i - first] = this.hpx[i];
      else if (this.heights[i - first] === 0) this.heights[i - first] = this._estimate(i);
    }
    this._recomputeOffsets(seamBefore === null ? null : seamBefore + this.winY);
    // Шов: сравниваем в ОДНОМ кадре и только для 'keep': телепорт и
    // выравнивание к краю сдвигают якорь сознательно.
    const akNew = this.anchor - this.first;
    const seamAfter = (akNew >= 0 && akNew < this.offsets.length)
      ? this.offsets[akNew] - this.winY : null;
    this._seamError = (alignAtEntry === 'keep' && !this._seamIntentional &&
                       seamBefore !== null && seamAfter !== null)
      ? Math.abs(seamAfter - seamBefore) : 0;
    // Флаг телепорта снимает тот, кто телепорт исполнил, а не инвариант:
    // телепорт заказан в кадре k, а окно пересобирается в write кадра k+1 —
    // если снимать в инварианте, освобождение опаздывает на кадр и разрыв
    // доли попадает в проверку уже без индульгенции.
    this._teleportGrace = this._teleported ? 2 : Math.max(0, (this._teleportGrace | 0) - 1);
    this._teleported = false;
    this._tr('rebuild', {act: 'seam=' + this._seamError.toFixed(1)});
  }
}
