// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ЗВУК РАБОТЫ СИСТЕМЫ В ГРАФЕ — что и где играть; как звучит в пространстве — движок (engine.audio, Д-40).

   Звуковые темы — данными (core/sound-themes.js): какой пакет, какой файл и сколько вариантов на событие, разброс
   высоты, громкость, сколько голосов у токенов. Здесь о конкретных темах ничего не известно. Пакеты —
   assets/sounds/<пакет>.pack (собирает tools/build_gui_sounds.py: моно WAV, блок 078 со сжатием); окно качает только
   пакет выбранной темы. Тему выбирают в плашке громкости.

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
     первыми — самые заметные на экране; громкость, разброс высоты и голоса — по теме.
   Всё играется СРАЗУ, без задержек (владелец 03.11: звук позже картинки — мозг их не связывает).
   Пакет со сбросом мира (I-кадр, пересинхронизация, перезапуск, перемотка) не звучит: это загрузка, а не события.

   Высота по вложенности комнат: +SEMITONES_PER_LEVEL полутонов за уровень. Для пиков готовим варианты PCM
   заранее. Для длинных фраз движок меняет скорость при запуске с учётом регистра конкретной активности. */

import { seedOf, hash01 } from '../../core/rng.js';
import { Theme } from '../../core/theme.js';
import { SoundLevel, SoundSet } from '../../core/sound-level.js';
import { SOUND_THEMES } from '../../core/sound-themes.js';
import { KIND, AF } from '../../world/world.js';
import { decodeBlock } from '../../stream/codec078/reader.js';
import { T } from '../../stream/codec078/format.js';

const BASE = 'src/assets/sounds/';
const SEMITONES_PER_LEVEL = 2;
const TOOL_DEATH_MIN_MS = 3000;
const TICK_MIN_MS = 100;
const TICKS_PER_BATCH = 6;
const REBORN_WAIT_MS = 1500;
const UNFOLD_MERGE_MS = 300;   // раскрытие ближе этого к рождению — одно событие, вторая часть молчит
const MUTED_DB = -150;
const MIN_AUDIBLE_DB = -110;
const PREWARM_LEVELS = 5;
const CUT_FADE_MS = 12;
// печать агента, у которой высота растёт с вложенностью комнат
const NESTED_EVENTS = ['agent_token', 'agent_thinking'];
// вид звука для движка по умолчанию — часть имени события после семьи: agent_birth → birth
const kindOf = (event, spec) => spec.kind || event.slice(event.indexOf('_') + 1);
const packOfTheme = (desc, theme) => (typeof desc.pack === 'function' ? desc.pack(theme) : desc.pack);

