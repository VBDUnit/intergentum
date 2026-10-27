// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ВИД «ИНТЕРФЕЙС» ФАЙЛА НАСТРОЕК — форма по разметке #@.

   Вид реестра видов файла: match { role: 'settings' }, работает над документом файла (file-doc.js), как текстовый
   вид. Страницу рисует рендерер (form-render.js); здесь — ИСТОЧНИК «текст файла»: модель — из текста, правка в форме —
   правка текста: контрол меняет значение → edit.js меняет в тексте только его место → правка TextDoc (origin 'form',
   свой шаг отмены). Модель пересобирается из текста после каждой правки документа (своей, из текстового вида, с диска).

   Текст не разбирается (ошибка TOML) — формы нет: плашка «ошибка в строке N» и «Открыть текстом».

   Ошибки значений (вне диапазона, не тот формат) — у поля; файл с ними не сохраняется (проверка документа). Ctrl+Z /
   Ctrl+Y вне полей ввода — отмена и повтор общей истории документа. */

import { ContextMenu } from '../../../vendor/controls/l4/contextmenu.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { Tooltip } from '../../../vendor/controls/l4/tooltip.js';
import { TextField } from '../../../vendor/controls/l4/textfield.js';
import { t } from '../../core/lang/index.js';
import { INTENT } from '../../link/commands.js';
import { settingsTexts as ST, tomlMessage } from './texts.js';
import { buildModel } from './model.js';
import { setValue, setVariant, addEntity, removeEntity, renameEntity, duplicateEntity, literal, restoreRaw, removeKey, insertEntityBlock, entityText } from './edit.js';
import { createFormRender, el } from './form-render.js';
import { EDIT_MAX } from '../editors.js';
import { deepEqual } from '../../../vendor/controls/l1/value.js';

const REBUILD_MS = 40;

export const settingsFormView = {
  id: 'settings-form',
  title: ST.viewForm,
  match: { role: 'settings' },
  needs: 'text',
  create(ctx) { return createForm(ctx); },
};

// Поиск по всем настройкам ведёт сюда: id файла → путь поля, к которому прокрутить после показа формы.
const pendingFocus = new Map();

