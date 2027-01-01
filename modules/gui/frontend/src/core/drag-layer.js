// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* СЛОЙ ПЕРЕТАСКИВАНИЯ — один на приложение, единственный владелец переноса «взял элемент — бросил на цель»
   (либа — Л-35, движок — Д-34).

   Слой — div поверх всего (fixed, inset 0, сквозной для мыши), его отдают контролам-источникам (лента: dragLayer). Контрол
   сам кладёт в слой копию элемента и зовёт onDragStart — источник передаёт её сюда: carry(info, payload, end).
   Дальше всё здесь: копия едет за указателем (transform — наш, Л-35 п. 4), цели узнают «начали / двигается / отпустили»,
   Esc — отмена. Цель на отпускании отвечает: { ok: true } — бросок принят (копия гаснет), { ok: false, note? } — нельзя
   (копия улетает обратно и гаснет; note — подсказка у курсора). Никто не взял — тоже обратно. Конец копии — end(node)
   источника (у ленты — feed.endDrag: убирает копию и возвращает вид исходнику).

   Два режима (владелец, 19.10.2026):
   - ПЕРЕТАСКИВАНИЕ — нажал и тащит: бросок — по отпусканию кнопки;
   - ЛИПКИЙ — щёлкнул по элементу (человек думал, что это кнопка): копия прилипает к курсору без нажатой кнопки;
     щелчок левой — бросок в эту точку (по ноде — применить, мимо — отмена), правая кнопка или Esc — отмена. Щелчки,
     которые поймал перенос, дальше не идут (граф их не видит). carry(info, payload, end, { sticky: true }).

   Тень (владелец, 19.10): элемент «приподнимается» над экраном — под копией тень (спрайт размытого прямоугольника движка,
   32:9, по теме), плавно проявляется и чуть отъезжает вправо-вниз; на броске / отмене — опускается обратно.

   У каждой копии собственный owner до ответа цели. События цели:
   start(payload, x, y, owner), move(x, y, owner, event), control(owner, event),
   release(owner) при отпускании, drop(x, y, owner) → результат | Promise | null (не моё),
   end(owner) при завершении, accepts?(x, y, owner) для браузера. Слушатель без drop — только наблюдает за переносом (линии связей глушат
   подсказки, links-layer.js).

   ФАЙЛЫ ИЗ ОС (проводник, рабочий стол) — второй вид переноса, тот же договор целей: payload { kind: 'files', files }.
   Ведёт его браузер, а не мы: копию рисует ОС, указатель приходит только событиями dragover (колеса и обычных событий
   мыши во время такого переноса браузер не шлёт — работает автопан у края, зум колесом нет). Слой слушает их на окне:
   начало — первый dragover с файлами, движение — каждый, бросок — drop (файлы читаются только в нём: payload.files
   заполняется на броске), конец — бросок, уход за окно, Esc (браузер отменяет перенос) или тишина дольше QUIET_MS.
   Над открытым полем ввода (.ctrl-composer) файл принимает само поле — слой бросок не трогает. Мимо целей бросок
   запрещён (dropEffect none): браузер не уйдёт открывать файл вместо страницы. Цели говорят «можно сюда» через
   accepts(x, y) — по нему браузер показывает курсор «копировать» или «нельзя».
   say(text, x, y) — короткая реплика у точки экрана (реакция «уже умею» и подсказки отказа; анимацию — придумать). */

import { Theme } from './theme.js';

const BACK_MS = 220, FADE_MS = 140, SAY_MS = 1600;
const QUIET_MS = 1200;   // файлы из ОС: dragover идёт и без движения (раз в ~350 мс); тишина дольше — переноса нет
// тень: спрайт 32:9 атласа теней движка (vendor/engine/assets/shadow; ядро — прямоугольник под элементом, по альфе)
const SHADOW = {
  src: (theme) => `vendor/engine/assets/shadow/shadow_${theme === 'light' ? 'light' : 'dark'}_atlas.png`,
  atlas: [600, 2304], rect: [0, 1960, 600, 344], core: [122, 116, 357, 115],
  lift: [7, 10], liftMs: 200, opacity: { dark: 0.7, light: 0.9 },
};

let layer = null;
const targets = new Set();
const carries = new Map();
let serial = 0;   // { node, shadow, pointerId, sticky, offsetX, offsetY, x0, y0, payload, end, x, y, busy }

function el() {
  if (layer) return layer;
  layer = document.createElement('div');
  layer.className = 'drag-layer';
  // без transform / filter / contain: копия в position: fixed считается от окна (Л-35, «важно про слой»)
  layer.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147482000;';
  document.body.appendChild(layer);
  return layer;
}

