// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ДОКУМЕНТ ФАЙЛА НАСТРОЕК во вкладке панели — копия настроек и черновик человека (канон v26.131–v26.133).

   Текста файла окно не видит: копию настроек отдаёт тул read_settings (full = true), правки уходят тулом
   write_settings поверх свежей копии. Точечная правка поля сущности несёт исходное значение, чтобы обнаружить конфликт.

   - черновик — Map ключ → значение, RESET или точечная операция каталожной формы;
   - сохранение — только явное (Ctrl+S, кнопка); итог — свежая копия от бекенда; не легло — плашка с ответом тула,
     черновик остаётся;
   - секрет — сразу, отдельным тулом write_secret_setting (значение в черновик не попадает никогда);
   - отмена и повтор — история черновика (Ctrl+Z / Ctrl+Y вне полей ввода — у формы);
   - несохранённое: пометка у вкладки, вкладка закрепляется, закрыть — спросить, уход со страницы — вопрос браузера;
   - уведомления и повторный показ вкладки ставят перечитывание в очередь после черновика или текущей операции.

   createSettingsDoc({ id, first, els: { tools, status, banner, host }, files, panel, writable })
   → { answer, draft, dirty, readOnly, set(k, v), reset(k), revert(k), undo(), redo(), onChange(fn) → снять,
       save(), writeSecret(k, v), reload(), banner(), clearBanner(), onReadOnly(fn), addCheck(fn), requestClose(done),
       destroy() } */

import { inputPort } from '../../../vendor/controls/l1/input.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { t, T, bindText, Lang } from '../../core/lang/index.js';
import { filesTexts as FT } from '../../views/files/texts.js';
import { reasonText } from '../../views/files/files-view.js';
import { settingsTexts as ST } from './texts.js';
import { ENTITY_EDIT, ENTITY_ROWS, RESET } from './object-model.js';
import { sameValue } from './model.js';

const FLASH_MS = 1800;
const COALESCE_MS = 700;           // правки одного ключа подряд (слайдер) — один шаг отмены
const HISTORY_MAX = 200;

const dirtyDocs = new Set();
let unloadHooked = false;
function hookUnload() {
  if (unloadHooked) return;
  unloadHooked = true;
  window.addEventListener('beforeunload', (e) => { if (dirtyDocs.size) { e.preventDefault(); e.returnValue = ''; } });
}

