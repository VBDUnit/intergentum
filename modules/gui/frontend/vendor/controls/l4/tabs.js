// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Tabs — переключатель панелей с ленивым mount и тёплым скрытием
// неактивных (display:none, DOM жив, подписки заморожены).
// Приложение получает контейнер панели через renderPanel(id, host)
// и монтирует туда что угодно (свой контрол, свой DOM). Tabs просто
// показывает нужную панель и сообщает о переключении.
//
// Opts: {tabs: [{id, label, icon, title, dimmed}], active, disabled,
//   dimmed — вкладка серая, но выбирается (Л-30); update — только вид кнопки.
//        renderPanel(id, hostEl),   // ОДИН РАЗ на вкладку при первом показе
//        releasePanel(id, hostEl),  // вкладку убрали (или контрол вернули
//                                   // в пул), а её панель была собрана —
//                                   // хозяин разбирает своё содержимое
//        onSelect(id)}
//
// update() СВЕРЯЕТ ВКЛАДКИ ПО id (Л-5), а не пересобирает по составу:
//   была и есть   — у той же кнопки переписываются подпись, иконка, title;
//                   панель и всё, что в ней смонтировано, не трогаются;
//   новая         — создаются только её кнопка и панель;
//   пропала       — уходят только её кнопка и панель (releasePanel);
//   порядок       — переставляются только кнопки, и минимально: панели
//                   видны по одной, их порядок в DOM ни на что не влияет,
//                   а перенос узла с iframe внутри перезагрузил бы кадр.
// Раньше любая смена подписи или порядка чистила все панели, и
// представления внутри умирали.
//
// Активная вкладка: опция active применяется, когда ХОЗЯИН её сменил
// (значение отличается от прошлого переданного). Иначе остаётся выбранная
// пользователем — update ради новой подписи не возвращает на первую.
// Программно — setActive(id). Опции, как у всех атомов, сливаются.

import {bindAction, inputPort} from '../l1/input.js';
import {Pool} from '../l1/pool.js';

