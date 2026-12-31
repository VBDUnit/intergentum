// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИВЕТСТВЕННАЯ ПЛАШКА GUI-НОДЫ — «Что будем делать?» → новый агент или всем.

   Вид — из стенда автора движка (src/styles/gui-plate.css): приветствие, поле задачи, скрепка, «Создать агента».
   Надписи — привязками к текстам (центр языка переписывает их сам).

   - «Создать агента» (или Ctrl+Enter в поле) — намерение create_agent {task, chunks}: принято — поле и вложения
     очищаются, новый агент становится выделенным, когда он появится в зеркале (дерево покажет его строку); отказ —
     строка с причиной рядом с кнопкой. Пустое поле без вложений — тоже создаёт: первое сообщение агенту модуль gui пишет
     сам (шаблон настройки) — пока агентов не больше порога модуля gui (возможность empty_task,
     §3а); больше — не ошибка, а просьба: «Введите задачу для агента», фокус и вспышка поля (бекенд откажет
     task_required — то же самое).
   - «Написать всем (N)» — слева от «Создать агента», если получателей двое и больше (кому может писать эта
     GUI-активность — считает бекенд, links/message-reach.js). Только кнопкой (Ctrl+Enter — создание); пустое поле без
     вложений — выключена. Наведение — получатели подсвечены в графе (шина 'highlightGroup'). Отправка — message_all
     ровно тем, кого показали; часть не ушла — «доставлено K из N», кому — подсказкой.
   - Скрепка — выбор файлов; каждый сразу грузится в мешок (uploads.js), под полем — список с состоянием и «×»
     (убрать — загрузка выбрасывается). Создание ждёт конца загрузок: агент получает задачу уже с вложениями.

   - Плашка запрашивает у инференса состояние подключения при показе, при подключении окна и после изменений настроек.

   Экземпляр — из пула движка: состояние (поле, вложения) живёт в экземпляре, пул его не сбрасывает; bind(id) / unbind()
   — чья GUI-нода сейчас (от неё — получатели «всем»). */

import { bindAction, inputPort, pointerKey } from '../../../vendor/controls/l1/input.js';
import { bindField } from '../../../vendor/controls/l1/field_input.js';
import { T, bindText, bindAttr, unbindAttr } from '../../core/lang/index.js';
import { Bus } from '../../core/bus.js';
import { openSettingsField } from '../../files/settings/form-view.js';
import { NOTICE } from '../../stream/command/schema.js';
import { INTENT } from '../../link/commands.js';
import { activityLook } from '../activity-look.js';
import { guiTexts } from './texts.js';

const FROM = 'gui-plate';

const INFERENCE_SETTINGS = 'settings:inference';   // файл настроек модуля инференса (провайдеры)
const STATUS_RETRY_MS = [1000, 3000];
const TRANSIENT_STATUS = new Set(['timeout', 'transport', 'no_session', 'session_changed']);

