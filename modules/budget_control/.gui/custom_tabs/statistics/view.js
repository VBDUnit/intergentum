// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)

const TEXT = {
  live: { ru: 'Расход агентов · живой процесс', en: 'Agent usage · live process' },
  retry: { ru: 'Повторить', en: 'Retry' },
  loading: { ru: 'Загрузка…', en: 'Loading…' },
  empty: { ru: 'Расход пока не учтён.', en: 'No usage recorded yet.' },
  disabled: { ru: 'Учёт отключён.', en: 'Usage tracking is disabled.' },
  unavailable: { ru: 'Общая статистика недоступна из этого окна.', en: 'Overall statistics are unavailable in this window.' },
  failure: { ru: 'Не удалось загрузить статистику.', en: 'Could not load statistics.' },
  total: { ru: 'Итого по провайдерам', en: 'All providers' },
  metric: { ru: 'Показатель', en: 'Metric' },
  value: { ru: 'Расход', en: 'Usage' },
  reset: { ru: 'Последний сброс', en: 'Last reset' },
};

const REFRESH_MS = 1000;
const COUNTERS = new Set(['tokens', 'tokens_full', 'tokens_hidden', 'tokens_out', 'tokens_reasoning',
  'generations', 'interruptions']);

function metricFormat(language) {
  const ru = language === 'ru';
  const exact = new Intl.NumberFormat(ru ? 'ru' : 'en', { maximumFractionDigits: 3 });
  const rounded = new Intl.NumberFormat(ru ? 'ru' : 'en', { maximumFractionDigits: 1 });
  const units = ru ? ['к', 'М', 'млрд', 'трлн'] : ['k', 'M', 'B', 'T'];
  const seconds = ru ? '\u202fс' : '\u202fs';
  const minutes = ru ? '\u202fмин' : '\u202fmin';

  return (row) => {
    if (row.metric === 'time_wall') {
      const whole = Math.round(row.value);
      const short = whole >= 60
        ? `${exact.format(Math.floor(whole / 60))}${minutes} ${whole % 60}${seconds}`
        : `${rounded.format(row.value)}${seconds}`;
      return [short, `${exact.format(row.value)}${seconds}`];
    }
    if (!COUNTERS.has(row.metric)) return [row.display, ''];

    const full = exact.format(row.display);
    let value = row.value;
    let scale = -1;
    while (Math.abs(value) >= 1000 && scale + 1 < units.length) {
      value /= 1000;
      scale++;
    }
    if (scale < 0) return [full, ''];
    if (Math.round(Math.abs(value) * 10) >= 10000 && scale + 1 < units.length) {
      value /= 1000;
      scale++;
    }
    return [`${rounded.format(value)}${ru ? '\u202f' : ''}${units[scale]}`, full];
  };
}

function byProvider(rows) {
  const groups = new Map();
  for (const row of rows) {
    if (!groups.has(row.provider)) groups.set(row.provider, []);
    groups.get(row.provider).push(row);
  }

  const total = groups.get(null);
  groups.delete(null);
  if (!total) return groups;
  if (groups.size === 1) {
    const [providerRows] = groups.values();
    const metrics = new Map(providerRows.map(row => [row.metric, row]));
    if (total.every(row => {
      const providerRow = metrics.get(row.metric);
      return providerRow?.value === row.value && providerRow.reset_at === row.reset_at;
    })) return groups;
  }
  groups.set(null, total);
  return groups;
}

function place(parent, child, index) {
  const current = parent.children[index] ?? null;
  if (current !== child) parent.insertBefore(child, current);
}

