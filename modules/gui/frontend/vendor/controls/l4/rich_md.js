// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// RichMd — WYSIWYG-вид markdown (М-1, этап М3). Наследник SyntaxView: та же
// модель TextDoc, виртуализация строк, ввод через textarea, общая история и
// выделение через любые блоки (В-1) — но строка рисуется как документ:
// разметка md скрыта, оформление видно.
//
// Почему не contenteditable: истина — модель, а не DOM. Каждое
// нажатие — транзакция TextDoc, строка перерисовывается из модели. Отсюда
// бесплатно: 10 МБ, общая с кодовым режимом история, переключение режимов.
//
// Карта «экран ↔ источник» — та же, что у SyntaxView: у каждого видимого
// куска текста data-o = столбец источника, у атома (картинка, чекбокс, ---)
// data-s / data-e. Скрытые символы разметки — НЕ позиции каретки:
//   стопы каретки = видимые позиции + начало и конец строки;
//   набор у правой границы жирного остаётся жирным (вставка ДО закрывающих **),
//   ещё один шаг вправо в конце строки — уже снаружи (как в Typora);
//   Backspace по последней букве оформленного куска снимает и разметку;
//   Backspace в начале заголовка/пункта/цитаты снимает блочный префикс.
//
// Картинки: ![alt](ref) → resolveAsset(ref, {line, signal}) у хозяина (В-2):
// он решает, откуда грузить. Ответ {kind:'image', src, w?, h?} | null |
// Promise. Кэш по ref до invalidateAsset(ref); строка ушла из окна — signal
// отменяет запрос. Атомы-чанки посреди текста — позже, резолвер готов.
//
// Таблицы (В-4): ячейки правятся на месте, Tab / Shift+Tab — соседняя ячейка,
// в последней — новая строка; строки и столбцы — applyFormat('tableRowAdd'…).

import {pointerKey} from '../l1/input.js';
import {SyntaxView, hitCls} from './syntax_view.js';
import {MdSyntax}   from './syntax_md.js';
import * as Cmd     from './md_commands.js';

const HIDDEN = new Set(['mark', 'url', 'table', 'fence']);
const isLow = (c) => c >= 0xDC00 && c <= 0xDFFF;

export class RichMd extends SyntaxView {
  constructor(opts) {
    const o = Object.assign({wrap: true, lineNumbers: false, folding: true, syntax: new MdSyntax()}, opts || {});
    o.wrap = true;
    super(o);
    this.node.classList.add('ctrl-rmd');
    this._assets = new Map();       // ref → {st, v, ac, users}
    this._stops = new Map();        // line → {text, stops, v}
    this._onTap = (e) => this._tap(e);
    this.view.addEventListener('pointerdown', this._onTap, true);
  }

  destroy() {
    this.view.removeEventListener('pointerdown', this._onTap, true);
    for (const a of this._assets.values()) if (a.ac) a.ac.abort();
    super.destroy();
  }

