// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «ИНТЕРФЕЙС» ФАЙЛА НАСТРОЕК — форма по разметке #@ над копией настроек (канон v26.131–v26.133).

   Вид реестра видов файла: match { role: 'settings' }, needs 'settings' — работает над документом настроек
   (settings-doc.js): копия от тула read_settings и черновик человека. Страницу рисует рендерер (form-render.js); здесь —
   ИСТОЧНИК «копия + черновик»: модель — buildObjectModel(копия, черновик), правка в форме — запись в черновик
   (набор сущностей — целиком), сохранение — тулом write_settings. Секрет — сразу тулом write_secret_setting. Режима
   «Текст (TOML)» нет (канон).

   Ошибки значений (вне диапазона, не тот формат) — у поля; с ними не сохраняется. Ctrl+Z / Ctrl+Y вне полей ввода —
   отмена и повтор черновика. */

import { ContextMenu } from '../../../vendor/controls/l4/contextmenu.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { Tooltip } from '../../../vendor/controls/l4/tooltip.js';
import { TextField } from '../../../vendor/controls/l4/textfield.js';
import { t } from '../../core/lang/index.js';
import { INTENT } from '../../link/commands.js';
import { settingsTexts as ST } from './texts.js';
import { parse } from './toml-cst.js';
import { literal } from './edit.js';
import { buildObjectModel, dottedKey, ENTITY_EDIT, RESET, setValueWithField, setValueWithAdded, setValueWithPreset, setValueWithout, setValueRenamed, setValueDuplicated } from './object-model.js';
import { createFormRender, el, fileFieldState } from './form-render.js';

export const settingsFormView = {
  id: 'settings-form',
  title: ST.viewForm,
  match: { role: 'settings' },
  needs: 'settings',
  covers: ['text', 'download'],
  create(ctx) { return createForm(ctx); },
};

export function openSettingsField(panel, id, key) {
  panel.open('file', id, { pin: true });
  if (key) panel.contentOf('file', id)?.focusSetting(key);
}

