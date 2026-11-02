// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Вид ноды узла-программы (модуль graphs): действующая программа — из меты graphs.program последнего такого
   сообщения в ленте узла; поле правки многострочное; «Сохранить» — письмо узлу «/script <текст>» (api.post): узел сам
   заменит программу и положит новую в ленту. Подсветки нет (договора подсветки у окна пока нет). */

const TEXTS = {
  title: { ru: 'Программа узла', en: 'Node program' },
  save: { ru: 'Сохранить', en: 'Save' },
  saving: { ru: 'Сохраняю…', en: 'Saving…' },
  failed: { ru: 'Не сохранено: ', en: 'Not saved: ' },
  waiting: { ru: 'Узел запускается…', en: 'The node is starting…' },
  gone: { ru: 'Узел остановлен.', en: 'The node is stopped.' },
};

const STYLE = `
.gnode { box-sizing: border-box; padding: 10px 12px 12px; display: flex; flex-direction: column; gap: 8px; font-size: 13px; color: var(--ink); }
.gnode__title { color: var(--ink-mut); font-size: 12px; }
.gnode__code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.gnode > .ctrl-textarea { width: auto; min-width: 0; max-width: 100%; }
.gnode__row { display: flex; justify-content: flex-end; }
.gnode__note { color: var(--ink-mut); font-size: 12px; }
[data-lod="0"] .gnode__edit, [data-lod="0"] .gnode__row { display: none; }
`;

export function mount(host, api) {
  const { Button, TextArea } = api.controls;
  const tx = (k) => api.pick(TEXTS[k]);
  const style = api.el('style', null, host);
  style.textContent = STYLE;
  const root = api.el('div', 'gnode', host);
  const leased = [];
  let saving = false, error = '', draft = null;

  function lease(Ctor, parent, opts) { const c = Ctor.lease(); c.mount(parent, opts); leased.push([Ctor, c]); return c; }
  function clear() {
    for (const [Ctor, c] of leased.splice(0)) Ctor.release(c);
    root.replaceChildren();
  }

  function program() {
    let found = null;
    for (const m of api.feed) {
      if (!m.own) continue;
      const value = api.meta(m, 'graphs', 'program');
      if (typeof value === 'string') found = value;
    }
    return found;
  }

  async function save() {
    if (saving || draft === null) return;
    saving = true; error = ''; render();
    const r = await api.post('/script\n' + draft);
    saving = false;
    if (r && r.status === 'done') { draft = null; api.setState({ draft: null }); }
    else error = tx('failed') + ((r && (r.text || r.reason)) || '');
    render();
  }

  function render() {
    clear();
    const current = program();
    api.el('div', 'gnode__title', root).textContent = tx('title');
    if (current === null) { api.el('div', 'gnode__note', root).textContent = api.activity.alive ? tx('waiting') : tx('gone'); return; }
    const text = draft === null ? current : draft;
    lease(TextArea, root, { value: text, minRows: 4, maxRows: 20, disabled: saving || !api.activity.alive,
      onInput: (v) => { draft = v; api.setState({ draft: v }); } });
    const area = root.lastElementChild;
    if (area) area.classList.add('gnode__edit', 'gnode__code');
    if (!api.activity.alive) { api.el('div', 'gnode__note', root).textContent = tx('gone'); return; }
    const row = api.el('div', 'gnode__row', root);
    lease(Button, row, { label: saving ? tx('saving') : tx('save'), variant: 'primary', disabled: saving || draft === null,
      onClick: save });
    if (error) api.el('div', 'gnode__note', root).textContent = error;
  }

  if (api.state && typeof api.state.draft === 'string') draft = api.state.draft;
  let sig = '';
  const signature = () => JSON.stringify([program(), api.activity.alive]);
  const refresh = () => { const s = signature(); if (s !== sig) { sig = s; render(); } };
  const offs = [api.on('feed', refresh), api.on('lang', () => { sig = ''; refresh(); })];
  refresh();

  return { destroy() { for (const off of offs) off(); clear(); style.remove(); } };
}
