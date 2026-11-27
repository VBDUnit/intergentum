// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* СЛОЙ СВЯЗЕЙ ГРАФА — линии оверлея движка по тому, что знает links-state.js.

   - Стрелки сообщений (С-1, С-4, С-5, С-9, С-10): одна линия на пару агентов; направление — стрелками (`arrow`:
     end / start / both — линия всегда от «меньшего» id к «большему», меняются только стрелки). Агент «кому угодно» —
     своих линий нет; адресатов у агента больше LIMIT — тоже нет (значок на ноде — потом); но если линия пары есть
     (по другому агенту), стрелка в его сторону рисуется по настоящему праву. Своя комната — стиль 'link',
     через стену комнаты — 'link2' (штрихи вдвое длиннее). Высота дуги — 1.
   - Ожидания (С-3, С-6, С-7, С-10): от ноды тула ожидания к цели, сплошная ('wait'), у тула — ждун (наконечник, центр на краю ноды; С-7, С-27), стрелка у цели,
     высота дуги 1.35 — чтобы не сливаться со связью тех же нод.
   - Импульс (С-2, С-8): есть линия пары — волна по ней в сторону адресата; нет — вспышка: временная линия
     проявляется 150 мс, держится 200, гаснет 150, волна 500 мс.
   - Нарисованное человеком, пока бекенд не ответил (2.6), — «ожидающие» направления (setPending): рисуются так же,
     как права, и снимаются, когда ответ пришёл (или человек отменил).

   - Подсказка у курсора над линией (Д-23): «агент X → агент Y», «агент X ↔ агент Y», «X ждёт агента Y»; язык сменился —
     переписываем.

   - Укладка по связям (Д-42): пары сообщений (не ожидания) уходят движку набором `setLinks` — связанные ноды одной
     комнаты встают ближе; набор передаётся только когда он сменился (движок на каждый набор пересчитывает укладку).
   - Связь вдоль родословной (Д-43, владелец 07.11): включено `setLineageHeads` — связь предка с потомком одной
     комнаты движок рисует наконечниками на линии родословной вместо отдельной дуги; слой линию заводит как обычно.

   Сверка — по флагу «что-то поменялось», в такте графа после engine.frame (тела уже родились). Нет тела у конца —
   пропускаем и пробуем снова через RETRY_MS. Активность умерла — движок снимает её линии, даже если тело осталось бусиной,
   здесь это видно как !isLive. Владеем только своими линиями. */

import { KIND, AF } from '../../world/world.js';
import { FLY_SEC, flySecTo } from './fly.js';
import { T, resolve, Lang } from '../../core/lang/index.js';
import { linkTexts as LT } from '../../links/texts.js';
import { phrases, kindOfIn } from '../../links/names.js';
import { DragLayer } from '../../core/drag-layer.js';

export const LIMIT = 12;
const RETRY_MS = 250;
const LINK = 'link', LINK_CROSS = 'link2', WAIT = 'wait';
const FLASH = { inMs: 150, holdMs: 200, outMs: 150, glowMs: 500 };

