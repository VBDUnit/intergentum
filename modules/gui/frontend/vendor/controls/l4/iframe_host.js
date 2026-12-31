// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// IframeHost — слот стороннего просмотрщика в sandbox-iframe (M3 шаг 6).
//
// Контент приезжает от бекенда как srcdoc и живёт в изоляции:
// sandbox="allow-scripts" БЕЗ allow-same-origin — у контента нет ни нашего
// origin, ни доступа к DOM хоста. Канал внутрь ровно один: postMessage.
// Если броадкаст молчит — контент слеп; частота и «последнее состояние
// после остановки» — часть контракта, а не вежливость.
//
// Температуры:
//   live — iframe виден и работает
//   warm — iframe в DOM, display:none, JS жив (rAF браузер сам засыпает)
//   cold — iframe УБИТ, остался постер; клик по постеру — реинкарнация
//
// Viewport-broadcast: {type:'intergentum:viewport', rect, scale, host, visible,
// gesture} — экранное положение слота с учётом ВСЕХ transform предков
// (панорама/масштаб графа входят в getBoundingClientRect бесплатно).
// Для параллакса: контент знает, где он в кадре, и крутит камеру.
//
// Два источника геометрии:
//   дефолт — сами читаем rect в measure-фазе, дросселировано;
//   setViewport(v) — граф (или иной хост) отдаёт готовую геометрию из своей
//   матрицы: ноль layout-чтений во время жеста + флаг gesture, по которому
//   мы не переназначаем температуры до конца жеста.
//
// Обратный канал от контента: {type:'intergentum:height', h} — желаемая высота,
// клампится токеном --iframe-max-h (дока §6).
// {type:'intergentum:aspect', ratio} — ширина / высота слота в ленте. Слот следует
// за своей шириной средствами CSS, даже когда кадр ещё скрыт.
//
// Состояние (договор жизненного цикла, l1/lifecycle.js). Песочницу убивают
// без предупреждения (холод, тормоза, уход из окна), поэтому она СДАЁТ
// состояние заранее, по мере изменений:
//   из песочницы  {type:'intergentum:state', state}   — «вот моё состояние», любое
//                                               клонируемое значение
//   в песочницу   {type:'intergentum:restore', state} — после загрузки, если есть что
//                 {type:'intergentum:show'} / {type:'intergentum:hide'} / {type:'intergentum:lod', lod}
// На 'intergentum:hide' песочница может прислать последнее 'intergentum:state'; хост ждёт
// его недолго и не обижается, если не дождался. Ключ состояния — stateKey из
// опций или ключ показа; без них — id чанка.
// LOD ниже 2 — только постер: на сжатом плане живой код не нужен.
//
// «Открыть крупно» (Л-16): двойной щелчок по постеру или viewer.open()
// изнутри → opts.onOpen(chunk). Щелчки внутри живого кадра наружу не всплывают,
// поэтому двойной щелчок по самому просмотрщику — его решение: viewer.open().
//
// Язык интерфейса (Л-6): рантайм создаётся с текущим кодом — viewer.lang;
// смена языка уходит всем кадрам с живым JS (live и warm) сообщением
// {type:'intergentum:lang', lang}, рантайм обновляет viewer.lang и зовёт подписчиков
// viewer.onLang(fn). Тот же intergentum:lang шлётся на каждую загрузку кадра: язык
// мог смениться между созданием и onload.

import {bindAction, bindInputTarget, inputPort} from '../l1/input.js';
import {Pool}   from '../l1/pool.js';
import {Ticker} from '../l1/ticker.js';
import {Heavy, HeavyCaps} from '../l1/heavy.js';
import {Lifecycle} from '../l1/lifecycle.js';
import {Texts} from '../l1/texts.js';
import { showValue, valueKey } from '../l1/value.js';

import { viewerRuntime } from './viewer_runtime.js';

const HIDE_WAIT_MS = 150;

// Лимиты живых и тёплых — НЕ здесь, а у общего распорядителя (l1/heavy.js):
// один бюджет на всё приложение, общий с нодами графа. IframeTemps оставлен
// как совместимый адрес для старых ссылок стенда.
export const IframeTemps = HeavyCaps;

const mounted = new Set();
let lastPass = 0;

