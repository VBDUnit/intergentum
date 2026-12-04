// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Вкладка «Перемотка» модуля записи (эскиз архитектора 29.10; навык modules/custom_tabs.md).

   Сверху вниз:
   - «Система работает / приостановлена» (на паузе мигает) и одна кнопка «Приостановить / Продолжить работу»;
   - точки останова: список (сработавшая горит до снятия паузы), вкл/выкл, удалить; форма новой точки;
   - «Запись не идёт / Идёт запись» (мигает), «Скачать мгновенный снимок» и «⭕ Запись» / «🔴 Запись идёт»
     (решение архитектора 30.10). Подписи широких кнопок — слева;
   - готовые записи; «Сейчас отображается: реальное состояние / запись» (запись — мигает). Выбрал запись — окно
     переходит к показу записи и появляются ◁ ползунок ▷ ×, дата-время кадра и номер, «Вернуться сюда» и «Завершить
     воспроизведение». ◁ ▷: щелчок — кадр, удержание — перемотка с ускорением; ползунок — кадры грузятся на ходу,
     анимация графа окна на это время гаснет (настройка модуля; ручка gui api.graph.holdAnimation, если есть).
   - «⚠ в этом кадре нет интерфейса этого окна» — у кадра, где ноды GUI этого окна нет (запись из другого запуска или
     кадр раньше открытия окна): «Вернуться сюда» туда
     нельзя (решение архитектора 30.10: отсеивает фронтенд, модуль перемотку разрешает).

   Модель модуля (общая на все окна) складывается из кадров: I — { v, model }, P — { v, set }. Что смотрит именно это
   окно — ключ модели watching[ключ окна]; ключ окна вкладка спрашивает у модуля (whoami). Окно могли вывести из записи
   и без вкладки (плашка gui «К живому миру», запись удалили) — тогда ключа в watching нет и блок просмотра прячется.
   Цвета — только переменные темы окна; тексты — ru и en. */

const TX = {
  intro: { ru: 'Можно замораживать работу системы, записывать её работу и просматривать записи, а также возвращать её в любое записанное состояние. Условные точки останова могут автоматически замораживать систему при наступлении тех или иных событий.',
    en: 'You can freeze the system, record its work and view the recordings, and also return it to any recorded state. Conditional breakpoints can freeze the system automatically when certain events happen.' },
  running: { ru: 'Система работает', en: 'The system is running' },
  paused: { ru: 'Система приостановлена', en: 'The system is paused' },
  pause: { ru: 'Приостановить работу', en: 'Pause the system' },
  resume: { ru: 'Продолжить работу', en: 'Resume the system' },
  breakpoints: { ru: 'Точки останова', en: 'Breakpoints' },
  noBreakpoints: { ru: 'Точек останова нет', en: 'No breakpoints' },
  add: { ru: 'Добавить', en: 'Add' },
  kind: { ru: 'Условие', en: 'Condition' },
  notRecording: { ru: 'Запись не идёт', en: 'Not recording' },
  recordingNow: { ru: 'Идёт запись', en: 'Recording' },
  record: { ru: 'Запись', en: 'Record' },
  recordOn: { ru: 'Запись идёт', en: 'Recording' },
  instant: { ru: 'Скачать мгновенный снимок', en: 'Download instant snapshot' },
  instantPreparing: { ru: 'Готовится мгновенный снимок', en: 'Preparing snapshot' },
  instantReady: { ru: 'Скачать готовый снимок', en: 'Download prepared snapshot' },
  instantIssued: { ru: 'Ссылка на скачивание выдана', en: 'Download link issued' },
  instantClosing: { ru: 'Завершение задания', en: 'Finishing snapshot job' },
  instantStale: { ru: 'Кадр сменился. Дождитесь его показа и попробуйте ещё раз.', en: 'The frame changed. Wait for it to display and try again.' },
  recordings: { ru: 'Готовые записи', en: 'Recordings' },
  loadingList: { ru: 'Загрузка записей', en: 'Loading recordings' },
  listFailed: { ru: 'Не удалось загрузить записи', en: 'Could not load recordings' },
  retry: { ru: 'Повторить', en: 'Retry' },
  noRecordings: { ru: 'Записей нет', en: 'No recordings' },
  showing: { ru: 'Сейчас отображается:', en: 'Now showing:' },
  live: { ru: 'реальное состояние', en: 'the live state' },
  replay: { ru: 'запись', en: 'a recording' },
  frame: { ru: 'кадр', en: 'frame' },
  of: { ru: 'из', en: 'of' },
  dateTime: { ru: 'Дата и время:', en: 'Date and time:' },
  returnHere: { ru: 'Вернуться сюда', en: 'Return here' },
  stop: { ru: 'Завершить воспроизведение', en: 'Stop playback' },
  noInterface: { ru: 'В этом кадре нет GUI-активности. Кнопка «Вернуться сюда» недоступна.', en: 'This frame has no GUI activity. The “Return here” button is unavailable.' },
  remove: { ru: 'Удалить', en: 'Delete' },
  cancel: { ru: 'Отмена', en: 'Cancel' },
  confirmDelete: { ru: 'Удалить запись', en: 'Delete recording' },
  deleteWarning: { ru: 'Каталог записи будет удалён. Отменить удаление нельзя.', en: 'The recording folder will be deleted permanently.' },
  previous: { ru: 'Предыдущий кадр', en: 'Previous frame' },
  next: { ru: 'Следующий кадр', en: 'Next frame' },
  autoPlay: { ru: 'Воспроизвести в реальном времени', en: 'Play in real time' },
  autoStop: { ru: 'Остановить на этом кадре', en: 'Stop on this frame' },
  liveSystem: { ru: 'Живой мир', en: 'Live world' },
  packHelp: { ru: 'Скачать запись одним архивом .tar.xz: нет архива — сначала упакуется рядом с папкой записи (распаковка — tar -xf или 7-Zip)', en: 'Download the recording as one .tar.xz archive: without an archive it is packed next to the recording folder first (unpack with tar -xf or 7-Zip)' },
  failed: { ru: 'Не вышло: ', en: 'Failed: ' },
  storage: { ru: 'Папка записей недоступна: ', en: 'Recordings folder unavailable: ' },
  who: { ru: 'Кто', en: 'Who' },
  agent: { ru: 'агент', en: 'agent' },
  tool: { ru: 'тул', en: 'tool' },
  what: { ru: 'Что', en: 'What' },
  any: { ru: 'что угодно', en: 'anything' },
  text: { ru: 'текст', en: 'text' },
  tree: { ru: 'дерево утверждений', en: 'assertion tree' },
  caseOn: { ru: 'учитывать регистр', en: 'case-sensitive' },
  listHint: { ru: 'список через запятую; пусто — любой', en: 'comma-separated list; empty — any' },
  actsHint: { ru: 'акты через запятую; пусто — чтение и запись файлов', en: 'acts, comma-separated; empty — file reads and writes' },
  textHint: { ru: 'текст', en: 'text' },
  treeHint: { ru: 'дерево утверждений (TOML) над текстом сообщения', en: 'assertion tree (TOML) over the message text' },
  dateHint: { ru: 'дата ГГГГ-ММ-ДД', en: 'date YYYY-MM-DD' },
  timeHint: { ru: 'время ЧЧ:ММ[:СС]', en: 'time HH:MM[:SS]' },
};

