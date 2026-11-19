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
// Viewport-broadcast: {type:'r26:viewport', rect, scale, host, visible,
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
// Обратный канал от контента: {type:'r26:height', h} — желаемая высота,
// клампится токеном --iframe-max-h (дока §6).
//
// Состояние (договор жизненного цикла, l1/lifecycle.js). Песочницу убивают
// без предупреждения (холод, тормоза, уход из окна), поэтому она СДАЁТ
// состояние заранее, по мере изменений:
//   из песочницы  {type:'r26:state', state}   — «вот моё состояние», любое
//                                               клонируемое значение
//   в песочницу   {type:'r26:restore', state} — после загрузки, если есть что
//                 {type:'r26:show'} / {type:'r26:hide'} / {type:'r26:lod', lod}
// На 'r26:hide' песочница может прислать последнее 'r26:state'; хост ждёт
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
// {type:'r26:lang', lang}, рантайм обновляет viewer.lang и зовёт подписчиков
// viewer.onLang(fn). Тот же r26:lang шлётся на каждую загрузку кадра: язык
// мог смениться между созданием и onload.

import {Pool}   from '../l1/pool.js';
import {Ticker} from '../l1/ticker.js';
import {Heavy, HeavyCaps} from '../l1/heavy.js';
import {Lifecycle} from '../l1/lifecycle.js';
import {Texts} from '../l1/texts.js';
import { jsString, showValue, valueKey } from '../l1/value.js';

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

// Настройки просмотрщика из манифеста (раздел [options.view]): только простые значения —
// числа, строки, логические и списки из них. В разметку скрипта — литералом, своим
// построителем (не eval и не разбор текста внутри кадра); остальное отбрасывается.
function simpleLiteral(v) {
  if (typeof v === 'string') return jsString(v);
  if (typeof v === 'boolean') return v ? 'true' : 'false';
  if (typeof v === 'number') return Number.isFinite(v) ? String(v) : null;
  return null;
}
function optionsLiteral(view) {
  const parts = [];
  if (view && typeof view === 'object' && !Array.isArray(view)) {
    for (const key of Object.keys(view)) {
      const v = view[key];
      let lit;
      if (Array.isArray(v)) {
        const items = v.map(simpleLiteral);
        lit = items.every(x => x !== null) ? '[' + items.join(',') + ']' : null;
      } else lit = simpleLiteral(v);
      if (lit !== null) parts.push(jsString(key) + ':' + lit);
    }
  }
  return '{' + parts.join(',') + '}';
}

function runtime(lang, theme, view, placement) {
  // Код языка проверен Intl (l1/texts.js), но в разметку скрипта он идёт
  // литералом с экранированием '<' и прочего — на случай любой будущей правки.
  const L = jsString(String(lang));
  const TH = jsString(theme === 'light' ? 'light' : 'dark');
  return '<script>(function(){' +
  'var P=parent,seq=0,wait={},hs={},L=' + L + ',TH=' + TH + ',O=' + optionsLiteral(view) + ';' +
  'for(var k in O)if(Array.isArray(O[k]))Object.freeze(O[k]);Object.freeze(O);' +
  'function on(t,f){(hs[t]||(hs[t]=[])).push(f);}' +
  'function fire(t,a){var l=hs[t];if(l)for(var i=0;i<l.length;i++){try{l[i](a);}catch(e){console.error(e);}}}' +
  'addEventListener("message",function(e){if(e.source!==P)return;var d=e.data;if(!d||typeof d.type!=="string")return;' +
  'if(d.type==="r26:reply"){var w=wait[d.id];if(!w)return;delete wait[d.id];' +
  'if(d.ok)w.res({contentType:d.contentType,payload:d.payload});' +
  'else{var er=new Error(d.error||d.code||"error");er.code=d.code||"failed";w.rej(er);}return;}' +
  'if(d.type==="r26:lang"){if(typeof d.lang==="string"&&d.lang!==L){L=d.lang;fire("lang",L);}return;}' +
  'if(d.type==="r26:theme"){if((d.theme==="light"||d.theme==="dark")&&d.theme!==TH){TH=d.theme;fire("theme",TH);}return;}' +
  'var t=d.type.slice(4);' +
  'fire(t,t==="restore"?d.state:t==="lod"?d.lod:d);});' +
  'var V={' +
  'call:function(op,args){return new Promise(function(res,rej){var id=++seq;wait[id]={res:res,rej:rej};' +
  'P.postMessage({type:"r26:call",id:id,op:op,args:args||{}},"*");});},' +
  'setState:function(s){P.postMessage({type:"r26:state",state:s},"*");},' +
  'emit:function(v){P.postMessage({type:"r26:value",value:v},"*");},' +
  'open:function(){P.postMessage({type:"r26:open"},"*");},' +
  'setHeight:function(h){P.postMessage({type:"r26:height",h:h},"*");},' +
  'onLang:function(f){on("lang",f);},' +
  'onTheme:function(f){on("theme",f);},' +
  'on:on};' +
  'Object.defineProperty(V,"lang",{get:function(){return L;},enumerable:true});' +
  'Object.defineProperty(V,"theme",{get:function(){return TH;},enumerable:true});' +
  'Object.defineProperty(V,"options",{value:O,enumerable:true});' +
  'Object.defineProperty(V,"placement",{value:' + jsString(placement === 'feed' || placement === 'panel' ? placement : '') + ',enumerable:true});' +
  'window.viewer=V;' +
  '})();<\/script>';
}

