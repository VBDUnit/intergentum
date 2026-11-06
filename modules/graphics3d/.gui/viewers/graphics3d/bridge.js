// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Мост просмотрщика 3D-сцены к окну интерфейса (навык modules/viewers.md §5–§6; ТЗ просмотрщика модуля).

   Страница либы (`index.html` = `micro3d.viewer_html()`) умеет всё сама — рисует, вертит, держит своё состояние;
   мост только соединяет её с рантаймом `window.viewer`, который вставляет интерфейс:
   - снимок: `viewer.call('glb')` → `micro3dViewer.load(байты)` (запасная картинка без WebGL2 — страница просит `png`
     сама);
   - язык и тема окна → странице, и при их смене;
   - состояние страницы (камера, режим, качество) → `viewer.setState` с прореживанием 250 мс; обратно — страница
     подписана на `restore` сама;
   - геометрия слота: событие `viewport` интерфейса — ВЕСЬ слот на экране (`rect`, CSS-пиксели внешней страницы, с
     зумом графа), `host` — размер внешнего окна, `visible` — доля видимого, `gesture` — идёт жест. Странице нужна
     ВИДИМАЯ часть в своих CSS-пикселях и экранных пикселей на CSS-пиксель: мост считает пересечение слота с окном;
   - вид: в ленте (низкий слот) — только модель, крупно (правая панель) — с панелью управления и колесом;
   - высота слота — по пропорции кадра снимка, один раз, когда известна ширина. */
(function () {
  var V = window.viewer, M = window.micro3dViewer;
  if (!V || !M) return;
  var FEED_MAX_HEIGHT = 330;          // слот ленты — до 320 px (viewers.md §6), крупный вид — выше
  var ASPECT = 720 / 1280;            // пропорция кадра снимка ([viewer] настроек модуля)
  var layout = null, heightAsked = false, timer = null;

  function setLayout(next) {
    if (next === layout) return;
    layout = next;
    M.setLayout(next);
    M.configure({ wheel: next === 'panel' });
  }

  if (V.lang) M.setLanguage(V.lang);
  if (typeof V.onLang === 'function') V.onLang(function (l) { M.setLanguage(l); });
  if (V.theme) M.setTheme(V.theme);
  if (typeof V.onTheme === 'function') V.onTheme(function (t) { M.setTheme(t); });
  setLayout('feed');

  M.onState(function (state) {
    if (timer) clearTimeout(timer);
    timer = setTimeout(function () { timer = null; V.setState(state); }, 250);
  });

  V.on('viewport', function (v) {
    if (!v || !v.rect) return;
    var r = v.rect, host = v.host || { w: r.w, h: r.h };
    var zoom = v.scale > 0 ? v.scale : 1;
    var x0 = Math.max(0, r.x), y0 = Math.max(0, r.y);
    var x1 = Math.min(host.w, r.x + r.w), y1 = Math.min(host.h, r.y + r.h);
    var visible = x1 > x0 && y1 > y0;
    M.setViewport({
      rect: visible ? { x: (x0 - r.x) / zoom, y: (y0 - r.y) / zoom, w: (x1 - x0) / zoom, h: (y1 - y0) / zoom }
                    : { x: 0, y: 0, w: 0, h: 0 },
      scale: zoom * (window.devicePixelRatio || 1),
      visible: visible ? v.visible : 0,
      gesture: !!v.gesture
    });
    var slotWidth = r.w / zoom, slotHeight = r.h / zoom;
    setLayout(slotHeight > FEED_MAX_HEIGHT ? 'panel' : 'feed');
    if (!heightAsked && slotWidth > 0 && typeof V.setHeight === 'function') {
      heightAsked = true;
      V.setHeight(Math.round(slotWidth * ASPECT));
    }
  });

  Promise.resolve(V.call('glb')).then(function (answer) {
    var data = answer && answer.payload !== undefined ? answer.payload : answer;
    if (data && data.error) return;                       // не сцена или негодный вход — страница покажет своё
    return M.load(data);
  }).catch(function () {});                                // отказ вызова — страница остаётся с сообщением
})();