export function mount(host, api) {
  const { Button } = api.controls;
  const pick = (key) => api.pick(TEXT[key]);
  const root = api.el('section', 'budget-statistics', host);
  const style = api.el('style', '', root);
  style.textContent = `
    .budget-statistics { padding: 1rem; color: var(--ink); }
    .budget-statistics__title { margin: 0 2.5rem .9rem 0; }
    .budget-statistics__status { margin: .75rem 0; color: var(--ink-mut); }
    .budget-statistics__retry { margin-bottom: .75rem; }
    .budget-statistics__groups { display: grid; gap: .75rem; }
    .budget-statistics__group { display: grid; grid-template-columns: 2.5rem minmax(0, 1fr); border: 1px solid var(--line); }
    .budget-statistics__group--total { display: block; }
    .budget-statistics__provider { display: grid; place-items: center; background: var(--bg-panel); border-inline-end: 1px solid var(--line); }
    .budget-statistics__name { margin: 0; padding: .65rem .3rem; font-size: 1rem; font-weight: 600; overflow-wrap: anywhere; }
    .budget-statistics__provider .budget-statistics__name { writing-mode: vertical-rl; transform: rotate(180deg); text-align: center; }
    .budget-statistics__group--total .budget-statistics__name { padding-inline: .75rem; background: var(--bg-panel); border-bottom: 1px solid var(--line); }
    .budget-statistics__table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
    .budget-statistics__table th, .budget-statistics__table td { padding: .45rem .65rem; text-align: start; border-bottom: 1px solid var(--line, currentColor); }
    .budget-statistics__table th { color: var(--ink-mut); }
    .budget-statistics__table tbody tr:last-child td { border-bottom: none; }
    .budget-statistics__table .budget-statistics__value { text-align: end; vertical-align: top; white-space: nowrap; }
    .budget-statistics__reset { display: block; margin-top: .2rem; color: var(--ink-mut); font-size: .8em; }
    .budget-statistics__retry[hidden], .budget-statistics__reset[hidden] { display: none; }
  `;
  const title = api.el('h2', 'budget-statistics__title', root);
  const status = api.el('p', 'budget-statistics__status', root);
  status.setAttribute('role', 'status');
  const retryBar = api.el('div', 'budget-statistics__retry', root);
  const retry = Button.lease();
  retry.mount(retryBar, { label: pick('retry'), onClick: load });
  const groupsHost = api.el('div', 'budget-statistics__groups', root);
  const groups = new Map();

  let result = null;
  let error = null;
  let pending = false;
  let loading = false;
  let destroyed = false;
  let visible = false;
  let timer = null;
  let renderedRows = null;

  function makeGroup(provider) {
    const section = api.el('section', provider === null
      ? 'budget-statistics__group budget-statistics__group--total' : 'budget-statistics__group');
    const label = provider === null ? section : api.el('div', 'budget-statistics__provider', section);
    const name = api.el('h3', 'budget-statistics__name', label);
    const table = api.el('table', 'budget-statistics__table', section);
    const head = api.el('tr', '', api.el('thead', '', table));
    const metric = api.el('th', '', head);
    const value = api.el('th', 'budget-statistics__value', head);
    metric.scope = value.scope = 'col';
    return { section, name, metric, value, body: api.el('tbody', '', table), rows: new Map() };
  }

  function paintGroup(group, provider, rows, format) {
    group.name.textContent = provider ?? pick('total');
    group.metric.textContent = pick('metric');
    group.value.textContent = pick('value');
    const metrics = new Set(rows.map(row => row.metric));
    for (const [metric, view] of group.rows) {
      if (metrics.has(metric)) continue;
      view.line.remove();
      group.rows.delete(metric);
    }

    for (const [index, row] of rows.entries()) {
      let view = group.rows.get(row.metric);
      if (!view) {
        const line = api.el('tr');
        const label = api.el('td', '', line);
        view = { line, label: api.el('span', '', label), reset: api.el('small', 'budget-statistics__reset', label),
          value: api.el('td', 'budget-statistics__value', line) };
        group.rows.set(row.metric, view);
      }
      view.label.textContent = row.label;
      view.reset.hidden = !row.reset_at;
      view.reset.textContent = row.reset_at ? `${pick('reset')}: ${row.reset_at}` : '';
      const [short, exact] = format(row);
      view.value.textContent = short;
      view.value.title = exact;
      place(group.body, view.line, index);
    }
  }

  function paint() {
    title.textContent = pick('live');
    retryBar.hidden = error === null;
    retry.update({ label: pick('retry'), disabled: pending });
    const notes = [];
    if (loading) notes.push(pick('loading'));
    if (error !== null) notes.push([pick('failure'), error].filter(Boolean).join(' '));
    if (result?.status === 'unavailable') notes.push(pick('unavailable'));
    if (result?.enabled === false) notes.push(pick('disabled'));
    if (result?.rows?.length === 0) notes.push(pick('empty'));
    status.textContent = notes.join(' ');
    status.hidden = notes.length === 0;
    const rows = result?.rows ?? [];
    const rowsKey = JSON.stringify([api.lang, rows]);
    if (rowsKey === renderedRows) return;
    renderedRows = rowsKey;
    const providers = byProvider(rows);
    for (const [provider, group] of groups) {
      if (providers.has(provider)) continue;
      group.section.remove();
      groups.delete(provider);
    }
    const format = metricFormat(api.lang);
    let index = 0;
    for (const [provider, providerRows] of providers) {
      if (!groups.has(provider)) groups.set(provider, makeGroup(provider));
      const group = groups.get(provider);
      paintGroup(group, provider, providerRows, format);
      place(groupsHost, group.section, index++);
    }
  }

  function stopTimer() {
    clearTimeout(timer);
    timer = null;
  }

  async function load() {
    if (pending || destroyed) return;
    stopTimer();
    const language = api.lang;
    pending = true;
    loading = !result && error === null;
    if (loading || error !== null) paint();
    try {
      const response = await api.call('get_summary', null);
      if (response.status === 'done' && response.value) {
        result = response.value;
        error = null;
      } else {
        error = response.text || response.reason || '';
      }
    } catch (failure) {
      error = failure instanceof Error ? failure.message : String(failure);
    } finally {
      pending = false;
      loading = false;
      if (!destroyed) paint();
    }
    if (!visible || destroyed) return;
    if (language !== api.lang) load();
    else timer = setTimeout(load, REFRESH_MS);
  }

  function setVisible(shown) {
    if (destroyed || visible === shown) return;
    visible = shown;
    if (visible) load();
    else stopTimer();
  }

  function watchVisibility() {
    if (typeof api.shown === 'boolean') {
      const offShown = api.on('shown', setVisible);
      setVisible(api.shown);
      return offShown;
    }

    // Trusted tabs run directly in the page, where the sandbox's shown event is unavailable.
    let intersects = false;
    const update = () => setVisible(intersects && !document.hidden);
    const observer = new IntersectionObserver(([entry]) => {
      intersects = entry.isIntersecting;
      update();
    });
    observer.observe(root);
    document.addEventListener('visibilitychange', update);
    return () => {
      observer.disconnect();
      document.removeEventListener('visibilitychange', update);
    };
  }
  const offVisibility = watchVisibility();
  const offLang = api.on('lang', () => {
    paint();
    if (visible) load();
  });
  paint();

  return {
    destroy() {
      destroyed = true;
      stopTimer();
      offVisibility();
      offLang();
      Button.release(retry);
      root.remove();
    },
  };
}
