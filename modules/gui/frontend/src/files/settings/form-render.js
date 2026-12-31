// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РЕНДЕРЕР ФОРМЫ НАСТРОЕК — модель (model.js) → свитки, вкладки, поля, наборы сущностей.

   Рендерер не знает, откуда модель и куда идут правки. Это решает ИСТОЧНИК:
   - файл настроек модуля (form-view.js): модель — из копии настроек, правка — в черновик;
   - настройки активности (activity-settings.js): модель — из шаблона вкладки и ответа модуля, правка — функция модуля.

   createFormRender({ host, source }) → { root, setModel(m, force?), highlight(key), focusField(key), fieldKey, entKey,
     tabList, tabChildren, invalid (Map), label, rerender(), destroy() }

   source:
     readOnly                     — всё только для чтения (геттер)
     set(f, v), setVariant(f, v), setRaw(f, s), reset(f)   — правка поля
     entities: { add(set, name?), remove(set, e), rename(set, e, n), duplicate(set, e, n?) } | null
     state(f) → { changed, absent, canReset, resetValue, readonly, note, changedTitle?, resetLabel?, resetToLabel? }
                — состояние поля (у файла — по умолчанию из модели; у модуля — из его ответа; подписи — ключи текстов)
     refOptions(ref), pickPath(kind, anchor, pointer, signal) | null
     engage?(f, on)               — поле в работе (указатель над строкой или фокус в ней) / больше нет
     head(headEl, keep) → очистка?                 — своё в шапке (поиск, заметки)
     error(box, err)              — модель не собралась (ошибка разбора)

   Структура та же — поля обновляются на месте (контрол в фокусе не пересоздаётся); другая — страница собирается
   заново, прокрутка, свёрнутость и вкладка на месте. */

import { bindAction, bindControl, bindScroll, inputPort, pointerKey } from '../../../vendor/controls/l1/input.js';
import { Tabs } from '../../../vendor/controls/l4/tabs.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { Select } from '../../../vendor/controls/l4/select.js';
import { entityNameEditor } from './entity-name.js';
import { matchingPreset } from './object-model.js';
import { t, Lang } from '../../core/lang/index.js';
import { settingsTexts as ST, tomlMessage } from './texts.js';
import { pickTitle } from './model.js';
import { literal } from './edit.js';
import { makeControl } from './controls.js';
import { evalWhen } from './when.js';
import { valueKey } from '../../../vendor/controls/l1/value.js';

export function el(tag, cls, host) { const e = document.createElement(tag); if (cls) e.className = cls; if (host) host.append(e); return e; }

// состояние поля файла: «изменено» — не равно умолчанию разметки, «нет в файле», ↺ — вернуть умолчание
export function fileFieldState(f) {
  const ro = !!(f.mk && f.mk.readonly);
  const canReset = f.def !== undefined && !!f.changed && !ro;
  return { changed: !!f.changed, absent: !f.node, canReset, resetValue: f.def, readonly: ro, note: null };
}