function createForm({ host, tools, fdoc, file, commands, switchTo, files, panel }) {
  const doc = fdoc.doc;
  let model = null, timer = 0, alive = true;
  const label = (title, fallback) => R.label(title, fallback);

  // --- правка текста ---
  function applyEdits(edits) {
    if (!edits || !edits.length || fdoc.readOnly) return;
    doc.breakGroup();
    doc.apply(edits, { origin: 'form' });
    doc.breakGroup();
  }
  // смещения правок — в нормализованном тексте модели (\n), какими бы ни были переводы строк файла
  const text = () => doc.getText({ eol: '\n' });

  // --- варианты для ref: файл настроек модуля-владельца, набор сущностей по имени ---
  const refCache = new Map();
  function refOptions(ref) {
    if (!ref) return Promise.resolve(null);
    if (refCache.has(ref)) return refCache.get(ref);
    const [mod, ...rest] = String(ref).split('.');
    const want = rest.join('.');
    const own = files && files.settingsFileOf(mod);
    const p = (own ? files.readText(own.id, EDIT_MAX) : Promise.resolve({ status: 'refused' })).then((r) => {
      if (r.status !== 'done' || !r.value) return null;
      const m = buildModel(r.value.text);
      if (!m.ok) return null;
      for (const set of m.sets.values()) {
        const k = set.path.join('.');
        if (k === want || k === want + 's' || set.path[set.path.length - 1] === want + 's') {
          return set.entities.filter((e) => e.name != null).map((e) => ({ value: e.name, label: e.name }));
        }
      }
      return null;
    }).catch(() => null);
    refCache.set(ref, p);
    return p;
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
    get readOnly() { return fdoc.readOnly; },
    set(f, v) { applyEdits(setValue(text(), model, f, v)); },
    setVariant(f, v) { applyEdits(setVariant(text(), model, f, v)); },
    setRaw(f, s) { if (f.node) applyEdits([{ from: f.node.from, to: f.node.to, text: s }]); },
    reset(f) { if (f.def !== undefined) applyEdits(setValue(text(), model, f, f.def)); },
    entities: {
      add(set, name) { applyEdits(addEntity(text(), model, set, name)); },
      remove(set, e) { applyEdits(removeEntity(text(), model, set, e)); },
      rename(set, e, n) { applyEdits(renameEntity(text(), model, set, e, n)); },
      duplicate(set, e, n) { applyEdits(duplicateEntity(text(), model, set, e, n)); },
    },
    refOptions,
    pickPath: files ? (kind, anchor) => pickPath(kind, anchor) : null,
    // шапка: поиск по всем настройкам, «нет разметки» (название модуля — уже в шапке вкладки)
    head(h, keep) {
      searchBox(h, keep);
      const m = R.model;
      const anyMarkup = !!m.page.title || [...m.fields.values()].some((f) => f.title);
      if (!anyMarkup) el('div', 'sform-note', h).textContent = t(ST.noMarkup);
    },
    error(box, e, keep) {
      el('div', 'sform-error__text', box).textContent = t(ST.parseError, { line: e.line, message: tomlMessage(e) });
      const b = Button.lease();
      b.mount(box, { label: t(ST.toText), variant: 'primary', onClick: () => switchTo && switchTo('text', e.line) });
      keep({ c: b, Ctor: Button });
    },
  };
  const R = createFormRender({ host, source });
  const root = R.root;

  // --- поиск по всем настройкам ---
  // Файлы настроек маленькие и их десятки: читаем все при первом поиске, держим, пока форма жива.
  let corpus = null, searchText = '';
  function loadCorpus() {
    if (corpus) return corpus;
    const list = files ? files.settingsFiles() : [];
    corpus = Promise.all(list.filter((e) => e.access !== false).map((e) => files.readText(e.id, EDIT_MAX)
      .then((r) => (r.status === 'done' && r.value ? { entry: e, model: buildModel(r.value.text) } : null)).catch(() => null)))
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
          pendingFocus.set(h.entry.id, key);
          panel.open('file', h.entry.id, { pin: true });
        });
      }
    }
    if (searchText) run(searchText);
  }
  // --- сводка «было → стало»: значения сейчас против сохранённого файла ---
  // Наведение на строку — подсветить поле (или карточку сущности), щелчок — отменить это изменение. Отмена — обычная
  // правка текста (шаг отмены, Ctrl+Z вернёт).
  let savedSrc = null, savedModel = null, changes = [];
  const flat = (m) => {
    const out = new Map();
    if (!m || !m.ok) return out;
    const sec = (f) => (f.section && !f.section.root ? label(f.section.title, f.section.path.join('.')) + ' › ' : '');
    for (const f of m.fields.values()) out.set(R.fieldKey(f), { f, where: sec(f), present: !!f.node, value: f.value });
    for (const set of m.sets.values()) {
      for (const e of set.entities) {
        const ent = `${label(set.title, set.path.join('.'))} › ${e.name ?? '#' + (e.index + 1)} › `;
        out.set(R.entKey(set, e), { entity: true, set, e, where: ent.slice(0, -3), present: true });
        for (const f of e.fields) out.set(R.fieldKey(f), { f, ek: R.entKey(set, e), where: ent, present: !!f.node, value: f.value });
      }
    }
    return out;
  };
  const show = (x) => (x === undefined ? '—' : typeof x === 'string' ? x : literal(x, typeof x === 'number' && !Number.isInteger(x) ? 'float' : ''));
  function computeChanges() {
    const src = fdoc.savedText;
    if (src !== savedSrc) { savedSrc = src; savedModel = buildModel(src); }
    const a = flat(savedModel), b = flat(model);
    const out = [];
    for (const [k, nb] of b) {
      const na = a.get(k);
      if (nb.entity) { if (!na) out.push({ kind: 'ent+', key: k, nb, text: `+ ${nb.where}` }); continue; }
      if (nb.ek && !a.has(nb.ek)) continue;                         // поля новой сущности — её строкой «+»
      if (!nb.present && !(na && na.present)) continue;
      if (na && na.present === nb.present && deepEqual(na.value, nb.value)) continue;
      const secret = nb.f.type === 'secret';
      const was = na && na.present ? (secret ? '•••' : show(na.value)) : '—';
      const now = nb.present ? (secret ? '•••' : show(nb.value)) : '—';
      out.push({ kind: 'value', key: k, na, nb, text: `${nb.where}${label(nb.f.title, nb.f.key.join('.'))}: ${was} → ${now}` });
    }
    for (const [k, na] of a) if (!b.has(k) && na.entity) out.push({ kind: 'ent-', key: k, na, text: `− ${na.where}` });
    changes = out;
    syncChangesBtn();
    if (pop) paintPop();
  }
  // отменить одно изменение
  function revert(c) {
    const tx = text();
    if (c.kind === 'value') {
      const { na, nb } = c;
      if (na && na.present && nb.present) applyEdits([{ from: nb.f.node.from, to: nb.f.node.to, text: na.f.node.raw }]);
      else if (na && na.present) applyEdits(restoreRaw(tx, model, nb.f, na.f.node.raw));
      else applyEdits(removeKey(tx, nb.f));
    } else if (c.kind === 'ent+') {
      applyEdits(removeEntity(tx, model, c.nb.set, c.nb.e));
    } else if (c.kind === 'ent-') {
      const cs = model.ok && model.sets.get(c.na.set.path.join('.'));
      if (cs) applyEdits(insertEntityBlock(tx, model, cs, entityText(savedSrc, savedModel, c.na.set, c.na.e)));
    }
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
      if (fdoc.readOnly) r.disabled = true;
      Tooltip.attach(r, t(ST.changeRevert));
      r.addEventListener('mouseenter', () => R.highlight(c.kind === 'ent-' ? null : c.key));
      r.addEventListener('mouseleave', () => R.highlight(null));
      r.addEventListener('click', () => { R.highlight(null); revert(c); });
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

  // --- пересборка из текста ---
  function rebuild() {
    timer = 0;
    if (!alive) return;
    model = buildModel(text());
    computeChanges();
    R.setModel(model);
  }
  const schedule = () => { if (!timer) timer = setTimeout(rebuild, REBUILD_MS); };
  const offDoc = doc.onChange(() => schedule());
  const offRo = fdoc.onReadOnly(() => { if (model) R.setModel(model, true); });

  // ошибки значений не сохраняются
  const offCheck = fdoc.addCheck(() => {
    if (!R.invalid.size) return null;
    const first = R.invalid.keys().next().value;
    return { count: R.invalid.size, go: () => R.focusField(first) };
  });

  // отмена и повтор вне полей ввода — общая история документа
  root.addEventListener('keydown', (e) => {
    const tag = e.target && e.target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA') return;
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    const k = e.key.toLowerCase();
    if (k === 'z' && !e.shiftKey) { e.preventDefault(); doc.undo(); }
    else if (k === 'y' || (k === 'z' && e.shiftKey)) { e.preventDefault(); doc.redo(); }
  });

  model = buildModel(text());
  R.setModel(model, true);
  computeChanges();
  // сохранили (текст тот же, сохранённый — новый) — сводка пустеет: сверка ссылкой на строку, дёшево
  const savedTimer = setInterval(() => { if (fdoc.savedText !== savedSrc) computeChanges(); }, 500);
  const takePending = () => { if (pendingFocus.has(file.id)) { const k = pendingFocus.get(file.id); pendingFocus.delete(file.id); setTimeout(() => R.focusField(k), 0); } };
  takePending();

  return {
    // вкладка уже была открыта — поиск из другой формы ведёт к полю здесь
    onShow() { takePending(); },
    onHide() {},
    focus() { root.focus({ preventScroll: true }); },
    get model() { return model; },
    destroy() {
      alive = false;
      clearTimeout(timer); clearInterval(savedTimer);
      offDoc(); offRo(); offCheck();
      closePop();
      if (changesBtn) Button.release(changesBtn);
      R.destroy();
    },
  };
}
