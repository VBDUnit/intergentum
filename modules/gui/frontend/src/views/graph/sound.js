// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗВУК РАБОТЫ СИСТЕМЫ В ГРАФЕ — что и где играть; как звучит в пространстве — движок (engine.audio, Д-40).

   Наборы звуков (setFiles ниже) — пакеты assets/sounds/<набор>.pack (собирает tools/build_gui_sounds.py: моно WAV,
   блок 078 со сжатием); окно качает только пакет выбранного набора и темы. Набор выбирают в плашке громкости.

   Громкость — ручка в полосе над графом (app/sound-control.js, core/sound-level.js): −60 «дБ» — выключено (по
   умолчанию); иначе engine.audio.enable(true), загрузка набора темы окна и общая громкость движка −80…−15 дБ.

   Звучит ТОЛЬКО пока окно в фокусе и вкладка видна (решение владельца 02.11): без фокуса события не играются и не
   копятся, уже звучащее уходит в тишину общей громкостью; вернулся фокус — только новое.

   События (изменения зеркала и движка):
   - родилась активность → агент / тул «рождение» у её тела (тело заводит привязка графа в своём такте — ждём его
     до REBORN_WAIT_MS);
   - узелок развернулся в ноду (engine.onNodeUnfold) → «раскрытие»;
   - умерла → «смерть» (тул — только если прожил не меньше TOOL_DEATH_MIN_MS: короткие тулы не трещат);
   - узелок начал растворяться (флаг FADING) → «узелок растворился»;
   - печать в ленту — по допечатке на экране (модели лент, feed-model.js: onTyping), а не по приходу пачки: звучит
     то, что человек видит, и в такт тому, как оно печатается. Агенту — «токен ответа» (размышление — один пик в
     начале блока), тулу — «тик работы»; не чаще TICK_MIN_MS на активность и не больше TICKS_PER_BATCH за такт;
     первыми — самые заметные на экране; тише остальных на TICK_DB (агент) и TOOL_TICK_DB (тул); высота — гистограмма
     TICK_SPREAD по замеру Prey и ±TICK_JITTER (режим «разброс») либо ровная (режимы «один голос»).
   Всё играется СРАЗУ, без задержек (владелец 03.11: звук позже картинки — мозг их не связывает).
   Пакет со сбросом мира (I-кадр, пересинхронизация, перезапуск, перемотка) не звучит: это загрузка, а не события.

   Высота по вложенности комнат: +SEMITONES_PER_LEVEL полутонов за уровень. Ручки высоты у движка нет (только
   разброс), поэтому сдвинутый вариант звука готовится здесь пересэмплингом PCM и грузится отдельным ключом. */

import { Theme } from '../../core/theme.js';
import { SoundLevel, SoundSet } from '../../core/sound-level.js';
import { KIND, AF } from '../../world/world.js';
import { decodeBlock } from '../../stream/codec078/reader.js';
import { T } from '../../stream/codec078/format.js';

const BASE = 'src/assets/sounds/';
const KEYS_MAIN = ['agent_birth', 'agent_unfold', 'agent_death', 'agent_gone', 'agent_token', 'agent_thinking',
  'tool_birth', 'tool_unfold', 'tool_death', 'tool_gone', 'tool_call', 'tool_result', 'tool_tick'];
