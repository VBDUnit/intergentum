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
   - место показа управляет колесом, компоновку панели по размерам выбирает страница;
   - высота слота — по пропорции кадра снимка, один раз, когда известна ширина. */
(function () {
  var V = window.viewer, M = window.micro3dViewer;
  if (!V || !M) return;
  M.configure({ reserveMemory: function (bytes) { return V.call('gui.memory', { bytes: bytes }); } });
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
  var placement = V.placement === 'feed' || V.placement === 'panel' ? V.placement : null;
  setLayout(placement || 'feed');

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
    if (!placement) setLayout(slotHeight > FEED_MAX_HEIGHT ? 'panel' : 'feed');
    if (layout === 'feed' && !heightAsked && slotWidth > 0 && typeof V.setHeight === 'function') {
      heightAsked = true;
      V.setHeight(Math.round(slotWidth * ASPECT));
    }
  });

  // Отказ — словами в поле просмотрщика, не пустотой (плашка п.8: ошибки не молчат; трасса владельца 13.11 — поле
  // было пустым без единого слова). Свой слой поверх страницы: внутренности страницы либы мост не трогает.
  var FAILED = {
    ru: { not_scene: 'Это не 3D-сцена.', bad_input: 'Сцена не читается: ', call: 'Не удалось получить сцену: ',
          page: 'Страница не смогла показать сцену: ' },
    en: { not_scene: 'This is not a 3D scene.', bad_input: 'The scene cannot be read: ', call: 'Could not get the scene: ',
          page: 'The page could not show the scene: ' }
  };

  function failed(key, detail) {
    var words = FAILED[V.lang] || FAILED.en;
    var box = document.createElement('div');
    box.setAttribute('role', 'alert');
    box.style.cssText = 'position:fixed;inset:0;display:flex;align-items:center;justify-content:center;' +
      'text-align:center;padding:12px;font:12px/1.4 monospace;color:#c88;background:transparent;z-index:9';
    box.textContent = words[key] + (detail ? String(detail) : '');
    document.body.appendChild(box);
  }

  Promise.resolve(V.call('glb')).then(function (answer) {
    var data = answer && answer.payload !== undefined ? answer.payload : answer;
    if (data && data.error) {
      if (data.error === 'not_scene') failed('not_scene');
      else failed(data.error === 'bad_input' ? 'bad_input' : 'call', data.text || data.error);
      return;
    }
    return Promise.resolve(M.load(data)).catch(function (error) { failed('page', error && error.message || error); });
  }, function (error) {                                    // отказ вызова: код окна (not-found, timeout, failed…)
    failed('call', error && (error.code || error.message) || error);
  });
})();
