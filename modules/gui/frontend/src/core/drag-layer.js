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

   Цели: addTarget({ start(payload), move(x, y), drop(x, y) → результат | Promise | null (не моё), end(),
   accepts?(x, y) → bool }) → отписка. Слушатель без drop — только наблюдает за переносом (линии связей глушат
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
let cur = null;   // { node, shadow, pointerId, sticky, offsetX, offsetY, x0, y0, payload, end, x, y, busy }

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
function makeShadow(n) {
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
    st.opacity = String(SHADOW.opacity[theme === 'light' ? 'light' : 'dark']);
    st.translate = `${SHADOW.lift[0]}px ${SHADOW.lift[1]}px`;
    st.scale = '1.02';
    n.style.transition = `scale ${SHADOW.liftMs}ms ease`;
    n.style.scale = '1.015';
  });
  return s;
}

function place(x, y) {
  const c = cur;
  c.x = x; c.y = y;
  const t = `translate(${x - c.offsetX - c.x0}px, ${y - c.offsetY - c.y0}px)`;
  c.node.style.transform = t;
  if (c.shadow) c.shadow.style.transform = t;
}

function each(fn) { for (const t of targets) { try { fn(t); } catch (e) { console.error('[перетаскивание] цель упала:', e); } } }

function listen(on) {
  const f = on ? window.addEventListener.bind(window) : window.removeEventListener.bind(window);
  f('pointermove', onMove, true);
  f('pointerup', onUp, true);
  f('pointerdown', onDown, true);
  f('pointercancel', onCancel, true);
  f('keydown', onKey, true);
  f('contextmenu', onContext, true);
  f('click', onClick, true);
}

function finish(ok, note) {
  const c = cur;
  if (!c) return;
  cur = null;
  listen(false);
  document.documentElement.removeAttribute('data-carrying');
  each((t) => t.end && t.end());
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

function onMove(e) {
  if (!cur || cur.busy || (!cur.sticky && e.pointerId !== cur.pointerId)) return;
  place(e.clientX, e.clientY);
  each((t) => t.move && t.move(e.clientX, e.clientY));
}

// бросок в точку: цели по очереди, первая взявшая решает
async function dropAt(x, y) {
  const c = cur;
  place(x, y);
  c.busy = true;   // копия стоит, пока цели решают
  let res = null;
  for (const t of targets) {
    if (!t.drop) continue;
    try { res = await t.drop(x, y); } catch (err) { console.error('[перетаскивание] цель упала:', err); res = { ok: false }; }
    if (res) break;
  }
  if (cur === c) finish(!!(res && res.ok), res && res.note);
}

function onUp(e) {
  if (!cur || cur.sticky || e.pointerId !== cur.pointerId) return;
  dropAt(e.clientX, e.clientY);
}
// липкий режим: щелчок левой — бросок, правой — отмена. Щелчок целиком (нажатие, отпускание, click, меню) перенос
// съедает — граф и прочие его не видят; хвост щелчка (отпускание и click) приходит уже после броска — его тоже
const EAT_MS = 600;
let eatUntil = 0;
function eat(e) { e.preventDefault(); e.stopPropagation(); e.stopImmediatePropagation(); }
function onDown(e) {
  if (!cur || !cur.sticky || cur.busy) return;
  eat(e);
  eatUntil = performance.now() + EAT_MS;
  if (e.button === 0) dropAt(e.clientX, e.clientY); else finish(false);
}
function onClick(e) { if (cur && cur.sticky) eat(e); }
function onContext(e) { if (cur && cur.sticky) e.preventDefault(); }
// хвост щелчка после броска / отмены липкого переноса (слушатели переноса уже сняты)
for (const type of ['pointerup', 'mouseup', 'click', 'contextmenu']) {
  window.addEventListener(type, (e) => {
    if (performance.now() >= eatUntil) return;
    eat(e);
    if (type === 'click' || type === 'contextmenu') eatUntil = 0;   // щелчок кончился
  }, true);
}
function onCancel(e) { if (cur && !cur.sticky && e.pointerId === cur.pointerId) finish(false); }
function onKey(e) { if (cur && e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); finish(false); } }

