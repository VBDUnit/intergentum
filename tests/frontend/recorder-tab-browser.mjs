// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// UI-контракт вкладки с управляемыми ответами RPC; реальные контролы, без ядра.
import { mount } from '../../modules/recorder/.gui/custom_tabs/timeline/view.js';
import { Button } from '../../modules/gui/frontend/vendor/controls/l4/button.js';
import { Slider } from '../../modules/gui/frontend/vendor/controls/l4/slider.js';
import { Toggle } from '../../modules/gui/frontend/vendor/controls/l4/toggle.js';
import { Select } from '../../modules/gui/frontend/vendor/controls/l4/select.js';
import { TextField } from '../../modules/gui/frontend/vendor/controls/l4/textfield.js';
import { TextArea } from '../../modules/gui/frontend/vendor/controls/l4/textarea.js';
import { createSandboxView, BASE_STYLES } from '../../modules/gui/frontend/src/core/sandbox-view.js';

function pointerAt(host, { type, fraction }) {
  const slider = host.querySelector('.ctrl-slider');
  const bounds = slider.querySelector('.ctrl-slider__groove').getBoundingClientRect();
  slider.dispatchEvent(new PointerEvent(type, { pointerId: 1, pointerType: 'mouse', isPrimary: true, button: 0, clientX: bounds.left + bounds.width * fraction }));
}

function clickRecorderControl(host, action) {
  const selector = {
    remove: '.rt__delete[data-recording="clip_5"]', cancel: 'dialog button:first-of-type',
    confirm: 'dialog button:last-of-type', play: '[aria-label="Воспроизвести в реальном времени"]',
    stop: '[aria-label="Остановить на этом кадре"]',
  }[action];
  host.querySelector(selector).click();
}

