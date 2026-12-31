// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// ContextMenu — одно меню на указатель и штатное меню браузерного ввода. Панели живут в body;
// содержимое перерисовывается на open() / update(). Клавиатура (стрелки,
// Enter, Esc), щелчок мимо — закрывает всё меню.
//
// API:
//   ContextMenu.open({x, y, items, onSelect(id), onDismiss, source, pointerKey})
//     items: [
//       {id, label, icon, shortcut, checked, disabled, note},
//       {id, label, items: [...]},            // ветка (Л-34): ▸, раскрывается вбок
//       {kind: 'divider'},
//       {kind: 'header', label: 'Section title'},
//     ]
//     note — подсказка «почему» (Л-34): тултипом на пункте (в том числе
//            выключенном) и второй строкой мелко.
//   onNavigate(id) → true оставляет меню открытым для перехода внутри
//     него через update. Обычный выбор закрывает меню перед onSelect.
//   ContextMenu.update(items) — заменить пункты ОТКРЫТОГО меню, не закрывая:
//     пункт под мышью / в фокусе — тот же по id (нет его или выключен —
//     фокуса нет), открытые ветки — открыты, если их пункт остался; место
//     то же (вылезло за экран — сдвигается); onDismiss не зовётся.
//     Меню закрыто — ничего не делает.
//   ContextMenu.close() / ContextMenu.isOpen()
//
// Ветки: наведение с задержкой (проход мышью наискосок не мигает), → / Enter
// — открыть, ← / Escape — закрыть ветку и вернуться к родителю. Вложенность
// любая, ветка не вылезает за экран (переворачивается влево / сдвигается
// вверх). onSelect — один на всё меню, id пункта из любой ветки.
//
// Чтение раскладки — только в обработчиках событий и в open/update, не в такте.
// Смена языка закрывает открытое меню: пункты дал вызвавший (В-3).

import {inputPort, popupOwner} from '../l1/input.js';
import {Texts} from '../l1/texts.js';

const DELAY = 160;          // мс до раскрытия / сворачивания ветки при наведении

const isItem = (it) => !!it && (it.kind === undefined || it.kind === 'default');
const isBranch = (it) => isItem(it) && Array.isArray(it.items);

