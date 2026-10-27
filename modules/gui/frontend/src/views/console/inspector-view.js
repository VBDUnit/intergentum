// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИБОР «ИНСПЕКТОР» — что лежит в зеркале модели: список активностей (фильтр по id/имени тула) и лента
   выбранной. Отладочный, не замена настоящим представлениям (дерево активностей, лента).

   Показывает два механизма второго контура вживую:
   - подписку на ленту: открыта лента — главный поток получает только её, по дельтам (хвосты стриминга);
   - тела по требованию: бинарный чанк приходит заглушкой (размер, тип); щелчок — запрос тела у бекенда (здесь —
     у макета), картинка показывается из Blob, без base64.
   Выбор — через шину (selected = {kind: 'activity', id}), чтобы граф и дерево потом подхватили его сами. */

import { Bus } from '../../core/bus.js';
import { AF } from '../../world/world.js';
import { instrumentView, el, kb } from './instrument.js';

const LIST_MAX = 300;
const FEED_TAIL = 80;
const KIND = ['?', 'агент', 'тул', 'комната'];

export const INSPECTOR_TITLE = 'Инспектор';   // прибор для разработки — не переводится

export const createInspectorView = instrumentView({
  name: 'inst-inspector', period: 250,
  mount(host, ctx, api) {
    const s = {
      mirror: ctx.mirror, api, listDirty: true, feedDirty: false, selected: null, closeFeed: null, feed: null,
      blobs: new Map(), filter: '',
    };
    const root = el('div', 'insp');
    const left = el('div', 'insp-left');
    s.input = el('input', 'insp-filter');
    s.input.placeholder = 'фильтр: id или имя тула';
    s.input.addEventListener('input', () => { s.filter = s.input.value.trim().toLowerCase(); s.listDirty = true; api.invalidate(); });
    s.count = el('div', 'insp-count');
    s.list = el('div', 'insp-list');
    s.list.addEventListener('click', (e) => {
      const row = e.target.closest('[data-id]');
      if (row) Bus.set('selected', { kind: 'activity', id: row.dataset.id }, 'inspector');
    });
    left.append(s.input, s.count, s.list);
    s.right = el('div', 'insp-feed');
    s.stick = true;      // прилипать к низу ленты; читается в событии прокрутки, а не при отрисовке
    s.right.addEventListener('scroll', () => { const b = s.right; s.stick = b.scrollTop + b.clientHeight >= b.scrollHeight - 8; }, { passive: true });
    s.right.addEventListener('click', (e) => {
      const b = e.target.closest('[data-body]');
      if (b) loadBody(s, b);
    });
    root.append(left, s.right);
    host.appendChild(root);
    s.offMirror = s.mirror.watch(() => { s.listDirty = true; });
    s.offBus = Bus.watch('selected', (v) => select(s, v && v.kind === 'activity' ? v.id : null));
    const cur = Bus.get('selected');
    if (cur && cur.kind === 'activity') select(s, cur.id);
    return s;
  },
  render(now, s) {
    if (s.listDirty) { s.listDirty = false; renderList(s); }
    if (s.feedDirty) { s.feedDirty = false; renderFeed(s); }
  },
  unmount(s) {
    s.offMirror(); s.offBus();
    if (s.closeFeed) s.closeFeed();
    for (const url of s.blobs.values()) URL.revokeObjectURL(url);
  },
});

function select(s, id) {
  if (id === s.selected) return;
  if (s.closeFeed) { s.closeFeed(); s.closeFeed = null; }
  s.selected = id; s.feed = null; s.listDirty = true; s.feedDirty = true;
  if (id) s.closeFeed = s.mirror.openFeed(id, (state) => { s.feed = state; s.feedDirty = true; s.api.invalidate(); });
  s.api.invalidate();
}

