// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Intergentum · math.js — детерминированная арифметика без аллокаций.
   Вся случайность в движке идёт ТОЛЬКО отсюда (hash01). Math.random в кодовой базе нет. */
(function (Graph) {
  // 2F · П-1: dc-хост может пере-исполнить модуль (стрим-обновление). Повтор запрещён:
  // перезапись прототипов под живыми экземплярами = химера старых и новых методов.
  if (Graph.__loaded_math) { console.warn('[Intergentum] модуль math: повторное исполнение подавлено (П-1)'); return; }
  Graph.__loaded_math = 1;

  // ГЕНЕРАТОР · копия rng.js (чистая комната, 21.10.2026, Д-36) — бит-в-бит; конструкция и подбор констант
  // описаны в шапке оригинала (engine/rng/rng.js). Взяты seedOf / hashU32 / hash01; поток createRng движку не нужен.
  // Сверка копии — эталонные векторы §4.10 (тест 10 в engine/rng/rng.test.mjs).
  const RNG_M1 = 0xE49E7169, RNG_M2 = 0x57752B63, RNG_KH = 0x09051992, RNG_MS = 0xC3CA78B9, RNG_INIT = 0x3278BB98;
  const RNG_INV_2_32 = 1 / 4294967296;
  function mix(x) {
    x ^= ((x << 4) | (x >>> 28)) ^ ((x << 18) | (x >>> 14));
    x = Math.imul(x, RNG_M1);
    x ^= x >>> 14;
    x = Math.imul(x, RNG_M2);
    x ^= x >>> 13;
    return x >>> 0;
  }
  // seedOf(str) → uint32: зерно из строки (по кодовым единицам UTF-16).
  function seedOf(str) {
    str = String(str);
    let h = RNG_INIT;
    for (let i = 0; i < str.length; i++) {
      h = Math.imul((h + str.charCodeAt(i)) | 0, RNG_MS);
      h ^= ((h << 4) | (h >>> 28)) ^ ((h << 18) | (h >>> 14));
    }
    return mix(mix((h + RNG_KH) >>> 0) ^ str.length);
  }
  // hashU32(key, salt = 0) → uint32. key/salt — число (>>> 0) или строка (через seedOf). Без состояния.
  function hashU32(key, salt = 0) {
    const k = typeof key === 'string' ? seedOf(key) : key >>> 0;
    const s = typeof salt === 'string' ? seedOf(salt) : salt >>> 0;
    return mix(mix((k + RNG_KH) >>> 0) ^ s);
  }
  // hash01(key, salt = 0) → [0, 1). Детерминирован, без состояния.
  function hash01(key, salt = 0) {
    return hashU32(key, salt) * RNG_INV_2_32;
  }

  const clamp = (v, lo, hi) => v < lo ? lo : v > hi ? hi : v;
  const lerp = (a, b, t) => a + (b - a) * t;

  Graph.math = { hash01, hashU32, seedOf, clamp, lerp };

  // ============================================================
  // M6·C этап 1 — матрицы комнат (offset + uniform scale, без вращения)
  // ============================================================
  //
  // Комната r в родительской метрике имеет:
  //   posX[r], posY[r] — центр её рамки (родительская метрика);
  //   scale = 0.5 (вложенная) | 1.0 (корневая в World).
  //
  // Мировая матрица комнаты = композиция матриц её цепи roomIdx до корня.
  // Модель: M = {sx, tx, ty} (uniform scale sx, translate tx/ty), применяется как:
  //   world.x = sx · local.x + tx
  //   world.y = sx · local.y + ty
  //
  // Кэш: pull. У каждой комнаты Universe хранит matGen[r] (инкрементится при движении/структурных
  // изменениях, влияющих на матрицу — реализуется в этапе 2). Внутри math держим последний
  // (matGen[r] + matGen[parent(r)] + …) и {sx,tx,ty}. Мисматч → пересчёт при чтении.
  //
  // На корневой уровень (roomIdx=-1) возвращаем identity — World.

  // Скретч-кэш композиции: три параллельных ленты, per-комната (индексом r в SoA Universe).
  // Ленты растут по ёмкости Universe в u._growMathCache(cap) — см. universe.js этап 1.
  // Здесь просто читаем/пишем, аллокацию делает Universe.

  // Возвращает мировую матрицу комнаты r в out={sx,tx,ty}. r<0 → identity (World).
  function getRoomMatrix(u, r, out) {
    if (r < 0) { out.sx = 1; out.tx = 0; out.ty = 0; return out; }
    // проверить кэш: сумма поколений цепи должна совпасть с сохранённой суммой
    let cur = r, chainSum = 0, depth = 0;
    while (cur >= 0 && depth < 16) { chainSum = (chainSum + u.matGen[cur]) | 0; cur = u.roomIdx[cur]; depth++; }
    if (u.matCachedChain[r] === chainSum) {
      out.sx = u.matSx[r]; out.tx = u.matTx[r]; out.ty = u.matTy[r]; return out;
    }
    // пересборка: получить родительскую матрицу, домножить на локальную (комнаты r в родителе)
    const pr = u.roomIdx[r];
    const parentM = pr >= 0 ? getRoomMatrix(u, pr, u._mScratch1) : (u._mScratch1.sx=1, u._mScratch1.tx=0, u._mScratch1.ty=0, u._mScratch1);
    // 1.5 · МАСШТАБ ВПЕЧЁН В ГЕОМЕТРИЮ → МАТРИЦА ЕСТЬ ЧИСТАЯ ТРАНСЛЯЦИЯ (sx ≡ 1).
    // Множителя вложенности (0.5 на уровень) в трансляции больше нет: его несёт rscale,
    // на который раскладка умножает коробки и пады, а рендер — кегль, толщины и радиусы.
    // Все позиции живут в ОДНОМ плоском пространстве корневой комнаты — то, ради чего
    // вся переделка: у стабилизации не осталось переходов между метриками, а значит и места,
    // где множитель можно забыть или применить дважды.
    const sx = 1;
    // 1.4 · МАТРИЦА ТОЛЬКО ИЗ ПОЗИЦИЙ: локальный нуль комнаты — её ТЕЛО, матрица отображает
    // нуль в позицию тела. Ни факт-рамка, ни резерв в трансляции не участвуют.
    //
    // Почему теперь можно (раньше нельзя было). Прежняя формула выравнивала ЛЕВЫЙ-ВЕРХ рамки,
    // потому что рамка была АСИММЕТРИЧНА относительно тела: содержимое росло вправо-вниз, а
    // родительский tidy резервировал прямоугольник, ЦЕНТРИРОВАННЫЙ на теле — совмещение по
    // нулю выпускало содержимое за резерв. На подэтапе 1.4 асимметрия убита в источнике:
    // _updateRoomFrameFor центрирует рамку на теле сдвигом слотов прямых детей. Резерв
    // центрирован, рамка центрирована — совмещать нужно ровно нули.
    //
    // Что это чинит по построению: рамка больше не входит в трансляцию, значит её эволюция
    // (рост при рождениях, демпфер) не таскает содержимое комнаты. Ветка «корневая/вложенная»
    // исчезла — одна формула на все комнаты любой вложенности.
    const tx = parentM.tx + u.get_fact_pos_x(r);
    const ty = parentM.ty + u.get_fact_pos_y(r);
    u.matSx[r] = sx; u.matTx[r] = tx; u.matTy[r] = ty;
    u.matCachedChain[r] = chainSum;
    out.sx = sx; out.tx = tx; out.ty = ty; return out;
  }

  // Local(r) point → World. r<0 → point уже в World, копия.
  function toWorld(u, r, x, y, out2) {
    if (r < 0) { out2[0] = x; out2[1] = y; return out2; }
    const M = getRoomMatrix(u, r, u._mScratch0);
    out2[0] = M.sx * x + M.tx;
    out2[1] = M.sx * y + M.ty;
    return out2;
  }

  // World point → Local(r). r<0 → point уже в World, копия.
  function toLocal(u, r, x, y, out2) {
    if (r < 0) { out2[0] = x; out2[1] = y; return out2; }
    const M = getRoomMatrix(u, r, u._mScratch0);
    const inv = 1 / M.sx;
    out2[0] = (x - M.tx) * inv;
    out2[1] = (y - M.ty) * inv;
    return out2;
  }

  Graph.math.getRoomMatrix = getRoomMatrix;
  Graph.math.toWorld = toWorld;
  Graph.math.toLocal = toLocal;

  // 2D₁ · Получить мировую позицию тела i (учитывая матрицу его комнаты). Без аллокаций, out2 = [x,y].
  // Для тела с roomIdx=-1 (корневая комната/тело леса) — posX/posY уже в World.
  // Для тела с roomIdx=r — posX/posY в Local(r), матрица переводит: world = tx(r) + sx(r) · local.
  // ПЕРЕДЕЛКА: раньше здесь был СВОЙ путь через матрицу комнаты. Теперь — та же единая ось,
  // что и у цели (walkChainToWorld, вид FACT). Определение стоит ниже оси, поэтому здесь только
  // делегирование через Graph.math — к моменту вызова ось уже зарегистрирована.
  function getWorldPos(u, i, out2) {
    return Graph.math.walkChainToWorld(u, i, Graph.math.KIND.FACT, out2);
  }
  // Мировой масштаб тела i (для sizeW/H, кегля, толщин на экране).
  // 1.5 · читает ленту rscale, а не матрицу: после впекания матрица масштаба не несёт (sx ≡ 1).
  // Заодно дешевле: чтение числа вместо прохода по цепи комнат с проверкой кэша.
  function getWorldScale(u, i) {
    const s = u.rscale[i];
    return s > 0 ? s : 1;
  }
  Graph.math.getWorldPos = getWorldPos;
  Graph.math.getWorldScale = getWorldScale;

  // ============================================================
  // СТАБИЛИЗАЦИЯ · МИРОВАЯ ЦЕЛЬ ТЕЛА (единственное новое выражение всей работы)
  // ============================================================
  //
  // Живёт ЗДЕСЬ, рядом с getWorldPos, и является его зеркалом — по требованию ЧАСТИ 4 спеки
  //. Разворачивать цепочку внутри стабилизатора ЗАПРЕЩЕНО: именно так
  // была написана `_tgtInRoot` первой попытки («на глаз»), и именно там потерялось слагаемое.
  //
  //   ФАКТ:  мировая позиция = сумма позиций по цепочке КОМНАТ      (getWorldPos)
  //   ЦЕЛЬ:  мировая цель    = сумма целевых смещений по цепочке РОДИТЕЛЕЙ   (здесь)
  //
  // Считается ПРИ УСЛОВИИ, что корневая комната тела стоит левым-верхним углом в 0;0 —
  // шаг 1 алгоритма автора дословно: «Сначала предполагаем что целевой якорь комнаты — это 0;0».
  // Поэтому у тела корневой комнаты цель = 0;0, и её реальное место в счёте НЕ участвует:
  // позиция комнаты входит в стабилизацию ровно один раз — через мировой ФАКТ ноды.
  // Самоссылки «цель ← якорь ← цель» нет по построению.
  //
  // Ни размера, ни масштаба вложенности, ни рамок здесь НЕТ: масштаб впечён в сами слоты
  // (укладчик умножает коробки и пады на rscale), а матрица комнат — чистая трансляция (sx ≡ 1),
  // поэтому слоты любой глубины уже в ПЛОСКИХ = мировых единицах и просто складываются.
  // Вложенная комната в цепочке ничем не отличается от ноды.
  //
  // Возвращает цель ЦЕНТРА тела (координата ноды = её центр, закон автора).
  //
  // ── ИМЯ ГОВОРИТ ДЕЛО: ЭТО НЕ МИРОВАЯ ЦЕЛЬ ──────────────────────────────────
  // Раньше функция звалась `getWorldTarget` — то есть обещала мировую цель, а отдавала
  // цель ОТНОСИТЕЛЬНО ЛЕВОГО-ВЕРХНЕГО УГЛА РАМКИ КОРНЕВОЙ КОМНАТЫ. Разница — ровно
  // целевой якорь корневой комнаты, и каждый вызывающий был обязан ПОМНИТЬ и дописать это
  // слагаемое руками. Именно так — забытым слагаемым позиции комнаты — умерла четвёртая
  // попытка стабилизации (ISTORIYA_5_popytok, Ошибка №1). Имя теперь говорит правду.
  //
  // ЕДИНСТВЕННЫЙ ЗАКОННЫЙ ПОТРЕБИТЕЛЬ — шаг 4 первого такта стабилизации (счёт якоря).
  // Там абсолютную подставлять НЕЛЬЗЯ: в правую часть вошёл бы текущий якорь, а слева стоит новый —
  // вышла бы самоссылка «якорь ← якорь». ВСЕМ ОСТАЛЬНЫМ нужна `localTargetToWorld`.
  function getTargetInRootRoomOrigin(u, i, out2) {
    let x = 0, y = 0, cur = i, guard = 0;
    while (guard++ < 256) {
      const p = u.parentIdx[cur];
      if (p < 0 || !(u.flags[p] & 1)) break;   // дошли до корня леса (тела корневой комнаты) — его цель 0;0
      x += u.get_target_slot_x(cur); y += u.get_target_slot_y(cur);
      cur = p;
    }
    out2[0] = x; out2[1] = y; return out2;
  }

  // Корневая комната тела i (самая внешняя в цепочке roomIdx). Для самой корневой комнаты — она сама.
  // Тело вне комнат — -1. Группировка пинов по комнатам, арифметики смещения здесь нет.
  function rootRoomOf(u, i) {
    const CLSR = Graph.Universe ? Graph.Universe.CLS.ROOM : 4;
    let r = u.roomIdx[i];
    if (r < 0) return u.cls[i] === CLSR ? i : -1;
    let guard = 0;
    while (u.roomIdx[r] >= 0 && guard++ < 32) r = u.roomIdx[r];
    return r;
  }
  // ============================================================
  // ОСЬ КОНВЕРТАЦИИ: ЛОКАЛЬНОЕ ↔ МИРОВОЕ (архитектура автора)
  // ============================================================
  //
  // ДВЕ НЕЗАВИСИМЫЕ ОСИ, и путать их нельзя:
  //   1) МЕСТО (Location) — переводится СЛОЖЕНИЕМ цепочки комнат. Матрица комнаты — чистая
  //      трансляция (sx ≡ 1), поэтому мировое место = локальное + сумма позиций цепочки.
  //   2) РАЗМЕР (Size) — переводится УМНОЖЕНИЕМ на rscale (масштаб вложенности). Габарит хранится
  //      в ЛОГИЧЕСКИХ единицах тела, а вложенная комната ужимает своё содержимое вдвое: у ноды
  //      на глубине 2 логическая ширина 190 даёт мировую 47.5.
  //
  // ПОВЕРХ этих четырёх базовых функций стоят специализации для ФАКТА и для ЦЕЛИ (ниже).
  // Базовые НЕ знают, факт им дали или цель — они знают только `base`, тело-точку отсчёта.
  // Специализации знают, ЧТО читать из лент, и обязаны соблюдать закон: факт пересчитывается
  // только через факт, цель — только через цель.
  //
  // base — тело, ОТ КОТОРОГО отсчитывается локальная величина:
  //   для МЕСТА  — комната, в чьей метрике лежит координата (u.roomIdx[i]), −1 = уже мировое;
  //   для РАЗМЕРА — само тело (его rscale).

  // Локальное МЕСТО → мировое. Сумма фактических позиций цепочки комнат от base вверх.
  function localToWorldLocation(u, base, lx, ly, out2) {
    let x = lx, y = ly, r = base, guard = 0;
    while (r >= 0 && guard++ < 256) {
      x += u.get_fact_pos_x(r); y += u.get_fact_pos_y(r);
      r = u.roomIdx[r];
    }
    out2[0] = x; out2[1] = y; return out2;
  }

  // Мировое МЕСТО → локальное в метрике base. Обратная операция, та же цепочка.
  function worldToLocalLocation(u, base, wx, wy, out2) {
    let x = wx, y = wy, r = base, guard = 0;
    while (r >= 0 && guard++ < 256) {
      x -= u.get_fact_pos_x(r); y -= u.get_fact_pos_y(r);
      r = u.roomIdx[r];
    }
    out2[0] = x; out2[1] = y; return out2;
  }

  // Локальный РАЗМЕР → мировой. Умножение на масштаб вложенности тела base.
  function localToWorldSize(u, base, lw, lh, out2) {
    const s = getWorldScale(u, base);
    out2[0] = lw * s; out2[1] = lh * s; return out2;
  }

  // Мировой РАЗМЕР → локальный. Деление на тот же масштаб.
  function worldToLocalSize(u, base, ww, wh, out2) {
    const s = getWorldScale(u, base);
    out2[0] = ww / s; out2[1] = wh / s; return out2;
  }

  Graph.math.localToWorldLocation = localToWorldLocation;
  Graph.math.worldToLocalLocation = worldToLocalLocation;
  Graph.math.localToWorldSize = localToWorldSize;
  Graph.math.worldToLocalSize = worldToLocalSize;

  // ─────────── ЕДИНАЯ ОСЬ ОБХОДА ЦЕПОЧКИ (переделка по требованию автора) ───────────
  //
  // БЫЛО: у факта и у цели были СВОИ обходы. Факт суммировал по цепочке КОМНАТ через матрицу,
  // цель разворачивала цепочку РОДИТЕЛЕЙ прямо внутри себя. Универсальный localToWorldLocation
  // стоял в стороне и целью не использовался вовсе. Автор: «это г#$но; должны быть отдельно
  // универсальные методы мир↔локаль и специализации для цели и для факта, которые на деле
  // используют эти универсальные методы».
  //
  // ЦЕНА ПРЕЖНЕЙ ФОРМЫ, поймана тестом: обходы идут по РАЗНЫМ путям разной длины — у 103 тел из
  // 109 длина цепочки комнат не совпадает с длиной цепочки родителей (тело 3: 3 звена против 7).
  // Поэтому равенство «мировая цель == мировой факт» держалось не по построению, а по совпадению,
  // и приёмка не видела того, что видно глазами.
  //
  // СТАЛО: ОДИН цикл обхода на оба случая — walkChainToWorld. Различие между фактом и целью
  // сведено к ДВУМ вещам, которые передаются видом (kind): какую ленту СВЯЗИ читать и какую ленту
  // ВКЛАДА складывать. Разойтись обходам больше негде: цикл один, тело цикла одно.
  //   KIND.FACT   — связь roomIdx,   вклад = фактическая позиция
  //   KIND.TARGET — связь parentIdx, вклад = целевой слот, а в корне цепочки ещё целевой ЯКОРЬ
  // Обратный перевод — та же ось: unwalkFromWorld вычитает мировую величину РОДИТЕЛЯ (для цели)
  // или цепочки комнат (для факта), пользуясь тем же walkChainToWorld.
  //   KIND.LAYOUT — связь parentIdx, вклад = УКЛАДОЧНЫЙ слот, в корне — укладочный якорь
  //                
  const KIND = { FACT: 0, TARGET: 1, LAYOUT: 2 };

  function walkChainToWorld(u, start, kind, out2) {
    let x = 0, y = 0, cur = start, guard = 0;
    while (guard++ < u.count) {
      if (kind === KIND.FACT)        { x += u.get_fact_pos_x(cur); y += u.get_fact_pos_y(cur); }
      else if (kind === KIND.TARGET) { x += u.get_target_slot_x(cur); y += u.get_target_slot_y(cur); }
      else                           { x += u.get_layout_slot_x(cur); y += u.get_layout_slot_y(cur); }
      const next = (kind === KIND.FACT) ? u.roomIdx[cur] : u.parentIdx[cur];
      if (next < 0 || !(u.flags[next] & 1)) {
        // Корень цепочки. У ЦЕЛИ место корня задаёт целевой ЯКОРЬ (его нельзя забыть — иначе
        // получится величина «при корне в нуле», ровно та ловушка, что уже стоила проекту
        // четвёртой попытки). У ФАКТА позиция корня уже сложена выше как его собственный вклад.
        if (kind === KIND.TARGET)      { x += u.get_target_anchor_x(cur); y += u.get_target_anchor_y(cur); }
        else if (kind === KIND.LAYOUT) { x += u.get_layout_anchor_x(cur); y += u.get_layout_anchor_y(cur); }
        break;
      }
      cur = next;
    }
    out2[0] = x; out2[1] = y; return out2;
  }

  // Обратно: мировая величина → локальная (смещение от своего звена цепочки).
  // Тело без живого звена выше — само корень: его «локальное» и есть мировое.
  function unwalkFromWorld(u, i, kind, wx, wy, out2, parentX, parentY) {
    const up = (kind === KIND.FACT) ? u.roomIdx[i] : u.parentIdx[i];
    if (up < 0 || !(u.flags[up] & 1)) { out2[0] = wx; out2[1] = wy; return out2; }
    // Для пробы позиции вызывающий уже спроецировал родителя цели или комнату факта.
    // Дерево и ленты вселенной при пробе остаются неизменными.
    if ((kind === KIND.TARGET || kind === KIND.FACT) && parentX !== undefined) {
      out2[0] = wx - parentX; out2[1] = wy - parentY; return out2;
    }
    const t = u._unwalkScratch || (u._unwalkScratch = [0, 0]);
    walkChainToWorld(u, up, kind, t);
    out2[0] = wx - t[0]; out2[1] = wy - t[1]; return out2;
  }

  // ─────────── СПЕЦИАЛИЗАЦИИ: ТОНКИЕ ОБЁРТКИ НАД ЕДИНОЙ ОСЬЮ ───────────
  // Ни одна из них не разворачивает цепочку сама — только называет вид.
  function localFactToWorld(u, i, lx, ly, out2) {
    const r = u.roomIdx[i];
    if (r < 0 || !(u.flags[r] & 1)) { out2[0] = lx; out2[1] = ly; return out2; }
    walkChainToWorld(u, r, KIND.FACT, out2);
    out2[0] += lx; out2[1] += ly; return out2;
  }
  function worldFactToLocal(u, i, wx, wy, out2, roomX, roomY) {
    return unwalkFromWorld(u, i, KIND.FACT, wx, wy, out2, roomX, roomY);
  }
  function localTargetToWorld(u, i, out2, parentX, parentY) {
    // При обходе от родителя к детям его мировая цель уже получена
    // через эту же ось. Корень с якорем проходит обычным путём.
    if (parentX !== undefined && u.parentIdx[i] >= 0) {
      out2[0] = parentX + u.get_target_slot_x(i);
      out2[1] = parentY + u.get_target_slot_y(i);
      return out2;
    }
    return walkChainToWorld(u, i, KIND.TARGET, out2);
  }
  function worldTargetToLocal(u, i, wx, wy, out2, parentX, parentY) {
    return unwalkFromWorld(u, i, KIND.TARGET, wx, wy, out2, parentX, parentY);
  }
  // Мировая УКЛАДОЧНАЯ. Обратного перевода нет: укладочные пишет только снимок (копией целей) и rebase.
  function localLayoutToWorld(u, i, out2) {
    return walkChainToWorld(u, i, KIND.LAYOUT, out2);
  }

  Graph.math.KIND = KIND;
  Graph.math.walkChainToWorld = walkChainToWorld;
  Graph.math.unwalkFromWorld = unwalkFromWorld;

  Graph.math.localFactToWorld = localFactToWorld;
  Graph.math.worldFactToLocal = worldFactToLocal;
  Graph.math.localTargetToWorld = localTargetToWorld;
  Graph.math.worldTargetToLocal = worldTargetToLocal;
  Graph.math.localLayoutToWorld = localLayoutToWorld;

  Graph.math.getTargetInRootRoomOrigin = getTargetInRootRoomOrigin;
  Graph.math.rootRoomOf = rootRoomOf;

  // ─────────── РАЗМЕР ТЕЛА, КАК ОН НАРИСОВАН ───────────
  // Мировой размер тела (getWorldScale × факт-размер) — это размер КАРТОЧКИ. Узелок рендер рисует меньше: экранная сторона
  // не больше beadMaxPx, сила потолка — от морфа (смысл и история — комментарий dom-backend._placeBead). Раньше множитель жил
  // только в рендере, ввод его не видел и ловил клик по полному размеру. Здесь — единственный источник для рендера и ввода.
  // camScale — зум камеры параметром (без чтения глобала). Формула перенесена из dom._beadShrink без изменений.
  function beadShrink(u, i, camScale) {
    const CFG = u.cfg;
    const rscB = u.rscale[i] > 0 ? u.rscale[i] : 1;
    const camZ = camScale > 0 ? camScale : 1;
    let q = 1 - u.get_fact_morph(i) / CFG.beadViewUntil;
    q = q < 0 ? 0 : (q > 1 ? 1 : q);
    const over = (u.get_fact_size_w(i) * rscB * camZ) / CFG.beadMaxPx;
    return over > 1 ? (1 - q * (1 - 1 / over)) : 1;
  }
  // Мировой размер тела (не комнаты), как нарисован: карточка — полный; вид узелка (факт-морф < beadViewUntil — тот же
  // порог, по которому рендер выбирает вид) — со сжатием. Пороги отсева рендера (lodCullPx, beadCullPx) сравнивают
  // ПОЛНЫЙ размер и этой функцией не пользуются: они решают «рисуется ли вообще», а не «какого размера».
  function drawnBodyWorldSize(u, i, camScale, out2) {
    const s = getWorldScale(u, i);
    let w = u.get_fact_size_w(i) * s, h = u.get_fact_size_h(i) * s;
    if (u.get_fact_morph(i) < u.cfg.beadViewUntil) { const sh = beadShrink(u, i, camScale); w *= sh; h *= sh; }
    out2[0] = w; out2[1] = h; return out2;
  }
  Graph.math.beadShrink = beadShrink;
  Graph.math.drawnBodyWorldSize = drawnBodyWorldSize;

})(window.Intergentum.graph);
