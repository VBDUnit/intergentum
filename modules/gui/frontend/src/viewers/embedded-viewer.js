// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

import { t } from '../core/lang/index.js';
import { embeddedViewerTexts as ET } from './texts.js';
import { viewerRuntime } from '../../vendor/controls/l4/viewer_runtime.js';

// Работает и в окне GUI, и внутри изолированной вкладки. Транспорт
// получает только имя просмотрщика, контейнер остаётся в своём документе.
export function createEmbeddedViewers(root, { load, lang, onLang, onRegistry }) {
  const instances = new Set();
  let shown = true;
  const api = {
    mount(host, name) {
      if (host?.nodeType !== 1 || !root.contains(host)) throw new TypeError('viewer container is outside its view');
      const instance = mountEmbedded(host, name, { load, lang, onLang, onRegistry });
      instances.add(instance);
      instance.setVisible(shown);
      return {
        setData: instance.setData,
        setVisible: instance.setVisible,
        destroy() { instance.destroy(); instances.delete(instance); },
      };
    },
  };
  return {
    api,
    setVisible(visible) {
      shown = visible;
      for (const instance of instances) instance.setVisible(visible);
    },
    destroy() { for (const instance of instances) instance.destroy(); instances.clear(); },
  };
}

function mountEmbedded(host, name, { load, lang, onLang, onRegistry }) {
  const slot = document.createElement('div');
  const note = document.createElement('div');
  note.setAttribute('role', 'status');
  note.hidden = true;
  slot.append(note);
  host.append(slot);
  let frame = null;
  let ready = false;
  let data;
  let visible = true;
  let alive = true;
  let generation = 0;
  let error = null;
  const theme = () => document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
  const post = (type, rest) => {
    if (ready && frame) frame.contentWindow?.postMessage({ type: 'r26:' + type, ...rest }, '*');
  };
  const environment = () => {
    post('lang', { lang: lang() });
    post('theme', { theme: theme() });
  };
  const geometry = () => {
    if (!frame) return;
    const { width: w, height: h } = frame.getBoundingClientRect();
    post('viewport', { rect: { x: 0, y: 0, w, h }, scale: 1, host: { w, h }, visible: visible && w > 0 && h > 0 ? 1 : 0,
      gesture: false });
  };
  const paintError = () => {
    note.hidden = error === null;
    if (error !== null) note.textContent = t(ET.unavailable, { reason: error }, lang());
  };
  const resize = new ResizeObserver(geometry);
  const themeObserver = new MutationObserver(environment);
  themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  const offLang = onLang(() => { environment(); paintError(); });

  function dropFrame() {
    ready = false;
    if (!frame) return;
    resize.unobserve(frame);
    frame.remove();
    frame = null;
  }
  function fail(reason) {
    error = String(reason || name);
    dropFrame();
    paintError();
  }
  function receive(event) {
    if (frame && event.source === frame.contentWindow && event.data?.type === 'r26:error') fail(event.data.message);
    if (frame && event.source === frame.contentWindow && event.data?.type === 'r26:height') {
      const height = Number(event.data.h);
      if (Number.isFinite(height) && height > 0) frame.style.height = Math.min(height, 1200) + 'px';
    }
  }
  window.addEventListener('message', receive);

  async function start() {
    const current = ++generation;
    try {
      const doc = await load(name);
      if (!alive || current !== generation) return;
      dropFrame();
      error = null;
      paintError();
      const next = document.createElement('iframe');
      next.setAttribute('sandbox', 'allow-scripts');
      next.title = String(name);
      next.style.cssText = 'display:block;border:0;width:100%;height:160px';
      frame = next;
      next.addEventListener('load', () => {
        if (frame !== next) return;
        ready = true;
        environment();
        post(visible ? 'show' : 'hide');
        geometry();
        if (visible && data !== undefined) post('data', { data });
      });
      next.srcdoc = viewerRuntime(lang(), theme(), {}, 'embedded') + doc;
      slot.append(next);
      resize.observe(next);
    } catch (cause) {
      if (alive && current === generation) fail(cause.message);
    }
  }
  const offRegistry = onRegistry?.(start);
  void start();

  return {
    setData(value) {
      data = structuredClone(value);
      if (visible) post('data', { data });
    },
    setVisible(value) {
      if (value === visible) return;
      visible = value;
      post(visible ? 'show' : 'hide');
      geometry();
      if (visible && data !== undefined) post('data', { data });
    },
    destroy() {
      if (!alive) return;
      alive = false;
      window.removeEventListener('message', receive);
      offLang();
      offRegistry?.();
      resize.disconnect();
      themeObserver.disconnect();
      dropFrame();
      slot.remove();
    },
  };
}
