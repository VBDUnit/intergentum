// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* ПРИБОР «ИНСПЕКТОР» — что лежит в зеркале модели: список активностей (фильтр по id/имени тула) и лента
   выбранной. Отладочный, не замена настоящим представлениям (дерево активностей, лента).

   Показывает два механизма второго контура вживую:
   - подписку на ленту: открыта лента — главный поток получает только её, по дельтам (хвосты стриминга);
   - тела по требованию: бинарный чанк приходит заглушкой (размер, тип); щелчок — запрос тела у бекенда (здесь —
     у макета), картинка показывается из Blob, без base64.
   Выбор — через шину (selected = {kind: 'activity', id}), чтобы граф и дерево потом подхватили его сами. */

import { bindField } from '../../../vendor/controls/l1/field_input.js';
import { bindAction, bindScroll } from '../../../vendor/controls/l1/input.js';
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
      rows: new Map(), els: new Map(), bodies: new Map(), filter: '',
    };
    const root = el('div', 'insp');
    const left = el('div', 'insp-left');
    s.input = el('input', 'insp-filter');
    s.input.placeholder = 'фильтр: id или имя тула';
    const filter = () => { s.filter = s.input.value.trim().toLowerCase(); s.listDirty = true; api.invalidate(); };
    s.input.addEventListener('input', filter);
    s.field = bindField(null, left, s.input, { input: filter });
    s.count = el('div', 'insp-count');
    s.list = el('div', 'insp-list');
    s.listScroll = bindScroll(s.list);
    left.append(s.input, s.count, s.list);
    s.right = el('div', 'insp-feed');
    s.stick = true;      // прилипать к низу ленты; читается в событии прокрутки, а не при отрисовке
    s.right.addEventListener('scroll', () => { const b = s.right; s.stick = b.scrollTop + b.clientHeight >= b.scrollHeight - 8; }, { passive: true });
    s.feedScroll = bindScroll(s.right);
    root.append(left, s.right);
    host.appendChild(root);
    s.offMirror = s.mirror.watch(changes => {
      s.listDirty = true;
      if (changes.resets) {
        s.reset = true;
        s.feedDirty = true;
        api.invalidate();
      }
    });
    s.offBus = Bus.watch('selected', (v) => select(s, v && v.kind === 'activity' ? v.id : null));
    const cur = Bus.get('selected');
    if (cur && cur.kind === 'activity') select(s, cur.id);
    return s;
  },
  render(now, s) {
    if (s.reset) {
      clearRows(s);
      clearMessages(s);
      s.reset = false;
    }
    if (s.listDirty) { s.listDirty = false; renderList(s); }
    if (s.feedDirty) { s.feedDirty = false; renderFeed(s); }
  },
  unmount(s) {
    s.offMirror(); s.offBus();
    s.field.close();
    s.listScroll?.close();
    s.feedScroll?.close();
    clearRows(s);
    clearMessages(s);
    s.closeFeed?.();
    s.closeFeed = null;
  },
});

function clearRows(s) {
  for (const row of s.rows.values()) {
    row.action.close();
    row.node.remove();
  }
  s.rows.clear();
}

function clearMessages(s) {
  for (const body of s.bodies.values()) disposeBody(body);
  s.bodies.clear();
  s.els.clear();
}

function select(s, id) {
  if (id === s.selected) return;
  s.closeFeed?.();
  s.closeFeed = null;
  s.changedFeed = true;
  s.selected = id; s.feed = null; s.listDirty = true; s.feedDirty = true;
  if (id) {
    // Готовая подписка может прислать первый кадр микрозадачей уже после отписки.
    const close = s.mirror.openFeed(id, state => {
      if (s.closeFeed !== close) return;
      s.feed = state;
      s.feedDirty = true;
      s.api.invalidate();
    });
    s.closeFeed = close;
  }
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
  // Обновление счётчиков не меняет адрес нажатия. При переиспользовании
  // слота старая строка не должна выбирать новую активность даже до отрисовки.
  const next = new Map();
  for (const a of rows) {
    const id = A.id[a], generation = A.sgen[a];
    let row = s.rows.get(a);
    if (!row || row.id !== id || row.generation !== generation) {
      const node = el('div', 'insp-row');
      node.dataset.id = id;
      const action = bindAction(node, () => Bus.set('selected', { kind: 'activity', id }, 'inspector'),
        () => A.present[a] && A.sgen[a] === generation && A.id[a] === id, null, { preserveFocus: true });
      row = { node, action, id, generation };
    } else s.rows.delete(a);
    const live = (A.flags[a] & AF.ALIVE) !== 0;
    row.node.classList.toggle('is-ghost', !live);
    row.node.classList.toggle('is-sel', id === s.selected);
    const text = `${live ? '●' : '○'} ${KIND[A.kind[a]] || '?'} ${A.toolName[a] ? A.toolName[a] + ' · ' : ''}${id}  (${A.feedLen[a]})`;
    if (row.node.textContent !== text) row.node.textContent = text;
    next.set(a, row);
  }
  clearRows(s);
  s.rows = next;
  orderNodes(s.list, Array.from(next.values(), row => row.node));
}

