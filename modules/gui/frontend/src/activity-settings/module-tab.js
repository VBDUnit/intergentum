// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВКЛАДКА МОДУЛЯ В НАСТРОЙКАХ АКТИВНОСТИ — источник «модуль» для рендерера формы.

   Вид — из шаблона модуля (разметка #@), значения — из ответа его функции get. Модель формы — шаблон, в который
   вписаны значения модуля (тем же edit.setValue, что форма файла): так работают все типы, when и подписи, как у
   настроек модулей. У поля — состояние из ответа: только чтение, пояснение, варианты (options), своё / общее.

   Правка применяется сразу (без «Сохранить»): контрол → activity_settings_set → ответ → значения перечитаны (get).
   Пока запрос в пути, новые правки копятся (последнее значение ключа) и уходят следующим запросом — слайдер не шлёт
   сотню команд. ↺ — reset: убрать своё и вернуться к общему. Ошибка ключа — у поля, текстом модуля.

   createModuleTab({ host, commands, activity, entry, fill?, onState?, onQuiet? }) → { load(), destroy(), state }
     entry — вкладка каталога ({ module, tab, title, model, template });
     fill(key, setting) → значение, которое показать, когда модуль прислал value: null (у своих вкладок модуля gui:
       подобранный цвет);
     onState(state) — 'loading' | 'ok' | { reason, text } (отказ: вкладка серая, причина в шапке);
     onQuiet(on) — в работе поле с разметкой node_highlight = false (цвет: нода без подсветки, видно настоящий цвет). */

import { INTENT } from '../link/commands.js';
import { t, Lang } from '../core/lang/index.js';
import { modelWithValues } from './values.js';
import { createFormRender, el } from '../files/settings/form-render.js';
import { activitySettingsTexts as AT } from './texts.js';
import { createFieldRefresh } from './field-refresh.js';
import { valueKey } from '../../vendor/controls/l1/value.js';

export function createModuleTab({ host, commands, activity, entry, fill = null, onState = null, onQuiet = null }) {
  const box = el('div', 'asettings-tab', host);
  const banner = el('div', 'asettings-tab__banner', box);
  banner.hidden = true;
  let settings = {}, state = 'loading', alive = true, seq = 0;
  const queued = { changes: new Map(), reset: new Set() };
  let inflight = false, loading = false;
  const editing = 'input, textarea, select, [contenteditable=true]';

  const quiet = new Set();             // ключи полей «в работе» с node_highlight = false
  const say = (s) => { state = s; if (onState) onState(s); };
  const keyOf = (f) => f.path.join('.');

  const refresh = createFieldRefresh({ host: box, commands, activity, entry,
    enabled: () => state === 'ok' && !inflight && !loading,
    setting: key => settings[key],
    apply(key, value) {
      const previous = settings[key];
      if (value) settings = { ...settings, [key]: value };
      else delete settings[key];
      if (valueKey(previous?.value) === valueKey(value?.value) && valueKey(previous?.options) === valueKey(value?.options)) {
        R.updateField(R.model?.fields.get(key));
      } else paintSettings();
    },
    lost: refuse,
  });
  const source = {
    plainReadonly: true,
    inPlaceLanguage: true,
    decorate: refresh.decorate,
    preserveControl: (f, row) => {
      const editor = document.activeElement;
      return editor?.matches(editing) && row.contains(editor) && !source.state(f).readonly;
    },
    get readOnly() { return state !== 'ok'; },
    set(f, v) { push(keyOf(f), v); },
    setVariant(f, v) { push(keyOf(f), v); },
    setRaw() {},
    reset(f) { const k = keyOf(f); queued.changes.delete(k); queued.reset.add(k); void flush(); },
    entities: null,
    // разметка поля node_highlight = false: пока поле в работе, ноду активности не подсвечивать
    engage(f, on) {
      if (!onQuiet || !(f.mk && f.mk.node_highlight === false)) return;
      const k = keyOf(f), had = quiet.size > 0;
      if (on) quiet.add(k); else quiet.delete(k);
      if (had !== quiet.size > 0) onQuiet(quiet.size > 0);
    },
    refOptions: () => Promise.resolve(null),
    pickPath: null,
    state(f) {
      if (state !== 'ok') return { changed: false, absent: false, canReset: false, readonly: true, note: null };
      const s = settings[keyOf(f)];
      if (!s) return { changed: false, absent: false, canReset: false, readonly: true, note: t(AT.missing) };
      const own = s.source === 'own';
      const readonly = f.mk?.readonly === true || s.readonly === true;
      return {
        changed: own, absent: false, readonly, note: s.note || null,
        canReset: own && !readonly, resetValue: s.base === null ? undefined : s.base,
        changedTitle: AT.own, resetLabel: AT.resetOwn, resetToLabel: AT.resetOwnTo,
      };
    },
  };
  const R = createFormRender({ host: box, source });

  box.addEventListener('focusout', () => queueMicrotask(() => { if (alive && state === 'ok') R.setModel(R.model); }));

  function paintSettings(force = false) {
    R.setModel(modelWithValues(String(entry.template || ''), settings, fill ? (k, s) => fill(entry, k, s) : null), force);
  }

  function push(key, v) {
    queued.reset.delete(key);
    queued.changes.set(key, v);
    flush();
  }
  async function flush() {
    if (inflight || !alive || (!queued.changes.size && !queued.reset.size)) return;
    inflight = true;
    seq++;
    loading = false;
    refresh.invalidate();
    const changes = Object.fromEntries(queued.changes), reset = [...queued.reset];
    queued.changes.clear(); queued.reset.clear();
    const r = await commands.send(INTENT.ACTIVITY_SETTINGS_SET, { activity, module: entry.module, tab: entry.tab, changes, reset, language: Lang.current() });
    inflight = false;
    if (!alive) return;
    if (r.status !== 'done') { refuse(r); return; }
    const res = (r.value && r.value.result) || {};
    for (const k of [...Object.keys(changes), ...reset]) {
      if (typeof res[k] === 'string') R.invalid.set(k, { text: res[k] }); else R.invalid.delete(k);
    }
    if (queued.changes.size || queued.reset.size) { flush(); return; }
    await load();
    for (const k of Object.keys(res)) R.paintInvalid(k);
  }

  // отказ: значений нет — формы нет, причина в шапке вкладки; отказ «за всю активность» (вне зоны, правка выключена,
  // завершилась) пишет одной строкой вид панели — здесь не повторяем
  const WHOLE = new Set(['out_of_zone', 'floor_off', 'activity_gone']);
  function refuse(r) {
    settings = {};
    const reason = r.reason || r.status;
    const ref = AT['r.' + reason] || AT['r.other'];
    banner.textContent = t(ref, { module: entry.module, text: r.text || '', reason });
    banner.hidden = WHOLE.has(reason);
    box.toggleAttribute('data-off', true);
    say({ reason, text: r.text || null });
    refresh.invalidate();
    R.setModel(entry.model, true);
  }

  async function load() {
    if (inflight) return;
    const my = ++seq;
    loading = true;
    refresh.invalidate();
    const r = await commands.send(INTENT.ACTIVITY_SETTINGS_GET, { activity, module: entry.module, tab: entry.tab, language: Lang.current() });
    if (!alive || my !== seq) return;
    loading = false;
    if (r.status !== 'done' || !r.value) {
      settings = {};
      if (!R.model) R.setModel(entry.model, true);
      refuse(r);
      return;
    }
    settings = r.value.settings || {};
    banner.hidden = true;
    box.toggleAttribute('data-off', false);
    const wasOk = state === 'ok';
    say('ok');
    paintSettings(!wasOk);
    refresh.sync();
  }
  const offLang = Lang.watch(() => { if (alive) load(); });

  // пока модуль не ответил — шаблон как есть, только чтение
  R.setModel(entry.model, true);

  return {
    load,
    setVisible: refresh.setVisible,
    invalidate: refresh.invalidate,
    get state() { return state; },
    destroy() { alive = false; offLang(); R.destroy(); refresh.destroy(); box.remove(); },
  };
}