const SEMITONES_PER_LEVEL = 2;
const TOOL_DEATH_MIN_MS = 3000;
const TICK_MIN_MS = 100;
const TICKS_PER_BATCH = 6;
const REBORN_WAIT_MS = 1500;
const UNFOLD_MERGE_MS = 300;   // раскрытие ближе этого к рождению — одно событие, вторая часть молчит
const MUTED_DB = -150;
const MIN_AUDIBLE_DB = -110;
//: Пачки токенов и тики работы — тише окружения (владелец 03.11) и с большим разбросом высоты на каждый пик, как в
//: меню Prey. Замер записи владельца 03.11: пики 3,7–10,9 кГц, не по нотам (высота плавающая), основная масса — ниже
//: образца (−8…0 полутонов от ~6 кГц), выше — реже. Сдвиг пика берётся из этой гистограммы (полутон → вес) и
//: дополняется плавным ±TICK_JITTER (доля частоты; 0,03 ≈ ±½ полутона) — высоты ложатся между нотами, как у образца.
const TICK_DB = -23;        // пики токенов агента (владелец 03.11: −15, ещё −15, потом +7)
const TICK_V4_DB = TICK_DB + 8;   // «тик» v4 — на 8 дБ громче пика (владелец 03.11)
const TICK_BIRDS_DB = -15;  // птичьи «токены» — как тики тулов (проба 03.11, подстроить на слух)
const TOOL_TICK_DB = -15;   // тики работы тула — без второго понижения (владелец 03.11: им и так комфортно)
const TICK_SPREAD = { '-8': 7, '-7': 8, '-6': 5, '-5': 4, '-4': 11, '-3': 6, '-2': 6, '-1': 6, 0: 4, 1: 1, 2: 2, 4: 4, 5: 1,
  6: 2, 7: 2, 8: 2, 9: 1, 10: 2 };
const TICK_SPREAD_BAG = Object.entries(TICK_SPREAD).flatMap(([d, w]) => Array(w).fill(+d));   // по весам — выбор одним случайным
const TICK_JITTER = 0.03;
const TICK_KEYS = ['agent_token', 'tool_tick'];
// Наборы звуков (core/sound-level.js SoundSet, решение владельца 03.11). Звук в коде — логическое имя (agent_birth …);
// файлы — по набору: у «скайфай» — своя папка темы окна, у «птиц» — одна папка, 4 варианта каждого звука по кругу
// (round-robin), ночью (тёмная тема) смерть агента — сова. Грузится только то, что звучит в выбранном наборе.
// В режимах «один голос» токены агентов всей системы звучат по одному и не чаще TOKEN_GAP_MS: созвучие нескольких
// чистых высоких тонов даёт биения — «скрежет» (разбор записи Prey и релиза, 03.11). Птицы поют дольше (~1 с, с
// хвостом леса) — им реже (BIRD_GAP_MS) и без обрыва прошлой.
const TOKEN_GAP_MS = 110;
const BIRD_GAP_MS = 320;
const PREWARM_LEVELS = 5;
const RR = 4;
const SCIFI = KEYS_MAIN;
const SCIFI_TICK = { agent_token: 'agent_token_v4_', agent_thinking: 'agent_thinking_v4_' };
const BIRDS = ['agent_birth', 'agent_unfold', 'agent_death', 'agent_gone', 'agent_token', 'agent_thinking',
  'tool_birth', 'tool_unfold', 'tool_death', 'tool_gone', 'tool_tick', 'night_owl'];
// Поправки громкости отдельных звуков набора, дБ (на слух владельца).
const GAIN = { birds: { tool_birth: -10, tool_unfold: -10 } };   // запуск тула у птиц — тише (03.11)
// Рождение тула у птиц — синица «ти-чер, ти-чер» разрезана по паузе между парами (владелец 03.11: части — в такт
// экрану): первая пара — узелок появился, вторая — развернулся в ноду.

// набор → { папка, логическое имя → [файлы-варианты] }
function setFiles(set, theme) {
  const out = {};
  if (set === 'birds') {
    for (const k of BIRDS) out[k] = Array.from({ length: RR }, (_, i) => `${k}_${i + 1}`);
    if (theme === 'dark') out.agent_death = out.night_owl;   // ночь: вместо смерти агента — сова
    delete out.night_owl;
    return { pack: 'birds', names: out };
  }
  for (const k of SCIFI) out[k] = [k];
  if (set === 'scifi_tick') for (const [k, prefix] of Object.entries(SCIFI_TICK)) out[k] = Array.from({ length: RR }, (_, i) => prefix + (i + 1));
  return { pack: `scifi_${theme}`, names: out };
}