// --- файлы из ОС -----------------------------------------------------------------------------------------------------
let ext = null;   // { payload, x, y, quiet }
const hasFiles = (dt) => !!dt && Array.prototype.indexOf.call(dt.types || [], 'Files') >= 0;
// поле ввода, которое примет файл само (у поля либы — свой приём файлов; закрытое поле не в счёт)
const composerAt = (e) => (e.target && e.target.closest ? e.target.closest('.ctrl-composer') : null);
function extQuiet() { clearTimeout(ext.quiet); ext.quiet = setTimeout(() => extEnd(), QUIET_MS); }
function extEnd() {
  if (!ext) return;
  clearTimeout(ext.quiet);
  ext = null;
  each((t) => t.end && t.end());
}
function onExtOver(e) {
  if (cur || !hasFiles(e.dataTransfer)) return;
  const x = e.clientX, y = e.clientY;
  if (!ext) {
    ext = { payload: { kind: 'files', files: null }, x, y, quiet: 0 };
    each((t) => t.start && t.start(ext.payload, x, y));
  }
  ext.x = x; ext.y = y;
  extQuiet();
  if (e.type === 'dragover') each((t) => t.move && t.move(x, y));
  if (composerAt(e)) return;                                 // поле ввода решает само
  e.preventDefault();                                        // иначе бросок не придёт, а браузер откроет файл
  let ok = false;
  for (const t of targets) { try { if (t.accepts && t.accepts(x, y)) { ok = true; break; } } catch (err) { console.error('[перетаскивание] цель упала:', err); } }
  e.dataTransfer.dropEffect = ok ? 'copy' : 'none';
}
function onExtLeave(e) {
  // ушёл за окно: relatedTarget пуст (между элементами страницы он есть); вернётся — dragover начнёт заново
  if (ext && !e.relatedTarget) { clearTimeout(ext.quiet); ext.quiet = setTimeout(() => extEnd(), 80); }
}
async function onExtDrop(e) {
  if (cur || !hasFiles(e.dataTransfer)) return;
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
  let res = null;
  if (c.payload.files.length) {
    for (const t of targets) {
      if (!t.drop) continue;
      try { res = await t.drop(x, y); } catch (err) { console.error('[перетаскивание] цель упала:', err); res = { ok: false }; }
      if (res) break;
    }
  }
  if (ext === c) extEnd();
  if (res && res.note) say(res.note, x, y);
}
if (typeof window !== 'undefined') {
  window.addEventListener('dragenter', onExtOver, true);
  window.addEventListener('dragover', onExtOver, true);
  window.addEventListener('dragleave', onExtLeave, true);
  window.addEventListener('drop', onExtDrop, true);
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
  get active() { return cur ? cur.payload : ext ? ext.payload : null; },
  addTarget(t) { targets.add(t); return () => targets.delete(t); },
  /* Источник отдаёт копию. info — { node, pointerId, clientX, clientY, offsetX, offsetY } (у ленты — onDragStart);
     payload — что тащим (цели читают); end(node) — убрать копию у источника; opts.sticky — липкий режим (щелчок). */
  carry(info, payload, end, opts = {}) {
    if (cur) finish(false);
    const n = info.node;
    cur = { node: n, pointerId: info.pointerId, sticky: !!opts.sticky, offsetX: info.offsetX, offsetY: info.offsetY,
      x0: parseFloat(n.style.left) || 0, y0: parseFloat(n.style.top) || 0, payload, end, x: info.clientX, y: info.clientY, busy: false };
    cur.shadow = makeShadow(n);
    listen(true);
    // курсор «рука взяла» на всё время переноса — как у пана холста (app.css: [data-carrying])
    document.documentElement.setAttribute('data-carrying', '');
    place(info.clientX, info.clientY);
    each((t) => t.start && t.start(payload, info.clientX, info.clientY));
  },
  say,
};
