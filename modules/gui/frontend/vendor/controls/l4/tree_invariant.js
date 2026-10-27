// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// TreeInvariant — З-6: инвариант rect === slot + identity + kind.
// Считает нарушения на каждом measure-тике для всех живых строк.
// Ловит три класса багов:
//   dH/dY  — геометрия: rect.height и rect.top не совпадают с моделью
//   ident  — контент чужого индекса стоит в правильном слоте
//            (dataset.rowid !== items[i].id)
//   kind   — тип хендла (activity/node/file/spacer) не совпадает с items[i].kind

import {Ticker} from '../l1/ticker.js';

const registry = new Map();

// ── Диагностика МОДЕЛИ, а не согласия DOM↔модель ────────────────────
// Главный инвариант сверяет rect с heights[i] — то есть ловит только
// расхождение. Если МОДЕЛЬ сама держит неверную высоту (узелку выделено
// место как полной строке, под комнатой пустота ровно в строку) — DOM ей
// послушно соответствует, и инвариант молчит. Отсюда «violations: 0» при
// видимом дефекте.
//
// Здесь проверяется ПРАВИЛЬНОСТЬ модели:
//   staleH  — строка не анимируется, не умирает, не морфится, а её высота
//             не равна эталону своего вида — застрявшая высота.
//   zombie  — строка с _dying живёт дольше порога кадров и не сходится к 0:
//             вечный пробел ровно в одну строку.
//   chanLeak— каналов пружин больше, чем строк: отпущенные строки не сняли
//             свои каналы — и в тик каждый кадр ездит мёртвый груз (фпс).
//   refDrift— эталонные высоты расходятся с текущими измеренными: таблица
//             образцов снята в неудачный момент (объясняет СРАЗУ все узелки).
function chanCount(bank) {
  if (!bank) return -1;
  if (bank._byId && typeof bank._byId.size === 'number') return bank._byId.size;
  // TreeAnim — обёртка над банком, а не сам банк: ищем банк внутри.
  for (const k of Object.keys(bank)) {
    const v = bank[k];
    if (v && v._byId && typeof v._byId.size === 'number') return v._byId.size;
  }
  return -1;
}

