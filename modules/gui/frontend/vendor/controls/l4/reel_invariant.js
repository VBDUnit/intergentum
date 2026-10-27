// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// ReelInvariant — блокирующие инварианты ленты (И-Ф1..И-Ф5).
//
// В дереве инвариант `rect === slot` держится на ленте высот: слот известен
// из модели. В ленте высоты известны ТОЛЬКО для смонтированного окна,
// поэтому формулировка другая — и к ней добавляются три инварианта, которых
// у дерева не было:
//
//   И-Ф1 geom     — rect.top смонтированного = накопленная сумма измеренных
//                   высот от начала окна; rect.height = записанная высота.
//   И-Ф2 thumb    — доля монотонна по прокрутке, непрерывна (без скачков
//                   сверх демпфера), на концах ровно 0 и ровно 1.
//   И-Ф3 seam     — экранная Y якорного элемента непрерывна ЧЕРЕЗ смену
//                   якоря: |Y до − Y после| = 0 в кадр переякоривания.
//                   Главный источник видимых прыжков.
//   И-Ф4 coverage — вне телепорт-кадра вьюпорт полностью покрыт окном:
//                   непокрытый край запрещён.
//   И-Ф5 ident    — dataset.msgid соответствует модели (тот же класс багов
//                   «слот правильный, житель чужой», что в дереве).

import {Ticker} from '../l1/ticker.js';

const registry = new Map();

