// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КОММЕНТАТОР — субтитры режиссёра в режиме «рассказ» (владелец, 21–22.10.2026; тексты — texts.js
   рядом).

   Режиссёр решает, что показать; комментатор — что сказать. Фраза — ОДНА на план, когда камера прилетела, по тому, что
   РЕАЛЬНО в кадре (не по замыслу режиссёра — без казусов): кандидаты — набор «кто в кадре» движка (in-view.js, событие
   движка, без опроса) плюс герои плана; каждый проверяется разово по его прямоугольнику на экране (набор движка
   обновляется, когда камера встала, — в скольжении и дрейфе он может отставать: лишнее отсеется, недостающее — не
   страшно). Ничего не делает сам: ни подписок, ни таймеров — зовёт режиссёр, и только пока включён.

   Что сказать:
   - про событие — вариации подписи вида сцены по кругу (EVENT_KEYS);
   - про систему — строка субтитров модуля (module-lines.js: `.gui/subtitles/` модулей, командой about), все признаки
     одного из вариантов условия которой есть в кадре; недавно сказанные (REPEAT_MS) — только если других нет; строки
     про конкретное в кадре — чаще, чем «про всё» (SPECIFIC_W);
   - пополам (THESIS_SHARE); общий план — только тезис; «только GUI» — только событие.

   createCommentator({ engine, host, mirror, binding, lines, inView, rng, cardWorld, theses }) →
     { line(scene) → { key, params, ms } | { text, ms } | null, event(kind, params) → { key, params, ms }, frameTags(scene) }
   key — текст интерфейса (подпись события); text — строка модуля { ru, en } (язык окна берёт тот, кто показывает).
   scene: { type, params, nodes: [номер тела], slide, calm } */

import { KIND, AF } from '../../../world/world.js';
import { t } from '../../../core/lang/index.js';
import { isGuiActivity } from '../../activity-look.js';
import { Lang } from '../../../core/lang/index.js';
import { pickTitle } from '../../../files/settings/model.js';
import { EVENT_KEYS } from './texts.js';

const THESIS_SHARE = 0.5;
const REPEAT_MS = 10 * 60 * 1000;   // тезис не повторяется столько, пока есть другие подходящие
const SPECIFIC_W = 3;               // тезис про конкретное в кадре — втрое вероятнее, чем «всегда»
const READ_CPS = 15, READ_MIN_MS = 4000, READ_PAD_MS = 1000;
const MANY = 6, SMALL_PX = 140;     // «много» карточек; «мелко» — средняя карточка меньше (px экрана)
const MEDIA_MSGS = 24, MEDIA_FEEDS = 12;   // медиа ищем в хвосте лент нескольких карточек — дёшево