function diagnose(tree, state) {
  const r = tree._refH || {};
  const items = tree.items || [];
  const h = tree._heights;
  let stale = 0, zombie = 0, badRoom = 0;
  const worst = [];
  const now = state.frames;
  // КОМНАТЫ: геометрический инвариант их НЕ проверяет вовсе — именно поэтому
  // полоса ровно в строку под комнатой жила часами при violations: 0.
  // Диапазон обязан лежать в границах и НЕ захватывать чужие строки:
  // последняя строка комнаты обязана быть её потомком по уровню.
  for (const rm of (tree.rooms || [])) {
    const from = rm.from | 0, to = rm.to | 0;
    let bad =
      from < 0 || to >= items.length || from > to ||
      (rm.spacerTop | 0) > from || (rm.spacerBot | 0) < to;
    // ГЛАВНАЯ проверка — ПО УРОВНЮ ВЛОЖЕННОСТИ, а не по границам чисел.
    // Именно та подпись, которую ловили часами: диапазон на одну строку
    // шире реального — проходит все числовые условия и не ловится ими.
    // Комната стоит на leftLevel; её содержимое глубже. Значит:
    //   items[from] и items[to] — потомки (level > leftLevel),
    //   а соседи снаружи (from-1, to+1) — УЖЕ НЕТ.
    // Умирающие строки внутри легальны — они ещё потомки; а вот чужая
    // строка на краю — тот самый фантом ровно в строку.
    let why = '';
    if (!bad && rm.leftLevel != null) {
      const lvl = rm.leftLevel | 0;
      // Спейсеры структурны и в иерархию уровней НЕ входят — у них вообще
      // нет level. Без отсева вложенная комната на краю давала ЛОЖНОЕ
      // срабатывание: последним в диапазоне оказывается спейсер ВНУТРЕННЕЙ
      // комнаты, и проверка «to — потомок» падала на абсолютно здоровой
      // конфигурации «комната в комнате». А пики защёлкиваются навсегда —
      // прибор навсегда бы краснел впустую.
      const isSp = (i) => !!items[i] && items[i].kind === 'spacer';
      // УМИРАЮЩИЕ строки прозрачны для проверки границы. Их уже нет в модели
      // клиента, поэтому в диапазон [from..to] они не входят — но лежат
      // внутри пролёта и сжимаются к нулю, а полоса комнаты обязана их накрывать.
      // Без этого умирающий потомок между to и spacerBot читался как «снизу
      // отрезан потомок» — ложная тревога на абсолютно здоровой геометрии.
      const skip = (i) => isSp(i) || (!!items[i] && items[i]._dying);
      const inside = (i) => {
        const it = items[i];
        return !!it && !it._dying && it.kind !== 'spacer' && (it.level | 0) > lvl;
      };
      const spTop = rm.spacerTop | 0, spBot = rm.spacerBot | 0;
      let a = from; while (a <= to && skip(a)) a++;
      let b = to;   while (b >= a  && skip(b)) b--;
      // Наружный скан ОГРАНИЧЕН ПРОЛЁТОМ САМОЙ комнаты: без границы он
      // проходил спейсеры насквозь и попадал в содержимое комнаты-СЕСТРЫ.
      let up = from - 1; while (up >= spTop && skip(up)) up--;
      let dn = to + 1;   while (dn <= spBot && skip(dn)) dn++;
      if (a > b)                                { bad = true; why = 'внутри нет живых строк'; }
      // Равенство тоже дефект: диапазон проглотил СВОЙ же спейсер — тот же фантом
      // ровно в одну строку. Со СТРОГИМИ сравнениями ветка была мёртвой:
      // те же два неравенства уже проверены выше, а сюда управление приходит
      // только когда оба ложны. При равенстве внутренний скан съедает спейсер,
      // а наружный до него не доходит — подпись оставалась невидимой.
      else if (to >= spBot || from <= spTop)     { bad = true; why = 'диапазон зашёл на свой спейсер'; }
      else if (!inside(a))                      { bad = true; why = 'from не потомок'; }
      else if (!inside(b))                      { bad = true; why = 'to не потомок'; }
      else if (up >= spTop && inside(up))        { bad = true; why = 'сверху отрезан потомок'; }
      else if (dn <= spBot && inside(dn))        { bad = true; why = 'снизу отрезан потомок'; }
    }
    if (bad) {
      badRoom++;
      if (worst.length < 6) {
        worst.push('room ' + rm.id + ' [' + from + '..' + to + '] lvl=' + rm.leftLevel +
                   ' sp[' + rm.spacerTop + '..' + rm.spacerBot + '] rows=' + items.length +
                   (why ? ' — ' + why : '') +
                   ' lvls=' + [from - 1, from, to, to + 1]
                     .map(i => (items[i] ? (items[i].level | 0) : '-')).join(','));
      }
    }
  }
  for (let i = 0; i < items.length; i++) {
    const it = items[i];
    if (!it) continue;
    const cur = h ? h[i] : NaN;
    if (it._dying) {
      // Когда впервые увидели его умирающим.
      if (state.dyingSince.get(it.id) == null) state.dyingSince.set(it.id, now);
      const age = now - state.dyingSince.get(it.id);
      if (age > 180 && cur > 0.5) {
        zombie++;
        if (worst.length < 6) worst.push('zombie ' + it.id + ' h=' + cur.toFixed(1) + ' age=' + age);
      }
      continue;
    }
    state.dyingSince.delete(it.id);
    if (it._morphing || it._toKind) continue;
    if (tree._anim && tree._anim.isActive(it.id)) continue;
    const want = r[it.kind];
    if (!(want > 0)) continue;
    if (Math.abs(cur - want) > 0.5) {
      stale++;
      if (worst.length < 6) {
        worst.push('staleH ' + it.id + ' kind=' + it.kind +
                   ' h=' + cur.toFixed(1) + ' want=' + want.toFixed(1));
      }
    }
  }
  state.diag = {
    stale, zombie, badRoom,
    chans: chanCount(tree._anim),
    morphChans: chanCount(tree._morph),
    rows: items.length,
    refH: r,
    worst,
    // Цена кадра и размер DOM — чтобы «тормозит после часа работы»
    // было чем мерить, а не гадать. Рост nodes при неизменном rows =
    // утечка узлов; рост времён фаз при неизменном размере модели =
    // утечка регистраций в тикере.
    nodes: tree.node.querySelectorAll('*').length,
    ms: {
      frame: Ticker.stats.lastFrameMs,
      apply: Ticker.stats.apply, relax: Ticker.stats.relax,
      write: Ticker.stats.write, measure: Ticker.stats.measure,
    },
  };
  // ЗАЩЁЛКИВАЕМ пики. Мгновенный снимок бесполезен: дефект промелькивает
  // и исчезает до следующей перерисовки панели — глазом ловить невозможно.
  // Пики и первое вхождение остаются навсегда.
  const p = state.peak;
  if (stale > p.stale) { p.stale = stale; p.staleAt = state.frames; }
  if (zombie > p.zombie) { p.zombie = zombie; p.zombieAt = state.frames; }
  if (badRoom > p.badRoom) { p.badRoom = badRoom; p.roomAt = state.frames; }
  const ch = state.diag.chans;
  if (ch >= 0) {
    const excess = ch - items.length;
    if (excess > p.chanExcess) { p.chanExcess = excess; p.chanAt = state.frames; }
  }
  if ((stale > 0 || zombie > 0 || badRoom > 0) && p.log.length < 40) {
    p.log.push('f=' + state.frames + ' staleH=' + stale + ' zombie=' + zombie +
               ' room=' + badRoom +
               (worst.length ? ' | ' + worst.join(' | ') : ''));
  }
  state.diag.peak = p;
  // Перемер эталонов ЗДЕСЬ больше НЕ делается. Он создаёт узлы, вставляет
  // их и читает rect — то есть дёргает раскладку. Диагностика обязана быть
  // дешёвой: прибор, меняющий измеряемое, бесполезен. Снос эталонов
  // ловится иначе — флагом _refBad в самом дереве.
}

