// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КОНТРОЛЫ ПОЛЕЙ ФОРМЫ НАСТРОЕК по типам.

   Реестр типов: тип → фабрика (host, field, api) → { update(field), destroy(), focus?() }. Новый тип — одна запись
   registerType(name, factory). Неизвестный тип — raw (фрагмент TOML).

   api: set(value) — записать значение (правка текста файла); setRaw(text) — заменить значение фрагментом TOML как есть;
   setVariant(value) — сменить вариант вместе с его полями;
   invalid(ref | null, params) — ошибка значения у поля; disabled — только чтение; lang — язык интерфейса;
   label(title, fallback) — подпись; refOptions(ref) → варианты текущей формы или Promise с вариантами владельца.

   Текстовые поля пишут значение при уходе из поля и по Enter (а не на каждую букву): одна правка — один шаг отмены. */

import { pointerKey } from '../../../vendor/controls/l1/input.js';
import { Toggle } from '../../../vendor/controls/l4/toggle.js';
import { TextField } from '../../../vendor/controls/l4/textfield.js';
import { TextArea } from '../../../vendor/controls/l4/textarea.js';
import { Slider } from '../../../vendor/controls/l4/slider.js';
import { Select } from '../../../vendor/controls/l4/select.js';
import { Chip } from '../../../vendor/controls/l4/chip.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { ColorPicker } from '../../../vendor/controls/l4/color_picker.js';
import { t } from '../../core/lang/index.js';
import { Bus } from '../../core/bus.js';
import { settingsTexts as ST } from './texts.js';
import { parseSize, parseDuration, formatSize, formatDuration } from './units.js';
import { parse } from './toml-cst.js';
import { sameValue } from './model.js';

const TYPES = new Map();
export function registerType(name, factory) { TYPES.set(name, factory); }
export function makeControl(host, field, api) {
  const f = TYPES.get(field.type) || TYPES.get('raw');
  return f(host, field, api);
}

// --- общее ---
const box = (host, cls) => { const d = document.createElement('div'); d.className = cls; host.append(d); return d; };
function leased(kind, Ctor, host, opts) { const c = Ctor.lease(); c.mount(host, opts); return { c, kind, Ctor }; }
function free(list) { for (const x of list) x.Ctor.release(x.c); list.length = 0; }   // release сам снимает и чистит
const mkOf = (field) => field.mk || {};

// --- bool ---
registerType('bool', (host, field, api) => {
  const tg = leased('toggle', Toggle, host, { checked: !!field.value, disabled: api.disabled, onToggle: (v) => api.set(v) });
  const node = tg.c.node;
  if (api.switchLabel) {
    node.setAttribute('role', 'switch');
    node.setAttribute('aria-label', api.switchLabel);
    node.setAttribute('aria-checked', String(!!field.value));
  }
  return {
    update(f) {
      tg.c.update({ checked: !!f.value, disabled: api.disabled });
      if (api.switchLabel) node.setAttribute('aria-checked', String(!!f.value));
    },
    destroy() {
      if (api.switchLabel) for (const name of ['role', 'aria-label', 'aria-checked']) node.removeAttribute(name);
      free([tg]);
    },
    focus(key) { tg.c.focus(key); },
  };
});