// тень под копией: тот же прямоугольник, растянутый так, чтобы ядро спрайта легло под элемент
function makeShadow(n, c) {
  const [aw, ah] = SHADOW.atlas, [rx, ry, rw, rh] = SHADOW.rect, [cx, cy, cw, ch] = SHADOW.core;
  const w = parseFloat(n.style.width) || n.offsetWidth, h = parseFloat(n.style.height) || n.offsetHeight;
  const kx = w / cw, ky = h / ch, theme = Theme.get();
  const s = document.createElement('div');
  s.className = 'drag-shadow';
  const st = s.style;
  st.position = 'fixed';
  st.left = (parseFloat(n.style.left) - cx * kx) + 'px';
  st.top = (parseFloat(n.style.top) - cy * ky) + 'px';
  st.width = rw * kx + 'px'; st.height = rh * ky + 'px';
  st.backgroundImage = `url("${SHADOW.src(theme)}")`;
  st.backgroundSize = `${aw * kx}px ${ah * ky}px`;
  st.backgroundPosition = `${-rx * kx}px ${-ry * ky}px`;
  st.pointerEvents = 'none';
  st.opacity = '0';
  st.scale = '0.97';
  st.transition = `opacity ${SHADOW.liftMs}ms ease, translate ${SHADOW.liftMs}ms ease, scale ${SHADOW.liftMs}ms ease`;
  n.parentNode.insertBefore(s, n);
  requestAnimationFrame(() => {   // поднялся: тень проявляется и отъезжает вправо-вниз, элемент чуть крупнее
    if (c.done) return;
    st.opacity = String(SHADOW.opacity[theme === 'light' ? 'light' : 'dark']);
    st.translate = `${SHADOW.lift[0]}px ${SHADOW.lift[1]}px`;
    st.scale = '1.02';
    n.style.transition = `scale ${SHADOW.liftMs}ms ease`;
    n.style.scale = '1.015';
  });
  return s;
}

function place(c, x, y) {
  c.mark.style.transform = `translate(${x + 12}px, ${y + 14}px)`;
  c.x = x; c.y = y;
  const t = `translate(${x - c.offsetX - c.x0}px, ${y - c.offsetY - c.y0}px)`;
  c.node.style.transform = t;
  if (c.shadow) c.shadow.style.transform = t;
}

function each(fn) {
  for (const t of targets) {
    try { fn(t); } catch (e) { console.error('[перетаскивание] цель упала:', e); }
  }
}

function gesture(pointerId, pointerType) {
  const c = {pointerId, pointerType, number: ++serial, cancelled: false};
  c.cancel = () => finish(c, false, null, true);
  return c;
}

function refreshCursor() {
  document.documentElement.toggleAttribute('data-carrying', !!mouse());
}

function finish(c, ok, note, cancelled = false) {
  if (c.done) return;
  c.done = true;
  c.cancelled = cancelled;
  if (c === ext) { extEnd(); return; }
  if (carries.get(c.pointerId) === c) carries.delete(c.pointerId);
  c.release?.();
  refreshCursor();
  each(t => t.end?.(c));
  c.mark.remove();
  const n = c.node, s = c.shadow;
  if (note) say(note, c.x, c.y);
  // опускается: тень гаснет и подъезжает под элемент
  n.style.scale = '1';
  if (s) { s.style.opacity = '0'; s.style.translate = '0px 0px'; s.style.scale = '0.97'; }
  if (ok) {
    n.style.transition = `opacity ${FADE_MS}ms ease, scale ${FADE_MS}ms ease`;
    n.style.opacity = '0';
    setTimeout(() => { if (s) s.remove(); c.end(n); }, Math.max(FADE_MS, SHADOW.liftMs));
  } else {
    const tr = `transform ${BACK_MS}ms ease, opacity ${FADE_MS}ms ${BACK_MS - 40}ms`;
    n.style.transition = tr + `, scale ${BACK_MS}ms ease`;
    n.style.transform = 'translate(0px, 0px)';
    n.style.opacity = '0';
    if (s) { s.style.transition += ', ' + tr; s.style.transform = 'translate(0px, 0px)'; }
    setTimeout(() => { if (s) s.remove(); c.end(n); }, BACK_MS + FADE_MS);
  }
}

function mouse() {
  for (const c of carries.values()) if (typeof c.pointerId === 'number' && c.pointerType === 'mouse') return c;
}

function eat(e) {
  e.preventDefault?.();
  e.stopImmediatePropagation?.();
}

async function offer(c, x, y) {
  for (const t of targets) {
    if (c.cancelled) break;
    if (!t.drop) continue;
    try {
      const result = await t.drop(x, y, c);
      if (result) return result;
    } catch (err) {
      console.error('[перетаскивание] цель упала:', err);
      break;
    }
  }
}

