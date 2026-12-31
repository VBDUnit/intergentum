// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
import { inputPort } from '../../../vendor/controls/l1/input.js';
import { bindAction, pointerKey } from '../../../vendor/controls/l1/input.js';
import { Button } from '../../../vendor/controls/l4/button.js';
import { Select } from '../../../vendor/controls/l4/select.js';
import { TextField } from '../../../vendor/controls/l4/textfield.js';
import { t } from '../../core/lang/index.js';
import { settingsTexts as ST } from './texts.js';

export function entityNameEditor({ initial, getSet, label, canSelectDefault, submit, close }) {
  const node = document.createElement('div');
  node.className = 'sform-name';
  const leased = [];
  function mount(Ctor, opts) {
    const control = Ctor.lease();
    control.mount(node, opts);
    leased.push([Ctor, control]);
    return control;
  }
  const creating = initial == null;
  const presets = creating ? Object.entries(getSet().mk?.presets || {}) : [];
  let preset = null, suggested = '';
  const folded = s => getSet().mk?.name_casefold ? s.toLowerCase() : s;
  const taken = name => getSet().entities.some(e => e.name !== initial && folded(e.name) === folded(name));
  const types = presets.length ? mount(Select, {
    options: presets.map(([id, p]) => ({ value: id, label: label(p.title, id) })),
    placeholder: t(ST.selectType), onChange(id, pointer) {
      preset = getSet().mk.presets[id];
      if (!field.input.value.trim() || field.input.value === suggested) {
        suggested = preset.name || id;
        for (let n = 2; taken(suggested); n++) suggested = (preset.name || id) + ' ' + n;
        field.input.value = suggested;
      }
      error.hidden = true;
      field.focus(pointer);
      if (!pointer) field.input.select();
    },
  }) : null;
  const field = mount(TextField, { value: initial ?? '', placeholder: t(ST.newName), onEnter: confirm,
    onInput() { field.update({ invalid: false }); error.hidden = true; } });
  field.input.setAttribute('aria-label', t(ST.newName));
  let choose = null, chooseAction;
  if (creating && canSelectDefault) {
    const caption = document.createElement('label');
    choose = document.createElement('input');
    choose.type = 'checkbox';
    choose.checked = true;
    caption.append(choose, document.createTextNode(t(ST.makeDefault)));
    node.append(caption);
    chooseAction = bindAction(caption, e => {
      if (pointerKey(e)) choose.checked = !choose.checked;
    }, () => true);
  }
  const error = document.createElement('span');
  error.className = 'sform-note sform-note--err';
  error.setAttribute('role', 'alert');
  error.hidden = true;
  node.append(error);

  function confirm() {
    const name = field.input.value.trim();
    const problem = types && !preset ? ST.selectType : !name ? ST.emptyName : taken(name) ? ST.takenName : null;
    if (problem) {
      error.textContent = t(problem); error.hidden = false;
      field.update({ invalid: problem !== ST.selectType });
      return;
    }
    const selectDefault = !!choose?.checked;
    close();
    if (name !== initial) submit(name, preset, selectDefault);
  }
  mount(Button, { label: t(creating ? ST.addPlain : ST.rename), onClick: confirm });
  mount(Button, { label: t(ST.secretCancel), variant: 'ghost', onClick: close });
  const escape = e => {
    if (e.key === 'Escape') { e.stopPropagation(); e.preventDefault(); close(); }
  };
  node.addEventListener('keydown', escape);
  const offKeys = inputPort(node.ownerDocument)?.listenKeys?.(node, escape);
  return { node,
    focus(pointer) {
      (types || field).focus(pointer);
      if (!types && !pointer) field.input.select();
    },
    destroy() {
      offKeys?.();
      chooseAction?.close();
      field.input.removeAttribute('aria-label');
      for (const [Ctor, control] of leased) Ctor.release(control);
      node.remove();
    } };
}