// Уровни, задержки веток, обновление и закрытие общие для всех способов ввода.
function createMenu(owner, port) {
  const panels = new Map();
  let release;
  const spare = [];           // панели веток для повторного использования
  const root = mkPanel();

  let state = null;           // {items, onSelect, onDismiss, levels: [level], focus, timer}
  // level = {node, items, rows, hover, branchId, pos: {x, y}}

  function mkPanel() {
    const n = document.createElement('div');
    n.className = 'ctrl-ctxmenu';
    n.setAttribute('role', 'menu');
    n.style.display = 'none';
    n.style.position = 'fixed';
    n.style.top = '0'; n.style.left = '0';
    n.tabIndex = -1;
    if (owner == null) {
      n.addEventListener('click', onClick);
      n.addEventListener('mousemove', onMove);
      n.addEventListener('mouseleave', onLeave);
    } else {
      let press = null;
      const item = e => n.contains(e.target) && e.target.closest('.ctrl-ctxmenu__item');
      const panel = port.register(n, {
        preserveFocus: true,
        pointerdown(e) {
          if (press || !popupOwner(owner, e) || e.button !== 0) return false;
          press = item(e);
          return true;
        },
        pointermove(e) {
          if (popupOwner(owner, e) && n.contains(e.target)) onMove({target:e.target, currentTarget:n});
        },
        pointerleave(e) { if (popupOwner(owner, e)) onLeave({currentTarget:n}); },
        pointerup(e) {
          const fire = press && press === item(e) && e.button === 0;
          press = null;
          if (fire) onClick({target:e.target, currentTarget:n});
        },
        pointercancel() { press = null; },
      });
      panels.set(n, panel);
    }
    document.body.appendChild(n);
    return n;
  }

  function build(lv) {
    const node = lv.node;
    node.innerHTML = '';
    lv.rows = [];
    for (let i = 0; i < lv.items.length; i++) {
      const it = lv.items[i];
      if (!it) continue;
      if (it.kind === 'divider') {
        const d = document.createElement('div');
        d.className = 'ctrl-ctxmenu__divider';
        node.appendChild(d);
        continue;
      }
      if (it.kind === 'header') {
        const h = document.createElement('div');
        h.className = 'ctrl-ctxmenu__header';
        h.textContent = it.label || '';
        node.appendChild(h);
        continue;
      }
      const row = document.createElement('div');
      row.className = 'ctrl-ctxmenu__item';
      row.setAttribute('role', 'menuitem');
      row.dataset.i = String(i);
      if (it.disabled) { row.dataset.disabled = ''; row.setAttribute('aria-disabled', 'true'); }
      // Галочка состояния: true | 'mixed' (разнородное выделение).
      if (it.checked === true) row.dataset.checked = 'on';
      else if (it.checked === 'mixed') row.dataset.checked = 'mixed';
      if (it.icon) {
        const ic = document.createElement('span');
        ic.className = 'ctrl-ctxmenu__icon';
        const u = 'url("' + it.icon + '")';
        ic.style.maskImage = u; ic.style.webkitMaskImage = u;
        row.appendChild(ic);
      }
      const txt = document.createElement('span');
      txt.className = 'ctrl-ctxmenu__label';
      const lb = document.createElement('span');
      lb.className = 'ctrl-ctxmenu__text';
      lb.textContent = it.label || '';
      txt.appendChild(lb);
      if (it.note) {
        const nt = document.createElement('span');
        nt.className = 'ctrl-ctxmenu__note';
        nt.textContent = String(it.note);
        txt.appendChild(nt);
        row.title = String(it.note);
      }
      row.appendChild(txt);
      if (it.shortcut && !isBranch(it)) {
        const sc = document.createElement('span');
        sc.className = 'ctrl-ctxmenu__shortcut';
        sc.textContent = it.shortcut;
        row.appendChild(sc);
      }
      if (isBranch(it)) {
        row.dataset.branch = '';
        row.setAttribute('aria-haspopup', 'menu');
        row.setAttribute('aria-expanded', 'false');
        const ar = document.createElement('span');
        ar.className = 'ctrl-ctxmenu__sub';
        ar.setAttribute('aria-hidden', 'true');
        ar.textContent = '▸';
        row.appendChild(ar);
      }
      node.appendChild(row);
      lv.rows.push({node: row, idx: i});
    }
  }

  const enabled = (lv) => lv.rows.filter((r) => !lv.items[r.idx].disabled);
  const rowOf = (lv, i) => lv.rows.find((r) => r.idx === i);
  const levelOf = (panel) => (state ? state.levels.findIndex((l) => l.node === panel) : -1);
  const branchIdx = (lv, id) => lv.items.findIndex((it) => isBranch(it) && it.id === id);

  function setHover(k, i) {
    const lv = state && state.levels[k];
    if (!lv) return;
    for (const r of lv.rows) r.node.removeAttribute('data-hover');
    const r = rowOf(lv, i);
    if (r) r.node.dataset.hover = '';
    lv.hover = r ? i : -1;
  }
  function firstIdx(lv) { const e = enabled(lv); return e.length ? e[0].idx : -1; }
  function lastIdx(lv) { const e = enabled(lv); return e.length ? e[e.length - 1].idx : -1; }
  function nextIdx(lv, dir) {
    const e = enabled(lv);
    if (!e.length) return lv.hover;
    const pos = e.findIndex((r) => r.idx === lv.hover);
    const p = pos < 0 ? (dir > 0 ? 0 : e.length - 1) : ((pos + dir) % e.length + e.length) % e.length;
    return e[p].idx;
  }

  // Корень: у точки; не влезает — перевернуть у точки.
  function placeRoot(x, y) {
    const W = window.innerWidth, H = window.innerHeight;
    const r = root.getBoundingClientRect();
    let nx = x, ny = y;
    if (nx + r.width > W - 4) nx = Math.max(4, x - r.width);
    if (ny + r.height > H - 4) ny = Math.max(4, y - r.height);
    setPos(state.levels[0], nx, ny);
  }
  // После update: то же место, вылезло — сдвинуть внутрь.
  function clampRoot() {
    const lv = state.levels[0], W = window.innerWidth, H = window.innerHeight;
    const r = root.getBoundingClientRect();
    let nx = lv.pos.x, ny = lv.pos.y;
    if (nx + r.width > W - 4) nx = Math.max(4, W - 4 - r.width);
    if (ny + r.height > H - 4) ny = Math.max(4, H - 4 - r.height);
    setPos(lv, nx, ny);
  }
  // Ветка: справа от пункта; не влезает — слева от родителя; снизу — сдвиг вверх.
  function placeSub(k) {
    const lv = state.levels[k], parent = state.levels[k - 1];
    const r0 = rowOf(parent, branchIdx(parent, lv.branchId));
    if (!r0) return;
    const W = window.innerWidth, H = window.innerHeight;
    const pr = parent.node.getBoundingClientRect(), rr = r0.node.getBoundingClientRect(), r = lv.node.getBoundingClientRect();
    let x = pr.right - 2;
    if (x + r.width > W - 4) x = pr.left - r.width + 2;
    let y = rr.top - 4;
    if (y + r.height > H - 4) y = H - 4 - r.height;
    setPos(lv, Math.max(4, x), Math.max(4, y));
  }
  function setPos(lv, x, y) {
    lv.pos = {x, y};
    lv.node.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px)`;
  }

  function markOpen(lv, i, on) {
    const r = rowOf(lv, i);
    if (!r) return;
    if (on) r.node.dataset.open = ''; else r.node.removeAttribute('data-open');
    r.node.setAttribute('aria-expanded', on ? 'true' : 'false');
  }

  function openSub(k, i) {
    const lv = state.levels[k], it = lv.items[i];
    if (!isBranch(it) || it.disabled) return false;
    const child = state.levels[k + 1];
    if (child && child.branchId === it.id) return true;
    closeFrom(k + 1);
    const node = spare.pop() || mkPanel();
    node.dataset.theme = root.dataset.theme;
    node.dataset.shape = root.dataset.shape;
    const hue = root.style.getPropertyValue('--own-hue');
    if (hue) node.style.setProperty('--own-hue', hue); else node.style.removeProperty('--own-hue');
    const sub = {node, items: it.items, rows: null, hover: -1, branchId: it.id, pos: {x: 0, y: 0}};
    state.levels.push(sub);
    build(sub);
    node.style.display = '';
    placeSub(k + 1);
    markOpen(lv, i, true);
    setHover(k, i);
    return true;
  }

  function closeFrom(k) {
    if (!state || k < 1) return;
    while (state.levels.length > k) {
      const lv = state.levels.pop();
      lv.node.style.display = 'none';
      lv.node.innerHTML = '';
      spare.push(lv.node);
      const parent = state.levels[state.levels.length - 1];
      markOpen(parent, branchIdx(parent, lv.branchId), false);
    }
    if (state.focus >= k) state.focus = k - 1;
  }

  function pick(k, i) {
    const it = state.levels[k].items[i];
    if (!isItem(it) || it.disabled || isBranch(it)) return;
    if (state.onNavigate?.(it.id)) return;
    const onSelect = state.onSelect, id = it.id;
    close();
    if (onSelect) onSelect(id);
  }

  function onClick(e) {
    if (!state) return;
    const k = levelOf(e.currentTarget);
    const row = e.target.closest('.ctrl-ctxmenu__item');
    if (k < 0 || !row) return;
    const i = +row.dataset.i, it = state.levels[k].items[i];
    if (!it || it.disabled) return;
    clearTimeout(state.timer);
    if (isBranch(it)) { openSub(k, i); state.focus = k; return; }
    pick(k, i);
  }

  function onMove(e) {
    if (!state) return;
    const k = levelOf(e.currentTarget);
    if (k < 0) return;
    // Мышь в ветке — у родителя подсвечен пункт этой ветки, отложенное — отменить.
    if (k > 0) {
      const parent = state.levels[k - 1];
      const bi = branchIdx(parent, state.levels[k].branchId);
      if (parent.hover !== bi) setHover(k - 1, bi);
      if (state.timerLevel < k) { clearTimeout(state.timer); state.timerLevel = Infinity; }
    }
    const row = e.target.closest('.ctrl-ctxmenu__item');
    if (!row) return;
    const lv = state.levels[k], i = +row.dataset.i, it = lv.items[i];
    state.focus = Math.min(state.focus, state.levels.length - 1);
    const target = it && !it.disabled ? i : -1;
    if (lv.hover === target) return;
    setHover(k, target);
    state.focus = k;
    clearTimeout(state.timer);
    state.timerLevel = k;
    state.timer = setTimeout(() => {
      if (!state || !state.levels[k]) return;
      state.timerLevel = Infinity;
      if (target >= 0 && isBranch(it)) openSub(k, target);
      else closeFrom(k + 1);
    }, DELAY);
  }

  function onLeave(e) {
    if (!state) return;
    const k = levelOf(e.currentTarget);
    if (k < 0 || state.levels[k + 1]) return;     // открыта ветка — её пункт остаётся подсвечен
    setHover(k, -1);
  }

  function onKey(e) {
    if (!state) return;
    const k = state.focus, lv = state.levels[k];
    const it = lv.items[lv.hover];
    if (e.key === 'ArrowDown') { e.preventDefault?.(); setHover(k, nextIdx(lv, +1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault?.(); setHover(k, nextIdx(lv, -1)); }
    else if (e.key === 'Home') { e.preventDefault?.(); setHover(k, firstIdx(lv)); }
    else if (e.key === 'End') { e.preventDefault?.(); setHover(k, lastIdx(lv)); }
    else if (e.key === 'ArrowRight' || (e.key === 'Enter' && isBranch(it))) {
      e.preventDefault?.();
      if (isBranch(it) && openSub(k, lv.hover)) { state.focus = k + 1; setHover(k + 1, firstIdx(state.levels[k + 1])); }
    } else if (e.key === 'Enter') { e.preventDefault?.(); pick(k, lv.hover); }
    else if (e.key === 'ArrowLeft') { if (k > 0) { e.preventDefault?.(); closeFrom(k); } }
    else if (e.key === 'Escape') { e.preventDefault?.(); if (k > 0) closeFrom(k); else close(); }
  }

  // Щелчок мимо — закрыть. pointerdown, а не mousedown: контрол, который берёт
  // указатель сам (редакторы, лента, дерево), гасит pointerdown — mousedown
  // тогда не приходит вовсе.
  function onDocDown(e) {
    if (state && !state.levels.some((l) => l.node.contains(e.target))) close();
  }

  function open(opts) {
    if (state) close();
    state = {items: opts.items || [], onSelect: opts.onSelect, onNavigate: opts.onNavigate, onDismiss: opts.onDismiss,
             levels: [], focus: 0, timer: 0, timerLevel: Infinity};
    // Тема / форма / тон — от source-элемента (если указан).
    const src = opts.source || null;
    if (src) {
      const themeEl = src.closest && src.closest('[data-theme]');
      root.dataset.theme = themeEl ? themeEl.dataset.theme : 'light';
      const shapeEl = src.closest && src.closest('[data-shape]');
      root.dataset.shape = shapeEl ? shapeEl.dataset.shape : 'warm';
      const hue = getComputedStyle(src).getPropertyValue('--own-hue').trim();
      if (hue) root.style.setProperty('--own-hue', hue); else root.style.removeProperty('--own-hue');
    } else {
      root.dataset.theme = 'light';
      root.dataset.shape = 'warm';
      root.style.removeProperty('--own-hue');
    }
    const lv = {node: root, items: state.items, rows: null, hover: -1, branchId: null, pos: {x: 0, y: 0}};
    state.levels.push(lv);
    build(lv);
    root.style.display = '';
    placeRoot(opts.x || 0, opts.y || 0);
    setHover(0, firstIdx(lv));
    if (owner == null) {
      root.focus();
      document.addEventListener('keydown', onKey);
      document.addEventListener('pointerdown', onDocDown, true);
    } else {
      release = port.popup(owner, {
        followTaps: true,
        contains: target => state.levels.some(l => l.node.contains(target)),
        close,
        key(e) {
          if (e.type === 'keydown') onKey({key: e.key || e.code});
          return true;
        },
      });
      if (!release) close();
    }
  }

  function update(items) {
    if (!state) return;
    clearTimeout(state.timer);
    state.timerLevel = Infinity;
    const keep = state.levels.map((l) => {
      const it = l.items[l.hover];
      return it && it.id != null ? it.id : null;
    });
    const restore = (k) => {
      const lv = state.levels[k], id = keep[k];
      const i = id == null ? -1 : lv.items.findIndex((it) => isItem(it) && it.id === id && !it.disabled);
      setHover(k, i < 0 && state.onNavigate ? firstIdx(lv) : i);
    };
    state.items = items || [];
    const lv0 = state.levels[0];
    lv0.items = state.items;
    build(lv0);
    restore(0);
    clampRoot();
    for (let k = 1; k < state.levels.length; k++) {
      const parent = state.levels[k - 1], lv = state.levels[k];
      const bi = branchIdx(parent, lv.branchId);
      if (bi < 0 || parent.items[bi].disabled) { closeFrom(k); break; }
      lv.items = parent.items[bi].items;
      build(lv);
      markOpen(parent, bi, true);
      setHover(k - 1, bi);
      restore(k);
      placeSub(k);
    }
  }

  function close() {
    if (!state) return;
    clearTimeout(state.timer);
    closeFrom(1);
    const s = state;
    state = null;
    root.style.display = 'none';
    root.innerHTML = '';
    if (owner == null) {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onDocDown, true);
    } else {
      release?.();
      menus.delete(owner);
      for (const [node, panel] of panels) { panel.close(); node.remove(); }
      panels.clear();
    }
    if (s.onDismiss) s.onDismiss();
  }
  return { open, update, close, isOpen: () => !!state };
}

const menus = new Map();
const native = createMenu(null);
Texts.onChange(() => {
  native.close();
  for (const menu of [...menus.values()]) menu.close();
});

export const ContextMenu = {
  open(opts) {
    const key = opts.pointerKey;
    if (key == null) return native.open(opts);
    const port = inputPort(document);
    if (!port) { opts.onDismiss?.(); return; }
    menus.get(key)?.close();
    const menu = createMenu(key, port);
    menus.set(key, menu);
    menu.open(opts);
  },
  update(items, key = null) { (key == null ? native : menus.get(key))?.update(items); },
  close(key = null) { (key == null ? native : menus.get(key))?.close(); },
  isOpen(key = null) { return key == null ? native.isOpen() : menus.has(key); },
};