export function createSettingsDoc({ id, first, els, files, panel, writable = true }) {
  let answer = first;
  let draft = new Map();
  let history = [new Map()], pos = 0, lastKey = null, lastAt = 0;
  let saving = false, alive = true, pinned = false, dirty = false;
  let reading = false, shown = false, pending = false, revision = 0, writingSecrets = 0;
  const readOnly = !writable;
  const watchers = new Set();
  const roWatchers = new Set();
  const checks = new Set(), secretEditors = new Set();
  const buttons = [];
  hookUnload();

  // --- шапка: сохранить; строка состояния ---
  const saveBtn = Button.lease();
  saveBtn.mount(els.tools, { variant: 'primary', onClick: () => save() });
  buttons.push(saveBtn);
  const flashEl = document.createElement('span');
  flashEl.className = 'panel-file__flash';
  let flashTimer = 0;
  function syncTools() {
    saveBtn.node.hidden = readOnly;
    saveBtn.update({ label: t(saving ? FT.saving : FT.save), title: t(FT.saveHint), disabled: !dirty || saving || readOnly, busy: saving });
    const parts = [];
    if (answer && answer.changed_since_start) parts.push(t(ST.pendingRestart));
    if (readOnly) parts.push(t(FT.readonly)); else if (dirty) parts.push(t(FT.dirty));
    els.status.textContent = parts.join(' · ');
    els.status.append(flashEl);
  }
  function flash(ref) {
    flashEl.textContent = ' · ' + t(ref);
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { flashEl.textContent = ''; }, FLASH_MS);
  }
  const offLang = Lang.watch(syncTools);

  // --- плашка ---
  const bannerBtns = [];
  function banner(textRef, actions = []) {
    clearBanner();
    const p = document.createElement('div');
    p.className = 'panel-file__banner-text';
    bindText(p, textRef);
    els.banner.append(p);
    for (const a of actions) {
      const b = Button.lease();
      b.mount(els.banner, { label: t(a.label), variant: a.variant || 'ghost', onClick: a.onClick });
      bannerBtns.push(b);
    }
    els.banner.hidden = false;
  }
  function clearBanner() {
    for (const b of bannerBtns.splice(0)) { b.unmount(); b.node.remove(); Button.release(b); }
    els.banner.replaceChildren();
    els.banner.hidden = true;
  }
  const dismiss = [{ label: FT.cancel, onClick: () => clearBanner() }];

  // --- черновик и история ---
  function changed() {
    const d = draft.size > 0;
    if (d !== dirty) {
      dirty = d;
      if (dirty || secretEditors.size) dirtyDocs.add(api); else dirtyDocs.delete(api);
      panel.mark('file', id, 'dirty', dirty);
      if (dirty && !pinned) { pinned = true; panel.open('file', id, { pin: true }); }
    }
    syncTools();
    for (const fn of watchers) fn();
    drain();
  }
  function commit(next, key) {
    const now = Date.now();
    const merge = key && key === lastKey && now - lastAt < COALESCE_MS && pos === history.length - 1 && pos > 0;
    lastKey = key; lastAt = now;
    draft = next;
    if (merge) history[pos] = new Map(next);
    else {
      history = history.slice(0, pos + 1);
      history.push(new Map(next));
      if (history.length > HISTORY_MAX) history.shift();
      pos = history.length - 1;
    }
    changed();
  }
  const entryOf = (k) => (answer && answer.settings ? answer.settings.find((e) => e.key === k) : null);
  // значение «как в копии» — правка, которая его возвращает, черновиком не считается
  function sameAsSaved(k, v) {
    const e = entryOf(k);
    if (!e) return false;
    if (v === RESET) return !e.changed;
    return sameValue(v, e.value);
  }
  function setValue(next, key, value) {
    if (sameAsSaved(key, value)) next.delete(key);
    else next.set(key, value);
  }
  function set(k, v, step) {
    if (readOnly) return;
    const next = new Map(draft);
    setValue(next, k, v);
    commit(next, step ? null : k);
  }
  function setRows(setInfo, value, movedFrom, movedTo, step, reference) {
    const k = setInfo.k;
    if (readOnly) return;
    const next = new Map(draft);
    if (reference) setValue(next, reference.key, reference.value);
    const saved = entryOf(k);
    if (setInfo.aot || !saved?.bindings) setValue(next, k, value);
    else {
      const previous = draft.get(k);
      const ids = new Map(previous?.[ENTITY_ROWS] ? previous.ids : Object.keys(saved.value || {}).map(n => [n, n]));
      if (movedFrom != null && movedTo != null) ids.set(movedTo, ids.get(movedFrom));
      for (const n of ids.keys()) if (!Object.hasOwn(value, n)) ids.delete(n);
      for (const n of Object.keys(value)) if (!ids.has(n)) ids.set(n, Symbol());
      if (!saving && sameAsSaved(k, value) && [...ids].every(([name, id]) => name === id)) next.delete(k);
      else next.set(k, { [ENTITY_ROWS]: true, path: setInfo.path, before: previous?.before ?? saved.value ?? {},
        bindings: previous?.bindings ?? saved.bindings, value, ids });
    }
    commit(next, step ? null : k);
  }
  function setEntity(field, value, step) {
    if (readOnly) return;
    const next = new Map(draft);
    if (sameValue(field.saved, value) && !saving) next.delete(field.k);
    else next.set(field.k, { [ENTITY_EDIT]: true, path: field.path, before: field.saved, value });
    commit(next, step ? null : field.k);
  }
  function revert(k) {
    if (!draft.has(k)) return;
    const next = new Map(draft);
    next.delete(k);
    commit(next, null);
  }
  function undo() { if (pos > 0) { pos--; lastKey = null; draft = new Map(history[pos]); changed(); } }
  function redo() { if (pos < history.length - 1) { pos++; lastKey = null; draft = new Map(history[pos]); changed(); } }
  function fresh(next, rest = new Map()) {
    answer = next;
    draft = rest;
    history = rest.size ? [new Map(), new Map(rest)] : [new Map()];
    pos = history.length - 1; lastKey = null;
    changed();
  }

  // --- сохранение ---
  async function saveDraft(newField) {
    if (!dirty || saving || readOnly) return false;
    for (const fn of checks) {
      const err = fn();
      if (!err) continue;
      const actions = [];
      if (err.go) actions.push({ label: FT.goToError, variant: 'primary', onClick: () => { clearBanner(); err.go(); } });
      actions.push(...dismiss);
      banner(T(FT.checkFields, { n: err.count || 1 }), actions);
      return false;
    }
    let sent = new Map(draft);
    if (newField) {
      const set = newField.set, name = newField.entity.name;
      const batch = draft.get(set.k);
      if (!batch?.[ENTITY_ROWS] || batch.ids.get(name) !== newField.newOwner) return false;
      const value = { ...batch.before, [name]: batch.value[name] };
      const ids = new Map(Object.keys(batch.before).map(n => [n, n]));
      ids.set(name, newField.newOwner);
      const onlyThis = sameValue(value, batch.value) && [...ids].every(([n, id]) => id === batch.ids.get(n));
      sent = new Map([[set.k, onlyThis ? batch : { ...batch, value, ids }]]);
      const ref = set.mk.default_ref;
      if (ref && draft.get(ref) === name) sent.set(ref, name);
    }
    saving = true; syncTools();
    const changes = [], entityChanges = [];
    for (const [k, v] of sent) {
      if (v?.[ENTITY_ROWS]) {
        const sources = Object.fromEntries([...v.ids].filter(([n, id]) => n !== id)
          .map(([n, id]) => [n, typeof id === 'string' ? id : null]));
        entityChanges.push({ path: v.path, before: v.before, value: v.value, sources,
          bindings: v.bindings });
      } else if (v?.[ENTITY_EDIT]) entityChanges.push({ path: v.path, before: v.before, value: v.value });
      else changes.push([k, v === RESET ? null : v]);
    }
    let r;
    try { r = await files.writeSettings(id, changes, entityChanges); } catch (err) { r = { status: 'error', reason: (err && err.reason) || 'other' }; }
    saving = false;
    if (!alive) return false;
    if (r.status === 'done' && r.value && r.value.settings) {
      // пока писали, могли поправить ещё: то, что ушло, сбрасываем, новое остаётся черновиком
      const rest = new Map();
      for (const [k, v] of draft) {
        const written = sent.get(k);
        if (written === v) continue;
        if (written?.[ENTITY_ROWS] && v?.[ENTITY_ROWS]) {
          const names = new Map([...written.ids].map(([n, id]) => [id, n]));
          const ids = new Map([...v.ids].map(([n, id]) => [n, names.get(id) ?? (typeof id === 'symbol' ? id : Symbol())]));
          const saved = r.value.settings.settings.find((e) => e.key === k);
          rest.set(k, { ...v, before: written.value, bindings: saved?.bindings ?? {}, ids });
        } else if (written?.[ENTITY_EDIT] && v?.[ENTITY_EDIT]) {
          if (!sameValue(written.value, v.value)) rest.set(k, { ...v, before: written.value });
        } else rest.set(k, v);
      }
      revision++;
      fresh(r.value.settings, rest);
      clearBanner();
      flash(FT.saved);
      files.refreshSettings();
      return r.value.settings;
    }
    if (r.value && r.value.settings) { answer = r.value.settings; revision++; }
    if (r.reason === 'not_applied') banner(T(ST.notApplied, { text: r.text || '' }), dismiss);
    else banner(T(FT.saveError, { reason: r.text || reasonText(r.reason || r.status) }), dismiss);
    changed();
    return false;
  }

  async function save() { return !!await saveDraft(); }

  // --- секрет: сразу, своим тулом ---
  async function writeSecret(k, value, binding, report) {
    if (readOnly) return false;
    const started = answer;
    writingSecrets++;
    let r;
    try { r = await files.writeSecret(id, k, value, binding); } catch (err) { r = { status: 'error', reason: (err && err.reason) || 'other' }; }
    writingSecrets--;
    if (!alive) return false;
    if (r.status === 'done' && r.value && r.value.settings) {
      if (started === answer) answer = r.value.settings;
      else pending = true;
      revision++;
      changed();
      flash(FT.saved);
      return true;
    }
    const problem = T(ST.secretFailed, { text: r.text || reasonText(r.reason || r.status) });
    report?.(t(ST.secretFailed, { text: r.text || reasonText(r.reason || r.status) }));
    banner(problem, dismiss);
    pending = true; syncTools(); drain();
    return false;
  }

  // --- перечитать (черновика нет) ---
  function reload() {
    pending = true;
    revision++;
    drain();
  }
  async function drain() {
    if (!alive || !shown || !pending || reading || dirty || saving || writingSecrets) return;
    pending = false;
    reading = true;
    const requested = revision;
    const r = await files.readSettings(id).catch(() => null);
    reading = false;
    if (!alive) return;
    if (!shown || dirty || saving || writingSecrets) pending = true;
    else if (requested === revision && r?.status === 'done' && r.value && !sameValue(r.value, answer)) fresh(r.value);
    drain();
  }
  const offSettings = files.watchSettings?.(id, reload);

  // --- Ctrl+S ---
  const onKey = (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && (e.key === 's' || e.key === 'S' || e.code === 'KeyS')) {
      e.preventDefault(); e.stopPropagation();
      save();
    }
  };
  const offKeys = inputPort(els.host.ownerDocument)?.listenKeys?.(els.host, onKey);
  els.host.addEventListener('keydown', onKey, true);
  syncTools();
  els.banner.hidden = true;

  const api = {
    get answer() { return answer; },
    get draft() { return draft; },
    get dirty() { return dirty; },
    get readOnly() { return readOnly; },
    set, setRows, setEntity, reset: (k) => set(k, RESET), revert, undo, redo, save, saveDraft, writeSecret, reload, banner, clearBanner,
    setShown(value) { shown = value; if (shown) reload(); },
    onChange(fn) { watchers.add(fn); return () => watchers.delete(fn); },
    onReadOnly(fn) { roWatchers.add(fn); return () => roWatchers.delete(fn); },
    addCheck(fn) { checks.add(fn); return () => checks.delete(fn); },
    secretInvalidated() { banner(ST.secretOwnerChanged, dismiss); },
    secretEditing(key, active) {
      if (!alive) return;
      if (active) secretEditors.add(key); else secretEditors.delete(key);
      if (dirty || secretEditors.size) dirtyDocs.add(api); else dirtyDocs.delete(api);
    },
    requestClose(done) {
      if (secretEditors.size) {
        banner(ST.secretDiscard, [
          { label: FT.dontSave, variant: 'danger', onClick: () => done(true) },
          { label: FT.cancel, onClick: () => { clearBanner(); done(false); } },
        ]);
        return;
      }
      if (!dirty) { done(true); return; }
      banner(FT.unsaved, [
        { label: FT.save, variant: 'primary', onClick: async () => { if (await save()) done(true); } },
        { label: FT.dontSave, variant: 'danger', onClick: () => done(true) },
        { label: FT.cancel, onClick: () => { clearBanner(); done(false); } },
      ]);
    },
    destroy() {
      alive = false;
      dirtyDocs.delete(api);
      clearTimeout(flashTimer);
      offKeys?.();
      els.host.removeEventListener('keydown', onKey, true);
      offLang();
      if (offSettings) offSettings();
      watchers.clear(); roWatchers.clear(); checks.clear();
      for (const b of [...buttons, ...bannerBtns]) { b.unmount(); b.node.remove(); Button.release(b); }
    },
  };
  return api;
}
