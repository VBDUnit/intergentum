// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРЕДСТАВЛЕНИЕ «ГРАФ» — адаптер движка графа.

   - Движок без своего цикла (autoRun: false) и без демо-мира (startScenario: false); ведут его глобальные часы:
     tick → привязка к модели применяет накопленное → engine.frame(now); nextDueMs → engine.idleState(now).dueInMs.
     Невидимый граф кадров не просит; изменения модели при этом копятся и применятся при показе.
   - Мир графа строится из зеркала модели (graph-binding.js); содержимое нод — node-content.js.
   - Шина: наведение и выделение — {kind: 'activity', id: id активности}; двойной щелчок по ноде — 'open'.
     Смена приоритетной ноды (любое взаимодействие с ней в графе) → выделение её активности.
     Из шины: наведение из другого представления → подсветка ноды; выделение из другого представления → нода
     приоритетная, если видна (isVisible); 'open' из другого представления → перелёт камеры к ноде (двойной щелчок
     в дереве).
   - Команды из шины (кнопки graph-commands.js): «общий план» → engine.flyTo([]); «упорядочить всё» →
     engine.arrange(false) (цели = чистая укладка), и как только движок исполнил это в своём тике (frame вернул
     true), — общий план уже по новым целям.
   - Режиссёр включается вручную (director.js). При выключенном режиссёре камера один раз перелетает к первому
     дочернему агенту (first-agent-camera.js). Касание камеры человеком отменяет автоматику, поэтому перелёты по командам
     интерфейса идут через одну дверь — userFly (сообщает хозяину камеры camera-owner.js, что камеру двинул человек).
   - Тема движка следует теме приложения; фон приложения берётся из палитры движка (Graph.THEMES, onThemeApplied),
     поэтому панели и граф всегда одного цвета.
   - Шрифты движка — шрифты либы (CSS-переменные --eng-font-*, стили .graph-host).
   - Ассеты движка — из vendor/engine/assets (cfg.assetsBase).

   Чужой код: движок в vendor/engine, механику не трогаем. Все ручки — vendor/engine/API_RU.md. */

import { Clock } from '../../core/clock.js';
import { Bus } from '../../core/bus.js';
import { Theme } from '../../core/theme.js';
import { createGraphBinding, HOLD_ANIMATION_MS } from './graph-binding.js';
import { createNodeHighlight } from './node-highlight.js';
import { createAttention } from './attention.js';
import { createLoopEffects } from './loop-effects.js';
import { createSound } from './sound.js';
import { createCaptions } from './caption.js';
import { flySecTo } from './fly.js';
import { createLinksLayer } from './links-layer.js';
import { installLinkDraw } from './link-draw.js';
import { installNodeContent } from './node-content.js';
import { GRAPH_OVERVIEW, GRAPH_ARRANGE, GRAPH_ORIENT, GRAPH_ORIENTATION, GRAPH_HOLD_ANIMATION, GRAPH_DIRECTOR, GRAPH_DIRECTOR_ON, GRAPH_STORY, GRAPH_STORY_ON, savedOrientation, saveOrientation } from './graph-commands.js';
import { createCameraOwner } from './camera-owner.js';
import { createDirector } from './director.js';
import { createFirstAgentCamera } from './first-agent-camera.js';
import { captureWindowCamera, restoreWindowCamera } from './window-camera.js';
import { GraphRec } from './graph-rec.js';
import { createInView } from './in-view.js';
import { installDropTarget } from './drop-target.js';
import { createFileDrop } from './file-drop.js';
import { installHiddenSync } from './hidden-sync.js';
import { installVbdMark } from '../../app/vbd-mark.js';
import { placeNavHint } from './nav-hint.js';
import { installGraphZoom } from './key-zoom.js';
import { createModuleLines } from './commentary/module-lines.js';

const FROM = 'graph';
const pointerKey = e => typeof e?.pointerId === 'object' ? e.pointerId : null;
const ASSETS = 'vendor/engine/assets/';