export const TreeInvariant = {
  attach(tree) {
    if (registry.has(tree)) return registry.get(tree);
    const state = {
      violations: 0,
      checkedRows: 0,
      lastViolation: null,
      badGeom: 0,
      badIdentity: 0,
      badKind: 0,
      // Кольцевой буфер последних нарушений (для лог-панели).
      log: [],
      logCap: 32,
      // Диагностика модели (накопительные дефекты, которые геометрический
      // инвариант не ловит по устройству).
      frames: 0,
      dyingSince: new Map(),
      diag: null,
      // Пики держатся навсегда: дефект промелькивает за кадры, а панель
      // перерисовывается в четыре раза в секунду — мгновенное значение его не ловит.
      peak: {stale: 0, staleAt: 0, zombie: 0, zombieAt: 0, chanExcess: 0, chanAt: 0,
             badRoom: 0, roomAt: 0, log: []},
    };
    const check = () => {
      if (!tree.node || !tree.node.isConnected) return;
      // Кадр без раскладки проверять нельзя: в фоновой вкладке или когда
      // контейнер на миг свёрнут (смена LOD, скрытая панель) браузер возвращает
      // нулевые прямоугольники для ВСЕГО сразу — и инвариант сыпал пачкой ложных
      // нарушений вида rectH=0 при верном dY. Геометрия тут не нарушена,
      // её просто нет.
      if (typeof document.visibilityState === 'string' &&
          document.visibilityState !== 'visible') return;
      if (tree.node.clientHeight === 0 || tree.node.getClientRects().length === 0) return;
      // Диагностика модели — раз в 30 кадров, она о накопительном, а не о кадре.
      state.frames++;
      if (state.frames % 30 === 0) diagnose(tree, state);
      const spacerRect = tree.virt.spacer.getBoundingClientRect();
      const items = tree.items;
      for (const [i, handle] of tree.virt.window) {
        const node = handle.node || handle;
        const rect = node.getBoundingClientRect();
        const expectedH = tree.virt.heights[i];
        const expectedTop = spacerRect.top + tree.virt.offsetOf(i);
        const dH = Math.abs(rect.height - expectedH);
        const dY = Math.abs(rect.top - expectedTop);
        state.checkedRows++;

        const it = items[i];
        const rowid = node.dataset.rowid;
        const identBad = !it || rowid !== it.id;
        const kindBad  = !it || (handle.kind !== it.kind);
        const geomBad  = dH > 0.5 || dY > 0.5;

        if (geomBad || identBad || kindBad) {
          state.violations++;
          if (geomBad)  state.badGeom++;
          if (identBad) state.badIdentity++;
          if (kindBad)  state.badKind++;
          const idPair = identBad
            ? `id["${it ? it.id : ''}"(${it ? it.id.length : 0}) ≠ "${rowid || ''}"(${rowid ? rowid.length : 0})]`
            : '';
          const kindPair = kindBad
            ? ` kind[${it ? it.kind : ''} ≠ ${handle.kind}]`
            : '';
          const geomInfo = geomBad
            ? `dH=${dH.toFixed(2)} dY=${dY.toFixed(2)} (expH=${expectedH.toFixed(2)} rectH=${rect.height.toFixed(2)})`
            : '';
          const now = Math.floor(performance.now());
          const line = `t=${now} i=${i} id="${it ? it.id : '?'}" ${geomInfo}${idPair}${kindPair}`.trim();
          state.log.push(line);
          if (state.log.length > state.logCap) state.log.shift();
          state.lastViolation = {
            i, dH, dY,
            expectedH, rectH: rect.height,
            expectedTop, rectTop: rect.top,
            expectedId: it ? it.id : null, actualId: rowid,
            expectedKind: it ? it.kind : null, actualKind: handle.kind,
            summary: idPair + kindPair,
            line,
          };
        }
      }
    };
    const unreg = Ticker.register('measure', check);
    state.unreg = unreg;
    registry.set(tree, state);
    return state;
  },
  detach(tree) {
    const s = registry.get(tree);
    if (!s) return;
    s.unreg && s.unreg();
    registry.delete(tree);
  },
  stats(tree) { return registry.get(tree); },
};