export async function testRecorderTab(check, sandbox = false) {
  const host = document.createElement('div'); document.body.append(host);
  const events = new Map(), calls = [];
  let state = { phase: 'idle', intent: 0, shown: null, session: 'session-1' }, answer, frame, probeAnswer, loadError;
  const counts = [1, 2, 5, 11, 21, 44];
  let instantPhase = null, downloaded, downloads = 0;
  let signal = 0, autoAnswer, tickAnswer;
  const wait = async (fn) => {
    for (let n = 0; n < 400; n++) {
      if (loadError) throw new Error(loadError);
      if (fn()) return;
      await new Promise((r) => setTimeout(r, 25));
    }
    throw new Error('recorder tab timeout');
  };
  const emit = (next) => {
    state = { ...state, ...next };
    if (frame) frame.set('worldViewState', state, { event: 'world_view', payload: state });
    else for (const f of events.get('world_view') || []) f(state);
  };
  const api = {
    controls: { Button, Slider, Toggle, Select, TextField, TextArea }, lang: 'ru',
    module: { i: { model: { watching: { 'g/s': { recording: 'clip', at: 0 } }, recordings: { version: 1 } } }, p: [] },
    get worldViewState() { return state; },
    worldView: { begin() { emit({ phase: 'loading', intent: state.intent + 1 }); return state.intent; } },
    graph: { holdAnimation() {} },
    on(name, fn) { let set = events.get(name); if (!set) events.set(name, (set = new Set())); set.add(fn); return () => set.delete(fn); },
    pick: (value) => typeof value === 'string' ? value : value.ru,
    el(tag, cls, parent) { const node = document.createElement(tag); if (cls) node.className = cls; if (parent) parent.append(node); return node; },
    setState() {},
    async call(op, args, options) {
      calls.push({ op, args, options });
      if (op === 'whoami') return { status: 'done', value: { window: 'g/s' } };
      if (op === 'recordings') return { status: 'done', value: { total: counts.length,
        items: counts.map((frames) => ({ id: 'clip_' + frames, frames })) } };
      if (op === 'play_start') return new Promise(resolve => { autoAnswer = resolve; });
      if (op === 'play_tick') return new Promise(resolve => { tickAnswer = resolve; });
      if (op === 'play_seek') return new Promise((resolve) => { answer = resolve; });
      if (op === 'instant_start') { instantPhase = 'preparing'; return { status: 'done', value: { ref: 'instant:1' } }; }
      if (op === 'instant_current') return { status: 'done', value: instantPhase && { phase: instantPhase, ref: 'instant:1' } };
      return { status: 'done', value: null };
    },
    async download(op, args) { downloads++; instantPhase = 'issued'; downloaded = { op, args }; return { status: 'done' }; },
  };
  let mounted;
  if (sandbox) {
    const source = await (await fetch('/modules/recorder/.gui/custom_tabs/timeline/view.js')).text();
    const src = source.replace('export function mount(host, api)', 'function originalMount(host, api)') + `
${pointerAt.toString()}
${clickRecorderControl.toString()}
export function mount(host, api) {
  const mounted = originalMount(host, api);
  const button = () => [...host.querySelectorAll('button')].find(b => b.textContent.includes('Вернуться сюда'));
  const instantaneous = () => host.querySelector('.rt__instant button');
  api.on('test_probe', () => { const b = button(), snap = instantaneous(); api.test.report(b ? {disabled:b.disabled,busy:b.hasAttribute('data-busy'),text:host.textContent,instantDisabled:snap.disabled,instantBusy:snap.hasAttribute('data-busy')} : null); });
  api.on('test_click', () => button().click());
  api.on('test_control', value => clickRecorderControl(host, value));
  api.on('test_instant', () => instantaneous().click());
  api.on('test_pointer', (value) => pointerAt(host, value));
  return mounted;
}`;
    frame = createSandboxView({ host, src, title: 'recorder test',
      controls: [['Button', 'button'], ['Slider', 'slider'], ['Toggle', 'toggle'], ['Select', 'select'], ['TextField', 'textfield'], ['TextArea', 'textarea']],
      styles: [...BASE_STYLES, 'vendor/controls/l4/button.css'],
      fields: { module: api.module, lang: 'ru', theme: 'dark', lod: 2, worldViewState: state, state: null, opened: null },
      events: ['world_view', 'state', 'lang', 'theme', 'open', 'test_probe', 'test_click', 'test_control', 'test_instant', 'test_pointer'],
      rpc: { call: api.call, download: api.download, 'worldView.begin': () => api.worldView.begin(), 'graph.holdAnimation': () => null,
        'test.report': (value) => { if (probeAnswer) probeAnswer(value); return null; } },
      onState() {}, onError(error) { loadError = String(error); } });
    mounted = frame;
  } else mounted = mount(host, api);
  await wait(() => !!answer);
  check(!!answer, 'вкладка запросила кадр');
  const viewReply = (position) => ({ status: 'done', value: { world_view: { source: 'clip', position: { at: position, epoch: 1 } },
    frame: { position, count: 4, time: '20261117_120000_000' } } });
  answer(viewReply(0));
  const button = () => [...host.querySelectorAll('button')].find((b) => b.textContent.includes('Вернуться сюда'));
  const instantaneous = () => host.querySelector('.rt__instant button');
  if (!sandbox) {
    const snap = instantaneous();
    const record = [...host.querySelectorAll('button')].find((b) => b.textContent.trim() === '⭕ Запись');
    check(snap.getBoundingClientRect().bottom < record.getBoundingClientRect().top, 'снимок выше записи, с отступом');
    check(snap.dataset.variant === record.dataset.variant && record.dataset.variant === 'primary', 'у кнопок общий цвет темы');
    check(snap.querySelector('.ctrl-btn__icon').style.maskImage.includes('data:image/svg+xml,'), 'кнопка снимка с иконкой');
  }
  async function probe() {
    if (!frame) {
      const b = button(), snap = instantaneous();
      return b ? { disabled: b.disabled, busy: b.hasAttribute('data-busy'), text: host.textContent,
        instantDisabled: snap.disabled, instantBusy: snap.hasAttribute('data-busy') } : null;
    }
    let value, received = false;
    probeAnswer = (v) => { value = v; received = true; };
    frame.set('testSignal', ++signal, { event: 'test_probe' });
    await wait(() => received);
    probeAnswer = null;
    return value;
  }
  // RPC ответа и обновление кнопки — отдельные сообщения sandbox; дождаться применения ответа.
  let view;
  for (let n = 0; n < 100; n++) { view = await probe(); if (view) break; await new Promise((r) => setTimeout(r, 25)); }
  check(view && view.disabled && view.busy, 'ответ RPC не включает возврат; крутилка показана');
  const shown = { module: 'recorder', source: 'clip', position: { at: 0, epoch: 1 }, intent: state.intent, revision: 100 };
  emit({ phase: 'published', shown, hasInterface: true });
  view = await probe(); check(view.disabled && view.busy && view.instantDisabled, 'до подтверждения кадра возврат и снимок закрыты');
  emit({ phase: 'ready' });
  view = await probe(); check(!view.disabled && !view.busy, 'готовая ревизия включает возврат');
  if (frame) frame.set('testSignal', ++signal, { event: 'test_click' }); else button().click();
  await wait(() => calls.at(-1).op === 'play_return_here');
  check(calls.at(-1).op === 'play_return_here' && calls.at(-1).options.shown.revision === 100, 'возврат передаёт доказательство показанной ревизии');
  if (frame) frame.set('testSignal', ++signal, { event: 'test_instant' }); else instantaneous().click();
  await wait(() => instantPhase === 'preparing' && calls.at(-1)?.op === 'instant_current');
  const request = calls.find((c) => c.op === 'instant_start');
  check(request.options.shown.revision === 100, 'мгновенный снимок фиксирует подтверждённую ревизию');
  view = await probe(); check(view.instantBusy && view.instantDisabled, 'при подготовке ZIP виден индикатор');
  instantPhase = 'ready';
  await wait(() => !!downloaded);
  check(downloaded.op === 'instant_download' && downloaded.args.ref === 'instant:1', 'скачивание начинается автоматически');

  const seekCalls = () => calls.filter((c) => c.op === 'play_seek');
  const pointer = (type, fraction) => {
    const value = { type, fraction };
    if (frame) frame.set('testSignal', ++signal, { event: 'test_pointer', payload: value });
    else pointerAt(host, value);
  };
  const before = seekCalls().length;
  pointer('pointerdown', 1 / 3);
  await wait(() => seekCalls().length === before + 1);
  const lateAnswer = answer, firstIntent = state.intent;
  for (let i = 0; i < 24; i++) pointer('pointermove', i % 2 ? 2 / 3 : 0);
  pointer('pointermove', 1);
  pointer('pointerup', 1);
  view = await probe();
  check(view.text.includes('кадр 4 из 4') && view.disabled, 'на отпускании видна последняя цель, возврат закрыт');
  check(seekCalls().length === before + 1, 'пока ответ задержан, движения накопились в одну цель');
  lateAnswer(viewReply(1));
  await wait(() => seekCalls().length === before + 2);
  check(seekCalls().at(-1).args.position === 3 && state.intent > firstIntent, 'послан последний кадр');
  view = await probe();
  check(view.text.includes('кадр 4 из 4'), 'запоздалый ответ не откатывает цель');
  answer(viewReply(3));
  emit({ phase: 'published', shown: { ...shown, revision: 101, intent: state.intent, position: { at: 3, epoch: 1 } },
    hasInterface: false });
  emit({ phase: 'ready' });
  for (let n = 0; n < 100; n++) {
    view = await probe();
    if (!view.busy) break;
    await new Promise((r) => setTimeout(r, 25));
  }
  check(view.text.includes('кадр 4 из 4') && view.text.includes('⚠') && view.disabled,
    'подтверждена последняя цель, возврат в кадр без интерфейса выключен');
  check(seekCalls().length === before + 2, 'отпускание не отправляет повторный переход');

  const clickControl = action => {
    if (frame) frame.set('testSignal', ++signal, { event: 'test_control', payload: action });
    else clickRecorderControl(host, action);
  };
  clickControl('remove');
  view = await probe();
  check(view.text.includes('Удалить запись clip_5?'), 'подтверждение называет точную запись');
  clickControl('cancel');
  await probe();
  check(!calls.some(c => c.op === 'recording_delete'), 'отмена не посылает команду');
  clickControl('remove'); clickControl('confirm'); clickControl('confirm');
  await wait(() => calls.some(c => c.op === 'recording_delete'));
  const deletions = calls.filter(c => c.op === 'recording_delete');
  check(deletions.length === 1 && deletions[0].args.recording === 'clip_5', 'подтверждение удаляет только выбранную запись');
  clickControl('play');
  await wait(() => !!autoAnswer);
  autoAnswer({ status: 'done', value: { ...viewReply(0).value, run: 'running' } });
  await probe();
  check(!tickAnswer, 'следующий кадр ждёт подтверждения первого');
  emit({ phase: 'published', shown: { ...shown, revision: 102, intent: state.intent }, hasInterface: true });
  emit({ phase: 'ready' });
  await wait(() => !!tickAnswer);
  check(calls.at(-1).options.shown.revision === 102 && calls.at(-1).args.run === 'running',
    'автопереход использует подтверждение показанного кадра');
  clickControl('stop');
  await wait(() => seekCalls().length === before + 3);
  check(seekCalls().at(-1).args.position === 0, 'стоп остаётся на видимом кадре');
  tickAnswer({ status: 'done', value: { ...viewReply(3).value, run: 'running' } });
  answer(viewReply(0));
  view = await probe();
  check(calls.filter(c => c.op === 'play_tick').length === 1, 'запоздалый кадр после остановки не ставит таймер');
  api.worldView.begin();
  view = await probe(); check(view.disabled && view.busy, 'новое намерение немедленно блокирует возврат');
  emit({ phase: 'error', error: 'controlled failure' });
  view = await probe(); check(view.disabled && !view.busy, 'ошибка снимает крутилку, но не разрешает возврат');
  check(view.text.includes('controlled failure'), 'причина ошибки показана во вкладке');
  for (const text of ['1 кадр', '2 кадра', '5 кадров', '11 кадров', '21 кадр', '44 кадра']) {
    check(view.text.includes('· ' + text + '⤓'), 'склонение количества кадров: ' + text);
  }
  if (!sandbox) {
    mounted.destroy();
    instantPhase = 'preparing';
    mounted = mount(host, api);
    await wait(() => instantaneous()?.textContent.includes('Готовится'));
    instantPhase = 'ready';
    await wait(() => instantaneous()?.textContent.includes('Скачать готовый'));
    check(downloads === 1 && !instantaneous().disabled, 'готовый архив после открытия ожидает нажатия');
    instantaneous().click();
    await wait(() => downloads === 2);
    mounted.destroy();
    mounted = mount(host, api);
    await wait(() => instantaneous()?.textContent.includes('Ссылка на скачивание выдана'));
    check(instantaneous().disabled, 'выданный файл повторно не запрашивается');
    instantPhase = null;
    await wait(() => instantaneous()?.textContent.includes('Скачать мгновенный') && !instantaneous().hasAttribute('data-busy'));
    check(downloads === 2 && calls.filter(c => c.op === 'instant_start').length === 1,
      'повторное открытие и скачивание используют исходное задание');
  }
  mounted.destroy(); host.remove();
}