// --- числа: поле + слайдер (при min и max; scale = "log" — по логарифму) ---
function numberControl(host, field, api) {
  const all = [];
  const mk = mkOf(field);
  const isInt = field.type === 'int';
  const wrap = box(host, 'sform-num');
  const hasRange = typeof mk.min === 'number' && typeof mk.max === 'number' && mk.max > mk.min;
  const log = hasRange && mk.scale === 'log' && mk.min > 0;
  const toS = (v) => (log ? Math.log(v) : v);
  const fromS = (s) => { let v = log ? Math.exp(s) : s; if (isInt) v = Math.round(v); else if (mk.step) v = Math.round(v / mk.step) * mk.step; return +(+v).toFixed(10); };
  const show = (v) => (typeof v === 'number' ? String(v).replace('.', api.lang === 'ru' ? ',' : '.') : '');
  let cur = field;
  function check(v) {
    if (typeof v !== 'number' || !Number.isFinite(v)) return [ST['bad.number']];
    if (isInt && !Number.isInteger(v)) return [ST['bad.int']];
    if (typeof mk.min === 'number' && v < mk.min) return [ST['bad.min'], { min: show(mk.min) }];
    if (typeof mk.max === 'number' && v > mk.max) return [ST['bad.max'], { max: show(mk.max) }];
    return null;
  }
  function commit(s) {
    const v = Number(String(s).trim().replace(',', '.').replace(/\s|_/g, ''));
    const bad = String(s).trim() === '' ? [ST['bad.number']] : check(v);
    if (bad) { tf.c.update({ invalid: true }); api.invalid(bad[0], bad[1]); return; }
    tf.c.update({ invalid: false }); api.invalid(null);
    if (!sameValue(v, cur.value) || !cur.node) api.set(v);
  }
  const tf = leased('textfield', TextField, wrap, { value: show(field.value), disabled: api.disabled, onChange: commit, onEnter: commit });
  all.push(tf);
  let sl = null;
  if (hasRange) {
    sl = leased('slider', Slider, wrap, {
      min: toS(mk.min), max: toS(mk.max), step: log ? (toS(mk.max) - toS(mk.min)) / 200 : (mk.step || (isInt ? 1 : (mk.max - mk.min) / 100)),
      value: toS(typeof field.value === 'number' ? field.value : mk.min), disabled: api.disabled,
      onInput: (s) => tf.c.update({ value: show(fromS(s)) }),
      onChange: (s) => commit(String(fromS(s))),
    });
    all.push(sl);
  }
  return {
    update(f) {
      cur = f;
      tf.c.update({ value: show(f.value), disabled: api.disabled });
      if (sl && typeof f.value === 'number') sl.c.update({ value: toS(Math.min(mk.max, Math.max(mk.min, f.value))), disabled: api.disabled });
    },
    destroy() { free(all); },
    focus(key) { tf.c.focus(key); },
  };
}
registerType('int', numberControl);
registerType('float', numberControl);
registerType('percent', numberControl);

// --- перечисление ---
registerType('enum', (host, field, api) => {
  const all = [];
  const mk = mkOf(field);
  const options = () => (mk.values || []).map((v) => ({ value: v, label: (mk.labels && mk.labels[v] && api.label(mk.labels[v], String(v))) || String(v) }));
  const sel = leased('select', Select, host, { options: options(), value: field.value, disabled: api.disabled, onChange: (v) => { if (!sameValue(v, cur.value) || !cur.node) api.set(v); } });
  all.push(sel);
  let cur = field;
  return { update(f) { cur = f; sel.c.update({ options: options(), value: f.value, disabled: api.disabled }); }, destroy() { free(all); }, focus(key) { sel.c.focus(key); } };
});

// --- вариант: как перечисление, но смена тянет за собой поля варианта (edit.setVariant) ---
registerType('variant', (host, field, api) => {
  const all = [];
  const mk = mkOf(field);
  let cur = field;
  const options = () => (mk.values || []).map((v) => ({ value: v, label: (mk.labels && mk.labels[v] && api.label(mk.labels[v], String(v))) || String(v) }));
  const sel = leased('select', Select, host, { options: options(), value: field.value, disabled: api.disabled, onChange: (v) => { if (v !== cur.value) api.setVariant(v); } });
  all.push(sel);
  return { update(f) { cur = f; sel.c.update({ options: options(), value: f.value, disabled: api.disabled }); }, destroy() { free(all); }, focus(key) { sel.c.focus(key); } };
});

// --- строка ---
function stringControl(host, field, api, { password = false } = {}) {
  const all = [];
  const mk = mkOf(field);
  let cur = field;
  function commit(s) {
    if (mk.pattern) { let ok = true; try { ok = new RegExp('^(?:' + mk.pattern + ')$').test(s); } catch (e) { ok = true; } if (!ok) { tf.c.update({ invalid: true }); api.invalid(ST['bad.pattern']); return; } }
    tf.c.update({ invalid: false }); api.invalid(null);
    if (s !== cur.value || !cur.node) api.set(s);
  }
  const tf = leased('textfield', TextField, host, { value: field.value ?? '', placeholder: mk.placeholder ? api.label(mk.placeholder, '') : '', maxLength: mk.max_len, disabled: api.disabled, onChange: commit, onEnter: commit });
  if (password) tf.c.input.type = 'password';
  all.push(tf);
  return { update(f) { cur = f; tf.c.update({ value: f.value ?? '', disabled: api.disabled }); }, destroy() { tf.c.input.type = 'text'; free(all); }, focus(key) { tf.c.focus(key); } };
}
registerType('string', (h, f, a) => stringControl(h, f, a));

