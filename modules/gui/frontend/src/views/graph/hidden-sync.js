// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ГРАФ, ПОКА ВКЛАДКУ НЕ ВИДНО (владелец, 19.10.2026).

   Почему: граф живёт на кадрах браузера, а в скрытой вкладке кадров нет. Мир при этом идёт (кадры потока приходят,
   модель меняется), и привязка к движку копит рождения и смерти. Вернулся — вся очередь разом уходит в движок с
   анимацией, укладкой, стабилизацией и пинами: «ураган».

   Что делаем — тихий проход: раз в PERIOD_MS, пока вкладка скрыта, и сразу при возврате (до первого видимого кадра;
   оба — чтобы не было ударной нагрузки одним большим проходом):
   1. на кого смотрим — по id активностей (тела движка переиспользуются): набор запоминается, когда вкладку скрыли;
      умершие в нём заменяются ближайшим живым предком (на эту ветку человек и смотрел);
   2. перемотка (engine.setScrubbing: анимация выкл, факт = цель, стабилизация и пины выкл) → накопленное — в движок →
      «упорядочить всё» (engine.arrange(false), и оторванные — владелец: пока так, сейчас без этого хуже) → кадры, пока
      всё не встанет;
   3. камера — в среднее новых мест тех, на кого смотрели, масштаб прежний; если при прежнем масштабе в кадре не
      оказалось ни одной из них (разъехались — крупным планом пустота) — отъехать ровно настолько, чтобы ближайшая была
      видна целиком;
   4. перемотка выкл.

   installHiddenSync({ engine, host, binding, mirror, inView, step(now) }) → { destroy(), pass() }. step — такт графа
   (привязка → кадр движка → линии), тот же, что у часов. */

const PERIOD_MS = 10000;
const MAX_FRAMES = 8;      // кадров на «встать»: в перемотке всё встаёт за один-два
const PAD_PX = 24;         // ближайшая нода — не впритык к краю

export function installHiddenSync({ engine, host, binding, mirror, inView, step }) {
  const A = mirror.A;
  let watched = null;      // id активностей, на которые смотрели, когда вкладку скрыли
  let timer = 0;

  const actOf = (nodeId) => (nodeId ? binding.activityOfNode(+String(nodeId).split('.')[0]) : null);
  const hasBody = (id) => binding.nodeOfActivity(id) >= 0;
  // жива и есть тело — сама; иначе ближайший живой предок с телом (по эмиттеру; комнаты не цели)
  function living(id) {
    let a = mirror.byId.get(id);
    for (let g = 0; a !== undefined && a >= 0 && g < 256; g++) {
      if (A.present[a] && mirror.alive(a) && hasBody(A.id[a])) return A.id[a];
      const e = A.emitter[a];
      a = e >= 0 && A.present[e] ? e : (A.room[a] >= 0 && A.present[A.room[a]] ? A.room[a] : -1);
    }
    return null;
  }

  function view() {
    const ins = engine.getViewInsets(), w = host.clientWidth, h = host.clientHeight;
    return { x: ins.left, y: ins.top, w: Math.max(1, w - ins.left - ins.right), h: Math.max(1, h - ins.top - ins.bottom) };
  }

  function pass() {
    if (!watched) watched = inView.ids().map(actOf).filter(Boolean);
    const k0 = engine.getCamera().k;   // масштаб до прохода (Д-35)
    engine.setScrubbing(true);
    try {
      let now = performance.now();
      step(now);                                   // накопленное — в движок
      engine.arrange(false, { detached: true });
      for (let n = 0; n < MAX_FRAMES; n++) { now += 16; step(now); if (engine.idleState(now).dueInMs > 0 && n > 1) break; }
      // на кого смотрели — теперь: живые или их живые предки
      const ids = [...new Set(watched.map(living).filter(Boolean))];
      watched = ids;
      const rects = ids.map((id) => engine.screenRectOf(binding.nodeOfActivity(id))).filter(Boolean);
      if (rects.length) {
        const V = view();
        let mx = 0, my = 0;
        for (const r of rects) { mx += r.x + r.w / 2; my += r.y + r.h / 2; }
        mx /= rects.length; my /= rects.length;
        // при прежнем масштабе, центром в (mx, my): видна ли хоть одна целиком? нет — отъехать до ближайшей
        let f = 1, fit = false, best = Infinity;
        for (const r of rects) {
          const dx = Math.abs(r.x + r.w / 2 - mx) + r.w / 2, dy = Math.abs(r.y + r.h / 2 - my) + r.h / 2;
          if (dx <= V.w / 2 - PAD_PX && dy <= V.h / 2 - PAD_PX) { fit = true; break; }
          best = Math.min(best, Math.min((V.w / 2 - PAD_PX) / dx, (V.h / 2 - PAD_PX) / dy));
        }
        if (!fit && best < 1) f = Math.max(0.05, best);
        // точка экрана (mx, my) → мир: от центра видимой части (getCamera, Д-35)
        const c = engine.getCamera();
        engine.flyToPoint(c.cx + (mx - (V.x + V.w / 2)) / c.k, c.cy + (my - (V.y + V.h / 2)) / c.k, 0, k0 * f);
        step(now + 16);
      }
    } finally {
      engine.setScrubbing(false);
    }
  }

  function onVisibility() {
    if (document.hidden) {
      watched = inView.ids().map(actOf).filter(Boolean);
      if (!timer) timer = setInterval(pass, PERIOD_MS);
    } else {
      clearInterval(timer); timer = 0;
      pass();                                      // добить остаток — до первого видимого кадра
      watched = null;
    }
  }
  document.addEventListener('visibilitychange', onVisibility);

  return {
    pass,
    destroy() { document.removeEventListener('visibilitychange', onVisibility); clearInterval(timer); timer = 0; },
  };
}