export function createGuiPlate({ engine, mirror, commands, uploads, reach, links, panel, windowClock, clipIcon }) {
  const root = document.createElement('div');
  root.style.cssText = 'position:absolute;inset:0;';
  root.innerHTML = '<div class="g-root"><div class="g-head"><div class="g-hi"></div></div>'
    + '<div class="g-setup" hidden><div class="g-setup__text"></div>'
    + '<div class="g-row"><button class="g-btn g-prov" type="button" hidden></button>'
    + '<button class="g-btn g-setup__retry" type="button" hidden></button>'
    + '<button class="g-btn g-setup__cfg" type="button"></button></div></div>'
    + '<div class="g-field"><textarea class="g-ta" spellcheck="false"></textarea>'
    + '<button class="g-clip" type="button"><img alt="" draggable="false"></button></div>'
    + '<div class="g-files" hidden></div>'
    + '<div class="g-row"><div class="g-note" hidden></div><button class="g-btn g-all" type="button" hidden></button>'
    + '<button class="g-btn g-create" type="button"></button></div></div>';
  root.querySelector('.g-clip img').src = clipIcon || 'vendor/engine/assets/gui/clip.svg';
  const ta = root.querySelector('.g-ta'), btn = root.querySelector('.g-create'), clip = root.querySelector('.g-clip');
  const btnAll = root.querySelector('.g-all');
  const note = root.querySelector('.g-note'), filesEl = root.querySelector('.g-files');
  const picker = document.createElement('input');
  picker.type = 'file'; picker.multiple = true; picker.hidden = true;
  root.appendChild(picker);

  const c = { el: root, node: null, greet: true };
  const setupEl = root.querySelector('.g-setup'), setupText = root.querySelector('.g-setup__text');
  const quickBtn = root.querySelector('.g-prov');
  const cfgBtn = root.querySelector('.g-setup__cfg');
  const retryBtn = root.querySelector('.g-setup__retry');
  const mainParts = [root.querySelector('.g-field'), [...root.querySelectorAll('.g-row')].find((r) => !setupEl.contains(r))];   // .g-files — по вложениям, см. ниже
  bindText(root.querySelector('.g-hi'), guiTexts.hello);
  const clock = windowClock?.mount(root.querySelector('.g-head'), 'plate', false);
  bindAttr(ta, 'placeholder', guiTexts.task);
  bindAttr(clip, ['title', 'aria-label'], guiTexts.attach);
  bindText(btn, guiTexts.createAgent);

  const reasonRef = (r) => {
    const k = 'reason.' + (r && r.reason);
    return r && r.reason && guiTexts[k] ? T(guiTexts[k]) : T(guiTexts['reason.other'], { text: (r && (r.text || r.reason)) || '?' });
  };
  const say = (ref, title = null, tone = null) => {
    bindText(note, ref); note.hidden = false;
    if (title) note.title = title; else note.removeAttribute('title');
    if (tone) note.dataset.tone = tone; else delete note.dataset.tone;
  };
  const hush = () => { note.hidden = true; note.removeAttribute('title'); delete note.dataset.tone; };
  // просьба ввести задачу — не ошибка: спокойная строка, фокус и вспышка поля
  const field = root.querySelector('.g-field');
  const task = {}, actions = [];
  function action(node, run, options) {
    actions.push(bindAction(node, run, () => !node.disabled && !node.hidden, null, options));
  }
  function cancelInput() {
    inputPort(root.ownerDocument)?.cancelWithin(root, 'hidden');
    if (root.contains(document.activeElement)) document.activeElement.blur();
  }
  function askTask(key) {
    say(T(guiTexts.enterTask), null, 'hint');
    task.focus(key);
    field.removeAttribute('data-ask'); void field.offsetWidth; field.setAttribute('data-ask', '');
  }
  field.addEventListener('animationend', () => field.removeAttribute('data-ask'));

  // --- вложения ---
  const files = [];   // { file, up, el }

  function renderFile(f) {
    const s = f.up.state();
    f.el.dataset.state = s.failed ? 'failed' : s.loading ? 'loading' : 'ready';
    f.el.querySelector('.g-file__pct').textContent = s.loading ? `${Math.round(s.progress * 100)}%` : '';
  }

  function addFile(file) {
    if (busy) return;
    const el = document.createElement('div');
    el.className = 'g-file';
    el.innerHTML = '<span class="g-file__name"></span><span class="g-file__pct"></span><button class="g-file__x" type="button">×</button>';
    el.querySelector('.g-file__name').textContent = file.name;
    bindAttr(el.querySelector('.g-file__x'), ['title', 'aria-label'], guiTexts.removeFile);
    const f = { file, el, up: uploads.start(file, file.name, () => renderFile(f)) };
    f.up.done.then(() => renderFile(f), (r) => { renderFile(f); say(T(guiTexts.uploadFailed, { name: file.name, reason: reasonRef(r) })); });
    f.remove = bindAction(el.querySelector('.g-file__x'), () => removeFile(f, true),
      () => !busy && files.includes(f));
    files.push(f);
    filesEl.appendChild(el);
    filesEl.hidden = false;
    renderFile(f);
    syncAll();
  }

  function removeFile(f, discard) {
    if (discard) f.up.cancel();
    const i = files.indexOf(f);
    if (i >= 0) files.splice(i, 1);
    f.remove.close();
    f.el.remove();
    filesEl.hidden = files.length === 0;
    syncAll();
  }

  clip.addEventListener('click', () => { if (uploads) picker.click(); });
  picker.addEventListener('change', () => { for (const file of picker.files) addFile(file); picker.value = ''; hush(); });

  // --- отправка: создание агента и «всем» — общий ход ---
  let busy = false;
  const empty = () => !ta.value.trim() && files.length === 0;
  // вложения — когда догрузятся (получатель получает сообщение уже с ними)
  async function attachments() {
    const chunks = [];
    for (const f of files) {
      const upload = await f.up.ready;
      await f.up.done;
      chunks.push({ kind: 'upload', upload, name: f.file.name, hint: f.file.type || null });
    }
    return chunks;
  }
  // отправить(чанки вложений) → ответ бекенда; ошибка по дороге — тоже ответ
  async function submit(send) {
    if (busy || !commands) return null;
    if (c.node) { engine.stopFlash(c.node, true); engine.flashNode(c.node, { count: 1 }); }
    busy = true;
    ta.readOnly = true;
    clip.disabled = btn.disabled = true;
    for (const action of actions) action.cancelPresses('sending');
    syncAll();
    let r;
    try { r = await send(await attachments()); } catch (e) {
      r = e && e.reason ? e : { status: 'error', reason: null, text: String((e && e.message) || e) };
    }
    busy = false;
    ta.readOnly = root.dataset.ctrlLod !== '2';
    clip.disabled = !uploads;
    syncCreate();
    syncAll();
    return r;
  }
  function cleared() {
    ta.value = ''; fieldInput.reset(); hush();
    for (const f of files.slice()) removeFile(f, false);   // загрузки ушли получателям — не выбрасывать
    syncAll();
  }

  // «Создать агента» — только если у GUI есть право на тул создания агента (возможность create_agent)
  const canCreate = () => !links || links.caps.createAgent !== false;
  function syncCreate() {
    btn.disabled = busy || !canCreate();
    // подсказка — на обёртке: у выключенной кнопки браузер наведения не замечает
    const host = btn.parentElement || btn;
    if (canCreate()) unbindAttr(host, 'title');
    else bindAttr(host, 'title', guiTexts.noCreateRight);
  }
  const offCaps = links && typeof links.watch === 'function' ? links.watch((what) => { if (what === 'caps') syncCreate(); }) : null;
  syncCreate();

  async function create(key) {
    if (!canCreate()) return;
    if (empty() && links && links.caps.emptyTask === false) { askTask(key); return; }
    const r = await submit((chunks) => commands.send(INTENT.CREATE_AGENT, { task: ta.value, chunks }));
    if (!r) return;
    if (r.status === 'done') {
      cleared();
      if (r.value && r.value.activity) selectWhenKnown(r.value.activity);
      return;
    }
    if (r.reason === 'task_required') { askTask(key); return; }
    say(T(guiTexts.notCreated, { reason: reasonRef(r) }));
  }

  // --- «Написать всем» ---
  let boundId = null, targets = [], offReach = null, hovering = false;
  const nameOf = (id) => { const a = mirror.byId.get(id); return a !== undefined ? activityLook(mirror.A, a).title : id; };
  function syncAll() {
    const n = targets.length;
    btnAll.hidden = n < 2;
    btnAll.disabled = busy || empty() || !commands;
    if (!btnAll.hidden) bindText(btnAll, T(guiTexts.writeAll, { n }));
    if (hovering) Bus.set('highlightGroup', btnAll.hidden ? null : { ids: targets.slice() }, FROM);
  }
  function setHover(on) {
    if (hovering === on) return;
    hovering = on;
    if (on) syncAll(); else Bus.set('highlightGroup', null, FROM);
  }
  async function writeAll() {
    const to = targets.slice();                          // ровно те, кого показали
    const text = ta.value.trim();
    const r = await submit((chunks) => commands.send(INTENT.MESSAGE_ALL, { targets: to, chunks: [...(text ? [{ kind: 'text', text }] : []), ...chunks] }));
    if (!r) return;
    if (r.status !== 'done') { say(T(guiTexts.notSent, { reason: reasonRef(r) })); return; }
    const sent = (r.value && r.value.sent) || [], refused = (r.value && r.value.refused) || {};
    const lost = Object.keys(refused);
    if (!sent.length) { say(T(guiTexts.notSent, { reason: reasonRef({ reason: refused[lost[0]] }) })); return; }
    cleared();
    if (lost.length) say(T(guiTexts.sentPart, { sent: sent.length, total: sent.length + lost.length }), lost.map(nameOf).join(', '));
  }
  const ownsTask = e => !busy && !setup && task.canEdit(pointerKey(e));
  const hovered = new Set();
  const hover = (key, on) => {
    if (on) hovered.add(key); else hovered.delete(key);
    setHover(hovered.size > 0);
  };
  action(btnAll, writeAll, {
    accept: ownsTask,
    enter: e => hover(e.pointerId, true),
    leave: e => hover(e.pointerId, false),
    focusWithin: (key, target) => hover(key, !!target),
    reset() { hovered.clear(); setHover(false); },
  });
  btnAll.addEventListener('pointerenter', () => hover(btnAll, true));
  btnAll.addEventListener('pointerleave', () => hover(btnAll, false));
  btnAll.addEventListener('focus', () => hover(ta, true));
  btnAll.addEventListener('blur', () => hover(ta, false));

  c.bind = (id) => {
    if (boundId === id) return;
    c.unbind();
    boundId = id;
    if (!reach || !id) return;
    const take = () => { targets = reach.of(id) || []; syncAll(); };
    offReach = reach.watch((from) => { if (from === boundId) take(); });
    take();
  };
  c.unbind = () => {
    if (offReach) { offReach(); offReach = null; }
    cancelInput();
    boundId = null; targets = [];
    setHover(false); syncAll();
  };

  // Выделить активность, когда она появится в зеркале (ответ бекенда приходит раньше кадра с её рождением; выделение
  // неизвестной строки дерево сбросило бы).
  // Пока ждём, человек мог выделить другое — тогда его выбор не перебивать (выделяем, только если выделение то же, что
  // было при создании). Ожидания снимаются при разборке плашки.
  const selectWaits = new Set();
  function selectWhenKnown(id) {
    const before = Bus.get('selected');
    const set = () => { if (Bus.get('selected') === before) Bus.set('selected', { kind: 'activity', id }, 'gui-plate'); };
    if (mirror.byId.has(id)) { set(); return; }
    const stop = () => { off(); clearTimeout(timer); selectWaits.delete(stop); };
    const off = mirror.watch(() => { if (mirror.byId.has(id)) { stop(); set(); } });
    const timer = setTimeout(stop, 10000);
    selectWaits.add(stop);
  }

  action(btn, e => create(pointerKey(e)), {accept: ownsTask});
  const input = () => { hush(); syncAll(); };
  const command = e => {
    if (e.key !== 'Enter' || !(e.ctrlKey || e.metaKey) || e.isComposing || e.keyCode === 229) return false;
    e.preventDefault();
    if (!e.repeat && ownsTask(e)) create(pointerKey(e));
    return true;
  };
  const fieldInput = bindField(task, field, ta, {input, command, enabled: () => !setup});
  ta.addEventListener('keydown', command);
  ta.addEventListener('input', input);

  // --- провайдер не выбран: выбор вместо поля ---
  bindText(setupText, guiTexts.chooseProvider);
  bindText(cfgBtn, guiTexts.configureProviders);
  bindText(retryBtn, guiTexts.retryStatus);
  action(retryBtn, refreshProvider);
  const configure = (key) => { if (panel) openSettingsField(panel, INFERENCE_SETTINGS, key); };
  let settingKey = 'set:providers';
  action(cfgBtn, () => configure(settingKey));
  cfgBtn.hidden = !panel;
  let setup = false;
  function setSetup(on) {
    if (setup === on) return;
    cancelInput();
    setup = on;
    setupEl.hidden = !on;
    for (const el of mainParts) if (el) el.hidden = on;
    filesEl.hidden = on || files.length === 0;
    if (on) { setHover(false); hush(); }
  }
  let visible = false, revision = 0, retryTimer;
  let quickProvider = '';
  action(quickBtn, async () => {
    if (!visible || !quickProvider || quickBtn.disabled) return;
    quickBtn.disabled = true;
    const requested = revision;
    const result = await commands.send(INTENT.WRITE_SETTINGS, {
      target: 'inference', changes: [['default_provider', quickProvider]],
    }).catch(() => ({ reason: 'transport' }));
    if (requested !== revision || !visible) return;
    if (result?.status === 'done') refreshProvider();
    else {
      quickBtn.disabled = false;
      bindText(setupText, guiTexts.providerChoiceFailed, { reason: reasonRef(result) });
    }
  });
  function refreshProvider() {
    clearTimeout(retryTimer);
    return readProvider(0);
  }
  async function readProvider(attempt) {
    const requested = ++revision;
    if (!visible || !commands) return;
    quickProvider = '';
    quickBtn.hidden = true;
    retryBtn.disabled = true;
    const r = await commands.send(INTENT.DEFAULT_PROVIDER_STATUS, {}).catch(() => ({ reason: 'transport' }));
    if (requested !== revision || !visible) return;
    const status = r?.status === 'done' ? r.value : null;
    const reason = status?.state || 'unknown';
    settingKey = reason === 'key' ? 'providers#' + status.section + '.token' : 'set:providers';
    if (reason === 'missing') settingKey = 'default_provider';
    quickProvider = reason === 'unselected' ? status.quick_provider || '' : '';
    quickBtn.textContent = quickProvider;
    quickBtn.hidden = !quickProvider;
    quickBtn.disabled = false;
    setSetup(reason !== 'ready');
    retryBtn.disabled = false;
    retryBtn.hidden = reason !== 'unknown';
    const failure = r?.reason || 'invalid_reply';
    if (reason === 'unknown' && TRANSIENT_STATUS.has(failure) && attempt < STATUS_RETRY_MS.length) {
      retryTimer = setTimeout(() => readProvider(attempt + 1), STATUS_RETRY_MS[attempt]);
    }
    const message = reason === 'unknown' ? guiTexts['statusError.' + failure] || guiTexts['provider.unknown'] :
      guiTexts['provider.' + reason] || guiTexts.chooseProvider;
    bindText(setupText, message, { name: status?.name || '', reason: r?.text || failure });
    bindText(cfgBtn, reason === 'key' ? guiTexts.enterKey : guiTexts.configureProviders);
  }
  if (commands) setSetup(true);
  const offProvider = mirror.watchGlobal('default_inference_provider', refreshProvider);
  const offSettings = mirror.listen('notice', ({ kind, value }) => {
    if (kind === 'hello' || (kind === NOTICE.SETTINGS_CHANGED && value?.target === 'inference')) refreshProvider();
  });
  c.destroy = () => {
    cancelInput();
    fieldInput.close();
    for (const a of actions) a.close();
    for (const f of files) f.remove.close();
    clock?.destroy();
    visible = false;
    revision++;
    clearTimeout(retryTimer);
    offProvider();
    offSettings();
    offCaps?.();
    for (const stop of [...selectWaits]) stop();
  };

  const setLod = (lod) => {
    root.setAttribute('data-ctrl-lod', String(lod));
    if (lod !== 2) cancelInput();
    ta.readOnly = busy || lod !== 2;
    ta.tabIndex = lod === 2 ? 0 : -1;
    clock?.setShown(lod === 2);
  };
  c.onShow = (nodeId, ctx) => { c.node = nodeId; setLod(ctx.lod); visible = true; refreshProvider(); };
  c.onHide = () => { cancelInput(); visible = false; revision++; clearTimeout(retryTimer); c.node = null; clock?.setShown(false); };
  c.onLODChanged = setLod;
  c.canScroll = () => ta.scrollHeight > ta.clientHeight + 1;
  // файлы из ОС, брошенные на ноду GUI (file-drop.js) — вложениями к задаче, как через скрепку; на мелком LOD и в выборе
  // провайдера — нельзя (поля задачи не видно)
  // поле задачи плашки видно всегда на полном LOD (кроме выбора провайдера) — нода не «нюхает» перенос
  c.inputShown = () => !setup && !ta.readOnly;
  c.attachFiles = (list) => {
    if (!uploads || setup || ta.readOnly) return false;
    for (const file of list) addFile(file);
    hush();
    if (document.activeElement === document.body && task.canEdit(null)) ta.focus();
    return true;
  };
  return c;
}