function factory() {
  const node = document.createElement('div');
  node.className = 'ctrl-tabs';

  const hdr = document.createElement('div');
  hdr.className = 'ctrl-tabs__hdr';
  hdr.setAttribute('role', 'tablist');
  const body = document.createElement('div');
  body.className = 'ctrl-tabs__body';
  node.appendChild(hdr);
  node.appendChild(body);

  const items = new Map();   // id → {id, btn, ic, lbl, pnl, mounted, icon}
  let order = [];            // id-ы в порядке показа
  let active = null;
  let lastActiveOpt;         // последнее переданное хозяином opts.active
  let warnedDup = false;

  function makeEntry(id) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'ctrl-tabs__tab';
    btn.dataset.id = id;
    btn.setAttribute('role', 'tab');
    btn.setAttribute('aria-selected', 'false');
    const lbl = document.createElement('span');
    lbl.className = 'ctrl-tabs__tab-text';
    btn.appendChild(lbl);
    const pnl = document.createElement('div');
    pnl.className = 'ctrl-tabs__panel';
    pnl.dataset.id = id;
    pnl.setAttribute('role', 'tabpanel');
    pnl.style.display = 'none';
    body.appendChild(pnl);
    return {id, btn, ic: null, lbl, pnl, mounted: false, icon: null};
  }

  function paintEntry(e, t) {
    const text = t.label != null ? String(t.label) : String(t.id);
    if (e.lbl.textContent !== text) e.lbl.textContent = text;
    const icon = t.icon || null;
    if (icon !== e.icon) {
      e.icon = icon;
      if (icon) {
        if (!e.ic) {
          e.ic = document.createElement('span');
          e.ic.className = 'ctrl-tabs__tab-icon';
          e.btn.insertBefore(e.ic, e.lbl);
        }
        const u = 'url("' + icon + '")';
        e.ic.style.maskImage = u; e.ic.style.webkitMaskImage = u;
      } else if (e.ic) {
        e.ic.remove();
        e.ic = null;
      }
    }
    if (t.title != null && t.title !== '') { if (e.btn.title !== String(t.title)) e.btn.title = String(t.title); }
    else e.btn.removeAttribute('title');
    // Л-30. Приглушённая вкладка — серая, но выбирается (внутри — причина).
    // Только вид кнопки: панель не трогается. aria-disabled не ставим — она
    // не выключена, а сообщает о состоянии; причину хозяин даёт в title.
    e.btn.toggleAttribute('data-dimmed', !!t.dimmed);
  }

  function dropEntry(e, release) {
    e.action?.close();
    if (e.mounted) inputPort(node.ownerDocument)?.cancelWithin(e.pnl);
    if (e.mounted && typeof release === 'function') {
      try { release(e.id, e.pnl); } catch (err) { console.error('[tabs] releasePanel упал:', err); }
    }
    e.btn.remove();
    e.pnl.remove();
  }

  // Кнопки — в порядке order, переносом только тех, что стоят не на месте.
  // Перенос снимает фокус — возвращаем его той же кнопке.
  function placeButtons() {
    const focused = document.activeElement;
    let ref = hdr.firstChild;
    let moved = null;
    for (const id of order) {
      const b = items.get(id).btn;
      if (b === ref) { ref = ref.nextSibling; continue; }
      if (b === focused) moved = b;
      hdr.insertBefore(b, ref);
    }
    if (moved && document.activeElement !== moved) moved.focus({preventScroll: true});
  }

  const ctrl = {
    node, hdr, body, opts: null,
    get active() { return active; },

    _selectId(id, emit) {
      const o = this.opts;
      if (!o || !items.has(id)) return;
      const changed = id !== active;
      active = id;
      for (const e of items.values()) {
        const on = e.id === id;
        if (on) e.btn.dataset.active = ''; else e.btn.removeAttribute('data-active');
        e.btn.setAttribute('aria-selected', on ? 'true' : 'false');
        e.btn.tabIndex = on ? 0 : -1;
        if (!on && e.pnl.style.display !== 'none') inputPort(node.ownerDocument)?.cancelWithin(e.pnl);
        e.pnl.style.display = on ? '' : 'none';
        if (on && !e.mounted && o.renderPanel) {
          e.mounted = true;
          o.renderPanel(e.id, e.pnl);
        }
      }
      if (emit && changed && o.onSelect) o.onSelect(id);
    },

    setActive(id) { this._selectId(id, false); },

    mount(host, opts) {
      host.appendChild(node);
      this.update(opts);
    },

    update(patch) {
      const p = patch || {};
      const prevRelease = this.opts && this.opts.releasePanel;
      this.opts = Object.assign({}, this.opts || {}, p);
      const o = this.opts;
      if (o.disabled) node.setAttribute('disabled', ''); else node.removeAttribute('disabled');

      if ('tabs' in p || order.length === 0) {
        const seen = new Set();
        const next = [];
        for (const t of (o.tabs || [])) {
          if (!t || t.id == null) continue;
          const id = String(t.id);
          if (seen.has(id)) {
            if (!warnedDup) { warnedDup = true; console.warn('[tabs] повтор id вкладки: ' + id); }
            continue;
          }
          seen.add(id);
          next.push(id);
          let e = items.get(id);
          if (!e) { e = makeEntry(id); items.set(id, e); }
          paintEntry(e, t);
        }
        for (const [id, e] of items) {
          if (seen.has(id)) continue;
          dropEntry(e, o.releasePanel || prevRelease);
          items.delete(id);
        }
        order = next;
        placeButtons();
      }

      for (const e of items.values()) {
        if (!e.action) e.action = bindAction(e.btn, () => this._selectId(e.id, true),
          () => !this.opts.disabled && items.get(e.id) === e);
        if (o.disabled) e.action.cancel('disabled');
      }

      // Активная: хозяин сменил active → его; иначе выбранная остаётся,
      // если она ещё есть; иначе первая.
      let want = null;
      if ('active' in p && p.active !== lastActiveOpt) {
        lastActiveOpt = p.active;
        if (p.active != null && items.has(String(p.active))) want = String(p.active);
      }
      if (want == null) want = (active != null && items.has(active)) ? active : (order[0] || null);
      if (want != null) this._selectId(want, false);
      else active = null;
    },

    unmount() {
      for (const e of items.values()) {
        e.action?.close();
        e.action = null;
      }
      inputPort(node.ownerDocument)?.cancelWithin(body);
    },

    reset() {
      this.unmount();
      const release = this.opts && this.opts.releasePanel;
      for (const e of items.values()) dropEntry(e, release);
      items.clear();
      order = [];
      active = null;
      lastActiveOpt = undefined;
      this.opts = null;
      hdr.textContent = '';
      body.textContent = '';
      node.removeAttribute('disabled');
    },
  };
  return ctrl;
}

Pool.define('tabs', factory);

export const Tabs = {
  lease() { return Pool.lease('tabs'); },
  release(c) { Pool.release('tabs', c); },
};
