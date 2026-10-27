// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Приёмка генератора «чистой комнаты» (src/core/rng.js): 10 тестов — равномерность, пары, биты, период 2^32,
// векторы. Node, без зависимостей. Долгая — общий прогон зовёт её только за векторами (rng.test.mjs).
// Запуск: node tests/frontend/rng_acceptance.mjs            — все тесты (тест 8 крутит счётчик 2^32 раз)
//         node tests/frontend/rng_acceptance.mjs --vectors  — напечатать векторы (для переноса в EXPECTED)
import { seedOf, createRng, hash01, hashU32, _internal } from '../../modules/gui/frontend/src/core/rng.js';

const TWO32 = 4294967296;
let failed = 0;
const report = (n, name, ok, info) => { if (!ok) failed++; console.log(`${ok ? 'ОК  ' : 'ПРОВАЛ'} ${n}. ${name} — ${info}`); };
const f = (x, d = 4) => Number(x).toFixed(d);

// ── статистика ──────────────────────────────────────────────────────────────────────────────────────────────────
// erfc — рациональное приближение (погрешность < 1,2·10^-7), хи-квадрат → p через преобразование Уилсона–Хилферти
// (при 4095 и 65535 степенях свободы погрешность p много меньше порогов 0,001).
const erfc = (x) => { const z = Math.abs(x), t = 1 / (1 + 0.5 * z); const r = t * Math.exp(-z * z - 1.26551223 + t * (1.00002368 + t * (0.37409196 + t * (0.09678418 + t * (-0.18628806 + t * (0.27886807 + t * (-1.13520398 + t * (1.48851587 + t * (-0.82215223 + t * 0.17087277))))))))); return x >= 0 ? r : 2 - r; };
const chiP = (x, k) => { const s = 2 / (9 * k), z = (Math.cbrt(x / k) - (1 - s)) / Math.sqrt(s); return 0.5 * erfc(z / Math.SQRT2); }; // P(χ² ≥ x)
const chi = (arr) => { let tot = 0; for (const o of arr) tot += o; const e = tot / arr.length; let s = 0; for (const o of arr) s += (o - e) ** 2 / e; return chiP(s, arr.length - 1); };
const pOk = (p) => p >= 0.001 && p <= 0.999;

// тесты 1–3 на массиве uint32 (значение/2^32 — то же, что next())
function uniform(u) { const b = new Float64Array(4096); for (let i = 0; i < u.length; i++) b[u[i] >>> 20]++; return chi(b); }
function pairs(u) { const g = new Float64Array(65536); for (let i = 0; i + 1 < u.length; i += 2) g[(u[i] >>> 24) * 256 + (u[i + 1] >>> 24)]++; return chi(g); }
function bits(u) { const o = new Float64Array(32); for (let i = 0; i < u.length; i++) { const v = u[i]; for (let b = 0; b < 32; b++) o[b] += (v >>> b) & 1; } let d = 0; for (const x of o) d = Math.max(d, Math.abs(x / u.length - 0.5)); return d; }

const vectorsOnly = process.argv.includes('--vectors');
function vectors() {
  const v = {};
  for (const s of [0, 1, 42, 0xFFFFFFFF]) { const r = createRng(s); v['nextU32 seed ' + s] = Array.from({ length: 8 }, () => r.nextU32()); }
  v['hashU32 0…7'] = Array.from({ length: 8 }, (_, i) => hashU32(i));
  v["seedOf('')"] = seedOf(''); v["seedOf('fmaos')"] = seedOf('fmaos');
  return v;
}
if (vectorsOnly) { console.log(JSON.stringify(vectors(), null, 2)); process.exit(0); }

// ── 10. Векторы (первыми: быстрые и самые важные — договор между копиями) ─────────────────────────────────────────
const EXPECTED = {
  "nextU32 seed 0": [1229294125,3244221833,121684434,168630965,3901862288,3127976492,1813111402,2505632243],
  "nextU32 seed 1": [362418960,41775773,2007124811,764937321,1436617452,3965589194,2029799052,3834368064],
  "nextU32 seed 42": [3912651232,3787310070,3784982694,222269588,3015809882,706119428,990697694,2360895176],
  "nextU32 seed 4294967295": [493924380,3210861759,2353592583,3350961901,2561618691,2036448734,4265255440,242975949],
  "hashU32 0…7": [2730911762,2886849089,521120525,2464462456,3070845670,598071100,4216902280,561481530],
  "seedOf('')": 2693575707,
  "seedOf('fmaos')": 1476423901,
};
{
  const got = vectors(); const bad = Object.keys(EXPECTED).filter((k) => JSON.stringify(EXPECTED[k]) !== JSON.stringify(got[k]));
  report(10, 'Векторы', bad.length === 0, bad.length ? 'не совпали: ' + bad.join(', ') : `${Object.keys(EXPECTED).length} групп совпали бит в бит`);
}

