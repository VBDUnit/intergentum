// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* Вид ноды тула ask_user (модуль gui): вопрос из меты gui.ask своего сообщения в ленте тула, варианты — кнопками,
   ответ своими словами — полем. Ответ — сообщение в ленту тула (api.post); тул ждёт его и отдаёт агенту. Ответ дан —
   тул пишет его в ту же мету, вид показывает его вместо кнопок. */

const TEXTS = {
  waiting: { ru: 'Агент готовит вопрос…', en: 'The agent is preparing a question…' },
  own: { ru: 'Ответить своими словами', en: 'Answer in your own words' },
  send: { ru: 'Ответить', en: 'Answer' },
  answered: { ru: 'Ответ', en: 'Answer' },
  sending: { ru: 'Отправляю…', en: 'Sending…' },
  failed: { ru: 'Не отправлено: ', en: 'Not sent: ' },
  gone: { ru: 'Тул завершился без ответа.', en: 'The tool ended without an answer.' },
};

const STYLE = `
.ask { box-sizing: border-box; padding: 12px 14px 14px; display: flex; flex-direction: column; gap: 10px; font-size: 14px; color: var(--ink); }
.ask__q { font-size: 15px; line-height: 1.4; white-space: pre-wrap; overflow-wrap: anywhere; }
.ask__vars { display: flex; flex-wrap: wrap; gap: 6px; }
.ask__own { display: flex; flex-direction: column; gap: 6px; }
.ask__own > .ctrl-textarea { width: auto; min-width: 0; max-width: 100%; }
.ask__row { display: flex; justify-content: flex-end; }
.ask__note { color: var(--ink-mut); font-size: 12px; }
.ask__answer { padding: 8px 10px; border-radius: 6px; background: var(--bg-sunk); white-space: pre-wrap; overflow-wrap: anywhere; }
[data-lod="0"] .ask__vars, [data-lod="0"] .ask__own, [data-lod="1"] .ask__own { display: none; }
`;

export function mount(host, api) {
  const { Button, TextArea } = api.controls;
  const tx = (k) => api.pick(TEXTS[k]);
  const style = api.el('style', null, host);
  style.textContent = STYLE;
  const root = api.el('div', 'ask', host);
  const leased = [], hooks = [];
  let sending = false, error = '', draft = (api.state && api.state.draft) || '';

  function lease(Ctor, parent, opts) { const c = Ctor.lease(); c.mount(parent, opts); leased.push([Ctor, c]); return c; }
  function hook(el, ev, fn) { el.addEventListener(ev, fn); hooks.push([el, ev, fn]); }
  // контролы — из общего пула окна: свои слушатели снимаем до возврата, иначе они уедут с контролом в чужое место
  function clear() {
    for (const [el, ev, fn] of hooks.splice(0)) el.removeEventListener(ev, fn);
    for (const [Ctor, c] of leased.splice(0)) Ctor.release(c);
    root.replaceChildren();
  }

  function current() {
    for (const m of api.feed) {
      if (!m.own) continue;
      const ask = api.meta(m, 'gui', 'gui.ask');
      if (ask && typeof ask === 'object') return ask;
    }
    return null;
  }

  async function answer(text) {
    const s = String(text || '').trim();
    if (!s || sending) return;
    sending = true; error = ''; render();
    const r = await api.post(s);
    sending = false;
    if (r && r.status === 'done') { draft = ''; api.setState({ draft: '' }); }
    else error = tx('failed') + ((r && (r.text || r.reason)) || '');
    render();
  }

  function render() {
    clear();
    const ask = current();
    if (!ask) { api.el('div', 'ask__note', root).textContent = api.activity.alive ? tx('waiting') : tx('gone'); return; }
    api.el('div', 'ask__q', root).textContent = String(ask.question || '');
    if (typeof ask.answer === 'string') {
      api.el('div', 'ask__note', root).textContent = tx('answered');
      api.el('div', 'ask__answer', root).textContent = ask.answer;
      return;
    }
    if (!api.activity.alive) { api.el('div', 'ask__note', root).textContent = tx('gone'); return; }
    const variants = Array.isArray(ask.variants) ? ask.variants : [];
    if (variants.length) {
      const box = api.el('div', 'ask__vars', root);
      for (const v of variants) lease(Button, box, { label: String(v), variant: 'ghost', disabled: sending, onClick: () => answer(v) });
    }
    const own = api.el('div', 'ask__own', root);
    const ta = lease(TextArea, own, { value: draft, placeholder: tx('own'), minRows: 2, maxRows: 8, disabled: sending,
      onInput: (v) => { draft = v; api.setState({ draft: v }); } });
    if (ta.input) hook(ta.input, 'keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); answer(draft); } });
    const row = api.el('div', 'ask__row', own);
    lease(Button, row, { label: sending ? tx('sending') : tx('send'), variant: 'primary', disabled: sending, onClick: () => answer(draft) });
    if (error) api.el('div', 'ask__note', root).textContent = error;
  }

  // перерисовка — только когда поменялся вопрос или ответ (поле ввода не теряет фокус на чужих изменениях ленты)
  let sig = '';
  const signature = () => JSON.stringify([current(), api.activity.alive]);
  const refresh = () => { const s = signature(); if (s !== sig) { sig = s; render(); } };
  const offs = [api.on('feed', refresh), api.on('lang', () => { sig = ''; refresh(); })];
  refresh();

  return { destroy() { for (const off of offs) off(); clear(); style.remove(); } };
}