// --- PCM: разбор WAV (16 бит), пересэмплинг, сборка WAV ---
function parseWav(ab) {
  const v = new DataView(ab);
  let off = 12, fmt = null, data = null;
  while (off + 8 <= v.byteLength) {
    const id = String.fromCharCode(v.getUint8(off), v.getUint8(off + 1), v.getUint8(off + 2), v.getUint8(off + 3));
    const size = v.getUint32(off + 4, true);
    if (id === 'fmt ') fmt = { ch: v.getUint16(off + 10, true), sr: v.getUint32(off + 12, true), bits: v.getUint16(off + 22, true) };
    if (id === 'data') data = { off: off + 8, size };
    off += 8 + size + (size & 1);
  }
  if (!fmt || !data || fmt.bits !== 16) throw new Error('звук: ждали WAV PCM 16 бит');
  return { ch: fmt.ch, sr: fmt.sr, pcm: new Int16Array(ab.slice(data.off, data.off + data.size)) };
}
function shifted(wav, semis) {
  const r = Math.pow(2, semis / 12), ch = wav.ch, n = Math.floor(wav.pcm.length / ch / r);
  const out = new Int16Array(n * ch);
  for (let i = 0; i < n; i++) {
    const p = i * r, k = Math.floor(p), f = p - k;
    for (let c = 0; c < ch; c++) {
      const a = wav.pcm[k * ch + c], b = (k + 1) * ch + c < wav.pcm.length ? wav.pcm[(k + 1) * ch + c] : 0;
      out[i * ch + c] = a + (b - a) * f;
    }
  }
  const ab = new ArrayBuffer(44 + out.byteLength), v = new DataView(ab);
  const w = (o, s) => { for (let i = 0; i < 4; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  w(0, 'RIFF'); v.setUint32(4, 36 + out.byteLength, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, ch, true); v.setUint32(24, wav.sr, true);
  v.setUint32(28, wav.sr * ch * 2, true); v.setUint16(32, ch * 2, true); v.setUint16(34, 16, true);
  w(36, 'data'); v.setUint32(40, out.byteLength, true);
  new Int16Array(ab, 44).set(out);
  return ab;
}

export function createSound({ engine, mirror, host, feeds = null }) {
  const audio = engine && engine.audio;
  if (!audio || !mirror) return { destroy() {} };
  const A = mirror.A;
  // Порог слышимости движка (cfg.audioMinDb, по умолчанию −60) считается по ИТОГУ: звук + вид + общая + пространство.
  // У нас общая ручкой −80…−15, а токены ещё на 23 дБ тише — при −60 почти все пики отсекались как «неслышимые»
  // (замер 03.11). Порог опускаем ниже: тишину режет и так ручка громкости.
  engine.cfg.audioMinDb = MIN_AUDIBLE_DB;
  let on = false, theme = null, loading = null;
  const wavs = new Map();           // ключ → разобранный WAV темы (для сдвигов высоты)
  const loaded = new Set();         // ключи, отданные движку (с высотой: «ключ@полутоны»)
  const lastTick = new Map();       // id активности → мс последнего тика
  const born = new Map();           // id активности → мс рождения (видели сами)
  const fading = new Set();         // слоты, у которых уже звучало «растворился»
  const birthAt = new Map();       // id → мс, когда прозвучало рождение
  const pending = [];               // рождения, ждущие тела: { id, key, semis, until }
  let raf = 0;
  let lastPlayed = null;            // канал последнего play (для «один голос»)
  let tokenCh = null, tokenAt = 0;   // токены агентов в режимах «один голос»

  // --- фокус: звук только в активной вкладке ---
  const active = () => on && !document.hidden && document.hasFocus();
  const syncFocus = () => { if (on) audio.setMasterVolume(active() ? SoundLevel.realDb() : MUTED_DB); };
  window.addEventListener('focus', syncFocus);
  window.addEventListener('blur', syncFocus);
  document.addEventListener('visibilitychange', syncFocus);

  // --- набор звуков темы ---
  let names = {};                   // логическое имя → ключи вариантов (файлы набора)
  const turn = new Map();           // логическое имя → номер следующего варианта (round-robin)
  let loadedFor = null;             // «набор|тема», что загружено
  async function loadSet(set, th) {
    for (const k of loaded) audio.unload(k);
    loaded.clear(); wavs.clear();
    const want = set + '|' + th;
    loadedFor = want; theme = th;
    const f = setFiles(set, th);
    names = f.names;
    const files = [...new Set(Object.values(f.names).flat())];
    const pack = await packOf(f.pack);
    if (loadedFor !== want) return;
    for (const k of files) {
      const u8 = pack.get(k);
      if (!u8) { console.warn(`[звук] в пакете ${f.pack} нет ${k}`); continue; }
      const ab = u8.buffer.slice(u8.byteOffset, u8.byteOffset + u8.byteLength);   // своя копия: движок её заберёт
      wavs.set(k, parseWav(ab));
      audio.load(k, ab); loaded.add(k);
    }
    // разброс высоты пиков и уровни вложенности — заранее: вариант, которого ещё нет, первый раз промолчал бы
    if (set === 'scifi_random') for (const k of TICK_KEYS) for (const d of Object.keys(TICK_SPREAD)) keyAt(k, +d);
    for (let lv = 1; lv < PREWARM_LEVELS; lv++) for (const k of [...(names.agent_token || []), ...(names.agent_thinking || [])]) keyAt(k, SEMITONES_PER_LEVEL * lv);
  }
  // Пакет набора (tools/build_gui_sounds.py): блок 078 со сжатием, одно значение {format, sounds: {ключ: WAV}} — одним
  // запросом, расжатие — браузером (DecompressionStream), разбор — своим читателем 078. Скачанный держим, пока окно
  // открыто: смена набора или темы туда-обратно не качает заново.
  const packs = new Map();          // имя пакета → Promise<Map ключ → Uint8Array WAV>
  function packOf(name) {
    let p = packs.get(name);
    if (!p) {
      p = (async () => {
        const r = await fetch(`${BASE}${name}.pack`);
        if (!r.ok) throw new Error(`звук: пакет ${name}: ${r.status}`);
        const { values } = await decodeBlock(new Uint8Array(await r.arrayBuffer()));
        const v = values[0], out = new Map();
        const sounds = v && v.t === T.DICT ? v.values[v.keys.indexOf('sounds')] : null;
        if (!sounds || sounds.t !== T.DICT) throw new Error(`звук: пакет ${name} — не {format, sounds}`);
        sounds.keys.forEach((k, i) => out.set(k, sounds.values[i]));
        return out;
      })();
      p.catch(() => packs.delete(name));   // не скачался — следующий раз заново
      packs.set(name, p);
    }
    return p;
  }
  const reload = () => { loading = loadSet(SoundSet.get(), Theme.get()).catch((e) => console.error('[звук]', e)); };
  const gainOf = (name) => (GAIN[SoundSet.get()] || {})[name] || 0;
  // логическое имя → ключ файла (вариант по кругу); нет в наборе — null (молчит)
  function fileOf(name) {
    const list = names[name];
    if (!list || !list.length) return null;
    const i = turn.get(name) || 0; turn.set(name, i + 1);
    return list[i % list.length];
  }
  function keyAt(k, semis) {
    if (!semis) return loaded.has(k) ? k : null;
    const key = `${k}@${semis}`;
    if (!loaded.has(key)) {
      const w = wavs.get(k);
      if (!w) return null;
      audio.load(key, shifted(w, semis)); loaded.add(key);   // декод асинхронный: этот раз может промолчать
    }
    return key;
  }

  // --- что играть ---
  // видимая площадь тела в видимой части холста, px² (0 — за краем)
  function seenArea(body) {
    const r = engine.screenRectOf(body), w = host.clientWidth, h = host.clientHeight;
    if (!r) return 0;
    const x0 = Math.max(0, r.x), y0 = Math.max(0, r.y), x1 = Math.min(w, r.x + r.w), y1 = Math.min(h, r.y + r.h);
    return x1 > x0 && y1 > y0 ? (x1 - x0) * (y1 - y0) : 0;
  }
  const depthOf = (a) => { let d = 0, r = A.room[a]; while (r >= 0 && d < 64) { d++; r = A.room[r]; } return Math.max(0, d - 1); };
  const fam = (a) => (A.kind[a] === KIND.AGENT ? 'agent' : A.kind[a] === KIND.TOOL ? 'tool' : null);
  function play(id, name, semis = 0, kind = name, jitter = 0) {
    const body = engine.bodyOfActivity(id);
    const file = fileOf(name);
    const key = file ? keyAt(file, semis) : null;
    lastPlayed = null;
    if (body < 0 || !key) return false;
    const ch = audio.play({ sound: key, kind, volumeDb: gainOf(name), place: { body }, pitch: { jitter } });
    lastPlayed = ch;
    return true;
  }
  function later(id, name, semis) {
    pending.push({ id, name, semis, until: performance.now() + REBORN_WAIT_MS });
    if (!raf) raf = requestAnimationFrame(flush);
  }
  function flush() {
    raf = 0;
    const now = performance.now();
    for (let i = pending.length - 1; i >= 0; i--) {
      const p = pending[i];
      if (play(p.id, p.name, p.semis, 'birth')) { birthAt.set(p.id, now); pending.splice(i, 1); }
      else if (now > p.until) pending.splice(i, 1);
    }
    if (pending.length) raf = requestAnimationFrame(flush);
  }

  const offMirror = mirror.watch((ch) => {
    if (!active() || !wavs.size) return;
    if (ch.resets || ch.world) { for (const a of ch.created) born.set(A.id[a], 0); return; }   // загрузка мира — тихо
    const now = performance.now();
    for (const a of ch.created) {
      const f = fam(a); if (!f) continue;
      born.set(A.id[a], now);
      later(A.id[a], `${f}_birth`, 0);
    }
    for (const a of ch.died) {
      const f = fam(a); if (!f) continue;
      const t0 = born.get(A.id[a]);
      if (f === 'tool' && t0 !== undefined && t0 !== 0 && now - t0 < TOOL_DEATH_MIN_MS) continue;
      play(A.id[a], `${f}_death`, 0, 'death');
    }
    for (const a of ch.attr) {
      if (!(A.flags[a] & AF.FADING) || fading.has(a)) continue;
      fading.add(a);
      const f = fam(a); if (f) play(A.id[a], `${f}_gone`, 0, 'gone');
    }
    for (const g of ch.gone) { fading.delete(g.slot); born.delete(g.id); lastTick.delete(g.id); lastKind.delete(g.id); birthAt.delete(g.id); }
  });
  // Печать в ленту — в такт тому, что видно (владелец 03.11: «звуки печати и сама печать живут своей жизнью», «агента
  // передо мной не слышно»). Источник — модели лент (feed-model.js): они допечатывают пришедший текст плавно, кадр за
  // кадром, и сообщают, сколько допечатали на экране. Лента есть только у нод, которые показывают содержимое, — значит,
  // звучит то, что человек видит. События одного такта копятся и разбираются разом: первыми — самые заметные.
  const typed = new Map();          // id → { answer, think } за такт
  let typedArmed = false;
  const lastKind = new Map();       // id → 'answer' | 'think' — что печаталось в прошлый раз
  const offTyping = feeds && feeds.onTyping ? feeds.onTyping((id, answer, think) => {
    if (!active() || !wavs.size) return;
    const e = typed.get(id) || { answer: 0, think: 0 };
    e.answer += answer; e.think += think; typed.set(id, e);
    if (!typedArmed) { typedArmed = true; queueMicrotask(typingTick); }
  }) : null;
  function typingTick() {
    typedArmed = false;
    const now = performance.now(), cands = [];
    for (const [id, e] of typed) {
      const a = mirror.byId.get(id);
      if (a === undefined) continue;
      const f = fam(a); if (!f) continue;
      // размышление — один пик в начале блока; ответ — пик на каждую допечатку (не чаще TICK_MIN_MS)
      const kind = e.answer > 0 ? 'answer' : 'think';
      const was = lastKind.get(id); lastKind.set(id, kind);
      if (kind === 'think' && was === 'think') continue;
      if (kind === 'answer' && now - (lastTick.get(id) || 0) < TICK_MIN_MS) continue;
      const body = engine.bodyOfActivity(id);
      if (body < 0) continue;
      cands.push({ a, f, id, typing: kind, seen: seenArea(body) });
    }
    typed.clear();
    cands.sort((x, y) => y.seen - x.seen);
    const set = SoundSet.get(), birds = set === 'birds', gap = birds ? BIRD_GAP_MS : TOKEN_GAP_MS;
    let ticks = 0, agentDone = set === 'scifi_random' || now - tokenAt < gap;
    for (const c of cands) {
      if (ticks >= TICKS_PER_BATCH) break;
      const level = SEMITONES_PER_LEVEL * depthOf(c.a);
      if (c.f === 'agent' && set !== 'scifi_random') {
        // один голос на всю систему: не раньше gap после прошлого; прошлый пик ещё звучит — гасим коротко (птиц —
        // нет: их хвост в лесу — часть звука)
        if (agentDone) continue;
        const name = c.typing === 'think' && names.agent_thinking ? 'agent_thinking' : 'agent_token';
        const prev = tokenCh;
        play(c.id, name, level, birds ? 'tick_birds' : set === 'scifi_tick' ? 'tick_v4' : 'tick', 0);
        if (lastPlayed == null) continue;                 // не слышно (за краем) — следующий
        if (!birds && prev != null && prev !== lastPlayed) audio.stop(prev, { fadeMs: 12 });
        tokenCh = lastPlayed; tokenAt = now; agentDone = true;
        lastTick.set(c.id, now); ticks++;
        continue;
      }
      if (c.f === 'tool' && birds && now - (lastTick.get(c.id) || 0) < BIRD_GAP_MS) continue;
      const spread = birds ? 0 : TICK_SPREAD_BAG[Math.floor(Math.random() * TICK_SPREAD_BAG.length)];
      const name = c.f === 'agent' ? 'agent_token' : 'tool_tick';
      play(c.id, name, level + spread, c.f === 'agent' ? 'tick' : 'tool_tick', birds ? 0 : TICK_JITTER);
      if (lastPlayed == null) continue;
      lastTick.set(c.id, now); ticks++;
    }
  }

  const prevUnfold = engine.onNodeUnfold;
  engine.onNodeUnfold = (nid, info) => {
    if (typeof prevUnfold === 'function') prevUnfold(nid, info);
    const a = info && info.activityId != null ? mirror.byId.get(info.activityId) : undefined;
    if (!active() || a === undefined) return;
    // Узелок развернулся сразу после появления (ещё звучит первая часть или рождение ждёт тела) — на экране это одно
    // событие: вторую часть не играем, иначе две части накладываются вразнобой с картинкой.
    const id = info.activityId, t = birthAt.get(id);
    if (pending.some((x) => x.id === id) || (t !== undefined && performance.now() - t < UNFOLD_MERGE_MS)) return;
    const f = fam(a); if (f) play(id, `${f}_unfold`, 0, 'unfold');
  };

  // --- громкость и включение: ручка в полосе (app/sound-control.js) ---
  // −60 на ручке — выключено; иначе общая громкость движка (−80…−15 дБ). Первое включение — из жеста человека
  // (ползунок) или по первому нажатию на странице, если громкость уже стояла (браузер не даст звук без жеста).
  function apply() {
    const want = !SoundLevel.off();
    if (want && !on) {
      on = true;
      audio.enable(true);
      audio.setKindVolume('tick', TICK_DB);
      audio.setKindVolume('tool_tick', TOOL_TICK_DB);
      audio.setKindVolume('tick_v4', TICK_V4_DB);
      audio.setKindVolume('tick_birds', TICK_BIRDS_DB);
      if (loadedFor !== SoundSet.get() + '|' + Theme.get()) reload();
    } else if (!want && on) { on = false; audio.enable(false); }
    syncFocus();
  }
  const offLevel = SoundLevel.watch(apply);
  const arm = () => { document.removeEventListener('pointerdown', arm, true); apply(); };
  if (!SoundLevel.off()) document.addEventListener('pointerdown', arm, true);
  const offTheme = Theme.watch(() => { if (on) reload(); });
  const offSet = SoundSet.watch(() => { if (on) reload(); });

  return {
    get on() { return on; },
    get loading() { return loading; },
    destroy() {
      offMirror(); offTheme(); offSet(); offLevel(); if (offTyping) offTyping();
      window.removeEventListener('focus', syncFocus); window.removeEventListener('blur', syncFocus);
      document.removeEventListener('visibilitychange', syncFocus);
      document.removeEventListener('pointerdown', arm, true);
      if (raf) cancelAnimationFrame(raf);
      engine.onNodeUnfold = prevUnfold;
      if (on) audio.enable(false);
    },
  };
}