// Ключевая перерисовка: элемент сообщения переиспользуется, пока не изменились его чанки (зеркало заменяет
// массив чанков при любом изменении) или загруженные тела. Иначе стриминг пересоздавал бы кнопки под курсором.
function renderFeed(s) {
  const box = s.right;
  if (s.changedFeed) { clearMessages(s); s.changedFeed = false; }
  if (!s.selected) { box.replaceChildren(el('div', 'insp-empty', 'выбери активность слева')); return; }
  const f = s.feed;
  if (!f) { box.replaceChildren(el('div', 'insp-empty', 'загружаю ленту…')); return; }
  const els = s.els;
  const next = new Map();
  const nodes = [el('div', 'insp-head', `${s.selected}${f.closed ? ' — растворилась' : ''} · сообщений ${f.order.length}`)];
  const from = Math.max(0, f.order.length - FEED_TAIL);
  if (from) nodes.push(el('div', 'insp-empty', `… ещё ${from} выше`));
  for (let i = from; i < f.order.length; i++) {
    const msg = f.msgs.get(f.order[i]);
    if (!msg) continue;
    const key = `${msg.slot}.${msg.sgen}`;
    let e = els.get(key);
    if (!e || e._chunks !== msg.chunks) e = messageEl(s, msg, key);
    next.set(key, e);
    nodes.push(e);
  }
  s.els = next;
  // Не отсоединяем неизменившиеся кнопки от документа. Это сохраняет
  // и клавиатурный фокус браузера при обновлении соседнего сообщения.
  syncNodes(box, nodes);
  for (const [key, body] of s.bodies) {
    if (box.contains(body.node)) continue;
    disposeBody(body);
    s.bodies.delete(key);
  }
  if (s.stick) box.scrollTop = 1e9;
}

function syncNodes(box, nodes) {
  const keep = new Set(nodes);
  for (const node of [...box.children]) if (!keep.has(node)) node.remove();
  orderNodes(box, nodes);
}

function orderNodes(box, nodes) {
  let before = box.firstChild;
  for (const node of nodes) {
    if (node !== before) box.insertBefore(node, before);
    before = node.nextSibling;
  }
}

function messageEl(s, msg, key) {
  const m = s.els.get(key) || el('div', 'insp-msg');
  m._chunks = msg.chunks;
  const t = Number.isFinite(msg.timeUs) ? new Date(msg.timeUs / 1000).toTimeString().slice(0, 8) : '';
  const parts = [el('div', 'insp-msg-head', `${t} ${msg.author || (msg.authorKind === 0 ? 'без автора' : 'служебное')} · ${msg.id}`)];
  msg.chunks.forEach((c, k) => {
    if (c.kind === 'text') { parts.push(el('div', 'insp-text', c.text)); return; }
    const bkey = `${key}.${k}`;
    let body = s.bodies.get(bkey);
    if (body && body.chunk !== c) { disposeBody(body); body = null; }
    if (!body) {
      const label = `${c.hint || 'бинарный'} · ${kb(c.size)}`;
      const node = el('button', 'insp-body', label + ' — загрузить');
      node.dataset.body = bkey;
      const current = () => !s.reset && !s.changedFeed && s.bodies.get(bkey) === body &&
        s.feed?.msgs.get(msg.slot)?.chunks[k] === c;
      body = { node, chunk: c, label, current };
      body.action = bindAction(node, () => loadBody(s, body, msg, k, key), () => !node.disabled && current());
      s.bodies.set(bkey, body);
    }
    if (body.url && body.action) {
      body.action.close();
      body.action = null;
      body.node = el('img', 'insp-img');
      body.node.alt = body.label;
      body.node.src = body.url;
    }
    parts.push(body.node);
  });
  syncNodes(m, parts);
  return m;
}

function disposeBody(body) {
  body.action?.close();
  if (body.url) URL.revokeObjectURL(body.url);
}

async function loadBody(s, body, msg, index, key) {
  const btn = body.node;
  btn.disabled = true;
  body.action.cancel('disabled');
  btn.textContent = 'запрашиваю тело…';
  try {
    const bytes = await s.mirror.fetchBody(msg.slot, msg.sgen, index);
    if (!body.current()) return;
    body.url = URL.createObjectURL(new Blob([bytes], { type: body.chunk.hint || 'application/octet-stream' }));
    // Меняется только это сообщение. Перестройка DOM — в фазе write.
    s.els.get(key)._chunks = null;
    s.feedDirty = true;
    s.api.invalidate();
  } catch (e) {
    if (!body.current()) return;
    btn.disabled = false;
    btn.textContent = `не вышло: ${e.message}`;
  }
}