// ── 1–3. Поток ──────────────────────────────────────────────────────────────────────────────────────────────────
{
  const r = createRng(0), u = new Uint32Array(2e7); for (let i = 0; i < u.length; i++) u[i] = r.nextU32();
  const head = u.subarray(0, 1e7);
  // проверка, что next() = nextU32()/2^32 на тех же состояниях
  const r1 = createRng(7), r2 = createRng(7); let same = true; for (let i = 0; i < 1e5; i++) if (r1.next() !== r2.nextU32() / TWO32) same = false;
  const p1 = uniform(head); report(1, 'Равномерность', pOk(p1) && same, `10^7 значений, 4096 корзин, p = ${f(p1)}; next() = nextU32()/2^32: ${same ? 'да' : 'НЕТ'}`);
  const p2 = pairs(u); report(2, 'Пары', pOk(p2), `10^7 пар (без перекрытия), 256×256, p = ${f(p2)}`);
  const d = bits(head); report(3, 'Биты', d <= 0.001, `10^7 значений, макс. |доля единиц − 0,5| = ${f(d, 6)} (порог 0,001; 1σ = ${f(0.5 / Math.sqrt(1e7), 6)})`);
}

// ── 4. Разные зёрна ─────────────────────────────────────────────────────────────────────────────────────────────
// r — корреляция Пирсона по всем парам (поток зерна i, поток зерна i+1), i = 0…9998, по 1000 значений: ≈10^7 пар.
// Дополнительно (для сведения): r у каждой пары соседей в отдельности; при 1000 значениях у независимых потоков
// стандартное отклонение r ≈ 1/√1000 ≈ 0,032, поэтому порог 0,01 применим только к сводной корреляции.
{
  const N = 10000, L = 1000, a = new Float64Array(N * L);
  for (let s = 0; s < N; s++) { const r = createRng(s); for (let i = 0; i < L; i++) a[s * L + i] = r.next(); }
  let sx = 0, sy = 0, sxx = 0, syy = 0, sxy = 0, n = 0, over3 = 0, maxR = 0;
  for (let s = 0; s + 1 < N; s++) {
    let px = 0, py = 0, pxx = 0, pyy = 0, pxy = 0;
    for (let i = 0; i < L; i++) { const x = a[s * L + i], y = a[(s + 1) * L + i]; px += x; py += y; pxx += x * x; pyy += y * y; pxy += x * y; }
    sx += px; sy += py; sxx += pxx; syy += pyy; sxy += pxy; n += L;
    const rr = (pxy - px * py / L) / Math.sqrt((pxx - px * px / L) * (pyy - py * py / L));
    if (Math.abs(rr) > 3 / Math.sqrt(L)) over3++; maxR = Math.max(maxR, Math.abs(rr));
  }
  const R = (sxy - sx * sy / n) / Math.sqrt((sxx - sx * sx / n) * (syy - sy * sy / n));
  report(4, 'Разные зёрна', Math.abs(R) < 0.01, `сводная |r| = ${f(Math.abs(R), 6)} по ${n} парам; по парам соседей: за 3σ ${over3} из ${N - 1} (ожидается ≈${Math.round((N - 1) * 0.0027)}), макс. |r| ${f(maxR)}`);
}

// ── 5. Лавина хеша ──────────────────────────────────────────────────────────────────────────────────────────────
function avalanche(keys, fn) {
  const c = new Float64Array(1024);
  for (let t = 0; t < keys.length; t++) { const k = keys[t], h = fn(k); for (let i = 0; i < 32; i++) { const d = h ^ fn((k ^ (1 << i)) >>> 0); for (let j = 0; j < 32; j++) c[i * 32 + j] += (d >>> j) & 1; } }
  let m = 0; for (const x of c) m = Math.max(m, Math.abs(x / keys.length - 0.5)); return m;
}
{
  const seq = new Uint32Array(1e6); for (let i = 0; i < 1e6; i++) seq[i] = i;
  const rr = createRng(5), rnd = new Uint32Array(1e6); for (let i = 0; i < 1e6; i++) rnd[i] = rr.nextU32();
  const m1 = avalanche(seq, (k) => hashU32(k)), m2 = avalanche(rnd, (k) => hashU32(k)), m3 = avalanche(seq, (k) => hashU32(12345, k));
  report(5, 'Лавина хеша', Math.max(m1, m2, m3) <= 0.01, `макс. |P − 0,5| по 32×32: ключи 0…10^6−1 ${f(m1)}, случайные 10^6 ${f(m2)}, по salt ${f(m3)} (порог 0,01)`);
}