// ── Канал песочницы наружу ────────────────────────────────────────
// Просмотрщик — пара «фронт-часть в песочнице + бекенд-часть у поставщика»
// (архитектура модуля GUI §8). Фронт-часть зовёт viewer.call(op, args) —
// либа принимает вызов и отдаёт ПРИЛОЖЕНИЮ: в сеть либа не ходит, адрес
// бекенда и транспорт знает только приложение.
//
//   IframeHost.setCallHandler(({chunk, op, args, signal}) =>
//     Promise<{contentType, payload}>)      // payload: ArrayBuffer | объект
//
// Нет обработчика — вызов отклоняется «нет бекенда». Таймаут, предел
// одновременных вызовов на песочницу, отмена при смерти iframe — здесь.
//
// Отказ приходит в просмотрщик ошибкой с машинным кодом error.code и
// текстом на языке интерфейса error.message. Коды либы: no-backend | frozen |
// busy | timeout | failed. Обработчик приложения вправе отклонить своим кодом
// (строка в e.code) — он доедет как есть; без кода — 'failed'. Просмотрщик
// сверяет КОД, а не текст.
//
// Событие «пользователь сделал» — viewer.emit(value): уходит в onValue
// чанка (тот же колбек, что у нативных контролов). Слепок и чанк без
// обработчика события отвергают молча.
export const IframeCall = {timeoutMs: 60000, maxInFlight: 8};
let callHandler = null;

// Рантайм, который мы кладём в начало каждого документа песочницы. Даёт
// просмотрщику window.viewer, чтобы он не знал протокола сообщений.
// Тема хозяина: атрибут data-theme корня документа ('dark' | 'light'); нет атрибута — тёмная.
function hostTheme() {
  const t = typeof document !== 'undefined' && document.documentElement.getAttribute('data-theme');
  return t === 'light' ? 'light' : 'dark';
}

// Смена языка: подписи постера, title и lang кадра, сообщение внутрь.
Texts.onChange((ev) => { for (const h of Array.from(mounted)) h._relabel(ev); });

// Смена темы хозяина (data-theme корня): внутрь — intergentum:theme, рантайм обновляет viewer.theme и зовёт viewer.onTheme.
if (typeof MutationObserver !== 'undefined' && typeof document !== 'undefined') {
  new MutationObserver(() => {
    const theme = hostTheme();
    for (const h of Array.from(mounted)) h._post({type: 'intergentum:theme', theme});
  }).observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
}

// Роутинг сообщений из iframe: по e.source, у sandbox-контента origin 'null'.
if (typeof window !== 'undefined') {
  window.addEventListener('message', (e) => {
    const d = e.data;
    if (!d || typeof d.type !== 'string' || !d.type.startsWith('intergentum:')) return;
    for (const h of mounted) {
      if (h._iframe && h._iframe.contentWindow === e.source) {
        if (d.type === 'intergentum:height') h._requestSize('height', d.h);
        else if (d.type === 'intergentum:aspect' && h.opts?.placement === 'feed') h._requestSize('aspect', d.ratio);
        else if (d.type === 'intergentum:state') h._acceptState(d.state);
        else if (d.type === 'intergentum:call') h._acceptCall(d);
        else if (d.type === 'intergentum:value') h._acceptValue(d.value);
        else if (d.type === 'intergentum:open') h._acceptOpen();
        return;
      }
    }
  });
}

let M = null;
function metrics() {
  if (M) return M;
  const cs = getComputedStyle(document.documentElement);
  const px = (n, fb) => parseFloat(cs.getPropertyValue(n)) || fb;
  M = {minH: px('--iframe-min-h', 90), maxH: px('--iframe-max-h', 320)};
  return M;
}

