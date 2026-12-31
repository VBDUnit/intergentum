// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
// MdEditor — редактор markdown с двумя режимами (М-1, этап М4). Тонкая
// обёртка: своей логики правки нет. Одна модель TextDoc, два вида на неё —
// RichMd (WYSIWYG) и SyntaxView с MdSyntax (разметка). На экране один;
// второй усыплён (onHide → строк в DOM нет), но держит подсветку и складки
// той же модели, поэтому переключение — один кадр сборки окна.
//
// Переключение во время правки: история, выделение, складки общие;
// каретка — то же смещение (в WYSIWYG на скрытой разметке — ближайший
// видимый стоп); экран — та же строка на той же экранной Y (строка каретки,
// если она была видна, иначе верхняя). Шаг набора закрывается.
//
// Ручки — раздел «MdEditor» в CONTROLS_GUIDE.md.

import {pointerKey} from '../l1/input.js';
import {TextDoc}     from '../l1/text_doc.js';
import {Texts}       from '../l1/texts.js';
import {SyntaxView}  from './syntax_view.js';
import {RichMd}      from './rich_md.js';
import {MdSyntax}    from './syntax_md.js';
import {ContextMenu} from './contextmenu.js';
import * as Cmd      from './md_commands.js';

const MAC = typeof navigator !== 'undefined' &&
  /Mac|iPhone|iPad|iPod/i.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '');
const SC = MAC ? {bold: '⌘B', italic: '⌘I', code: '⌘E', link: '⌘K', undo: '⌘Z', redo: '⇧⌘Z', mode: '⌘/'}
               : {bold: 'Ctrl+B', italic: 'Ctrl+I', code: 'Ctrl+E', link: 'Ctrl+K', undo: 'Ctrl+Z', redo: 'Ctrl+Y', mode: 'Ctrl+/'};
const LABEL = {bold: 'composer.bold', italic: 'composer.italic', strike: 'editor.strike', code: 'composer.mono',
  link: 'editor.link', h2: 'editor.heading', quote: 'editor.quote', ul: 'composer.list', codeblock: 'composer.codeblock',
  table: 'editor.table', undo: 'composer.undo', redo: 'composer.redo'};
const CHECK = {bold: 'bold', italic: 'italic', strike: 'strike', code: 'code', link: 'link'};
const DEFAULT_MENU = ['bold', 'italic', 'code', 'link', '-', 'h2', 'ul', 'quote', 'codeblock', '-', 'undo', 'redo', '-', 'mode'];

// Сочетания оформления — общие для обоих режимов.
function formatKey(e) {
  const mod = MAC ? e.metaKey : e.ctrlKey;
  if (!mod || e.altKey) return null;
  const k = e.key.toLowerCase();
  if (k === '/') return 'mode';
  if (e.shiftKey) return k === 'x' ? 'strike' : null;
  return {b: 'bold', i: 'italic', e: 'code', k: 'link'}[k] ||
         (/^[0-6]$/.test(e.key) ? (e.key === '0' ? 'paragraph' : 'h' + e.key) : null);
}

export class MdEditor {
  constructor(opts) {
    const o = this.opts = Object.assign({mode: 'rich', readOnly: false, wrap: true, lineNumbers: false, menu: DEFAULT_MENU}, opts || {});
    this.host = o.host;
    this.doc = o.doc || new TextDoc(o.text || '');
    this._lod = 2;
    this._hidden = false;
    const node = this.node = document.createElement('div');
    node.className = 'ctrl-mde';
    node.style.cssText = 'position:relative; width:100%; height:100%;';
    const mk = () => { const d = document.createElement('div'); d.style.cssText = 'position:absolute; inset:0;'; node.appendChild(d); return d; };
    this._hostRich = mk(); this._hostCode = mk();
    this.host.appendChild(node);
    // onChange модели — один раз (ниже), а не от каждого вида; выделение —
    // только от вида на экране.
    const common = (who) => ({
      doc: this.doc, readOnly: o.readOnly, claimPointer: o.claimPointer, wheelMode: o.wheelMode,
      onSelectionChange: (sel) => { if (this.opts.onSelectionChange && this.mode === who) this.opts.onSelectionChange(sel); },
      onKey: (e, v) => this._key(e, v),
      onMenu: e => this._contextMenu(e),
    });
    this.rich = new RichMd(Object.assign(common('rich'), {host: this._hostRich, resolveAsset: o.resolveAsset, onLink: o.onLink}));
    this.code = new SyntaxView(Object.assign(common('code'), {host: this._hostCode, syntax: new MdSyntax(), wrap: o.wrap, lineNumbers: o.lineNumbers}));
    for (const v of [this.rich, this.code]) v.node.style.cssText = 'position:absolute; inset:0;';
    this._offDoc = this.doc.onChange((tr) => { if (this.opts.onChange) this.opts.onChange(tr); });
    this._onCtx = (e) => this._contextMenu(e);
    node.addEventListener('contextmenu', this._onCtx);
    this.mode = o.mode === 'code' ? 'code' : 'rich';
    this._other.onHide();
    this._hostOf(this._other).style.display = 'none';
  }