// Смена языка: подписи постера, title и lang кадра, сообщение внутрь.
Texts.onChange((ev) => { for (const h of Array.from(mounted)) h._relabel(ev); });

// Смена темы хозяина (data-theme корня): внутрь — r26:theme, рантайм обновляет viewer.theme и зовёт viewer.onTheme.
if (typeof MutationObserver !== 'undefined' && typeof document !== 'undefined') {
  new MutationObserver(() => {
    const theme = hostTheme();
    for (const h of Array.from(mounted)) h._post({type: 'r26:theme', theme});
  }).observe(document.documentElement, {attributes: true, attributeFilter: ['data-theme']});
}

// Роутинг сообщений из iframe: по e.source, у sandbox-контента origin 'null'.
if (typeof window !== 'undefined') {
  window.addEventListener('message', (e) => {
    const d = e.data;
    if (!d || typeof d.type !== 'string' || d.type.slice(0, 4) !== 'r26:') return;
    for (const h of mounted) {
      if (h._iframe && h._iframe.contentWindow === e.source) {
        if (d.type === 'r26:height') h._requestHeight(+d.h || 0);
        else if (d.type === 'r26:state') h._acceptState(d.state);
        else if (d.type === 'r26:call') h._acceptCall(d);
        else if (d.type === 'r26:value') h._acceptValue(d.value);
        else if (d.type === 'r26:open') h._acceptOpen();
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
    e.preventDefault();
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
    e.preventDefault();
    e.stopPropagation();   // слот не должен открыть второй раз
    o.onOpen(o.chunk);
  };

  const ctrl = {
    node, opts: null, kind: 'iframe',
    _iframe: null, _temp: 'cold', _pendingTemp: null,
    _pendingH: 0, _extVp: null, _lastSent: '',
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
      const fail = (code, msg) => this._reply({type: 'r26:reply', id, ok: false, code,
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
        this._reply({type: 'r26:reply', id, ok: true, contentType: res && res.contentType, payload}, tr);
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
      if (ev && ev.reason === 'lang') this._post({type: 'r26:lang', lang: Texts.lang()});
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
      this._post({type: 'r26:lang', lang: Texts.lang()});
      this._post({type: 'r26:theme', theme: hostTheme()});
      if (this._state === undefined && this.stateKey) this._state = Lifecycle.peek(this.stateKey);
      if (this._state !== undefined) this._post({type: 'r26:restore', state: this._state});
      this._post({type: 'r26:lod', lod: this._lod});
      this._post({type: 'r26:show'});
    },

    onShow(key, ctx) {
      this._key = key;
      this._state = ctx ? ctx.state : undefined;
      if (ctx && ctx.lod != null) this._lod = this.heavyLod = ctx.lod | 0;
      if (this._iframe) this._onFrameLoad();
      Ticker.request();
    },
    onHide() {
      if (!this._iframe) return this._state;
      this._post({type: 'r26:hide'});
      return new Promise((res) => {
        (this._hideWaiters || (this._hideWaiters = [])).push(res);
        setTimeout(() => res(this._state), HIDE_WAIT_MS);
      });
    },
    onLODChanged(lod) {
      // Опция тоже: иначе следующий update() строки вернул бы старый LOD.
      if (this.opts && this.opts.lod != null) this.opts.lod = lod | 0;
      this._lod = this.heavyLod = lod | 0;
      this._post({type: 'r26:lod', lod: this._lod});
      Ticker.request();
    },

    mount(host, opts) {
      host.appendChild(node);
      mounted.add(this);
      Heavy.register(this);
      node.addEventListener('pointerenter', used);
      node.addEventListener('pointerdown', used);
      node.addEventListener('focusin', used);
      poster.addEventListener('click', revive);
      poster.addEventListener('dblclick', onPosterDbl);
      poster.addEventListener('keydown', onKey);
      this.update(opts);
      Ticker.request();
    },

    update(opts) {
      const o = this.opts = Object.assign({}, this.opts || {}, opts || {});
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
      const m = metrics();
      const h0 = Math.max(m.minH, Math.min(m.maxH, +o.height || m.minH));
      node.style.height = h0.toFixed(0) + 'px';
      Ticker.request();
    },

    // Геометрия от внешнего хозяина (граф): {x,y,w,h,scale,gesture}.
    // Пока задана — layout не читаем вовсе.
    setViewport(v) { this._extVp = v || null; Ticker.request(); },

    _requestHeight(h) {
      if (!h) return;
      const m = metrics();
      this._pendingH = Math.max(m.minH, Math.min(m.maxH, h));
      Ticker.request();
    },

    _queueTemp(t) {
      if (t !== this._temp) { this._pendingTemp = t; Ticker.request(); }
    },

    _queueBroadcast(rect, scale, vis, vw, vh, gesture) {
      if (!this._iframe || this._temp === 'cold') return;
      const msg = {
        type: 'r26:viewport',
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
      if (this._pendingH) {
        node.style.height = this._pendingH.toFixed(0) + 'px';
        this._pendingH = 0;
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
        f.srcdoc = runtime(Texts.lang(), hostTheme(),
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
      poster.removeEventListener('click', revive);
      poster.removeEventListener('dblclick', onPosterDbl);
      poster.removeEventListener('keydown', onKey);
      this._abortCalls();
      if (this._iframe) { node.removeChild(this._iframe); this._iframe = null; }
      if (node.parentNode) node.parentNode.removeChild(node);
    },

    reset() {
      this.unmount();
      this.opts = null;
      this._temp = 'cold'; this._pendingTemp = null; this._pendingH = 0;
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
