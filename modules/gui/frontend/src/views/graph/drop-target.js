// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ГРАФ — ЦЕЛЬ ПЕРЕТАСКИВАНИЯ: элемент палитры или файлы из ОС (движок — Д-34).

   Перенос ведёт слой приложения (core/drag-layer.js); граф — одна из целей:
   - начали — модуль отвечает, на кого из НОД В КАДРЕ можно положить (palette_targets с кандидатами; хаб in-view.js);
     можно — нода обычная, остальные бледнеют (engine.setDropTargets; пока ответа нет — бледные: неизвестно — значит
     нельзя). В кадр въехали новые (камеру сдвинули, автопрокрутка у края) — досылаем пачкой (engine.addDropTargets).
     На 10 000 нод про все не спрашиваем (владелец, 17.10);
   - двигается — указатель движку (engine.dragPointer: автопан у края видимой части, пан пробелом и средней кнопкой, зум
     колесом); нода под курсором (engine.nodeAt), если её поле ввода закрыто, «нюхает» его: содержимое ноды тянется к курсору, если можно, и
     отворачивается, если нельзя («кошке невкусную еду под нос»), — сдвиг k·ln(1 + d / d0), пружиной; нода, на которую
     можно, под курсором ещё и подсвечена — эффект тел движка 'highlight' (addNodeEffect; не setHighlight — та одна на
     мир и занята наведением из дерева);
   - отпустили — переспросить модуль про эту ноду (за время переноса могло поменяться) и только потом бросок:
     palette_drop (вызовы тулов печатает модуль gui). Итог «уже было» (already) — реплика у курсора («уже умею» —
     текстом модуля); анимацию — придумать (§9).
   Узелки и комнаты целями не бывают (nodeAt их не отдаёт).

   Файлы из ОС (слой перетаскивания, payload { kind: 'files' }) — тот же путь: кандидаты, «нюханье», подсветка, автопан.
   Кто может принять — решает фронтенд сам и сразу (спрашивать модуль не о чем): живой агент или тул — у его ленты
   есть поле ввода; GUI-нода — у плашки поле задачи с вложениями. Права на отправку проверит бекенд при отправке, как
   у скрепки. Отпустили на ноду — файлы встают вложениями в её поле ввода (не отправляются): лента ноды на полном LOD —
   прямо в ней; нода мелкая или содержимое не показано — лента активности открывается в правой панели и файлы — туда.
   Над открытым полем ввода файл принимает само поле (слой бросок не трогает). */

import { DragLayer } from '../../core/drag-layer.js';
import { t } from '../../core/lang/index.js';
import { dropTexts as DT } from './texts.js';

// «нюханье»: сдвиг содержимого, px экрана ноды — K · ln(1 + d / D0); пружина — доля пути за кадр
const SNIFF = { K: 24, D0: 40, MAX: 56, SPRING: 0.22 };   // ×3–4 к первой пробе (владелец, 19.10)
const ASK_MS = 120;   // досылка кандидатов — пачкой, не чаще