export async function testRecordingCatalog(check) {
  const host = document.createElement('div');
  document.body.append(host);
  const listeners = new Map(), pending = [];
  let active = 0, peak = 0;
  const api = {
    controls: { Button, Slider, Toggle, Select, TextField, TextArea }, lang: 'ru',
    module: { i: { model: { recordings: { version: 1 } } }, p: [] },
    worldViewState: { session: 'catalog', phase: 'idle', intent: 0 }, worldView: {},
    on(name, fn) { listeners.set(name, fn); return () => listeners.delete(name); },
    pick: value => value.ru,
    el(tag, cls, parent) { const n = document.createElement(tag); if (cls) n.className = cls; parent.append(n); return n; },
    async call(op, args) {
      if (op !== 'recordings') return { status: 'done', value: null };
      peak = Math.max(peak, ++active);
      try { return await new Promise(resolve => pending.push({ ...args, resolve })); }
      finally { active--; }
    },
  };
  const mounted = mount(host, api);
  const status = host.querySelector('[role=status]'), box = host.querySelector('[aria-busy]');
  const flush = () => new Promise(resolve => setTimeout(resolve, 0));
  const timeout = { status: 'error', reason: 'timeout' };
  const answer = async (version = 2) => {
    const { from, count, resolve } = pending.shift();
    const items = Array.from({ length: Math.min(count, 235 - from) }, (_, n) => ({ id: 'clip_' + (from + n), frames: 1 }));
    resolve({ status: 'done', value: { version, total: 235, items, scan: { phase: 'ready' } } });
    await flush();
  };
  try {
    check(!status.hidden && box.getAttribute('aria-busy') === 'true' && !box.textContent, 'первая страница ожидается');
    listeners.get('state')({ i: { model: { recordings: { version: 2 } } }, p: [] });
    pending.shift().resolve(timeout);
    await flush();
    check(!status.textContent.includes('timeout') && pending.length === 1, 'обогнанная ошибка отброшена');
    await answer();
    const visible = box.querySelectorAll('.rt__item').length;
    check(visible > 0 && visible < 235 && pending.length === 1, 'первая порция готова до следующего ответа');
    box.scrollTop = 42;
    box.querySelector('.rt__delete').click();
    pending.shift().resolve(timeout);
    await flush();
    check(box.querySelectorAll('.rt__item').length === visible && status.textContent.includes('timeout'), 'сбой оставляет строки');
    status.querySelector('button').click();
    check(pending[0].from === visible, 'повтор продолжает с неудачной страницы');
    while (pending.length) await answer();
    check(peak === 1 && box.querySelectorAll('.rt__item').length === 235, 'каталог дочитан одним запросом за раз');
    check(status.hidden && !status.textContent.includes('timeout') && box.scrollTop === 42, 'ошибка снята, прокрутка сохранена');
    check(host.querySelector('dialog').open && host.querySelector('dialog').textContent.includes('clip_0'), 'цель удаления сохранена');
  } finally { mounted.destroy(); host.remove(); }
}
