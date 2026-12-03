// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИБОР «ПОТОК» — источник кадров и сводка контура 1: кадры, байты, скорость применения, модель, передача в главный
   поток. Источник: «бекенд» — настоящий поток модуля gui (по умолчанию: страницу отдаёт сервер gui), сценарии —
   макет потока (выдуманный мир со стихами; провайдер demo.lyrics) — для разработки без системы, по умолчанию выключен.
   Страница открыта не сервером gui (нет токена — стенд) — кнопка «бекенд» серая, работает только макет.
   Кнопки — Button библиотеки. */

import { Button } from '../../../vendor/controls/l4/button.js';
import { Bus } from '../../core/bus.js';
import { instrumentView, el, kb, ms } from './instrument.js';
import { GRAPH_STORY, GRAPH_STORY_ON } from '../graph/graph-commands.js';

const TEMPOS = [['calm', 'спокойно'], ['busy', 'неспокойно']];
const AGENT_COUNTS = [1000, 2000, 5000, 10000];
const SCENARIOS = [
  ['empty', 'пусто'],
  ...TEMPOS.map(([key, label]) => [key, `${label} ~100`]),
  ...AGENT_COUNTS.flatMap((count) => TEMPOS.map(([key, label]) => [key, `${label} ${count}`, count])),
  ['storm', 'буря'], ['chain', 'цепочка ×20'], ['longfeeds', 'длинные ленты'], ['stress30k', '30 тыс.'],
];
const STREAMING = [['changed', 'склейка (CHANGED)'], ['appended', 'чанки (APPENDED)']];

const ENGINE_DEBUG_KEY = 'intergentum.engineDebug';   // тот же ключ читает vendor/engine/engine/debug-flag.js

export const STREAM_TITLE = 'Поток';   // прибор для разработки — не переводится