// fly(ids, sec) — перелёт по команде человека (graph-view: userFly — одна дверь для перелётов интерфейса)
export function createLinksLayer(engine, binding, mirror, links, host, fly, inView) {
  const ov = engine.overlay;
  const A = mirror.A;
  const lines = new Map();         // ключ → { h, from, to, asset, arrow, head }
  const pending = new Map();       // ключ пары → { a, b, ab, ba, stamp } — нарисовано человеком, ждём бекенд
  let pendingSeq = 0;
  let dirty = true, retryAt = 0;
  // какие линии кликабельны: 'nav' — без режима, линия с концом за кадром (С-28); 'erase' — стёрка (все связи, ожидания —
  // при праве; С-21); 'off' — рисование
  // allowed(line) — что разрешено стирать (ответ бекенда при входе в стёрку, 2.8): line = { kind: 'pair'|'wait', from, to }
  const click = { mode: 'nav', waits: false, allowed: null };
  const wake = () => { engine.wakeUpDude(); };
  engine.setLineageHeads(true);
  // связи для укладки (Д-42): пары сообщений; набор уходит движку, только если сменился
  let layoutSig = '';
  function feedLayout(want) {
    const pairs = [];
    for (const [k, d] of want) if (k[0] === 'p') pairs.push([d.from, d.to]);   // вес — по умолчанию движка
    const sig = pairs.map((p) => p[0] + '|' + p[1]).sort().join(',');
    if (sig === layoutSig) return;
    layoutSig = sig;
    engine.setLinks(pairs);
  }

  const slotOf = (id) => { const a = mirror.byId.get(id); return a === undefined ? -1 : a; };
  const aliveAgent = (id) => { const a = slotOf(id); return a >= 0 && A.present[a] && A.kind[a] === KIND.AGENT && (A.flags[a] & AF.ALIVE) !== 0; };
  const alive = (id) => { const a = slotOf(id); return a >= 0 && A.present[a] && (A.flags[a] & AF.ALIVE) !== 0; };
  const sameRoom = (x, y) => A.room[slotOf(x)] === A.room[slotOf(y)];
  const pairKey = (x, y) => (x < y ? `${x}|${y}` : `${y}|${x}`);
  // подсказка линии: пара — по стрелкам (from → to всегда «меньший» → «больший»), ожидание — тул ждёт цель
  const kindOf = kindOfIn(mirror);
  const names = (x, y) => phrases(kindOf(x), x, kindOf(y), y, Lang.current());
  // Пока что-то переносят (элемент палитры над нодами — core/drag-layer.js), подсказки линий молчат: курсор занят
  // переносом, подсказка «агент X → агент Y» тут не к месту (владелец, 19.10.2026). Подсказку показывает движок по
  // тексту линии — молчание = текста нет (null), после переноса тексты возвращаются.
  let muted = false;
  function tipOf(k, from, to, arrow) {
    if (muted) return null;
    if (k[0] === 'w') return resolve(T(LT.lineWait, names(from, to)));
    if (arrow === 'both') return resolve(T(LT.lineTwo, names(from, to)));
    return arrow === 'start' ? resolve(T(LT.lineOne, names(to, from))) : resolve(T(LT.lineOne, names(from, to)));
  }

  // желаемые линии: ключ → { from, to, asset, arrow | head, heightMul }
  function desired() {
    const out = new Map();
    const pairs = new Map();
    const dir = (x, y) => {
      const k = pairKey(x, y);
      let p = pairs.get(k);
      if (!p) pairs.set(k, (p = { a: x < y ? x : y, b: x < y ? y : x, ab: false, ba: false }));
      if (x === p.a) p.ab = true; else p.ba = true;
    };
    for (const [x, r] of links.rights) {
      if (!aliveAgent(x)) continue;
      const to = [];
      if (!r.any) for (const y of r.targets) to.push(y);
      if (!r.crossAny) for (const y of r.cross) to.push(y);
      if (to.length > LIMIT) continue;
      for (const y of to) if (y !== x && aliveAgent(y)) dir(x, y);
    }
    for (const p of pending.values()) {
      if (!aliveAgent(p.a) || !aliveAgent(p.b)) continue;
      if (p.ab) dir(p.a, p.b);
      if (p.ba) dir(p.b, p.a);
    }
    // Линия пары появляется по явным адресатам, а стрелки — по настоящим правам: агент «кому угодно» своих линий не
    // заводит, но если линия пары есть, его направление тоже показываем (иначе двусторонняя выглядит односторонней).
    for (const [k, p] of pairs) {
      const sr = sameRoom(p.a, p.b);
      if (!p.ab && links.canWrite(p.a, p.b, sr) === true) p.ab = true;
      if (!p.ba && links.canWrite(p.b, p.a, sr) === true) p.ba = true;
      out.set('p:' + k, { from: p.a, to: p.b, asset: sr ? LINK : LINK_CROSS,
        arrow: p.ab && p.ba ? 'both' : p.ab ? 'end' : 'start', head: null, heightMul: 1 });
    }
    for (const [tool, w] of links.waits) {
      if (!alive(tool) || !alive(w.target)) continue;
      out.set('w:' + tool, { from: tool, to: w.target, asset: WAIT, arrow: null, head: { start: 'waiter', end: 'arrow' }, heightMul: 1.35 });
    }
    return out;
  }

  const erasable = (k, c) => (k[0] === 'p' || click.waits) && (!click.allowed || click.allowed({ kind: k[0] === 'p' ? 'pair' : 'wait', from: c.from, to: c.to }));
  const clickableKey = (k, c) => (click.mode === 'erase' ? erasable(k, c) : click.mode === 'nav' ? !!c.nav : false);

  function reconcile(now) {
    dirty = false;
    let missing = false;
    const want = desired();
    feedLayout(want);
    for (const [k, d] of want) {
      const bf = binding.nodeOfActivity(d.from), bt = binding.nodeOfActivity(d.to);
      const cur = lines.get(k);
      if (bf < 0 || bt < 0) {
        missing = true;
        if (cur) { ov.remove(cur.h); lines.delete(k); }
        continue;
      }
      if (cur && ov.isLive(cur.h) && cur.bf === bf && cur.bt === bt && cur.asset === d.asset) {
        if (cur.arrow !== d.arrow && d.arrow) { ov.set(cur.h, { arrow: d.arrow, tooltip: tipOf(k, d.from, d.to, d.arrow) }); cur.arrow = d.arrow; }
        continue;
      }
      if (cur) ov.remove(cur.h);
      const spec = { from: bf, to: bt, asset: d.asset, clickable: clickableKey(k, { from: d.from, to: d.to, nav: false }), heightMul: d.heightMul, data: { связь: k },
        tooltip: tipOf(k, d.from, d.to, d.arrow) };
      if (d.head) spec.head = d.head; else spec.arrow = d.arrow;
      const h = ov.addLink(spec);
      if (h >= 0) lines.set(k, { h, bf, bt, asset: d.asset, arrow: d.arrow, from: d.from, to: d.to, nav: false });
      if (h >= 0) navDirty = true;
      else { lines.delete(k); missing = true; }
    }
    for (const [k, cur] of lines) if (!want.has(k)) { ov.remove(cur.h, { fadeMs: 200 }); lines.delete(k); }
    retryAt = missing ? now + RETRY_MS : 0;
    if (click.mode === 'nav' && navDirty) navCheck();
    wake();
  }

  function pulse({ from, to, tool }) {
    if (!alive(from) || !alive(to)) return;
    const bf = binding.nodeOfActivity(from), bt = binding.nodeOfActivity(to);
    if (bf < 0 || bt < 0) return;
    const cur = lines.get('p:' + pairKey(from, to));
    if (cur && ov.isLive(cur.h)) {
      ov.glow(cur.h, { dir: cur.bf === bf ? 'forward' : 'back', ms: FLASH.glowMs });
      wake();
      return;
    }
    const asset = tool === 'interroom_send_message' ? LINK_CROSS : LINK;
    const h = ov.addLink({ from: bf, to: bt, asset, arrow: 'end', opacity: 0, clickable: false, heightMul: 1, data: { вспышка: true } });
    if (h < 0) return;
    ov.fade(h, 1, FLASH.inMs);
    ov.glow(h, { dir: 'forward', ms: FLASH.glowMs });
    setTimeout(() => { if (ov.isLive(h)) { ov.remove(h, { fadeMs: FLASH.outMs }); wake(); } }, FLASH.inMs + FLASH.holdMs);
    wake();
  }

  // --- ЛИНИЯ КАК ПУТЕВОДНАЯ НИТЬ (С-28) -------------------------------------------------------------------------
  // Без режима линия кликабельна, только пока хотя бы один её конец за кадром — за пределами экрана по геометрии
  // (не «мелкий, не нарисован»). Щелчок: обе ноды влезают в кадр так, что карточки читаются (высота меньшей ≥ READ_PX
  // после вписывания) — вписать обе; не влезают — лететь к той, что за кадром (за кадром обе — к той, что ближе к месту
  // щелчка). Кто в кадре — хаб in-view.js (событие движка onInViewChanged, Д-22: приходит, когда камера встала, или когда
  // тела въехали / уехали сами); набор id тел движка («i.gen») держит он.
  // Перелёт к одной (дальней) ноде — время по длине пути (fly.js). Вписать обе — FLY_SEC.
  const READ_PX = 120, FIT_PAD = 60;
  let navDirty = true;
  const onScreen = (b) => inView.has(engine.nodeIdOf(b));
  function navCheck() {
    navDirty = false;
    for (const c of lines.values()) {
      if (!ov.isLive(c.h)) continue;
      const off = !onScreen(c.bf) || !onScreen(c.bt);
      if (off !== c.nav) { c.nav = off; ov.set(c.h, { clickable: off }); }
    }
  }
  const offInView = inView.watch(() => {
    if (click.mode === 'nav') navCheck(); else navDirty = true;
    wake();
  });
  function navigate(h, sx, sy) {
    let c = null;
    for (const x of lines.values()) if (x.h === h) { c = x; break; }
    if (!c) return;
    const rA = engine.screenRectOf(c.bf), rB = engine.screenRectOf(c.bt);
    if (!rA || !rB) return;
    const ins = engine.getViewInsets();
    const availW = host.clientWidth - ins.left - ins.right - 2 * FIT_PAD, availH = host.clientHeight - ins.top - ins.bottom - 2 * FIT_PAD;
    const x0 = Math.min(rA.x, rB.x), y0 = Math.min(rA.y, rB.y), x1 = Math.max(rA.x + rA.w, rB.x + rB.w), y1 = Math.max(rA.y + rA.h, rB.y + rB.h);
    const k = Math.min(availW / Math.max(1, x1 - x0), availH / Math.max(1, y1 - y0));
    if (Math.min(rA.h, rB.h) * k >= READ_PX) { fly([c.bf, c.bt], FLY_SEC); return; }
    const offA = !onScreen(c.bf), offB = !onScreen(c.bt);
    const d = (r) => Math.hypot(r.x + r.w / 2 - sx, r.y + r.h / 2 - sy);
    const toA = offA && offB ? d(rA) <= d(rB) : offA;
    const b = toA ? c.bf : c.bt;
    fly([b], flySecTo(engine, host, b));
  }

  const retip = () => { for (const [k, c] of lines) if (ov.isLive(c.h)) ov.set(c.h, { tooltip: tipOf(k, c.from, c.to, c.arrow) }); wake(); };
  const offs = [
    DragLayer.addTarget({ start() { muted = true; retip(); }, end() { muted = false; retip(); } }),
    links.watch((what) => {
      if (what === 'view') pending.clear();
      dirty = true;
    }),
    links.onPulse(pulse),
    mirror.watch(() => { dirty = true; }),
    Lang.watch(retip),
  ];

  return {
    tick(now) { if (dirty || (retryAt && now >= retryAt)) reconcile(now); },
    dueMs(now) { return dirty ? 0 : retryAt ? Math.max(0, retryAt - now) : Infinity; },
    // линия пары (для поля описания у дуги) — хэндл или -1
    handleOf(x, y) { const c = lines.get('p:' + pairKey(x, y)); return c && ov.isLive(c.h) ? c.h : -1; },
    // живые линии ожиданий: [{ tool, target, h }] (режиссёр — сцена «вдоль стрелки»)
    // линии пар (связи) — { a, b, h }: живые
    pairLines() { const out = []; for (const [k, c] of lines) if (k[0] === 'p' && ov.isLive(c.h)) out.push({ a: c.from, b: c.to, h: c.h }); return out; },
    waitLines() { const out = []; for (const [k, c] of lines) if (k[0] === 'w' && ov.isLive(c.h)) out.push({ tool: c.from, target: c.to, h: c.h }); return out; },
    // нарисовано человеком: x → y (и y → x, если both) → метка рисования; снять — clearPending(x, y, метка). Снимает
    // только своё: ответ на прежнее рисование той же пары, пришедший позже нового, новую линию не тронет.
    setPending(x, y, both) {
      if (links.archived) return null;
      const k = pairKey(x, y), a = x < y ? x : y;
      const p = pending.get(k) || { a, b: a === x ? y : x, ab: false, ba: false, stamp: 0 };
      if (x === p.a || both) p.ab = true;
      if (x === p.b || both) p.ba = true;
      p.stamp = ++pendingSeq;
      pending.set(k, p);
      dirty = true;
      return p.stamp;
    },
    clearPending(x, y, stamp) {
      const k = pairKey(x, y), p = pending.get(k);
      if (!p || (stamp !== undefined && p.stamp !== stamp)) return;
      pending.delete(k); dirty = true;
    },
    reconcileNow(now) { reconcile(now); },
    // кто кликабелен: 'nav' (без режима) | 'erase' (стёрка; waits — и линии ожиданий; allowed(line) — что разрешил бекенд,
    // null — всё) | 'off' (рисование); вспышки — никогда
    setClickMode(mode, waits, allowed) {
      click.mode = mode; click.waits = !!waits; click.allowed = allowed || null;
      for (const [k, c] of lines) { c.nav = false; if (ov.isLive(c.h)) ov.set(c.h, { clickable: clickableKey(k, c) }); }
      if (mode === 'nav') navCheck();
      wake();
    },
    navigate,
    // что за линия под хэндлом: { kind: 'pair', a, b } | { kind: 'wait', tool, target } | null
    lineOf(h) {
      for (const [k, c] of lines) if (c.h === h) return k[0] === 'p' ? { kind: 'pair', a: c.from, b: c.to, h } : { kind: 'wait', tool: c.from, target: c.to, h };
      return null;
    },
    // для отладки из консоли: сколько линий каких видов
    debug() {
      const by = { pairs: 0, waits: 0, both: 0, cross: 0, live: 0 };
      for (const [k, c] of lines) { if (k[0] === 'p') by.pairs++; else by.waits++; if (c.arrow === 'both') by.both++; if (c.asset === LINK_CROSS) by.cross++; if (ov.isLive(c.h)) by.live++; }
      return { ...by, pending: pending.size };
    },
    destroy() { offInView(); for (const off of offs) off(); for (const c of lines.values()) ov.remove(c.h); lines.clear(); engine.setLinks([]); },
  };
}
