// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

const TEXT = {
  live: { ru: 'Расход агентов · живой процесс', en: 'Agent usage · live process' },
  refresh: { ru: 'Обновить', en: 'Refresh' },
  loading: { ru: 'Загрузка…', en: 'Loading…' },
  empty: { ru: 'Расход пока не учтён.', en: 'No usage recorded yet.' },
  disabled: { ru: 'Учёт отключён.', en: 'Usage tracking is disabled.' },
  unavailable: { ru: 'Общая статистика недоступна из этого окна.', en: 'Overall statistics are unavailable in this window.' },
  failure: { ru: 'Не удалось загрузить статистику.', en: 'Could not load statistics.' },
  provider: { ru: 'Провайдер', en: 'Provider' },
  total: { ru: 'Итого по провайдерам', en: 'All providers' },
  metric: { ru: 'Показатель', en: 'Metric' },
  value: { ru: 'Расход', en: 'Usage' },
  reset: { ru: 'Последний сброс', en: 'Last reset' },
};

export function mount(host, api) {
  const { Button } = api.controls;
  const pick = (key) => api.pick(TEXT[key]);
  const root = api.el('section', 'budget-statistics', host);
  const style = api.el('style', '', root);
  style.textContent = `
    .budget-statistics { padding: 1rem; color: var(--ink); overflow: auto; }
    .budget-statistics__bar { display: flex; align-items: center; justify-content: space-between; gap: 1rem; padding-right: 2.5rem; }
    .budget-statistics__status { margin: .75rem 0; color: var(--ink-mut); }
    .budget-statistics__table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
    .budget-statistics__table th, .budget-statistics__table td { padding: .45rem .65rem; text-align: start; border-bottom: 1px solid var(--line, currentColor); }
    .budget-statistics__table th { color: var(--ink-mut); }
  `;
  const bar = api.el('div', 'budget-statistics__bar', root);
  const title = api.el('h2', '', bar);
  const refresh = Button.lease();
  refresh.mount(bar, { label: pick('refresh'), onClick: load });
  const status = api.el('p', 'budget-statistics__status', root);
  status.setAttribute('role', 'status');
  const table = api.el('table', 'budget-statistics__table', root);

  let result = null;
  let error = null;
  let pending = false;
  let destroyed = false;

  function paint() {
    title.textContent = pick('live');
    refresh.update({ label: pick('refresh'), disabled: pending });
    const notes = [];
    if (pending) notes.push(pick('loading'));
    if (error !== null) notes.push([pick('failure'), error].filter(Boolean).join(' '));
    if (result?.status === 'unavailable') notes.push(pick('unavailable'));
    if (result?.enabled === false) notes.push(pick('disabled'));
    if (result?.rows?.length === 0) notes.push(pick('empty'));
    status.textContent = notes.join(' ');
    status.hidden = notes.length === 0;
    table.replaceChildren();
    table.hidden = !result?.rows?.length;
    if (table.hidden) return;
    const head = api.el('tr', '', api.el('thead', '', table));
    for (const key of ['provider', 'metric', 'value', 'reset']) {
      const cell = api.el('th', '', head);
      cell.scope = 'col';
      cell.textContent = pick(key);
    }
    const body = api.el('tbody', '', table);
    for (const row of result.rows) {
      const line = api.el('tr', '', body);
      for (const value of [row.provider ?? pick('total'), row.label, row.display, row.reset_at || '—']) {
        api.el('td', '', line).textContent = value;
      }
    }
  }

  async function load() {
    if (pending || destroyed) return;
    const language = api.lang;
    pending = true;
    error = null;
    paint();
    try {
      const response = await api.call('get_summary', null);
      if (response.status === 'done' && response.value) {
        result = response.value;
      } else {
        error = response.text || response.reason || '';
      }
    } catch (failure) {
      error = failure instanceof Error ? failure.message : String(failure);
    } finally {
      pending = false;
      if (!destroyed) paint();
    }
    if (visible && language !== api.lang) load();
  }

  // In both host modes a hidden panel has no intersection. The tab API has no visibility event for view.js.
  let intersects = false;
  let visible = false;
  function visibilityChanged() {
    const next = intersects && !document.hidden;
    if (next && !visible) load();
    visible = next;
  }
  const observer = new IntersectionObserver(([entry]) => {
    intersects = entry.isIntersecting;
    visibilityChanged();
  });
  observer.observe(root);
  document.addEventListener('visibilitychange', visibilityChanged);
  const offLang = api.on('lang', () => {
    paint();
    if (visible) load();
  });
  paint();

  return {
    destroy() {
      destroyed = true;
      observer.disconnect();
      document.removeEventListener('visibilitychange', visibilityChanged);
      offLang();
      Button.release(refresh);
      root.remove();
    },
  };
}
