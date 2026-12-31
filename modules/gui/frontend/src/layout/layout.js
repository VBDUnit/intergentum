// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* РАСКЛАДКА — дерево панелей.

   Раскладка — дерево узлов трёх видов:
     split — разделитель: { type: 'split', dir: 'row' | 'col', children: [{ node, size, min?, key?, collapsible?, collapsed? }] }
             size — доля (по видимым детям нормируется до 1), min — минимальный размер ячейки в px;
             между ячейками — Splitter библиотеки, перетаскивание меняет доли двух соседей;
             ячейку с key и collapsible можно скрыть и показать (setCollapsed) — как боковую панель в чат-приложениях;
     tabs  — группа вкладок: { type: 'tabs', key, items: [{ key, view, params?, title?, pinned?, group? }], active?,
             hiddenGroups? }; вкладки — Tabs библиотеки, представление создаётся лениво при первом показе;
             group — группа вкладок, которую можно спрятать целиком (showTabGroup; hiddenGroups — спрятанные при
             сборке): спрятанная вкладка уходит вместе с представлением (unmount), показанная снова — создаётся заново;
             справа в шапке группы — слот 'tabs:<key>:end' (кнопки управления группой, например «Отладка»);
     view  — одиночное представление: { type: 'view', key, view, params?, bar?, overlay? };
             bar — имя полосы кнопок над представлением (слоты 'bar:<bar>:start' / 'bar:<bar>:end');
             overlay — что положить поверх представления: ctx[overlay].mount(host) (правая панель — src/panel/).
   Листья ссылаются на представление ПО ИМЕНИ из реестра (core/registry.js) — раскладка не знает, что внутри.

   Слоты. Чужие кнопки в шапках раскладка берёт из реестра (Registry.slot) и рисует, не зная, что это:
     'bar:<bar>:start' / 'bar:<bar>:end' — в полосе кнопок над одиночным представлением;
     любое имя, которое попросит представление через ctx.renderSlot(name, host) (например, шапка панели).
   Вклад в слот — { id, order?, render(host) → { destroy() }? }.

   Видимость: представление в неактивной вкладке или в скрытой ячейке получает onHide (и не тратит такты),
   видимое — onShow.

   Фазы кадра (правило библиотеки): размеры читаем только из ResizeObserver (без принудительной раскладки),
   стили пишем только в фазе 'write' Ticker'а. Скрытие ячейки — мгновенное: анимировать размер панели можно
   только перераскладкой каждый кадр, а это запрещено правилами проекта.

   Чего не делает
   - Не сохраняет раскладку и не помнит скрытые панели — это забота оболочки (app/shell.js).
   - Не знает, что за кнопки в слотах и когда их показывать — это забота того, кто их вложил.
   - Не умеет пока закрывать и переставлять вкладки: у Tabs библиотеки этого нет. */

import { Ticker } from '../../vendor/controls/l1/ticker.js';
import { inputPort } from '../../vendor/controls/l1/input.js';
import { Splitter } from '../../vendor/controls/l4/splitter.js';
import { Tabs } from '../../vendor/controls/l4/tabs.js';
import { Registry } from '../core/registry.js';
import { Lang, resolve } from '../core/lang/index.js';

const SPLIT_PX = 6;   // толщина сплиттера библиотеки (splitter.css)