export function createGraphView(params, ctx) {
  const Graph = window.Intergentum.graph;
  if (!Graph || !Graph.createEngine) throw new Error('[graph] движок не загружен (vendor/engine, классические скрипты до модулей)');
  const mirror = ctx && ctx.mirror;

  let highlight = null;
  let attention = null, captions = null, sound = null, loopEffects = null;
  let holdTimer = 0;   // погашенная анимация (setScrubbing) — до него
  let engine = null, binding = null, content = null, linksLayer = null, linkDraw = null, offClock = null, offBus = [], visible = false;
  let zoom = null, vbd = null, surface = null, overlay = null, frame = null, theses = null;
  let inView = null, dropTarget = null, hiddenSync = null, cam = null, director = null, firstAgent = null, offDirClock = null;
  let overviewAfterTick = false;     // «упорядочить всё»: общий план — после тика, в котором движок пересчитал цели
  const startsWithBackend = mirror?.sourceCfg?.kind === 'backend';
  let initialFramingPending = startsWithBackend;
  let initialCamera = ctx.initialCamera, awaitingCameraPaint = false;

  function applyPalette(palette) {
    if (palette && palette.bg) document.documentElement.style.setProperty('--app-bg', palette.bg);
  }

  function finishInitialFraming() {
    initialFramingPending = false;
    initialCamera = null;
  }

  return {
    mount(container) {
      frame = container;
      frame.classList.add('graph-host');
      const host = surface = document.createElement('div');
      host.className = 'graph-surface';
      overlay = document.createElement('div');
      overlay.className = 'graph-controls';
      frame.append(host, overlay);
      engine = Graph.createEngine({
        inputPort: ctx.inputPort,
        autoRun: false,
        startScenario: false,
        // жизнью тел управляет модель (патч 3): движок не растворяет бусины, не каскадит смерти комнат, пин-бессмертия нет
        hostLifecycle: true,
        // debugMode — модальное окно-«сирена» движка на перенос начала координат: в приложении не нужно
        config: Object.assign({ debugHud: false, debugMode: false, accessValidator: false, assetsBase: ASSETS,
          overlayLiveActivityLinks: true, cameraStartOnGui: !startsWithBackend }, params.config || {}),
      });
      engine.onThemeApplied = (name, palette) => applyPalette(palette);
      engine.attach(host);
      vbd = installVbdMark(overlay, mirror);
      placeNavHint(host, mirror);       // подсказка навигации в левом нижнем углу графа
      zoom = installGraphZoom(engine, overlay);
      GraphRec.attach(engine);   // запись движений движка — прибор консоли «Запись»
      frame.__graph = { engine, get binding() { return binding; }, get highlight() { return highlight; }, get links() { return linksLayer; }, get hiddenSync() { return hiddenSync; }, get director() { return director; } };   // для отладки из консоли браузера
      engine.setTheme(Theme.get());
      applyPalette(engine.getTheme().palette);
      offBus.push(Theme.watch((name) => { engine.setTheme(name); engine.wakeUpDude(); Clock.wake(); }));

      if (engine.overlay) {
        // связи: 'link' — стрелки сообщений; 'link2' — через стену комнаты, штрихи вдвое длиннее
        // (С-9; perMin/perMax — той же пропорции); 'wait' — ожидание, сплошная (С-3: штрих / зазор = 1e9)
        const ATLAS = 'assets/overlay/line-d/line-d-atlas.json', base = { blurM: 0.5, shadow: { frame: 18 } };
        engine.overlay.loadDashStyle('link', ATLAS, base).catch((e) => console.warn('[graph] стиль пунктира не загрузился:', e));
        engine.overlay.loadDashStyle('link2', ATLAS, { ...base, pxPerDash: 80, perMin: 50.6, perMax: 125.6 })
          .catch((e) => console.warn('[graph] стиль межкомнатной связи не загрузился:', e));
        engine.overlay.loadDashStyle('wait', ATLAS, { ...base, dashGap: 1e9 }).catch((e) => console.warn('[graph] стиль ожидания не загрузился:', e));
        // Часы у ноды ожидающего тула стоят прямо при любом направлении линии.
        engine.overlay.loadHead('clock', 'assets/overlay/head/clock.json', { upright: true })
          .catch((e) => console.warn('[graph] часы на линии ожидания не загрузились:', e));
      }

      // Человек взялся за граф — одна дверь (camera-owner.js): камера (ввод в движке, команды интерфейса) и ноды (нажал на
      // карточку, колесо над ней, ввод в поле ноды); автоматика камеры уступает
      cam = createCameraOwner(engine, host);
      offBus.push(cam.onUser((kind) => { if (kind === 'nav') finishInitialFraming(); }));
      // Перелёт по команде человека в интерфейсе — одна дверь: автоматика камеры выключается (камеру взял человек).
      // ids пусто — общий план; sec не задано — время движка по умолчанию.
      const userFly = (ids, sec, opts) => {
        cam.userMoved();
        engine.flyTo(ids, sec, opts);
        engine.wakeUpDude();
        Clock.wake();
      };

      if (mirror) {
        binding = createGraphBinding(engine, mirror, ctx.colors);
        highlight = createNodeHighlight(engine, binding, mirror, FROM);   // подсветка извне и маркер открытых настроек
        captions = createCaptions(engine, binding, mirror);               // заголовок и заливка шапки по мете (gui.caption_*)
        attention = createAttention(engine, binding, mirror);             // внимание к ноде (тул set_attention): мигание и значок у края
        loopEffects = createLoopEffects(engine, binding, mirror, { wake: () => { engine.wakeUpDude(); Clock.wake(); } });
        sound = createSound({ engine, mirror, host, feeds: ctx.feeds });   // звук работы системы (Д-40; проба на стенде)
        content = installNodeContent(engine, mirror, { feeds: ctx.feeds, commands: ctx.commands, reach: ctx.reach, links: ctx.links, panel: ctx.panel, windowClock: ctx.windowClock, clipIcon: ASSETS + 'gui/clip.svg' });
        inView = createInView(engine);   // кто в кадре — один хозяин события движка: линии связей и цель перетаскивания
        if (ctx.links && engine.overlay) linksLayer = createLinksLayer(engine, binding, mirror, ctx.links, host, userFly, inView);   // связи
        // бросок на ноду (движок — Д-34): элемент палитры; файлы из ОС — вложениями в поле ввода ноды (file-drop.js)
        const files = ctx.feeds && ctx.feeds.uploads ? createFileDrop({ mirror, content, panel: ctx.panel }) : null;
        if (ctx.palettes || files) dropTarget = installDropTarget({ engine, host, mirror, visible: () => visible, binding, inView, content, palettes: ctx.palettes, files, wake: () => { engine.wakeUpDude(); Clock.wake(); } });
        if (linksLayer) linkDraw = installLinkDraw({ engine, host, binding, mirror, links: ctx.links, layer: linksLayer, commands: ctx.commands, visible: () => visible });
        // значок в шапке ноды → меню активности (ручка движка Д-12). Курсор-палец — движок.
        if (ctx.activityMenu) {
          engine.onNodeIconClick = (id, info) => {
            const a = info && info.activityId, ev = info && info.event;
            if (a && ev) setTimeout(() => ctx.activityMenu(a, ev.clientX, ev.clientY, pointerKey(ev)), 0);   // после щелчка движка
          };
        }
      }
      // Открытая часть холста для команд камеры и маркеров (Д-14).
      if (ctx.panel) {
        const syncInsets = () => {
          const right = ctx.panel.cover;
          overlay.style.right = right + 'px';
          if (right === engine.getViewInsets().right) return;
          engine.setViewInsets({ right });
          Clock.wake();
        };
        syncInsets();
        offBus.push(ctx.panel.watch(syncInsets));
      }
      // события движка несут id активности (info.activityId) — и для ноды, и для бусины, и для комнаты
      const act = (info) => (info && info.activityId) || null;

      // тела движка → шина (id активности; узелок — тоже активность, только мёртвая)
      engine.onNodePointerHover = (key, info) => { const a = act(info); Bus.hover(key, a ? { kind: 'activity', id: a } : null, FROM); };
      engine.onNodeClick = (id, info) => {
        const a = act(info);
        if (!a) return;
        Bus.set('selected', { kind: 'activity', id: a }, FROM);
        // щелчок по узелку — меню активности (там «Открыть в панели» — история; владелец, 13.10.2026)
        if (info.bead && ctx.activityMenu) {
          const r = host.getBoundingClientRect(), x = r.left + (info.sx || 0), y = r.top + (info.sy || 0);
          setTimeout(() => ctx.activityMenu(a, x, y, info.pointerKey), 0);   // после щелчка движка (иначе меню закроет тот же щелчок)
        }
      };
      // правый щелчок по ноде или узелку — то же меню активности, что в дереве (Д-25). Над содержимым ноды движок
      // спрашивает его первым: поле ввода со своим меню событие забирает.
      engine.onNodeContextMenu = (id, info) => {
        const a = act(info);
        if (a && ctx.activityMenu) ctx.activityMenu(a, info.clientX, info.clientY, pointerKey(info.event));
      };
      // Меню комнаты (письмо budget_control 02.11): у комнаты нет карточки — меню её активности открывает правый щелчок
      // по пустому месту внутри рамки (ручка движка onBackgroundContextMenu даёт активность комнаты под курсором) и
      // щелчок по подписи рамки (ручка движка onRoomCaptionClick — просьба Д-42; пока движок её не зовёт, работает
      // только правый щелчок).
      if (ctx.activityMenu) {
        engine.onBackgroundContextMenu = (info) => {
          const a = info && info.roomActivityId;
          if (a) ctx.activityMenu(a, info.clientX, info.clientY, pointerKey(info.event));
        };
        engine.onRoomCaptionClick = (id, info) => {
          const a = act(info), ev = info && info.event;
          if (a && ev) setTimeout(() => ctx.activityMenu(a, ev.clientX, ev.clientY, pointerKey(ev)), 0);   // после щелчка движка
        };
      }
      engine.onNodeDblClick =(id, info) => { const a = act(info); if (a) Bus.emit('open', { kind: 'activity', id: a }, FROM); return true; };
      // Приоритетная нода сменилась — значит, с ней взаимодействовали (тронули, перенесли, изменили размер, перелёт,
      // колесо): она становится выделенной во всём интерфейсе (дерево выделит строку). Причину не фильтруем. Приоритет
      // снят (null, в том числе смерть) — выделение не трогаем: активность никуда не делась.
      engine.onPriorityChanged = (id, info) => {
        const a = act(info);
        if (!a) return;
        const cur = Bus.get('selected');
        if (!cur || cur.kind !== 'activity' || cur.id !== a) Bus.set('selected', { kind: 'activity', id: a }, FROM);
      };

      // шина → граф
      // наведение из другого представления и открытые настройки — подсветка ноды и маркер (node-highlight.js)
      // Выделение из другого представления (щелчок в дереве, инспектор): если тело видно пользователю (в кадре и
      // нарисовано — не отсеяно по мелкости), оно становится приоритетным; не видно — приоритет не трогаем. Камера при
      // этом не двигается — перелёт только по 'open' (двойной щелчок).
      offBus.push(Bus.watch('selected', (v, prev, from) => {
        if (from === FROM || !binding || !v || v.kind !== 'activity') return;
        const i = binding.nodeOfActivity(v.id);
        if (i >= 0 && engine.isVisible(i)) { engine.setPriority(i); Clock.wake(); }
      }));
      offBus.push(Bus.on('open', (p, from) => {
        if (from === FROM || !binding || !p || p.kind !== 'activity') return;
        const i = binding.nodeOfActivity(p.id);
        if (i < 0) return;
        // Бережный перелёт (щелчок по ноде при открытых настройках; движок — патч 31, Д-30): на общем плане — не лететь
        // вовсе; иначе — тот же масштаб, а на другом уровне вложенности — с поправкой на отношение уровней. Уровень
        // отсчёта — нода, чьи настройки были открыты (from): приоритет к этому моменту уже у новой (щелчок движка) —
        // ручка from — запрос Д-31; пока её нет, движок считает от приоритетной.
        if (p.gentle && engine.isOverview()) return;
        const ref = p.gentle && p.from ? binding.nodeOfActivity(p.from) : -1;
        userFly([i], flySecTo(engine, host, i), p.gentle ? { keepScale: true, from: ref >= 0 ? ref : undefined } : undefined);   // время — по длине пути
      }));

      offBus.push(Bus.on(GRAPH_OVERVIEW, () => userFly([])));
      // Погасить анимацию на секунду (вкладка модуля мотает запись — api.graph.holdAnimation): ручка движка
      // setScrubbing — «всё мгновенно» (факт = цель, без стабилизаций и режиссёра); обратно включает только этот таймер,
      // каждая просьба продлевает его от себя. Привязка на это время рождает тела мгновенно и растворяет за такт.
      offBus.push(Bus.on(GRAPH_HOLD_ANIMATION, () => {
        if (!engine) return;
        firstAgent?.cancel();
        if (binding) binding.holdAnimation();
        engine.setScrubbing(true);
        clearTimeout(holdTimer);
        holdTimer = setTimeout(() => { holdTimer = 0; if (engine) engine.setScrubbing(false); }, HOLD_ANIMATION_MS);
      }));
      // ориентация укладки (патч 33): движок сам упорядочивает всё и летит на общий план по новым целям
      const orient = (o) => { engine.setLayoutOrientation(o); Bus.set(GRAPH_ORIENTATION, { kind: 'orientation', id: o }, FROM); };
      offBus.push(Bus.on(GRAPH_ORIENT, () => {
        cam.userMoved();                        // общий план после переукладки — по команде человека
        const o = engine.getLayoutOrientation() === 'v' ? 'h' : 'v';
        saveOrientation(o); orient(o); engine.wakeUpDude(); Clock.wake();
      }));
      orient(savedOrientation());
      offBus.push(Bus.on(GRAPH_ARRANGE, (p) => {
        cam.userMoved();                        // общий план после укладки — тоже по команде человека
        // оторванные: по умолчанию тоже на место укладки (остаются оторванными); Shift — не трогать (graph-commands.js)
        engine.arrange(false, { detached: !(p && p.keepDetached) }); overviewAfterTick = true; engine.wakeUpDude(); Clock.wake();
      }));

      // такт графа: накопленное моделью — в движок, кадр движка, сверка линий (тела уже родились). Зовут часы и тихий
      // проход скрытой вкладки (hidden-sync.js)
      const step = (now) => {
        if (binding) binding.flush();
        if (highlight) highlight.sync();
        if (attention) attention.sync();
        if (captions) captions.sync();
        const ticked = engine.frame(now);
        if (loopEffects) loopEffects.sync(now);   // тела очереди уже созданы, включая замену мира
        if (linksLayer) linksLayer.tick(now);
        return ticked;
      };
      // режиссёр-оператор (владелец, 21.10.2026): камера сама показывает движуху; включается кнопкой полосы, выключается
      // кнопкой или когда камеру тронул человек
      if (binding) {
        theses = ctx.commands ? createModuleLines({ mirror, commands: ctx.commands }) : null;   // тезисы о системе — от модулей
        director = createDirector({ engine, host, mirror, binding, links: ctx.links || null, lines: linksLayer, inView, cam, theses, isVisible: () => visible,
          wake: () => { engine.wakeUpDude(); Clock.wake(); } });
        firstAgent = createFirstAgentCamera({ engine, host, mirror, binding, cam, director });
        offBus.push(Bus.on(GRAPH_DIRECTOR, () => director.toggle()));
        offBus.push(director.watch((on) => {
          if (on) finishInitialFraming();
          Bus.set(GRAPH_DIRECTOR_ON, { kind: 'director', id: on ? 'on' : 'off' }, FROM);
        }));
        Bus.set(GRAPH_DIRECTOR_ON, { kind: 'director', id: 'off' }, FROM);
        // субтитры: «рассказ» / «события» (переключатель в полосе)
        offBus.push(Bus.on(GRAPH_STORY, () => director.toggleStory()));
        offBus.push(director.watchStory((v) => Bus.set(GRAPH_STORY_ON, { kind: 'story', id: v ? 'on' : 'off' }, FROM)));
        Bus.set(GRAPH_STORY_ON, { kind: 'story', id: director.story ? 'on' : 'off' }, FROM);
        offDirClock = Clock.add({ name: 'director', order: 35, tick: (now) => director.tick(now), nextDueMs: (now) => director.nextDueMs(now) });
      }
      // вкладку не видно — мир идёт: раз в 10 с и при возврате тихо упорядочить и вернуть камеру (владелец, 19.10.2026)
      if (binding && inView) hiddenSync = installHiddenSync({ engine, host, binding, mirror, inView, step });
      offClock = Clock.add({
        name: 'graph',
        order: 30,
        tick(now) {
          if (!visible) return;
          if (!step(now)) return;
          dropTarget?.afterFrame();
          if (awaitingCameraPaint) { awaitingCameraPaint = false; host.style.removeProperty('visibility'); }
          if (initialFramingPending && mirror.sourceCfg?.kind === 'backend' && !mirror.worldView?.state.shown &&
              mirror.guiActivityId && engine.isNodeExpanded(binding.nodeOfActivity(mirror.guiActivityId))) {
            // Стартовый кадр ставим той же командой, что и «Всё в кадре». Вкладка с перенесённой камерой сначала пробует её.
            const restored = initialCamera?.gui === mirror.guiActivityId && restoreWindowCamera(engine, host, binding, initialCamera);
            if (!restored) engine.flyTo([], 0);
            finishInitialFraming();
            // Рендер применит новую камеру в следующем кадре.
            host.style.visibility = 'hidden';
            awaitingCameraPaint = true;
          }
          if (overviewAfterTick) { overviewAfterTick = false; engine.flyTo([]); }
          // Если агент родился во время загрузки этой вкладки, начальный кадр ставится до перелёта к нему.
          if (!document.hidden && (!initialFramingPending || mirror.sourceCfg?.kind !== 'backend')) firstAgent?.afterFrame();
        },
        nextDueMs(now) {
          if (!visible) return Infinity;
          if (overviewAfterTick || awaitingCameraPaint || (binding && binding.hasPending())) return 0;
          const due = Math.min(engine.idleState(now).dueInMs, loopEffects ? loopEffects.dueMs(now) : Infinity);
          return linksLayer ? Math.min(due, linksLayer.dueMs(now)) : due;
        },
      });
    },

    onShow() { visible = true; zoom?.show(); if (engine) engine.wakeUpDude(); Clock.wake(); },
    onHide() { visible = false; dropTarget?.cancel(); engine?.cancelInput('hide'); zoom?.hide(); vbd?.hide(); },

    unmount() {
      if (offClock) offClock();
      if (offDirClock) offDirClock();
      for (const off of offBus) off();
      clearTimeout(holdTimer); holdTimer = 0;
      offBus = [];
      if (hiddenSync) hiddenSync.destroy();
      zoom?.destroy(); zoom = null;
      vbd?.destroy(); vbd = null;
      if (theses) { theses.destroy(); theses = null; }
      if (dropTarget) dropTarget.destroy();
      if (linkDraw) linkDraw.destroy();
      if (linksLayer) linksLayer.destroy();
      if (inView) inView.destroy();
      firstAgent?.destroy(); firstAgent = null;
      if (director) director.destroy();
      if (cam) cam.destroy();
      if (highlight) highlight.destroy();
      if (attention) { attention.destroy(); attention = null; }
      if (loopEffects) { loopEffects.destroy(); loopEffects = null; }
      if (sound) { sound.destroy(); sound = null; }
      if (captions) { captions.destroy(); captions = null; }
      if (binding) binding.destroy();
      if (content) content.destroy();
      if (engine) { GraphRec.detach(engine); engine.detach(); }
      if (frame) delete frame.__graph;
      surface?.remove(); overlay?.remove();
      frame = surface = overlay = null;
      engine = null; binding = null; content = null; highlight = null; linksLayer = null; linkDraw = null; inView = null; dropTarget = null; hiddenSync = null;
      cam = null; director = null; offDirClock = null;
    },

    captureCamera() {
      if (!visible || !binding || mirror.sourceCfg?.kind !== 'backend' || !mirror.guiActivityId || mirror.worldView.state.shown) return null;
      return captureWindowCamera(engine, surface, binding, mirror.guiActivityId);
    },

    /* Для стендов и отладки. */
    get engine() { return engine; },
    get binding() { return binding; }, get highlight() { return highlight; },
    get links() { return linksLayer; },
    get hiddenSync() { return hiddenSync; },
    get director() { return director; },
  };
}