// основа → ключи вариантов в пакете: `основа_1` … `основа_N` подряд с 1 (сколько есть), иначе один файл `основа`
function variantsOf(pack, stem) {
  const out = [];
  for (let i = 1; pack.has(`${stem}_${i}`); i++) out.push(`${stem}_${i}`);
  return out.length ? out : pack.has(stem) ? [stem] : [];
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
  const typed = new Map();          // id → { answer, think } за такт
  const lastKind = new Map();       // id → 'answer' | 'think' — что печаталось в прошлый раз
  const lastTick = new Map();       // id активности → мс последнего тика
  const phrases = new Map();        // id → последний прозвучавший вариант и срок следующей допустимой фразы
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

  // --- звуковая тема ---
  let desc = null;                  // описание выбранной темы (core/sound-themes.js), пока она загружена
  let names = {};                   // событие → ключи вариантов в пакете
  const turn = new Map();           // событие → номер следующего варианта (round-robin)
  let loadedFor = null;             // «тема|тема окна», что загружено
  async function loadSet(set, th) {
    for (const k of loaded) audio.unload(k);
    loaded.clear(); wavs.clear(); typed.clear(); phrases.clear();
    const want = set + '|' + th;
    loadedFor = want; theme = th;
    const d = SOUND_THEMES[set];
    desc = null; names = {};
    if (!d) { console.warn(`[звук] нет темы ${set}`); return; }
    const packName = packOfTheme(d, th);
    const pack = await packOf(packName);
    if (loadedFor !== want) return;
    for (const [kind, db] of Object.entries(d.kinds || {})) audio.setKindVolume(kind, db);
    const out = {};
    for (const [event, spec] of Object.entries(d.sounds)) {
      const stem = (th === 'dark' && spec.dark) || spec.file || event;
      out[event] = variantsOf(pack, stem).slice(0, spec.variants ?? Infinity);
      if (spec.phrases && out[event].length !== spec.phrases.perVoice * spec.phrases.intervalsMs.length) {
        throw new Error(`звук: в пакете ${packName} число вариантов ${stem} не совпадает с описанием голосов`);
      }
      if (!out[event].length) console.warn(`[звук] в пакете ${packName} нет ${stem}`);
    }
    desc = d; names = out; turn.clear();
    for (const k of new Set(Object.values(names).flat())) {
      const u8 = pack.get(k);
      const ab = u8.buffer.slice(u8.byteOffset, u8.byteOffset + u8.byteLength);   // своя копия: движок её заберёт
      wavs.set(k, parseWav(ab));
      audio.load(k, ab); loaded.add(k);
    }
    // разброс высоты и уровни вложенности — заранее: вариант, которого ещё нет, первый раз промолчал бы
    for (const [event, spec] of Object.entries(desc.sounds)) {
      if (spec.phrases || !spec.pitch?.bag) continue;
      for (const k of names[event]) for (const semis of new Set(spec.pitch.bag)) keyAt(k, semis);
    }
    for (const e of NESTED_EVENTS) {
      if (desc.sounds[e]?.phrases) continue;
      for (let lv = 1; lv < PREWARM_LEVELS; lv++) for (const k of names[e] || []) keyAt(k, SEMITONES_PER_LEVEL * lv);
    }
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
  // событие → ключ файла (вариант по кругу); нет в теме — null (молчит)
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
  // При смене слота ноды голос сохраняется по id. Разные особи одного вида различаются регистром.
  function pickPhrase(id, spec, semis) {
    const { perVoice, intervalsMs, register, minGain } = spec;
    const seed = seedOf(id), voice = seed % intervalsMs.length;
    const last = phrases.get(id)?.variant;
    // Равномерно из всех, кроме прошлого, без повторных бросков.
    const skip = last !== undefined && perVoice > 1;
    let variant = Math.floor(Math.random() * (skip ? perVoice - 1 : perVoice));
    if (skip && variant >= last) variant++;
    const rate = 2 ** (semis / 12) * (1 + register * (2 * hash01(seed) - 1));
    const gain = minGain + Math.random() * (1 - minGain);
    const [min, max] = intervalsMs[voice];
    // Чаще вблизи своего обычного темпа, изредка — короткая или длинная пауза.
    const interval = min + (max - min) * (Math.random() + Math.random()) / 2;
    return { variant, index: voice * perVoice + variant, rate, db: 20 * Math.log10(gain), interval };
  }
  function play(id, name, semis = 0, now = 0) {
    const spec = desc && desc.sounds[name];
    const body = engine.bodyOfActivity(id);
    lastPlayed = null;
    if (!spec || body < 0) return false;
    const pitch = spec.pitch, jitter = pitch?.jitter || 0;
    const shift = pitch && pitch.bag && pitch.bag.length ? pitch.bag[Math.floor(Math.random() * pitch.bag.length)] : 0;
    const phrase = spec.phrases && pickPhrase(id, spec.phrases, semis + shift);
    const key = phrase ? names[name][phrase.index] : keyAt(fileOf(name), semis + shift);
    if (!key) return false;
    const volumeDb = (spec.db || 0) + (phrase?.db || 0);
    lastPlayed = audio.play({ sound: key, kind: kindOf(name, spec), volumeDb, place: { body },
      pitch: { rate: phrase?.rate ?? 1, jitter } });
    if (phrase && lastPlayed != null) {
      // Даже при самом медленном проигрывании не накладываем фразу на собственный хвост.
      // Это порог для следующей допечатки, никакой звук на будущее не запланирован.
      const wav = wavs.get(key);
      const duration = 1000 * wav.pcm.length / (wav.ch * wav.sr * phrase.rate * (1 - jitter));
      phrases.set(id, { variant: phrase.variant, nextAt: now + Math.max(phrase.interval, duration) });
    }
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
      if (play(p.id, p.name, p.semis)) { birthAt.set(p.id, now); pending.splice(i, 1); }
      else if (now > p.until) pending.splice(i, 1);
    }
    if (pending.length) raf = requestAnimationFrame(flush);
  }

  const offMirror = mirror.watch((ch) => {
    // Удаление видно и в неактивной вкладке. Старая лента не должна задавать паузу в новом мире.
    if (ch.resets || ch.world) {
      typed.clear(); phrases.clear(); lastTick.clear(); lastKind.clear();
    }
    for (const g of ch.gone) {
      typed.delete(g.id); phrases.delete(g.id); lastTick.delete(g.id); lastKind.delete(g.id);
      fading.delete(g.slot); born.delete(g.id); birthAt.delete(g.id);
    }
    if (!active() || !desc) return;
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
      play(A.id[a], `${f}_death`);
    }
    for (const a of ch.attr) {
      if (!(A.flags[a] & AF.FADING) || fading.has(a)) continue;
      fading.add(a);
      const f = fam(a); if (f) play(A.id[a], `${f}_gone`);
    }
  });
  // Печать в ленту — в такт тому, что видно (владелец 03.11: «звуки печати и сама печать живут своей жизнью», «агента
  // передо мной не слышно»). Источник — модели лент (feed-model.js): они допечатывают пришедший текст плавно, кадр за
  // кадром, и сообщают, сколько допечатали на экране. Лента есть только у нод, которые показывают содержимое, — значит,
  // звучит то, что человек видит. События одного такта копятся и разбираются разом: первыми — самые заметные.
  let typedArmed = false;
  const offTyping = feeds && feeds.onTyping ? feeds.onTyping((id, answer, think) => {
    if (!active() || !desc) return;
    const e = typed.get(id) || { answer: 0, think: 0 };
    e.answer += answer; e.think += think; typed.set(id, e);
    if (!typedArmed) { typedArmed = true; queueMicrotask(typingTick); }
  }) : null;
  function typingTick() {
    typedArmed = false;
    if (!active() || !desc) { typed.clear(); return; }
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
      if (kind === 'answer' && now < (phrases.get(id)?.nextAt ?? 0)) continue;
      const body = engine.bodyOfActivity(id);
      if (body < 0) continue;
      cands.push({ a, f, id, typing: kind, seen: seenArea(body) });
    }
    typed.clear();
    cands.sort((x, y) => y.seen - x.seen);
    // Токены агентов — по теме: каждый своим голосом либо один голос на всю систему (созвучие чистых пиков даёт
    // биения — «скрежет», разбор записи Prey 03.11) не чаще gapMs. Тики тулов — каждый тул своим, не чаще gapMs темы.
    const tokens = desc.tokens || { voices: 'many' };
    const toolGap = (desc.toolTicks && desc.toolTicks.gapMs) || 0;
    let ticks = 0, agentDone = false;
    for (const c of cands) {
      if (ticks >= TICKS_PER_BATCH) break;
      const level = SEMITONES_PER_LEVEL * depthOf(c.a);
      if (c.f === 'agent') {
        const name = c.typing === 'think' && names.agent_thinking && names.agent_thinking.length ? 'agent_thinking' : 'agent_token';
        const policy = c.typing === 'think' ? desc.thinking || tokens : tokens;
        const one = policy.voices === 'one';
        if (one && (agentDone || now - tokenAt < (policy.gapMs || 0))) continue;
        play(c.id, name, level, now);
        if (lastPlayed == null) continue;                 // не слышно (за краем) — следующий
        if (one) {
          if (policy.cutPrevious && tokenCh != null && tokenCh !== lastPlayed) audio.stop(tokenCh, { fadeMs: CUT_FADE_MS });
          tokenCh = lastPlayed; tokenAt = now; agentDone = true;
        }
        lastTick.set(c.id, now); ticks++;
        continue;
      }
      if (toolGap && now - (lastTick.get(c.id) || 0) < toolGap) continue;
      play(c.id, 'tool_tick', level);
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
    const f = fam(a); if (f) play(id, `${f}_unfold`);
  };

  // --- громкость и включение: ручка в полосе (app/sound-control.js) ---
  // −60 на ручке — выключено; иначе общая громкость движка (−80…−15 дБ). Первое включение — из жеста человека
  // (ползунок) или по первому нажатию на странице, если громкость уже стояла (браузер не даст звук без жеста).
  function apply() {
    const want = !SoundLevel.off();
    if (want && !on) {
      on = true;
      audio.enable(true);                 // громкость видов — по теме, при её загрузке
      if (loadedFor !== SoundSet.get() + '|' + Theme.get()) reload();
    } else if (!want && on) { on = false; typed.clear(); phrases.clear(); audio.enable(false); }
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
      typed.clear(); phrases.clear();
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
