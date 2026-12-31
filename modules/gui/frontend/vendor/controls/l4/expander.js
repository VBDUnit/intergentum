// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// Expander («Свиток», Л-26) — сворачиваемая группа: заголовок (стрелка,
// подпись, подсказка), место справа под кнопки хозяина и тело. Атом из пула.
//
//   const e = Expander.lease();
//   e.mount(host, {title, hint, collapsed, depth?, onToggle(collapsed), lod});
//   e.actions — сюда хозяин кладёт свои кнопки (щелчок по ним не сворачивает);
//   e.body    — сюда хозяин монтирует содержимое, в том числе вложенные свитки.
//   e.update({title, hint, collapsed, …}) / e.setCollapsed(c) / e.collapsed
//
// Тело свёрнутого остаётся в DOM (hidden): контролы внутри переживают
// сворачивание, хозяин их не пересоздаёт. Анимации высоты нет (правило
// проекта) — свернулось сразу.
//
// Глубина — сама, по числу свитков-предков (читается при mount; это не
// раскладка), или opts.depth. Отступ и фон — токенами по --exp-depth:
// вложенный — не «рамка в рамке», а ступень отступа и чуть плотнее фон.
//
// LOD: 2 — работает; 1 — только заголовок (кнопки и подсказка невидимы),
// не сворачивается; 0 — силуэт. Высота на всех LOD одна: скрытое становится
// невидимым, но не выпадает из раскладки. Клавиатура: Enter / пробел на заголовке.

import {bindAction, inputPort} from '../l1/input.js';
import {Pool} from '../l1/pool.js';

let seq = 0;

function factory() {
  const node = document.createElement('section');
  node.className = 'ctrl-exp';
  node.dataset.lod = '2';
  const head = document.createElement('div');
  head.className = 'ctrl-exp__head';
  const btn = document.createElement('div');
  btn.className = 'ctrl-exp__toggle';
  btn.setAttribute('role', 'button');
  btn.tabIndex = 0;
  const chev = document.createElement('span');
  chev.className = 'ctrl-exp__chev';
  chev.setAttribute('aria-hidden', 'true');
  const txt = document.createElement('span');
  txt.className = 'ctrl-exp__txt';
  const title = document.createElement('span');
  title.className = 'ctrl-exp__title';
  const hint = document.createElement('span');
  hint.className = 'ctrl-exp__hint';
  txt.append(title, hint);
  btn.append(chev, txt);
  const actions = document.createElement('div');
  actions.className = 'ctrl-exp__actions';
  head.append(btn, actions);
  const body = document.createElement('div');
  body.className = 'ctrl-exp__body';
  body.id = 'ctrl-exp-' + (++seq);
  btn.setAttribute('aria-controls', body.id);
  node.append(head, body);

  const ctrl = {
    node, head, actions, body, opts: null, lod: 2,
    get collapsed() { return !!(this.opts && this.opts.collapsed); },

    mount(host, opts) {
      if (this._action) this.unmount();
      host.appendChild(node);
      this._action = bindAction(btn, () => this._toggle(), () => this.lod >= 2, this);
      this._click = e => { if (e.target === head) this._toggle(); };
      this._key = (e) => {
        if (e.target !== btn || (e.key !== 'Enter' && e.key !== ' ')) return;
        e.preventDefault();
        this._toggle();
      };
      head.addEventListener('click', this._click);
      head.addEventListener('keydown', this._key);
      let d = 0;
      for (let p = host; p; p = p.parentElement) if (p.classList && p.classList.contains('ctrl-exp__body')) d++;
      this._autoDepth = d;
      this.update(opts);
    },

    update(patch) {
      this.opts = Object.assign({}, this.opts || {}, patch || {});
      const o = this.opts;
      if (o.lod != null && o.lod !== this.lod) this.onLODChanged(o.lod);
      title.textContent = o.title == null ? '' : String(o.title);
      hint.textContent = o.hint == null ? '' : String(o.hint);
      hint.hidden = !o.hint;
      node.style.setProperty('--exp-depth', String(o.depth != null ? o.depth : this._autoDepth));
      this._paint();
    },

    setCollapsed(c) { this.update({collapsed: !!c}); },

    _toggle() {
      if (this.lod < 2) return;
      const c = !this.collapsed;
      this.opts.collapsed = c;
      this._paint();
      if (this.opts.onToggle) this.opts.onToggle(c);
    },

    _paint() {
      const c = this.collapsed;
      node.toggleAttribute('data-collapsed', c);
      btn.setAttribute('aria-expanded', c ? 'false' : 'true');
      if (c && !body.hidden) inputPort(node.ownerDocument)?.cancelWithin(body);
      body.hidden = c;
      btn.tabIndex = this.lod >= 2 ? 0 : -1;
    },

    onLODChanged(lod) {
      const l = lod | 0;
      if (l === this.lod) return;
      this.lod = l;
      node.dataset.lod = String(l);
      if (l < 2) inputPort(node.ownerDocument)?.cancelWithin(node, 'lod');
      if (l < 2 && node.contains(document.activeElement) && head.contains(document.activeElement)) document.activeElement.blur();
      this._paint();
    },

    unmount() {
      this._action?.close();
      this._action = null;
      head.removeEventListener('click', this._click);
      head.removeEventListener('keydown', this._key);
      node.remove();
    },
    // Содержимое тела и кнопки — хозяйские: при возврате в пул их снимает
    // хозяин до release; что осталось — убираем, чтобы не утекло в чужой свиток.
    reset() {
      this.unmount();
      this.opts = null; this.lod = 2; node.dataset.lod = '2';
      actions.textContent = ''; body.textContent = '';
      title.textContent = ''; hint.textContent = '';
      node.removeAttribute('data-collapsed'); body.hidden = false;
    },
  };
  return ctrl;
}

Pool.define('expander', factory);
export const Expander = {
  lease() { return Pool.lease('expander'); },
  release(c) { Pool.release('expander', c); },
};