// --- путь: поле + «выбрать…» (дерево файлов на стороне ядра: рабочая папка и диски) ---
registerType('path', (host, field, api) => {
  const mk = mkOf(field);
  const inner = stringControl(host, field, api);
  if (!api.pickPath) return inner;
  let picker;
  const btn = leased('button', Button, host, { label: t(ST.pick), variant: 'ghost', disabled: api.disabled,
    async onClick(e) {
      if (picker) return;
      picker = new AbortController();
      try {
        const v = await api.pickPath(mk.kind === 'dir' ? 'dir' : 'file', btn.c.node, pointerKey(e), picker.signal);
        if (v != null && !picker.signal.aborted && !api.disabled) api.set(v);
      } finally { picker = null; }
    } });
  return {
    update(f) {
      if (api.disabled) picker?.abort();
      inner.update(f);
      btn.c.update({ disabled: api.disabled });
    },
    destroy() { picker?.abort(); inner.destroy(); free([btn]); },
    focus(key) { inner.focus(key); },
  };
});

// --- многострочный текст ---
registerType('text', (host, field, api) => {
  const all = [];
  let cur = field;
  const presets = (mkOf(field).presets || []).filter((p) => typeof p.text === 'string');
  const commit = (s) => { if (s !== cur.value || !cur.node) api.set(s); };
  const ta = leased('textarea', TextArea, host, { value: field.value ?? '', minRows: 3, maxRows: 14, disabled: api.disabled,
    ...(field.sparse || presets.length ? { onInput: commit } : { onChange: commit }) });
  all.push(ta);
  let select, help;
  if (presets.length) {
    select = leased('select', Select, host, { value: null, disabled: api.disabled, placeholder: t(ST.insertPreset),
      options: presets.map((p, i) => ({ value: i, label: api.label(p.title, '') })),
      onChange(i) {
        const preset = presets[i];
        if (!preset) return;
        help.textContent = api.label(preset.help, '');
        help.hidden = !help.textContent;
        api.set(preset.text, true);
        select.c.update({ value: null });
      } });
    all.push(select);
    help = box(host, 'sform-preset-help');
    help.hidden = true;
  }
  return {
    update(f) {
      cur = f;
      ta.c.update({ value: f.value ?? '', disabled: api.disabled });
      if (select) select.c.update({ disabled: api.disabled });
    },
    destroy() { free(all); },
    focus(key) { ta.c.focus(key); },
  };
});

// --- размер и длительность: умное поле («128 мб», «1,5 ч») ---
function unitControl(kind) {
  return (host, field, api) => {
    const all = [];
    const mk = mkOf(field);
    const unit = mk.unit || (kind === 'size' ? 'B' : 's');
    const name = (u) => t(ST['u.' + u]);
    const show = (v) => (kind === 'size' ? formatSize(v, unit, api.lang, name) : formatDuration(v, unit, api.lang, name));
    let cur = field;
    function commit(s) {
      const v = kind === 'size' ? parseSize(s, unit) : parseDuration(s, unit);
      let bad = v == null ? [ST[kind === 'size' ? 'bad.size' : 'bad.duration']] : null;
      if (!bad && typeof mk.min === 'number' && v < mk.min) bad = [ST['bad.min'], { min: show(mk.min) }];
      if (!bad && typeof mk.max === 'number' && v > mk.max) bad = [ST['bad.max'], { max: show(mk.max) }];
      if (bad) { tf.c.update({ invalid: true }); api.invalid(bad[0], bad[1]); return; }
      tf.c.update({ invalid: false, value: show(v) }); api.invalid(null);
      if (!sameValue(v, cur.value) || !cur.node) api.set(v);
    }
    const tf = leased('textfield', TextField, host, { value: show(field.value), disabled: api.disabled, onChange: commit, onEnter: commit });
    tf.c.node.title = `${field.value} ${name(unit)}`;
    all.push(tf);
    return { update(f) { cur = f; tf.c.update({ value: show(f.value), disabled: api.disabled }); tf.c.node.title = `${f.value} ${name(unit)}`; }, destroy() { free(all); }, focus(key) { tf.c.focus(key); } };
  };
}
registerType('size', unitControl('size'));
registerType('duration', unitControl('duration'));

// --- цвет ---
registerType('color', (host, field, api) => {
  const all = [];
  let cur = field;
  const ok = (v) => typeof v === 'string' && /^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(v);
  // панель палитры открыта — поле «в работе» (панель живёт в body, вне строки поля; onOpen / onClose — Л-32)
  const cp = leased('cpick', ColorPicker, host, { value: ok(field.value) ? field.value : '#808080', disabled: api.disabled,
    onOpen: () => api.engage(true), onClose: () => api.engage(false),
    onChange: (hex) => { if (String(hex).toUpperCase() !== String(cur.value).toUpperCase() || !cur.node) api.set(hex); } });
  all.push(cp);
  return { update(f) { cur = f; cp.c.update({ value: ok(f.value) ? f.value : '#808080', disabled: api.disabled }); }, destroy() { free(all); } };
});