export function createLayout(host, spec, ctxIn) {
  const slotCleanups = [];
  /* Нарисовать вклады слота в host. Отдаётся и представлениям (ctx.renderSlot). */
  function renderSlot(name, slotHost) {
    for (const e of Registry.slot(name)) {
      try { const r = e.render(slotHost); if (r && r.destroy) slotCleanups.push(r.destroy); }
      catch (err) { console.error('[layout] вклад «' + e.id + '» в слот «' + name + '» упал:', err); }
    }
  }
  const ctx = Object.assign({}, ctxIn, { renderSlot });
  const leases = [];          // { kind, ctrl } — всё, что взяли из пулов библиотеки
  const instances = [];       // { key, view, host, shown, tabHidden, scope } — созданные представления
  const collapsers = new Map();   // key ячейки → { get(), set(v) }
  const tabGroups = new Map();    // key группы вкладок → (группа, показать) => void
  const pendingWrites = new Set();
  let destroyed = false;

  const offWrite = Ticker.register('write', () => {
    if (!pendingWrites.size) return;
    for (const fn of pendingWrites) fn();
    pendingWrites.clear();
  });
  const writeLater = (fn) => { pendingWrites.add(fn); Ticker.request(); };

  /* Видимость. Дерево раскладки порождает дерево ОБЛАСТЕЙ видимости: у каждой ячейки разделителя — своя
     область с причинами скрытия ('cell:<key>', когда ячейка скрыта). Представление видно, если ни у его области,
     ни у одной из областей-предков нет причин и (для вкладки) оно на активной вкладке. Причины живые: представление,
     созданное лениво (вкладка открыта позже), видит текущее состояние ячеек, а не снимок на момент сборки. */
  function makeScope(parent) {
    const sc = { parent, reasons: new Set(), kids: [], recs: [], splitters: [] };
    if (parent) parent.kids.push(sc);
    return sc;
  }
  function scopeHidden(sc) { for (let x = sc; x; x = x.parent) if (x.reasons.size) return true; return false; }
  function refreshScope(sc) {
    if (scopeHidden(sc)) for (const sp of sc.splitters) sp.cancelDrag();
    for (const r of sc.recs) updateRec(r);
    for (const k of sc.kids) refreshScope(k);
  }
  function updateRec(rec) {
    const want = !rec.destroyed && !rec.tabHidden && !scopeHidden(rec.scope);
    if (want === rec.shown) return;
    rec.shown = want;
    if (want) { if (rec.view.onShow) rec.view.onShow(); }
    else if (rec.view.onHide) rec.view.onHide();
  }

  function makeView(item, viewHost, scope, tabHidden) {
    const desc = Registry.view(item.view);
    viewHost.dataset.shape = desc.shape;
    viewHost.dataset.view = item.view;
    const v = Registry.createView(item.view, item.params, ctx);
    v.mount(viewHost);
    const rec = { key: item.key || item.view, view: v, host: viewHost, shown: false, tabHidden, destroyed: false, scope };
    instances.push(rec);
    scope.recs.push(rec);
    updateRec(rec);
    return rec;
  }

  function build(node, parent, scope) {
    if (node.type === 'split') return buildSplit(node, parent, scope);
    if (node.type === 'tabs') return buildTabs(node, parent, scope);
    if (node.type === 'view') return buildSingle(node, parent, scope);
    throw new Error('[layout] неизвестный узел: ' + node.type);
  }

  function buildSingle(node, parent, scope) {
    let into = parent;
    if (node.bar || node.overlay) {
      const box = document.createElement('div');
      box.className = 'app-stage';
      parent.appendChild(box);
      if (node.bar) {
        const bar = document.createElement('div');
        bar.className = 'app-bar';
        const start = document.createElement('div'); start.className = 'app-bar__slot app-bar__slot--start';
        const gap = document.createElement('div'); gap.className = 'app-bar__gap';
        const end = document.createElement('div'); end.className = 'app-bar__slot app-bar__slot--end';
        bar.append(start, gap, end);
        box.appendChild(bar);
        renderSlot('bar:' + node.bar + ':start', start);
        renderSlot('bar:' + node.bar + ':middle', gap);   // середина полосы (название) — в зазоре между кнопками
        renderSlot('bar:' + node.bar + ':end', end);
      }
      into = document.createElement('div');
      into.className = 'app-stage__body';
      box.appendChild(into);
    }
    const el = document.createElement('div');
    el.className = 'app-view';
    into.appendChild(el);
    makeView(node, el, scope, false);
    if (node.overlay) {
      const svc = ctx[node.overlay];
      if (!svc || typeof svc.mount !== 'function') throw new Error('[layout] нет слоя поверх: ' + node.overlay);
      svc.mount(into);
    }
  }

  function buildSplit(node, parent, scope) {
    const dir = node.dir === 'col' ? 'col' : 'row';
    const el = document.createElement('div');
    el.className = 'app-split';
    el.dataset.dir = dir;
    parent.appendChild(el);

    const kids = node.children;
    const sizes = kids.map((c) => (c.size > 0 ? c.size : 1 / kids.length));
    const mins = kids.map((c) => c.min || 80);
    const collapsed = kids.map((c) => !!c.collapsed);
    const cells = [], splitters = [];
    let total = 0;                                   // размер контейнера по оси, px (из ResizeObserver)

    const ro = new ResizeObserver((entries) => {
      const r = entries[0].contentRect;
      total = dir === 'row' ? r.width : r.height;
    });
    ro.observe(el);
    leases.push({ kind: 'ro', ctrl: ro });

    const visSum = () => { let s = 0; for (let i = 0; i < sizes.length; i++) if (!collapsed[i]) s += sizes[i]; return s || 1; };

    const applySizes = () => {
      const vs = visSum();
      let nVis = 0; for (let i = 0; i < kids.length; i++) if (!collapsed[i]) nVis++;
      const share = (Math.max(0, nVis - 1) * SPLIT_PX / Math.max(1, nVis)).toFixed(3);
      for (let i = 0; i < cells.length; i++) {
        if (collapsed[i]) { cells[i].style.display = 'none'; continue; }
        cells[i].style.display = '';
        cells[i].style.flex = '0 0 calc(' + (sizes[i] / vs * 100).toFixed(4) + '% - ' + share + 'px)';
      }
      // сплиттер между i-1 и i виден, только если обе соседние ячейки видны
      for (let i = 1; i < kids.length; i++) splitters[i].node.style.display = collapsed[i - 1] || collapsed[i] ? 'none' : '';
    };

    for (let i = 0; i < kids.length; i++) {
      if (i > 0) {
        const left = i - 1, right = i;
        const sp = Splitter.lease();
        let a0 = 0, b0 = 0;
        sp.mount(el, {
          orient: dir === 'row' ? 'vertical' : 'horizontal',
          // Жест меняет пару долей. У соседних разделителей одна
          // доля общая, у остальных начальные размеры независимы.
          claimPointer: () => !scopeHidden(scope) && !collapsed[left] && !collapsed[right] &&
            !splitters[i - 1]?.dragging && !splitters[i + 1]?.dragging,
          onDragStart() { a0 = sizes[left]; b0 = sizes[right]; },
          onDrag(dx, dy) {
            if (!(total > 0)) return;
            const vs = visSum();
            const d = (dir === 'row' ? dx : dy) / total * vs;   // смещение в единицах долей
            const pair = a0 + b0;
            const minA = mins[left] / total * vs, minB = mins[right] / total * vs;
            const a = Math.min(Math.max(a0 + d, minA), pair - minB);
            if (!(a > 0)) return;
            sizes[left] = a; sizes[right] = pair - a;
            writeLater(applySizes);
          },
        });
        scope.splitters.push(sp);
        splitters[i] = sp;
        leases.push({ kind: 'splitter', ctrl: sp });
      }
      const cell = document.createElement('div');
      cell.className = 'app-split__cell';
      if (kids[i].key) cell.dataset.key = kids[i].key;
      el.appendChild(cell);
      cells.push(cell);
      const reason = 'cell:' + (kids[i].key || i);
      const cellScope = makeScope(scope);
      if (collapsed[i]) cellScope.reasons.add(reason);
      build(kids[i].node, cell, cellScope);

      if (kids[i].key && kids[i].collapsible) {
        const idx = i;
        collapsers.set(kids[i].key, {
          get: () => collapsed[idx],
          set(v) {
            v = !!v;
            if (collapsed[idx] === v) return;
            collapsed[idx] = v;
            if (v) {
              inputPort(cell.ownerDocument)?.cancelWithin(cell);
              splitters[idx]?.cancelDrag(); splitters[idx + 1]?.cancelDrag();
            }
            if (v) cellScope.reasons.add(reason); else cellScope.reasons.delete(reason);
            refreshScope(cellScope);
            writeLater(applySizes);
          },
        });
      }
    }
    applySizes();
  }

  function buildTabs(node, parent, scope) {
    const el = document.createElement('div');
    el.className = 'app-tabs';
    parent.appendChild(el);
    const byKey = new Map();
    for (const it of node.items) byKey.set(it.key, { item: it, rec: null });
    const hidden = new Set(node.hiddenGroups || []);
    const visible = () => node.items.filter((it) => !it.group || !hidden.has(it.group));
    const first = visible()[0];
    const activeKey = node.active && visible().some((it) => it.key === node.active) ? node.active : (first && first.key);
    let current = null;
    let currentKey = activeKey;

    const tabs = Tabs.lease();
    // Подпись вкладки — ключ текста (или строка-данные): строка получается при рисовании и при смене языка.
    const labels = () => visible().map((it) => ({ id: it.key, label: resolve(it.title || Registry.view(it.view).title) }));
    const select = (id) => {
      const next = byKey.get(id) || null;
      if (current && current !== next && current.rec) { current.rec.tabHidden = true; updateRec(current.rec); }
      current = next;
      currentKey = id;
      if (current && current.rec) { current.rec.tabHidden = false; updateRec(current.rec); }
    };
    const opts = {
      tabs: labels(),
      active: activeKey,
      renderPanel(id, pnl) {
        const slot = byKey.get(id);
        pnl.classList.add('app-tabs__panel');
        // Tabs может звать renderPanel и до, и после onSelect — активная вкладка берётся из currentKey.
        slot.rec = makeView(slot.item, pnl, scope, id !== currentKey);
      },
      // вкладку убрали (её группу спрятали) — её представление разбирается
      releasePanel(id) {
        const slot = byKey.get(id);
        if (!slot || !slot.rec) return;
        const r = slot.rec;
        slot.rec = null;
        r.destroyed = true; updateRec(r);
        try { r.view.unmount(); } catch (e) { console.error('[layout] unmount', r.key, e); }
        const i = instances.indexOf(r); if (i >= 0) instances.splice(i, 1);
        const j = scope.recs.indexOf(r); if (j >= 0) scope.recs.splice(j, 1);
      },
      onSelect: select,
    };
    tabs.mount(el, opts);
    leases.push({ kind: 'tabs', ctrl: tabs });
    // кнопки управления группой — справа в шапке
    const end = document.createElement('div');
    end.className = 'app-tabs__end';
    el.appendChild(end);
    if (node.key) renderSlot('tabs:' + node.key + ':end', end);
    // Смена языка: новые подписи при тех же вкладках. Tabs сверяет вкладки по id и живые панели не трогает (Л-5);
    // update сливает опции, active не передаём — выбор пользователя остаётся.
    slotCleanups.push(Lang.watch(() => tabs.update({ tabs: labels() })));
    if (node.key) tabGroups.set(node.key, (group, on) => {
      if (on === !hidden.has(group)) return;
      if (on) hidden.delete(group); else hidden.add(group);
      tabs.update({ tabs: labels() });
      // активная ушла — Tabs выбрал другую сам (без onSelect): свести учёт
      if (tabs.active !== currentKey) select(tabs.active);
    });
    current = byKey.get(activeKey);
    if (current && current.rec) { current.rec.tabHidden = false; updateRec(current.rec); }
  }

  build(spec, host, makeScope(null));

  return {
    /* Скрыть / показать ячейку раскладки (key и collapsible в описании). */
    setCollapsed(key, v) { const c = collapsers.get(key); if (!c) throw new Error('[layout] нет скрываемой ячейки: ' + key); c.set(v); },
    isCollapsed(key) { const c = collapsers.get(key); return c ? c.get() : false; },
    toggle(key) { this.setCollapsed(key, !this.isCollapsed(key)); },
    /* Показать / спрятать группу вкладок (item.group) в группе вкладок с key. */
    showTabGroup(key, group, on) { const f = tabGroups.get(key); if (!f) throw new Error('[layout] нет группы вкладок: ' + key); f(group, !!on); },

    /* Созданные представления (для отладки и стендов). */
    views() { return instances.map((r) => ({ key: r.key, shown: r.shown, view: r.view })); },
    find(key) { const r = instances.find((x) => x.key === key); return r ? r.view : null; },

    destroy() {
      if (destroyed) return;
      destroyed = true;
      for (const r of instances) { r.destroyed = true; updateRec(r); try { r.view.unmount(); } catch (e) { console.error('[layout] unmount', r.key, e); } }
      instances.length = 0;
      for (const l of leases) {
        if (l.kind === 'splitter') Splitter.release(l.ctrl);
        else if (l.kind === 'tabs') Tabs.release(l.ctrl);
        else if (l.kind === 'ro') l.ctrl.disconnect();
      }
      leases.length = 0;
      for (const fn of slotCleanups) { try { fn(); } catch (e) { console.error('[layout] слот', e); } }
      slotCleanups.length = 0;
      offWrite();
      host.textContent = '';
    },
  };
}