export const createStreamView = instrumentView({
  name: 'inst-stream', period: 500,
  mount(host, ctx, api) {
    const mirror = ctx.mirror;
    const s = { mirror, buttons: [], prev: null };
    const root = el('div', 'inst');
    const row1 = el('div', 'inst-row');
    const row2 = el('div', 'inst-row');
    const add = (row, label, onClick, variant) => {
      const b = Button.lease();
      b.mount(row, { label, onClick, variant });
      s.buttons.push(b);
      return b;
    };
    row1.appendChild(el('span', 'inst-label', 'источник'));
    s.backendBtn = add(row1, 'бекенд', () => { if (mirror.backendSource) { mirror.start({ ...mirror.backendSource }); api.invalidate(); } });
    if (!mirror.backendSource) s.backendBtn.update({ disabled: true, title: 'страницу открыл не сервер gui: нет токена — бекенда нет' });
    row1.appendChild(el('span', 'inst-label', 'макет'));
    // сценарий макета: с бекенда — на макет с настройками по умолчанию; на макете — тот же макет с другим сценарием
    const toMock = (patch) => (mirror.sourceCfg && mirror.sourceCfg.kind === 'mock'
      ? restart(patch) : (mirror.start({ ...mirror.mockSource, ...patch }), api.invalidate()));
    s.scen = SCENARIOS.map(([key, label, initialAgents = null]) =>
      [key, initialAgents, add(row1, label, () => toMock({ scenario: key, initialAgents }))]);
    row2.appendChild(el('span', 'inst-label', 'стриминг'));
    s.strm = STREAMING.map(([key, label]) => [key, add(row2, label, () => toMock({ streaming: key }))]);
    row2.appendChild(el('span', 'inst-gap'));
    s.pauseBtn = add(row2, 'пауза', () => { mirror.pause(!mirror.paused); api.invalidate(); });
    add(row2, 'I-кадр', () => mirror.resync(), 'ghost');
    // перезапуск «ядра» макета: новый мир с теми же настройками; язык ядра берётся из его настройки (команда change_language)
    add(row2, 'перезапуск ядра', () => restart({}), 'ghost');
    // открытый во вкладке файл «поменял агент» — проверка редактора
    add(row2, 'файл: правка снаружи', () => {
      const a = ctx.panel && ctx.panel.active;
      if (a && a.kind === 'file') mirror.mockDebug('fs_touch', { id: a.id });
    }, 'ghost');
    // вопрос человеку от случайного агента (тул ask_user: вид ноды, мигание, значок у края)
    add(row2, 'спросить человека', () => mirror.mockDebug('ask_user', {}), 'ghost');
    // субтитры режиссёра (отладка, на случай отката «рассказа»): рассказ о системе / только события
    const row3 = el('div', 'inst-row');
    row3.appendChild(el('span', 'inst-label', 'субтитры режиссёра'));
    const storyNow = () => { const v = Bus.get(GRAPH_STORY_ON); return !v || v.id === 'on'; };
    const setStory = (v) => { if (storyNow() !== v) Bus.emit(GRAPH_STORY, null, 'command'); api.invalidate(); };
    s.storyNow = storyNow;
    s.story = [[true, add(row3, 'рассказ', () => setStory(true))], [false, add(row3, 'события', () => setStory(false))]];
    // набор отладки движка (vendor/engine/engine/debug-flag.js): по умолчанию включён, действует после перезагрузки
    const row4 = el('div', 'inst-row');
    row4.appendChild(el('span', 'inst-label', 'отладка движка'));
    const debugSaved = () => { try { return localStorage.getItem(ENGINE_DEBUG_KEY) !== 'off'; } catch (e) { return true; } };
    const setDebug = (on) => {
      try { if (on) localStorage.removeItem(ENGINE_DEBUG_KEY); else localStorage.setItem(ENGINE_DEBUG_KEY, 'off'); } catch (e) { /* без хранилища — всегда вкл */ }
      api.invalidate();
    };
    s.debugSaved = debugSaved;
    s.debug = [[true, add(row4, 'вкл', () => setDebug(true))], [false, add(row4, 'выкл', () => setDebug(false))]];
    s.debugNote = el('span', 'inst-label', '');
    row4.appendChild(s.debugNote);
    s.text = el('pre', 'inst-text');
    root.append(row1, row2, row3, row4, s.text);
    host.appendChild(root);
    // Источник запускает приложение (main.js); прибор только перезапускает с другими настройками.
    function restart(patch) { mirror.start({ ...mirror.sourceCfg, ...patch }); api.invalidate(); }
    return s;
  },
  render(now, s) {
    const cfg = s.mirror.sourceCfg || {};
    const mock = cfg.kind === 'mock';
    s.backendBtn.update({ variant: mock ? 'ghost' : 'primary' });
    for (const [k, count, b] of s.scen) {
      b.update({ variant: mock && k === cfg.scenario && count === (cfg.initialAgents ?? null) ? 'primary' : 'ghost' });
    }
    for (const [k, b] of s.strm) b.update({ variant: mock && k === cfg.streaming ? 'primary' : 'ghost' });
    s.pauseBtn.update({ label: s.mirror.paused ? 'пуск' : 'пауза' });
    const story = s.storyNow();
    for (const [v, b] of s.story) b.update({ variant: v === story ? 'primary' : 'ghost' });
    const debug = s.debugSaved(), debugNow = !!(window.Intergentum.graph && window.Intergentum.graph.debugTools);
    for (const [v, b] of s.debug) b.update({ variant: v === debug ? 'primary' : 'ghost' });
    s.debugNote.textContent = debug === debugNow ? '' : 'применится после перезагрузки';
    const m = s.mirror, st = m.stats;
    if (!st) { s.text.textContent = `связь: ${m.link.mode} — жду первую пачку…`; return; }
    const prev = s.prev, dt = prev ? (now - prev.now) / 1000 : 0;
    const rate = (k) => (prev && dt > 0 ? ((st[k] - prev[k]) / dt) : 0);
    const w = st.world, src = st.source || {};
    s.text.textContent = [
      `связь: ${m.link.mode === 'worker' ? 'воркер' : m.link.mode === 'inline' ? 'в главном потоке (' + m.link.reason + ')' : m.link.mode}`
        + (src.kind === 'backend'
          ? `   источник: бекенд, ${src.connected ? 'на связи' : 'нет связи'}, позиция ${src.position ?? '—'}, снимков ${src.snapshots}`
            + `, пульсов ${src.pulses}, переподключений ${src.reconnects}${src.lastError ? ', последняя ошибка: ' + src.lastError : ''}`
          : `   источник: макет, ${src.scenario}/${src.streaming}${src.initialAgents == null ? '' : `, ${src.initialAgents} агентов на старте`}`
            + `, активностей у «ядра» ${src.activities ?? '—'}`
            + `   язык ядра ${src.language ?? '—'}, после перезапуска ${src.languageNext ?? '—'}`),
      `кадры: ${st.frames} (I ${st.iFrames}, P ${st.pFrames}, пустых ${st.degenerate})   ~${rate('frames').toFixed(1)}/с`
        + `   ${kb(st.bytes)}, ~${kb(Math.round(rate('bytes')))}/с   последний: ${st.lastKind} №${st.lastNumber ?? '—'}`,
      `применение P: среднее ${ms(st.applyAvg)}, макс ${ms(st.applyMax)}   разрывов ${st.gaps}, ошибок ${st.errors}, аномалий ${st.anomalies}`,
      `модель: активностей ${w.acts} (узелков ${w.ghosts}, тает ${w.fading}, растворено ${st.ghostsDissolved}), сообщений ${w.msgs}, чанков ${w.chunks}, тел ${w.bodies}`,
      `        текст ${kb(w.arena)} (мусор ${kb(w.arenaGarbage)}), ждут адресата ${w.waiting}, глобальных ${w.globals}, модули: ${w.modules.join(', ') || '—'}`
        + `   политика тел: ${w.frame ? w.frame.policy : '—'}`,
      w.files ? `файлы: в дереве снапшота ${w.files.entries}, ${kb(w.files.used)} из ${kb(w.files.budget)}, раскрытых папок ${w.files.watched}` : '',
      `зеркало: пачек ${m.packsApplied}, ~${rate('packs').toFixed(1)}/с, последняя накатилась за ${ms(m.lastApplyMs)}, активностей ${m.liveCount}`,
    ].join('\n');
    s.prev = { now, frames: st.frames, bytes: st.bytes, packs: st.packs };
  },
  unmount(s) { for (const b of s.buttons) Button.release(b); },
});