export function installDropTarget({ engine, host, binding, inView, content, palettes, files, wake }) {
  let s = null;   // { kind, key, item, allow: Set, asked: Set, pend: Set, timer, over, x, y }
  // подсветка ноды под курсором (dragover): тело и хэндл эффекта движка
  let hl = { b: -1, h: -1 };
  function lightTo(act) {
    const b = act && s && s.allow.has(act) ? binding.nodeOfActivity(act) : -1;
    if (b === hl.b) return;
    if (hl.h >= 0) engine.removeNodeEffect(hl.h);
    hl = { b, h: b >= 0 ? engine.addNodeEffect(b, 'highlight') : -1 };
  }
  const actOf = (nodeId) => (nodeId ? binding.activityOfNode(+String(nodeId).split('.')[0]) : null);
  const refOf = (act) => { const i = binding.nodeOfActivity(act); return i >= 0 ? engine.nodeIdOf(i) : null; };
  const hostXY = (cx, cy) => { const r = host.getBoundingClientRect(); return [cx - r.left, cy - r.top, r]; };
  // точка над ОТКРЫТОЙ частью графа: не за краем и не под панелью поверх графа (setViewInsets) — ноды под панелью не цели
  const overGraph = (x, y, r) => { const ins = engine.getViewInsets(); return x >= ins.left && y >= ins.top && x <= r.width - ins.right && y <= r.height - ins.bottom; };

  // кандидаты → кто может принять (палитра — модуль, файлы — сразу) → можно; ответ на прошлую сессию — мимо
  const allowed = (sess, list) => (sess.kind === 'files'
    ? Promise.resolve(new Set(list.filter((a) => files.accepts(a))))
    : palettes.targets(sess.key, sess.item, list));
  function ask(acts) {
    const sess = s;
    const list = acts.filter((a) => a && !sess.asked.has(a));
    if (!list.length) return;
    for (const a of list) sess.asked.add(a);
    allowed(sess, list).then((ok) => {
      if (s !== sess) return;
      const refs = [];
      for (const a of ok) { sess.allow.add(a); const r = refOf(a); if (r) refs.push(r); }
      if (refs.length) engine.addDropTargets(refs);
      if (sess.over) { sniffTo(sess.over); lightTo(sess.over); }
      wake();
    });
  }
  const inViewActs = (ids) => ids.map(actOf).filter(Boolean);
  const offInView = inView.watch((entered) => {
    if (!s) return;
    for (const a of inViewActs(entered)) s.pend.add(a);
    if (!s.timer) s.timer = setTimeout(() => { if (!s) return; s.timer = 0; const l = [...s.pend]; s.pend.clear(); ask(l); }, ASK_MS);
  });

  // --- «нюханье» ---
  const sniffs = new Map();   // el → { x, y, tx, ty }
  let raf = 0;
  // Поле ввода ноды открыто — содержимое не «нюхает»: сдвиг увёл бы поле из виду, а в него как раз несут файл
  // (владелец, 27.10). Подсветка остаётся.
  const inputShown = (act) => { const c = content.contentOf(act); return !!(c && c.inputShown && c.inputShown()); };
  function sniffTo(act) {
    for (const v of sniffs.values()) { v.tx = 0; v.ty = 0; }
    if (act && inputShown(act)) act = null;
    const el = act ? content.elOf(act) : null, i = act ? binding.nodeOfActivity(act) : -1;
    if (el && i >= 0 && s) {
      const r = engine.screenRectOf(i);
      if (r) {
        const [x, y] = hostXY(s.x, s.y);
        const dx = x - (r.x + r.w / 2), dy = y - (r.y + r.h / 2), d = Math.hypot(dx, dy);
        const mag = Math.min(SNIFF.MAX, SNIFF.K * Math.log(1 + d / SNIFF.D0)), sign = s.allow.has(act) ? 1 : -1;
        const v = sniffs.get(el) || { x: 0, y: 0, tx: 0, ty: 0 };
        v.tx = d > 0.5 ? sign * mag * dx / d : 0; v.ty = d > 0.5 ? sign * mag * dy / d : 0;
        sniffs.set(el, v);
      }
    }
    if (!raf) raf = requestAnimationFrame(stepSniff);
  }
  function stepSniff() {
    raf = 0;
    let busy = false;
    for (const [el, v] of sniffs) {
      v.x += (v.tx - v.x) * SNIFF.SPRING; v.y += (v.ty - v.y) * SNIFF.SPRING;
      const still = Math.abs(v.tx - v.x) < 0.1 && Math.abs(v.ty - v.y) < 0.1;
      if (still) { v.x = v.tx; v.y = v.ty; } else busy = true;
      if (!v.tx && !v.ty && still) { el.style.translate = ''; sniffs.delete(el); continue; }
      el.style.translate = `${v.x.toFixed(2)}px ${v.y.toFixed(2)}px`;
    }
    if (busy) raf = requestAnimationFrame(stepSniff);
  }

  const off = DragLayer.addTarget({
    start(payload, cx, cy) {
      if (!payload || !((payload.kind === 'palette' && palettes) || (payload.kind === 'files' && files))) return;
      s = { kind: payload.kind, payload, key: payload.key, item: payload.item, allow: new Set(), asked: new Set(), pend: new Set(), timer: 0, over: null, x: cx, y: cy };
      engine.setDropTargets({ allow: [] });
      ask(inViewActs(inView.ids()));
      wake();
    },
    move(cx, cy) {
      if (!s) return;
      s.x = cx; s.y = cy;
      const [x, y, r] = hostXY(cx, cy);
      engine.dragPointer(x, y);
      s.over = overGraph(x, y, r) ? actOf(engine.nodeAt(x, y)) : null;
      if (s.over && !s.asked.has(s.over)) ask([s.over]);
      sniffTo(s.over);
      lightTo(s.over);
      wake();
    },
    // файлы из ОС: можно ли бросить в эту точку (курсор «копировать» или «нельзя» у браузера)
    accepts(cx, cy) {
      if (!s || s.kind !== 'files') return false;
      const [x, y, r] = hostXY(cx, cy);
      if (!overGraph(x, y, r)) return false;
      const act = actOf(engine.nodeAt(x, y));
      return !!act && files.accepts(act);
    },
    async drop(cx, cy) {
      if (!s) return null;
      const sess = s, [x, y, r] = hostXY(cx, cy);
      if (!overGraph(x, y, r)) return null;   // не над открытой частью графа — не моё
      const act = actOf(engine.nodeAt(x, y));
      if (!act) return { ok: false };
      if (sess.kind === 'files') {
        if (!files.accepts(act)) return { ok: false, note: t(DT.no) };
        return files.deliver(act, sess.payload.files) ? { ok: true } : { ok: false, note: t(DT.noFiles) };
      }
      const ok = await palettes.targets(sess.key, sess.item, [act]);   // переспрос при отпускании (владелец, 16.10)
      if (!ok.has(act)) return { ok: false, note: t(DT.no) };
      palettes.drop(sess.key, sess.item, act).then((res) => {
        if (res.status === 'done') return;
        DragLayer.say(res.reason === 'already' ? (res.text || t(DT.already)) : t(DT.failed, { reason: res.text || res.reason || res.status }), cx, cy);
      });
      return { ok: true };
    },
    end() {
      if (!s) return;
      clearTimeout(s.timer);
      s = null;
      engine.setDropTargets(null);
      engine.dragPointer(null);
      lightTo(null);
      sniffTo(null);
      wake();
    },
  });

  return { destroy() { off(); offInView(); if (hl.h >= 0) engine.removeNodeEffect(hl.h); if (raf) cancelAnimationFrame(raf); for (const el of sniffs.keys()) el.style.translate = ''; sniffs.clear(); } };
}