const COUNTS = {
  hits: { ru: { one: 'срабатывание', few: 'срабатывания', other: 'срабатываний' }, en: { one: 'hit', other: 'hits' } },
  frames: { ru: { one: 'кадр', few: 'кадра', other: 'кадров' }, en: { one: 'frame', other: 'frames' } },
};

const KINDS = ['wrote', 'agent_appeared', 'tool_appeared', 'agent_gone', 'tool_gone', 'act_called', 'time_reached'];
const KIND_TITLES = {
  wrote: { ru: 'Написал', en: 'Wrote' },
  agent_appeared: { ru: 'Появился агент', en: 'Agent appeared' },
  tool_appeared: { ru: 'Вызван тул', en: 'Tool called' },
  agent_gone: { ru: 'Исчез агент', en: 'Agent gone' },
  tool_gone: { ru: 'Исчез тул', en: 'Tool gone' },
  act_called: { ru: 'Вызван акт', en: 'Act called' },
  time_reached: { ru: 'Наступило время', en: 'Time reached' },
};

const CAMERA_ICON = 'data:image/svg+xml,' + encodeURIComponent(
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="black" stroke-width="2" stroke-linejoin="round">' +
  '<path d="M3 7h4l2-3h6l2 3h4v13H3z"/><circle cx="12" cy="13.5" r="3.5"/></svg>');

const STYLE = `
.rt { box-sizing: border-box; padding: var(--sp-3, 12px); display: flex; flex-direction: column; gap: var(--sp-3, 12px);
  color: var(--ink); font-family: var(--font-ui, inherit); }
.rt__block { display: flex; flex-direction: column; gap: var(--sp-2, 8px); }
.rt__head { font-size: 1.15em; }
.rt__intro { color: var(--ink-mut); font-size: var(--sz-sm, 0.9em); line-height: 1.4; }
.rt__blink { animation: rt-blink 1s steps(2, start) infinite; }
@keyframes rt-blink { to { visibility: hidden; } }
.rt__wide > * { width: 100%; }
.rt__wide .ctrl-btn, .rt__grow .ctrl-btn { justify-content: flex-start; }
.rt__row { display: flex; align-items: center; gap: var(--sp-2, 8px); flex-wrap: wrap; }
.rt__grow { flex: 1; min-width: 120px; }
.rt__grow > * { width: 100%; }
.rt__box { border: 1px solid var(--line); border-radius: var(--radius-sm, 4px); background: var(--bg-sunk, transparent);
  padding: var(--sp-2, 8px); display: flex; flex-direction: column; gap: var(--sp-1, 4px); max-height: 260px; overflow: auto; }
.rt__item { display: flex; align-items: center; gap: var(--sp-2, 8px); padding: 2px 4px; border-radius: var(--radius-xs, 3px); }
.rt__item--hit { outline: 2px solid var(--danger); }
.rt__item--hit .rt__desc { color: var(--danger); }
.rt__item--pick { cursor: pointer; }
.rt__item--pick:hover { background: var(--bg-elev); }
.rt__item--on { background: var(--bg-elev); font-weight: 600; }
.rt__item--sel { outline: 1px solid var(--ink-mut); }
.rt__pack { cursor: pointer; white-space: nowrap; font-variant-numeric: tabular-nums; min-width: 4.2em; text-align: right; }
.rt__desc { flex: 1; min-width: 0; overflow-wrap: anywhere; }
.rt__delete { background: transparent; border: 0; cursor: pointer; }
.rt__dialog { color: var(--ink); background: var(--surface, Canvas); max-width: min(28rem, 85%); }
.rt__dialog::backdrop { background: rgb(0 0 0 / 40%); }
.rt__mut { color: var(--ink-mut); font-size: var(--sz-sm, 0.9em); }
.rt__err { color: var(--danger); font-size: var(--sz-sm, 0.9em); }
.rt__row[hidden], .rt__row button[hidden] { display: none; }
.rt__loading::before { content: ''; display: inline-block; vertical-align: middle; margin-inline-end: .5em;
  width: .85em; height: .85em; border: 2px solid currentColor; border-inline-end-color: transparent;
  border-radius: 50%; animation: rt-spin .8s linear infinite; }
@keyframes rt-spin { to { transform: rotate(1turn); } }
.rt__warn { color: var(--danger); font-size: var(--sz-sm, 0.9em); }
.rt__mono { font-family: var(--font-mono, monospace); }
.rt__form { display: flex; flex-direction: column; gap: var(--sp-1, 4px); }
`;

// модель из кадров: полное состояние и изменения после него
function fold(frames) {
  const model = Object.assign({}, frames && frames.i ? frames.i.model : null);
  for (const p of frames ? frames.p : []) Object.assign(model, p.set);
  return model;
}

// «20261030_142233_123» → «2026-10-30 14:22:33.123»
function niceTime(text) {
  const m = /^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:_(\d{3}))?$/.exec(text || '');
  return m ? `${m[1]}-${m[2]}-${m[3]} ${m[4]}:${m[5]}:${m[6]}${m[7] ? '.' + m[7] : ''}` : (text || '');
}