// --- список простых значений: чипы ---
registerType('list', (host, field, api) => {
  const all = [], chips = [];
  const mk = mkOf(field);
  const wrap = box(host, 'sform-list');
  const row = box(wrap, 'sform-list__chips');
  let cur = field;
  const asItem = (s) => {
    const it = mk.item || (Array.isArray(cur.value) && cur.value.length ? typeof cur.value[0] : 'string');
    if (it === 'int' || it === 'float' || it === 'number') { const v = Number(String(s).replace(',', '.')); return Number.isFinite(v) ? v : null; }
    return s;
  };
  function paint() {
    free(chips);
    const list = Array.isArray(cur.value) ? cur.value : [];
    list.forEach((v, i) => {
      chips.push(leased('chip', Chip, row, { label: String(v), closable: !api.disabled, onClose: () => api.set(list.filter((_, k) => k !== i)) }));
    });
  }
  const tf = leased('textfield', TextField, wrap, { value: '', placeholder: t(ST.listAdd) + '…', disabled: api.disabled,
    onEnter: (s) => {
      const v = asItem(s.trim());
      if (s.trim() === '' || v == null) return;
      const list = Array.isArray(cur.value) ? cur.value : [];
      if (mk.unique && list.some((x) => sameValue(x, v))) return;
      tf.c.input.value = '';
      api.set([...list, v]);
    } });
  all.push(tf);
  paint();
  return { update(f) { cur = f; paint(); tf.c.update({ disabled: api.disabled }); }, destroy() { free(chips); free(all); } };
});

// --- ссылка на активность (вкладки настроек активности; письмо budget_control 02.11): значение — id активности;
// «Показать» — перелёт и выделение (шина 'open'), «Настройки…» — окно её вкладок (шина 'activitySettings').
// Править тут нечего: модуль сам решает, на кого ссылаться. ---
registerType('activity', (host, field, api) => {
  const all = [];
  const wrap = box(host, 'sform-activity');
  const label = document.createElement('span');
  label.className = 'sform-activity__id';
  wrap.append(label);
  let cur = field;
  const id = () => (typeof cur.value === 'string' && cur.value ? cur.value : null);
  all.push(leased('button', Button, wrap, { label: t(ST.activityShow), variant: 'ghost',
    onClick: () => { if (id()) Bus.emit('open', { kind: 'activity', id: id() }, 'settings'); } }));
  all.push(leased('button', Button, wrap, { label: t(ST.activitySettings), variant: 'ghost',
    onClick: () => { if (id()) Bus.emit('activitySettings', { id: id() }, 'settings'); } }));
  function paint() {
    label.textContent = id() || t(ST.activityNone);
    for (const b of all) b.c.update({ disabled: !id() });
  }
  paint();
  return { update(f) { cur = f; paint(); }, destroy() { free(all); } };
});