async function dropAt(c, x, y) {
  place(c, x, y);
  c.busy = true;
  c.unfollow?.();
  each(t => t.release?.(c));
  const result = await offer(c, x, y);
  finish(c, !!result?.ok, result?.note);
}

function input(c, e) {
  if (!c || c.done) return false;
  if (e.type === 'keydown' && e.code === 'Escape') { c.cancel(); return true; }
  if (c.busy) return false;
  if (e.type === 'pointercancel') { c.cancel(); return true; }
  if (e.type === 'pointermove') {
    if (!c.sticky && !e.buttons) { c.cancel(); return true; }
    place(c, e.clientX, e.clientY);
    each(t => t.move?.(c.x, c.y, c, e));
    return true;
  }
  if (e.type === 'pointerup' && !c.sticky) {
    dropAt(c, e.clientX, e.clientY);
    return true;
  }
  if (e.type === 'pointerdown' && c.sticky) {
    if (e.button === 0) dropAt(c, e.clientX, e.clientY);
    else c.cancel();
    return true;
  }
  for (const t of targets) if (t.control?.(c, e)) return true;
  return false;
}

// Только продолжение принятого липкого щелчка. Следующий down даже
// того же указателя начинает новый жест и не попадает под подавление.
const consumed = new Map();
function native(e) {
  const id = e.pointerId;
  let c = carries.get(id);
  if (e.type === 'pointerdown') {
    consumed.delete(id);
    // Новое касание получает новый pointerId. Липкий тап может продолжить
    // только следующее касание, а мышь и перо сохраняют свои ключи.
    if (!c && e.pointerType === 'touch') {
      c = [...carries.values()].find(a => a.sticky && !a.busy && a.pointerType === 'touch' && typeof a.pointerId === 'number');
    }
    if (!c?.sticky || c.busy) return;
    consumed.set(id, c.number);
    eat(e);
  } else if (consumed.has(id) && e.type !== 'pointermove') {
    if (e.type === 'pointercancel') consumed.delete(id);
    else {
      const number = consumed.get(id);
      setTimeout(() => { if (consumed.get(id) === number) consumed.delete(id); }, 600);
    }
    eat(e);
    return;
  }
  input(c, e);
}
function nativeCommand(e) {
  let c = mouse();
  if (!c && e.type !== 'wheel') {
    for (const a of carries.values()) if (typeof a.pointerId === 'number') {
      if (c) return;
      c = a;
    }
  }
  if (c && input(c, e)) eat(e);
}