export function createFormRender({ host, source }) {
  const root = el('div', 'sform', host);
  root.tabIndex = -1;
  const scroll = bindScroll(root);
  const actions = [];
  const openers = new WeakMap();
  let model = null, sig = null;
  const rows = new Map();                 // ключ поля → { field, ctrl, row, err }
  const keptEditors = new Map();
  const nameEditors = new Map();
  const cards = new Map();                // ключ сущности → карточка
  const collapsed = new Set();            // свёрнутые свитки и сущности — переживают пересборку
  const expandedAdv = new Set();          // свитки с открытым «Ещё»
  const invalid = new Map();              // ключ поля → { ref, params }
  const leasedAll = [];                   // кнопки, поля и вкладки страницы
  let tabs = null, activeTab = null;
  let lang = Lang.current();
  const localized = [];
  const relabel = (paint) => { paint(); if (source.inPlaceLanguage) localized.push(paint); };
  const setLabel = (node, get) => relabel(() => { node.textContent = get(); });
  const stateOf = (f) => (source.state ? source.state(f) : fileFieldState(f));

  const label = (title, fallback) => {
    if (title && title.ref) return t(title.ref);
    return pickTitle(title, lang, fallback);
  };
  const fieldKey = (f) => (f.entity ? f.entity.set.path.join('.') + '#' + (f.entity.set.aot ? f.entity.index : f.entity.name) + '.' + f.key.join('.') : f.path.join('.'));
  const entKey = (set, e) => 'ent:' + set.path.join('.') + '#' + (set.aot ? e.index : e.name);
  const setKey = (set) => 'set:' + set.path.join('.');

  function headerSwitch(children) {
    const field = children.find((item) => item.kind === 'field');
    if (field?.type !== 'bool' || field.mk?.advanced || !visible(field)) return null;
    const raw = field.mk?.title;
    const title = raw === '' || raw?.[lang] === '' ? '' : label(field.title, field.key.join('.'));
    return title === '' || title === t(ST.sectionSwitchTitle, null, 'en') || title === t(ST.sectionSwitchTitle, null, 'ru') ? field : null;
  }

  function switchName(field, groupTitle) {
    return [label(field.title, ''), groupTitle].filter(Boolean).join(' · ') || field.key.join('.');
  }

  // --- строка поля ---
  function fieldRow(f, hostEl, { inHeader = false, switchLabel = '' } = {}) {
    const k = fieldKey(f);
    const row = el('div', inHeader ? 'sform-field sform-field--in-header' : 'sform-field', hostEl);
    const head = el('div', 'sform-field__head', row);
    const dot = el('span', 'sform-field__dot', head);
    const name = el('label', 'sform-field__label', head);
    name.hidden = !!switchLabel;
    const reset = el('button', 'sform-field__reset', head);
    reset.type = 'button';
    reset.textContent = '↺';
    const ctlBox = el('div', 'sform-field__ctl', row);
    const help = el('div', 'sform-field__help', row);
    const note = el('div', 'sform-field__note', row);
    const err = el('div', 'sform-field__err', row);
    const rec = { field: f, ctrl: null, row, err, name, help, note, dot, reset };
    const api = {
      get disabled() { return source.readOnly || stateOf(rec.field).readonly; },
      get lang() { return lang; },
      label,
      switchLabel,
      refOptions: (ref) => (source.refOptions ? source.refOptions(ref) : Promise.resolve(null)),
      pickPath: source.pickPath || null,
      set(v, step) { return source.set(rec.field, v, step); },
      secretEditing(editing) { source.secretEditing?.(k, editing); },
      setVariant(v) { source.setVariant(rec.field, v); },
      setRaw(s) { source.setRaw(rec.field, s); },
      // контрол сам в работе вне своей строки (открыта всплывающая панель)
      engage(on) { rec.popup = !!on; if (rec.syncEngage) rec.syncEngage(); },
      invalid(ref, params) {
        if (ref) invalid.set(k, { ref, params }); else invalid.delete(k);
        paintErr(rec);
      },
    };
    rec.resetAction = bindAction(reset, () => {
      invalid.delete(k); paintErr(rec);
      source.reset(rec.field);
    }, () => !reset.hidden && !source.readOnly && stateOf(rec.field).canReset);
    actions.push(rec.resetAction);
    const plain = () => {
      const text = el('output', '', ctlBox);
      return {
        update(field) { text.textContent = typeof field.value === 'string' ? field.value : literal(field.value, field.type); },
        destroy() { text.remove(); },
      };
    };
    rec.syncControl = (field, update = true) => {
      const readonly = !!source.plainReadonly && stateOf(field).readonly && !source.readOnly;
      if (!rec.ctrl || readonly !== rec.plain) {
        rec.ctrl?.destroy();
        rec.plain = readonly;
        rec.ctrl = readonly ? plain() : makeControl(ctlBox, field, api);
        if (readonly) rec.ctrl.update(field);
      } else if (update) rec.ctrl.update(field);
    };
    const kept = keptEditors.get(k);
    if (kept && f.type === 'secret') {
      keptEditors.delete(k);
      rec.ctrl = kept;
      rec.plain = false;
      kept.attach(ctlBox, f, api);
    }
    rec.syncControl(f);
    rec.extra = source.decorate?.(f, row);
    if (source.engage) watchEngage(rec);
    rows.set(k, rec);
    paintRow(rec);
    return rec;
  }
  // Поле «в работе» — над строкой указатель (мышь, стилус, палец), в ней фокус или у контрола открыта всплывающая панель. Источник решает, что с этим делать
  // (у настроек активности: разметка node_highlight = false — не подсвечивать ноду, пока поле в работе).
  function watchEngage(rec) {
    let over, focused = false, disposed = false;
    const sync = () => {
      if (disposed) return;
      const on = !!over?.size || focused || !!rec.popup || rec.row.contains(document.activeElement);
      if (on === !!rec.engaged) return;
      rec.engaged = on;
      source.engage(rec.field, on);
    };
    const enter = e => { (over ??= new Set()).add(e.pointerId); sync(); };
    const leave = e => { if (over?.delete(e.pointerId) && !over.size) over = null; sync(); };
    const surface = bindControl(null, rec.row, {
      observe: true, pointerenter: enter, pointerleave: leave,
      focusWithin(key, target, boundary) { if (boundary) { focused = !!target; sync(); } },
      reset() { over = null; focused = false; sync(); },
    });
    rec.syncEngage = sync;
    rec.row.addEventListener('pointerenter', enter);
    rec.row.addEventListener('pointerleave', leave);
    rec.row.addEventListener('focusin', sync);
    rec.row.addEventListener('focusout', () => queueMicrotask(sync));
    rec.disengage = () => {
      disposed = true;
      surface?.close();
      if (rec.engaged) source.engage(rec.field, false);
    };
  }
  function paintRow(rec) {
    const f = rec.field;
    const st = stateOf(f);
    rec.name.textContent = label(f.title, f.key.join('.'));
    rec.name.title = f.path.join('.');
    const h = f.help ? label(f.help, '') : '';
    rec.help.textContent = h;
    rec.help.hidden = !h;
    rec.note.textContent = st.note || '';
    rec.note.hidden = !st.note;
    rec.row.toggleAttribute('data-changed', !!st.changed);
    rec.row.toggleAttribute('data-absent', !!st.absent);
    rec.row.toggleAttribute('data-readonly', !!st.readonly);
    rec.dot.title = st.changed ? t(st.changedTitle || ST.changed) : st.absent ? t(ST.absent) : '';
    const canReset = st.canReset && !source.readOnly;
    if (!canReset && !rec.reset.hidden) rec.resetAction.cancel('hide');
    rec.reset.hidden = !canReset;
    rec.reset.title = canReset ? `${t(st.resetLabel || ST.reset)}${st.resetValue !== undefined ? ' · ' + t(st.resetToLabel || ST.resetTo, { value: literal(st.resetValue, f.type) }) : ''}` : '';
    if (f.markupError) { rec.help.hidden = false; rec.help.textContent = t(ST.markupError, { line: f.markupError.line, message: tomlMessage(f.markupError) }); }
    paintErr(rec);
  }
  function paintErr(rec) {
    const e = invalid.get(fieldKey(rec.field));
    rec.err.textContent = e ? (e.text != null ? e.text : t(e.ref, e.params || {})) : '';
    rec.err.hidden = !e;
    rec.row.toggleAttribute('data-invalid', !!e);
  }

  // --- свиток ---
  function fold(k, container, toggle, body, initial) {
    if (!collapsed.has(k) && !collapsed.has('open:' + k) && initial) collapsed.add(k);
    function paint() {
      container.toggleAttribute('data-collapsed', collapsed.has(k));
      toggle.setAttribute('aria-expanded', String(!collapsed.has(k)));
    }
    function setOpen(open) {
      if (open === !collapsed.has(k)) return;
      if (!open) inputPort(body.ownerDocument)?.cancelWithin(body);
      collapsed.delete(open ? k : 'open:' + k);
      collapsed.add(open ? 'open:' + k : k);
      paint();
    }
    openers.set(container, () => setOpen(true));
    actions.push(bindAction(toggle, () => setOpen(collapsed.has(k)), () => true));
    paint();
  }

  function sectionBox(s, hostEl, depth) {
    const k = 'sec:' + s.path.join('.');
    const sec = el('section', 'sform-sec', hostEl);
    sec.dataset.depth = String(depth);
    if (s.kernel) sec.dataset.kernel = '';
    const first = headerSwitch(s.children);
    const title = () => label(s.title, s.path.join('.'));
    const header = first ? el('div', 'sform-sec__bar', sec) : sec;
    const hdr = el('button', 'sform-sec__head', header);
    hdr.type = 'button';
    el('span', 'sform-sec__chev', hdr).textContent = '▸';
    setLabel(el('span', 'sform-sec__title', hdr), title);
    if (first) fieldRow(first, header, { inHeader: true, switchLabel: switchName(first, title()) });
    if (s.help) setLabel(el('div', 'sform-sec__help', sec), () => label(s.help, ''));
    const body = el('div', 'sform-sec__body', sec);
    fold(k, sec, hdr, body, s.collapsed);
    renderChildren(s.children, body, depth + 1, k, first);
    return sec;
  }

  // --- набор сущностей ---
  const ops = () => (source.readOnly ? null : source.entities || null);
  // DOM переключает details сам. Дополнительный указатель меняет тот же
  // open, а закрытие сразу снимает все нажатия внутри скрытой части.
  function disclosure(details, summary, contents, update) {
    const sync = () => {
      update?.(details.open);
      if (!details.open) inputPort(details.ownerDocument)?.cancelWithin(contents);
    };
    actions.push(bindAction(summary, e => {
      if (pointerKey(e)) { details.open = !details.open; sync(); }
    }, () => true));
    details.addEventListener('toggle', () => { if (details.isConnected) sync(); });
  }

  function entitiesBox(set, hostEl, depth) {
    const box = el('section', 'sform-ents', hostEl);
    cards.set(setKey(set), box);
    box.dataset.depth = String(depth);
    const hdr = el('div', 'sform-ents__head', box);
    el('span', 'sform-ents__title', hdr).textContent = label(set.title, set.path.join('.'));
    if (set.help) el('div', 'sform-sec__help', box).textContent = label(set.help, '');
    const list = el('div', 'sform-ents__list', box);
    if (set.status) {
      const text = set.status.ref === 'catalogUnavailable' ? t(ST.catalogUnavailable) : label(set.status, '');
      el('div', 'sform-ents__empty', list).textContent = text;
    } else if (!set.entities.length && !set.mk?.presets) el('div', 'sform-ents__empty', list).textContent = t(ST.empty);
    const itemName = set.item ? label(set.item, '') : '';
    for (const e of set.entities) entityCard(set, e, list);
    const o = set.managed || set.writable === false ? null : ops();
    if (o && o.add) {
      const bar = el('div', 'sform-ents__bar', box);
      cards.set(setKey(set), bar);
      const add = Button.lease();
      add.mount(bar, { label: label(set.mk?.add_title, itemName ? t(ST.add, { item: itemName }) : t(ST.addPlain)), variant: 'ghost', onClick: event => {
        const cs = freshSet(set);
        if (!cs) return;
        if (cs.aot) { o.add(cs); return; }
        askName(bar, setKey(set), cs, null, pointerKey(event), (name, preset, useDefault) => {
          const s2 = freshSet(set);
          if (s2) o.add(s2, name, preset, useDefault);
        });
      } });
      leasedAll.push({ c: add, Ctor: Button });
      if (nameEditors.has(setKey(set))) bar.append(nameEditors.get(setKey(set)).node);
    }
  }
  function entityCard(set, e, hostEl) {
    const k = entKey(set, e);
    const card = el('div', 'sform-ent', hostEl);
    cards.set(k, card);
    const first = headerSwitch(e.fields);
    const hdr = el('div', first ? 'sform-ent__head sform-ent__head--switch' : 'sform-ent__head', card);
    const toggle = el('button', 'sform-ent__toggle', hdr);
    toggle.type = 'button';
    el('span', 'sform-sec__chev', toggle).textContent = '▸';
    // подпись сущности: поле label разметки; у массива таблиц без него — поле name, если есть
    const lk = set.label || (set.aot && e.fields.some((f) => f.key.join('.') === 'name') ? 'name' : null);
    const lf = lk && e.fields.find((f) => f.key.join('.') === lk);
    const fallback = set.aot ? (lf && lf.value ? String(lf.value) : '#' + (e.index + 1)) : e.name;
    const title = label(e.record?.title, fallback);
    el('span', 'sform-ent__name', toggle).textContent = set.mk?.numbered ? (e.index + 1) + '. ' + title : title;
    if (!set.aot && lf && lf.value) el('span', 'sform-ent__label', toggle).textContent = String(lf.value);
    const toolsEl = el('div', 'sform-ent__tools', hdr);
    const fields = e.fields.filter((f) => visible(f));
    const inHeader = (f) => f === first || f.mk?.in_header;
    for (const f of fields) if (inHeader(f)) fieldRow(f, toolsEl,
      { inHeader: true, switchLabel: f === first ? switchName(f, title) : '' });
    const o = set.managed || set.writable === false ? null : ops();
    if (o) {
      let actions = toolsEl;
      if (set.mk?.presets) {
        const menu = el('details', 'sform-ent__menu', toolsEl);
        const summary = el('summary', '', menu);
        summary.textContent = '⋯';
        summary.setAttribute('aria-label', t(ST.entryActions));
        actions = el('div', 'sform-ent__actions', menu);
        disclosure(menu, summary, actions);
      }
      const mk = (lbl, fn) => { const b = Button.lease(); b.mount(actions, { label: t(lbl), variant: 'ghost', onClick: fn }); leasedAll.push({ c: b, Ctor: Button }); };
      // действия — над сущностью из ТЕКУЩЕЙ модели: карточка могла пережить правки значений без пересборки
      const act = fn => event => { const [cs, ce] = freshEntity(set, e); if (cs && ce) fn(cs, ce, pointerKey(event)); };
      if (!set.aot && e.canCopy !== false && o.rename) mk(ST.rename, act((cs, ce, pointer) => askName(toolsEl, k, cs, ce.name, pointer, (n) => {
        const [s2, e2] = freshEntity(set, e);
        if (e2 && e2.canCopy !== false) o.rename(s2, e2, n);
      })));
      if (e.canCopy !== false && o.duplicate) mk(ST.duplicate, act((cs, ce) => {
        if (cs.aot) { o.duplicate(cs, ce); return; }
        let n = ce.name + '_2', i = 2;
        while (cs.entities.some((x) => x.name === n)) n = `${ce.name}_${++i}`;
        o.duplicate(cs, ce, n);
      }));
      if (o.remove) mk(ST.remove, act((cs, ce) => o.remove(cs, ce)));
    }
    if (nameEditors.has(k)) toolsEl.append(nameEditors.get(k).node);
    const body = el('div', 'sform-ent__body', card);
    if (e.record?.description) el('div', 'sform-ent__summary', body).textContent = label(e.record.description, '');
    if (e.record?.note) el('div', 'sform-ent__summary', body).textContent = label(e.record.note, '');
    if (e.record?.status) el('div', 'sform-ent__summary sform-note--err', body).textContent = label(e.record.status, '');
    const presets = set.mk?.presets;
    const type = presets && matchingPreset(set, e);
    if (presets) {
      const row = el('div', 'sform-field', body);
      el('span', 'sform-field__label', el('div', 'sform-field__head', row)).textContent = label(set.mk.preset_title, '');
      const select = Select.lease();
      select.mount(el('div', 'sform-field__ctl', row), { options: Object.entries(presets).map(([id, p]) =>
        ({ value: id, label: label(p.title, id) })), value: type, placeholder: t(ST.customType),
        disabled: !o?.preset || e.canCopy === false, onChange(id) {
          const [current, entity] = freshEntity(set, e);
          if (entity && id !== matchingPreset(current, entity)) o.preset(current, entity, presets[id]);
        } });
      leasedAll.push({ c: select, Ctor: Select });
    }
    const primary = (type && presets[type].primary) || set.mk?.primary;
    const advanced = [];
    for (const f of fields) {
      if (inHeader(f)) continue;
      if (primary ? !primary.includes(f.fieldName) : f.mk?.advanced) advanced.push(f);
      else fieldRow(f, body);
    }
    if (advanced.length) {
      const more = el('details', 'sform-ent__advanced', body);
      more.open = expandedAdv.has(k);
      const summary = el('summary', '', more);
      summary.textContent = t(ST.advancedFields);
      const fieldsBox = el('div', '', more);
      disclosure(more, summary, fieldsBox, open => {
        if (open) expandedAdv.add(k); else expandedAdv.delete(k);
      });
      for (const f of advanced) fieldRow(f, fieldsBox);
    }
    for (const child of e.children || []) if (visible(child)) entitiesBox(child, body, 1);
    fold(k, card, toggle, body, set.mk?.collapsed_items);
  }
  const freshSet = (set) => (model && model.ok ? model.sets.get(set.path.join('.')) || null : null);
  function freshEntity(set, e) {
    const cs = freshSet(set);
    if (!cs) return [null, null];
    return [cs, cs.aot ? cs.entities[e.index] || null : cs.entities.find((x) => x.name === e.name) || null];
  }
  function closeName(key) {
    nameEditors.get(key)?.destroy();
    nameEditors.delete(key);
  }
  function askName(host, key, set, initial, pointer, submit) {
    // Другая карточка того же указателя заменяет его прежний редактор.
    // Редактор соседнего указателя сохраняет собственное поле и черновик.
    for (const [other, editor] of nameEditors) {
      if (other !== key && editor.pointer === pointer) closeName(other);
    }
    if (!nameEditors.has(key)) {
      const canSelectDefault = set.mk?.default_ref && !set.entities.length && !model.data[set.mk.default_ref];
      const editor = entityNameEditor({ initial, getSet: () => freshSet(set), label,
        canSelectDefault, submit, close: () => closeName(key) });
      nameEditors.set(key, { ...editor, pointer });
      host.append(editor.node);
    }
    nameEditors.get(key).focus(pointer);
  }

  // поле видно: when
  function visible(f) {
    const entity = f.entity || f.parentEntity;
    if (f.mk?.when) {
      if (entity?.record?.hidden) return false;
      try { if (!evalWhen(String(f.mk.when), model.data, entity?.scope)) return false; } catch (e) { /* плохое выражение — показываем */ }
    }
    return true;
  }

  function renderChildren(children, hostEl, depth, secKey, alreadyShown = null) {
    const adv = [];
    for (const c of children) {
      if (c === alreadyShown) continue;
      if (c.kind === 'field') {
        if (!visible(c)) continue;
        if (c.mk && c.mk.advanced) { adv.push(c); continue; }
        fieldRow(c, hostEl);
      } else if (c.kind === 'section') {
        if (c.advanced && !expandedAdv.has(secKey)) { adv.push(c); continue; }
        sectionBox(c, hostEl, depth);
      } else if (c.kind === 'entities' && visible(c)) entitiesBox(c, hostEl, depth);
    }
    if (!adv.length) return;
    if (expandedAdv.has(secKey)) {
      for (const c of adv) { if (c.kind === 'field') fieldRow(c, hostEl); else sectionBox(c, hostEl, depth); }
      return;
    }
    const more = Button.lease();
    const moreLabel = () => `${t(ST.more)} (${adv.length})`;
    more.mount(hostEl, { label: moreLabel(), variant: 'ghost', onClick: () => { expandedAdv.add(secKey); render(); } });
    if (source.inPlaceLanguage) localized.push(() => more.update({ label: moreLabel() }));
    leasedAll.push({ c: more, Ctor: Button });
  }

  // --- переход к полю ---
  function reveal(key) {
    // Уже смонтированная панель тоже может быть скрыта. Сначала
    // показываем вкладку, затем ищем адресата в её актуальных строках.
    if (tabs && model?.ok) {
      const has = list => list.some(c => (c.kind === 'field' && fieldKey(c) === key) || (c.kind === 'section' && has(c.children))
        || (c.kind === 'entities' && (setKey(c) === key || c.entities.some(e => entKey(c, e) === key ||
          e.fields.some(f => fieldKey(f) === key) || has(e.children || [])))));
      const tab = tabList(model).find(tb => has(tabChildren(model, tb.id)));
      if (tab && tab.id !== activeTab) {
        tabs.setActive(tab.id);
        activeTab = tab.id;
      }
    }
    const target = rows.get(key)?.row || cards.get(key);
    if (!target) return null;
    for (let p = target.parentElement; p && p !== root; p = p.parentElement) {
      if (p.tagName === 'DETAILS') p.open = true;
      openers.get(p)?.();
    }
    return target;
  }
  // прокрутить к полю, мигнуть, фокус (поиск, ошибка)
  function focusField(key, pointer = null) {
    const target = reveal(key);
    if (!target) return;
    target.scrollIntoView({ block: 'center' });
    target.classList.remove('sform-field--flash'); void target.offsetWidth; target.classList.add('sform-field--flash');
    const r = rows.get(key);
    if (r && r.ctrl.focus) r.ctrl.focus(pointer);
  }
  // подсветить, пока держат (наведение на строку сводки)
  let lit = null;
  function highlight(key) {
    if (lit) { lit.classList.remove('sform-hl'); lit = null; }
    if (!key) return;
    const target = reveal(key);
    if (!target) return;
    target.classList.add('sform-hl');
    lit = target;
    target.scrollIntoView({ block: 'nearest' });
  }

  // --- страница ---
  function clear(keep = false) {
    localized.length = 0;
    for (const action of actions.splice(0)) action.close();
    for (const [k, r] of rows) {
      r.disengage?.(); r.extra?.destroy();
      if (keep && r.ctrl.keepEditor) keptEditors.set(k, r.ctrl);
      else r.ctrl.destroy();
    }
    rows.clear(); cards.clear();
    for (const x of leasedAll.splice(0)) x.Ctor.release(x.c);
    if (tabs) { Tabs.release(tabs); tabs = null; }
    lit = null;
    root.replaceChildren();
  }
  function render() {
    const top = root.scrollTop;
    // фокус был в форме (кнопка «Добавить», поле) — после пересборки остаётся в ней: Ctrl+S, Ctrl+/ и Ctrl+Z работают
    const focused = document.activeElement;
    const hadFocus = root.contains(focused);
    clear(model?.ok);
    if (!model || !model.ok) {
      for (const key of nameEditors.keys()) closeName(key);
      const box = el('div', 'sform-error', root);
      root.scrollTop = 0;
      if (source.error) source.error(box, model && model.error, (c) => leasedAll.push(c));
      return;
    }
    const page = model.page;
    const head = el('div', 'sform-head', root);
    const cleanup = source.head?.(head, c => leasedAll.push(c));
    if (cleanup) actions.push({ close: cleanup });
    if (page.help) setLabel(el('div', 'sform-head__help', head), () => label(page.help, ''));
    for (const e of model.errors) setLabel(el('div', 'sform-note sform-note--err', head), () => t(ST.markupError, { line: e.line, message: tomlMessage(e) }));
    if (!head.childNodes.length) head.remove();

    const tops = page.children;
    if (page.tabs.length) {
      const list = tabList(model);
      tabs = Tabs.lease();
      const box = el('div', 'sform-tabs', root);
      if (!activeTab || !list.some((x) => x.id === activeTab)) activeTab = list[0].id;
      tabs.mount(box, {
        tabs: list.map((x) => ({ id: x.id, label: label(x.title, x.id) })),
        active: activeTab,
        // панель собирается при первом показе — из модели на этот момент (не на момент сборки страницы)
        renderPanel: (id, pnl) => renderChildren(tabChildren(model, id), pnl, 0, 'tab:' + id),
        onSelect: (id) => { activeTab = id; },
      });
      renderChildren(tops.filter((c) => c.kind === 'section' && c.kernel), el('div', 'sform-tail', root), 0, 'tail');
    } else {
      renderChildren(tops, el('div', 'sform-body', root), 0, '');
    }
    for (const editor of keptEditors.values()) {
      if (editor.keepEditor) source.secretInvalidated?.();
      editor.destroy();
    }
    keptEditors.clear();
    for (const [key, editor] of nameEditors) if (!editor.node.isConnected) closeName(key);
    root.scrollTop = top;
    if (hadFocus && !root.contains(document.activeElement)) {
      (root.contains(focused) ? focused : root).focus({ preventScroll: true });
    }
  }
  // вкладки: из шапки; секции без вкладки — во вкладку «Общее» первой; секции ядра — под вкладками
  const GENERAL = '\u0000general';
  function tabChildren(m, id) {
    const ids = new Set(m.page.tabs.map((x) => x.id));
    return m.page.children.filter((c) => !(c.kind === 'section' && c.kernel) && (id === GENERAL ? !(c.tab && ids.has(c.tab)) : c.tab === id));
  }
  function tabList(m) {
    const general = tabChildren(m, GENERAL).length ? [{ id: GENERAL, title: { ref: ST.general } }] : [];
    return [...general, ...m.page.tabs];
  }

  // структура страницы: если та же — поля обновляются на месте
  function signature(m) {
    if (!m || !m.ok) return 'err:' + (m && m.error ? m.error.line + m.error.code : '');
    const parts = [];
    const headerKey = (children) => {
      const field = headerSwitch(children);
      return field ? fieldKey(field) : '';
    };
    (function walk(list) {
      for (const c of list) {
        if (c.kind === 'field') parts.push('f' + c.path.join('.') + ':' + c.type + (stateOf(c).absent ? '-' : '') + (visible(c) ? '' : 'h'));
        else if (c.kind === 'section') { parts.push(valueKey(['section', c.path, headerKey(c.children)])); walk(c.children); }
        else if (c.kind === 'entities') {
          parts.push(valueKey(['entities', c.path, visible(c), c.status, c.writable]));
          for (const e of c.entities) {
            const record = e.record;
            parts.push(valueKey([e.name ?? e.index, e.canCopy, record?.title, record?.description, record?.note, record?.status, headerKey(e.fields),
              c.mk?.presets ? matchingPreset(c, e) : null, c.label ? e.fields.find((f) => f.key.join('.') === c.label)?.value : null]));
            for (const f of e.fields) parts.push('f' + f.key.join('.') + (f.node ? '' : '-') + (visible(f) ? '' : 'h'));
            walk(e.children || []);
          }
        }
      }
    })(m.page.children);
    return parts.join('|') + '|' + m.errors.length + '|' + (source.inPlaceLanguage ? '' : lang) + '|' + !!source.readOnly;
  }
  function updateField(f) {
    if (!f) return;
    const r = rows.get(fieldKey(f));
    if (!r) return;
    r.field = f;
    r.syncControl(f, !source.preserveControl?.(f, r.row));
    paintRow(r);
    r.extra?.update(f);
  }
  function setModel(m, force) {
    model = m;
    const s = signature(m);
    if (force || s !== sig) { sig = s; render(); return; }
    // та же структура: новые значения — в те же контролы
    for (const f of m.fields.values()) updateField(f);
    for (const set of m.sets.values()) for (const e of set.entities) for (const f of e.fields) updateField(f);
  }
  const offLang = Lang.watch(() => {
    lang = Lang.current();
    if (!model) return;
    setModel(model, !source.inPlaceLanguage);
    for (const paint of localized) paint();
    if (tabs && source.inPlaceLanguage) tabs.update({ tabs: tabList(model).map(x => ({ id: x.id, label: label(x.title, x.id) })) });
  });

  return {
    root, invalid, label, fieldKey, entKey, tabList, tabChildren,
    get model() { return model; },
    setModel, updateField, focusField, highlight,
    focus(key) { if (key == null) root.focus({preventScroll: true}); else scroll?.focus(key); },
    rerender() { if (model) setModel(model, true); },
    paintInvalid(key) { const r = rows.get(key); if (r) paintErr(r); },
    destroy() {
      for (const key of nameEditors.keys()) closeName(key);
      offLang(); clear(); scroll?.close(); root.remove();
    },
  };
}
