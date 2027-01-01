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

export function installDropTarget({ engine, host, binding, mirror, inView, content, palettes, files, wake, visible = () => true }) {
  const gestures = new Map(), pending = new Map(), sniffs = new Map(), lights = new Map();
  let raf = 0;
  const hostXY = (cx, cy) => { const r = host.getBoundingClientRect(); return [cx - r.left, cy - r.top, r]; };
  function under(x, y, r) {
    const ins = engine.getViewInsets();
    if (x < ins.left || y < ins.top || x > r.width - ins.right || y > r.height - ins.bottom) return null;
    return engine.nodeAt(x, y);
  }
  // Номер места недостаточен и в движке, и в зеркале. Сохраняем обе
  // привязки ещё до отправки списка кандидатов.
  function endpoint(ref) {
    if (!ref) return null;
    const i = Number(ref.split('.')[0]), act = binding.activityOfNode(i);
    if (!act || engine.nodeIdOf(i) !== ref) return null;
    const slot = mirror.byId.get(act);
    if (slot === undefined || !mirror.alive(slot)) return null;
    return {ref, act, i, birth: binding.birthOfBody(i), slot, gen: mirror.A.sgen[slot]};
  }
  function same(a, b) {
    return !!a && !!b && a.ref === b.ref && a.act === b.act && a.birth === b.birth && a.slot === b.slot && a.gen === b.gen;
  }
  function current(s) {
    return gestures.get(s.owner) === s && !s.owner.cancelled && s.owner.connected?.() !== false && visible() &&
      s.world === mirror.world && s.resets === mirror.resets &&
      (s.kind === 'files' || (palettes.byKey(s.key) === s.palette && s.list && palettes.items(s.key) === s.list));
  }
  function ask(s, refs) {
    const candidates = [];
    for (const ref of refs) {
      if (s.asked.has(ref)) continue;
      const a = endpoint(ref);
      if (a) { s.asked.set(ref, a); candidates.push(a); }
    }
    if (!candidates.length) return;
    const ids = candidates.map(a => a.act);
    const query = s.kind === 'files' ? Promise.resolve(new Set(ids.filter(id => files.accepts(id))))
      : palettes.targets(s.key, s.item, ids);
    query.then(ok => {
      if (!current(s) || s.released) return;
      const add = [];
      for (const a of candidates) {
        if (!same(a, endpoint(a.ref))) continue;
        s.answers.set(a.ref, ok.has(a.act));
        if (ok.has(a.act)) add.push(a.ref);
      }
      if (add.length) engine.addDropTargets(add, s.owner);
      paint();
      wake();
    });
  }
  const offInView = inView.watch((entered, left) => {
    for (const s of gestures.values()) {
      if (s.released) continue;
      for (const ref of left) s.pend.delete(ref);
      for (const ref of entered) if (!s.asked.has(ref)) s.pend.add(ref);
      if (!s.timer && s.pend.size) s.timer = setTimeout(() => {
        s.timer = 0;
        if (current(s) && !s.released) ask(s, s.pend);
        s.pend.clear();
      }, ASK_MS);
    }
  });

  // Высветить цель достаточно один раз. Сдвигом содержимого управляет
  // первый вошедший курсор, до ухода или отмены именно его жеста.
  let entered = 0;
  function paint() {
    const over = new Map(), bright = new Set();
    for (const s of gestures.values()) {
      if (s.released) continue;
      const a = s.over, answer = a && s.answers.get(a.ref);
      const mark = !a ? null : answer == null ? 'wait' : answer ? 'allow' : 'deny';
      if (mark !== s.mark) { s.mark = mark; s.owner.indicate?.(mark); }
      if (!a) continue;
      if (answer) bright.add(a.ref);
      if (!over.has(a.ref) || over.get(a.ref).order > s.order) over.set(a.ref, s);
    }
    for (const [ref, h] of lights) if (!bright.has(ref)) {
      if (h >= 0) engine.removeNodeEffect(h);
      lights.delete(ref);
    }
    for (const ref of bright) if (!lights.has(ref)) lights.set(ref, engine.addNodeEffect(ref, 'highlight'));
    for (const v of sniffs.values()) { v.tx = 0; v.ty = 0; }
    for (const [ref, s] of over) {
      const {act, i} = s.over;
      if (content.contentOf(act)?.inputShown?.()) continue;
      const el = content.elOf(act), r = el && engine.screenRectOf(i);
      if (!r) continue;
      const dx = s.x - (r.x + r.w / 2), dy = s.y - (r.y + r.h / 2), d = Math.hypot(dx, dy);
      const mag = Math.min(SNIFF.MAX, SNIFF.K * Math.log(1 + d / SNIFF.D0)), sign = s.answers.get(ref) ? 1 : -1;
      const v = sniffs.get(el) || {x: 0, y: 0};
      v.tx = d > 0.5 ? sign * mag * dx / d : 0; v.ty = d > 0.5 ? sign * mag * dy / d : 0;
      sniffs.set(el, v);
    }
    if (sniffs.size && !raf) raf = requestAnimationFrame(stepSniff);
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


  function locate(s) {
    const [x, y, r] = hostXY(s.cx, s.cy);
    s.x = x; s.y = y;
    const ref = under(x, y, r);
    if (ref && !s.asked.has(ref)) ask(s, [ref]);
    const a = s.asked.get(ref);
    if (a !== s.over) s.order = ++entered;
    s.over = a && same(a, endpoint(ref)) ? a : null;
  }

  function release(owner) {
    const s = gestures.get(owner);
    if (!s || s.released) return;
    clearTimeout(s.timer);
    s.released = true;
    engine.dragPointer(null, null, owner);
    engine.setDropTargets(null, owner);
    owner.indicate?.(null);
    paint();
    wake();
  }
  function end(owner) {
    release(owner);
    gestures.delete(owner);
    const op = pending.get(owner);
    if (op && !op.sent) pending.delete(owner);
  }
  function cancel() {
    for (const owner of gestures.keys()) owner.cancel();
  }

  // Подтверждение живёт дольше захвата, автопана и подсветки. После
  // отправки только результат команды снимает занятость этого действия.
  async function confirm(s, a, cx, cy) {
    const {owner, key, item, source, world, resets} = s;
    for (const {action} of pending.values()) {
      if (action.world === world && action.resets === resets && action.key === key &&
          action.item === item && same(action.target, a)) return {ok: false};
    }
    const action = Object.freeze({attempt: owner.number, key, item, source, world, resets, target: Object.freeze(a)});
    const op = {action, sent: false};
    pending.set(owner, op);
    try {
      const ok = await palettes.targets(key, item, [a.act]);
      if (pending.get(owner) !== op || !current(s) || !s.list.includes(action.source) || !same(a, endpoint(action.target.ref))) return {ok: false};
      if (!ok.has(a.act)) return {ok: false, note: t(DT.no)};
      const command = palettes.drop(key, item, a.act);
      op.sent = true;
      command.then(res => {
        if (res.status === 'done') return;
        DragLayer.say(res.reason === 'already' ? (res.text || t(DT.already)) :
          t(DT.failed, {reason: res.text || res.reason || res.status}), cx, cy);
      }).finally(() => pending.delete(owner));
      return {ok: true};
    } finally {
      if (!op.sent) pending.delete(owner);
    }
  }

  const off = DragLayer.addTarget({
    start(payload, cx, cy, owner) {
      if (!visible() || !(payload.kind === 'palette' && palettes || payload.kind === 'files' && files)) return;
      const s = {owner, kind: payload.kind, payload, key: payload.key, item: payload.item, source: payload.source,
        palette: payload.kind === 'palette' && palettes.byKey(payload.key), world: mirror.world, resets: mirror.resets,
        answers: new Map(), asked: new Map(), pend: new Set(), timer: 0, over: null, cx, cy};
      if (s.kind === 'palette') {
        const list = palettes.items(s.key);
        if (!s.palette || !list?.includes(s.source)) return;
        s.list = list;
      }
      gestures.set(owner, s);
      engine.setDropTargets({allow: []}, owner);
      ask(s, inView.ids());
      wake();
    },
    move(cx, cy, owner, e) {
      const s = gestures.get(owner);
      if (!s || s.released) return;
      if (!current(s)) { owner.cancel(); return; }
      s.cx = cx; s.cy = cy;
      locate(s);
      engine.dragPointer(s.x, s.y, owner, e);
      paint();
      wake();
    },
    control: (owner, e) => gestures.has(owner) && engine.dragControl(owner, e),
    accepts(cx, cy, owner) {
      const s = gestures.get(owner);
      if (s?.kind !== 'files' || !current(s)) return false;
      const a = endpoint(under(...hostXY(cx, cy)));
      return !!a && files.accepts(a.act);
    },
    drop(cx, cy, owner) {
      const s = gestures.get(owner);
      if (!s || !current(s)) return null;
      const a = endpoint(under(...hostXY(cx, cy)));
      if (!a) return null;
      if (s.kind === 'files') {
        if (!files.accepts(a.act)) return {ok: false, note: t(DT.no)};
        return files.deliver(a.act, s.payload.files) ? {ok: true} : {ok: false, note: t(DT.noFiles)};
      }
      return confirm(s, a, cx, cy);
    },
    release, end,
  });

  return {
    cancel,
    afterFrame() {
      if (!gestures.size) return;
      for (const s of gestures.values()) {
        if (!current(s)) { s.owner.cancel(); continue; }
        if (!s.released) locate(s);
      }
      paint();
    },
    destroy() {
      cancel(); off(); offInView();
      if (raf) cancelAnimationFrame(raf);
      for (const el of sniffs.keys()) el.style.translate = '';
      sniffs.clear();
    },
  };
}