function createForm({ host, tools, sdoc, file, commands, files, panel }) {
  let model = null, alive = true;
  const label = (title, fallback) => R.label(title, fallback);

  // --- правка: в черновик ---
  function setField(f, v, step) {
    if (sdoc.readOnly) return;
    if (f.type === 'secret') {
      if (f.newOwner) return saveWithSecret(f, v, step);
      return sdoc.writeSecret(f.k, v, f.binding, step);
    }
    if (f.sparse) { sdoc.setEntity(f, v, step); return; }
    if (f.set) { sdoc.setRows(f.set, setValueWithField(f.set, f.entity, f.fieldName, v), null, null, step); return; }
    sdoc.set(f.k, v, step);
  }
  async function saveWithSecret(field, value, report) {
    const saved = await sdoc.saveDraft(field);
    if (!saved) { report?.(t(ST.cardSaveFailed)); return false; }
    const entry = saved.settings.find(e => e.key === field.set.k);
    const binding = entry?.bindings?.[dottedKey([field.entity.name, field.fieldName])];
    const current = model.entityFields.get(field.k);
    if (!alive || !binding || current?.binding !== binding || current.unsavedEntity ||
        current.mk.readonly || current.destination !== field.destination) {
      report?.(t(ST.secretOwnerChanged));
      return false;
    }
    return sdoc.writeSecret(field.k, value, binding, report);
  }
  function resetField(f) {
    if (f.set) { setField(f, f.def); return; }
    sdoc.reset(f.k);
  }

  // --- варианты для ref: настройки модуля-владельца, набор сущностей по имени ---
  const refCache = new Map(), refWatches = new Map();
  let shown = true;
  function choices(m, path) {
    if (!m?.sets) return null;
    const set = m.sets.get(path) || m.sets.get(path + 's')
      || [...m.sets.values()].find(s => s.path.at(-1) === path + 's');
    return set ? set.entities.filter(e => e.name != null).map(e => ({ value: e.name, label: e.name })) : null;
  }
  function refOptions(ref) {
    if (!ref) return Promise.resolve(null);
    const [mod, ...parts] = ref.split('.');
    const path = parts.join('.');
    if (sdoc.answer.target === mod) return choices(model, path) || [];
    if (refCache.has(ref)) return refCache.get(ref);
    const owner = files?.settingsFileOf(mod);
    if (!owner || !shown) return Promise.resolve(null);
    if (!refWatches.has(ref) && files.watchSettings) {
      refWatches.set(ref, files.watchSettings(owner.id, () => { refCache.delete(ref); rebuild(false); }));
    }
    const result = files.readSettings(owner.id).then(r =>
      r.status === 'done' && r.value ? choices(buildObjectModel(r.value), path) : null).catch(() => null);
    refCache.set(ref, result);
    return result;
  }
  function stopRefs() {
    for (const off of refWatches.values()) off();
    refWatches.clear(); refCache.clear();
  }

  // --- выбор пути: меню либы по шагам — корни (рабочая папка, диски) → папки → файл или «эта папка» ---
  function pickPath(kind, anchor) {
    return new Promise((resolve) => {
      let done = false;
      const finish = (v) => { if (!done) { done = true; resolve(v); } };
      const r = anchor.getBoundingClientRect();
      const at = { x: r.left, y: r.bottom + 4 };
      const roots = files.roots.filter((x) => x.kind === 'w' || x.kind === 'v');
      // меню закрывается и при выборе (onDismiss приходит и тогда) — «отмена» только если за ним ничего не открылось
      let navigating = false;
      function show(items, onPick) {
        navigating = false;
        ContextMenu.open({ ...at, source: anchor, items, onSelect: (id) => { navigating = true; onPick(id); },
          onDismiss: () => setTimeout(() => { if (!navigating && !ContextMenu.isOpen()) finish(null); }, 0) });
      }
      function showRoots() {
        show([{ kind: 'header', label: t(ST.pickRoots) }, ...roots.map((x) => ({ id: 'r' + x.id, label: x.name }))],
          (id) => { const x = roots.find((q) => 'r' + q.id === id); if (x) openDir(x.id, x.name, null); });
      }
      async function openDir(id, path, up) {
        const res = await commands.send(INTENT.FS_LIST, { id }).catch(() => null);
        const entries = res && res.status === 'done' && res.value ? res.value.entries : [];
        const dirs = entries.filter((e) => e[2] === 'd').sort((a, b) => a[3].localeCompare(b[3]));
        const fls = kind === 'file' ? entries.filter((e) => e[2] === 'f').sort((a, b) => a[3].localeCompare(b[3])) : [];
        const items = [{ kind: 'header', label: path }];
        items.push({ id: 'up', label: t(ST.pickUp) });
        if (kind === 'dir') items.push({ id: 'this', label: t(ST.pickThis) });
        items.push({ kind: 'divider' });
        for (const d of dirs) items.push({ id: 'd' + d[0], label: d[3] + '/' });
        for (const f of fls) items.push({ id: 'f' + f[0], label: f[3] });
        show(items, (sel) => {
          if (sel === 'up') { if (up) openDir(up.id, up.path, up.up); else showRoots(); return; }
          if (sel === 'this') { navigating = false; finish(path); return; }
          const e = entries.find((x) => 'd' + x[0] === sel || 'f' + x[0] === sel);
          if (!e) return;
          const p = path.replace(/[\\/]+$/, '') + '/' + e[3];
          if (e[2] === 'd') openDir(e[0], p, { id, path, up }); else { navigating = false; finish(p); }
        });
      }
      if (roots.length === 1) openDir(roots[0].id, roots[0].name, null); else showRoots();
    });
  }

  // --- источник для рендерера ---
  const source = {
    get readOnly() { return sdoc.readOnly; },
    set: setField,
    setVariant: setField,
    setRaw(f, s) {
      const r = parse('v = ' + s);
      if (r.ok) setField(f, r.data.v);
    },
    reset: resetField,
    entities: {
      add(set, name, preset, selectDefault) {
        const ref = selectDefault && set.mk.default_ref ? { key: set.mk.default_ref, value: name } : null;
        sdoc.setRows(set, setValueWithAdded(set, name, preset), null, null, true, ref);
      },
      preset(set, e, preset) { sdoc.setRows(set, setValueWithPreset(set, e, preset), null, null, true); },
      remove(set, e) { sdoc.setRows(set, setValueWithout(set, e)); },
      rename(set, e, n) { sdoc.setRows(set, setValueRenamed(set, e, n), e.name, n); },
      duplicate(set, e, n) { sdoc.setRows(set, setValueDuplicated(set, e, n)); },
    },
    // состояние поля: как у файла; у настроек ядра «вступит после перезапуска» — пояснением, пока значение не своё
    state(f) {
      const st = fileFieldState(f);
      if (f.type === 'secret') {
        if (f.unsavedEntity && !f.newOwner) return { ...st, readonly: true, changed: false, canReset: false, note: t(ST.saveBeforeSecret) };
        return { ...st, changed: false, canReset: false };
      }
      if ((f.changed || f.drafted) && (f.apply === 'restart' || f.apply === 'fixed')) st.note = t(f.apply === 'fixed' ? ST.applyFixed : ST.applyRestart);
      return st;
    },
    refOptions,
    secretInvalidated: () => sdoc.secretInvalidated?.(),
    secretEditing: (k, editing) => sdoc.secretEditing?.(k, editing),
    pickPath: files ? (kind, anchor) => pickPath(kind, anchor) : null,
    // шапка: поиск по всем настройкам, «нет разметки» (название модуля — уже в шапке вкладки)
    head(h, keep) {
      searchBox(h, keep);
      const m = R.model;
      const anyMarkup = !!m.page.title || [...m.fields.values()].some((f) => f.title);
      if (!anyMarkup) el('div', 'sform-note', h).textContent = t(ST.noMarkup);
    },
    error(box) {
      el('div', 'sform-error__text', box).textContent = t(ST.readFailed, { text: '' });
    },
  };
  const R = createFormRender({ host, source });
  const root = R.root;

  // --- поиск по всем настройкам ---
  // Настроек десятки: читаем все при первом поиске, держим, пока форма жива.
  let corpus = null, searchText = '';
  function loadCorpus() {
    if (corpus) return corpus;
    const list = files ? files.settingsFiles() : [];
    corpus = Promise.all(list.filter((e) => e.access !== false).map((e) => files.readSettings(e.id)
      .then((r) => (r.status === 'done' && r.value ? { entry: e, model: buildObjectModel(r.value) } : null)).catch(() => null)))
      .then((xs) => xs.filter((x) => x && x.model.ok));
    return corpus;
  }
  function searchBox(hostEl, keep) {
    if (!files || !panel) return;
    const wrap = el('div', 'sform-search', hostEl);
    const tf = TextField.lease();
    const out = el('div', 'sform-search__out', wrap);
    tf.mount(wrap, { value: searchText, placeholder: t(ST.search), onInput: (v) => { searchText = v; run(v); } });
    wrap.prepend(tf.node);
    keep({ c: tf, Ctor: TextField });
    let seq = 0;
    async function run(q) {
      const my = ++seq;
      const s = q.trim().toLowerCase();
      out.replaceChildren();
      if (s.length < 2) return;
      const all = await loadCorpus();
      if (my !== seq || !alive) return;
      const hits = [];
      for (const { entry, model: m } of all) {
        const mod = label(entry.title, entry.name);
        const visit = (f, where) => {
          const hay = [f.path.join('.'), label(f.title, ''), f.help ? label(f.help, '') : ''].join(' ').toLowerCase();
          if (hay.includes(s)) hits.push({ entry, f, text: `${mod} › ${where ? where + ' › ' : ''}${label(f.title, f.key.join('.'))}` });
        };
        for (const f of m.fields.values()) visit(f, f.section && !f.section.root ? label(f.section.title, f.section.path.join('.')) : '');
        for (const set of m.sets.values()) for (const e of set.entities) for (const f of e.fields) visit(f, `${label(set.title, set.path.join('.'))} › ${e.name ?? '#' + (e.index + 1)}`);
        if (hits.length > 40) break;
      }
      if (!hits.length) { el('div', 'sform-search__none', out).textContent = t(ST.searchNone); return; }
      for (const h of hits.slice(0, 30)) {
        const b = el('button', 'sform-search__hit', out);
        b.type = 'button';
        b.textContent = h.text;
        b.title = h.f.path.join('.');
        b.addEventListener('click', () => {
          const key = R.fieldKey(h.f);
          if (h.entry.id === file.id) { R.focusField(key); return; }
          openSettingsField(panel, h.entry.id, key);
        });
      }
    }
    if (searchText) run(searchText);
  }

  // --- сводка «было → стало»: черновик против копии ---
  // Наведение на строку — подсветить поле (или набор), щелчок — отменить это изменение (шаг отмены, Ctrl+Z вернёт).
  let changes = [];
  const show = (x) => (x === undefined || x === null ? '—' : typeof x === 'string' ? x : literal(x, typeof x === 'number' && !Number.isInteger(x) ? 'float' : ''));
  function computeChanges() {
    const out = [];
    const answer = sdoc.answer;
    for (const [k, v] of sdoc.draft) {
      if (v?.[ENTITY_EDIT]) {
        const field = model?.entityFields?.get(k);
        const name = field ? label(field.title, field.fieldName) : k;
        const row = field && label(field.entity.record?.title, field.entity.name);
        out.push({ key: k, hl: field ? R.fieldKey(field) : null,
          text: `${row ? row + ' › ' : ''}${name}: ${show(v.before)} → ${show(v.value)}` });
        continue;
      }
      const entry = answer.settings.find((e) => e.key === k);
      const set = model && model.ok ? [...model.sets.values()].find((x) => x.k === k) : null;
      if (set) { out.push({ key: k, hl: null, text: t(ST.setChanged, { set: label(set.title, set.path.join('.')) }) }); continue; }
      const f = model && model.ok ? [...model.fields.values()].find((x) => x.k === k) : null;
      const where = f && f.section && !f.section.root ? label(f.section.title, f.section.path.join('.')) + ' › ' : '';
      const name = f ? label(f.title, f.key.join('.')) : k;
      const was = entry ? show(entry.value) : '—';
      const now = v === RESET ? show(entry ? entry.default : undefined) : show(v);
      out.push({ key: k, hl: f ? R.fieldKey(f) : null, text: `${where}${name}: ${was} → ${now}` });
    }
    changes = out;
    syncChangesBtn();
    if (pop) paintPop();
  }
  // всплывающий список изменений — свой (меню либы не умеет «наведение — подсветить»); живёт в body, тема и форма — корня
  let changesBtn = null, pop = null;
  function closePop() {
    if (!pop) return;
    for (const r of pop.querySelectorAll('.sform-pop__row')) Tooltip.detach(r);
    pop.remove(); pop = null;
    R.highlight(null);
    document.removeEventListener('pointerdown', onOutside, true);
    document.removeEventListener('keydown', onPopKey, true);
  }
  const onOutside = (e) => { if (pop && !pop.contains(e.target) && !changesBtn.node.contains(e.target)) closePop(); };
  const onPopKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); closePop(); } };
  function paintPop() {
    if (!changes.length) { closePop(); return; }
    for (const r of pop.querySelectorAll('.sform-pop__row')) Tooltip.detach(r);
    pop.replaceChildren();
    el('div', 'sform-pop__title', pop).textContent = t(ST.changesTitle);
    for (const c of changes.slice(0, 60)) {
      const r = el('button', 'sform-pop__row', pop);
      r.type = 'button';
      r.textContent = c.text;
      if (sdoc.readOnly) r.disabled = true;
      Tooltip.attach(r, t(ST.changeRevert));
      r.addEventListener('mouseenter', () => R.highlight(c.hl));
      r.addEventListener('mouseleave', () => R.highlight(null));
      r.addEventListener('click', () => { R.highlight(null); sdoc.revert(c.key); });
    }
    const b = changesBtn.node.getBoundingClientRect();
    pop.style.left = Math.max(8, Math.min(b.left, window.innerWidth - pop.offsetWidth - 8)) + 'px';
    pop.style.top = (b.bottom + 4) + 'px';
  }
  function openPop() {
    if (pop) { closePop(); return; }
    pop = el('div', 'sform-pop', document.body);
    paintPop();
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onPopKey, true);
  }
  function syncChangesBtn() {
    if (!tools) return;
    if (!changesBtn) {
      changesBtn = Button.lease();
      changesBtn.mount(tools, { variant: 'ghost', onClick: () => openPop() });
    }
    changesBtn.node.hidden = !changes.length;
    changesBtn.update({ label: t(ST.changes, { n: changes.length }), title: t(ST.changesHint) });
  }

  // --- пересборка из копии и черновика ---
  function rebuild(force) {
    if (!alive) return;
    model = buildObjectModel(sdoc.answer, sdoc.draft);
    R.setModel(model, force);
    computeChanges();
  }
  const offDoc = sdoc.onChange(() => rebuild(false));

  // ошибки значений не сохраняются
  const offCheck = sdoc.addCheck(() => {
    if (!R.invalid.size) return null;
    const first = R.invalid.keys().next().value;
    return { count: R.invalid.size, go: () => R.focusField(first) };
  });

  // отмена и повтор вне полей ввода — история черновика
  root.addEventListener('keydown', (e) => {
    const tag = e.target && e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA') return;
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === 'z' && !e.shiftKey) { e.preventDefault(); sdoc.undo(); }
    else if (k === 'y' || (k === 'z' && e.shiftKey)) { e.preventDefault(); sdoc.redo(); }
  });

  rebuild(true);

  return {
    onShow() { shown = true; sdoc.setShown(true); rebuild(false); },
    onHide() { shown = false; stopRefs(); sdoc.setShown(false); },
    focusSetting: R.focusField,
    focus() { root.focus({ preventScroll: true }); },
    get model() { return model; },
    destroy() {
      alive = false;
      offDoc(); offCheck(); stopRefs();
      closePop();
      if (changesBtn) Button.release(changesBtn);
      R.destroy();
    },
  };
}