  // Оценка высоты до замера: заголовки крупнее, картинка — блок. Факт всё
  // равно придёт от наблюдателя; хорошая оценка — меньше сдвигов на прыжках.
  _estimate(line) {
    if (!this._viewW) return this._lineH;
    const t = this.doc.line(line);
    const m = /^(#{1,3})[ \t]/.exec(t);
    const k = m ? [1.9, 1.5, 1.25][m[1].length - 1] : 1;
    const cpr = Math.max(8, Math.floor((this._viewW - 5 * this._charW) / (this._charW * 0.62 * k)));
    let h = Math.max(1, Math.ceil(t.length / cpr)) * this._lineH * k + (m ? this._lineH * 0.35 : 0);
    if (/!\[[^\]]*\]\([^)]*\)/.test(t)) h += 120;
    return h;
  }

  // ── Ручки ─────────────────────────────────────────────────────
  queryFormat() { return Cmd.query(this.doc, this.hl, this.getSelection()); }
  applyFormat(name, arg) {
    if (this._ro_()) return false;
    const r = Cmd.run(this.doc, this.hl, this.getSelection(), name, arg);
    if (!r) return false;
    if (r.changes.length) this.doc.apply(r.changes, {origin: 'format', selBefore: this.getSelection(), selAfter: r.sel});
    if (r.sel) this._setSel(r.sel.anchor, r.sel.head, {reveal: true});
    this.doc.breakGroup();
    return true;
  }
  invalidateAsset(ref) {
    const a = this._assets.get(ref);
    if (a && a.ac) a.ac.abort();
    this._assets.delete(ref);
    this._refillAll();
  }

  // ── Разбор строки: что видно, что атом, где стопы каретки ─────
  _pieces(l, text, toks) {
    const out = [];            // {from, to, cls, href} | {atom, from, to, ...}
    let pos = 0;
    const gap = (to) => { if (to > pos) out.push({from: pos, to, cls: ''}); };
    for (let i = 0; i < (toks ? toks.length : 0); i++) {
      const t = toks[i], s = text.slice(t.from, t.to);
      if (t.from < pos) continue;
      gap(t.from);
      if (t.kind === 'mark' && (s === '![' || s === '[')) {
        // Ссылка / картинка: [текст](url) — текст видим, url скрыт.
        let j = i + 1;
        while (j < toks.length && !(toks[j].kind === 'mark' && text.slice(toks[j].from, toks[j].to) === '](')) j++;
        const url = toks[j + 1] && toks[j + 1].kind === 'url' ? toks[j + 1] : null;
        const close = toks[url ? j + 2 : j + 1];
        if (j < toks.length && close && text[close.from] === ')') {
          const href = url ? text.slice(url.from, url.to) : '';
          if (s === '![') out.push({atom: 'img', from: t.from, to: close.to, ref: href, alt: text.slice(t.to, toks[j].from)});
          else for (let k = i + 1; k < j; k++) if (toks[k].kind !== 'mark') out.push({from: toks[k].from, to: toks[k].to, cls: cls(toks[k].kind), href});
          pos = close.to; i = url ? j + 2 : j + 1;
          continue;
        }
      }
      if (t.kind === 'hr') out.push({atom: 'hr', from: t.from, to: t.to});
      else if (t.kind === 'task') out.push({atom: 'task', from: t.from, to: t.to, on: /x/i.test(s)});
      else if (t.kind === 'escape') out.push({from: t.from + 1, to: t.to, cls: 'syn-escape'});
      else if (!HIDDEN.has(t.kind)) out.push({from: t.from, to: t.to, cls: cls(t.kind)});
      pos = t.to;
    }
    gap(text.length);
    return out;
  }

  _stopsOf(l) {
    const text = this.doc.line(l);
    const hit = this._stops.get(l);
    if (hit && hit.text === text && hit.v === this.hl._valid >= l) return hit.stops;
    const t = this.hl._valid >= l ? this.hl.lineTokens(l) : null;
    const toks = t ? t.tokens : null;
    const ps = this._pieces(l, text, toks);
    // Стопы — ПОСЛЕ каждого видимого символа (набор наследует оформление
    // слева), плюс перед первым видимым. Визуально одинаковые позиции по обе
    // стороны скрытой разметки не дублируются. Начало строки — стоп, только
    // если там нет скрытого префикса (# , - , >): иначе набор сломал бы блок.
    // Конец строки — стоп («выйти» из жирного в конце), кроме таблиц и фенсов.
    const st = new Set();
    if (ps.length) st.add(ps[0].from); else st.add(text.length);
    for (const p of ps) {
      if (p.atom) { st.add(p.from); st.add(p.to); continue; }
      for (let k = p.from + 1; k <= p.to; k++) if (!(k < text.length && isLow(text.charCodeAt(k)))) st.add(k);
    }
    const line = t && t.line;
    const fence = toks && toks.some((x) => x.kind === 'fence');
    if (line !== 'table' && !fence) st.add(text.length);
    const stops = Array.from(st).sort((a, b) => a - b);
    this._stops.set(l, {text, stops, v: this.hl._valid >= l});
    if (this._stops.size > 512) this._stops.delete(this._stops.keys().next().value);
    return stops;
  }

  // ── Хуки каретки ──────────────────────────────────────────────
  _snap(o) {
    const d = this.doc, l = d.lineAt(o), ls = d.lineStart(l), c = o - ls;
    const st = this._stopsOf(l);
    let best = st[0];
    for (const s of st) if (Math.abs(s - c) < Math.abs(best - c)) best = s;
    return ls + best;
  }
  _charRight(o) {
    const d = this.doc, l = d.lineAt(o), ls = d.lineStart(l), c = o - ls;
    for (const s of this._stopsOf(l)) if (s > c) return ls + s;
    if (l + 1 >= d.lineCount) return d.length;
    const ns = d.lineStart(l + 1);
    return ns + this._firstVisible(l + 1);
  }
  _charLeft(o) {
    const d = this.doc, l = d.lineAt(o), ls = d.lineStart(l), c = o - ls;
    const st = this._stopsOf(l);
    for (let i = st.length - 1; i >= 0; i--) if (st[i] < c) return ls + st[i];
    if (l === 0) return 0;
    return d.lineStart(l - 1) + d.line(l - 1).length;
  }
  _firstVisible(l) {
    const ps = this._pieces(l, this.doc.line(l), this.hl._valid >= l ? this.hl.lineTokens(l).tokens : null);
    return ps.length ? ps[0].from : this.doc.line(l).length;
  }

  _delBack(o, word) {
    if (word) return super._delBack(o, word);
    const d = this.doc, l = d.lineAt(o), ls = d.lineStart(l), c = o - ls, text = d.line(l);
    const toks = this.hl.lineTokens(l).tokens;
    const ps = this._pieces(l, text, toks);
    const first = ps.length ? ps[0].from : text.length;
    if (c <= first) {
      // В начале содержимого: сначала снять блочный префикс, потом склеить строки.
      if (first > 0 && /^[ \t]*(#{1,6}[ \t]|>|[-*+][ \t]|\d+[.)][ \t])/.test(text)) return [ls, ls + first];
      return l > 0 ? [ls - 1, ls] : [o, o];
    }
    for (let i = ps.length - 1; i >= 0; i--) {
      const p = ps[i];
      if (p.from >= c) continue;
      if (p.atom) return [ls + p.from, ls + p.to];
      const k = Math.min(c, p.to) - 1;
      const k0 = k > 0 && isLow(text.charCodeAt(k)) ? k - 1 : k;
      return this._withMarks(ls, toks, p, k0, k + 1);
    }
    return [o - 1, o];
  }
  _delFwd(o, word) {
    if (word) return super._delFwd(o, word);
    const d = this.doc, l = d.lineAt(o), ls = d.lineStart(l), c = o - ls, text = d.line(l);
    const toks = this.hl.lineTokens(l).tokens;
    for (const p of this._pieces(l, text, toks)) {
      if (p.to <= c) continue;
      if (p.atom) return [ls + p.from, ls + p.to];
      const k = Math.max(c, p.from);
      const k1 = k + 1 < text.length && isLow(text.charCodeAt(k + 1)) ? k + 2 : k + 1;
      return this._withMarks(ls, toks, p, k, k1);
    }
    if (l + 1 >= d.lineCount) return [o, o];
    return [ls + text.length, d.lineStart(l + 1) + this._firstVisible(l + 1)];
  }
  // Удаляется последняя буква оформленного куска — разметка уходит вместе с ней.
  _withMarks(ls, toks, p, a, b) {
    if (p.from === a && p.to === b && toks) {
      const pm = toks.find((t) => t.kind === 'mark' && t.to === p.from);
      const nm = toks.find((t) => t.kind === 'mark' && t.from === p.to);
      if (pm && nm) return [ls + pm.from, ls + nm.to];
    }
    return [ls + a, ls + b];
  }

  // Вставка из ворда/браузера: HTML → md (белый список, как у композера).
  _pasteText(dt) {
    const html = dt.getData('text/html');
    if (html) { const md = Cmd.htmlToMd(html); if (md.trim()) return md; }
    return dt.getData('text/plain');
  }

  _tab(back) {
    const r = Cmd.tableTab(this.doc, this.hl, this.getSelection(), back);
    if (!r) return super._tab(back);
    if (r.changes.length) this.doc.apply(r.changes, {origin: 'format', selBefore: this.getSelection(), selAfter: r.sel});
    if (r.sel) this._setSel(r.sel.anchor, r.sel.head, {reveal: true});
  }

  _onKey(e) {
    const mod = /Mac|iPhone|iPad/i.test(navigator.platform || '') ? e.metaKey : e.ctrlKey;
    if (mod && !e.altKey && !this._ro_()) {
      const k = e.key.toLowerCase();
      const map = {b: 'bold', i: 'italic', e: 'code', k: 'link'};
      if (map[k] && !e.shiftKey) { e.preventDefault(); this.applyFormat(map[k]); return; }
      if (e.shiftKey && k === 'x') { e.preventDefault(); this.applyFormat('strike'); return; }
      if (/^[0-6]$/.test(e.key)) { e.preventDefault(); this.applyFormat(e.key === '0' ? 'paragraph' : 'h' + e.key); return; }
    }
    super._onKey(e);
  }

  // Чекбокс — переключить; ссылка с Ctrl/⌘ — хозяину (onLink).
  _tap(e) {
    const task = e.target.closest('.rmd-task');
    if (task && this.canEdit(pointerKey(e)) && !this._ro_()) {
      e.preventDefault?.(); e.stopPropagation?.();
      const h = this._handleOf(task.closest('.syn-row'));
      if (!h) return;
      const s = this.doc.lineStart(h.l) + +task.dataset.s;
      const on = task.dataset.on != null;
      this.doc.apply({from: s + 1, to: s + 2, text: on ? ' ' : 'x'}, {origin: 'format'});
      this.doc.breakGroup();
      return true;
    }
    const a = e.target.closest('[data-href]');
    if (a && (e.ctrlKey || e.metaKey) && this.opts.onLink) {
      e.preventDefault?.(); e.stopPropagation?.();
      this.opts.onLink(a.dataset.href, e);
      return true;
    }
  }

  // ── Картинки через хозяина ────────────────────────────────────
  _asset(ref, l) {
    let a = this._assets.get(ref);
    if (a) return a;
    a = {st: 'wait', v: null, ac: null, users: 0};
    this._assets.set(ref, a);
    const fn = this.opts.resolveAsset;
    if (!fn) { a.st = 'none'; return a; }
    a.ac = new AbortController();
    let r;
    try { r = fn(ref, {line: l, signal: a.ac.signal}); } catch (err) { console.error('[rich_md] resolveAsset упал:', err); r = null; }
    const done = (v) => {
      if (this._assets.get(ref) !== a) return;
      a.ac = null;
      a.st = v && v.kind === 'image' && v.src ? 'ok' : 'none';
      a.v = v || null;
      this._refillAll();
    };
    if (r && typeof r.then === 'function') r.then(done, () => done(null));
    else done(r);
    return a;
  }
  _releaseRow(h) {
    if (h._refs) {
      for (const ref of h._refs) {
        const a = this._assets.get(ref);
        if (a && --a.users <= 0 && a.st === 'wait' && a.ac) { a.ac.abort(); this._assets.delete(ref); }
      }
      h._refs = null;
    }
    super._releaseRow(h);
  }

  // ── Разметка строки ───────────────────────────────────────────
  _renderLine({h, l, text, toks, sa, sb, caret, hits}) {
    this._hits = hits;
    const frag = document.createDocumentFragment();
    const ds = h.node.dataset;
    for (const k of ['rk', 'head', 'list', 'indent']) delete ds[k];
    h.node.style.removeProperty('--rmd-cols');
    h.node.style.removeProperty('--rmd-indent');
    const line = toks ? this.hl.lineTokens(l).line : null;
    if (h._refs) { for (const ref of h._refs) { const a = this._assets.get(ref); if (a) a.users--; } h._refs = null; }

    const ps = this._pieces(l, text, toks);
    // Вид строки.
    if (toks && toks.some((t) => t.kind === 'fence')) ds.rk = 'fence';
    else if (line === 'table') {
      if (toks.length === 1 && toks[0].kind === 'table' && toks[0].from === 0) ds.rk = 'tdelim';
      else {
        ds.rk = 'trow';
        if (l === 0 || this.hl.lineTokens(l - 1).line !== 'table') ds.head = '';
      }
    } else if (ps.length === 1 && ps[0].atom === 'hr') ds.rk = 'hr';
    // Список: маркер скрыт, вместо него — украшение; уровень — по отступу.
    const lm = toks && /^([ \t]*)(?:>[ \t]?)*([ \t]*)([-*+]|\d+[.)])[ \t]/.exec(text);
    if (lm && toks.some((t) => t.kind === 'mark' && t.from === text.indexOf(lm[3], lm[1].length))) {
      const ind = (lm[1] + lm[2]).replace(/\t/g, '    ').length;
      ds.list = /\d/.test(lm[3]) ? 'ol' : 'ul';
      h.node.style.setProperty('--rmd-indent', String(Math.floor(ind / 2)));
      const deco = document.createElement('span');
      deco.className = 'rmd-bullet';
      deco.setAttribute('aria-hidden', 'true');
      deco.textContent = ds.list === 'ol' ? lm[3] : '•';
      frag.appendChild(deco);
    }

    let caretDone = caret < 0;
    const caretEl = () => { const c = document.createElement('span'); c.className = 'syn-caret'; return c; };
    let host = frag;
    const want = (p) => () => { if (!caretDone) { caretDone = true; return true; } return false; };
    if (ds.rk === 'trow') {
      // Ячейки — между разделителями |; ведущий и замыкающий | ячеек не дают.
      const pipes = toks.filter((t) => t.kind === 'table').map((t) => t.from);
      const lead = /^[ \t]*\|/.test(text) ? 1 : 0, trail = /\|[ \t]*$/.test(text) && pipes.length > lead ? 1 : 0;
      const n = Math.max(1, pipes.length + 1 - lead - trail);
      const cells = [];
      for (let i = 0; i < n; i++) { const td = document.createElement('div'); td.className = 'rmd-td'; frag.appendChild(td); cells.push(td); }
      for (const p of ps) {
        let k = 0; for (const x of pipes) if (x < p.from) k++;
        host = cells[Math.max(0, Math.min(n - 1, k - lead))];
        this._emit(host, p, text, sa, sb, caret, want(p), caretEl, h, l);
      }
      h.node.style.setProperty('--rmd-cols', String(n));
    } else {
      for (const p of ps) this._emit(frag, p, text, sa, sb, caret, want(p), caretEl, h, l);
    }
    if (!caretDone) host.appendChild(caretEl());
    return frag;
  }

  // Один кусок: атом — элемент; текст — с разрезами выделения и кареткой.
  _emit(host, p, text, sa, sb, caret, wantCaret, caretEl, h, l) {
    if (p.atom) {
      if (caret >= 0 && caret <= p.from && wantCaret()) host.appendChild(caretEl());
      const el = document.createElement('span');
      el.dataset.atom = p.atom; el.dataset.s = String(p.from); el.dataset.e = String(p.to);
      if (sa >= 0 && p.from >= sa && p.to <= sb) el.classList.add('syn-sel');
      if (p.atom === 'hr') el.className += ' rmd-hr';
      else if (p.atom === 'task') { el.className += ' rmd-task'; if (p.on) el.dataset.on = ''; el.setAttribute('role', 'checkbox'); el.setAttribute('aria-checked', p.on ? 'true' : 'false'); }
      else if (p.atom === 'img') {
        el.className += ' rmd-img';
        const a = this._asset(p.ref, l);
        if (!h._refs) h._refs = new Set();
        if (!h._refs.has(p.ref)) { h._refs.add(p.ref); a.users++; }
        el.title = p.alt || p.ref;
        if (a.st === 'ok') {
          const img = document.createElement('img');
          img.alt = p.alt; img.draggable = false;
          // Л-23. .rmd-img — inline-block без ширины: его ширина — по
          // содержимому, а у img max-width: 100% — от него. Картинка без
          // собственного размера (SVG только с viewBox) замыкает круг, и
          // браузер решает его в 0. Поэтому у img ВСЕГДА явный размер:
          //   от хозяина (w, h) → атрибуты width/height — собственный размер;
          //   иначе известный по прошлой загрузке (a.nat);
          //   иначе после загрузки: картинка со своим размером (PNG) — как
          //   есть, запоминаем; без него (ширина 0) — запасная 24em.
          // max-width: 100% из CSS не даёт быть шире строки.
          const w = a.v.w || (a.nat && a.nat.w), hh = a.v.h || (a.nat && a.nat.h);
          if (w && hh) { img.width = w; img.height = hh; img.style.aspectRatio = w + ' / ' + hh; }
          else if (a.nat && a.nat.fallback) img.classList.add('rmd-img--nosize');
          else img.addEventListener('load', () => {
            // Чтение — в обработчике события, не в такте.
            if (img.getBoundingClientRect().width > 0 && img.naturalWidth > 0) a.nat = {w: img.naturalWidth, h: img.naturalHeight};
            else { a.nat = {fallback: true}; img.classList.add('rmd-img--nosize'); }
          }, {once: true});
          img.src = a.v.src;
          el.appendChild(img);
        } else {
          el.dataset.st = a.st;
          el.textContent = a.st === 'wait' ? '' : (p.alt || p.ref);
        }
      }
      host.appendChild(el);
      return;
    }
    const cuts = [p.from, p.to];
    if (sa > p.from && sa < p.to) cuts.push(sa);
    if (sb > p.from && sb < p.to) cuts.push(sb);
    if (caret > p.from && caret < p.to) cuts.push(caret);
    if (this._hits) for (const x of this._hits) { if (x[0] > p.from && x[0] < p.to) cuts.push(x[0]); if (x[1] > p.from && x[1] < p.to) cuts.push(x[1]); }
    cuts.sort((a, b) => a - b);
    for (let k = 0; k < cuts.length - 1; k++) {
      const x = cuts[k], y = cuts[k + 1];
      if (x === y) continue;
      if (caret >= 0 && caret <= x && wantCaret()) host.appendChild(caretEl());
      const sp = document.createElement('span');
      let c = p.cls;
      if (sa >= 0 && x >= sa && y <= sb) c += (c ? ' ' : '') + 'syn-sel';
      c += hitCls(this._hits, x, y);
      if (c) sp.className = c.trim();
      if (p.href != null) { sp.dataset.href = p.href; sp.title = p.href; }
      sp.dataset.o = String(x);
      sp.textContent = text.slice(x, y);
      host.appendChild(sp);
    }
  }
}

function cls(kind) { return 'syn-' + kind.split(' ').join(' syn-'); }
