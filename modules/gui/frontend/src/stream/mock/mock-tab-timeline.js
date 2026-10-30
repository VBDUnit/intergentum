// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Код вкладки модуля-образца «перемотка» для стенда (mock-custom-tabs.js) — так пишет свою вкладку модуль
   (`.gui/custom_tabs/<имя>/view.js`).

   Модель складывается из кадров состояния модуля: I — { v, model }, P — { v, set }; api.module — { i, p } с последнего
   I, событие 'state' — на каждый новый кадр. Действия — api.call(op, args); ответ ждать не нужно: новое приедет кадром.
   Ползунок двигается здесь сам, модулю уходит seek при отпускании (onChange), а не на каждое движение.
   «Смотреть этот момент» — окно показывает мир «модуля» (ответ с ключом world_view), ползунок двигает момент;
   «Живой мир» — назад.
   «Модуль» открыл вкладку щелчком по своей записи в дереве файлов — api.opened / событие 'open': { recording, play }. */

const TEXTS = {
  pause: { ru: 'Пауза', en: 'Pause' },
  resume: { ru: 'Пуск', en: 'Run' },
  add: { ru: 'Точка останова здесь', en: 'Breakpoint here' },
  breakpoints: { ru: 'Точки останова', en: 'Breakpoints' },
  none: { ru: 'нет', en: 'none' },
  paused: { ru: 'на паузе', en: 'paused' },
  running: { ru: 'идёт', en: 'running' },
  failed: { ru: 'Не вышло: ', en: 'Failed: ' },
  watch: { ru: 'Смотреть этот момент', en: 'Watch this moment' },
  live: { ru: 'Живой мир', en: 'Live world' },
  chosen: { ru: 'Выбрана запись: ', en: 'Recording chosen: ' },
  playing: { ru: ' — воспроизведение', en: ' — playing' },
};

const STYLE = `
.tl { box-sizing: border-box; padding: 14px; display: flex; flex-direction: column; gap: 12px; font-size: 14px; color: var(--ink); }
.tl__row { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.tl__pos { font-variant-numeric: tabular-nums; color: var(--ink-mut); }
.tl__slider { flex: 1; min-width: 160px; }
.tl__slider > .ctrl-slider { width: 100%; }
.tl__head { color: var(--ink-mut); font-size: 12px; }
.tl__note { color: var(--ink-mut); font-size: 12px; }
`;

// модель из кадров: полное состояние и изменения после него
function fold(frames) {
  const model = Object.assign({}, frames && frames.i ? frames.i.model : null);
  for (const p of frames ? frames.p : []) Object.assign(model, p.set);
  return model;
}

export function mount(host, api) {
  const { Button, Slider, Chip } = api.controls;
  const tx = (k) => api.pick(TEXTS[k]);
  api.el('style', null, host).textContent = STYLE;
  const root = api.el('div', 'tl', host);
  const top = api.el('div', 'tl__row', root);
  const line = api.el('div', 'tl__row', root);
  const head = api.el('div', 'tl__head', root);
  const marks = api.el('div', 'tl__row', root);
  const note = api.el('div', 'tl__note', root);
  const chosen = api.el('div', 'tl__head', root);
  let pick = api.opened;              // запись, выбранная щелчком в дереве файлов (данные «открой вкладку»)

  const toggle = Button.lease();
  const add = Button.lease();
  const watch = Button.lease();
  let watching = false;               // окно показывает мир «модуля» (ответ с ключом world_view)
  const state = api.el('span', 'tl__pos', top);
  const sliderBox = api.el('div', 'tl__slider', line);
  const pos = api.el('span', 'tl__pos', line);
  const slider = Slider.lease();
  let model = fold(api.module), chips = [], dragging = false;

  const act = async (op, args) => {
    const r = await api.call(op, args);
    note.textContent = r && r.status === 'done' ? '' : tx('failed') + ((r && (r.text || r.reason)) || '');
    const v = r && r.status === 'done' ? r.value : null;
    if (v && typeof v === 'object' && 'world_view' in v) { watching = !!v.world_view; paint(); }
  };
  toggle.mount(top, { label: '', onClick: () => act(model.paused ? 'resume' : 'pause') });
  top.prepend(toggle.node);
  add.mount(top, { label: '', variant: 'ghost', onClick: () => act('breakpoint_add', { position: model.position }) });
  watch.mount(top, { label: '', variant: 'ghost', onClick: () => act(watching ? 'live' : 'watch', { position: model.position }) });
  slider.mount(sliderBox, { min: 0, max: 120, step: 1, value: 0,
    onInput: (v) => { dragging = true; pos.textContent = `${Math.round(v)} / ${model.length ?? 0}`; },
    onChange: (v) => { dragging = false; act('seek', { position: Math.round(v) }); } });

  function paint() {
    toggle.update({ label: tx(model.paused ? 'resume' : 'pause'), variant: model.paused ? 'primary' : 'ghost' });
    add.update({ label: tx('add') });
    watch.update({ label: tx(watching ? 'live' : 'watch') });
    state.textContent = tx(model.paused ? 'paused' : 'running');
    if (!dragging) {
      slider.update({ max: model.length ?? 0, value: model.position ?? 0 });
      pos.textContent = `${model.position ?? 0} / ${model.length ?? 0}`;
    }
    head.textContent = tx('breakpoints');
    chosen.textContent = pick && pick.recording ? tx('chosen') + pick.recording + (pick.play ? tx('playing') : '') : '';
    for (const c of chips) Chip.release(c);
    chips = [];
    const list = Array.isArray(model.breakpoints) ? model.breakpoints : [];
    if (!list.length) { marks.textContent = tx('none'); return; }
    marks.textContent = '';
    for (const p of list) {
      const c = Chip.lease();
      c.mount(marks, { label: String(p), closable: true, onClick: () => act('seek', { position: p }),
        onClose: () => act('breakpoint_remove', { position: p }) });
      chips.push(c);
    }
  }
  const offState = api.on('state', (ev) => { model = fold(ev); paint(); });
  const offLang = api.on('lang', paint);
  const offOpen = api.on('open', (d) => { pick = d; paint(); });
  paint();
  return {
    destroy() {
      offState(); offLang(); offOpen();
      for (const c of chips) Chip.release(c);
      Button.release(toggle); Button.release(add); Button.release(watch); Slider.release(slider);
    },
  };
}