// ── Проход measure: видимость для распорядителя + броадкаст ──
// Температуры решает Heavy (общий бюджет), здесь только факты: сколько слота
// видно и идёт ли жест хозяина.
Ticker.register('measure', () => {
  if (mounted.size === 0) return;
  const now = performance.now();
  if (now - lastPass < IframeTemps.passMs) { Ticker.request(); return; }
  lastPass = now;
  const vw = window.innerWidth, vh = window.innerHeight;
  for (const h of mounted) {
    if (!h.node.isConnected) { h.heavyVis = 0; continue; }
    let r, scale, gesture = false;
    if (h._extVp) {
      const v = h._extVp;
      r = {left: v.x, top: v.y, width: v.w, height: v.h};
      scale = v.scale || 1;
      gesture = !!v.gesture;
    } else {
      const bb = h.node.getBoundingClientRect();
      r = {left: bb.left, top: bb.top, width: bb.width, height: bb.height};
      const cssW = h.node.offsetWidth;
      scale = cssW > 0 ? bb.width / cssW : 1;
    }
    const ix = Math.max(0, Math.min(r.left + r.width, vw) - Math.max(r.left, 0));
    const iy = Math.max(0, Math.min(r.top + r.height, vh) - Math.max(r.top, 0));
    const area = r.width * r.height;
    const vis = area > 0 ? (ix * iy) / area : 0;
    if (h.heavyPinned && vis === 0) h.heavyPinned = false;  // укатили из вида — распин
    h.heavyVis = vis;
    h.heavyGesture = gesture;
    h._queueBroadcast(r, scale, vis, vw, vh, gesture);
  }
});

Ticker.register('write', () => {
  for (const h of mounted) h._flush();
});