// ── 6. Соседние ключи ───────────────────────────────────────────────────────────────────────────────────────────
{
  const u = new Uint32Array(1e6 + 1); for (let i = 0; i <= 1e6; i++) u[i] = hashU32(i);
  let same = true; for (let i = 0; i < 1000; i++) if (hash01(i) !== u[i] / TWO32) same = false;
  const p1 = uniform(u), p2 = pairs(u), d = bits(u);
  report(6, 'Соседние ключи', pOk(p1) && pOk(p2) && d <= 0.001 && same, `hash01(0…10^6): p равн. ${f(p1)}, p пар ${f(p2)}, биты ${f(d, 6)} (порог 0,001 = ${f(0.001 / (0.5 / Math.sqrt(1e6 + 1)), 1)}σ при n = 10^6)`);
  // сведения: то же на 10^7 ключей — там порог по битам 6σ
  const v = new Uint32Array(1e7); for (let i = 0; i < 1e7; i++) v[i] = hashU32(i);
  console.log(`       сведения: hash01(0…10^7−1): p равн. ${f(uniform(v))}, p пар ${f(pairs(v))}, биты ${f(bits(v), 6)}`);
}

// ── 7. Строки ───────────────────────────────────────────────────────────────────────────────────────────────────
{
  const strs = []; for (let i = 0; i < 50000; i++) strs.push('agent_mock_' + i); for (let i = 0; i < 49996; i++) strs.push('room_' + i); strs.push('a', 'b', 'ab', 'ba');
  const seen = new Set(); let coll = 0; for (const s of strs) { const h = seedOf(s); if (seen.has(h)) coll++; seen.add(h); }
  // лавина: переворот каждого из 16 бит каждой кодовой единицы каждой строки; клетка (бит входа, бит выхода)
  const c = new Float64Array(16 * 32); let trials = 0;
  for (const s of strs) { const h = seedOf(s); for (let p = 0; p < s.length; p++) { const code = s.charCodeAt(p); trials++;
    for (let b = 0; b < 16; b++) { const t = s.slice(0, p) + String.fromCharCode(code ^ (1 << b)) + s.slice(p + 1); const d = h ^ seedOf(t); for (let j = 0; j < 32; j++) c[b * 32 + j] += (d >>> j) & 1; } } }
  let m = 0; for (const x of c) m = Math.max(m, Math.abs(x / trials - 0.5));
  // суррогатные пары и пустая строка — не падает и различает
  const extra = ['', '😀', '\uD83D', '\uDE00', '😀😀'].map(seedOf); const extraOk = new Set(extra).size === extra.length && extra.every((x) => Number.isInteger(x) && x >= 0 && x < TWO32);
  report(7, 'Строки', coll === 0 && m <= 0.01 && extraOk, `${strs.length} строк: коллизий ${coll}; лавина макс. |P − 0,5| ${f(m)} по ${trials} позициям × 16 бит; пустая/суррогаты: ${extraOk ? 'ок' : 'ПЛОХО'}`);
  console.log(`       сведения: у идеального 32-битного хеша на 10^5 строк ожидается ≈${f(1e5 * (1e5 - 1) / 2 / TWO32, 2)} коллизии`);
}

// ── 8. Период ───────────────────────────────────────────────────────────────────────────────────────────────────
{
  const { STEP, mix, initState } = _internal;
  // поток действительно — счётчик: nextU32 = mix(s0 + k·STEP)
  const s0 = initState(42), r = createRng(42); let isCounter = true;
  for (let k = 1; k <= 1000; k++) if (r.nextU32() !== mix((s0 + Math.imul(k, STEP)) >>> 0)) isCounter = false;
  // счётчик: первый возврат к исходному состоянию
  let s = s0 | 0; const start = s; let steps = 0;
  const t0 = performance.now(); do { s = (s + STEP) | 0; steps++; } while (s !== start); const t = performance.now() - t0;
  report(8, 'Период', isCounter && STEP % 2 === 1 && steps === TWO32, `STEP нечётный (${STEP % 2 === 1}); первый возврат через ${steps} шагов (2^32 = ${TWO32}), ${f(t / 1000, 1)} с; nextU32 = mix(s0 + k·STEP): ${isCounter}`);
}

// ── 9. Скорость ─────────────────────────────────────────────────────────────────────────────────────────────────
{
  const N = 1e8, bench = (fn) => { let best = Infinity, acc = 0; for (let rep = 0; rep < 3; rep++) { const t0 = performance.now(); for (let i = 0; i < N; i++) acc += fn(); best = Math.min(best, performance.now() - t0); } return [best, acc]; };
  const r = createRng(1);
  const [tm] = bench(Math.random), [tr] = bench(() => r.next());
  const [tm2] = bench(Math.random);
  const tmBest = Math.min(tm, tm2);
  report(9, 'Скорость', tr <= tmBest * 1.5, `10^8 вызовов, лучшее из 3: next() ${f(tr, 0)} мс, Math.random() ${f(tmBest, 0)} мс, отношение ${f(tr / tmBest, 2)} (порог 1,5)`);
}

console.log(failed ? `\nПРОВАЛЕНО: ${failed}` : '\nВсе 10 тестов прошли.');
process.exit(failed ? 1 : 0);