let ext = null;   // { payload, x, y, quiet }
const hasFiles = (dt) => !!dt && Array.prototype.indexOf.call(dt.types || [], 'Files') >= 0;
// поле ввода, которое примет файл само (у поля либы — свой приём файлов; закрытое поле не в счёт)
const composerAt = (e) => (e.target && e.target.closest ? e.target.closest('.ctrl-composer') : null);
function extQuiet() { clearTimeout(ext.quiet); ext.quiet = setTimeout(() => extEnd(), QUIET_MS); }
function extEnd() {
  if (!ext) return;
  clearTimeout(ext.quiet);
  const c = ext;
  ext = null;
  each(t => t.end?.(c));
}
function onExtOver(e) {
  if (!hasFiles(e.dataTransfer)) return;
  const x = e.clientX, y = e.clientY;
  if (!ext) {
    for (const c of carries.values()) if (typeof c.pointerId === 'number' && c.pointerType === 'mouse' && !c.busy) c.cancel();
    ext = Object.assign(gesture(null, 'files'), {payload: {kind: 'files', files: null}, x, y, quiet: 0});
    each((t) => t.start && t.start(ext.payload, x, y, ext));
  }
  ext.x = x; ext.y = y;
  extQuiet();
  if (e.type === 'dragover') each((t) => t.move && t.move(x, y, ext));
  if (composerAt(e)) return;                                 // поле ввода решает само
  e.preventDefault();                                        // иначе бросок не придёт, а браузер откроет файл
  let ok = false;
  for (const t of targets) { try { if (t.accepts && t.accepts(x, y, ext)) { ok = true; break; } } catch (err) { console.error('[перетаскивание] цель упала:', err); } }
  e.dataTransfer.dropEffect = ok ? 'copy' : 'none';
}
function onExtLeave(e) {
  // ушёл за окно: relatedTarget пуст (между элементами страницы он есть); вернётся — dragover начнёт заново
  if (ext && !e.relatedTarget) { clearTimeout(ext.quiet); ext.quiet = setTimeout(() => extEnd(), 80); }
}
async function onExtDrop(e) {
  if (!hasFiles(e.dataTransfer)) return;
  if (!ext) onExtOver(e);
  const c = ext;
  if (composerAt(e)) { extEnd(); return; }                   // взяло поле ввода
  e.preventDefault();
  const dt = e.dataTransfer;
  let list = dt.files && dt.files.length ? Array.from(dt.files) : [];
  if (!list.length && dt.items) list = Array.from(dt.items).filter((it) => it.kind === 'file').map((it) => it.getAsFile()).filter(Boolean);
  c.payload.files = list.filter((f) => f && (f.size > 0 || f.type));
  const x = e.clientX, y = e.clientY;
  clearTimeout(c.quiet);
  const res = c.payload.files.length ? await offer(c, x, y) : null;
  if (ext === c) extEnd();
  if (res && res.note) say(res.note, x, y);
}
if (typeof window !== 'undefined') {
  for (const name of ['pointerdown', 'pointermove', 'pointerup', 'pointercancel']) window.addEventListener(name, native, true);
  for (const name of ['click', 'contextmenu']) window.addEventListener(name, e => {
    const id = e.pointerId ?? mouse()?.pointerId;
    if (consumed.has(id)) {
      eat(e);
      if (name === 'click') consumed.delete(id);
    } else {
      const c = carries.get(id);
      if (c?.sticky && !c.busy) eat(e);
    }
  }, true);
  window.addEventListener('keydown', nativeCommand, true);
  window.addEventListener('keyup', nativeCommand, true);
  window.addEventListener('wheel', nativeCommand, {capture: true, passive: false});
  window.addEventListener('dragenter', onExtOver, true);
  window.addEventListener('dragover', onExtOver, true);
  window.addEventListener('dragleave', onExtLeave, true);
  window.addEventListener('drop', onExtDrop, true);
  const reset = () => {
    consumed.clear();
    for (const c of carries.values()) c.cancel();
    extEnd();
  };
  window.addEventListener('blur', reset);
  document.addEventListener('visibilitychange', () => { if (document.hidden) reset(); });
}
// Реплика у точки экрана: всплывает и гаснет (заготовка — анимацию реакции придумать)
export function say(text, x, y) {
  if (!text) return;
  const b = document.createElement('div');
  b.className = 'drag-say';
  b.textContent = text;
  b.style.left = Math.round(x + 14) + 'px';
  b.style.top = Math.round(y - 10) + 'px';
  el().appendChild(b);
  requestAnimationFrame(() => b.setAttribute('data-on', ''));
  setTimeout(() => b.removeAttribute('data-on'), SAY_MS);
  setTimeout(() => b.remove(), SAY_MS + 400);
}

export const DragLayer = {
  get el() { return el(); },
  get active() { return carries.values().next().value?.payload || ext?.payload || null; },
  addTarget(t) { targets.add(t); return () => targets.delete(t); },
  /* Источник отдаёт копию. info — { node, pointerId, clientX, clientY, offsetX, offsetY } (у ленты — onDragStart);
     payload — что тащим (цели читают); end(node) — убрать копию у источника; opts.sticky — липкий режим (щелчок). */
  carry(info, payload, end, opts = {}) {
    const n = info.node, id = info.pointerId;
    const prev = carries.get(id);
    if (prev) {
      // У принятого броска своё подтверждение. Новая копия может начать
      // движение, пока цель ещё отвечает на предыдущий запрос.
      if (prev.busy) carries.delete(id);
      else prev.cancel();
    }
    const c = Object.assign(gesture(id, info.pointerType || 'mouse'), {
      node: n, sticky: !!(opts.sticky || info.sticky), offsetX: info.offsetX, offsetY: info.offsetY,
      x0: parseFloat(n.style.left) || 0, y0: parseFloat(n.style.top) || 0,
      payload, end, connected: info.connected, unfollow: info.unfollow, release: info.release,
    });
    c.shadow = makeShadow(n, c);
    c.mark = document.createElement('span');
    c.mark.className = 'drag-mark';
    c.mark.hidden = true;
    el().append(c.mark);
    c.indicate = state => {
      c.mark.hidden = !state;
      c.mark.dataset.state = state || '';
      c.mark.textContent = state === 'allow' ? '✓' : state === 'wait' ? '…' : '×';
    };
    carries.set(id, c);
    refreshCursor();
    place(c, info.clientX, info.clientY);
    each(t => t.start?.(payload, c.x, c.y, c));
    each(t => t.move?.(c.x, c.y, c, info));
    return {input: e => input(c, e), cancel: c.cancel};
  },
  say,
};