// Для стенда и отладки: сколько сейчас каких.
export function iframeTempCounts() {
  const c = {live: 0, warm: 0, cold: 0};
  for (const h of mounted) c[h._temp] = (c[h._temp] | 0) + 1;
  return c;
}

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-iframe-host';
  const poster = document.createElement('div');
  poster.className = 'ctrl-iframe-host__poster';
  poster.setAttribute('role', 'button');
  poster.tabIndex = 0;
  const pLabel = document.createElement('span');
  pLabel.className = 'ctrl-iframe-host__label';
  const pState = document.createElement('span');
  pState.className = 'ctrl-iframe-host__state';
  poster.append(pLabel, pState);
  node.appendChild(poster);

  const revive = (e) => {
    e.preventDefault?.();
    if (ctrl.heavyFrozen) return;      // слепок не оживает
    if (typeof ctrl.opts?.onLoadRequest === 'function') ctrl.opts.onLoadRequest();
    ctrl.heavyPinned = true;
    Heavy.touch(ctrl);
  };
  // Использование — для распорядителя: кто трогал последним, тот и живёт.
  const used = () => Heavy.touch(ctrl);
  const onKey = (e) => { if (e.key === 'Enter' || e.key === ' ') revive(e); };
  // Двойной по постеру — открыть (первый щелчок уже начал оживлять — пусть).
  // Слепок тоже открывается: крупный просмотр — дело хозяина.
  const onPosterDbl = (e) => {
    const o = ctrl.opts || {};
    if (typeof o.onOpen !== 'function') return;
    e.preventDefault?.();
    e.stopPropagation?.();   // слот не должен открыть второй раз
    o.onOpen(o.chunk);
  };

  const ctrl = {
    node, opts: null, kind: 'iframe',
    _iframe: null, _temp: 'cold', _pendingTemp: null,
    _size: null, _pendingSize: null, _extVp: null, _lastSent: '',
    heavyVis: 0, heavyLod: 2, heavyPinned: false, heavyGesture: false,
    setTemp(t) { this._queueTemp(t); },
    _calls: null,     // id → AbortController живых вызовов

    _reply(msg, transfer) {
      const w = this._iframe && this._iframe.contentWindow;
      if (w) w.postMessage(msg, '*', transfer || []);
    },
    _acceptCall(d) {
      const id = d.id;
      // Текст — на языке интерфейса в момент отказа; код — для просмотрщика.
      const fail = (code, msg) => this._reply({type: 'intergentum:reply', id, ok: false, code,
        error: msg || Texts.t('iframe.err.' + code)});
      const failWith = (e) => {
        const code = (e && typeof e.code === 'string' && e.code) || 'failed';
        const msg = e && typeof e === 'object' ? e.message : (e == null ? '' : String(e));
        fail(code, msg || undefined);
      };
      if (!callHandler) { fail('no-backend'); return; }
      if (this.heavyFrozen) { fail('frozen'); return; }
      const calls = this._calls || (this._calls = new Map());
      if (calls.size >= IframeCall.maxInFlight) { fail('busy'); return; }
      const ac = new AbortController();
      calls.set(id, ac);
      const iframe = this._iframe;
      const timer = setTimeout(() => ac.abort(), IframeCall.timeoutMs);
      const done = () => { clearTimeout(timer); calls.delete(id); };
      let p;
      try {
        p = Promise.resolve(callHandler({chunk: (this.opts && this.opts.chunk) || null,
                                         op: String(d.op || ''), args: d.args || {}, signal: ac.signal}));
      } catch (e) { done(); failWith(e); return; }
      const aborted = new Promise((_, rej) => ac.signal.addEventListener('abort', () => {
        const e = new Error(Texts.t('iframe.err.timeout'));
        e.code = 'timeout';
        rej(e);
      }));
      Promise.race([p, aborted]).then((res) => {
        done();
        if (this._iframe !== iframe) return;        // песочницу убили — отвечать некому
        const payload = res && res.payload;
        const tr = payload instanceof ArrayBuffer ? [payload] : payload?.bytes instanceof ArrayBuffer ? [payload.bytes] : [];
        this._reply({type: 'intergentum:reply', id, ok: true, contentType: res && res.contentType, payload}, tr);
      }, (e) => {
        done();
        if (this._iframe !== iframe) return;
        failWith(e);
      });
    },
    _abortCalls() {
      if (!this._calls) return;
      for (const ac of this._calls.values()) ac.abort();
      this._calls.clear();
    },
    // Л-16: «открыть крупно» изнутри песочницы — viewer.open(). Просмотрщик
    // сам решает, на что его повесить (двойной щелчок, своя кнопка). Без
    // обработчика у хозяина — молча. Слепок не шлёт: у него нет JS.
    _acceptOpen() {
      const o = this.opts || {};
      if (typeof o.onOpen === 'function') o.onOpen(o.chunk);
    },
    _acceptValue(v) {
      const o = this.opts || {};
      if (this.heavyFrozen || typeof o.onValue !== 'function') return;
      o.onValue(v);
    },
    _paintPosterState() {
      const t = this._temp;
      if (this.heavyFrozen) {
        const v = this._frozenValue;
        pState.textContent = v === undefined ? Texts.t('iframe.frozen')
          : Texts.t('iframe.frozenValue', {value: typeof v === 'object' ? showValue(v) : String(v)});
        return;
      }
      pState.textContent = t !== 'cold' ? (t === 'warm' ? Texts.t('iframe.warm') : '')
        : this.heavyClickOnly && !this.heavyPinned
          ? this.opts?.previewSizeUnknown ? Texts.t('iframe.clickToLoadUnknown')
            : Texts.t('iframe.clickToLoad', {size: Texts.fmtBytes(this._bytes)})
          : Texts.t('iframe.sleeping');
    },
    _paintLabel() {
      const o = this.opts || {};
      pLabel.textContent = o.title || (o.chunk && (o.chunk.id || o.chunk.type)) || Texts.t('iframe.app');
      const f = this._iframe;
      if (f) {
        f.setAttribute('title', o.title || Texts.t('iframe.app'));
        f.setAttribute('lang', Texts.lang());
      }
    },
    _relabel(ev) {
      this._paintPosterState();
      this._paintLabel();
      if (ev && ev.reason === 'lang') this._post({type: 'intergentum:lang', lang: Texts.lang()});
    },
    _key: null, _state: undefined, _lod: 2, _hideWaiters: null,

    get stateKey() {
      const o = this.opts || {};
      return o.stateKey || this._key || (o.chunk && o.chunk.id) || null;
    },
    _post(msg) {
      const w = this._iframe && this._iframe.contentWindow;
      if (w) w.postMessage(msg, '*');
    },
    _acceptState(st) {
      this._state = st;
      const k = this.stateKey;
      if (k) Lifecycle.put(k, st);
      if (this._hideWaiters) {
        const ws = this._hideWaiters; this._hideWaiters = null;
        for (const r of ws) r(st);
      }
    },
    _onFrameLoad() {
      // A viewport posted during navigation may have reached the initial
      // blank document. Deliver it to the loaded runtime even if unchanged.
      this._lastSent = '';
      Ticker.request();
      // Язык — первым: просмотрщик рисует восстановленное уже на нужном языке.
      this._post({type: 'intergentum:lang', lang: Texts.lang()});
      this._post({type: 'intergentum:theme', theme: hostTheme()});
      if (this._state === undefined && this.stateKey) this._state = Lifecycle.peek(this.stateKey);
      if (this._state !== undefined) this._post({type: 'intergentum:restore', state: this._state});
      this._post({type: 'intergentum:lod', lod: this._lod});
      this._post({type: 'intergentum:show'});
    },

    onShow(key, ctx) {
      this._key = key;
      this._state = ctx ? ctx.state : undefined;
      if (ctx && ctx.lod != null) this._lod = this.heavyLod = ctx.lod | 0;
      if (this._iframe) this._onFrameLoad();
      Ticker.request();
    },
    onHide() {
      this._action?.cancel('hide');
      if (!this._iframe) return this._state;
      this._post({type: 'intergentum:hide'});
      return new Promise((res) => {
        (this._hideWaiters || (this._hideWaiters = [])).push(res);
        setTimeout(() => res(this._state), HIDE_WAIT_MS);
      });
    },
    onLODChanged(lod) {
      // Опция тоже: иначе следующий update() строки вернул бы старый LOD.
      if (this.opts && this.opts.lod != null) this.opts.lod = lod | 0;
      if (lod < 2) this._action?.cancel('lod');
      this._lod = this.heavyLod = lod | 0;
      this._post({type: 'intergentum:lod', lod: this._lod});
      Ticker.request();
    },

    mount(host, opts) {
      host.appendChild(node);
      mounted.add(this);
      Heavy.register(this);
      node.addEventListener('pointerenter', used);
      node.addEventListener('pointerdown', used);
      node.addEventListener('focusin', used);
      // Граница документа. Только постер и обрамление принадлежат окну.
      this._boundary = inputPort(node.ownerDocument)?.register(node, {
        preserveFocus: true, pointerdown: () => false,
      });
      this._action = bindAction(poster, revive, () => this._lod === 2, this, {double: onPosterDbl});
      poster.addEventListener('keydown', onKey);
      this.update(opts);
      Ticker.request();
    },

    update(opts) {
      const o = this.opts = Object.assign({}, this.opts || {}, opts || {});
      bindInputTarget(poster, o.chunk?.cid ?? o.chunk?.id ?? this._key);
      // LOD строки ленты приходит опцией — тоже вход распорядителя.
      if (o.lod != null) this._lod = this.heavyLod = o.lod | 0;
      // Размер содержимого — из меты чанка (тело не нужно). Жирное само не
      // грузится: постер с размером, клик — загрузить.
      const ch = o.chunk || {};
      const bytes = +(o.size || ch.size || (ch.meta && ch.meta.size) || 0);
      this._bytes = bytes;
      // Порог: чанк (meta.autoload: true — грузить всегда) → опция слота
      // (лента) → общий HeavyCaps.clickToLoadBytes.
      const lim = o.clickToLoadBytes != null ? +o.clickToLoadBytes : IframeTemps.clickToLoadBytes;
      const auto = ch.meta && ch.meta.autoload;
      this.heavyClickOnly = !auto && bytes > lim;
      // Слепок: у замороженной песочницы НЕТ iframe — только постер со значением.
      this.heavyFrozen = !!o.frozen;
      this._frozenValue = o.value;
      if (this.heavyFrozen) { this.heavyPinned = false; node.dataset.frozen = ''; }
      else delete node.dataset.frozen;
      // Пул выдаёт хост холодным, и распорядитель холод не «меняет» — подпись
      // постера пишем сами, иначе у жирного чанка постер пустой.
      this._paintPosterState();
      this._paintLabel();
      if (!this._size) this._paintSize();
      Ticker.request();
    },

    // Геометрия от внешнего хозяина (граф): {x,y,w,h,scale,gesture}.
    // Пока задана — layout не читаем вовсе.
    setViewport(v) { this._extVp = v || null; Ticker.request(); },

    _requestSize(kind, value) {
      if (!Number.isFinite(value) || value <= 0) return;
      const last = this._pendingSize || this._size;
      if (last?.kind === kind && last.value === value) return;
      this._pendingSize = { kind, value };
      Ticker.request();
    },

    _paintSize() {
      const m = metrics();
      const size = this._size;
      const aspect = size?.kind === 'aspect';
      node.style.aspectRatio = aspect ? String(size.value) : '';
      node.style.minHeight = aspect ? m.minH + 'px' : '';
      node.style.maxHeight = aspect ? m.maxH + 'px' : '';
      const height = size?.value ?? (+this.opts.height || m.minH);
      node.style.height = aspect ? '' : Math.round(Math.max(m.minH, Math.min(m.maxH, height))) + 'px';
    },

    _queueTemp(t) {
      if (t !== this._temp) { this._pendingTemp = t; Ticker.request(); }
    },

    _queueBroadcast(rect, scale, vis, vw, vh, gesture) {
      if (!this._iframe || this._temp === 'cold') return;
      const msg = {
        type: 'intergentum:viewport',
        rect: {x: +rect.left.toFixed(1), y: +rect.top.toFixed(1),
               w: +rect.width.toFixed(1), h: +rect.height.toFixed(1)},
        scale: +scale.toFixed(3),
        host: {w: vw, h: vh},
        visible: +vis.toFixed(3),
        gesture: !!gesture,
      };
      // Дедуп: не шлём, если ничего не изменилось — «последнее состояние
      // после остановки» уходит ровно один раз.
      const key = valueKey(msg);
      if (key === this._lastSent) return;
      this._lastSent = key;
      const w = this._iframe.contentWindow;
      if (w) w.postMessage(msg, '*');
    },

    _flush() {
      if (this._pendingSize) {
        this._size = this._pendingSize;
        this._pendingSize = null;
        this._paintSize();
      }
      const t = this._pendingTemp;
      if (!t) return;
      this._pendingTemp = null;
      this._temp = t;
      if (typeof this.opts?.onTemperature === 'function') this.opts.onTemperature(t);
      node.dataset.temp = t;
      this._paintPosterState();
      if (t === 'cold') {
        // Убить процесс целиком: узел долой, srcdoc забыт.
        if (this._iframe) {
          this._abortCalls();
          node.removeChild(this._iframe);
          this._iframe = null;
          this._lastSent = '';
        }
        return;
      }
      if (!this._iframe) {
        const f = document.createElement('iframe');
        f.className = 'ctrl-iframe-host__frame';
        f.setAttribute('sandbox', 'allow-scripts');
        f.setAttribute('title', (this.opts && this.opts.title) || Texts.t('iframe.app'));
        f.setAttribute('lang', Texts.lang());
        f.onload = () => this._onFrameLoad();
        f.srcdoc = viewerRuntime(Texts.lang(), hostTheme(),
                           this.opts?.options || this.opts?.chunk?.options, this.opts?.placement) + ((this.opts && this.opts.srcdoc) ||
                   (this.opts && this.opts.chunk && this.opts.chunk.srcdoc) || '');
        node.appendChild(f);
        this._iframe = f;
        this._lastSent = '';
      }
    },

    unmount() {
      mounted.delete(this);
      Heavy.unregister(this);
      node.removeEventListener('pointerenter', used);
      node.removeEventListener('pointerdown', used);
      node.removeEventListener('focusin', used);
      this._action?.close();
      this._boundary?.close();
      poster.removeEventListener('keydown', onKey);
      this._abortCalls();
      if (this._iframe) { node.removeChild(this._iframe); this._iframe = null; }
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      this.opts = null;
      this._temp = 'cold'; this._pendingTemp = null;
      this._size = this._pendingSize = null;
      this.heavyPinned = false; this.heavyVis = 0; this.heavyGesture = false; this.heavyLod = 2;
      this.heavyLastUse = 0; this.heavyTemp = 'cold';
      this.heavyFrozen = false; this._frozenValue = undefined; delete node.dataset.frozen;
      this._extVp = null; this._lastSent = '';
      this._key = null; this._state = undefined; this._lod = 2;
      if (this._hideWaiters) { for (const r of this._hideWaiters) r(undefined); this._hideWaiters = null; }
      delete node.dataset.temp;
      node.removeAttribute('style');
      pLabel.textContent = ''; pState.textContent = '';
    },
  };
  return ctrl;
}

Pool.define('iframe-host', factory);

export const IframeHost = {
  lease() { return Pool.lease('iframe-host'); },
  release(c) { Pool.release('iframe-host', c); },
  // Обработчик вызовов viewer.call — один на приложение (см. «Канал песочницы»).
  setCallHandler(fn) { callHandler = typeof fn === 'function' ? fn : null; },
};