export function createCommentator({ engine, host, mirror, binding, lines, inView, rng, cardWorld, theses = null }) {
  const A = mirror.A;
  const said = new Map();           // id тезиса → когда сказан
  const turn = new Map();           // вид события / id тезиса → следующая вариация

  function view() {
    const ins = engine.getViewInsets(), w = host.clientWidth, h = host.clientHeight;
    return { x: ins.left, y: ins.top, w: Math.max(1, w - ins.left - ins.right), h: Math.max(1, h - ins.top - ins.bottom) };
  }

  /* Признаки кадра — разово. → Set */
  function frameTags(scene) {
    const tags = new Set(['always']);
    const V = view(), k = engine.getCamera().k;
    const cand = new Set(scene.nodes || []);
    for (const id of inView.ids()) cand.add(+String(id).split('.')[0]);
    const cards = new Set();        // id активностей — живые карточки в кадре
    let px = 0;
    for (const i of cand) {
      const r = engine.screenRectOf(i);
      if (!r || r.x + r.w < V.x || r.y + r.h < V.y || r.x > V.x + V.w || r.y > V.y + V.h) continue;
      const id = binding.activityOfNode(i);
      const a = id ? mirror.byId.get(id) : undefined;
      if (a === undefined || !A.present[a]) continue;
      const kind = A.kind[a];
      if (kind === KIND.ROOM) {
        tags.add('room');
        const pr = A.room[a];
        if (pr >= 0 && A.present[pr] && A.kind[pr] === KIND.ROOM) tags.add('nestedRoom');
        continue;
      }
      const alive = (A.flags[a] & AF.ALIVE) !== 0, card = Math.max(r.w, r.h) / k >= cardWorld;
      if (!alive) { if (!card) tags.add(kind === KIND.AGENT ? 'beadAgent' : 'beadTool'); continue; }
      if (!card) continue;          // ещё летит к месту
      cards.add(id);
      px += Math.max(r.w, r.h);
      if (isGuiActivity(A, a)) tags.add('gui');
      else tags.add(kind === KIND.AGENT ? 'agent' : 'tool');
    }
    if (cards.size >= MANY) tags.add('many');
    if (cards.size && px / cards.size < SMALL_PX) tags.add('small');
    // предок и потомок — оба в кадре
    for (const id of cards) {
      const a = mirror.byId.get(id), e = A.emitter[a];
      if (e >= 0 && A.present[e] && cards.has(A.id[e])) { tags.add('kin'); break; }
    }
    // стрелки: оба конца в кадре
    if (lines) {
      if (lines.pairLines().some((l) => cards.has(l.a) && cards.has(l.b))) tags.add('link');
      if (lines.waitLines().some((l) => cards.has(l.tool) && cards.has(l.target))) tags.add('wait');
    }
    // медиа — не-текст в хвосте открытых лент карточек в кадре (ленты открывает содержимое карточек; здесь — только
    // заглянуть, своих подписок нет)
    let n = 0;
    for (const id of cards) {
      if (++n > MEDIA_FEEDS) break;
      const f = mirror.peekFeed(id);
      if (!f) continue;
      const order = f.order;
      for (let j = Math.max(0, order.length - MEDIA_MSGS); j < order.length; j++) {
        const m = f.msgs.get(order[j]);
        if (m && m.chunks && m.chunks.some((c) => c.kind === 'binary')) { tags.add('media'); break; }
      }
      if (tags.has('media')) break;
    }
    if (scene.type === 'brood') tags.add('birth');
    if (scene.calm) tags.add('calm');
    return tags;
  }

  const fits = (th, tags) => th.when.some((all) => all.every((x) => tags.has(x)));
  const readLen = (len) => Math.max(READ_MIN_MS, (len / READ_CPS) * 1000 + READ_PAD_MS);
  const readMs = (key, params) => readLen(t(key, params).length);
  function nextOf(id, list) {
    let k = turn.get(id);
    if (k === undefined) k = Math.floor(rng.next() * list.length);
    turn.set(id, (k + 1) % list.length);
    return list[k % list.length];
  }

  function event(kind, params) {
    const list = EVENT_KEYS[kind];
    if (!list) return null;
    const key = nextOf('ev:' + kind, list);
    return { key, params: params || null, ms: readMs(key, params) };
  }

  function thesis(tags, now) {
    const ok = (theses ? theses.list() : []).filter((th) => fits(th, tags));
    if (!ok.length) return null;
    const fresh = ok.filter((th) => !(now - (said.get(th.id) ?? -Infinity) < REPEAT_MS));
    let pool = fresh;
    if (!pool.length) {             // все недавно — самый давний
      const old = Math.min(...ok.map((th) => said.get(th.id)));
      pool = ok.filter((th) => said.get(th.id) === old);
    }
    const w = pool.map((th) => (th.when.some((all) => all.length === 1 && all[0] === 'always') ? 1 : SPECIFIC_W));
    let x = rng.next() * w.reduce((s, v) => s + v, 0), j = 0;
    for (; j < w.length - 1; j++) { x -= w[j]; if (x < 0) break; }
    const th = pool[j];
    said.set(th.id, now);
    return { text: th.text, ms: readLen((pickTitle(th.text, Lang.current(), '') || '').length) };
  }

  /* Фраза плана. → { key, params, ms } | null (нечего сказать — режиссёр скажет по-старому) */
  function line(scene) {
    const now = performance.now();
    if (scene.type === 'gui') return event('guiOnly');
    if (scene.type === 'bornAgent' || scene.type === 'bornTool') return event(scene.type, scene.params);   // новость — без тезиса
    const tags = frameTags(scene);
    if (scene.type === 'overview') return thesis(tags, now);
    if (scene.params && scene.params.ask) return event('ask', scene.params);                              // вопрос человеку — без тезиса
    const kind = scene.type === 'solo' && scene.params && scene.params.tool ? 'soloTool' : scene.type;
    if (rng.next() < THESIS_SHARE) { const th = thesis(tags, now); if (th) return th; }
    return event(kind, scene.params);
  }

  return { line, event, frameTags };
}