export const ReelInvariant = {
  // idOf(i) → якорь элемента i в модели (для И-Ф5).
  attach(reel, idOf) {
    if (registry.has(reel)) return registry.get(reel);
    const state = {
      checked: 0,
      violations: 0,
      badGeom: 0, badThumb: 0, badSeam: 0, badCover: 0, badIdent: 0,
      lastViolation: null,
      log: [], logCap: 32,
    };
    // Состояние между кадрами — для монотонности тумба и шва.
    let prevFraction = null;
    let prevAnchor = null;
    let prevAnchorY = null;
    let prevWinY = null;

    const fail = (kind, line) => {
      state.violations++;
      state[kind]++;
      state.lastViolation = line;
      state.log.push(line);
      if (state.log.length > state.logCap) state.log.shift();
    };

    const check = () => {
      if (!reel.host || !reel.host.isConnected) return;
      if (reel.suspended) return;   // лента выгружена, геометрии нет
      const winRect = reel.win.getBoundingClientRect();
      const hostRect = reel.host.getBoundingClientRect();
      const t = Math.floor(performance.now());

      // ── И-Ф1 + И-Ф5 ──
      // И-Ф1 сверяет DOM с ТЕНЕВОЙ копией — с тем, что было ПОСЛЕДНИЙ РАЗ
      // ЗАПИСАНО. Модель (offsets) меняется в measure, а transform пишется
      // в write СЛЕДУЮШЕГО кадра — разрыв в один кадр легален. Сверяя с
      // ещё не выложенной моделью, инвариант краснел бы по построению
      // на каждое изменение высот (dH=0, dY на сотни пикселей).
      for (const [i, h] of reel.mounted) {
        if (i < reel.shownFirst || i > reel.shownLast) continue;
        const node = h.node || h;
        const rect = node.getBoundingClientRect();
        const k = i - reel.shownFirst;
        if (k < 0 || k >= reel.offsetsShown.length) continue;
        // Размер строки ещё не дошёл до модели — сверять нечего. Лента меряет
        // по грязи: наблюдатель размеров отдаёт высоту ПОСЛЕ раскладки этого
        // кадра, а применяется она в measure СЛЕДУЮЩЕГО. В этот промежуток
        // модель законно держит засеянную оценку, и сравнение с фактом
        // краснело бы на каждом новом жителе окна — шум на нормальной работе.
        // Геометрию проверяем только у строк, чей размер уже принят.
        const pending = (reel._awaiting && reel._awaiting.has(node)) ||
                        (reel._pendingH && reel._pendingH.has(node));
        if (!pending) {
          state.checked++;
          const expTop = winRect.top + reel.offsetsShown[k];
          const expH   = reel.heights[i - reel.first];
          const dY = Math.abs(rect.top - expTop);
          const dH = Math.abs(rect.height - expH);
          if (dY > 0.5 || dH > 0.5) {
            fail('badGeom', `t=${t} И-Ф1 i=${i} dY=${dY.toFixed(2)} dH=${dH.toFixed(2)}`);
          }
        }
        if (idOf) {
          const want = idOf(i);
          const got = node.dataset.msgid;
          if (want != null && got !== want) {
            fail('badIdent', `t=${t} И-Ф5 i=${i} id["${want}" ≠ "${got}"]`);
          }
        }
      }

      // ── И-Ф4: покрытие вьюпорта ──
      // Телепорт-кадр исключён, как и кадры до первого фактического
      // измерения окна: до него границы считаны по засеянным оценкам
      // и непокрытие легально — следующий кадр пересоберёт окно.
      if (!reel._teleported && reel._measuredWin && !reel.suspended &&
          !reel._teleportGrace && !reel._structDirty &&
          reel.shownLast >= reel.shownFirst &&
          reel.count > 0 && reel.winH > 0) {
        const top = reel.winY;
        const bot = reel.winY + reel._vh;
        // Верхний край не покрыт, хотя выше есть контент.
        if (top < -0.5 && reel.first > 0) {
          fail('badCover', `t=${t} И-Ф4 верх не покрыт: winY=${top.toFixed(1)}`);
        }
        // Нижний край не покрыт, хотя ниже есть контент.
        if (bot > reel.winH + 0.5 && reel.last < reel.count - 1) {
          fail('badCover', `t=${t} И-Ф4 низ не покрыт: winY+vh=${bot.toFixed(1)} winH=${reel.winH.toFixed(1)}`);
        }
      }

      // ── И-Ф3: шов переякоривания ──
      // Сравниваем НЕ между кадрами: между кадрами прокрутка легально
      // сдвинула winY, и экранная Y прежнего якоря ОБЯЗАНА измениться ровно
      // на шаг прокрутки — это не разрыв шва, а прокрутка. Шов — разница
      // Y якоря ДО и ПОСЛЕ пересборки в ОДНОМ кадре; её считает сам Reel
      // в _rebuildWindow и кладёт в _seamError.
      if (reel._seamError > 0.5) {
        fail('badSeam', `t=${t} И-Ф3 шов: якорь ${reel.anchor} dY=${reel._seamError.toFixed(2)}`);
      }

      // ── И-Ф2: тумб ──
      const f = reel.fraction();
      if (f < -0.0001 || f > 1.0001) {
        fail('badThumb', `t=${t} И-Ф2 доля вне [0,1]: ${f.toFixed(4)}`);
      }
      if (prevFraction !== null && prevWinY !== null && !reel._teleportGrace && !reel.gliding) {
        const scrolledDown = reel.winY > prevWinY + 0.5;
        const scrolledUp   = reel.winY < prevWinY - 0.5;
        // Монотонность проверяется БЕЗ освобождения по смене якоря: доля
        // считается от якоря и монотонна по построению, значит переякоривание
        // больше не оправдание для шага назад. С освобождением инвариант
        // не полицировал бы то, что обещано. Допуск 1e-4 на дроби.
        if (scrolledDown && f < prevFraction - 1e-4) {
          fail('badThumb', `t=${t} И-Ф2 немонотонно вниз: ${prevFraction.toFixed(5)}→${f.toFixed(5)}`);
        }
        if (scrolledUp && f > prevFraction + 1e-4) {
          fail('badThumb', `t=${t} И-Ф2 немонотонно вверх: ${prevFraction.toFixed(5)}→${f.toFixed(5)}`);
        }
      }
      // Концы: у самого верха ровно 0, у самого низа ровно 1.
      if (reel.first === 0 && reel.winY <= 0.5 && f !== 0) {
        fail('badThumb', `t=${t} И-Ф2 верх не 0: ${f.toFixed(5)}`);
      }
      if (reel.last >= reel.count - 1 && reel.count > 0 &&
          reel.winY >= reel.winH - reel._vh - 0.5 && f !== 1) {
        fail('badThumb', `t=${t} И-Ф2 низ не 1: ${f.toFixed(5)}`);
      }

      prevFraction = f;
      prevAnchor = reel.anchor;
      prevWinY = reel.winY;
      // Кадр доезда отработан: флаг снимает полиция, а не Reel — иначе
      // последний кадр пружины проверялся бы на монотонность уже без
      // индульгенции.
      reel.gliding = false;
      void prevAnchorY; void hostRect;
    };

    state.unreg = Ticker.register('measure', check);
    registry.set(reel, state);
    return state;
  },
  detach(reel) {
    const s = registry.get(reel);
    if (!s) return;
    s.unreg && s.unreg();
    registry.delete(reel);
  },
  stats(reel) { return registry.get(reel); },
};
