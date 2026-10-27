// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* R26 · testfeed.js — ТЕСТОВЫЙ ПОСТАВЩИК (слой над Демиургом). Единственный сценарист на время стройки.
   Сценарий с рефа (M1) + churn-генератор (M6) + ручки. Детерминизм по seed (hash01).
   Переезда тела между комнатами НЕТ (в вокабуляре его нет вообще). */
(function (R26) {
  if (!(window.R26 && window.R26.debugTools)) return;   // набор отладки выключен (debug-flag.js)
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  var __R = (typeof R26 !== 'undefined' ? R26 : (window.R26 || (window.R26 = {})));
  if (__R.__loaded_testfeed) { console.warn('[R26] модуль testfeed: повторное исполнение подавлено (П-1)'); return; }
  __R.__loaded_testfeed = 1;

  function TestFeed(demiurge) {
    this.d = demiurge;
    this.seed = 'r26';
    this.churn = 0;
    this.paused = false;
  }

  // Стартовая сцена: room·main → sandbox → (вложенная probe) → review.
  // Тела спаунятся у якорей с opacity 0 / морф 0 и расползаются физикой в поток слева направо.
  TestFeed.prototype.runScenario = function () {
    const d = this.d;
    const BAND = d.u.cfg.roomBandH;

    // --- room·main (фиолетовая), interior root = gui, child комнаты ---
    const rMain = d.spawnRoom({ tone: '#7c6fd6', label: 'room·main' });
    const gui = d.spawn({ preset: 'gui', parentId: rMain, roomId: rMain, label: 'Собери релиз 2.4', kind: 'Создать агента' });
    const a1 = d.spawn({ preset: 'agent', parentId: gui, roomId: rMain, label: 'Собери релиз', kind: 'Агент' });
    const t1 = d.spawn({ preset: 'tool', parentId: a1, roomId: rMain, kind: 'git.clone' });
    const a2 = d.spawn({ preset: 'agent', parentId: a1, roomId: rMain, label: 'Проверь сборки', kind: 'Агент' });
    const a3 = d.spawn({ preset: 'agent', parentId: a2, roomId: rMain, label: 'Патч готов', kind: 'Агент' });
    const t2 = d.spawn({ preset: 'tool', parentId: a2, roomId: rMain, kind: 'shell.exec' });
    d.addEdge(gui, a1, 0); d.addEdge(a1, t1, 1); d.addEdge(a1, a2, 0);
    d.addEdge(a2, a3, 0); d.addEdge(a2, t2, 1);

    // --- room·sandbox (бирюзовая), interior root = s7, child комнаты ---
    const rSbx = d.spawnRoom({ tone: '#3fb0a8', label: 'room·sandbox', pid: 'pid 4127' });
    const s7 = d.spawn({ preset: 'agent', parentId: rSbx, roomId: rSbx, label: 'Прогони тесты', kind: 'root·s7' });
    // УЗЕЛОК СТЕНДА (10.10.2026, автор): между агентом и тулом — мёртвый внутренний узел; держится живым ребёнком
    const sb = d.spawn({ preset: 'agent', parentId: s7, roomId: rSbx, label: 'узелок', kind: 'bead·s7' });
    const st = d.spawn({ preset: 'tool', parentId: sb, roomId: rSbx, kind: 'shell.exec' });
    d.addEdge(s7, sb, 0); d.addEdge(sb, st, 0);
    // убить внутри рождения нельзя — смерть-в-рождении гасит только вспышку, нода разворачивается; убиваем, когда родилась
    this.sandboxBead = sb; this._killWhenBorn = [sb];

    // --- room·review (индиго), interior root = r3, child комнаты ---
    const rRev = d.spawnRoom({ tone: '#6b74d0', label: 'room·review' });
    const r3 = d.spawn({ preset: 'agent', parentId: rRev, roomId: rRev, label: 'Ревью PR #482', kind: 'root·r3' });
    const rd = d.spawn({ preset: 'agent', parentId: r3, roomId: rRev, label: 'Смотрю дифф', kind: 'Агент' });
    const vdiff = d.spawn({ preset: 'tool', parentId: rd, roomId: rRev, kind: 'vcs.diff' });
    const appr = d.spawn({ preset: 'agent', parentId: rd, roomId: rRev, label: 'Одобрено', kind: 'Агент' });
    const vmerge = d.spawn({ preset: 'tool', parentId: appr, roomId: rRev, kind: 'vcs.merge' });
    const nslack = d.spawn({ preset: 'tool', parentId: appr, roomId: rRev, kind: 'notify.slack' });
    d.addEdge(r3, rd, 0); d.addEdge(rd, vdiff, 1); d.addEdge(rd, appr, 0);
    d.addEdge(appr, vmerge, 0); d.addEdge(appr, nslack, 1);

    // ДВЕ ЛИНИИ СТЕНДА: между нодами разных комнат. Ассет «line-s» грузит хозяин
    // страницы (engine.overlay.loadSliced); до загрузки экземпляры живы, но невидимы. Кликабельны — для проверки попадания.
    if (this.overlay) {
      this.overlay.addLink({ from: gui, to: s7, asset: 'link', clickable: true, data: { стенд: 'gui → s7' } });
      this.overlay.addLink({ from: a3, to: r3, asset: 'link', clickable: true, data: { стенд: 'a3 → r3' } });
    }

    // ВЛОЖЕННОСТЬ (запрос автора 07.10.2026): цепочка комнат 1 → 2 → 3 уровня внутри room·deep, по 1–3 ноды,
    // линии между ними — со стрелками всех видов.
    const rDeep = d.spawnRoom({ tone: '#b08a3f', label: 'room·deep' });
    const dp = d.spawn({ preset: 'agent', parentId: rDeep, roomId: rDeep, label: 'Глубокая задача', kind: 'root·d' });
    const r1 = d.spawnRoom({ tone: '#c0703f', label: 'room·L1', emitter: dp, parentRoom: rDeep });
    const n1a = d.spawn({ preset: 'agent', parentId: r1, roomId: r1, label: 'Уровень 1', kind: 'L1·a' });
    const n1b = d.spawn({ preset: 'tool', parentId: n1a, roomId: r1, kind: 'L1·b' });
    d.addEdge(n1a, n1b, 0);
    const r2 = d.spawnRoom({ tone: '#a0508f', label: 'room·L2', emitter: n1a, parentRoom: r1 });
    const n2a = d.spawn({ preset: 'agent', parentId: r2, roomId: r2, label: 'Уровень 2', kind: 'L2·a' });
    const n2b = d.spawn({ preset: 'agent', parentId: n2a, roomId: r2, label: 'Уровень 2 · б', kind: 'L2·b' });
    const n2c = d.spawn({ preset: 'tool', parentId: n2a, roomId: r2, kind: 'L2·c' });
    d.addEdge(n2a, n2b, 0); d.addEdge(n2a, n2c, 1);
    const r3n = d.spawnRoom({ tone: '#5070b0', label: 'room·L3', emitter: n2b, parentRoom: r2 });
    const n3a = d.spawn({ preset: 'agent', parentId: r3n, roomId: r3n, label: 'Уровень 3', kind: 'L3·a' });
    const n3b = d.spawn({ preset: 'tool', parentId: n3a, roomId: r3n, kind: 'L3·b' });
    d.addEdge(n3a, n3b, 0);
    if (this.overlay) {
      const L = (from, to, arrow, tag) => this.overlay.addLink({ from, to, asset: 'link', arrow, clickable: true, data: { стенд: tag } });
      // (07.10.2026, автор: ближе к реальному использованию) — короткие связи внутри room·deep и пара в room·review
      L(dp, n1a, 'end', 'root·d → L1');
      L(dp, n2a, 'end', 'root·d → L2');
      L(n1b, n2c, 'end', 'L1 → L2');
      L(n2c, n3b, 'both', 'L2 ↔ L3');
      L(n2b, n2c, 'none', 'L2 — L2');
      L(n3a, n1a, 'start', 'L3 → L1');
      L(rd, nslack, 'end', 'review: дифф → slack');
      L(vdiff, appr, 'start', 'review: diff ← одобрено');
      // (12.10.2026, автор: посмотреть) линия с НУЛЕВЫМ зазором — стиль 'link0' (content_demo.html: dashGap очень большой)
      // (Д-16) линия ожидания: у ждущего — часы (прямо), у того, кого ждут, — стрелка
      this.overlay.addLink({ from: n1a, to: n3a, asset: 'link0', head: { start: 'clock', end: 'arrow' }, clickable: true, data: { стенд: 'ожидание: L1 ждёт L3' } });
    }

    d.balanceSiblings();
  };

  // M4-стенд: непрерывный churn — рождения/смерти по ставке this.churn (соб/сек).
  // Детерминизм по hash01(seq). Смерть — только листья (без сирот).
  TestFeed.prototype.step = function (dt) {
    if (this._killWhenBorn && this._killWhenBorn.length) {
      const u = this.d.u, L = this._killWhenBorn;
      for (let k = L.length - 1; k >= 0; k--) { const i = L[k]; if (!(u.flags[i] & 1)) { L.splice(k, 1); continue; } if (u.get_target_morph(i) > 0.5 && u.getIntent(i) !== 1) { this.d.kill(i); L.splice(k, 1); } }
    }
    if (this.paused || this.churn <= 0) return;
    const h = R26.math.hash01;
    this._cAcc = (this._cAcc || 0) + this.churn * dt;
    let guard = 0;
    while (this._cAcc >= 1 && guard < 120) {
      this._cAcc -= 1; guard++;
      const seq = this._cSeq = (this._cSeq | 0) + 1;
      // ЕДИНЫЙ ВХОД СОБЫТИЙ.
      // Отладочный генератор ТОЛЬКО КЛАДЁТ КОМАНДУ и ничего не считает. Раньше он звал
      // создание/убийство НАПРЯМУЮ, мимо очереди — второй вход, из-за которого событие могло
      // случиться в любой точке тика. Теперь всё исполняется внутри flush_commands — шаг 2 тика.
      if (h(seq, 'ev') < 0.52) this.d.enqueue({ op: 'exec', run: () => this._birth(seq) });
      else                     this.d.enqueue({ op: 'exec', run: () => this._death(seq) });
    }
  };

  // выбрать случайное живое тело: want='agent' (эмиттер под ребёнка) | 'leaf' (лист под смерть)
  //                                | 'any' (ЛЮБОЕ тело — G2: смерть внутреннего узла рождает узелок)
  // Фильтр F_DYING обязателен — Г-NaN-3 (спаун на умирающего родителя) стреляет и на старой политике.
  //
  // ⚠ ЖИВОСТЬ ПРОВЕРЯЕТСЯ ПО tgtMorph, НЕ ПО cls. Узелок — не класс, а геометрия (GHOSTS_PLAN §2.1):
  // мёртвая активность остаётся cls=AGENT/TOOL. Без этой проверки стенд рождал детей
  // на ТРУПАХ — замер: 89 рождений из 182 (49%). Последствие: у узелка НИКОГДА не наступает
  // «нет детей», каскад испарения не запускается, труп висит вечно.
  // То же правило обязано действовать для будущих кадров ядра: мёртвое не эмитит.
  TestFeed.prototype._pickLive = function (want, seq, salt) {
    const u = this.d.u, h = R26.math.hash01, CLS = R26.Universe.CLS;
    if (u.count === 0) return -1;
    for (let tr = 0; tr < 48; tr++) {
      const i = (h(seq * 31 + tr, salt) * u.count) | 0;
      if (!(u.flags[i] & 1) || u.cls[i] === CLS.ROOM) continue;
      if (u.flags[i] & 4) continue;   // F_DYING — не эмиттер и не жертва
      if (want === 'agent') { if ((u.cls[i] === CLS.AGENT || u.cls[i] === CLS.GUI) && u.get_target_morph(i) > 0.5) return i; }
      else if (want === 'any') { if (u.cls[i] !== CLS.GUI && u.get_target_morph(i) > 0.5) return i; }
      else { if (u.firstChild[i] < 0 && u.cls[i] !== CLS.GUI && u.get_target_morph(i) > 0.5) return i; }   // лист: тот же фильтр живости — узелок не жертва (повторный kill сбрасывал вспышку и отменял суд EV_GLOW_ZEROED через gen++, узелок зависал вечно)
    }
    return -1;
  };

  TestFeed.prototype._birth = function (seq) {
    const d = this.d, u = d.u, h = R26.math.hash01;
    const pi = this._pickLive('agent', seq, 'bp'); if (pi < 0) return;
    const parentRoom = u.roomIdx[pi];
    // M6 · иногда (5%) — рождается ВЛОЖЕННАЯ КОМНАТА с одним interior root'ом.
    // Условия: у эмиттера pi должна быть родная комната (roomIdx≥0) — вложенная сидит внутри неё.
    // Глубину не ограничиваем — вложенные комнаты внутри вложенных ок (асимметрия держится).
    if (parentRoom >= 0 && h(seq, 'rr') < 0.20) {
      const hue = Math.floor(h(seq, 'rh') * 360);
      const tone = 'oklch(0.62 0.11 ' + hue + ')';
      // 2B: вложенная комната — child эмиттера; interior root — child комнаты
      const rm = d.spawnRoom({ tone: tone, label: 'room·churn·' + seq, parentRoom: parentRoom, emitter: pi });
      const preset = h(seq, 'rp') > 0.7 ? 'tool' : 'agent';
      const root = d.spawn({ preset: preset, parentId: rm, roomId: rm, kind: 'root·c' + seq });
      d.addEdge(pi, root, 0, 0);
      d.requestRelayoutFor(root);   // П1/П2 · пачкает новую комнату (слот её root'а)
      d.requestRelayoutFor(rm);     // и родительский остров (новый лист-комната)
      return;
    }
    const roll = h(seq, 'bk');
    const preset = roll > 0.62 ? 'tool' : 'agent';
    const node = d.spawn({ preset: preset, parentId: pi, roomId: parentRoom, kind: preset === 'tool' ? 'tool.x' : 'Агент' });
    // джиттер-телепорт убран: рождение — НА родителе (спека), слот довезёт пружина.
    // Был: posX += 220±130, posY ±180 — взрывал факт-AABB ступенькой (+156px/кадр),
    // Left корневой прыгал влево на −65px — диагноз в КАЛИБРОВКА_нитка3.
    d.addEdge(pi, node, preset === 'tool' ? 1 : 0, 0);
    d.requestRelayoutFor(node);   // П1/П2 · точечная пометка острова (дебаунс тот же: раз за субтик)
  };

  TestFeed.prototype._death = function (seq) {
    // G2 · половина смертей — ВНУТРЕННИЕ узлы (с детьми). Именно они превращаются
    // в стоячие узелки и дают цепочки для каскадного испарения. На листьях узелки
    // живут секунды и исчезают — топологию не проверишь.
    // РК · floor населения: с реальной смертью комнат сцена под высоким churn вымирала
    // в ноль (нет живых → нет рождений → каскад до пустыни), и приёмка мерила пустоту.
    // Детерминированный подсчёт, холодный путь.
    const u = this.d.u, CLSR2 = R26.Universe.CLS.ROOM;
    let liveNodes = 0;
    for (let i = 0; i < u.count; i++)
      if ((u.flags[i] & 1) && u.cls[i] !== CLSR2 && u.get_target_morph(i) >= 0.5) liveNodes++;
    if (liveNodes < 12) return;
    const h = R26.math.hash01;
    const want = h(seq, 'dw') < 0.5 ? 'any' : 'leaf';
    const li = this._pickLive(want, seq, 'dp'); if (li < 0) return;
    // РК-2 · КОРНЕВЫЕ АКТИВНОСТИ КОМНАТ churn НЕ ТРОГАЕТ ВОВСЕ (требование автора для стенда).
    // Их смерть по канону сносит комнату целиком со всеми живыми — на стенде это даёт вымирание
    // целых веток и цепочки узелков на месте комнат. Было: защищались только ВЕРХНЕУРОВНЕВЫЕ
    // (условие roomIdx < 0), и вложенные комнаты умирали целиком. Канон дропа от этого не отменён
    // — он по-прежнему работает, когда комнату убивают явно; просто тестовый генератор его не дёргает.
    const pu = this.d.u, pp = pu.parentIdx[li];
    if (pp >= 0 && pu.cls[pp] === R26.Universe.CLS.ROOM) return;
    this.d.kill(li);
  };

  // M3 · синтетический стресс: ЛЕС глубоко-вложенных комнат (комнаты в комнатах) + узелки.
  // Детерминизм по hash01. Не хардкодит координаты — только якоря; тела расползаются физикой.
  TestFeed.prototype.spawnStress = function (target) {
    const d = this.d, u = d.u, h = R26.math.hash01;
    const BAND = u.cfg.roomBandH;
    const self = this;
    let made = 0, roomNo = 0;

    // построить одну комнату на якоре (ax,ay), глубина вложенности depth; вернуть число тел
    function buildRoom(ax, ay, depth, parentRoomIdx, parentNode) {
      if (made >= target) return;
      const rid = roomNo++;
      const tone = 'oklch(' + (0.60 - depth * 0.04).toFixed(2) + ' 0.12 ' + Math.floor(h(rid, 'hue') * 360) + ')';
      // 2E · C-топология (была до-C: parentIdx=-1 + мировые плановые ax/ay, которые Вселенная читала
      // как Local(родителя) → «комната улетела к чёрту на кулички»). Теперь: вложенная = child ЭМИТТЕРА (tidy сам
      // разведёт, координаты не планируем); interior root = child КОМНАТЫ (привязка через rootOff).
      const rm = d.spawnRoom(depth === 0
        ? { x: ax, y: ay, tone: tone, angle: 0, label: 'room·' + rid, parentRoom: -1, pid: 'pid ' + (4000 + rid) }
        : { tone: tone, angle: (depth % 2) ? 45 : 0, label: 'room·' + rid, parentRoom: parentRoomIdx, emitter: parentNode });
      const root = d.spawn({ preset: (depth === 0 && h(rid, 'g') > 0.6) ? 'gui' : 'agent', parentId: rm, roomId: rm, kind: 'root·' + rid });
      made += 2;
      if (parentNode != null) d.addEdge(parentNode, root, 0);
      const frontier = [root];
      const size = 14 + Math.floor(h(rid, 'sz') * 46);      // 14..60 тел в комнате
      let lastAgent = root;
      for (let s = 0; s < size && made < target; s++) {
        const pi = frontier[Math.floor(h(rid * 997 + s, 'p') * frontier.length)];
        const roll = h(rid * 131 + s, 't');
        const isTool = roll > 0.4;
        const node = d.spawn({ preset: isTool ? 'tool' : 'agent', parentId: pi, roomId: rm, kind: isTool ? 'tool.' + s : 'Агент' });
        // ДЖИТТЕР СТАРТОВЫХ ПОЗИЦИЙ УБРАН: он писал ФАКТ напрямую, вне скоупа факта
        //, и был нужен только выпиленной физике —
        // разводить одинаковые стартовые точки. Позицию новорождённого задаёт скоуп факта.
        d.addEdge(pi, node, isTool ? 1 : 0);
        if (!isTool) { frontier.push(node); lastAgent = node; }
        made++;
      }
      // МЁРТВЫЕ ХВОСТЫ — КАНОНИЧНО (было: preset 'ghost'/CLS.GHOST — подделка, которую
      // EV_BIRTH_MORPH разворачивал в 12×12-НОДУ — «квадратики» автора; закон:
      // узелок — не класс, а геометрия). Штатный kill ~15% ВНУТРЕННИХ агентов —
      // узелок встаёт в цепь, держится живыми детьми — стресс-сцена тестирует
      // НАСТОЯЩИЙ механизм узелков. Корень (frontier[0]) не трогаем — смерть
      // корневой сносит комнату. Пасс стоит ПОСЛЕ рекурсии вложенных комнат:
      // она спаунит на lastAgent, а рождение на умирающем запрещено (Г-NaN-3,
      // «мёртвое не эмитит») — эмиттер убивается УЖЕ СОЗДАННОЙ комнаты, это легально.
      // вложенные комнаты: ветвление, пока есть бюджет и глубина
      if (depth < 5 && made < target) {
        const kids = 1 + Math.floor(h(rid, 'nk') * 3);       // 1..3 вложенных
        for (let c = 0; c < kids && made < target; c++) {
          buildRoom(ax + 1600 + c * 1400 + h(rid + c, 'ox') * 400, ay + (c - kids / 2) * 1300 + h(rid + c, 'oy') * 400, depth + 1, rm, lastAgent);
        }
      }
      for (let s2 = 1; s2 < frontier.length; s2++) {
        const fa = frontier[s2];
        if (u.firstChild[fa] >= 0 && h(rid * 17 + s2, 'kill') < 0.15) d.kill(fa);
      }
    }

    // лес корневых комнат стопкой, пока не наберём target
    let row = 0;
    while (made < target) { buildRoom(0, row * (BAND + 900), 0, -1, null); row++; }
    d.balanceSiblings();
    return made;
  };

  TestFeed.prototype.clear = function () { this.d.clear(); };   // снос мира — дверь демиурга (патч 3)

  R26.TestFeed = TestFeed;
})(window.R26 || (window.R26 = {}));