// Строка записи в списке (решение владельца 03.11): префикс имени записи («flask») и время; дата — только если запись
// не сегодняшняя. Дата по языку окна: ru — дд.мм.гггг, иначе — гггг-мм-дд (как в остальной вкладке).
function recordingLabel(id, started, lang, now) {
  const prefix = String(id || '').split('_')[0];
  const m = /^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:_(\d{3}))?$/.exec(started || '');
  if (!m) return `${prefix} ${started || ''}`.trim();
  const [, y, mo, d, h, mi, se] = m;
  const time = `${h}:${mi}:${se}`;
  const today = now.getFullYear() === Number(y) && now.getMonth() + 1 === Number(mo) && now.getDate() === Number(d);
  if (today) return `${prefix} ${time}`;
  const date = lang === 'ru' ? `${d}.${mo}.${y}` : `${y}-${mo}-${d}`;
  return `${prefix} ${date} ${time}`;
}

function splitList(text) {
  return String(text || '').split(',').map((x) => x.trim()).filter(Boolean);
}

export function mount(host, api) {
  const { Button, Slider, Toggle, Select, TextField, TextArea } = api.controls;
  const tx = (k) => api.pick(TX[k]);
  let rules = new Intl.PluralRules(api.lang);
  function countText(key, count) {
    const forms = COUNTS[key][api.lang] || COUNTS[key].en;
    return `${count} ${forms[rules.select(count)] || forms.other}`;
  }
  const el = (tag, cls, parent) => api.el(tag, cls, parent);
  el('style', null, host).textContent = STYLE;
  const root = el('div', 'rt', host);

  const leased = [];                 // [контрол, класс] — вернуть в пул в destroy
  const lease = (Cls) => { const c = Cls.lease(); leased.push([c, Cls]); return c; };
  const offs = [];                   // свои слушатели на узлах контролов — снять до release
  const listen = (node, ev, fn) => { node.addEventListener(ev, fn); offs.push(() => node.removeEventListener(ev, fn)); };

  let model = fold(api.module);
  let myKey = null;                  // ключ этого окна в model.watching
  let requested = null;
  let viewState = api.worldViewState || api.worldView.state;
  let latestIntent = viewState.intent;
  let shown = null;                  // ответ просмотра, соответствующий опубликованному кадру
  let recordings = { total: 0, items: [] };
  let listVersion;
  let scanProgress;
  let dragging = false;
  let busy = false;
  let viewError = false;
  let restoring = false;             // окно уже смотрит запись (вкладку открыли заново) — подтянуть кадр
  let leaving = false;               // окно вышло из записи по нашему ответу, а модель с watching ещё старая
  let selected = null;               // запись, выбранная щелчком в дереве файлов (не включена)
  let reveal = false;                // прокрутить список к выбранной
  let instantTask = null;
  let instantTimer = null;
  let auto = null;
  let destroyed = false;
  let pendingDelete = null;
  let deleting = null;
  const listPageSize = 32;
  let load = null;
  let listBusy = false;
  let listPending = false;
  let visibleIds = new Set();
  let lastListPaint, lastBreakpointsPaint;

  // --- пояснение (решение архитектора 30.10) ---
  const intro = el('div', 'rt__intro', root);

  // --- статус системы ---
  const sysBlock = el('div', 'rt__block', root);
  const sysHead = el('div', 'rt__head', sysBlock);
  const sysRow = el('div', 'rt__wide', sysBlock);
  const pauseBtn = lease(Button);
  pauseBtn.mount(sysRow, { label: '', onClick: () => act(model.paused ? 'resume' : 'pause') });

  // --- точки останова ---
  const bpBlock = el('div', 'rt__block', root);
  const bpHead = el('div', 'rt__head', bpBlock);
  const bpBox = el('div', 'rt__box', bpBlock);
  const form = el('div', 'rt__form', bpBlock);
  const draft = Object.assign({ kind: 'wrote', who: 'agent', what: 'any', case: false }, (api.state && api.state.draft) || {});
  const saveDraft = () => api.setState(Object.assign({}, api.state || {}, { draft }));
  let bpRows = [];                   // [{ toggle, del }]
  let formControls = [];

  // --- запись ---
  const recBlock = el('div', 'rt__block', root);
  const recHead = el('div', 'rt__head', recBlock);
  const instantRow = el('div', 'rt__wide rt__instant', recBlock);
  const instantBtn = lease(Button);
  instantBtn.mount(instantRow, { label: '', variant: 'primary', icon: CAMERA_ICON, onClick: startInstant });
  const recRow = el('div', 'rt__wide', recBlock);
  const recBtn = lease(Button);
  recBtn.mount(recRow, { label: '', onClick: () => act(model.recording ? 'record_stop' : 'record_start') });
  const storageNote = el('div', 'rt__err', recBlock);
  const instantNote = el('div', 'rt__err', recBlock);

  // --- готовые записи и просмотр ---
  const listBlock = el('div', 'rt__block', root);
  const listHead = el('div', 'rt__head', listBlock);
  const showing = el('div', null, listBlock);
  const play = el('div', 'rt__block', listBlock);
  const navRow = el('div', 'rt__row', play);
  const prevBtn = lease(Button);
  prevBtn.mount(navRow, { label: '◁│', variant: 'ghost' });
  const sliderBox = el('div', 'rt__grow', navRow);
  const slider = lease(Slider);
  slider.mount(sliderBox, { min: 0, max: 1, step: 1, value: 0,
    onInput: (v) => { dragging = true; holdGraph(); scrub(Math.round(v)); paintPlayback(); paintInstant(); },
    onChange: (v) => { dragging = false; stopHolding(); scrub(Math.round(v)); paintPlayback(); paintInstant(); } });

  // Цель ползунка появляется сразу. Пока идёт вызов, отправки ждёт только последнее движение.
  let scrubBusy = false, scrubNext = null, scrubTarget = null;
  function clearScrub() { scrubNext = null; scrubTarget = null; }
  function scrub(value) {
    const interrupted = cancelAuto();
    const info = requested || shown;
    if (!info) return;
    const position = Math.min(value, info.frame.count - 1);
    if (!interrupted && (scrubTarget?.position === position || (!scrubTarget && info.frame.position === position &&
        info.intent === latestIntent && viewState.phase !== 'error'))) return;
    const next = { position, args: { position, source: info.world_view.source, epoch: info.world_view.position.epoch } };
    scrubTarget = next;
    next.intent = api.worldView.begin(); // до очереди RPC: предыдущая цель уже устарела
    scrubNext = next;
    drainScrub();
  }
  async function drainScrub() {
    if (scrubBusy || !scrubNext) return;
    const next = scrubNext; scrubNext = null; scrubBusy = true;
    let value;
    try { value = await call('play_seek', next.args, next.intent); }
    finally {
      scrubBusy = false;
      if (scrubTarget === next) {
        scrubTarget = null;
        if (value === undefined) { paintPlayback(); paintInstant(); }
        else take(value);
      }
      drainScrub();
    }
  }

  // Анимация графа этого окна — погашена, пока тянут ползунок (настройка модуля, по умолчанию да). Ручка gui сама
  // возвращает анимацию через секунду после последнего вызова; пока держат без движения — подтверждаем раз в 0,5 с.
  let holdTimer = null;
  function holdGraph() {
    const g = api.graph;
    if (!(model.ui && model.ui.freeze_graph) || !g || typeof g.holdAnimation !== 'function') return;
    g.holdAnimation();
    if (!holdTimer) holdTimer = setInterval(() => { if (dragging) api.graph.holdAnimation(); else stopHolding(); }, 500);
  }
  function stopHolding() { if (holdTimer) { clearInterval(holdTimer); holdTimer = null; } }
  const nextBtn = lease(Button);
  nextBtn.mount(navRow, { label: '│▷', variant: 'ghost' });
  const autoBtn = lease(Button);
  autoBtn.mount(navRow, { label: '▶', variant: 'ghost', onClick: toggleAuto });
  const closeBtn = lease(Button);
  closeBtn.mount(navRow, { label: '×', variant: 'ghost', onClick: () => call('play_close').then(take) });
  const frameLabel = el('div', 'rt__mono', play);
  const warn = el('div', 'rt__warn', play);
  const playRow = el('div', 'rt__row', play);
  const hereBox = el('div', 'rt__grow', playRow);
  const hereBtn = lease(Button);
  hereBtn.mount(hereBox, { label: '', onClick: () => call('play_return_here').then(take) });
  const stopBox = el('div', 'rt__grow', playRow);
  const stopBtn = lease(Button);
  stopBtn.mount(stopBox, { label: '', variant: 'ghost', onClick: () => call('play_close').then(take) });
  const listBox = el('div', 'rt__box', listBlock);
  const listStatus = el('div', 'rt__row', listBlock);
  listStatus.setAttribute('role', 'status');
  const listMessage = el('span', 'rt__mut', listStatus);
  const retryList = lease(Button);
  retryList.mount(listStatus, { variant: 'ghost', onClick: () => refreshList(true) });
  const note = el('div', 'rt__err', root);
  const actionErrors = new Map();
  function actionError(owner, reason, recording) {
    if (reason) actionErrors.set(owner, (recording ? recording + ' · ' : '') + tx('failed') + reason);
    else if (!actionErrors.delete(owner)) return;
    note.replaceChildren();
    for (const text of actionErrors.values()) el('div', null, note).textContent = text;
  }

  const dialog = el('dialog', 'rt__dialog', root);
  const question = el('p', null, dialog);
  const warning = el('p', null, dialog);
  const cancel = el('button', null, dialog);
  const confirm = el('button', null, dialog);
  function closeDelete() {
    const id = pendingDelete;
    pendingDelete = null;
    if (dialog.open) dialog.close();
    if (id && !destroyed) Array.from(listBox.querySelectorAll('button')).find(b => b.dataset.recording === id)?.focus();
  }
  listen(dialog, 'cancel', e => { e.preventDefault(); closeDelete(); });
  listen(cancel, 'click', closeDelete);
  listen(confirm, 'click', async () => {
    const id = pendingDelete;
    if (!id || deleting || !recordings.items.some(row => row.id === id)) return;
    deleting = id;
    closeDelete();
    try {
      await call('recording_delete', { recording: id });
      if (!destroyed) await refreshList();
    } finally { deleting = null; if (!destroyed) paintList(); }
  });
  function askDelete(row) {
    if (deleting || pendingDelete) return;
    pendingDelete = row.id;
    question.textContent = tx('confirmDelete') + ' ' + row.id + '?';
    dialog.setAttribute('aria-label', question.textContent);
    warning.textContent = niceTime(row.started) + ' · ' + countText('frames', row.frames) + '. ' + tx('deleteWarning');
    cancel.textContent = tx('cancel');
    confirm.textContent = tx('confirmDelete');
    dialog.showModal();
    cancel.focus();
  }

  function cancelAuto() {
    if (!auto) return false;
    clearTimeout(auto.timer);
    auto = null;
    return true;
  }
  function seekFromShown(delta) {
    if (!shown) return;
    const published = viewState.shown;
    const { source, position } = published?.module === 'recorder' ? published : shown.world_view;
    return call('play_seek', { position: position.at + delta, source, epoch: position.epoch }).then(take);
  }
  function toggleAuto() {
    if (auto) {
      cancelAuto();
      seekFromShown(0);
    } else if (shown && viewState.phase === 'ready') {
      auto = { intent: shown.intent, source: shown.world_view.source, timer: null, pending: false, token: null };
      pumpAuto();
    }
    paintPlayback();
    paintInstant();
  }
  async function pumpAuto() {
    const run = auto;
    if (!run || run.pending || run.timer !== null || viewState.phase !== 'ready' ||
        shown !== requested || !shown || shown.intent !== run.intent || shown.world_view.source !== run.source) return;
    run.pending = true;
    try {
      const value = await call(run.token ? 'play_tick' : 'play_start', run.token ? { run: run.token } : {},
                               run.intent);
      if (auto !== run) return;
      if (!value || value.ended) { cancelAuto(); return; }
      run.token = value.run;
      if (value.world_view) take(value);
      else run.timer = setTimeout(() => { run.timer = null; pumpAuto(); }, Math.min(value.wait_ms, 2147483647));
    } catch (error) {
      if (auto === run) { cancelAuto(); actionError('play', String(error)); }
    } finally {
      run.pending = false;
      // ready может прийти до ответа RPC. Проверить его после освобождения единственного запроса.
      if (auto === run && run.timer === null) queueMicrotask(() => pumpAuto());
      if (!destroyed) { paintPlayback(); paintInstant(); }
    }
  }

  // ◁ ▷: щелчок — кадр; удержание — перемотка с ускорением (шаг растёт, пока держат)
  function holdStep(btn, sign) {
    let timer = null, held = 0, generation = 0;
    const tick = async (current) => {
      held += 1;
      const delta = sign * (held < 6 ? 1 : held < 15 ? 3 : held < 30 ? 10 : 30);
      if (cancelAuto() && shown) {
        await seekFromShown(delta);
      } else if (!busy && !dragging && !scrubTarget) await call('play_step', { delta }).then(take);
      if (current === generation) timer = setTimeout(() => tick(current), held < 6 ? 220 : 90);
    };
    const start = (e) => { if (e.button !== undefined && e.button !== 0) return; held = 0; stop(); tick(generation); };
    const stop = () => { generation++; if (timer) clearTimeout(timer); timer = null; };
    listen(btn.node, 'pointerdown', start);
    listen(btn.node, 'click', e => { if (e.detail === 0) { start(e); stop(); } });
    listen(btn.node, 'pointerup', stop);
    listen(btn.node, 'pointerleave', stop);
    listen(btn.node, 'pointercancel', stop);
    return stop;
  }
  const stopPrev = holdStep(prevBtn, -1);
  const stopNext = holdStep(nextBtn, +1);

  // --- вызовы ---
  const viewingOps = new Set(['play_open', 'play_seek', 'play_step', 'play_close']);
  async function call(op, args, begun) {
    const session = viewState.session;
    let intent;
    const automatic = op === 'play_start' || op === 'play_tick';
    if (viewingOps.has(op)) cancelAuto();
    if (viewingOps.has(op) || automatic) {
      if (begun === undefined) clearScrub();
      intent = await (begun === undefined ? api.worldView.begin() : begun);
      if (intent < latestIntent || (session && session !== viewState.session)) return undefined;
      latestIntent = intent;
    }
    busy = true;
    try {
      const r = await api.call(op, args, { intent, shown: (op === 'play_return_here' || automatic) ? viewState.shown : undefined });
      if (destroyed || (automatic && !auto)) return undefined;
      if (r?.reason === 'session_changed' || (session && session !== viewState.session)) return undefined;
      if (intent !== undefined && intent !== latestIntent) return undefined;
      actionError(op.startsWith('play_') ? 'play' : op, r?.status === 'done' ? null : r?.text || r?.reason || tx('failed'),
                  args?.recording);
      if (!r || r.status !== 'done') return undefined;
      return intent !== undefined && r.value?.world_view ? { ...r.value, intent } : r.value;
    } finally {
      busy = false;
    }
  }
  const act = (op, args) => call(op, args).then((v) => { paint(); return v; });
  // Скачивание записи (решение владельца 03.11; ручка gui `api.download`): архив готов — сразу; нет — упаковать, а
  // когда упаковка, начатая из этого окна, кончится, — скачать само.
  const wantDownload = new Set();
  async function download(id) {
    const r = await api.download('recording_download', { recording: id });
    actionError('recording_download', r?.status === 'done' ? null : r?.text || r?.reason || tx('failed'), id);
  }

  function instantAvailable() {
    return !auto && !!viewState.session && !dragging && !scrubTarget && (viewState.phase === 'idle' ||
      (viewState.phase === 'ready' && viewState.shown?.module === 'recorder'));
  }

  function paintInstant() {
    const phase = instantTask?.phase;
    const label = { preparing: 'instantPreparing', ready: 'instantReady', issued: 'instantIssued', closing: 'instantClosing' }[phase];
    instantBtn.update({ label: tx(label || 'instant'), busy: !!instantTask && phase !== 'ready',
      disabled: instantTask ? phase !== 'ready' : !instantAvailable() });
  }

  function stopInstant() {
    clearTimeout(instantTimer);
    instantTimer = null;
    instantTask = null;
  }

  function finishInstant(task, error = '') {
    if (task !== instantTask) return;
    stopInstant();
    instantNote.textContent = error ? tx('failed') + error : '';
    paintInstant();
  }

  async function startInstant() {
    if (instantTask?.phase === 'ready') return downloadInstant(instantTask.ref);
    if (instantTask || !instantAvailable()) return;
    const live = viewState.phase === 'idle';
    const task = instantTask = {};
    instantNote.textContent = '';
    paintInstant();
    try {
      const r = await api.call('instant_start', null, live ? { live: true } : { shown: viewState.shown });
      if (task !== instantTask) return;
      if (r.status !== 'done') {
        finishInstant(task, r.reason === 'stale_world_view' ? tx('instantStale') : r.text || r.reason);
        return;
      }
      if (!r.value.existing) task.autoDownload = r.value.ref;
      await pollInstant(task);
    } catch (error) { finishInstant(task, error.message); }
  }

  async function downloadInstant(ref) {
    stopInstant();
    const task = instantTask = { ref, phase: 'issued' };
    paintInstant();
    try {
      const r = await api.download('instant_download', { ref });
      if (task !== instantTask) return;
      if (r.status !== 'done') instantNote.textContent = tx('failed') + (r.text || r.reason);
      await pollInstant(task);
    } catch (error) { finishInstant(task, error.message); }
  }

  async function pollInstant(task) {
    try {
      const r = await api.call('instant_current');
      if (task !== instantTask) return;
      if (r.status !== 'done') return finishInstant(task, r.text || r.reason);
      const job = r.value;
      if (!job) return finishInstant(task);
      if (job.phase === 'failed') {
        // Подтверждаем получение ошибки именно этого задания. Простой запрос состояния его не закрывает.
        await api.call('instant_status', { ref: job.ref });
        return finishInstant(task, job.error);
      }
      task.ref = job.ref;
      task.phase = job.phase;
      if (job.phase === 'ready' && task.autoDownload === job.ref) return downloadInstant(job.ref);
      paintInstant();
      instantTimer = setTimeout(() => pollInstant(task), 500);
    } catch (error) { finishInstant(task, error.message); }
  }

  function recoverInstant() {
    stopInstant();
    if (viewState.session) {
      instantTask = {};
      pollInstant(instantTask);
    }
    paintInstant();
  }

  // Ответ выбора цели и публикация кадра приходят разными путями.
  function take(value) {
    if (value === undefined) return;
    if (value && 'world_view' in value && value.world_view === null) { shown = null; requested = null; leaving = true; }
    else if (value && value.world_view) { requested = value; leaving = false; syncShown(); }
    paint();
  }

  function syncShown() {
    const spec = viewState.shown;
    if (requested && spec?.module === 'recorder' && spec.intent === requested.intent && spec.intent === latestIntent &&
        spec.source === requested.world_view.source && spec.position?.at === requested.frame.position &&
        spec.position?.epoch === requested.world_view.position.epoch &&
        (viewState.phase === 'published' || viewState.phase === 'ready')) shown = requested;
  }

  // Только этот загрузчик меняет строки и статус каталога. Новый проход вытесняет старый
  // до проверки ответа, но дожидается освобождения единственного слота RPC.
  function refreshList(retry = false) {
    if (retry && load?.phase === 'error' && load.scan?.phase !== 'error') {
      load.phase = 'loading';
      load.error = '';
      return requestList();
    }
    load = { rows: [], total: null, version: null, scan: model.catalog_scan, phase: 'loading', error: '',
      retryScan: retry && load?.scan?.phase === 'error' };
    if (!recordings.items.length) paintList();
    return requestList();
  }

  async function requestList() {
    listPending = true;
    paintListStatus();
    if (listBusy || destroyed) return;
    listBusy = true;
    try {
      while (listPending && !destroyed) {
        listPending = false;
        const pass = load;
        try {
          if (pass.retryScan) {
            pass.retryScan = false;
            const reply = await api.call('recordings_retry');
            if (destroyed || pass !== load) continue;
            if (reply?.status !== 'done') throw new Error(reply?.text || reply?.reason || tx('failed'));
          }
          const offset = pass.rows.length;
          const reply = await api.call('recordings', { from: offset, count: listPageSize });
          if (destroyed || pass !== load) continue;
          if (reply?.status !== 'done') throw new Error(reply?.text || reply?.reason || tx('failed'));
          const page = reply.value;
          if (!page || !Array.isArray(page.items) || !Number.isInteger(page.total) ||
              (!page.items.length && offset < page.total)) throw new Error(tx('listFailed'));
          if (offset && pass.version !== page.version) { refreshList(); continue; }
          pass.version = page.version;
          pass.total = page.total;
          pass.scan = page.scan === undefined ? model.catalog_scan : page.scan;
          pass.rows.push(...page.items);
          const firstNew = recordings.items.length;
          for (const row of page.items) {
            if (!visibleIds.has(row.id)) { visibleIds.add(row.id); recordings.items.push(row); }
          }
          if (recordings.items.length > firstNew) paintList(firstNew);
          if (pass.rows.length < page.total) listPending = true;
          else if (pass.scan?.phase === 'error') throw new Error(pass.scan.error);
          else if (pass.scan?.phase !== 'scanning' && (pass.scan || page.scan === undefined)) {
            pass.phase = 'ready';
            recordings = { total: page.total, items: pass.rows.slice() };
            visibleIds = new Set(recordings.items.map(row => row.id));
            paintList();
          }
        } catch (error) {
          if (!destroyed && load === pass) {
            pass.phase = 'error';
            pass.error = error.message || String(error);
            listPending = false;
          }
        }
        if (!destroyed) paintListStatus();
      }
    } finally { listBusy = false; }
  }

  function paintListStatus() {
    const loading = !load || load.phase === 'loading';
    const failed = load?.phase === 'error';
    const total = load?.scan?.phase === 'scanning' ? load.scan.total : load?.total;
    const count = load?.rows.length || 0;
    listBox.setAttribute('aria-busy', String(loading));
    listStatus.hidden = !loading && !failed;
    listMessage.className = failed ? 'rt__err' : 'rt__mut';
    listMessage.classList.toggle('rt__loading', loading);
    listMessage.textContent = failed ? tx('listFailed') + ' · ' + load.error :
      loading ? tx('loadingList') + ' · ' + count + (total == null ? '' : ' / ' + total) : '';
    retryList.update({ label: tx('retry') });
    retryList.node.hidden = !failed;
  }

  // --- рисование ---
  function myWatch() {
    const w = model.watching || {};
    return myKey && w[myKey] ? w[myKey] : null;
  }

  function paintSystem() {
    intro.textContent = tx('intro');
    const historical = restoring || !!myWatch() || viewState.phase !== 'idle';
    sysHead.textContent = (historical ? tx('liveSystem') + ' · ' : '') + tx(model.paused ? 'paused' : 'running');
    form.inert = historical;
    bpBox.inert = historical;
    for (const block of [form, bpBox]) {
      for (const control of block.querySelectorAll('input,button,select,textarea')) control.disabled = historical;
    }
    pauseBtn.update({ disabled: historical });
    recBtn.update({ disabled: historical });
    sysHead.classList.toggle('rt__blink', !!model.paused);
    pauseBtn.update({ label: tx(model.paused ? 'resume' : 'pause'), variant: model.paused ? 'danger' : 'primary' });
  }

  function paintBreakpoints() {
    bpHead.textContent = tx('breakpoints');
    for (const row of bpRows) { Toggle.release(row.toggle); Button.release(row.del); }
    bpRows = [];
    bpBox.textContent = '';
    const list = Array.isArray(model.breakpoints) ? model.breakpoints : [];
    if (!list.length) { el('div', 'rt__mut', bpBox).textContent = tx('noBreakpoints'); return; }
    for (const bp of list) {
      const item = el('div', 'rt__item' + (bp.hit ? ' rt__item--hit rt__blink' : ''), bpBox);
      const toggle = Toggle.lease();
      toggle.mount(item, { checked: !!bp.enabled, onToggle: (on) => act('breakpoint_toggle', { id: bp.id, enabled: !!on }) });
      const desc = el('div', 'rt__desc', item);
      desc.textContent = api.pick(bp.describe || {});
      const hits = el('span', 'rt__mut', item);
      hits.textContent = bp.hits ? countText('hits', bp.hits) : '';
      const del = Button.lease();
      del.mount(item, { label: '×', variant: 'ghost', title: tx('remove'), onClick: () => act('breakpoint_remove', { id: bp.id }) });
      bpRows.push({ toggle, del });
    }
  }

  function paintForm() {
    for (const [c, Cls] of formControls) Cls.release(c);
    formControls = [];
    form.textContent = '';
    const use = (Cls) => { const c = Cls.lease(); formControls.push([c, Cls]); return c; };
    const row = el('div', 'rt__row', form);
    const kindBox = el('div', 'rt__grow', row);
    use(Select).mount(kindBox, { value: draft.kind, options: KINDS.map((k) => ({ value: k, label: api.pick(KIND_TITLES[k]) })),
      onChange: (v) => { draft.kind = v; saveDraft(); paintForm(); } });
    const field = (key, hint) => {
      const box = el('div', 'rt__wide', form);
      use(TextField).mount(box, { value: draft[key] || '', placeholder: hint, onInput: (v) => { draft[key] = v; saveDraft(); } });
    };
    if (draft.kind === 'wrote') {
      const r = el('div', 'rt__row', form);
      const whoBox = el('div', 'rt__grow', r);
      use(Select).mount(whoBox, { value: draft.who, options: [{ value: 'agent', label: tx('agent') }, { value: 'tool', label: tx('tool') }],
        onChange: (v) => { draft.who = v; saveDraft(); } });
      const whatBox = el('div', 'rt__grow', r);
      use(Select).mount(whatBox, { value: draft.what, options: ['any', 'text', 'tree'].map((w) => ({ value: w, label: tx(w) })),
        onChange: (v) => { draft.what = v; saveDraft(); paintForm(); } });
      field('list', tx('listHint'));
      if (draft.what === 'text') {
        field('text', tx('textHint'));
        use(Toggle).mount(el('div', null, form), { checked: !!draft.case, label: tx('caseOn'), onToggle: (on) => { draft.case = !!on; saveDraft(); } });
      }
      if (draft.what === 'tree') {
        const box = el('div', 'rt__wide', form);
        use(TextArea).mount(box, { value: draft.tree || '', placeholder: tx('treeHint'), onInput: (v) => { draft.tree = v; saveDraft(); } });
      }
    } else if (draft.kind === 'act_called') {
      field('list', tx('actsHint'));
    } else if (draft.kind === 'time_reached') {
      field('date', tx('dateHint'));
      field('time', tx('timeHint'));
    } else if (draft.kind !== 'agent_appeared') {
      field('list', tx('listHint'));
    }
    const addBox = el('div', 'rt__wide', form);
    use(Button).mount(addBox, { label: tx('add'), variant: 'ghost', onClick: () => act('breakpoint_add', params()) });
  }

  function params() {
    const p = { kind: draft.kind };
    const list = splitList(draft.list);
    if (draft.kind === 'wrote') {
      p.who = draft.who; p.what = draft.what;
      if (list.length) p.list = list;
      if (draft.what === 'text') { p.text = draft.text || ''; p.case = !!draft.case; }
      if (draft.what === 'tree') p.tree = draft.tree || '';
    } else if (draft.kind === 'time_reached') {
      if (draft.date) p.date = draft.date.trim();
      if (draft.time) p.time = draft.time.trim();
    } else if (draft.kind !== 'agent_appeared' && list.length) {
      p.list = list;
    }
    return p;
  }

  function paintRecord() {
    const on = !!model.recording;
    recHead.textContent = tx(on ? 'recordingNow' : 'notRecording');
    recHead.classList.toggle('rt__blink', on);
    recBtn.update({ label: on ? `🔴 ${tx('recordOn')}` : `⭕ ${tx('record')}`, variant: on ? 'danger' : 'primary' });
    const storage = model.storage;
    storageNote.textContent = storage?.ok === false && model.catalog_scan?.phase !== 'error' ? tx('storage') + (storage.reason || '') : '';
  }

  function paintFrameLabel(frame, position) {
    const time = scrubTarget ? '…' : niceTime(frame.time);
    frameLabel.textContent = `${tx('dateTime')} ${time} · ${tx('frame')} ${position + 1} ${tx('of')} ${frame.count}`;
  }

  function paintPlayback() {
    let watching = myWatch();
    if (!watching) { cancelAuto(); shown = null; requested = null; clearScrub(); leaving = false; }
    if (leaving) watching = null;                    // ответ «вышли» пришёл раньше модели — модели не верим
    if (watching && !shown && !requested && !restoring) {
      restoring = true;
      call('play_seek', { position: watching.at }).then((v) => { restoring = false; take(v); });
    }
    const replay = !!(watching && (shown || requested));
    showing.textContent = `${tx('showing')} ${tx(replay ? 'replay' : 'live')}`;
    showing.classList.toggle('rt__blink', replay);
    play.style.display = replay ? '' : 'none';
    if (!replay) return;
    const f = ((auto && shown) || requested || shown).frame;
    const position = scrubTarget?.position ?? f.position;
    if (!dragging) slider.update({ min: 0, max: Math.max(1, f.count - 1), value: position });
    paintFrameLabel(f, position);
    const ready = !scrubTarget && !dragging && viewState.phase === 'ready' &&
      shown === requested && shown?.intent === viewState.intent;
    for (const [btn, key] of [[prevBtn, 'previous'], [nextBtn, 'next'], [autoBtn, auto ? 'autoStop' : 'autoPlay']]) {
      btn.node.setAttribute('aria-label', tx(key));
      btn.update({ title: tx(key) });
    }
    autoBtn.update({ label: auto ? '■' : '▶', disabled: !auto && (!ready || f.count < 2) });
    const missing = ready && viewState.hasInterface === false;
    warn.textContent = missing ? `⚠ ${tx('noInterface')}` : '';
    hereBtn.update({ label: tx('returnHere'), disabled: !!auto || !ready || viewState.hasInterface !== true,
      busy: !!scrubTarget || viewState.phase === 'loading' || viewState.phase === 'published' });
    stopBtn.update({ label: tx('stop') });
  }

  function paintList(start = 0) {
    const scroll = listBox.scrollTop;
    let revealRow;
    if (pendingDelete && !recordings.items.some(row => row.id === pendingDelete)) closeDelete();
    listHead.textContent = tx('recordings');
    if (!start) listBox.textContent = '';
    const watching = leaving ? null : myWatch();
    if (!recordings.items.length && load?.phase === 'ready') {
      el('div', 'rt__mut', listBox).textContent = tx('noRecordings'); return;
    }
    for (const r of recordings.items.slice(start)) {
      const on = watching && watching.recording === r.id;
      const sel = !on && r.id === selected;
      const item = el('div', 'rt__item rt__item--pick' + (on ? ' rt__item--on' : '') + (sel ? ' rt__item--sel' : ''), listBox);
      if ((on || sel) && reveal) { reveal = false; revealRow = item; }
      item.title = r.id;                           // имя записи — подсказкой: в строке оно не помещается
      const desc = el('div', 'rt__desc', item);
      desc.textContent = `${r.recording ? '● ' : ''}${recordingLabel(r.id, r.started, api.lang, new Date())} · ${countText('frames', r.frames)}`;
      const progress = (model.packing || {})[r.id];
      const packing = typeof progress === 'number';
      if (!packing && r.packed && wantDownload.has(r.id)) { wantDownload.delete(r.id); download(r.id); }
      const pk = el('span', 'rt__mut rt__pack', item);
      pk.textContent = r.recording ? '' : packing ? `⤓ ${progress}%` : r.packed ? '⤓ ✓' : '⤓';
      pk.title = tx('packHelp');
      const del = el('button', 'rt__mut rt__delete', item);
      del.dataset.recording = r.id;
      del.disabled = r.recording || deleting === r.id;
      del.setAttribute('aria-label', tx('confirmDelete') + ' ' + r.id);
      del.textContent = '×';
      del.title = tx('remove');
      item.addEventListener('click', (e) => {
        if (e.target === del) { askDelete(r); return; }
        if (e.target === pk) {
          if (packing || r.recording) return;
          if (r.packed) { download(r.id); return; }
          wantDownload.add(r.id);
          act('recording_pack', { recording: r.id });
          return;
        }
        openRecording(r.id);
      });
    }
    listBox.scrollTop = scroll;
    revealRow?.scrollIntoView({ block: 'nearest' });
  }

  function openRecording(id) {
    selected = id;
    restoring = true;                              // ответ сам принесёт кадр — не дотягивать по модели
    paintSystem();
    call('play_open', { recording: id }).then((v) => { restoring = false; take(v); if (!destroyed) paintSystem(); });
  }

  // щелчок по папке записи в дереве файлов: модуль открыл вкладку с { recording, play, open }. gui помнит данные
  // последнего «открой» (api.opened) и при новом монтировании отдаёт их снова — исполненный номер open помним в
  // состоянии окна, чтобы повторно не включать запись
  function opened(data) {
    if (!data || typeof data.recording !== 'string') return;
    const st = api.state || {};
    if (data.open !== undefined && st.open === data.open) return;
    api.setState(Object.assign({}, st, { open: data.open }));
    selected = data.recording;
    reveal = true;
    if (data.play) openRecording(data.recording);
    else paintList();
  }

  function paint() {
    const bpKey = JSON.stringify([api.lang, model.breakpoints]);
    if (bpKey !== lastBreakpointsPaint) { lastBreakpointsPaint = bpKey; paintBreakpoints(); }
    paintSystem();
    paintRecord();
    paintInstant();
    paintPlayback();
    const listKey = JSON.stringify([api.lang, model.packing, myWatch()?.recording, leaving, selected]);
    if (listKey !== lastListPaint) { lastListPaint = listKey; paintList(); }
  }

  function onModel() {
    const version = model.recordings ? model.recordings.version : null;
    const scan = model.catalog_scan;
    const progress = scan && [scan.phase, scan.processed, scan.total, scan.error].join('/');
    if (version !== listVersion) { listVersion = version; refreshList(); }
    else if (progress !== scanProgress && load) {
      if (load.phase !== 'error') requestList();
      else if (load.scan?.phase === 'error' && scan?.phase === 'scanning') refreshList();
    }
    scanProgress = progress;
    paint();
  }

  const offView = api.on('world_view', (v) => {
    const reconnected = viewState.session && v.session && v.session !== viewState.session;
    const sessionChanged = viewState.session !== v.session;
    viewState = v; latestIntent = Math.max(latestIntent, v.intent);
    if (reconnected) {
      clearScrub();
      myKey = null;
      actionErrors.clear(); note.replaceChildren();
      instantNote.textContent = '';
      loadWindowKey();
    }
    if (sessionChanged) {
      recordings = { total: 0, items: [] }; visibleIds.clear(); paintList(); refreshList();
    }
    if (sessionChanged) { closeDelete(); recoverInstant(); }
    if (auto && (sessionChanged || v.intent !== auto.intent || ['idle', 'error'].includes(v.phase))) cancelAuto();
    if (v.phase === 'error') { viewError = true; actionError('world_view', v.error || tx('failed')); }
    else if (viewError) { viewError = false; actionError('world_view', null); }
    syncShown(); paintPlayback(); paintInstant(); paintSystem(); pumpAuto();
  });
  const offState = api.on('state', (ev) => { model = fold(ev); onModel(); });
  const offLang = api.on('lang', () => { rules = new Intl.PluralRules(api.lang); paintForm(); paint(); paintListStatus(); });
  const offOpen = api.on('open', opened);
  function loadWindowKey() { call('whoami').then((v) => { if (v) { myKey = v.window; paint(); } }); }
  loadWindowKey();
  paintForm();
  onModel();
  opened(api.opened);
  recoverInstant();

  return {
    destroy() {
      destroyed = true; cancelAuto(); closeDelete();
      offState(); offLang(); offOpen(); offView();
      clearScrub();
      stopPrev(); stopNext(); stopHolding();
      stopInstant();
      for (const off of offs) off();
      for (const row of bpRows) { Toggle.release(row.toggle); Button.release(row.del); }
      for (const [c, Cls] of formControls) Cls.release(c);
      for (const [c, Cls] of leased) Cls.release(c);
    },
  };
}