function renderList(s) {
  const A = s.mirror.A;
  const rows = [];
  let total = 0, alive = 0;
  for (let a = 0; a < A.cap; a++) {
    if (!A.present[a]) continue;
    total++;
    const live = (A.flags[a] & AF.ALIVE) !== 0;
    if (live) alive++;
    if (rows.length >= LIST_MAX) continue;
    const name = A.toolName[a] || '';
    if (s.filter && !A.id[a].toLowerCase().includes(s.filter) && !name.toLowerCase().includes(s.filter)) continue;
    rows.push(a);
  }
  s.count.textContent = `в зеркале ${total}: живых ${alive}, узелков ${total - alive}` + (rows.length >= LIST_MAX ? ` · показаны первые ${LIST_MAX}` : '');
  const frag = document.createDocumentFragment();
  for (const a of rows) {
    const live = (A.flags[a] & AF.ALIVE) !== 0;
    const row = el('div', 'insp-row' + (live ? '' : ' is-ghost') + (A.id[a] === s.selected ? ' is-sel' : ''));
    row.dataset.id = A.id[a];
    row.textContent = `${live ? '●' : '○'} ${KIND[A.kind[a]] || '?'} ${A.toolName[a] ? A.toolName[a] + ' · ' : ''}${A.id[a]}  (${A.feedLen[a]})`;
    frag.appendChild(row);
  }
  s.list.replaceChildren(frag);
}

// Ключевая перерисовка: элемент сообщения переиспользуется, пока не изменились его чанки (зеркало заменяет
// массив чанков при любом изменении) или загруженные тела. Иначе стриминг пересоздавал бы кнопки под курсором.
function renderFeed(s) {
  const box = s.right;
  if (!s.selected) { s.els = new Map(); box.replaceChildren(el('div', 'insp-empty', 'выбери активность слева')); return; }
  const f = s.feed;
  if (!f) { s.els = new Map(); box.replaceChildren(el('div', 'insp-empty', 'загружаю ленту…')); return; }
  const els = s.els || (s.els = new Map());
  const next = new Map();
  const nodes = [el('div', 'insp-head', `${s.selected}${f.closed ? ' — растворилась' : ''} · сообщений ${f.order.length}`)];
  const from = Math.max(0, f.order.length - FEED_TAIL);
  if (from) nodes.push(el('div', 'insp-empty', `… ещё ${from} выше`));
  for (let i = from; i < f.order.length; i++) {
    const msg = f.msgs.get(f.order[i]);
    if (!msg) continue;
    const key = `${msg.slot}.${msg.sgen}`;
    let e = els.get(key);
    if (!e || e._chunks !== msg.chunks || e._blobs !== s.blobs.size) e = messageEl(s, msg, key);
    next.set(key, e);
    nodes.push(e);
  }
  s.els = next;
  box.replaceChildren(...nodes);
  if (s.stick) box.scrollTop = 1e9;
}

function messageEl(s, msg, key) {
  const m = el('div', 'insp-msg');
  m._chunks = msg.chunks;
  m._blobs = s.blobs.size;
  const t = Number.isFinite(msg.timeUs) ? new Date(msg.timeUs / 1000).toTimeString().slice(0, 8) : '';
  m.appendChild(el('div', 'insp-msg-head', `${t} ${msg.author || (msg.authorKind === 0 ? 'без автора' : 'служебное')} · ${msg.id}`));
  msg.chunks.forEach((c, k) => {
    if (c.kind === 'text') { m.appendChild(el('div', 'insp-text', c.text)); return; }
    const bkey = `${key}.${k}`;
    const url = s.blobs.get(bkey);
    if (url) {
      const img = el('img', 'insp-img');
      img.src = url;
      img.alt = `${c.hint || 'бинарный'} · ${kb(c.size)}`;
      m.appendChild(img);
      return;
    }
    const b = el('button', 'insp-body', `${c.hint || 'бинарный'} · ${kb(c.size)} — загрузить`);
    b.dataset.body = bkey;
    b.dataset.msg = msg.slot; b.dataset.sgen = msg.sgen; b.dataset.index = k; b.dataset.hint = c.hint || '';
    m.appendChild(b);
  });
  return m;
}

async function loadBody(s, btn) {
  btn.disabled = true;
  btn.textContent = 'запрашиваю тело…';
  try {
    const bytes = await s.mirror.fetchBody(+btn.dataset.msg, +btn.dataset.sgen, +btn.dataset.index);
    const url = URL.createObjectURL(new Blob([bytes], { type: btn.dataset.hint || 'application/octet-stream' }));
    s.blobs.set(btn.dataset.body, url);
    s.feedDirty = true;
    s.api.invalidate();
  } catch (e) {
    btn.disabled = false;
    btn.textContent = `не вышло: ${e.message}`;
  }
}
