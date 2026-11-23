// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

import { INTENT } from '../link/commands.js';
import { Lang, t } from '../core/lang/index.js';
import { activitySettingsTexts as AT } from './texts.js';
import { createEmbeddedViewers } from '../viewers/embedded-viewer.js';
import { moduleViewers } from '../viewers/module-viewers.js';

export function createFieldRefresh({ host, commands, activity, entry, enabled, setting, apply, lost }) {
  const registry = moduleViewers();
  const viewers = createEmbeddedViewers(host, {
    load: name => registry.embeddedDocument(entry.module, name),
    lang: Lang.current, onLang: Lang.watch,
    onRegistry: (name, fn) => registry?.watchRegistry(ids => {
      if (!ids || ids.includes(`${entry.module}.${name}`)) fn();
    }),
  });
  const fields = new Map();
  const byRow = new Map();
  const requests = new Map();
  let shown = false;
  let generation = 0;
  const observed = new IntersectionObserver(entries => {
    for (const event of entries) {
      const field = byRow.get(event.target);
      if (!field || field.visible === event.isIntersecting) continue;
      field.visible = event.isIntersecting;
      if (!field.visible) { field.epoch++; field.wait = 0; }
      sync(field);
    }
  });

  const visible = field => shown && !document.hidden && field.visible && field.row.isConnected && field.row.getClientRects().length > 0;
  function sync(field) {
    const active = visible(field);
    field.viewer?.setVisible(active);
    if (!active || !enabled() || !field.interval || field.stopped || requests.has(field.key)) {
      clearTimeout(field.timer);
      field.timer = null;
      return;
    }
    if (field.timer === null) {
      field.timer = setTimeout(() => { field.timer = null; void read(field); }, Math.min(field.wait, 2 ** 31 - 1));
    }
  }

  async function read(field) {
    if (!visible(field) || !enabled() || requests.has(field.key)) return;
    const epoch = field.epoch;
    const context = generation;
    const { module, tab } = entry;
    const promise = Promise.resolve().then(() => commands.send(INTENT.ACTIVITY_SETTING_GET, {
      activity, module, tab, key: field.key, language: Lang.current(),
    }));
    requests.set(field.key, promise);
    try {
      const result = await promise;
      if (fields.get(field.key) !== field || !visible(field) || context !== generation || epoch !== field.epoch) return;
      field.wait = field.interval;
      if (result.status === 'done') {
        field.error = null;
        apply(field.key, result.value.setting);
      } else if (['out_of_zone', 'activity_gone', 'no_tab'].includes(result.reason)) {
        lost(result);
        return;
      } else {
        if (result.reason === 'no_function' || result.reason === 'no_field') field.stopped = true;
        field.error = result;
      }
      field.paintError();
    } catch (error) {
      if (fields.get(field.key) === field && visible(field) && context === generation && epoch === field.epoch) {
        field.wait = field.interval;
        field.error = { reason: 'failed', text: String(error.message || error) };
        field.paintError();
      }
    } finally {
      requests.delete(field.key);
      const current = fields.get(field.key);
      if (current) sync(current);
    }
  }

  function decorate(f, row) {
    const markup = f.mk ?? {};
    if (!Object.hasOwn(markup, 'viewer') && !Object.hasOwn(markup, 'refresh_ms')) return;
    const key = f.path.join('.');
    const interval = Number.isSafeInteger(markup.refresh_ms) && markup.refresh_ms > 0 ? markup.refresh_ms : null;
    const slot = markup.viewer ? document.createElement('div') : null;
    if (slot) {
      slot.className = 'sform-field__viewer';
      row.classList.add('sform-field--viewer');
      row.append(slot);
    }
    const note = document.createElement('div');
    note.className = 'sform-field__note';
    note.setAttribute('role', 'status');
    row.append(note);
    const field = { key, row, interval, wait: 0, visible: false, epoch: 0, timer: null, viewer: null };
    field.paintError = () => {
      const reason = field.error?.reason;
      const refreshError = Object.hasOwn(markup, 'refresh_ms') && interval === null ? t(AT.badRefresh) : '';
      const readError = reason === 'no_function' ? t(AT.noFieldReader) : reason ?
        t(AT.fieldReadFailed, { reason: field.error.text || reason }) : '';
      const viewerError = Object.hasOwn(markup, 'viewer') && !markup.viewer ? t(AT.badViewer) : '';
      note.textContent = [refreshError, readError, viewerError].filter(Boolean).join(' ');
      note.hidden = !note.textContent;
    };
    function update() {
      const value = setting(key);
      if (markup.viewer && value && registry) {
        if (!field.viewer) {
          field.viewer = viewers.api.mount(slot, markup.viewer, { visible: visible(field) });
        }
        const data = Object.hasOwn(value, 'viewer_data') ? value.viewer_data : value.value;
        if (!Object.is(field.data, data)) {
          field.data = data;
          field.viewer.setData(data);
        }
      } else {
        field.viewer?.destroy();
        field.viewer = null;
        field.data = undefined;
      }
      if (slot) slot.hidden = !field.viewer;
      field.paintError();
      sync(field);
    }
    fields.set(key, field);
    byRow.set(row, field);
    observed.observe(row);
    update();
    return {
      update,
      destroy() {
        clearTimeout(field.timer);
        observed.unobserve(row);
        byRow.delete(row);
        fields.delete(key);
        field.viewer?.destroy();
      },
    };
  }

  function syncAll() { for (const field of fields.values()) sync(field); }
  function invalidate() {
    generation++;
    for (const field of fields.values()) {
      clearTimeout(field.timer);
      field.timer = null;
      field.wait = 0;
    }
    syncAll();
  }
  document.addEventListener('visibilitychange', invalidate);
  return {
    decorate, sync: syncAll, invalidate,
    setVisible(value) {
      if (value === shown) return;
      shown = value;
      invalidate();
    },
    destroy() {
      document.removeEventListener('visibilitychange', invalidate);
      shown = false;
      invalidate();
      observed.disconnect();
      viewers.destroy();
    },
  };
}