  get active() { return this.mode === 'code' ? this.code : this.rich; }
  get _other() { return this.mode === 'code' ? this.rich : this.code; }
  _hostOf(v) { return v === this.code ? this._hostCode : this._hostRich; }

  // ── Режим ─────────────────────────────────────────────────────
  setMode(mode) {
    const m = mode === 'code' ? 'code' : 'rich';
    if (m === this.mode) return false;
    if (this._hidden) {
      // Скрыт: только флаг и подложки; вид поднимет onShow.
      this._hostOf(this.active).style.display = 'none';
      this.mode = m;
      this._hostOf(this.active).style.display = '';
      if (this.opts.onModeChange) this.opts.onModeChange(m);
      return true;
    }
    const from = this.active, to = m === 'code' ? this.code : this.rich;
    const focused = from._focused, key = from.focusPointer;
    // Смысловая позиция: строка каретки, если видна, иначе верхняя строка.
    const st = from.captureView();
    const v = from.virt, head = from.getSelection().head;
    const cl = this.doc.lineAt(head), cr = from._lineToRow(cl);
    const cy = cr < v.count ? v.offsetOf(cr) - v.barY : -1;
    const anchor = cy >= 0 && cy < v.viewportH ? {line: cl, y: cy} : (st.top ? {line: st.top.line, y: -st.top.dy} : {line: 0, y: 0});
    this.doc.breakGroup();
    from.onHide();
    this._hostOf(from).style.display = 'none';
    this.mode = m;
    this._hostOf(to).style.display = '';
    to.onShow('mde', {lod: this._lod, state: {sel: st.sel, folds: st.folds, top: {line: anchor.line, dy: -anchor.y}}});
    if (focused) to.focus(key);
    if (this.opts.onModeChange) this.opts.onModeChange(m);
    return true;
  }
  toggleMode() { return this.setMode(this.mode === 'code' ? 'rich' : 'code'); }

  // ── Общие ручки — у активного вида ────────────────────────────
  getText(o) { return this.doc.getText(o); }
  setText(t) { this.doc.setText(t); }
  getSelection() { return this.active.getSelection(); }
  setSelection(a, h, o) { this.active.setSelection(a, h, o); }
  get selectedText() { return this.active.selectedText; }
  replaceSelection(t, o) { return this.active.replaceSelection(t, o); }
  undo() { this.active.undo(); }
  redo() { this.active.redo(); }
  get canUndo() { return this.doc.canUndo; }
  get canRedo() { return this.doc.canRedo; }
  focus(key) { this.active.focus(key); }
  scrollToLine(n, a) { this.active.scrollToLine(n, a); }
  scrollToOffset(o, a) { this.active.scrollToOffset(o, a); }
  scrollbarRect() { return this.active.scrollbarRect(); }
  hitScrollbar(x, y, s) { return this.active.hitScrollbar(x, y, s); }
  setInsets(o) { this.rich.setInsets(o); this.code.setInsets(o); }
  // Поиск — в обоих видах: подсветка переживает переключение.
  setHighlight(q) { this.rich.setHighlight(q); this.code.setHighlight(q); }
  find(q) { this.rich.setHighlight(q); return this.code.find(q); }
  navigate(dir) {
    const r = this.active.navigate(dir);
    const q = this.active._q; if (q && this._other._q) this._other._q.cur = q.cur;
    return r;
  }
  fold(l) { return this.active.fold(l); }
  unfold(l) { return this.active.unfold(l); }
  unfoldAll() { this.rich.unfoldAll(); this.code.unfoldAll(); }
  invalidateAsset(ref) { this.rich.invalidateAsset(ref); }
  setMenu(ids) { this.opts.menu = ids ? ids.slice() : null; }