// --- секрет: значение не показывается никогда ---
registerType('secret', (host, field, api) => {
  const wrap = box(host, 'sform-secret');
  const state = document.createElement('span');
  state.className = 'sform-secret__state';
  wrap.append(state);
  const actions = box(wrap, 'sform-secret__actions');
  let cur = field, editor = null, submitButton = null, busy = false, disposed = false;
  const buttons = [];
  function button(label, onClick, variant = 'ghost') {
    const b = leased('button', Button, actions, { label, variant, onClick });
    buttons.push(b);
    return b.c;
  }
  function stopEdit() {
    if (!editor) return;
    editor.c.input.removeEventListener('keydown', onKey);
    editor.c.input.value = '';
    editor.c.input.removeAttribute('autocomplete');
    editor.c.input.removeAttribute('aria-label');
    editor.c.input.type = 'text';
    free([editor]);
    editor = submitButton = null;
    wrap.removeAttribute('data-editing');
    api.secretEditing(false);
  }
  function idle(message) {
    free(buttons);
    state.textContent = message || (cur.value ? t(ST.secretSet) + ' •••' : t(ST.secretEmpty));
    state.title = t(ST.secretNote);
    if (busy || api.disabled) return;
    button(t(ST.secretOpen), startEdit);
    if (cur.value) button(t(ST.secretClear), () => send(''));
  }
  async function send(value) {
    if (busy || api.disabled) return;
    const owner = cur.binding, creating = !!cur.newOwner;
    busy = true;
    stopEdit();
    idle(t(ST.secretWriting));
    let ok = false, problem = '';
    try { ok = (await api.set(value, text => { problem = text; })) !== false; }
    finally {
      busy = false;
      if (!disposed) idle(!creating && owner !== cur.binding ? t(ST.secretOwnerChanged) : ok ? null : problem || t(ST.secretRetry));
    }
  }
  function submit() {
    if (editor?.c.input.value) send(editor.c.input.value);
  }
  function cancel() { stopEdit(); idle(); }
  function onKey(e) {
    if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); cancel(); }
  }
  function startEdit(event) {
    free(buttons);
    const label = api.label(cur.mk?.submit_title, t(ST.secretWrite));
    state.textContent = t(cur.newOwner ? ST.secretWithCardHint : ST.secretHint, { button: label });
    state.removeAttribute('title');
    wrap.setAttribute('data-editing', '');
    editor = leased('textfield', TextField, wrap, { value: '', onEnter: submit, onKey,
      onInput: (s) => submitButton?.update({ disabled: !s }) });
    editor.c.input.type = 'password';
    editor.c.input.autocomplete = 'new-password';
    editor.c.input.setAttribute('aria-label', api.label(cur.title, label));
    editor.c.input.addEventListener('keydown', onKey);
    wrap.append(actions);
    submitButton = button(label, submit, 'primary');
    submitButton.update({ disabled: true });
    button(t(ST.secretCancel), cancel);
    api.secretEditing(true);
    editor.c.focus(pointerKey(event));
  }
  function update(f) {
    const invalidated = editor && (f.binding !== cur.binding || f.newOwner !== cur.newOwner ||
      f.destination !== cur.destination || api.disabled);
    cur = f;
    if (invalidated) stopEdit();
    if (!editor && !busy) idle(invalidated ? t(ST.secretOwnerChanged) : null);
  }
  idle();
  return { update, get keepEditor() { return !!editor || busy; },
    attach(nextHost, f, nextApi) { api = nextApi; nextHost.append(wrap); update(f); },
    destroy() { disposed = true; stopEdit(); free(buttons); wrap.remove(); } };
});

// --- ссылка на именованную сущность ---
registerType('ref', (host, field, api) => {
  let cur = field, pending = null, options = null, alive = true;
  const sel = leased('select', Select, host, { onChange: v => api.set(v) });
  const clearBox = document.createElement('span');
  host.append(clearBox);
  const clear = leased('button', Button, clearBox, { variant: 'ghost', onClick: () => api.set('') });
  function paint(list) {
    const known = Array.isArray(list);
    const options = list || [];
    const key = cur.value ?? '';
    const match = options.find(o => o.value === key)
      || (cur.mk.ref_casefold && options.find(o => o.value.toLowerCase() === String(key).toLowerCase()));
    const placeholder = key && known ? t(ST.refMissing, { name: key }) : String(key || t(ST.refNone));
    sel.c.update({ options, value: match?.value ?? null, placeholder, disabled: api.disabled || !options.length });
    clearBox.hidden = !key || api.disabled || !(cur.mk.allow_empty ?? (cur.def === ''));
    clear.c.update({ label: t(ST.refClear) });
  }
  function update(f) {
    cur = f;
    const result = api.refOptions(mkOf(f).ref);
    if (Array.isArray(result)) { pending = null; paint(result); return; }
    if (pending !== result) {
      pending = result;
      options = null;
      result.then(list => {
        if (alive && pending === result) { options = list; paint(list); }
      });
    }
    paint(options);
  }
  update(field);
  return { update, destroy() { alive = false; free([sel, clear]); clearBox.remove(); } };
});

// --- сырой фрагмент TOML (правила, кривые, всё, что форма ещё не умеет) ---
registerType('raw', (host, field, api) => {
  const all = [];
  let cur = field;
  const raw = (f) => (f.node ? f.node.raw : '');
  const ta = leased('textarea', TextArea, host, { value: raw(field), minRows: 1, maxRows: 12, disabled: api.disabled,
    onChange: (s) => {
      if (s === raw(cur)) return;
      const r = parse('v = ' + s);
      if (!r.ok) { ta.c.update({ invalid: true }); api.invalid(ST['toml.' + r.error.code] || ST['bad.pattern'], r.error.params || {}); return; }
      ta.c.update({ invalid: false }); api.invalid(null);
      api.setRaw(s.trim());
    } });
  ta.c.node.classList.add('sform-raw');
  all.push(ta);
  return { update(f) { cur = f; ta.c.update({ value: raw(f), disabled: api.disabled }); }, destroy() { free(all); } };
});