  queryFormat() { return Cmd.query(this.doc, this.active.hl, this.getSelection()); }
  applyFormat(name, arg) {
    if (name === 'mode') return this.toggleMode();
    if (name === 'undo') { this.undo(); return true; }
    if (name === 'redo') { this.redo(); return true; }
    const v = this.active;
    if (v._ro_()) return false;
    const r = Cmd.run(this.doc, v.hl, v.getSelection(), name, arg);
    if (!r) return false;
    if (r.changes.length) this.doc.apply(r.changes, {origin: 'format', selBefore: v.getSelection(), selAfter: r.sel});
    if (r.sel) v._setSel(r.sel.anchor, r.sel.head, {reveal: true});
    this.doc.breakGroup();
    return true;
  }

  update(p) {
    Object.assign(this.opts, p || {});
    const o = this.opts;
    this.code.update({readOnly: o.readOnly, wrap: o.wrap, lineNumbers: o.lineNumbers});
    this.rich.update({readOnly: o.readOnly});
    if (p && p.mode) this.setMode(p.mode);
  }

  // ── Жизненный цикл ────────────────────────────────────────────
  onLODChanged(lod) { this._lod = lod | 0; this.active.onLODChanged(lod); }
  onShow(key, ctx) {
    this._hidden = false;
    const s = ctx && ctx.state;
    if (s && s.mode && s.mode !== this.mode) {
      this._hostOf(this.active).style.display = 'none';
      this.mode = s.mode;
      this._hostOf(this.active).style.display = '';
    }
    this.active.onShow(key, {lod: ctx && ctx.lod != null ? ctx.lod : this._lod, state: s && s.view});
  }
  onHide() {
    this._hidden = true;
    ContextMenu.close();
    return {mode: this.mode, view: this.active.onHide()};
  }
  destroy() {
    this.node.removeEventListener('contextmenu', this._onCtx);
    this._offDoc();
    this.rich.destroy(); this.code.destroy();
    this.node.remove();
  }

  // ── Внутреннее ────────────────────────────────────────────────
  _key(e, v) {
    if (v !== this.active) return false;
    const f = formatKey(e);
    if (!f) return false;
    if (f !== 'mode' && v._ro_()) return false;
    this.applyFormat(f);
    return true;
  }

  _contextMenu(e) {
    const ids = this.opts.menu;
    if (!ids || !ids.length || this._lod < 2) return;
    e.preventDefault?.();
    const key = pointerKey(e);
    if (!this.active.canEdit(key)) return;
    const q = this.queryFormat(), ro = this.active._ro_();
    const items = [];
    for (const id of ids) {
      if (id === '-') { if (items.length && items[items.length - 1].kind !== 'divider') items.push({id: 'd' + items.length, kind: 'divider'}); continue; }
      if (id === 'mode') { items.push({id, label: Texts.t(this.mode === 'code' ? 'editor.modeRich' : 'editor.modeCode'), shortcut: SC.mode}); continue; }
      if (!LABEL[id]) continue;
      items.push({id, label: Texts.t(LABEL[id]), shortcut: SC[id],
        checked: CHECK[id] ? q[CHECK[id]] : (id === 'h2' || id === 'ul' || id === 'quote' ? q.block === id : undefined),
        disabled: id === 'undo' ? !this.canUndo : id === 'redo' ? !this.canRedo : ro});
    }
    if (items.length && items[items.length - 1].kind === 'divider') items.pop();
    ContextMenu.open({pointerKey: key, x: e.clientX, y: e.clientY, items, source: this.node,
      onSelect: (id) => { if (this.active.canEdit(key)) { this.applyFormat(id); this.active.focus(key); } }});
  }
}
